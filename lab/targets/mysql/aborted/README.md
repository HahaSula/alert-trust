# MariaDB：`Aborted_clients` 什麼時候會加、平常的底噪是多少

回答一個監控的問題：`wait_timeout`、`idle_transaction_timeout` 到期時只有 `Aborted_clients` 會加 1。要拿這個計數當訊號之前，要先知道在 MariaDB 11.4.13 上 (1) 沒有任何人出錯時它會不會自己動（沒有用戶端、`mysqld_exporter` v0.21.0 抓 `/metrics`、正常關閉的用戶端）；(2) 除了逾時以外還有哪些事會讓它加，這些事在 error log 的 `Aborted connection` 行裡分不分得出來。假設在 `catalog/refs.d/mariadb-aborted.yaml`（`exp-mariadb-aborted`）。

## 怎麼跑

```bash
./run.sh      # 全部情境（A0–A9），約 100 秒，輸出 results/run-YYYYMMDD.md
```

compose project 是 `at-mdbaborted`，不開任何 host port，不起 Prometheus，結束時（含中途失敗）`docker compose down -v`。compose 不設 healthcheck（它自己會連線，會混進底噪）；`run.sh` 等 log 出現 init 完成、查得到 `app.hot` 之後才開始。每個情境的前、後各用一條新連線（`mariadb -e`，正常關閉）讀 `Aborted_clients`、`Aborted_connects`、`Connections`、`Threads_connected`；error log 用 `docker logs` 的行數取差，原樣貼出含 `Aborted connection` 的行（去掉時間與行首的 thread id、連線 id 換成 `<id>`）。「對照」是前、後兩次讀數之間什麼都不做（`Connections` +1，是後那次讀數自己的連線）；`Connections` 淨差＝差－對照，含各小節寫明的輔助連線（kill、看 processlist）。用戶端都在 mdb 容器裡跑（unix socket）。整輪同時最多 4 條連線。

| 服務 | 映像 | 用途 |
|---|---|---|
| mdb | mariadb:11.4 | 官方映像預設，只加 `--innodb-buffer-pool-size=64M`；mem_limit 512m |
| exporter | prom/mysqld-exporter:v0.21.0 | 只帶 `--mysqld.address`、`--mysqld.username`（預設 collector）；整輪在跑，只有讀 `/metrics` 時才連資料庫 |

資料（`init.sql`）：`app.hot` 3 列（A6 的 row lock）、帳號 `exporter`。

## 情境

| 代號 | 做什麼 |
|---|---|
| A0 | 版本、`log_warnings`、`wait_timeout`、`max_allowed_packet`、exporter 旗標；`/metrics` 裡的三個名稱 |
| 對照 | 前、後讀數之間什麼都不做 |
| A1 | (i) 20 秒沒有任何用戶端（exporter 也不抓）；(ii) 連續讀 `/metrics` 10 次 |
| A2 | `mariadb` 用戶端 `SELECT 1` 後正常結束 ×5 |
| A3 | 用戶端閒置中（等輸入）被 SIGKILL ×2 |
| A4 | 用戶端在 `SELECT SLEEP(8)` 執行中被 SIGKILL；第 2 秒與第 10 秒看 processlist 與 `Aborted_clients` |
| A5 | `KILL CONNECTION` 一條閒置的連線；它之後再送一句 |
| A6 | `KILL QUERY` 一條在等 row lock 的連線；它之後再送 `SELECT 1` |
| A7 | `max_allowed_packet=1024` 時送約 4 KB 的語句；A7b 送約 20 KB |
| A8 | 對 3306 開 TCP 連線後不握手就關 ×3 |
| A9 | `wait_timeout=2` 的連線閒置 4 秒 |

## 結果（2026-12-06）

`results/run-20261206.md`。實際版本 `11.4.13-MariaDB-ubu2404`。

| 代號 | Aborted_clients | Aborted_connects | error log 的 `Aborted connection` 行（括號內） |
|---|---|---|---|
| A1(i)、A1(ii)、A2 | +0 | +0 | 沒有 |
| A3 | +2 | +0 | Got an error reading communication packets |
| A4 | +1 | +0 | Got an error writing communication packets |
| A5 | +1 | +0 | 沒有 |
| A6、A7 | +0 | +0 | 沒有 |
| A7b | +1 | +0 | Got a packet bigger than 'max_allowed_packet' bytes |
| A8 | +0 | +3 | This connection closed normally without authentication |
| A9 | +1 | +0 | Got timeout reading communication packets |

- 底噪是 0：沒有用戶端時、exporter 每秒抓一次共 10 次時、正常關閉 5 次時，`Aborted_clients` 與 `Aborted_connects` 都不動。exporter 每讀一次 `/metrics` 讓 `Connections` 加 2。
- 用戶端在語句執行中死掉時，伺服器要等語句做完、送結果失敗才發現（A4：第 2 秒那一句還在、計數沒動；第 10 秒才 +1）。
- `KILL CONNECTION` 讓 `Aborted_clients` +1 但 error log 沒有行（A5）；`KILL QUERY` 不動（A6）。
- `max_allowed_packet=1024` 時 4 KB 的語句沒有被擋；20 KB 才被擋並關掉連線（A7、A7b）。
- 不握手就關的 TCP 連線只加 `Aborted_connects`（A8）。
- `mysql_global_status_aborted_clients` 與同一時刻的 `SHOW GLOBAL STATUS` 相同。

## 限制

- 只看官方映像 `mariadb:11.4` 的預設（`log_warnings` 2）；`log_warnings` 其他值沒有試。
- 用戶端只用了 unix socket 上的 `mariadb` 命令列用戶端；各語言驅動程式、連線池、TCP 上網路中斷（沒有 FIN／RST）沒有試。
- `idle_transaction_timeout` 到期的 log 字這一輪沒有重量。
- 原因沒有查：exporter 每讀一次用 2 條連線；`KILL CONNECTION` 沒有 log 行；4 KB 沒有被 `max_allowed_packet=1024` 擋下。
