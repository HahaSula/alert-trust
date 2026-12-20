# MariaDB：監控查詢讀哪裡

mysqld_exporter 每個 collector 送的 SQL，在 MariaDB 裡依序讀哪些元件、工作量跟什麼成正比、拿哪些別的工作也要的鎖、送出的 series 數跟什麼成正比。圖上方框的位置和[內部元件地圖](mariadb.md)相同；有數字的是讀到的元件。

- 依據是兩個版本的原始碼：mysqld_exporter v0.21.0（送什麼、series 數）與 MariaDB 11.4.13（資料庫裡做什麼）。
- 每一句話的依據怎麼看：同[內部元件地圖](mariadb.md)開頭的說明。
- 同一個 exporter 接 MySQL 8.4.7 時資料庫裡做什麼，見 [MySQL：監控查詢讀哪裡](mysql-monitoring.md)；兩邊不一樣的地方整理在[那一頁最後一節](mysql-monitoring.md#vs-mariadb)。
- scrape 太慢、想把慢的 collector 移到另一個 job 時，看最後一節[怎麼拆 job](#split-job)。

<!-- component-map-monitor: mariadb -->

## 怎麼拆 job {#split-job}

### 什麼時候要拆 {#split-when}

d（scrape 耗時）接近或超過 S（`scrape_interval`）時。判斷與其他選項見[平常 < 5 秒、偶爾超過時](../tools/baseline.md#occasional-slow)。

### 哪些 collector 移出去 {#split-which}

看上面[分類表](#mq-table)的「建議」一欄：留在主要的 job、移到間隔較長的 job、平常不開。

### 做法 {#split-how}

| 步驟 | 做什麼 | 依據 |
|---|---|---|
| 1. 開 collector | exporter 的啟動旗標（`--collect.<名稱>`）開兩個 job 會用到的全部 collector。兩個 job 各自用 `params: collect[]` 列自己要的，例子在表下面 | <span class="at-chip at-ev-tested">實測</span> MariaDB 11.4.13、mysqld_exporter v0.21.0、單機、空表：`collect[]` 只能在開了的 collector 裡挑（g1–g5）[^exp-mysql-collectors-2] |
| 2. 確認每個 job 跑了哪些 | 看 `mysql_exporter_collector_success` 的 `collector` label，依 `job` 分開數。打錯的名稱、沒開的名稱不會報錯：只寫這種名稱時等於沒帶 `collect[]`，會跑全部開著的 | <span class="at-chip at-ev-tested">實測</span> MariaDB 11.4.13、mysqld_exporter v0.21.0、單機、空表（g1–g5）[^exp-mysql-collectors-2] |
| 3. 連線數 | 兩個 job 會同時打同一個 exporter，連線數相加：連線池 2 條時兩個請求最多 4 條。exporter 帳號的 `MAX_USER_CONNECTIONS` 要夠；或把 `--exporter.max_open_connections` 改成 1，代價是同一個請求裡的 collector 一個一個跑，一個慢全部等 | <span class="at-chip at-ev-tested">實測</span> MariaDB 11.4.13、mysqld_exporter v0.21.0、單機、空表（h1、h7、e1）[^exp-mysql-collectors-2] |
| 4. 規則 | 讀搬走的 metric 的規則改 `job` 條件，視窗用新 job 的 S 重算（`fit_contracts.py --job-interval`，見[基準值](../tools/baseline.md#occasional-slow)的選項表）。exporter 自己的規則也要涵蓋新 job，見下一小節 | [job 名稱不符時規則回傳空](../guide/add-target.md#step-4) |
| 5. 慢 job 的 `scrape_timeout` | exporter 到期限就回應，但純計算的查詢在資料庫裡會跑完，不會因為 exporter 放棄而停 | <span class="at-chip at-ev-tested">實測</span> MariaDB 11.4.13、mysqld_exporter v0.21.0、單機、空表（f6）[^exp-mysql-collectors-2] |

步驟 5 沒有量：慢 job 的 S 比查詢短時，前一次留下的查詢會不會和下一次疊起來。

`scrape_configs` 的最小例子。S 與 τ 照[基準值的例子](../tools/baseline.md#occasional-slow) B 與 C；主要 job 的 `collect[]` 只列了幾個，實際照分類表「留在主要的 job」的那幾列：

```yaml
scrape_configs:
  - job_name: mariadb            # 主要的 job
    scrape_interval: 30s
    scrape_timeout: 15s
    params:
      collect[]:
        - global_status
        - global_variables
        - slave_status
        - info_schema.processlist
        - info_schema.innodb_metrics
        - info_schema.innodb_trx
    static_configs:
      - targets: ["db1:9104"]

  - job_name: mariadb-slow       # 間隔較長的 job
    scrape_interval: 60s
    scrape_timeout: 45s
    params:
      collect[]:
        - info_schema.tables
        - info_schema.schema_size
        - auto_increment.columns
        - info_schema.innodb_tablespaces
        - perf_schema.tableiowaits
        - perf_schema.indexiowaits
        - perf_schema.tablelocks
        - perf_schema.file_instances
    static_configs:
      - targets: ["db1:9104"]
```

S 拉到 2m 以上時，沒有 range 的規則在 lookback 內可能撐不過一次失敗，見基準值的例子 D。

### repo 裡受影響的規則 {#split-rules}

| 規則 | 讀什麼 | 拆完要改什麼 |
|---|---|---|
| `MariaDBAutoIncrementNearMax` | `mysql_info_schema_auto_increment_column`（`auto_increment.columns`） | `job` 改成慢 job；`for` 與視窗照慢 job 的 S 重算 |
| `MariaDBTableFragmented` | `mysql_info_schema_table_size`（`info_schema.tables`） | 同上 |
| `MariaDBCollectorFailed`、`MariaDBCollectorsMissing`、`MariaDBCollectorSlow`、`MariaDBScrapeNearTimeout`、`MariaDBExporterDown` 等 exporter 規則 | 寫死 `job="mariadb"` | 看不到慢 job：慢 job 的 collector 失敗、scrape 失敗都不會響。要複製一份給慢 job，或把條件改成兩個 job 都涵蓋；`MariaDBScrapeNearTimeout` 的門檻 8 秒是照 `scrape_timeout` 10s 定的，慢 job 要照自己的 τ 改 |
| `MariaDBCollectorSetShrunk` | 依 instance 數 `job="mariadb"` 的 collector | 主要 job 的 collector 變少，改完後約一小時內會成立。<span class="at-chip at-ev-inferred">推論</span>（從 `expr` 推的，沒有跑過） |

### table cache {#split-table-cache}

`table_open_cache` 小於表的數量時，三個讀表資訊的 collector 幾乎每抓一次都把全部的表重開一次；調大 cache 後不再發生，時間也降。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-2]

| 情況（MariaDB 11.4.13、mysqld_exporter v0.21.0、2000 張空表） | `info_schema.tables` | `info_schema.schema_size` | `auto_increment.columns` |
|---|---|---|---|
| `table_open_cache` 2000、`table_definition_cache` 400（預設）：每次單獨抓的 `Table_open_cache_overflows` 差值（第 1～5 次） | 5／2001／2001／2001／2001 | 2001／2001／2001／2001／2001 | 2168／2125／2125／2125／2125 |
| 同上，duration 中位數 | 183.8 ms | 154.3 ms | 739.9 ms |
| 兩個 cache 都調到 4000 並暖身後：`Table_open_cache_overflows` 差值 | 0（5 次） | 0（5 次） | 0（5 次） |
| 同上，duration 中位數 | 45.1 ms | 23.0 ms | 553.5 ms |

- 依據：b8、b9、b9t、b10。[^exp-mysql-collectors-2]
- 這會讓 `MariaDBTableOpenCacheOverflows` 讀的 `Table_open_cache_overflows` 一直增加：規則成立的原因可能是監控自己。
- MySQL 8.4.7 用預設的 cache（4000／2000）、2000 張表時，三個 collector 第 1 次的 `Opened_tables` 差值都少於 100（i5）。cache 比表少時的 MySQL 沒有量。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-2]

### 估 series 數 {#split-series}

拆 job 之前，先估每個 collector 會送幾條 series。每多一張表多幾條，跟表的樣子有關。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-3]

| 每多一張表，單獨抓多幾條（MariaDB 11.4.13、mysqld_exporter v0.21.0、單機、資料目錄在 tmpfs、空表、每個量 5 次） | `info_schema.tables` | `info_schema.innodb_tablespaces` | `auto_increment.columns` | `perf_schema.tableiowaits` | `perf_schema.indexiowaits` | `perf_schema.tablelocks` | `perf_schema.file_instances` |
|---|---|---|---|---|---|---|---|
| 一般的表：主鍵加一個次要索引（100 張） | 5 | 3 | 2 | 8 | 12 | 20 | 8.04 |
| 6 個索引的表：主鍵加 5 個次要索引（100 張） | 5 | 3 | 2 | 8 | 36 | 20 | 8.04 |
| 8 個分區的表：同一般的表，`PARTITION BY HASH(id) PARTITIONS 8`（50 張） | 5 | 24 | 2 | 8 | 12 | 20 | 40.08 |

- 依據：一般的表 s1、s7；6 個索引的表 s2、s3；8 個分區的表 s4、s5、s6。6 個索引那一列的 `perf_schema.file_instances`（8.04）只有量到的數字，沒有對應的假設。[^exp-mysql-collectors-3]
- `perf_schema.indexiowaits` 跟索引數走：2 個索引 12 條，6 個索引 36 條，都是每個索引 6 條（s1、s2）。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-3]
- `info_schema.innodb_tablespaces` 與 `perf_schema.file_instances` 在分區的表上變多（s4、s5）。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-3] 它們跟檔案數走、每個分區一個檔。<span class="at-chip at-ev-inferred">推論</span>
- 每個 binlog 檔讓 `perf_schema.file_instances` 多 8 條：100 個檔時 1656 條，1000 個檔時 8856 條，多 7200（l5、l6）。`binlog_size` 不論幾個檔都是 3 條（l1）。binlog 檔都是 `FLUSH BINARY LOGS` 產生的小檔。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-3]
- 表被寫入過之後，`perf_schema.indexiowaits` 會再變多：10 張表寫入後多 86 條，再 90 張寫入後多 726 條（d6）。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-3]
- `info_schema.schema_size` 每個 schema 1 條（s8）。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-3]

### 表裡有資料時 {#split-data}

上一節的 250 張表裡，先讓 10 張一般的表各有 200,000 列，再讓其餘 90 張一般的表各有 1,000 列。每張都 `ANALYZE TABLE` 過，抓的時候沒有寫入。八個讀表的 collector 的時間和全空時差不多：七個的中位數多不到 5ms，`auto_increment.columns` 多不到 15ms，全部一起抓的經過時間多不到 50ms（d1–d4）。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-3]

| 單獨抓的 duration 中位數（ms；MariaDB 11.4.13、mysqld_exporter v0.21.0、單機、資料目錄在 tmpfs、每個量 5 次） | 全空 | 10 張有資料 | 100 張有資料 |
|---|---|---|---|
| `info_schema.tables` | 6.0 | 6.9 | 7.3 |
| `info_schema.schema_size` | 2.8 | 2.8 | 3.1 |
| `auto_increment.columns` | 51.6 | 52.8 | 54.4 |
| `info_schema.innodb_tablespaces` | 6.6 | 6.3 | 7.0 |
| `perf_schema.tableiowaits` | 2.3 | 2.8 | 2.4 |
| `perf_schema.indexiowaits` | 6.1 | 7.7 | 8.2 |
| `perf_schema.tablelocks` | 5.7 | 5.3 | 5.3 |
| `perf_schema.file_instances` | 4.6 | 5.2 | 6.4 |
| 全部一起抓的經過時間中位數（秒） | 0.160 | 0.173 | 0.197 |

- 依據：d1–d5。`info_schema.tables`、`info_schema.schema_size`、`auto_increment.columns`、`info_schema.innodb_tablespaces` 的 sample 數三個狀態都一樣（d5）。[^exp-mysql-collectors-3]
- 資料都在記憶體裡（tmpfs、buffer pool），抓的時候沒有寫入。資料在真的磁碟上、有持續寫入時沒有量。

### 交易很多時 {#split-transactions}

100 或 500 條連線各自 `BEGIN` 後更新自己那一列，然後閒著。最後一級再加 50 條連線，等其中一列的鎖。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-3]

| 單獨抓的 duration 中位數（ms；MariaDB 11.4.13、mysqld_exporter v0.21.0、單機、資料目錄在 tmpfs、每個量 5 次） | 沒有額外連線 | 100 筆開著的交易 | 500 筆 | 500 筆加 50 條等鎖 | sample 數（四個級別） |
|---|---|---|---|---|---|
| `info_schema.innodb_trx` | 0.4 | 0.6 | 0.8 | 0.8 | 0／2／2／4 |
| `engine_innodb_status` | 0.4 | 1.9 | 7.5 | 9.3 | 一直是 1 |
| `info_schema.processlist` | 0.9 | 2.3 | 7.4 | 7.7 | 0／4／4／6 |
| `sys.user_summary` | 4.1 | 6.9 | 16.2 | 17.0 | 30／40／40／40 |
| `global_status` | 4.2 | 4.1 | 4.4 | 4.0 | 536 |
| `info_schema.innodb_metrics` | 1.3 | 1.3 | 1.4 | 1.3 | 45 |
| 全部一起抓的經過時間中位數（秒） | 0.195 | 0.209 | 0.207 | 0.200 | — |

- 依據：t1、t3、t5、t6、t7、t10、t11、t12、t13、t14、t16。[^exp-mysql-collectors-3]
- `engine_innodb_status` 的時間隨交易數變長，輸出卻一直只有 1 條 series（t5、t6、t7）。500 筆加 50 條等鎖時，5 次都小於 50ms，最大 10.6ms（t8）。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-3]
- `info_schema.innodb_trx` 在四個級別都小於 10ms（t3）。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-3]
- 50 條連線等鎖時，`mysql_global_status_innodb_row_lock_current_waits` 讀到 50（t15）。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-3] `MariaDBRowLockWaits` 讀的就是這個值，看鎖不需要 `engine_innodb_status`。
- 會不會拖慢別的連線：一條連線連續做單列更新，同時連續單獨抓某個 collector。500 筆交易加 50 條等鎖時，連續抓 `engine_innodb_status` 的更新迴圈比連續抓 `global_status` 的慢 9.2%（u3）。換算每抓一次 1.95ms（u5）。每一次抓取本身最大 17.8ms（u6）。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-3]
- 但是沒有交易時，連續抓任何一個 collector 也讓更新迴圈慢 14.0%～24.4%（u1）。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-3] 這時 `engine_innodb_status` 那種做法也比 `global_status` 那種做法慢 9.1%，預期「差不到 8%」的那條假設不成立。所以這個實驗分不出那 9.2% 是不是鎖造成的。下一小節改用每一筆更新的延遲來量。<span class="at-chip at-ev-inferred">推論</span>
- 同樣 500 筆交易加 50 條等鎖時，連續抓 `info_schema.innodb_trx` 沒有比連續抓 `global_status` 慢：更新迴圈的中位數 2.466 秒對 2.688 秒（u4）。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-3] 這是一個接一個抓，讀的是快取，見[下一小節](#split-locks)。<span class="at-chip at-ev-inferred">推論</span>
- 這裡是一個做完馬上抓下一個，每回迴圈裡抓 123–230 次。平常的抓取間隔遠比這長。

### 抓的時候拿的鎖擋別人多久 {#split-locks}

一條連線在更新迴圈裡做 64,125 次單列更新（各自 commit），每一筆花多久在伺服器裡量。同時一個執行緒單獨抓某個 collector：「連續抓」是一個做完馬上下一個，「隔開抓」是每次抓完等 0.15 秒。每種做法 5 回。有交易的級別是 500 筆開著的交易加 50 條等鎖的連線，和上一小節最後一級相同。`lock_sys` 那把 latch 用另外起的資料庫量，只開 `wait/synch/rwlock/innodb/lock_latch` 這一個 performance_schema instrument。MariaDB 11.4.13、mysqld_exporter v0.21.0、單機、資料目錄在 tmpfs。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-4]

| 做法 | 有交易時每抓一次，花超過 1000 微秒的更新（筆） | 沒有交易時 | latch 每抓一次多拿（次） | latch 的等待每抓一次多（毫秒） | 單次最長的等待（毫秒，每一回） |
|---|---|---|---|---|---|
| 連續抓 `engine_innodb_status` | 0.97（w2） | 0.01（w5） | 1.15–1.16（w14） | 1.38（w16） | 2.03–3.35（w17） |
| 隔開抓 `engine_innodb_status` | 0.93，已扣掉對照（w8） | -0.04（w9） | 1.18–1.24（w14） | 1.42（w16） | 2.11–2.92（w17） |
| 連續抓 `info_schema.innodb_trx` | 0.00（w6） | — | 每一回只多 1 次（w13） | — | 中位數 0.019（w18） |
| 隔開抓 `info_schema.innodb_trx` | 0.97，已扣掉對照（w7） | 0.00（w9） | 1.14–1.18（w12） | 1.51（w16） | 1.73–4.75（w17） |
| `global_status`（連續與隔開） | 連續抓整回 0–4 筆，不是每抓一次（w4） | — | 0（w15） | — | 中位數 0.059／0.042（w18） |

- 「對照」是同一級別隔開抓 `global_status` 的筆數。「多拿」「多」是和同一回沒有人抓時比。沒有人抓時，單次最長等待的中位數是 0.026 毫秒（w18）。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-4]
- 有交易時，`engine_innodb_status` 每抓一次約有 1 筆更新花超過 1000 微秒；這些更新的微秒總和除以抓取次數是 1431.8 微秒（w2、w3）。同一回其他七種做法（沒有人抓、只抓 exporter 首頁、連續抓另外五個 collector）都不到它的一半（w4）。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-4]
- `info_schema.innodb_trx` 一個接一個抓時，latch 每一回只多拿 1 次，慢的更新也幾乎沒有（w6、w13）。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-4] 這是因為快取距上次讀取超過 0.1 秒才重抓，一直有人讀就只重抓第一次。<span class="at-chip at-ev-inferred">推論</span> 隔開抓才每次重抓，慢的更新和 `engine_innodb_status` 差不多（w7、w12）。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-4] 所以上一小節 u4 的結果是讀快取，不是平常的成本。<span class="at-chip at-ev-inferred">推論</span>
- 沒有交易時，兩個都量不到多出來的慢的更新（w5、w9）。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-4] performance_schema 那一段在沒有交易時另外記了 5 回，沒有事先寫定假設，只記錄：隔開抓 `info_schema.innodb_trx` 與 `engine_innodb_status`，每一回仍然多拿 19–22 次 latch；等待的總和每一回約 3.2–3.9 毫秒（3216567288–3878106408 皮秒），沒有人抓時約 3.5–3.9 毫秒（3485624208–3862936968 皮秒），在同一個量級。
- `global_status` 不碰這把 latch：多拿的次數每一回都是 0（w15）。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-4]
- 只抓 exporter 首頁、不查資料庫，更新迴圈總時間的中位數也比沒有人抓時長：2.741 對 2.473 秒（沒有交易）、2.778 對 2.503 秒（有交易）（w10、w11）。<span class="at-chip at-ev-tested">實測</span>[^exp-mysql-collectors-4] 所以迴圈總時間不拿來判斷鎖。<span class="at-chip at-ev-inferred">推論</span>
- 怎麼用這些數字：能搬到平常抓取間隔的只有「每抓一次」的數字。只量了 500 筆交易加 50 條等鎖這一個級別、一條更新迴圈、MariaDB 11.4.13。

### 這個實驗沒有回答什麼 {#split-limits}

- 有資料的表：資料在真的磁碟上、抓的時候有持續寫入、InnoDB 以外的引擎、schema 很多時。
- 很多交易：大交易、很多列的鎖、deadlock、並行的寫入負載。只量了 500 筆各鎖一列的交易與一條更新迴圈。
- 連續抓為什麼在沒有交易時也讓更新變慢：不查資料庫、只抓 exporter 首頁也會變慢（見[上面](#split-locks)）；抓取這一側的開銷和資料庫裡的開銷沒有分開量。
- 鎖的持有時間怎麼隨交易數變：只量了 500 筆交易加 50 條等鎖這一個級別。
- 複製連線的數量（`slave_status` 等）：沒有量。
- 真實負載下的鎖等待：只量了另一條連線 `LOCK TABLES` 的情況。
- 兩個 job 的查詢會不會在資料庫裡疊起來。
- `/probe`（多 target）模式：`collect[]` 只測了 `/metrics`。
- MySQL 上伺服器端讀哪些元件：這一頁的依據是 MariaDB 11.4.13 的原始碼。
