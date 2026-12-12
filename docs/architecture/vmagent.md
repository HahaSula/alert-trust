# vmagent 架構

vmagent 負責採集，再把資料寫到一個或多個遠端。採集的模型和 Prometheus 很像，差別在寫入：它中間有一層磁碟 buffer，遠端斷線時先存在本地，恢復後補送。

這個元件在整個系統裡的位置，見 [VictoriaMetrics 系統地圖](vm-system.md)。

以 v1.155.0 原始碼為準。<span class="at-chip at-ev-code">讀碼</span>

```mermaid
flowchart LR
  T[Target] -->|scrape| S[scrape loop<br>每個 target 一條]
  S --> Q[每個 URL 的 queue]
  Q -->|記憶體滿了，或 5 秒沒被讀走| D[磁碟 buffer<br>-remoteWrite.tmpDataPath]
  Q --> W[worker<br>預設 2 × CPU]
  D --> W
  W -->|HTTP| R[VictoriaMetrics]
```

## Scrape {#scrape}

| 項目 | 行為 |
|---|---|
| Target 之間 | 並行，每個 target 一條 goroutine，啟動時隨機錯開[^vmag-run][^vmag-randsleep] |
| 同一個 target | 依序：用 ticker 觸發，抓完才等下一個 tick[^vmag-ticker] |
| 抓不完時 | 和 Prometheus 一樣，tick 被丟掉，實際間隔拉長 |
| Sample 時間戳 | 對齊排定的 tick；實際時間偏離超過 interval 的 10% 時改用實際時間[^vmag-drift] |

所以 [scrape 要在 interval 內完成](../contracts.md#scrape-within-interval)這條契約對 vmagent 同樣成立。

## Remote write {#remote-write}

| 項目 | 行為 |
|---|---|
| 每個 `-remoteWrite.url` | 各自一個 queue 與磁碟 buffer，互不影響；目錄是 `-remoteWrite.tmpDataPath` 底下的 `persistent-queue/<第幾個 URL>_<URL 的 hash>`[^vmag-rw-queue-path] <span class="at-chip at-ev-code">讀碼</span> |
| 送出 | 多條 worker 並行，`-remoteWrite.queues` 預設 2 × CPU[^vmag-queues]；每條 worker 一次從 queue 拿一個 block，送成功才拿下一個[^vmag-rw-worker-holds-block] <span class="at-chip at-ev-code">讀碼</span> |
| 什麼時候進磁碟 | block 先放在記憶體；記憶體那一段滿了，或 5 秒沒有被讀走，就寫進檔案[^vmag-q-inmem-full][^vmag-q-inmem-5s] <span class="at-chip at-ev-code">讀碼</span> |
| 遠端不通 | 一直重試，不丟[^vmag-rw-retry-forever]；每次重試的等待從 `-remoteWrite.retryMinInterval`（預設 1s）加倍到 `-remoteWrite.retryMaxInterval`（預設 1m）[^vmag-rw-retry-min][^vmag-rw-retry-max]；恢復後補送 <span class="at-chip at-ev-code">讀碼</span> |
| Buffer 上限 | `-remoteWrite.maxDiskUsagePerURL`，預設 0（不限）；滿了丟最舊的資料[^vmag-maxdisk][^vmag-q-drop-oldest]；設得比一個 chunk 檔小（（32MiB＋8 bytes）× 16，約 512MiB）時會被調成那個大小[^vmag-rw-maxdisk-min][^vmag-q-chunk-size] <span class="at-chip at-ev-code">讀碼</span> |
| 關掉磁碟 buffer | `-remoteWrite.disableOnDiskQueue`[^vmag-nodisk]；記憶體那一段滿了之後的行為見[下面](#queue-loss)第 5 點 |

### 不會少資料的情況 {#queue-safe}

- **遠端回 503 或連不上**：vmagent 一直重試，資料留在 queue[^vmag-rw-retry-forever]。<span class="at-chip at-ev-code">讀碼</span> lab：遠端回 503 60 秒、SIGTERM 停止後再啟動，503 那 60 秒收到 204 的 120 筆在 export 裡都在。遠端回 503 90 秒，`vmagent_remotewrite_retries_count_total` 增加 192、`vmagent_remotewrite_requests_total{status_code="503"}` 增加 224，`vmagent_remotewrite_packets_dropped_total` 不變。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue]
- **但恢復後不會馬上補送**：worker 還在等下一次重試。lab：遠端切回正常後約 30 秒內，遠端收到 0 個請求，`vmagent_remotewrite_pending_data_bytes` 從 9176 增加到 12834。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue] 等待最長是 `-remoteWrite.retryMaxInterval`（預設 1m）[^vmag-rw-retry-max]。<span class="at-chip at-ev-code">讀碼</span> lab 的數字和這個等待對得上：503 那 90 秒的 224 個請求是 32 × 7、重試 192 次是 32 × 6，32 是 worker 數（`vmagent_remotewrite_queues`）——每條 worker 拿著一個 block，等 1、2、4、8、16、32 秒各再試一次（共 63 秒），下一次要再等 60 秒，所以恢復後那 30 秒沒有請求。<span class="at-chip at-ev-inferred">推論</span>（請求數與重試數是實測，怎麼拆是照程式碼算的）所以資料晚到的時間是斷線多久，再加上最多一個重試等待。<span class="at-chip at-ev-inferred">推論</span>（lab 只看到 30 秒內沒有請求，沒有量到第一個請求是幾秒後）
- **SIGTERM（正常停止）**：worker 最多等 5 秒讓手上的請求送完，送不出去的 block 寫回 queue，記憶體裡的也寫進檔案[^vmag-rw-stop-wait-5s][^vmag-q-stop-5s][^vmag-rw-return-unsent][^vmag-q-close-flush]。<span class="at-chip at-ev-code">讀碼</span> v1.144.0 起，會先在這 5 秒內試著送完記憶體裡的（changelog）[^vmag-chlog-stop-drain-5s]。<span class="at-chip at-ev-doc">文件</span> lab：遠端回 503 60 秒後 SIGTERM，2 回都是 ExitCode 0，收到 204 的寫入 0 筆不見，重啟後 `vm_app_prev_shutdown_unclean` 是 0。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue] 容器的停止寬限時間要比這 5 秒長；被強制結束就變成[下一節](#queue-loss)第 1 點。<span class="at-chip at-ev-inferred">推論</span>（lab 的停止都不到 1 秒，沒有實測超過寬限時間的情況）

### 會少資料的情況 {#queue-loss}

下面五種情況會少資料。repo 的 `MetaVMAgentDataDropped` 的算式看三個丟棄數：`vm_persistentqueue_bytes_dropped_total`、`vmagent_remotewrite_packets_dropped_total`、`vmagent_remotewrite_samples_dropped_total`。第 1、2 種不會讓這三個數增加（lab 的 kill、wipe 兩輪，每一筆取樣裡三個數都是 0）。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue] 第 5 種會讓 `vmagent_remotewrite_samples_dropped_total` 增加，規則會響（見第 5 點）。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue]

1. **被強制結束（kill -9、OOM）**
    - 少的是兩段：每條 worker 手上正在重試的那個 block（遠端不通時每條 worker 各拿著一個，是斷線最前面的資料），以及還沒排進 queue 的最後一小段（資料每 `-remoteWrite.flushInterval`（預設 1s）才打包成 block）[^vmag-rw-worker-holds-block][^vmag-rw-flush-interval]。<span class="at-chip at-ev-code">讀碼</span> 「少的是這兩段」是把程式碼和下面的 lab 合起來看的。<span class="at-chip at-ev-inferred">推論</span>（開頭那一段是不是每條 worker 各拿一個 block，lab 沒有分開驗證）
    - lab：遠端回 503 60 秒後 kill -9，3 回不見 33、33、34 筆（每 0.5 秒寫一筆，約 16.5、16.5、17.0 秒）。每回都是從 503 開始算最前面的一段（32 筆；31 筆加上 1 筆；32 筆），加上停止前最後 1–2 筆。32 和 `vmagent_remotewrite_queues` 的值相同。遠端一直正常時 kill -9，2 回不見 2 筆與 0 筆。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue]
    - 看得到的只有「上次不是正常結束」：重啟後 `vm_app_prev_shutdown_unclean` 是 1[^vm-app-unclean]，log 一行 warn（`Previous shutdown was unclean since file … exists`）；`UncleanShutdown`[^vm-rule-unclean-shutdown] 與 `MetaVMUncleanShutdown` 在第一次 kill 後約 74 秒 firing。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue] 少了多少，沒有 metric 記：lab 這幾回 `vmagent_remotewrite_packets_dropped_total` 一直是 0<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue]；`vm_persistentqueue_bytes_dropped_total` 只在 buffer 到上限時增加[^vmag-q-drop-oldest]<span class="at-chip at-ev-code">讀碼</span>。
    - 這個記號是 `-remoteWrite.tmpDataPath` 裡的一個檔[^vmag-rw-unclean-marker]（lab 的 log 裡是 `/queue/.vm_app_running`）。<span class="at-chip at-ev-code">讀碼</span> 目錄跟著不見時（例如沒有掛持久磁碟的容器被重建），記號和 queue 一起消失，重啟後看起來像正常啟動。<span class="at-chip at-ev-inferred">推論</span>（沒有實測）
    - 之後補送可能重複：lab 有一回 56 個序號在 export 裡出現不只一次，其中 55 個出現 3 次（VictoriaMetrics 沒有設 dedup）。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue] 原因推論是 metainfo 的 ReaderOffset 落後：metainfo 最多每秒寫一次[^vmag-q-metainfo-1s]，重啟後從比較舊的位置讀，已經送過的 block 再送一次。<span class="at-chip at-ev-inferred">推論</span>

2. **啟動時 queue 的檔案不對**：下面三種在 lab 裡都是手動做出來的。v1.148.0 修了兩個會在非正常結束後造成這類狀態的 bug（changelog）[^vmag-chlog-queue-flush-order][^vmag-chlog-queue-metainfo-atomic]。<span class="at-chip at-ev-doc">文件</span>

    | 檔案狀態 | vmagent 怎麼做 | lab | 留下的線索 |
    |---|---|---|---|
    | `metainfo.json` 不見 | 整個 queue 目錄清空重建；檔案不存在時不寫 error[^vmag-q-metainfo-missing-nolog][^vmag-q-metainfo-wipe] <span class="at-chip at-ev-code">讀碼</span> | 503 那 60 秒收到 204 的 120 筆全部不見 <span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue] | **沒有**：log 沒有 error 或 warn，`vm_persistentqueue_bytes_dropped_total` 是 0，`vm_app_prev_shutdown_unclean` 是 0，`vm_log_messages_total` 沒有 error／warn 的條目 <span class="at-chip at-ev-tested">實測</span> |
    | chunk 檔比 writer offset 小 | 刪掉那個檔、清空目錄重開[^vmag-q-writer-small][^vmag-q-open-error-wipe] <span class="at-chip at-ev-code">讀碼</span> | 120 筆全部不見 <span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue] | log 兩行 error；`vm_log_messages_total` 有這兩行的 location（各 1）；`vm_persistentqueue_bytes_dropped_total` 是 0 <span class="at-chip at-ev-tested">實測</span> |
    | block 的長度頭壞掉 | 這個 chunk 檔剩下的全部略過[^vmag-q-skip-bigblock][^vmag-q-skip-chunk] <span class="at-chip at-ev-code">讀碼</span> | 120 筆全部不見 <span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue] | log 一行 error；`vm_log_messages_total` 有這一行的 location（1）；`vm_persistentqueue_bytes_dropped_total` 是 0 <span class="at-chip at-ev-tested">實測</span> |

    反過來，chunk 檔比 writer offset 大只是一行 warn，不清空[^vmag-q-writer-big-warn]。<span class="at-chip at-ev-code">讀碼</span> lab 中遠端正常時 kill -9 的兩回，重啟後各出現一行。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue]

3. **遠端（或中間的轉送器）回 400、409、415**
    - 409 直接丟；400 與 415 時，zstd 的 block 改成 snappy 再送一次，還是被拒就丟[^vmag-rw-409-drop][^vmag-rw-400-repack][^vmag-rw-400-drop]。<span class="at-chip at-ev-code">讀碼</span> 官方文件也寫 400、409 會丟[^vmag-doc-drop-400-409]。<span class="at-chip at-ev-doc">文件</span> 丟的時候 `vmagent_remotewrite_packets_dropped_total` 加 1（以 block 計）[^vmag-rw-packets-dropped]，log 是 error `… was rejected (skipping the block) …`，5 秒最多一行[^vmag-rw-rejected-log][^vmag-rw-rejected-throttle]。<span class="at-chip at-ev-code">讀碼</span>
    - lab：遠端回 400 90 秒，收到 681 個請求（zstd 260、snappy 421），`vmagent_remotewrite_packets_dropped_total` 增加 419，這段收到 204 的 180 筆有 179 筆不見。遠端回 409 90 秒，收到 179 個請求（都是 snappy），`packets_dropped_total` 增加 177，180 筆有 179 筆不見。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue] lab 裡回 400、409 的是放在 vmagent 和 VictoriaMetrics 中間的轉送器，所以中間那一層（proxy、gateway）回的也一樣會丟。
    - **之前斷線時堆在 queue 裡的資料會一起被拒收。** lab：遠端先回 503 90 秒，這段收到 204 的 180 筆最後 export 裡都沒有。原因是恢復後約 30 秒內還沒送出，接著遠端開始回 400；503 本身沒有丟資料。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue]
    - 收過一次 400 之後，之後的請求都改用 Prometheus remote write（snappy）[^vmag-rw-400-downgrade]。<span class="at-chip at-ev-code">讀碼</span> lab 中之後送到正常遠端與回 409 的請求都是 snappy。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue] 每個 zstd block 改送一次，`vmagent_remotewrite_retries_count_total` 也加 1[^vmag-rw-400-repack-retry]，所以 400 時看重試的 alert 也會動。<span class="at-chip at-ev-code">讀碼</span>
    - lab 400 那 90 秒的 log：改送的 info 260 行、降級的 info 1 行、`rejected` 的 error 18 行；409 那 90 秒 `rejected` 的 error 19 行。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue] error 行數遠少於丟掉的 block 數，是因為那個 logger 5 秒最多一行[^vmag-rw-rejected-throttle]。<span class="at-chip at-ev-code">讀碼</span>（lab 沒有驗證 log 是不是被抑制）400 那段 `retries_count_total` 增加 292。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue] 其中 260 次對得上改送的 260 行；多的 32 次和 worker 數相同，應該是每條 worker 手上那個 block 等待結束後再試的那一次。<span class="at-chip at-ev-inferred">推論</span>（lab 沒有分開驗證）
    - alert：repo 的 `MetaVMAgentDataDropped` 在 400 開始後約 94 秒 firing。官方 `RejectedRemoteWriteDataBlocksAreDropped`[^vmag-rule-rejected-dropped] 是 `for: 15m`[^vmag-rule-rejected-for]，lab 從 503 開始看了約 495 秒，它在約 210 秒 pending、沒有到 firing。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue]

4. **Buffer 到上限**：設了 `-remoteWrite.maxDiskUsagePerURL` 而且滿了，丟最舊的 block，`vm_persistentqueue_bytes_dropped_total` 與 `vm_persistentqueue_blocks_dropped_total` 增加[^vmag-q-drop-oldest]。<span class="at-chip at-ev-code">讀碼</span> 官方 `PersistentQueueIsDroppingData`[^vmag-rule-pq-drop] 是 `for: 10m`[^vmag-rule-pq-drop-for]。這一項沒有實測（上限最小約 512MiB，lab 的流量到不了）。沒設上限而磁碟寫不進去時，vmagent 直接 panic[^vmag-q-write-panic]，之後就是第 1 點。<span class="at-chip at-ev-code">讀碼</span>

5. **開了 `-remoteWrite.disableOnDiskQueue`，記憶體那一段滿了**
    - HTTP 推進來的資料收到 429（訊息請對方稍後重送）；vmagent 自己 scrape 的資料直接丟，`vmagent_remotewrite_samples_dropped_total` 增加[^vmag-rw-429][^vmag-rw-samples-dropped]。<span class="at-chip at-ev-code">讀碼</span> 官方文件也這麼寫[^vmag-doc-nodisk-429][^vmag-doc-nodisk-scrape-drop][^vmag-doc-samples-dropped]。<span class="at-chip at-ev-doc">文件</span> 設了 `-remoteWrite.dropSamplesOnOverload` 或有多個 `-remoteWrite.url` 時，推進來的也是直接丟、不回錯[^vmag-rw-drop-multi-url][^vmag-doc-nodisk-multi-url]。<span class="at-chip at-ev-code">讀碼</span>（沒有實測）
    - lab（一個 URL、遠端回 503 300 秒）：`pending_inmemory_blocks` 最大 161，約 90 秒 `vmagent_remotewrite_queue_blocked` 變 1；寫入從 503 開始算第 176 筆（約 88 秒）開始收到 429，503 期間 204 有 175 筆、429 有 425 筆；`vmagent_remotewrite_samples_dropped_total` 增加 43188、`vmagent_remotewrite_push_failures_total` 增加 493；恢復後 export 裡沒有的 448 筆都是收到 429 的，收到 204 的 0 筆不見。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue] `queue_blocked`[^vmag-rw-queue-blocked] 變 1 的條件是記憶體那一段滿了[^vmag-q-write-blocked]；它和 `push_failures_total`[^vmag-rw-push-failures] 都是每個 URL 一條。<span class="at-chip at-ev-code">讀碼</span> 多久會滿，取決於記憶體上限算出的 block 數（lab 是 161）與流量。
    - 官方 `alerts-vmagent.yml`、`alerts-health.yml` 沒有任何一行用到 `samples_dropped`、`push_failures`、`queue_blocked`；lab 中 vmalert 上出現的 alert 只有 pending（包含官方 `TooManyWriteErrors`）。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue] repo 的 `MetaVMAgentDataDropped` 這一版加了第三行，看 `vmagent_remotewrite_samples_dropped_total`（見[卡片的訊號](../components/vmagent.md#data-dropped)）；上一行的 lab 數字是加這一行之前跑的那一輪。
    - lab（同樣的步驟再跑一輪：一個 URL、遠端回 503 300 秒，vmalert 載入加了第三行的 `MetaVMAgentDataDropped`）：`vmagent_remotewrite_samples_dropped_total` 在 503 開始後約 90 秒第一次增加（那一筆取樣比 503 前多 947）；`MetaVMAgentDataDropped` 在第一次增加後約 95 秒出現，第一次出現就是 firing（這條沒有 `for`）。firing 那一筆取樣時，三個丟棄數比 503 前的增量是 `vm_persistentqueue_bytes_dropped_total` +0、`vmagent_remotewrite_packets_dropped_total` +0、`vmagent_remotewrite_samples_dropped_total` +19037，所以是第三行讓它響的。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue] 約 95 秒包含觀測端的延遲（scrape 15 秒、查詢的 latency offset 30 秒、group interval 30 秒）與每 5 秒取樣的誤差；只做一次。<span class="at-chip at-ev-inferred">推論</span>（從實驗的設定推的，沒有分開量） 遠端恢復後到最後一筆取樣（約 60 秒）都還是 firing，解除沒有量到；算式看 5 分鐘的增量，最後一次增加後約 5 分鐘內不會解除。<span class="at-chip at-ev-inferred">推論</span>（只看了恢復後約 60 秒）
    - 這一輪的其他數字（和上一輪相近，不是同一輪）：第 177 筆（約 88 秒）開始收到 429，503 期間 204 有 176 筆、429 有 424 筆；`vmagent_remotewrite_samples_dropped_total` 增加 43938、`vmagent_remotewrite_push_failures_total` 增加 501；`pending_inmemory_blocks` 最大 161；export 裡沒有的 455 筆都是收到 429 的，收到 204 的 0 筆不見。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue]
    - `vmagent_remotewrite_samples_dropped_total` 會在三個地方增加：佇列被擋住而且要丟（`getEligibleRemoteWriteCtxs`）[^vmag-rw-drop-on-blocked]、推送失敗而且要丟[^vmag-rw-drop-on-push-fail]、stream aggregation 或 dedup 的輸出推不進去[^vmag-rw-drop-track-internal]。<span class="at-chip at-ev-code">讀碼</span> 沒有開 `-remoteWrite.disableOnDiskQueue` 時，第三個地方推不進去會被當成 `BUG`（程式碼寫 `tryPushInternal must return true if -remoteWrite.disableOnDiskQueue isn't set`），所以不會走到。<span class="at-chip at-ev-code">讀碼</span>[^vmag-rw-track-dropped-assert] lab 開著磁碟 queue 的三輪（kill、wipe、reject）裡，這個數在每一筆取樣都是 0。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue]

### 哪些看得到 {#queue-visible}

| 情況 | `MetaVMAgentDataDropped` | 官方規則 | 其他線索 |
|---|---|---|---|
| kill -9、OOM | 不會響：丟棄數沒有記這一段（lab 中 `packets_dropped_total` 一直是 0 <span class="at-chip at-ev-tested">實測</span>；`bytes_dropped_total` 只在 buffer 到上限時增加 <span class="at-chip at-ev-code">讀碼</span>） | `UncleanShutdown`：lab 約 74 秒 firing <span class="at-chip at-ev-tested">實測</span>；只說上次不是正常結束，而且只在啟動後 600 秒內成立 | `vm_app_prev_shutdown_unclean`、log 一行 warn、repo 的 `MetaVMUncleanShutdown` <span class="at-chip at-ev-tested">實測</span> |
| `metainfo.json` 不見 | 不會響 <span class="at-chip at-ev-tested">實測</span> | 沒有 | lab 中沒有任何線索 <span class="at-chip at-ev-tested">實測</span> |
| chunk 檔太小、長度頭壞掉 | 不會響 <span class="at-chip at-ev-tested">實測</span> | 沒有專門的規則 | log 的 error；`vm_log_messages_total{level="error"}` 裡 location 是 `persistentqueue.go` 的條目 <span class="at-chip at-ev-tested">實測</span> |
| 遠端回 400、409、415 | 會響：lab 中 400 開始後約 94 秒 firing <span class="at-chip at-ev-tested">實測</span> | `RejectedRemoteWriteDataBlocksAreDropped`，`for: 15m` | log 的 error；`vmagent_remotewrite_requests_total{status_code=…}` |
| Buffer 到上限 | 算式有涵蓋（沒有實測） | `PersistentQueueIsDroppingData`，`for: 10m` | — |
| `disableOnDiskQueue` 滿了 | 會響：lab 中 `vmagent_remotewrite_samples_dropped_total` 第一次增加後約 95 秒 firing（沒有 `for`） <span class="at-chip at-ev-tested">實測</span> | 沒有 <span class="at-chip at-ev-tested">實測</span> | `vmagent_remotewrite_samples_dropped_total`、`vmagent_remotewrite_queue_blocked`、推資料的一方收到 429 <span class="at-chip at-ev-tested">實測</span> |

表中的 lab 數字都來自上一節[^exp-vm-queue]。`UncleanShutdown` 的條件有 `time() - vm_app_start_timestamp < 600`（規則名稱的下一行）[^vm-rule-unclean-shutdown]，所以啟動超過 600 秒後它就不再成立。

## 這對 rule 代表什麼

- **資料會補回，rule 不會補判。**vminsert 停 400 秒時資料留在 vmagent 的 buffer，事後查同一段時間幾乎沒有缺口，但 rule 當下確實看不到資料，事後看圖會以為不該漏報。vmagent 自己停的那段則是 0 筆，沒有資料可補。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-faults][^exp-vm-up]
- **資料停止時 rule 不報錯。**條件型 alert 還會繼續 firing 約 6 分鐘才 resolved，因為 vmalert 的 instant 查詢會往回找 5 分鐘。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-faults][^vma-querystep]
- **`vmagent_remotewrite_pending_data_bytes` 會反映積壓**：lab 中 vminsert 停機時升到 1366 bytes（30 條 series，低流量）；門檻要依流量設定。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-faults]
- vmagent 停掉後，它寫進 VictoriaMetrics 的 `up` 不會變 0——lab 中停 300 秒，同一個 VictoriaMetrics 查到的 `up` 一直是最後一筆的 1，`up == 0` 沒有響；另一個 vmagent 抓它，約 43 秒看到 0。資料新鮮度的 heartbeat 約 143 秒不再 firing。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-up]
- **丟棄數是 0 不代表沒少資料。**被強制結束與 queue 檔案被清空這兩類，`vmagent_remotewrite_packets_dropped_total` 都不動，queue 檔案被清空時 `vm_persistentqueue_bytes_dropped_total` 也是 0；lab 中分別少了約 16.5–17.0 秒與約 60 秒的資料。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue] `vm_persistentqueue_bytes_dropped_total` 只在 buffer 到上限時增加[^vmag-q-drop-oldest]，被強制結束時也不會動。<span class="at-chip at-ev-code">讀碼</span> 要知道資料有沒有少，還是得靠每個關鍵 job 的資料新鮮度與事後比對。
- **補送的資料會晚到，也可能重複。**晚到的那段 rule 已經照沒有資料判過（見第一點）。重複的樣本在沒有設 dedup 的 VictoriaMetrics 上會留著。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-queue] 對 `count_over_time` 之類的算式有沒有影響，這裡沒有測。

所以 vmagent 卡片的第 1 級訊號是每個關鍵 job 一條資料新鮮度 heartbeat，而不是 vmagent 自己的 metric。
