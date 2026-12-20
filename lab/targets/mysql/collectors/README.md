# mysqld_exporter 每個 collector 花多少、跟什麼成正比、連線池怎麼疊

小實驗：mysqld_exporter v0.21.0 的 38 個 collector 各自單獨抓要多久、有幾個 sample，隨表的數量、連線數、帳號數怎麼變；
一個或兩個慢的 collector 在連線池 1／2／4 條時怎麼拖到其他 collector；超過 `X-Prometheus-Scrape-Timeout-Seconds` 的期限時 exporter 回什麼、
資料庫那邊被丟下的查詢會不會繼續跑；`collect[]` 怎麼篩；同時幾個請求時資料庫看到幾條連線、帳號有連線上限時會怎樣；等鎖時 exporter 自己設的 `lock_wait_timeout`。
MariaDB 11.4 做全部輪次，MySQL 8.4.7 只做 R0 與 R1。
第三輪（R11–R15，只有 MariaDB 11.4）補前兩輪沒有變過的事：表的樣子（索引數、分區）、資料量、開著的交易與等鎖的連線、binlog 檔數、回應大小與 exporter 自己的記憶體與 CPU；見下面「第三輪」一節。
第四輪（R16 與 pfs，只有 MariaDB 11.4）量連續抓或隔開抓一個 collector 時，另一條連線上每一筆單列更新的延遲分布，與 lock_sys 那把 latch（`lock_latch`）的等待；見下面「第四輪」一節。

## 各輪

| 輪 | 目錄 | 實驗記錄 | 內容 |
|---|---|---|---|
| 第一輪 | `results/`（摘要 `results/run-20261219.md`） | `catalog/refs.d/mysql-collectors.yaml` 的 `exp-mysql-collectors` | R0–R8；14 個假設，一句裡預測好幾件事 |
| 第二輪 | `results-2/`（摘要 `results-2/run-YYYYMMDD.md`） | 同一個檔的 `exp-mysql-collectors-2` | R0–R8 整套重跑並改六處，加 R5d、R9、R10；56 個一句一件事的假設，跑之前寫定在 `run.py` 開頭與實驗記錄 |
| 第三輪 | `results-3/`（摘要 `results-3/run-20261219.md`）；試跑在 `results-3-pilot/` | 同一個檔的 `exp-mysql-collectors-3` | R13、R12、R11（含 R11b）、R14、R15；`run3.py`、`summarize3.py`、`compose-3.yml`、`init-3.sql`；58 個假設，跑之前寫定在 `run3.py` 開頭與實驗記錄 |
| 第四輪 | `results-4/`（摘要 `results-4/run-20261220.md`）；三次試跑在 `results-4-pilot/`、`results-4-pilot2/`、`results-4-pilot3/` | 同一個檔的 `exp-mysql-collectors-4` | R16 與 pfs：連續抓或隔開抓一個 collector 時，另一條連線上每一筆更新的延遲分布，與 `lock_latch` 的等待；`run4.py`、`summarize4.py`、`compose-4.yml`、`init-4.sql`；18 個假設，跑之前寫定在 `run4.py` 開頭與實驗記錄；見下面「第四輪」一節 |

第二輪改的六處：

1. R1 的 `SELECT COUNT(*)` 先 `USE` 那個 schema，讓 digest 的 `SCHEMA_NAME` 不是 NULL（第一輪是 NULL，`perf_schema.eventsstatements` 的 sample 數因此是 0）。
2. R1 每一次單獨抓（5 次都）前後讀 8 個計數（第一輪只有第 1 次）。
3. R1c：T=2000 之後 `SET GLOBAL table_open_cache=4000, table_definition_cache=4000`，暖身後 `info_schema.tables`、`info_schema.schema_size`、`auto_increment.columns` 各單獨抓 5 次、每次讀計數，做完改回原值（只在 MariaDB 做）。
4. R4t：heartbeat SLEEP 3 再加上 T=2000 時本來就慢的 `auto_increment.columns`，`ex-all` 與 `ex-pool4` 各 10 次。
5. R6 加 (e)：`ex-all` 帶 `collect[]=global_status&collect[]=no_such_collector`。
6. R0 之後給 exporter 帳號 `REPLICATION MASTER ADMIN`，`slave_hosts` 單獨抓 5 次，再收回（只在 MariaDB 做）。

`run.py`、`summarize.py`、`init.sql` 是第二輪的版本。第一輪的 `results/` 是較早的版本產生的（差別就是上面六處、R5d／R9／R10，以及 `heartbeat.ctl` 沒有 `mode`、`n` 兩欄）；`python3 summarize.py results` 仍然產生和 `results/run-20261219.md` 相同的內容。`run.py` 不會寫進 `results/`。

## 怎麼跑

```bash
python3 run.py --out results-2 all                       # 約 25 分鐘：up → r0 r1 r2 r3 r4 r5 r5d r6 r7 r9 r10 → down -v → r8（MySQL）→ down -v
python3 summarize.py results-2 > results-2/run-YYYYMMDD.md  # 只讀 results-2/*.jsonl
```

也可以分輪：`python3 run.py --out results-2 up`，再 `r0`…`r10`（每輪覆蓋自己的 `<目錄>/<輪次>.jsonl`），`python3 run.py down`；`r8` 自己會先 `down -v` 再起 MySQL，結束時 `down -v`。
R2、R3 依賴 R1 建好的 2000 張表；R4 之後依賴 R3 建好的帳號（條件記在每一行的 `cond`）。

- compose project `at-mycollectors`，只開 `127.0.0.1:22701`–`22704`。只用本機已有的 `mariadb:11.4`、`mysql:8.4.7`、`prom/mysqld-exporter:v0.21.0`；runner 只用 Python 標準函式庫、`docker`、`curl`。
- 資料目錄放 tmpfs；資料庫容器記憶體上限 3g、exporter 256m。
- 這台機器的牆上時鐘會跳：經過時間用 `time.monotonic()`、curl 的 `time_total` 或 exporter 回報的 duration，不拿兩個牆上時間相減（兩者的差見結果檔的「時鐘」一節）。第二輪的判定用 monotonic。

## 容器

| 服務 | 埠 | 內容 |
|---|---|---|
| `mdb` | — | MariaDB 11.4：`--performance-schema=ON --userstat=1 --max-connections=400`，`general_log` 沒開（R9 只開一次） |
| `ex-all` | 22701 | 38 個 collector 全部用 `--collect.*` 打開，連線池預設（2） |
| `ex-pool1` | 22702 | 同上，`--exporter.max_open_connections=1` |
| `ex-pool4` | 22703 | 同上，`=4` |
| `ex-default` | 22704 | 不帶任何 `--collect.*`（預設開的 6 個） |
| `ex-offset` | 22704 | R5c 臨時用：38 個全開、`--timeout-offset=3`；先停 `ex-default`，做完移除並把 `ex-default` 起回來 |
| `my`、`ex-my` | 22701 | R8：MySQL 8.4.7（`performance_schema` 用預設）＋ 38 個全開的 exporter |

`init.sql`：exporter 帳號（`PROCESS, REPLICATION CLIENT, SELECT ON *.*`）與可以控制慢多久的 heartbeat。
heartbeat collector 送 `SELECT UNIX_TIMESTAMP(ts), UNIX_TIMESTAMP(NOW(6)), server_id FROM heartbeat.heartbeat`（沒有 `WHERE`）；
這裡 `heartbeat.heartbeat` 是 view，`ts` 的算式裡有 `SLEEP(秒數)`，秒數放在一列的 `heartbeat.ctl`，runner 改那一列就能讓它慢 0、3、5、8 秒，不用重啟。
第二輪 `ctl` 多了 `mode` 與 `n`：`mode='bench'` 時 view 改用 `BENCHMARK(n, MD5(n))`（純計算、不睡），給 R5d 用。
`init-mariadb.sql`：`SLAVE MONITOR` 與 R2 撐連線用的帳號 `load`（沒有其他權限）。

## 每一輪

每一行至少有：輪次、階段、條件（`cond`：T、連線數、帳號數、SLEEP 等）、exporter、`collect[]`、標頭、HTTP 狀態碼、curl `time_total`、monotonic 經過時間、每個 collector 的 `collector_success` 與 `collector_duration_seconds`（含 `connection`）、`mysql_up`、sample 數（扣掉 `mysql_exporter_*`、`mysql_up`、`go_*`、`process_*`、`promhttp_*`、`mysqld_exporter_*`）。沒有另外說時帶標頭 10。

| 輪 | 做什麼 |
|---|---|
| R0 | `ex-all` 不帶 `collect[]` 抓 5 次；每個 collector 單獨抓（`collect[]=<名稱>`）各 5 次；記 exporter log 裡每個 collector 的錯誤。第二輪另給 `REPLICATION MASTER ADMIN` 後 `slave_hosts` 抓 5 次再收回 |
| R1 | T = 50、500、2000 張空表（累加；InnoDB，主鍵 `AUTO_INCREMENT` 加一個次要索引，分在 4 個 schema）。每一級先對每張表各 `SELECT COUNT(*)` 一次，再每個 collector 單獨抓 5 次、全部一起抓 5 次；單獨抓前後用 `docker exec` 的用戶端讀 8 個計數，另有「只讀計數本身」的對照（連讀兩次 × 3）。第二輪加 R1c |
| R2 | T=2000。先每個 collector 單獨抓 5 次當基準，再用映像裡的 `mariadb` 用戶端開 200 條 `SELECT SLEEP(1800)`（確認 `Threads_connected`），每個 collector 單獨抓 5 次，最後 `KILL` 掉並確認回到原本 |
| R3 | 先單獨抓 5 次當基準，再建 500 個帳號（不給權限），每個 collector 單獨抓 5 次 |
| R4 | `heartbeat`、`global_status`、`global_variables`、`info_schema.innodb_metrics`、`info_schema.innodb_trx`、`info_schema.processlist` 六個；SLEEP 0 與 3；`ex-pool1`、`ex-all`、`ex-pool4` 各抓 10 次。第二輪加 R4t |
| R5 | SLEEP 8，同樣六個，`ex-all`。(a) 標頭 3，回應之後一直讀 `information_schema.processlist` 到那條查詢消失；(b) 不帶標頭；(c) 標頭 3、`ex-offset`（`--timeout-offset=3`），記 exporter log。各 5 次 |
| R5d | 第二輪新增。view 改用 `BENCHMARK`：先用用戶端直接跑 view 校正次數到一次約 7–10 秒，記 3 次的時間（中位數 D）；再六個 collector、`ex-all`、標頭 3 抓 5 次，回應後一直讀 processlist 到那條查詢消失 |
| R6 | (a) `ex-all` 帶 `global_status`；(b) `ex-all` 帶 `no_such_collector`；(c) `ex-default` 帶 `info_schema.innodb_trx`；(d) `ex-default` 帶 `global_status` 與 `info_schema.innodb_trx`；第二輪加 (e) `ex-all` 帶 `global_status` 與 `no_such_collector`；另有兩個 exporter 不帶參數的對照。各 5 次 |
| R7 | SLEEP 5，同時對 `ex-all` 送兩個請求（六個 collector），期間每 0.5 秒（monotonic 排程）數 exporter 帳號的連線數；再對 `ex-pool4` 做。各 5 次 |
| R9 | 第二輪新增。另一條連線 `LOCK TABLES heartbeat.ctl WRITE` 撐住，`heartbeat` 單獨抓（`ex-all`，標頭 10）5 次；第 3 次前後把 `general_log`（`log_output=TABLE`）打開再關掉，讀 exporter 帳號送的語句；最後放掉鎖、把 `log_output` 改回原值 |
| R10 | 第二輪新增。`ALTER USER 'exporter'@'%' WITH MAX_USER_CONNECTIONS 3`，SLEEP 5、六個 collector：(a) `ex-all` 一個請求、(b) `ex-all` 同時兩個、(c) `ex-all` 同時三個、(d) `ex-pool1` 同時兩個，各 5 次；照 R7 數連線、記 exporter log；做完改回 0 |
| R8 | MySQL 8.4.7：R0 與 R1（T = 50、500、2000；不做 R1c 與 slave_hosts 的權限） |

## 第三輪

前兩輪都是空表、沒有交易、沒有寫入。第三輪用新的 runner `run3.py` 與摘要 `summarize3.py`，前兩輪的檔都沒有改。

```bash
python3 run3.py --out results-3 --reps 5 all          # 約 5 分鐘：A（R13 → R12 → R11）→ down -v → B（R14）→ down -v → C（R15）→ down -v
python3 summarize3.py results-3 > results-3/run-YYYYMMDD.md  # 只讀 results-3/*.jsonl；結尾是假設的判定
```

也可以分輪：`python3 run3.py --out DIR --reps N up-a`，再照順序 `r13`、`r12`、`r11`，`python3 run3.py down`；`r14`、`r15` 自己會先 `down -v`、起自己的環境、結束時 `down -v`。`--out` 不能是 `results` 或 `results-2`。

三個環境，每個都是全新的資料庫：

| 代號 | 怎麼起 | 給哪幾輪 |
|---|---|---|
| A | `compose-3.yml` profile `a`：`mdb-a`（同 `mdb`，`--max-connections=1200`，沒有 binlog）、`ex-all`、`cli`（同一個 `mariadb:11.4` 映像，`sleep infinity`，記憶體上限 3g；撐連線與更新迴圈的用戶端都在這裡，用 TCP 連資料庫） | R13 → R12 → R11 |
| B | `compose-3.yml` profile `b`：`mdb-b`（同 A 再加 `--log-bin`）、`ex-all` | R14 |
| C | `compose.yml` 原封不動的 `mdb` 與 `ex-all` | R15 |

`mdb-a`、`mdb-b` 在網路上都叫 `mdb`。A、B 先跑 `init.sql`、`init-mariadb.sql`，再跑 `init-3.sql`：帳號 `work`（對 `lk.*` 有全部權限）、`lk.t`（1000 列，撐鎖用）、`lk.w`（1000 列）與程序 `lk.spin(n)`（n 次 autocommit 的 `UPDATE lk.w`）。

每一次抓取除了第二輪的欄位，另記回應本文的位元組數（`bytes`），以及同一個回應裡的 `process_resident_memory_bytes`、`process_cpu_seconds_total`、`go_memstats_heap_inuse_bytes`、`go_memstats_alloc_bytes_total`。都用 `ex-all`、標頭 10。

| 輪 | 做什麼 |
|---|---|
| R13 | 表的樣子。P0（還沒建表）→ P1 加 100 張 `shp_plain`（主鍵加一個次要索引）→ P2 加 100 張 `shp_idx`（主鍵加 5 個次要索引）→ P3 加 50 張 `shp_part`（同 plain，`PARTITION BY HASH(id) PARTITIONS 8`）。每建完一批 `USE` 後每張表 `SELECT COUNT(*)`。每個階段 8 個跟表有關的 collector 各單獨抓、全部一起抓 |
| R12 | 資料量。D0 是 R13 結束時；D1 是 `shp_plain` 前 10 張各灌 200,000 列；D2 再把其餘 90 張各灌 1,000 列（一條連線、一張接一張，之後每張 `ANALYZE TABLE`、`SELECT COUNT(*)`）。每個狀態同樣 8 個各單獨抓、全部一起抓 |
| R11 | 交易與鎖。L0 → L100、L500（各自 `BEGIN; UPDATE lk.t` 自己那一列後閒著）→ L500W50（再加 50 條等編號 1 那一列的連線）。每個級別先確認 `innodb_trx` 的列數、`Threads_connected`、`Innodb_row_lock_current_waits`、用戶端直接跑 `SHOW ENGINE INNODB STATUS` 的長度與其中的 History list length、`cli` 與資料庫的記憶體，再 6 個 collector 各單獨抓、全部一起抓 |
| R11b | 連續抓會不會拖慢別的連線。在 L0（開任何撐鎖的連線之前）與 L500W50 各做一次：`cli` 裡 `CALL lk.spin(n)`，n 在 L0 校正成一次 2.0–3.0 秒（上限 100,000）後固定；四種做法 `alone`、`engine_innodb_status`、`info_schema.innodb_trx`、`global_status` 輪流各 5 回；後三種是迴圈開始前 0.5 秒起一個執行緒連續單獨抓那個 collector，迴圈結束就停。每一回之後記資料庫的 `memory.current` 與 History list length；超過 2.7G 就停 |
| R14 | binlog 檔數。起始、`FLUSH BINARY LOGS` 補到 100 個檔、補到 1000 個檔；`binlog_size`、`global_status`、`slave_status`、`perf_schema.file_instances` 各單獨抓、全部一起抓 |
| R15 | 回應大小與 exporter 的記憶體。表照 R1（T = 50、500、2000）；每一級重啟 `ex-all`、單獨抓一次 `global_variables` 當起點，再全部一起抓（不壓縮）、帶 `Accept-Encoding: gzip` 全部一起抓、8 個各單獨抓，最後讀 `ex-all` 容器 cgroup 的 `memory.peak` |

`results-3-pilot/` 是試跑：每個量 2 次，只用來決定假設的門檻，不被引用。和正式跑的差別：R14 的試跑沒有單獨抓 `perf_schema.file_instances`；R11b 的試跑迴圈較長（n 校正成一次約 5 秒，沒有上限），也沒有每一回之後的記憶體與 History list length。試跑的摘要是當時的 `summarize3.py` 產生的，之後沒有重產。

正式跑只跑了一次，沒有重跑。

### 第三輪的限制

- 資料目錄在 tmpfs；單機、容器在同一台機器上。只有 MariaDB 11.4.13 一個版本、每個量 5 次，數字是這台機器這一次的。
- R11b 是連續抓（一個做完馬上下一個，正式跑每回迴圈內完成 123–230 次），平常的抓取間隔遠比這個長。
- 沒有交易時，連續抓也讓更新迴圈變慢（L0 時三種做法都比 `alone` 慢 14% 以上），原因沒有查；所以判定都和 `global_status` 那種做法比，不和 `alone` 比。
- 更新迴圈的經過時間是 runner 用 monotonic 包住整個 `docker exec`，包含起行程的時間。
- 交易開著時 History list 不會被清：L500W50 的 R11b 做的每一次更新都留在 History list 裡（資料庫的記憶體跟著漲），所以後面幾回的更新迴圈和前面幾回的條件不完全一樣。
- R11 開著的交易各只鎖一列、等鎖的都等同一列；沒有測大交易、很多列的鎖或 deadlock。R12 的資料最多約 209 萬列，都在 buffer pool 與 tmpfs 裡。R14 的 binlog 檔都是 `FLUSH` 出來的小檔。
- R15 的 `process_*`、`go_memstats_*` 是組回應時讀的值，所以相鄰兩次回應的差主要是前一次抓取的量。

## 第四輪

第三輪的 R11b 只量更新迴圈的總時間，分不出「每一筆都慢一點」和「少數幾筆被擋了幾毫秒」。第四輪改量**每一筆更新的延遲分布**，另外起一個只開 `lock_latch` instrument 的資料庫，看 lock_sys 那把 latch 的等待。前三輪的檔都沒有改。

```bash
python3 run4.py --out results-4 --reps 5 all            # 約 30 分鐘：A（R16）→ down -v → P（pfs）→ down -v
python3 summarize4.py results-4 > results-4/run-YYYYMMDD.md  # 只讀 results-4/r16.jsonl、pfs.jsonl；結尾是假設的判定
```

也可以分段：`python3 run4.py --out DIR --reps N r16`、`... pfs`（pfs 讀 r16 的 n，要先有 `r16.jsonl`）；`--methods a,b` 只跑 R16 的幾種做法；`--out` 可以是絕對路徑；`python3 run4.py down` 清掉。
runner 開始前會檢查沒有別的容器在跑（`alert-trust-docs` 除外）、沒有在跑的全套測試。

兩個環境，都用 `compose-4.yml`（project `at-mycollectors4`，只開 `127.0.0.1:22711`），每個都是全新的資料庫：

| 代號 | 怎麼起 | 給哪一段 |
|---|---|---|
| A | profile `a`：`mdb-a`（同第三輪 A 環境：MariaDB 11.4、`--max-connections=1200`、沒有 binlog、資料目錄 tmpfs）、`ex-all`（38 個全開）、`cli` | R16 |
| P | profile `p`：`mdb-p`（同 `mdb-a`，啟動時加 `--performance-schema-instrument=wait/synch/rwlock/innodb/lock_latch=ON`）、`ex-all`、`cli` | pfs |

`init-4.sql` 在第三輪的 `init.sql`、`init-mariadb.sql`、`init-3.sql` 之後跑，建程序 `lk.spin2(n)`：和 `lk.spin(n)` 相同的 n 次 autocommit 單列 `UPDATE lk.w`，每一次前後在程序裡讀 `SYSDATE(6)`（`NOW(6)` 在 routine 裡不會前進），把這一次的微秒數累計到 17 個分桶（上界 10、20、30、40、50、75、100、150、200、500、1000、2000、5000、10000、20000、50000、500000）；小於 0 或大於 500000 微秒的筆是牆上時鐘跳動，另外算、不進分桶；最慢的 20 筆記在 MEMORY 引擎的暫存表。結束時回傳一列。

| 段 | 做什麼 |
|---|---|
| R16 | L0（沒有額外連線）時先確認 exporter 首頁 `/` 回 200，並在連續抓 `/` 20 次的前後讀 `Connections`；再校正 n（沒有人抓時 `CALL lk.spin2(n)` 一次 2.0–3.0 秒），同一個 n 各跑一次 `lk.spin` 與 `lk.spin2`。級別 L0 與 L500W50（500 條連線各 `BEGIN` 後 `UPDATE lk.t` 自己那一列、閒著，再加 50 條等編號 1 那一列的連線），各 5 回；每一回裡 11 種做法各一次，順序每一回輪替一格：`alone`（沒有人抓）、`http_only`（連續抓 exporter 首頁，不查資料庫）、連續抓 `global_status`、`engine_innodb_status`、`info_schema.innodb_trx`、`info_schema.innodb_cmp`、`info_schema.userstats`、`info_schema.tablestats`，以及隔開抓（每次抓完等 0.15 秒）`info_schema.innodb_trx`、`global_status`、`engine_innodb_status`（名稱 `gap.<collector>`）。抓的執行緒在迴圈開始前 0.5 秒起、迴圈結束就停，每次抓取起一個 curl 行程，`collect[]` 只帶那一個 |
| pfs | 環境 P，n 用 R16 校正的值。先在 L0 做 `alone`、`gap.info_schema.innodb_trx`、`gap.engine_innodb_status` 各 5 回（這一塊沒有假設，只記錄）；再在 L500W50 做 `alone`、連續抓 `global_status`、`engine_innodb_status`、`info_schema.innodb_trx`，與三個隔開抓的做法，各 5 回。每個迴圈開始前 `TRUNCATE TABLE performance_schema.events_waits_summary_global_by_event_name`，迴圈結束後讀 `lock_latch` 那一列的 `COUNT_STAR`、`SUM_TIMER_WAIT`、`MAX_TIMER_WAIT` |

每個迴圈開始前把起始狀態弄成一樣：L500W50 先關掉全部撐鎖與等鎖的連線、等 `History list length` 降到 5000 以下（每秒看一次，最多 120 秒）、重建並核對（`innodb_trx` 的列數、`Innodb_row_lock_current_waits`、`work` 帳號的連線數），再固定等 5 秒；L0 只等 `History list length`。每個迴圈前後記 `History list length` 與主機的 `/proc/loadavg`，之後記資料庫容器的 `memory.current`（超過 2.7G 就停）。

### 中斷與重跑

某一段（R16 或 pfs）因為 runner 或環境出錯而中斷（連不上、級別核對不過、容器不見、記憶體守衛），runner 把那一段已經寫出的紀錄改名成 `<段>-aborted.jsonl` 留著（不用在任何表裡），結束並 `down -v`；之後用全新的容器把**那一段整段**重跑。假設不成立不是重跑的理由。
正式跑（`results-4/`）只跑了一次：R16 1018 秒、pfs 583 秒（monotonic），兩段都沒有中斷，沒有重跑，目錄裡沒有 `-aborted` 的檔。

### 三次試跑（都不被引用）

| 目錄 | 和正式跑差在哪裡 |
|---|---|
| `results-4-pilot/` | 每種做法 2 回；分桶只有 11 桶（50 微秒以下一桶）；沒有 `http_only` 與隔開抓；L500W50 只建一次級別，各回之間 `History list length` 一直累積；pfs 是迴圈前後讀那一列再相減，沒有 TRUNCATE。摘要是當時的 `summarize4.py` 產生的，之後沒有重產 |
| `results-4-pilot2/` | 每種做法 2 回；17 桶、有 `http_only`、每個迴圈前重建級別；沒有隔開抓，重建後沒有等 5 秒；pfs 只有 L500W50 的四種做法。摘要是當時的 `summarize4.py` 產生的 |
| `results-4-pilot3/` | 每種做法 2 回；R16 只跑 `alone`、連續抓 `info_schema.innodb_trx` 與三個隔開抓的做法；pfs 沒有 L0 那一塊。第一次 pfs 中斷（`pfs-aborted.jsonl`：runner 讀狀態的用戶端碰到 `TLS/SSL error: certificate is not yet valid`），讀狀態的用戶端加 `--skip-ssl` 後整段重跑；那時 cli 容器裡的連線還沒有加 `--skip-ssl`。摘要是當時的 `summarize4.py` 產生的 |

### 第四輪的限制

- 單機、容器在同一台機器上，資料目錄在 tmpfs。只有 MariaDB 11.4.13 一個版本，MySQL 沒有量；每種做法 5 回，數字是這台機器這一次的。
- 更新迴圈是一條連線連續做單列更新、每次各自 commit。每一筆的微秒數是程序裡 `SYSDATE(6)` 相減，所以 `lk.spin2` 比 `lk.spin` 慢：同一個 n、沒有人抓時，三次試跑各量一次，慢 32.7%、32.7%、47.7%；正式跑的那一次慢 50.3%。
- 牆上時鐘會跳（約每 30 秒），`SYSDATE` 跟著跳；跳動的筆（小於 0 或大於 500000 微秒）不算進分桶、慢的更新與最大值，另外列；被跳動切到的那一筆更新本身的延遲量不到。
- 只有一個有交易的級別（500 筆交易加 50 條等鎖），沒有量 latch 的持有時間怎麼隨交易數變。
- 隔開抓的間隔是 0.15 秒，平常的 scrape 間隔遠比這個長，所以「每抓一次」的數字可以搬過去，「整個迴圈合計」的不行。
- 連續抓 `info_schema.innodb_trx` 走的是 MariaDB 的快取（距上次讀取超過 0.1 秒才重抓），所以連續抓的數字不是它平常的成本；隔開抓的才是。
- 每次抓取起一個 curl 行程；不碰資料庫的 `http_only` 也讓迴圈變慢，所以迴圈總時間不拿來判斷鎖，只用每一筆的延遲與 `lock_latch` 的計數。
- pfs 那一段是另外起的資料庫、只開一個 instrument，有它自己的開銷；它的數字和 R16 的不是同一個資料庫的。
- 每個迴圈前重建級別（起約 1100 個行程）會讓主機的 loadavg 升高。正式跑 L500W50 開始迴圈時 1 分鐘的 loadavg：R16 1.07–14.85（中位 3.19）、pfs 0.88–18.39（中位 2.08）；L0 是 0.76–3.21。第二、三次試跑同一個位置的中位數在 19–26，那時同一台機器上另有別的工作在跑，高出來的部分有多少是重建造成的沒有分開量。每個迴圈的值都記在摘要裡。
- 所有 `mariadb` 用戶端連線（runner 讀狀態的、撐鎖、等鎖、校正與更新迴圈的）都加 `--skip-ssl`：牆上時鐘往回跳時，資料庫啟動時自己產生的 TLS 憑證會變成「還沒生效」，用戶端驗證憑證就連不上（第三次試跑碰過）。每一筆更新的微秒數與 `lock_latch` 的計數都在伺服器裡算，連線有沒有 TLS 只影響建立連線那一下。

## 限制（前兩輪）

- 只測到 2000 張空表、200 條閒著的連線、500 個沒有權限的帳號；單機、容器在同一台機器上，網路延遲幾乎是 0。每個量只有 5 次（R4 是 10 次），數字是這台機器這一次的，不代表其他環境。
- 表是空的，`TABLE_ROWS`、資料量都很小；有資料、有寫入時沒有測。表的數量只有一個主鍵加一個次要索引的一種形狀。
- 這台機器的牆上時鐘會跳。curl 的 `time_total` 有幾次和 monotonic 差到 0.1～0.6 秒；`SLEEP(秒數)` 本身也有幾次提早結束（exporter 回報的 heartbeat duration 比設定少），所以結果檔同時列 monotonic 與 exporter 的 duration。
- 「查詢什麼時候消失」是每次 `docker exec` 讀一次（約 0.3 秒一次），只能精確到這個間隔。R7、R10 每 0.5 秒讀一次，看不到持續不到 0.5 秒的連線高峰。
- 計數是全域的；讀計數的用戶端本身也會動到計數，所以都減去對照。同一時間沒有其他連線在做事。
- 第一輪：R1 的 `SELECT COUNT(*)` 是在沒有預設 schema 的連線上跑的，`perf_schema.eventsstatements` 單獨抓的 sample 數三級都是 0。
- 第一輪：R5 跑過兩次。第一次讀 processlist 時把 `info` 截到 60 個字，判斷「是不是 heartbeat 的查詢」的字串被截掉，讀到的都當成不在跑；修正 runner 後重跑，結果檔用第二次。
- 第一輪：R8 跑過兩次。第一次 `info_schema.tables` 在每一級的第 1 次單獨抓比其他 4 次大好幾倍、另有一次 `engine_tokudb_status` 23ms，重跑一次；前者在重跑時同樣出現（每一級的第 1 次），後者沒有。結果檔用第二次，第一次的 jsonl 沒有留。

## 清理

`python3 run.py all` 與 `r8` 結束時會 `docker compose -p at-mycollectors down -v --remove-orphans`；分輪跑時用 `python3 run.py down`。第三輪是 `python3 run3.py down`（`all`、`r14`、`r15` 結束時會自己做）。
第四輪是 `python3 run4.py down`（project `at-mycollectors4`；`all`、`r16`、`pfs` 結束或中斷時會自己做）。
確認：`docker ps -a --filter name=at-mycollectors` 與 `docker volume ls --filter name=at-mycollectors` 都沒有東西（這兩個篩選也會列出 `at-mycollectors4`）。
