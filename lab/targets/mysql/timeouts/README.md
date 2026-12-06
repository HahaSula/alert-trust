# MariaDB：`wait_timeout` 與 `max_statement_time` 到期時看得到什麼

回答一個監控的問題：在 MariaDB 11.4.13 上，`wait_timeout` 與 `max_statement_time` 到期時，伺服器切掉的是什麼（連線、那一句、整個交易）、用戶端收到什麼錯誤、哪個 status 計數會動、error log 留下什麼，以及 `mysqld_exporter` v0.21.0 預設有沒有輸出那個計數。假設在 `catalog/refs.d/mariadb-timeouts.yaml`（`exp-mariadb-timeouts`）。

## 怎麼跑

```bash
./run.sh      # 全部情境（T0–T4），約 90 秒，輸出 results/run-YYYYMMDD.md
```

compose project 是 `at-mdbtimeouts`，不開任何 host port，不起 Prometheus，結束時（含中途失敗）`docker compose down -v`。「差」由 `delta.py` 讀：同一條連線在語句前後讀 `SHOW SESSION STATUS` 與 `SHOW GLOBAL STATUS`，另開一條連線把語句換成 `DO 1` 做對照，「淨」＝差－對照（T3e 的對照不放任何語句，因為 `long_query_time=0` 時 `DO 1` 本身也算慢查詢）。連線被伺服器關掉的情境（T1、T2）讀不到那條連線自己的 session 值，改由另一條連線讀 global。等待時間用伺服器的 `NOW(6)` 取差。整輪同時最多 4 條連線。

| 服務 | 映像 | 用途 |
|---|---|---|
| mdb | mariadb:11.4 | 官方映像預設，只加 `--innodb-buffer-pool-size=64M`；mem_limit 512m |
| exporter | prom/mysqld-exporter:v0.21.0 | 只帶 `--mysqld.address`、`--mysqld.username`（預設 collector）；只在 T4 啟動 |

資料（`init.sql`）：`app.t` 2 萬列、`app.j1`／`app.j2` 各 500 列（join 欄位沒有 index，T3 的慢查詢用）、`app.hot` 3 列（row lock）、`app.ddl` 100 列（ALTER 用）。逾時值用 0.01～2 秒。

## 情境

| 代號 | 做什麼 |
|---|---|
| T0 | 相關參數的預設值；4 個 status 有沒有 |
| T1 | `wait_timeout=2` 的連線閒置 5 秒再送一句；另一條連線在到期前、到期後、送出後讀 `Threads_connected`、`Aborted_*` 與 processlist；error log 新增的行（`log_warnings` 2 與 1） |
| T1b | `wait_timeout=2` 的連線跑 `SELECT SLEEP(4)` |
| T2 | `wait_timeout=2`、`BEGIN`、更新一列後閒置；那筆更新與等同一列的連線 |
| T2b | `HANDLER … OPEN` 後閒置，另一條連線 `ALTER TABLE`（`lock_wait_timeout=10`）；`wait_timeout=2` 與預設 |
| T3 | `max_statement_time=0.1` 切掉無 index 的四表 join；`SET STATEMENT … FOR` 寫法；`SELECT SLEEP(3)` 在 `max_statement_time=1` 下 |
| T3b | 交易內被切掉的 SELECT；做到一半被切掉的 2 萬列 UPDATE |
| T3c | 等 row lock 時 `max_statement_time=1` 到期 |
| T3d | 等 metadata lock 時 `max_statement_time=1` 到期；排在後面的 SELECT |
| T3e | 被切掉的那一句與 `Slow_queries`、`mysql.slow_log`；全域 `max_statement_time` 對 `CALL` |
| T4 | exporter 的 `/metrics` 裡有沒有 4 個名稱；值與 `SHOW GLOBAL STATUS` 是否相同 |

## 結果（2026-12-06）

`results/run-20261206.md`。實際版本 `11.4.13-MariaDB-ubu2404`。

- `wait_timeout` 到期時伺服器當下關掉連線：用戶端還沒再送指令，`Threads_connected` 已減 1、processlist 已沒有那條連線、`Aborted_clients` 已加 1；`Aborted_connects` 不動。用戶端下一句是 ERROR 2006（T1）。
- `log_warnings=2`（預設）時 error log 有 1 行 `Aborted connection … (Got timeout reading communication packets)`；`log_warnings=1` 時 0 行，計數照樣加（T1）。
- 語句執行中不算閒置：`SLEEP(4)` 回傳 0，連線還能用（T1b）。
- 在交易中閒置時 `wait_timeout` 也結束交易：rollback、約 2.0 秒後等待者拿到鎖、`Aborted_clients` +1（T2）。帶著 `HANDLER OPEN` 閒置時，`wait_timeout=2` 讓 ALTER 約 2.0 秒後成功；預設時 ALTER 等滿 10 秒收到 ERROR 1205（T2b）。
- `max_statement_time` 到期：ERROR 1969 (70100)，只切那一句，`Max_statement_time_exceeded`（session 與 global）+1，`Aborted_clients` 不動，連線還能用；`SET STATEMENT` 寫法相同；`SLEEP(3)` 也收到 ERROR 1969，不是回傳 1（T3）。
- 交易不會結束：被切掉之後 `@@in_transaction` 仍是 1，先前的寫入在 COMMIT 後留下；做到一半的 UPDATE 整句 rollback（T3b）。
- 等 row lock、等 metadata lock 時 `max_statement_time` 先到期也是 ERROR 1969（不是 1205）；等 row lock 那次 `Innodb_row_lock_waits` 也 +1。ALTER 被切掉時，排在它後面的 SELECT 同時放行（T3c、T3d）。
- 被切掉的那一句仍算 `Slow_queries`、仍進 `mysql.slow_log`；全域的 `max_statement_time` 對 `CALL` 也有作用（T3e）。
- exporter 預設輸出 `mysql_global_status_max_statement_time_exceeded`、`_aborted_clients`、`_aborted_connects`、`_threads_connected`；`threads_connected` 含 exporter 自己那條連線（T4）。

## 限制

- 只看官方映像 `mariadb:11.4` 的預設；thread pool（`thread_handling=pool-of-threads`）要啟動參數，沒有做。
- 互動式用戶端的 `interactive_timeout` 沒有做；用戶端自動重連時看到什麼沒有做。
- `net_read_timeout`、`net_write_timeout` 到期的路徑沒有做。
- 被切掉時做到的列數（`Handler_read_rnd_next`、`Handler_update`、`rows_examined`）每次不同，只記「有動、比跑完少」。
- `CALL` 被切掉時，切的是 `CALL` 整句還是裡面那一句沒有分辨。
- 原因沒有查：ERROR 2006 之前伺服器有沒有送錯誤封包。
