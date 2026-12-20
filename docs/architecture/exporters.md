# Exporter 架構

資料庫 exporter 都是 pull 模型：**Prometheus 來抓的那一刻，exporter 才去查資料庫**，沒有快取。所以 scrape 有多慢，取決於資料庫當下回得多快，以及 exporter 怎麼安排這些查詢。

兩個 exporter 的 collector 都各開一條 goroutine，看起來是並行，**實際上被連線數卡住**。

以 mysqld_exporter v0.21.0、postgres_exporter v0.20.1 原始碼為準。<span class="at-chip at-ev-code">讀碼</span>

## 對照

| 項目 | mysqld_exporter | postgres_exporter |
|---|---|---|
| 每次 scrape 的連線 | 新建一個連線池，上限 `--exporter.max_open_connections`（預設 2）[^my-newinstance][^my-pool-default] | Collector 系統每次新建連線，**上限 1**[^pg-collect][^pg-maxopen] |
| Collector 執行 | 每個一條 goroutine，最多 2 個查詢同時跑[^my-scrapers-go] | 每個一條 goroutine，**實際上排隊**[^pg-goroutines][^pg-maxopen] |
| 查詢期限 | Prometheus 送來的 scrape timeout 減 `--timeout-offset`（預設 0.25s）；單一 collector 可設 `--exporter.query_timeout`[^my-offset][^my-querytimeout] | `--collection-timeout`，**預設 1m**，比一般的 scrape_timeout 長[^pg-timeout-flag][^pg-timeout] |
| 錯誤指標 | `mysql_up`、`mysql_exporter_collector_success` | 兩套：舊架構的 `pg_up`、`pg_exporter_last_scrape_error`，新架構的 `pg_scrape_collector_success`，互不相通 |
| 多 target（`/probe`） | 支援；連線池依每個 scrape 請求建立，同時抓的 target 越多連線越多 | 支援；`/probe` 沒有逾時[^pg-probe] |

## mysqld_exporter {#mysqld-exporter}

- 每次 scrape 先連資料庫。連不上時 `mysql_up` 變 0，**所有 collector 的結果整組消失**，不是變成 0。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql][^my-up]
- 期限是 Prometheus 送來的 scrape timeout 減 `--timeout-offset`（預設 0.25s），所以 exporter 比 Prometheus 早 0.25 秒放棄。資料庫停機時 scrape 耗時正好是 timeout 減 0.25s，`up` 仍是 1。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql]
- 資料庫活著、只有一個 collector 慢到期限時，exporter 照樣在期限回應，只有那個 collector 失敗，見下表的「期限」。
- 連線池預設 2 條。一個慢 collector 佔住一條時，其他 collector 用另一條；兩個慢的同時佔住兩條時，其他的才要等，見下表的「連線池」。[^my-pool-default]
- 權限不足時只有對應的 collector 失敗，其他照常；有些 collector（如 processlist）權限不足也回報成功，只是數字偏低。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql]

### 實驗量到的行為 {#mysqld-exporter-behavior}

下表都是 MariaDB 11.4.13、mysqld_exporter v0.21.0、單機、空表量到的。前九列是第二輪，每種情況 5 或 10 次。最後三列是第三輪：資料目錄在 tmpfs、2000 張空表（另有 50 張的對照）、38 個 collector 全開，每種情況 5 次。MySQL 8.4.7 沒有量這些。慢的 collector 是 lab 裡可控制的 heartbeat 查詢（`SLEEP` 或純計算）。

| 主題 | 行為 | 證據 |
|---|---|---|
| 連線池 | 每個請求自己一組連線，最多 `--exporter.max_open_connections` 條（預設 2）。heartbeat 慢 3 秒時：2 條或 4 條，其他五個 collector 都小於 0.5 秒；1 條時 10 次有 9 次其他 collector 也等到約 3 秒。heartbeat 與 `auto_increment.columns`（2000 張表）兩個同時慢時：2 條，10 次都有其他 collector 至少 0.3 秒；4 條，都小於 0.3 秒 | <span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-2] e1–e4 |
| duration 的意思 | `mysql_exporter_collector_duration_seconds` 含等連線的時間：連線池 1 條時，自己的查詢很快的 collector 也報約 3 秒。`collector="connection"` 那一筆每次都小於 0.1 秒 | <span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-2] e1、e3、e5 |
| 期限 | 標頭 `X-Prometheus-Scrape-Timeout-Seconds` 3、heartbeat `SLEEP` 8 秒：5 次都在 2.6 到 3.2 秒之間回應，HTTP 200、`mysql_up` 1。heartbeat 的 `collector_success` 是 0，log 是 `context deadline exceeded`；其他五個是 1，metric 都在 | <span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-2] f1、f2、f3 |
| 被放棄的查詢 | exporter 回應時，查詢還在資料庫裡跑。`SLEEP` 的查詢在請求開始後 4.0 到 6.5 秒之間消失。純計算的查詢（直接跑的中位數 6.660 秒）跑到結束：5 次最後一次看到它，都在請求開始後 0.8 倍那個時間以後。伺服器怎麼發現客戶端斷線，沒有驗證 | <span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-2] f4、f5、f6 |
| 不設期限的兩種情況 | 不帶標頭；或 `--timeout-offset` 大於等於標頭（3 對 3，log 有 timeout offset 的錯誤行）。兩種都等查詢跑完：`SLEEP` 8 秒時 5 次都至少 6 秒，heartbeat 成功 | <span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-2] f7、f8 |
| 等鎖 | 每條連線先送 `SET lock_wait_timeout = 2`。另一條連線用 `LOCK TABLES … WRITE` 鎖住 heartbeat 讀的表時，heartbeat 5 次都在約 2 秒失敗，錯誤是 `Lock wait timeout exceeded` | <span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-2] f9、f10 |
| `collect[]` | 只能在啟動旗標開了的 collector 裡挑。不認得的名稱、認得但沒開的名稱都被忽略，不報錯：只寫這種名稱時等於沒帶 `collect[]`；和開著的名稱一起寫時只跑開著的。只測了 `/metrics`，沒有測 `/probe` | <span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-2] g1–g5 |
| 同時的請求 | 連線池 2 條、兩個請求同時到時，exporter 帳號最多 4 條連線（每 0.5 秒讀一次）。帳號 `MAX_USER_CONNECTIONS` 3 時，5 次都有 collector 失敗（`max_user_connections` 錯誤），回應仍是 HTTP 200、`mysql_up` 1。連線池改成 1 條，兩個請求都成功 | <span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-2] h1–h7 |
| 部分失敗 | 38 個 collector 全開時有 6 個失敗（各自的原因見[分類總表](mariadb-monitoring.md#mq-table)的「在基準版本上」一欄），5 次都是 HTTP 200、`mysql_up` 1。`up`、`mysql_up` 看不出 collector 失敗，要看 `mysql_exporter_collector_success` | <span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-2] a1 |
| 回應的大小 | 2000 張空表、38 個全開時，一次 124464～124480 個 sample。不壓縮 13269788～13275061 位元組；帶 `Accept-Encoding: gzip` 收到 541820～541986 位元組。每個 sample 平均 106.6 位元組。單獨抓時位元組數最大的是 `perf_schema.tablelocks`（4090812）。`perf_schema` 四個每表的 collector（`tablelocks`、`indexiowaits`、`file_instances`、`tableiowaits`）單獨抓加起來 10240734 位元組，是全部一起抓的 77.2% | <span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-3] z1–z4、z11、z12 |
| exporter 的記憶體 | 全部一起抓、不壓縮 5 次的 RSS：2000 張時 16.1／112.7／111.5／141.8／142.3 MiB，50 張時 16.1／20.5／22.2／22.0／22.7 MiB。RSS 是組回應時讀的值。2000 張那一級結束時，容器的 `memory.peak` 是 136.4 MiB（上限 256 MiB），這一級每一次抓取都是 HTTP 200。沒有試超過上限的情況 | <span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-3] z5–z7 |
| exporter 的 CPU | 一次全部一起抓，exporter 自己用的 CPU：2000 張時 0.91／0.85／0.83／0.78 秒，50 張時 0.08／0.07／0.07／0.08 秒。2000 張時配置 116.1／117.2／116.7／115.9 MiB。這些是相鄰兩次回應裡 `process_cpu_seconds_total`、`go_memstats_alloc_bytes_total` 的差，主要是前一次抓取用的量 | <span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-3] z8–z10 |

要把慢的 collector 移到另一個 job 時，做法見 [MariaDB：怎麼拆 job](mariadb-monitoring.md#split-job)。拆之前估每個 collector 送幾條 series，見 [MariaDB：估 series 數](mariadb-monitoring.md#split-series)。

## postgres_exporter {#postgres-exporter}

- Collector 系統每次 scrape 新建**一條**連線，所有 collector 的 goroutine 共用它，實際上一個接一個執行。**一個慢查詢會拖住全部**，總耗時是所有查詢相加。[^pg-maxopen][^pg-goroutines]
- `--collection-timeout` 預設 1m。資料庫主機不回應時，一次 scrape 要 17–30 秒以上，Prometheus 先放棄，`up` 變 0、所有 `pg_*` 消失。<span class="at-chip at-ev-tested">實測</span>[^exp-pg]
- 舊架構（`pg_up`、自訂 queries）會重用既有連線。把 exporter 帳號改成 NOLOGIN 時，`pg_up` 仍是 1，新架構的 collector 結果卻整組消失。<span class="at-chip at-ev-tested">實測</span>[^exp-pg]
- 沒有 `pg_monitor` 時多數 collector 仍回報成功，但看不到別人的 session：跑了 20 秒的交易顯示成 0。<span class="at-chip at-ev-tested">實測</span>[^exp-pg]

## 這對 rule 代表什麼

1. **`*_up == 0` 不夠。**Exporter 停機或卡住時 `*_up` 會消失，要搭配 `up == 0` 與 `absent`。
2. **Collector 結果可能整組消失。**要有 `up == 1 unless on(job, instance) <collector_success>`。
3. **Exporter 的期限要比 `scrape_timeout` 短**，否則 Prometheus 先放棄，看起來像 exporter 掛了。見[契約](../contracts.md#exporter-deadline)。
4. **成功不代表看得到資料。**權限、版本、extension 不對時，collector 回報成功卻沒有資料或數字偏低。

這四點對任何 exporter 都成立，已整理成每張 target 卡都要回答的問題，見[元件卡總覽](../components/index.md)。
