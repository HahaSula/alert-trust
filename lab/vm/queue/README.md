# vmagent 的磁碟 queue：什麼時候會少一段資料、看不看得到

**回答什麼**：遠端寫不進去時，vmagent 把資料留在記憶體與 `-remoteWrite.tmpDataPath` 的磁碟 queue。這個 lab 看哪幾種情況下，已經對寫入端回 204 的資料最後還是不見、不見的是哪一段，以及 log、metric、repo 的 `rules/victoriametrics/meta.yml` 與官方規則看不看得到：正常關閉（SIGTERM）與 kill -9、queue 的檔案不對（`metainfo.json` 不見、chunk 檔比 writer offset 小、block 的長度頭壞掉）、遠端回 503／400／409、`-remoteWrite.disableOnDiskQueue`。實驗參考：`exp-vm-queue`（`catalog/refs.d/vm-queue.yaml`）。

**結論**（VictoriaMetrics single、vmagent、vmalert v1.155.0；被測 vmagent 只設 `-remoteWrite.url` 與 `-remoteWrite.tmpDataPath`，`vmagent_remotewrite_queues` 是 32；每 0.5 秒寫一筆，「不見幾筆」換算成筆數 × 0.5 秒；其他秒數是 monotonic；每個情境的回數見「限制」）：

| 情境 | 結果 |
|---|---|
| SIGTERM（遠端回 503 60 秒後），2 回 | 收到 204 的寫入 **0 筆不見**；停止後檔案 queue 變大（還在記憶體與 worker 手上的 block 寫進檔案）；重啟後 `vm_app_prev_shutdown_unclean` 0 |
| kill -9（遠端回 503 60 秒後），3 回 | 每回不見 33–34 筆（約 16.5–17 秒）：**503 開始後最前面的約 32 筆**（K2 是 31 筆加上旁邊 1 筆）與停止前最後 1–2 筆；32 和 queue 數相同。停止前 `pending_inmemory_blocks` 是 0、檔案 queue 有資料，檔案裡的那段重啟後補送了；重啟後 `vm_app_prev_shutdown_unclean` 1，log 一行 warn `Previous shutdown was unclean…`；官方 `UncleanShutdown`、repo 的 `MetaVMUncleanShutdown` 約 74 秒 firing |
| kill -9（遠端正常），2 回 | 不見 2 筆與 0 筆（停止前最後約 1 秒）；重啟後另有一行 persistentqueue 的 warn（chunk 檔比 writer offset 大） |
| kill -9 之後的重複 | K3 那一回中段的 56 個序號在 export 裡出現不只一次（55 個出現 3 次）：H1、H2 停止前 `bytes_pending` 是 0，但 `metainfo.json` 的 WriterOffset − ReaderOffset 大於 0，推論是 metainfo 落後、重啟時重送已送過的 block |
| W1 刪掉 `metainfo.json`（手動） | queue 被清空，503 那 60 秒收到 204 的 120 筆全部不見；**log 沒有任何 error 或 warn**，`vm_log_messages_total` 也沒有；dropped counter 0 |
| W2 chunk 檔截成一半（手動） | 兩行 error（`…is smaller than the writer offset…; removing the file`、`cannot open persistent queue … cleaning it up and trying again`），queue 被清空，120 筆全部不見；dropped counter 0；`vm_log_messages_total{level="error"}` 有這兩個 location |
| W3 長度頭改成 `0xFF`×8（手動） | 一行 error（`skipping corrupted … too big block size…`），這個 chunk 剩下的全部略過，120 筆全部不見；dropped counter 0；`vm_log_messages_total{level="error"}` 有這個 location |
| 遠端回 503 90 秒 | 重試、不丟：`retries_count_total` +192、`requests_total{status_code="503"}` +224、`packets_dropped_total` 不變；log 每個 503 一行 error（`… re-sending the block in …`，224 行）。但切回 ok 後 30 秒內 gate 收到 0 個請求（worker 還在重試的等待裡），接著 R2 回 400，**這批資料被送出去時被拒收**，R1 的 180 筆最後都不見 |
| 遠端回 400 90 秒 | 先 zstd、之後改用 snappy：log 有 260 行 info `… Re-packing the block to Prometheus remote write and retrying.`（和 gate 收到的 zstd 請求數相同）與 1 行 info `… Downgrading protocol from VictoriaMetrics to Prometheus remote write for all future requests.`，之後送到 ok 與 409 的請求都是 snappy；block 被丟，`packets_dropped_total` +419，log `was rejected (skipping the block)` 18 行；這段 180 筆有 179 筆不見；`MetaVMAgentDataDropped` 約 94 秒 firing |
| 遠端回 409 90 秒 | block 被丟，`packets_dropped_total` +177，不重試；180 筆有 179 筆不見 |
| 官方規則（看了約 495 秒） | `RejectedRemoteWriteDataBlocksAreDropped`（`for: 15m`，約 210 秒 pending）、`TooManyRemoteWriteErrors`（`for: 15m`，約 90 秒 pending）只到 pending；`alerts-vmagent.yml` 16 條裡有 6 條用到的 metric 在這個 lab 沒有 series |
| `-remoteWrite.disableOnDiskQueue`，遠端回 503 300 秒 | `pending_inmemory_blocks` 到 161 後，約 90 秒 `queue_blocked` 變 1，寫入改回 **429**；自己 scrape 的被丟（`samples_dropped_total` +43188）；收到 204 的 0 筆不見；官方兩個規則檔沒有一行用 `samples_dropped`、`push_failures`、`queue_blocked`，vmalert-obs 只有 pending（含官方 `TooManyWriteErrors`） |
| 同上，`MetaVMAgentDataDropped` 加上 `samples_dropped_total` 之後再跑一輪（nodisk-rule） | `samples_dropped_total` 在 503 開始後約 90 秒第一次增加，約 95 秒後 `MetaVMAgentDataDropped` **firing**（沒有 `for`，第一次出現就是 firing）；那時 `persistentqueue_bytes_dropped`、`packets_dropped` 都是 +0、`samples_dropped` +19037，是第三行讓它響的；遠端恢復後約 60 秒（輪結束）還沒解除（`increase[5m]`）。其他和 nodisk 相近：429 從第 177 筆開始、`samples_dropped_total` +43938、`push_failures_total` +501、收到 204 的 0 筆不見 |

- kill -9 時不見的除了最後一兩筆，還有 503 開始後最前面的一段，筆數和 queue 數相同；檔案 queue 裡的資料沒有不見。推論是那一段在記憶體裡重試的 block（每個 worker 一個），沒有分開驗證。
- 檔案狀態不對時（W1–W3）丟掉的資料沒有任何 dropped counter；W1 連 log 都沒有，W2、W3 只有 error log 與 `vm_log_messages_total`。
- 503 本身不丟資料，但恢復後要等 worker 的重試等待結束才送；這段期間遠端改回 400／409，留在 queue 裡的資料就被當成拒收丟掉。

## 怎麼跑

需要 Docker（compose v2）與 host 上的 python3（只用標準函式庫）。Host port 20140–20145，compose project `at-vm-queue`。

```bash
cd lab/vm/queue
python3 run.py kill        # 約 13 分
python3 run.py wipe        # 約 11 分（每個情境一組新的容器）
python3 run.py reject      # 約 10 分
python3 run.py nodisk      # 約 7 分；nodisk128 是同樣步驟、被測 vmagent mem_limit 128m（這次不需要，沒有跑）
python3 run.py nodisk-rule # 約 7 分；和 nodisk 同樣的步驟與秒數，在 MetaVMAgentDataDropped 加上 samples_dropped_total 之後跑，結果另存成 nodisk-rule.jsonl
python3 summarize.py > results/run-YYYYMMDD.md
```

一次只跑一輪；結束時（含中途失敗）`docker compose down -v`，中斷時手動跑 `docker compose -p at-vm-queue --profile main --profile nodisk down -v`。每一步開始前 driver 檢查前提（例如動檔案前 `metainfo.json` 的 WriterOffset − ReaderOffset 大於 0），不成立就停下這一輪。

| 服務 | 映像 | port | 說明 |
|---|---|---|---|
| `vm` | `victoriametrics/victoria-metrics:v1.155.0` | 20140 | 遠端；`-retentionPeriod=1d`；`mem_limit` 384m |
| `gate` | `python:3.12.7-alpine` | 20141 | `gate.py`：`GET /mode?set=ok\|503\|400\|409` 切模式；ok 把請求原樣轉給 `vm`，其他直接回那個狀態碼；`GET /stats` 各模式、各 Content-Encoding 的請求數 |
| `vmagent`（profile main） | `victoriametrics/vmagent:v1.155.0` | 20142 | 被測：`-remoteWrite.url=http://gate:8000/api/v1/write -remoteWrite.tmpDataPath=/queue`，其餘預設；不設 CPU 限制；`/queue` 是 named volume |
| `vmagent-nodisk`（profile nodisk） | 同上 | 20142 | 同上加 `-remoteWrite.disableOnDiskQueue`、`-promscrape.config`（scrape 自己，5s）；網路別名 `vmagent` |
| `helper` | `python:3.12.7-alpine` | — | `sleep infinity`；同一個 `/queue`；列出、讀、改檔（只在被測 vmagent 停著時改） |
| `vm-obs`、`vmagent-obs` | 同上 | 20143、20144 | `scrape_interval` 15s 抓被測的 vmagent（job `vmagent`），寫進 `vm-obs` |
| `vmalert-obs` | `victoriametrics/vmalert:v1.155.0` | 20145 | 查 `vm-obs`，`-notifier.blackhole`；唯讀掛 repo 的 `rules/victoriametrics/meta.yml` 與照抄的官方 `rules-official-vmagent.yml`、`rules-official-health.yml`（v1.155.0 的 `deployment/docker/rules/alerts-vmagent.yml`、`alerts-health.yml`，沒有改動） |

| 輪 | 代號 | 做什麼 |
|---|---|---|
| kill | S1、S2／K1–K3／H1、H2 | 同一組容器連做 7 回：gate=ok 20 秒 → 503 60 秒（H 是 ok）→ 用 `helper` 記 `metainfo.json` 與 chunk 檔、記記憶體 → `docker compose stop -t 30`（S）或 `kill -s SIGKILL`（K、H）→ 5 秒後再記檔案 → `start`、gate=ok → 等 `pending_data_bytes` 是 0 再 20 秒 |
| wipe | W0–W3 | 各自一組容器：ok 20 秒 → 503 60 秒 → `stop -t 30` → 動檔案（W0 不動、W1 刪 `metainfo.json`、W2 chunk 檔截成一半、W3 reader offset 位置的 8 byte 改成 `0xFF`）→ gate=ok、`start` → 60 秒 |
| reject | R0–R4 | ok 60 秒 → 503 90 秒 → ok → 30 秒 → 400 90 秒 → ok → 30 秒 → 409 90 秒 → ok → 觀察到 R1 開始後滿 480 秒 |
| nodisk | N1 | ok 30 秒 → 503 300 秒 → ok 60 秒 |
| nodisk-rule | N1 | 同 nodisk；vmalert-obs 載入的 `meta.yml` 裡 `MetaVMAgentDataDropped` 多了 `samples_dropped_total` 那一行 |

### 怎麼量

- 寫入：driver 在 host 上每 0.5 秒（monotonic）`POST /api/v1/import/prometheus` 一筆 `queue_probe` 到被測 vmagent，值是序號、時間戳是 host 的現在；每一筆記 HTTP 狀態碼（連不上記 null），不重送。
- 比對：每輪（wipe 是每個情境）最後先停止寫入、等 `pending_data_bytes` 是 0、再等 15 秒，用 `vm` 的 `/api/v1/export` 取回所有值，和收到 204 的序號比對（用值比）。「不見」是收到 204 但 export 裡沒有；位置是「從 503 開始算的第幾筆」（gate 切到 503 後的第一個請求是第 1 筆）。export 一定要等寫入停了才做：試跑時在寫入還在進行時 export，最後約 4 秒還查不到的寫入被誤算成不見。
- 取樣：每 5 秒（monotonic）讀被測 vmagent 的 `/metrics`（`pending_data_bytes`、`pending_inmemory_blocks`、`vm_persistentqueue_bytes_pending`、兩個 persistentqueue dropped counter、`packets_dropped_total`、`retries_count_total`、`requests_total`、`samples_dropped_total`、`push_failures_total`、`queue_blocked`、`vm_app_prev_shutdown_unclean`）、容器狀態、gate 的模式與 `/stats`、vmalert-obs 的 `/api/v1/alerts`，寫成 `results/<輪>.jsonl`。
- log：每次啟動前記下 log 行數，之後取新增的行；每輪結束前把被測 vmagent 的 log 存成 `results/vmagent-<輪>.log`（只留含 `error|warn|fatal|panic|unclean|persistent|metainfo|chunk|corrupt|skipping|removing|rejected` 的行，IPv4 換成 `<ip>`）。
- 官方規則：reject 輪在 R0 與 R4 從照抄的 `alerts-vmagent.yml` 取出每條 expr，對 `vm-obs` 做 instant 查詢，並查每個 metric 在 job `vmagent` 有沒有 series。
- 時鐘：這台機器的牆上時鐘會跳（這次多半是單筆往回約 10 秒、下一筆跳回來，另有往前 1–3 秒）。排程與所有「幾秒」都用 `time.monotonic()` 或筆數 × 0.5 秒；結果檔開頭有每輪跨到的跳動次數。

## 結果

完整的表、log 原句與逐筆變化在 `results/run-20261209.md`（由 `summarize.py` 從五個 jsonl 產生）。

| 輪 | 主要數字 |
|---|---|
| kill | 不見：S1 0、S2 0、K1 33、K2 33、K3 34、H1 2、H2 0 筆；K 的開頭一段 32、31、32 筆；重啟後 unclean：S 0，K、H 1；K3 的序號有 56 個重複 |
| wipe | 503 那 60 秒收到 204 的 120 筆：W0 0 筆不見，W1、W2、W3 都 120 筆不見；啟動後 error log：W0 0、W1 0、W2 2、W3 1 行；dropped counter 都是 0 |
| reject | R1 180 筆、R2 179 筆、R3 179 筆不見；`packets_dropped_total` R1 +0、R2 +419、R3 +177；R2 的 log：Re-packing 260 行、Downgrading 1 行；`MetaVMAgentDataDropped` firing，官方兩條 `for: 15m` 只到 pending |
| nodisk | 約 90 秒 `queue_blocked` 1；429 從第 176 筆開始；收到 204 的 0 筆不見，收到 429 的 448 筆不在 export |
| nodisk-rule | 約 90 秒 `queue_blocked` 1；429 從第 177 筆開始；收到 204 的 0 筆不見，收到 429 的 455 筆不在 export；`MetaVMAgentDataDropped` 在 `samples_dropped_total` 第一次增加後約 95 秒 firing |

## 限制

- 流量極低：每秒 2 筆、一個 series，block 很小（log 裡是 47–54 bytes），queue 只有幾 KB。「不見幾筆」不能直接外推成正式流量下的資料量，只說明哪一段會不見；開頭那一段的筆數和 queue 數相同，在正式流量下一個 block 裡有很多筆。
- 遠端不通是用回 503 的轉送器做的，不是真的斷線、逾時或 DNS 失敗。
- 回數：S 2 回、K 3 回、H 2 回；W0–W3、R1–R3 各一次；N1 在 nodisk 與 nodisk-rule 各一次。
- W1–W3 的檔案狀態是**手動做出來的**（被測 vmagent 停著時用 `helper` 改），用來看 vmagent 遇到這種狀態會怎樣；這種狀態實際上怎麼產生沒有重現（官方 changelog 的 v1.148.0 記了兩個會造成 writer offset 超前的原因已修正）。只有一個 chunk 檔、reader 與 writer 在同一個檔。chunk 檔名是起點 offset 的 16 位大寫十六進位（這次都是 `0000000000000000`），檔內位置＝offset − 起點，和看到的一致。
- reject 輪照固定順序做：R1 的資料不見是 R1 之後 30 秒還沒送出、接著被 R2 的 400 拒收，不是 503 本身丟的；恢復後要等多久才重送沒有單獨量。
- `-remoteWrite.maxDiskUsagePerURL` 超過時丟最舊資料（最小值約 512MiB）與磁碟寫滿都沒有測；`vm_persistentqueue_*_dropped_total` 整個 lab 都是 0。
- 只測 VictoriaMetrics single 當遠端；cluster、多個 `-remoteWrite.url`、`-remoteWrite.shardByURL` 沒有測。
- 觀測端 alert 的秒數來自每 5 秒一筆的取樣，誤差約 ±5 秒；`vm-obs` 每 15 秒 scrape，看到的值比被測端晚。wipe 輪每個情境只看了約 60 秒，而且包含前面 503 那 60 秒的影響（重試、error log）。
- 時鐘：牆上時鐘會跳，所有秒數用 monotonic 或筆數換算；寫入的時間戳是牆上時間，所以比對只用值。
