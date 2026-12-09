# vmalert 架構

vmalert 只負責評估，不存資料。它從 VictoriaMetrics 或 VictoriaLogs 查詢，把 recording 結果和 alert 狀態寫回 VictoriaMetrics，再把 alert 送到 Alertmanager。**每一個依賴都走網路**，所以它不會和儲存層搶 CPU，但每條網路路徑都可能讓 rule 結果出錯。

這個元件在整個系統裡的位置，見 [VictoriaMetrics 系統地圖](vm-system.md)。

以 v1.155.0 原始碼為準。<span class="at-chip at-ev-code">讀碼</span>

```mermaid
flowchart LR
  G[Group<br>每個一條 goroutine] -->|HTTP 查詢| DS[VictoriaMetrics<br>或 VictoriaLogs]
  G -->|recording 結果、ALERTS| RW[remote write queue<br>在記憶體]
  RW --> VM[VictoriaMetrics]
  G -->|每條 rule 同步送| AM[所有 Alertmanager]
  VM -.啟動時還原 for.-> G
```

## Group {#group}

| 項目 | 行為 |
|---|---|
| Group 之間 | 並行，每個 group 一條 goroutine[^vma-start] |
| Group 之內 | 預設**依序**（`concurrency: 1`）；調高後最多同時跑 N 條 rule[^vma-conc-default][^vma-execconc] |
| 跑不完時 | 下一輪被跳過，`vmalert_iteration_missed_total` 增加，下一次評估時間直接往後跳[^vma-missed] |

- `concurrency` 大於 1 時，rule 之間不保證順序。Alert 依賴同 group 的 recording rule 時不要調高。
- 查詢失敗會很快返回，所以查詢飽和（429）時 `iteration_missed` 仍是 0。要看錯誤比率，不要只看 missed。<span class="at-chip at-ev-inferred">推論</span>（原始報告觀察到，lab 尚未重測）

## 查詢時間 {#query-time}

vmalert 不用「現在」查詢。實際的查詢時間是：

1. 減掉 `eval_delay`（`-rule.evalDelay`，預設 30s）[^vma-evaldelay]，對應 Prometheus 的 `query_offset`；
2. 再依 `eval_alignment`（預設 true）按 interval 向下取整。

所以實際延遲落在 `eval_delay` 到 `eval_delay + interval` 之間，代入[視窗契約](../contracts.md#range-window)時要用最壞值。vmselect 另有 `-search.latencyOffset`（預設 30s）[^vms-latency]，查詢時間比它新時會被改成 `now - 30s`，只把 `eval_delay` 調小拿不到更新的資料。

沒有寫 range 的查詢，最多往回找 `-datasource.queryStep`（預設 5m）[^vma-querystep]。資料停止後，`m > 0` 這類條件還會繼續成立約 6 分鐘。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-faults]

## 送通知 {#notify}

每條 alerting rule 評估完，**立刻同步送給所有 Alertmanager，等每一台都回應（或逾時）才換下一條 rule**[^vma-exec-send][^vma-notify-send]。

- 同一批同時送給所有 Alertmanager，逾時是 `-notifier.sendTimeout`（預設 10s）[^vma-notify-timeout]。
- 因為是在 group 的 goroutine 裡同步送，一台 Alertmanager 變慢，同 group 的評估時間就跟著拉長，可能開始跳過 evaluation。Prometheus 3.10 以後每台 Alertmanager 各一條 queue，不會這樣。
- 送出的 alert 帶 `EndsAt = now + 4 × max(interval, -rule.resendDelay)`。**查詢失敗時不續送**，約 2 分鐘後 Alertmanager 把 alert 標成 resolved，連 Watchdog 也一樣。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-faults][^vma-resend] 見[續送契約](../contracts.md#resend-endsat)。
- vmalert 自己停掉時也沒有人續送：lab 中停機後約 53 秒，它原本 firing 的 alert 就從 Alertmanager 消失，條件其實仍成立。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-stops]
- Alertmanager 停掉時 rule 照常評估；`vmalert_alerts_send_errors_total` 約 15 秒後開始增加，`vmalert_alerts_sent_total` 送失敗也會加，不能當成功數。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-stops]
- 送到之後 Alertmanager 怎麼分組、等多久，見[從觸發到通知](alert-delivery.md)。

## 寫回 VictoriaMetrics {#remote-write}

Recording 結果與 `ALERTS`、`ALERTS_FOR_STATE` 先進記憶體裡的 queue（`-remoteWrite.maxQueueSize`，預設 100000）[^vma-rw-queue]，再送到 `-remoteWrite.url`。

- 重試超過 `-remoteWrite.retryMaxTime`（預設 30s）就丟棄[^vma-rw-retry]，`vmalert_remotewrite_dropped_rows_total` 增加。
- lab 中狀態用的 VictoriaMetrics 停機後約 53 秒，`vmalert_remotewrite_errors_total` 與 `vmalert_remotewrite_dropped_rows_total` 才第一次增加（重試用完才算），這段時間評估照常；停機那段的資料事後沒有補寫。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-state]
- 這個 queue 在記憶體，不是 vmagent 那種磁碟 buffer。vmalert 重啟時 queue 裡的資料會遺失。

## 重啟與還原 {#restore}

狀態存在記憶體。要同時設 `-remoteWrite.url` 和 `-remoteRead.url`，重啟時才會從 `ALERTS_FOR_STATE` 還原 `for` 的計時。

### 怎麼還原 {#restore-how}

- 每次評估，每個 pending 或 firing 的 alert 各寫一筆 `ALERTS_FOR_STATE`，值是 `activeAt` 的 epoch 秒[^vma-state-value]；label 就是 alert 的 label，沒有任何一個 label 標示是哪一台 vmalert 寫的[^vma-state-labels]。<span class="at-chip at-ev-code">讀碼</span> lab 中寫進去的值等於 `/api/v1/alerts` 的 `activeAt`。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-state]
- 還原**塞在程序啟動後的第一次評估裡**[^vma-rs-first-eval][^vma-rs-in-exec]：先查條件、替成立的結果建 pending 的 alert；再查 `ALERTS_FOR_STATE{alertgroup, alertname, rule 自己寫的 label}`[^vma-rs-query]，查詢時間就是這次評估的時間[^vma-rs-query-ts]，往回找 `-remoteRead.lookback`（預設 1h）[^vma-rr-lookback][^vma-rs-lookback-param]；查到而且 label 完全對得上的，把 `activeAt` 換成存著的值[^vma-rs-set-activeat]；同一次評估裡「評估時間 − `activeAt` ≥ `for`」就直接 firing，不經過 pending[^vma-rs-to-firing]。<span class="at-chip at-ev-code">讀碼</span> 「直接 firing」是 v1.153.0 起的行為（changelog）[^vma-chlog-restore-direct-firing]。
- **只做這一次**。之後的評估不再還原[^vma-rs-later-nil]；hot reload 新增或改過的 group 也不還原[^vma-rs-reload-no-restore]。<span class="at-chip at-ev-code">讀碼</span> 官方文件也寫還原只做一次[^vma-doc-restore-once]。
- 只還原 `for > 0`、而且第一次評估時條件成立的 alert[^vma-rs-need-for][^vma-rs-need-alerts]。<span class="at-chip at-ev-code">讀碼</span>
- 兩個都設、狀態用的 VictoriaMetrics 正常時重啟 vmalert（lab 停 20 秒）：alert 啟動後約 18 秒第一次出現就是 firing，`activeAt` 不變，Alertmanager 上沒有消失過；兩個都沒設時重啟，`for` 從頭算。只設其中一個的情況沒有測。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-state][^exp-vm-stops]
- 還原失敗只寫 log，評估照常繼續。狀態用的 VictoriaMetrics 掛掉時 vmalert 重啟，`for` 會從頭計時。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-state] lab 中 `for: 2m` 的 alert 重啟後約 143 秒才再 firing，它在 Alertmanager 上消失約 110 秒。

### 還原了，但結果可能不是你以為的 {#restore-surprises}

1. **停機的時間算進 `for`。** lab：`for: 3m` 的 alert 停機前是 pending，停機約 255 秒（條件一直成立），重啟後約 14 秒第一次出現就是 firing、`restored` true，`activeAt` 和停機前相同，觀察約 299 秒內沒有一筆是 pending。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-restore]
2. **不檢查停機期間條件有沒有中斷。** 只看最後一筆存著的 `activeAt`。vmalert 在跑的時候，alert 解除會寫 stale marker[^vma-stale-on-resolve]，還原查詢用單純的 series selector，查到的是它而不是更早的值[^vma-rs-plain-selector]；停著的時候沒有人寫。<span class="at-chip at-ev-code">讀碼</span> lab：停機期間條件中斷過；不重啟的對照組 vmalert 上那個 alert 消失、後來以新的 `activeAt` 重新 pending；重啟的那台第一次出現就是 firing，`activeAt` 是停機前的值，比對照組早約 180 秒 firing。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-restore]
3. **兩台 vmalert（HA）共用同一條狀態。** 兩台設定相同時寫的是同一條 `ALERTS_FOR_STATE`[^vma-state-labels]。lab：第二台啟動時沒還原成功，它的 `activeAt`（TB）比第一台（TA）晚；之後已經 firing 的第一台重啟，還原成 TB：第一次出現是 pending，約 114 秒才再 firing，這段時間另一台也還是 pending，Alertmanager 的 active 清單有 13 筆取樣（每 5 秒一筆）沒有這個 alert，條件一直成立。狀態用的 VictoriaMetrics 設了 `-dedup.minScrapeInterval=15s`（官方對 HA 的建議[^vma-doc-ha-dedup]）結果一樣（14 筆）。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-restore] 同一個時間戳存了兩個值時查詢為什麼回比較晚的那個，沒有讀原始碼：這次 TB 比 TA 大，回的是 TB；順序相反的情況沒有測。

### 沒有還原，而且沒有任何訊息 {#restore-silent}

下面幾種情況 `for` 都從頭計時。除了第 1 種有一行查詢失敗的 log（不是還原的 log），其他的 log 裡沒有任何和還原有關的字；vmalert 也沒有還原相關的 metric。

| 情況 | 會怎樣 | 證據 |
|---|---|---|
| 第一次評估時 rule 自己的查詢失敗（資料來源連不上） | 查詢失敗就返回[^vma-rs-query-fail]，還原不會被呼叫，之後也不再試[^vma-rs-later-nil]。lab：log 是 `failed to execute query`；狀態用的 VictoriaMetrics 一直正常、查得到重啟前的 `ALERTS_FOR_STATE`，但整輪沒有收到任何還原查詢；資料來源回來後 alert 先是 pending、`activeAt` 是新的，約 193 秒才 firing；Alertmanager 上從停掉資料來源後約 60 秒到約 260 秒不在 active 清單 | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-restore]、<span class="at-chip at-ev-code">讀碼</span> |
| 第一次評估時條件還不成立（例如資料還沒進來） | 沒有 alert 可以還原[^vma-rs-need-alerts]；之後條件成立時也不會再還原[^vma-rs-later-nil] | <span class="at-chip at-ev-code">讀碼</span>，沒有實測 |
| 存著的狀態比 `-remoteRead.lookback` 舊 | 查不到。lab（把 lookback 縮成 2m、停機約 255 秒）：還原查詢照樣送出，但 alert 是 pending、`activeAt` 是新的，約 184 秒才 firing；同樣的停機秒數、lookback 預設 1h 的那台有還原。查不到時只有 rule 開了 debug 才有一行 log[^vma-rs-no-result-debug] | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-restore]、<span class="at-chip at-ev-code">讀碼</span> |
| 寫出去的路上多了 label（例如經過一台加 `-remoteWrite.label` 的 vmagent） | 查回來的 series 和記憶體裡的 alert 用全部 label 比對，多一個就對不上、略過[^vma-rs-hash]。lab：多了 `site="lab"`，還原查詢送出了，但 alert 是 pending、`activeAt` 是新的，約 184 秒才 firing | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-restore]、<span class="at-chip at-ev-code">讀碼</span> |
| 靠 `keep_firing_for` 撐著 firing 的 alert（條件已經不成立） | `keep_firing_for` 的計時只在記憶體[^vma-keepfiring-mem]，啟動時 alert 清單是空的[^vma-alerts-empty-at-start]。重啟後這個 alert 不會被建立，也不會送 resolved；Alertmanager 上等先前送出的 `endsAt`（4 × max(interval, `-rule.resendDelay`)[^vma-resolve-duration]）到期才消失。lab：Alertmanager 上在 vmalert stop 回傳後約 54 秒消失，重啟後觀察約 299 秒沒有回來；不重啟的對照組整段 firing | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-restore]、<span class="at-chip at-ev-code">讀碼</span> |

用 Prometheus 當 `-remoteRead.url` 時，v1.155.0 之前有一段版本的還原查詢 Prometheus 不接受，`for > 0` 的 alert 每次重啟都重置；從哪一版開始沒有查（changelog）[^vma-chlog-restore-prom-compat]。v1.135.0 修了「group 裡 rule 多、評估慢時還原到錯的狀態」（changelog）[^vma-chlog-restore-slow-group]。

### 怎麼知道有沒有還原 {#restore-visible}

- `/api/v1/alerts` 的每個 alert 有 `restored` 欄位[^vma-rs-api-field]，UI 上是 restored 標籤。重啟前就在 pending／firing 的 alert，重啟後應該是 `true`。<span class="at-chip at-ev-code">讀碼</span> lab 各情況的 `restored` 值和上面寫的一致。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-restore]
- log：還原成功每個 alert 一行 `restored to state at`[^vma-rs-log-ok]；還原查詢失敗一行 `error while restoring ruleState`[^vma-rs-log-err]；查不到、對不上、沒被呼叫都沒有 log。<span class="at-chip at-ev-code">讀碼</span><span class="at-chip at-ev-tested">實測</span>[^exp-vm-restore][^exp-vm-state]
- vmalert 的 `/metrics` 沒有任何和還原有關的 metric：lab 中四台都沒有名稱含 restor 的 metric。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-restore]

## 和 Prometheus 的差別

| 項目 | Prometheus | vmalert |
|---|---|---|
| 和資料在同一個行程 | 是，搶同一組資源 | 否，走 HTTP |
| Group 內順序 | 依序 | 預設依序，可調 `concurrency` |
| 查詢時間 | 預設用 now；2.53 起可設 `query_offset` | 預設 now − 30s，再按 interval 取整 |
| 送通知 | 背景 queue，評估不等待 | 每條 rule 同步等所有 Alertmanager |
| 查詢失敗時 | Pending 不刪除，但不續送 | 不續送，約 2 分鐘後假 resolved |
| `for` 還原 | 從本地 TSDB 的 `ALERTS_FOR_STATE`；`for` 小於 `--rules.alert.for-grace-period`（預設 10m）的 alert 重新計時[^p-forgrace] | 要另外設 `-remoteWrite.url` 與 `-remoteRead.url`，只在啟動後第一次評估做；停機時間全部算進 `for`，見[重啟與還原](#restore) |
