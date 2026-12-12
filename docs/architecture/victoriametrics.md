# VictoriaMetrics 架構

Single 和 cluster 跑的是同一套儲存與查詢引擎，rule 語法也相同。對 rule 來說，差別在於 cluster 多了「部分節點故障」這種狀態，而且**預設會回傳不完整的答案，HTTP 200**。

這個元件在整個系統裡的位置，見 [VictoriaMetrics 系統地圖](vm-system.md)。

以 v1.155.0（cluster 版 v1.155.0-cluster）原始碼為準。<span class="at-chip at-ev-code">讀碼</span>

```mermaid
flowchart LR
  A[vmagent] --> I[vminsert<br>依 series 分片]
  I --> S1[vmstorage 1]
  I --> S2[vmstorage 2]
  I --> S3[vmstorage 3]
  Q[vmselect<br>同時問所有節點] --> S1
  Q --> S2
  Q --> S3
  R[vmalert／Grafana] --> Q
```

## Single 與 cluster

| 項目 | Single | Cluster |
|---|---|---|
| 元件 | 一個行程 | `vminsert`、`vmselect`、`vmstorage` |
| 擴充 | 垂直 | 寫入、查詢、儲存可分開水平擴充 |
| 官方建議 | 寫入低於每秒 100 萬 sample 時優先用 | 超過時才用 |
| Replication | 交給磁碟層 | `-replicationFactor`，預設 1 |
| 部分節點故障 | 不存在這個狀態，查詢只有成功或失敗 | 預設回 partial response，HTTP 200 |

## vminsert {#vminsert}

- 依 series 的 hash 把資料分到 vmstorage；`-replicationFactor=N` 時寫到 N 台不同的節點。[^vmi-rf]
- 節點無法連線時，資料改送到健康的節點（可用 `-disableReroutingOnUnavailable` 關掉）[^vmi-reroute-unavail]。
- 節點只是變慢時也會改送（`-disableRerouting`）。**RF 大於 1 時這個功能自動關閉**[^vmi-rf-auto]，因為它和 replication 不相容。
- `-dropSamplesOnOverload` 預設關閉；開了之後節點過載就直接丟資料，而且發生在複製之前。[^vmi-drop]

## vmselect {#vmselect}

| 項目 | 行為 |
|---|---|
| 一次查詢 | 同時問所有 vmstorage，合併結果 |
| 有節點失敗 | 預設回 partial response，HTTP 200；`vm_partial_results_total` 增加[^vms-partial][^exp-vm-faults] |
| 拒絕 partial | 查詢參數 `deny_partial_response=1`（vmalert 用 group 的 `params`）。官方文件寫的 `denyPartialResponse` 沒有作用 <span class="at-chip at-ev-tested">實測</span>[^vms-denypartial][^exp-vm-faults] |
| 併發上限 | `-search.maxConcurrentRequests`，cluster 預設 2 × CPU[^vms-maxconc] |
| 排隊上限 | `-search.maxQueueDuration`，預設 10s，超過回 429[^vms-queue] |
| 最新資料 | 比 `-search.latencyOffset`（預設 30s）新的查詢時間會被改成 `now - 30s`[^vms-latency] |
| RF 時跳過慢節點 | `-search.skipSlowReplicas`，預設關閉；開了會削弱 RF 的保護[^vms-skipslow] |

Rule 和 dashboard 共用同一組併發上限，所以 dashboard 的重查詢會讓 vmalert 收到 429。

## vmstorage {#vmstorage}

Single 與 cluster 用同一套儲存引擎，這一節講的在 single 也一樣；只有「vminsert 怎麼反應」是 cluster 才有。下面的實測都是 single，條件與限制（含這台機器的時鐘）見各 lab 的 README：[drops](https://github.com/HahaSula/alert-trust/blob/main/lab/vm/drops/README.md)、[crash](https://github.com/HahaSula/alert-trust/blob/main/lab/vm/crash/README.md)、[disk](https://github.com/HahaSula/alert-trust/blob/main/lab/vm/disk/README.md)。

```mermaid
flowchart LR
  W[收到資料] --> B[還不能查的緩衝<br>資料 2 秒、index 1 秒]
  B --> M[記憶體 part<br>可以查]
  M -->|預設 5 秒| D[磁碟 part<br>每個月一個 partition]
  D --> G[背景 merge]
```

### 寫入到查得到 {#vmstorage-ingest}

| 階段 | 查得到嗎 | 多久到下一階段 |
|---|---|---|
| 剛收到、還沒整理的 rows | 查不到[^vst-rawrows-invisible] | 2 秒，寫死的常數[^vst-rawrows-flush] |
| 記憶體 part | 查得到 | `-inmemoryDataFlushInterval`，預設 5s[^vst-inmem-flush-flag]；設成小於 2s 會被改成 2s（旗標說明寫的「最小 1s」和程式不一致）[^vst-inmem-flush-min] |
| 磁碟 part | 查得到 | 背景 merge 成更大的 part |

- Index（series 的名稱與 label）走另一條同樣結構的路，緩衝是 1 秒[^vst-index-flush]。
- 寫入回 204 之後多久查得到（按輪詢次數換算）：已經存在的 series 用 export 約 2.8–3.6 秒（中位數 3.0，10 回）；全新的 series 用 export 約 9.4–11.8 秒（中位數 9.4，10 回）；帶 `latency_offset=1ms` 的 instant 查詢約 3.0–3.6 秒（5 回）；預設的 instant 查詢約 30–32 秒（牆上時間，3 回）。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-crash] 這段時間來自 2 秒的緩衝與每 2 秒一次的檢查。<span class="at-chip at-ev-inferred">推論</span>（由緩衝的常數推得，沒有改常數驗證）[^vst-rawrows-flush]
- 官方文件：緩衝裡的 sample 即使 `-search.latencyOffset` 設成 0 也查不到[^vm-doc-buffer-invisible]。預設的 30s 比這段時間長，所以 rule 平常不會踩到；把 latencyOffset 調到幾秒以內才會（見 [vmselect](#vmselect)）。
- 全新的 series 比較慢：約 9.4–11.8 秒。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-crash] 原因沒有驗證：實驗的輪詢是從 series 還不存在時就開始查同一個條件；先前查過的條件，符合的 series 清單有 cache，這個 cache 約每 10 秒才清一次[^vst-flush-callback]。<span class="at-chip at-ev-inferred">推論</span>
- 寫入的併發上限 `-maxConcurrentInserts`（預設 2 × CPU）[^vst-insert-concurrency]，排隊超過 `-insert.maxQueueDuration`（預設 1 分鐘）回錯誤[^vst-insert-queue]。這是回錯誤，不是丟掉；vminsert 收到錯誤會把資料改送別台（見 [vminsert](#vminsert)）。
- Slow insert：寫入時那條 series 不在 cache 裡，就要去 index 找或新建[^vst-slow-insert]，計在 `vm_slow_row_inserts_total`；官方有 `TooHighSlowInsertsRate`[^vm-rule-slow-inserts]。重啟後、每個月初會有一波（見[Retention 與分區](#vmstorage-retention)、[重啟與不正常關閉](#vmstorage-restart)）。

### 收下了卻沒有存的資料 {#vmstorage-drops}

下面每一種，**寫入的一方都收到成功**。Cluster 裡 vmstorage 把收到的一包資料排進處理佇列就回成功[^vst-ack-after-schedule]，真正寫入的函式沒有回傳值[^vst-addrows-no-error]。<span class="at-chip at-ev-code">讀碼</span> Single 用 `/api/v1/import/prometheus` 寫入時，下表每一種都回 HTTP 204。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-drops]

| 情況 | 在哪裡丟 | 看得到的 metric | 證據 |
|---|---|---|---|
| timestamp 比「現在 − retention」舊。`-retentionPeriod` 預設 1 個月[^vst-retention-flag]；`-maxBackfillAge` 可以把這條線設得更短[^vst-backfill-age]（實測：`-retentionPeriod=1d` 時 −2 天被丟、−12 小時存得進去） | vmstorage[^vst-ts-too-small] | `vm_rows_ignored_total{reason="small_timestamp"}`[^vst-rows-ignored-small] | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-drops] |
| timestamp 比「現在 ＋ 2 天」新（`-futureRetention`，2 天是預設也是最小值）[^vst-future-retention-flag]；2 天以內的未來時間照收（實測：＋1 天存得進去、＋3 天被丟） | vmstorage[^vst-ts-too-big] | `vm_rows_ignored_total{reason="big_timestamp"}` | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-drops] |
| series 數到了 `-storage.maxHourlySeries`／`-storage.maxDailySeries`（預設 0＝不限）[^vst-series-limit-flag]：新 series 的 sample 被丟[^vst-series-limit-skip]，名額內的照收 | vmstorage | `vm_hourly_series_limit_rows_dropped_total`[^vst-series-limit-dropped]、`vm_rows_ignored_total{reason="hourly_limit_exceeded"}`。**沒有設上限時這些 metric 不存在**，不是 0[^vst-series-limit-metric-cond] | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-drops] |
| label 數超過 `-maxLabelsPerTimeseries`（預設 40）[^vmi-label-limit-flag][^vmi-label-limit-check]，而 metric 名稱也算一個 label[^vmi-name-is-label]，所以自訂的 label 最多 39 個（實測：39 個收、40 個與 41 個丟）；label 名稱超過 256、值超過 4096 也一樣（實測：257、4097 丟，256、4096 收）。整條 series 的 sample 都丟，不是截斷[^vmi-label-limit-ignored] | vminsert（single 是同一個行程） | `vm_rows_ignored_total{reason="too_many_labels"}`、`too_long_label_name`、`too_long_label_value` | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-drops] |
| 值是 NaN（Prometheus 的 stale marker 除外）[^vst-nan-skip] | vmstorage | 沒有對應的 `reason`（實測：`vm_rows_ignored_total` 各 reason 都沒有變）。看得到的只有 `vm_rows_received_by_storage_total` 加了、`vm_rows_added_to_storage_total` 沒加 | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-drops]（stale marker 沒有測） |
| 單一 index 項目超過 64KiB：index 那一筆丟掉、sample 照存[^vst-index-item-too-long]，這條 series 之後可能查不到（推論） | vmstorage | `vm_indexdb_items_dropped_total`[^vst-index-item-dropped]；官方 `IndexDBRecordsDrop`[^vm-rule-index-drop] | <span class="at-chip at-ev-code">讀碼</span>（「可能查不到」是 <span class="at-chip at-ev-inferred">推論</span>） |

- Series 上限的名額只存在記憶體[^vst-series-limiter-new]，每小時／每天整個換成空的[^vst-series-limiter-rotate]。實測：正常重啟後名額從 30／30 變成 0／30；先寫的 30 條全新 series 把名額佔滿，原本在名額內、已經有資料的 24 條 series 再寫一筆全部被丟（回 204）。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-drops]
- 官方 `RowsRejectedOnIngestion` 是 `rate(vm_rows_ignored_total[5m]) > 0`、`for: 15m`[^vm-rule-rows-rejected]。只丟一批時它只到 pending，整輪約 723 秒沒有 firing；沒有 `for` 的 `increase(...[5m]) > 0` 約 31–60 秒 firing、約 350–365 秒消失。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-drops]
- 寫入筆數的計數把被丟的也算進去：cluster 的 vminsert 是在檢查 label 之前就加[^vmi-rows-inserted-count]。<span class="at-chip at-ev-code">讀碼</span> Single 實測：時間戳與 label 被丟的那幾筆都計入 `vm_rows_inserted_total`。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-drops] 所以「收到幾筆」不等於「存了幾筆」。
- 查詢範圍超出 retention：instant 與 `query_range` 都回 HTTP 200、`success`、0 條，不是錯誤。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-drops] 要它回錯誤得開 `-denyQueriesOutsideRetention`[^vst-deny-outside-retention]。

### Retention 與分區 {#vmstorage-retention}

- 資料每個月一個 partition[^vst-partition-month]，index 跟著 partition 走。
- 過期的資料：約每分鐘檢查一次[^vst-retention-tick]，整個 partition 都超出 retention 才整個刪掉[^vst-partition-drop]，所以磁碟上最多會多留約一個月[^vm-doc-partition-delete]。查詢時整塊都超出 retention 的資料會被跳過[^vst-search-retention]，所以「查不到」比「刪掉」早發生。
- 換月：新的 partition 有自己的 index。每個月最後 `-storage.idbPrefillStart`（預設 1 小時）會先把活躍 series 寫進下個月的 index[^vst-idb-prefill]；沒有先寫到的，月初第一次出現時補建，算一次 slow insert[^vst-idb-repopulate]。量有多大沒有測。

### Merge 與磁碟空間 {#vmstorage-disk}

- 背景 merge 的輸出大小用可用空間封頂：可用空間 ÷ 4[^vst-merge-big-4][^vst-merge-max-out]。湊不出放得下的組合，這一輪就不 merge[^vst-merge-nothing]。這個版本的 vmstorage `/metrics` 裡找不到「因為空間不夠沒有 merge」的 metric。<span class="at-chip at-ev-inferred">推論</span>（找過 vmstorage 輸出 metric 的那個檔與儲存引擎的幾個檔，沒有找到；沒有逐檔窮舉）
- 官方 `DiskRunsOutOfSpace` 的門檻是「VM 自己的資料量 ÷（可用空間 + VM 自己的資料量）> 0.8」[^vm-rule-disk-own-data][^vm-rule-disk-80]，不是整顆磁碟的使用率。所以空間被別的東西佔掉時，這個比值不會升高（lab 就是用另一個容器寫檔佔掉空間，一路到唯讀都沒有結果，只有可用空間是 0 時比值才變成 1）。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-disk] 空間是被 VM 自己的資料用掉時，比值會先超過 0.8。<span class="at-chip at-ev-inferred">推論</span>（從算式推出來的，lab 沒有這個情境）不看空間是誰用掉的兩條規則見[不看原因的可用空間規則](#vmstorage-free-space)。
- 可用空間低於 `-storage.minFreeDiskSpaceBytes`（預設 100MB）時切成唯讀[^vst-minfree][^vst-readonly][^vst-readonly-check]：約每秒檢查一次[^vst-readonly-tick]，空間回到門檻以上就恢復，沒有緩衝區間[^vst-readonly-recover]。<span class="at-chip at-ev-code">讀碼</span> 實測：低於門檻後約 1–2 秒內切唯讀，放出空間後約 0.4–2.3 秒內切回可寫。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-disk] lab 放空間時一下子回到約 209MB，剛好在門檻附近來回的情況沒有測。
- 唯讀時所有 merge 停止[^vst-readonly-merge-stop]；cluster 裡 vminsert 把資料轉到其他節點。Single 實測：唯讀時每一筆寫入都回 **HTTP 503**（訊息有 `the storage is in read-only mode`），查詢照常回 200，行程沒有結束。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-disk] 這和[上一小節](#vmstorage-drops)那幾種不同：唯讀是明確拒絕，寫入端看得到。寫入端是 vmagent 時，收到 503 會一直重試、資料留在 queue[^vmag-rw-retry-forever]。<span class="at-chip at-ev-code">讀碼</span> vmagent 那邊的 lab 用直接回 503 的代理測過重試與資料有沒有不見（不是 VictoriaMetrics 真的唯讀），見 [vmagent 的「不會少資料的情況」](vmagent.md#queue-safe)。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue]
- 所有節點都唯讀時，資料寫不進去，rule 不報錯，只會看到資料變舊。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-faults]
- 寫磁碟失敗沒有重試，直接 panic[^vst-write-panic][^vst-flush-panic]。實測（single，每個情境一次）：<span class="at-chip at-ev-tested">實測</span>[^exp-vm-disk]
    - 先切唯讀、約 30 秒後再把可用空間寫到 0：之後約 120 秒行程沒有結束，log 只有 warn，查詢回 200、寫入回 503。
    - 寫入正常時一下子寫到 0：約 1.1 秒先在 log 寫切唯讀，約 1.9 秒 panic（`FATAL: cannot flush buffered data to file …/metaindex.bin: … no space left on device`），行程結束、ExitCode 2；之前已經回 204 的 13 筆（每秒 1 筆）事後不見。panic 的是哪一段寫入取決於當時剛好在寫什麼。
    - 空間還是 0 時重新啟動：起得來，直接是唯讀（寫入 503、查詢 200），`vm_app_prev_shutdown_unclean` 是 1。
    - 之後放出空間（行程已經在跑，沒有再啟動）：約 2.0 秒切回可寫。
- 官方三條磁碟規則都是預測或比例，沒有一條看「現在已經唯讀」（v1.155.0 的 8 個官方規則檔裡 `vm_storage_is_read_only` 出現 0 次）。`NodeBecomesReadonlyIn3Days` 的分子是「可用空間 − 門檻」[^vm-rule-readonly-3d]，式子最後有 `> 0`[^vm-rule-readonly-3d-gt0]。實測：三條的算式在唯讀前、唯讀期間、恢復後都沒有結果；`NodeBecomesReadonlyIn3Days` 的分子唯讀後變負，被最後的 `> 0` 濾掉；只有可用空間是 0 時 `DiskRunsOutOfSpace` 的比值是 1 而有結果。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-disk] lab 的磁碟只有 200MB、寫入很少，比例與「幾天後用完」的數值不代表正式環境。
- Index 的記憶體 part 到 30 個時，index 的寫入會暫停等 merge 追上[^vst-index-inmem-limit]，`vm_assisted_merges_total` 增加[^vst-assisted-merges]。

#### 不看原因的可用空間規則 {#vmstorage-free-space}

[`rules/victoriametrics/meta.yml`](https://github.com/HahaSula/alert-trust/blob/main/rules/victoriametrics/meta.yml) 有兩條只看可用空間的規則，不看空間是誰用掉的：

```promql
# MetaVMDiskSpaceLow（for: 5m，warning）
vm_free_disk_space_bytes / vm_total_disk_space_bytes < 0.2

# MetaVMReadOnlySoon（for: 5m，critical）
(vm_free_disk_space_bytes / vm_total_disk_space_bytes < 0.2)
  and (predict_linear(vm_free_disk_space_bytes[6h], 4 * 3600) < vm_free_disk_space_limit_bytes)
  and (max_over_time(vm_free_disk_space_bytes[5m] offset 1h))
```

- `MetaVMDiskSpaceLow`：可用空間 ÷ 總量低於 20%。
- `MetaVMReadOnlySoon`：三個條件同時成立——同一個比值低於 20%；照最近 6 小時的資料，4 小時後的可用空間低於唯讀門檻 `vm_free_disk_space_limit_bytes`；1 小時前的 5 分鐘內有這個 series 的資料。第三個條件只看有沒有資料，它的值不影響結果。

**三個 metric**

- `vm_free_disk_space_bytes`、`vm_free_disk_space_limit_bytes`、`vm_total_disk_space_bytes` 都只有 `path` 一個 label，single[^vst-free-metric][^vst-free-limit-metric][^vst-total-metric]與 cluster 的 vmstorage[^vst-free-metric-cluster][^vst-free-limit-metric-cluster][^vst-total-metric-cluster]都輸出。<span class="at-chip at-ev-code">讀碼</span>
- Linux 上可用空間是 statfs 的 `Bavail × Bsize`[^vst-fs-linux-free]，總量是 `Blocks × Bsize`[^vst-fs-linux-total]；可用空間的值有 2 秒的快取[^vst-fs-cache-2s-free]。<span class="at-chip at-ev-code">讀碼</span>
- `vm_free_disk_space_limit_bytes` 輸出的就是 `-storage.minFreeDiskSpaceBytes`[^vst-free-limit-metric]，預設 100e6（100MB）[^vst-minfree-single][^vst-minfree]。<span class="at-chip at-ev-code">讀碼</span>
- `Bavail` 不含保留給 root 的區塊、`Blocks` 含，所以在有保留區塊的檔案系統上，這個比值會比 `df` 的 `Use%` 換算出的可用比例略低。<span class="at-chip at-ev-inferred">推論</span>（上游程式與文件沒有這個說明）

**20% 從哪裡來**

- 官方文件多處建議資料目錄至少留 20% 可用空間[^vm-doc-cap-20][^vm-doc-merge-skip-20][^vm-doc-ts-20][^vm-doc-cluster-20]。原因是 merge 要空間：合併後的大小超過可用空間就不 merge，part 會變多，查詢要讀更多 part[^vm-doc-merge-skip]；低於 20% 時可能沒辦法做最好的背景 merge，寫入與查詢都會變慢[^vm-doc-trouble-merge]。<span class="at-chip at-ev-doc">文件</span>
- Cluster 的文件另外說，每個月一次的 dedup 會暫時需要和上個月資料一樣多的空間[^vm-doc-cluster-monthly-dedup]。<span class="at-chip at-ev-doc">文件</span>
- 官方 `DiskRunsOutOfSpace` 的說明文字也寫「少於 20% 的可用空間可能拖垮 merge」[^vm-rule-single-disk-80-desc]，但算式比的是 VM 自己的資料量（見[上面](#vmstorage-disk)）。<span class="at-chip at-ev-code">讀碼</span>
- `vm_total_disk_space_bytes` 是 v1.124.0（2025-08-15）加的，changelog 寫的用途就是用 `vm_free_disk_space_bytes / vm_total_disk_space_bytes` 做可用空間百分比的告警與圖[^vm-chlog-total-space][^vm-chlog-total-space-ver][^vm-chlog-total-space-date]。<span class="at-chip at-ev-doc">文件</span>
- v1.155.0 的 `deployment/docker/rules/` 底下 8 個 `alerts-*.yml` 沒有任何一條用到 `vm_total_disk_space_bytes`；用到 `vm_free_disk_space_bytes` 的是三條磁碟規則[^vm-rule-single-runout-3d-free][^vm-rule-single-readonly-3d][^vm-rule-single-disk-free-in-expr]。<span class="at-chip at-ev-code">讀碼</span>

**趨勢那條的寫法**

- Prometheus 社群 node-mixin（node_exporter v1.12.1）的 `NodeFilesystemSpaceFillingUp` critical 那條也是「可用百分比低於 20[^nex1121-mixin-fill-crit-pct][^nex1121-mixin-cfg-crit-pct]，而且用 6 小時的資料預測 4 小時後[^nex1121-mixin-fill-crit-predict][^nex1121-mixin-cfg-crit-hours]」。不同的地方：它比的是預測值 < 0[^nex1121-mixin-fill-crit-predict]、`for: 1h`[^nex1121-mixin-fill-crit-for]；這裡比的是預測值 < 唯讀門檻、`for: 5m`。<span class="at-chip at-ev-code">讀碼</span>
- MetricsQL 的 `predict_linear` 對視窗裡實際有的樣本做線性迴歸[^vm-doc-predict-linear][^vmsel-predict-linear-call]：視窗裡沒有樣本時是 NaN，值都一樣時斜率是 0[^vmsel-linreg-empty][^vmsel-linreg-const]。<span class="at-chip at-ev-code">讀碼</span>

**實測**

條件：VictoriaMetrics single v1.155.0；`/storage` 是 200MB 的 tmpfs（`vm_total_disk_space_bytes` 209715200）；`-storage.minFreeDiskSpaceBytes=10000000`；空間是另一個容器寫檔佔掉的；觀測端 `scrape_interval` 15s、規則的 group `interval` 15s；秒數是 monotonic；只跑一輪，約 96.7 分。同一輪另外載入一條只給實驗用的對照規則 `LabReadOnlySoonNoHistory`：和 `MetaVMReadOnlySoon` 一樣，但沒有「1 小時前有資料」那個條件。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-freespace]

| 情境 | 結果 | 證據 |
|---|---|---|
| 可用空間平平地停在約 15%（比值 0.1499）約 60.9 分 | `MetaVMDiskSpaceLow` 在觀測端起來後約 50.6 秒 pending、約 350.6 秒 firing。`MetaVMReadOnlySoon` 731 筆取樣都沒有出現，算式 244 次查詢都沒有結果 | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-freespace] |
| 同一段，對照規則 | 觀測端起來後約 60.6～130.6 秒 pending（15 筆取樣），沒有到 firing；那時 `predict_linear(vm_free_disk_space_bytes[6h], 4 * 3600)` 最低到 −4.735e+07（觀測端剛開始只有幾個點，很小的變動被外推成 4 小時後低於門檻）；600 秒起的 611 筆取樣都沒有再出現 | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-freespace] |
| 同一段，「1 小時前有資料」的條件 | `max_over_time(vm_free_disk_space_bytes[5m] offset 1h)` 在觀測端起來後約 3531.4 秒（monotonic）第一次有結果，同一段的牆上時間約 3635.7 秒。`offset` 看的是資料的時間戳（牆上時間），這台機器的牆上時鐘會跳 | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-freespace] |
| 每 90 秒多佔 1MiB（21 次） | 開始後約 1803.2 秒切唯讀（可用 9179136 bytes）。`MetaVMReadOnlySoon` 約 929.2 秒 pending、約 1214.2 秒 firing，**比切唯讀早 589.0 秒**。對照規則約 924.2 秒 pending、約 1209.2 秒 firing；兩條的算式都在約 908.6 秒第一次有結果；差的 5 秒在取樣（每 5 秒一筆）與兩個 group 各自評估時間的誤差之內。`MetaStorageReadOnly` 在切唯讀後約 71.0 秒 pending、約 86.0 秒 firing。唯讀期間兩條新規則都是 firing；唯讀後的寫入都回 503（90 筆） | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-freespace] |
| 刪掉佔空間的檔 | 約 1.2 秒切回可寫；`MetaVMDiskSpaceLow`、`MetaVMReadOnlySoon`、`MetaStorageReadOnly` 約 70.8 秒解除，之後沒有再出現；整輪收到 204 的 5699 筆都查得到 | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-freespace] |
| 官方三條的算式（觀測端起來到切唯讀，364 次查詢） | `DiskRunsOutOfSpaceIn3Days`、`DiskRunsOutOfSpace` 0 次有結果（`DiskRunsOutOfSpace` 的比值只有 0.0016～0.0083）。`NodeBecomesReadonlyIn3Days` 1 次：開始減少後約 1779 秒（切唯讀前約 24 秒），值 2.59e+05 秒，剛好小於 3 天；唯讀期間 6 次查詢裡又 1 次。這條的 `for` 是 30m，零星一兩次不會 firing | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-freespace] |

- 可用空間低於 20% 但沒有在減少的一個多小時裡，只有 warning 的 `MetaVMDiskSpaceLow` 響。「1 小時前有資料」這個條件拿掉了開頭只有幾個點時的 pending（對照規則有），空間持續減少時沒有讓 firing 明顯變晚（差 5 秒，在取樣與評估間隔的誤差之內）。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-freespace]
- 官方三條在這個實驗不是完全沒有結果：空間慢慢減少、可用空間離唯讀門檻很近時（`NodeBecomesReadonlyIn3Days` 的分子「可用 − 門檻」很小），這條有過一次結果。[上面](#vmstorage-disk)空間一下子被佔掉的實驗裡三條都沒有結果，兩個實驗分開看。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-freespace][^exp-vm-disk]
- 這一組只跑一次、只有一種減少的速度，前面有約 60.9 分是平的，`[6h]` 視窗裡只有約 1.5 小時的資料；「早 589.0 秒」是這組條件下的數字。磁碟只有 200MB，門檻是實驗設的。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-freespace]

**限制**

- 空間掉得很快時兩條都來不及：從 20% 掉到唯讀門檻的時間比 `for: 5m` 短，兩條都不會在唯讀之前 firing，只剩切唯讀之後的 `MetaStorageReadOnly`。<span class="at-chip at-ev-inferred">推論</span>（從算式）例如上面的實驗裡寫入正常時一下子把可用空間寫到 0，約 1.1 秒就切唯讀。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-disk]
- 磁碟很小、唯讀門檻比總量的 20% 還大時（例如 200MB 的磁碟配預設的 100MB 門檻），會先切唯讀才低於 20%，兩條規則在唯讀之前都不會響。<span class="at-chip at-ev-inferred">推論</span>（從算式）lab 因此把門檻設成 10MB。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-freespace]
- v1.124.0 之前沒有 `vm_total_disk_space_bytes`[^vm-chlog-total-space][^vm-chlog-total-space-ver]。<span class="at-chip at-ev-doc">文件</span> 這時兩條規則的比值沒有資料，所以沒有結果，也不報錯。<span class="at-chip at-ev-inferred">推論</span>（從算式）
- VM 自己的大型 merge 會暫時佔用空間（輸出大小以可用空間 ÷ 4 封頂[^vst-merge-big-4][^vst-merge-max-out]）。正式環境裡這兩條會不會因此誤報沒有實測；`for: 5m` 比 node-mixin 的 1h 短，也沒有正式環境的資料。<span class="at-chip at-ev-inferred">推論</span>
- 「1 小時前有資料」這個條件的代價：這個 series 出現後的第一個小時，`MetaVMReadOnlySoon` 不會有結果，那段時間只有 `MetaVMDiskSpaceLow` 與 `MetaStorageReadOnly`。lab 裡這個條件在觀測端起來後約 3531.4 秒才第一次有結果，在那之前 `MetaVMReadOnlySoon` 不會有結果。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-freespace] 新裝的 VictoriaMetrics、`job`／`instance` label 換了、觀測端中斷超過 1 小時之後，都是這種情況。<span class="at-chip at-ev-inferred">推論</span>（從算式）
- 6 小時的視窗對剛開始的減少反應慢：lab 前面有約 60.9 分是平的，開始減少後約 929.2 秒（約 15 分鐘）才 pending。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-freespace] 視窗越滿、前面越平，反應就越慢。<span class="at-chip at-ev-inferred">推論</span>

### 重啟與不正常關閉 {#vmstorage-restart}

- 正常關閉（SIGTERM）會把緩衝與記憶體 part 全部寫到磁碟[^vst-close-flush]，cache 也存檔[^vst-cache-save-on-close]。實測：正常關閉 2 回，回成功的寫入 0 筆不見。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-crash]
- kill -9、OOM、斷電：還在記憶體的資料不見，而這些資料寫入時都已經回了成功。旗標說明只保證「已經寫到磁碟的」[^vst-flush-survives-sigkill]，官方文件說可能丟「幾秒」[^vm-doc-lose-few-seconds]。實測：kill -9 5 回，每回不見 14–21 筆（中位數 19），每 0.5 秒一筆，換算約 7.0–10.5 秒（中位數 9.5），都在最後面。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-crash] 從週期推出來的最壞情況約 14 秒：2 秒緩衝加 5 秒寫盤的檢查週期疊出來的。<span class="at-chip at-ev-inferred">推論</span> 實驗沒有刻意去撞最壞情況，5 回都在這個範圍以內。
- `vm_app_prev_shutdown_unclean`：啟動時發現上次留下的標記檔就是 1[^vm-app-unclean-marker][^vm-app-unclean]，整個行程期間不變。實測：kill -9 後是 1、正常關閉後是 0；連續 kill 之間它一直是 1，所以看不出 kill 了幾次；`MetaVMUncleanShutdown` 在第一次 kill 後的啟動約 52 秒 firing，最後一次啟動後約 651 秒消失。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-crash] 磁碟一下子到 0 造成的 panic 也是不正常關閉，重啟後這個值是 1（見[上一小節](#vmstorage-disk)）。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-disk]
- `MetaVMTooManyRestarts`（`changes(vm_app_start_timestamp[15m]) > 2`）在第 2 次啟動後約 76 秒就 firing。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-crash] 原因：MetricsQL 的 `changes()` 在視窗之前沒有更早的 sample 時，把視窗裡的第一筆也算一次變化[^vms-changes-first-sample]。<span class="at-chip at-ev-code">讀碼</span> 實驗裡觀測端才剛開始抓、不到 15 分鐘。也就是觀測端剛開始抓某個元件的頭 15 分鐘，兩次重啟就會響。<span class="at-chip at-ev-inferred">推論</span>（把實測與讀碼合起來推得）
- 很快就重啟回來的 crash，`up` 看不到：7 次重啟每次只停約 0.89–4.0 秒，`up` 沒有一筆是 0，`MetaTargetDown` 整輪沒有 pending／firing。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-crash] 看得到的是 `vm_app_start_timestamp` 的變化與上面兩條規則。
- Cache 只在正常關閉時存檔[^vst-cache-save-on-close]；series 上限的名額在重啟後歸零（見[收下了卻沒有存的資料](#vmstorage-drops)）。重啟後 cache 沒有的 series 要重新查 index，會有一波 slow insert。<span class="at-chip at-ev-inferred">推論</span>（量沒有測）
- Cluster：vminsert 對每台 vmstorage 只有記憶體裡的 buffer[^vmi-buf-size]；vmstorage 停掉時資料改送其他台[^vmi-reroute-unready]，只有一台時就等它回來[^vmi-wait-single]。已經回了成功、還在 vmstorage 處理佇列裡的資料遇到 kill -9 就不見，vminsert 不會重送。<span class="at-chip at-ev-inferred">推論</span>（由[^vst-ack-after-schedule]推得；cluster 沒有實測）

### 查詢在 vmstorage 上的上限 {#vmstorage-query-limits}

| 上限 | 預設 | 超過時 |
|---|---|---|
| vmstorage 自己的併發 `-search.maxConcurrentRequests`[^vst-search-maxconc] 與排隊 `-search.maxQueueDuration`[^vst-search-queue] | 2 × CPU；10s | vmstorage 回錯誤[^vst-search-queue-timeout]，但 **vmselect 不把這個錯誤當成查詢失敗，而是算成那一台沒有回應**[^vms-remote-err-not-fatal]，所以預設會變成 partial response、HTTP 200[^vms-partial-counter]（<span class="at-chip at-ev-code">讀碼</span>，沒有實測）。看得到的 metric：`vm_vmselect_concurrent_requests_limit_timeout_total`[^vst-select-limit-metric]，官方規則沒有用它 |
| 一次查詢符合的 series 數 `-search.maxUniqueTimeseries`[^vst-max-unique] | 0＝依記憶體自動算 | 回錯誤，整個查詢失敗[^vst-max-unique-err] |
| label 名稱／值的查詢 `-search.maxTagKeys`、`-search.maxTagValues`[^vst-max-tagkeys] | 各 100000 | **截斷後照樣回成功**，只寫在 query trace[^vst-label-values-truncate]。影響 Grafana 的變數下拉選單，不影響 rule 的查詢 |

vmselect 那一層的上限見 [vmselect](#vmselect)。

## 這對 rule 代表什麼

| 故障 | Rule 看到什麼 | 證據 |
|---|---|---|
| RF=1，一台 vmstorage 掛 | 結果少一部分，`increase` 類的「數量太低」規則假觸發（lab：4 分鐘故障中持續 66 秒） | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-faults] |
| RF=2，一台 vmstorage 掛 | 完全不受影響 | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-faults] |
| vmselect 全掛 | 查詢失敗，約 2 分鐘後假 resolved | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-faults] |
| vmselect 飽和（429） | 預期和全掛走同一條查詢失敗路徑；lab 沒有測 | <span class="at-chip at-ev-inferred">推論</span>[^vms-queue][^vma-exec-send] |
| vminsert 全掛 | 不報錯，資料變舊；條件 alert 繼續 firing 約 6 分鐘 | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-faults] |
| 全部 vmstorage 唯讀 | 不報錯，資料變舊；lab 的 240 秒內條件 alert 一直 firing | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-faults] |
| 送來的資料 timestamp 超出範圍（太舊或太未來） | 寫入成功、資料不存在；rule 查不到，不報錯 | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-drops] |
| Series 上限滿了 | 新 series 的資料寫不進去（寫入端收到成功）；針對新服務的 rule 沒有資料，不報錯 | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-drops] |
| kill -9／OOM | 最後幾秒已經回成功的資料不見（lab：kill -9 每回 14–21 筆，約 7.0–10.5 秒）；OOM 沒有測 | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-crash] |
| 磁碟滿（single） | 唯讀時寫入端收到 HTTP 503、查詢照常；寫入正常時一下子到 0，行程 panic 結束，之前已經回成功的寫入不見（lab：13 筆） | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-disk] |
| 磁碟空間被別的東西佔掉 | 官方三條在唯讀之前幾乎沒有結果（一下子佔掉時三條都沒有；慢慢減少時只有 `NodeBecomesReadonlyIn3Days` 在切唯讀前約 24 秒有過一次，它的 `for` 是 30m）；`MetaVMDiskSpaceLow`／`MetaVMReadOnlySoon` 在唯讀之前響（lab：`MetaVMReadOnlySoon` 比切唯讀早 589.0 秒 firing）；唯讀之後 rule 不報錯、資料變舊（見[不看原因的可用空間規則](#vmstorage-free-space)） | <span class="at-chip at-ev-tested">實測</span>[^exp-vm-freespace][^exp-vm-disk][^exp-vm-faults] |
| vmstorage 的查詢排隊逾時 | 預期走 partial response：結果少一部分、HTTP 200；沒有測 | <span class="at-chip at-ev-code">讀碼</span>[^vms-remote-err-not-fatal] |

建議 cluster 用 RF=2，vmstorage 至少 3 台。
