# MariaDB／MySQL：告警響了之後的診斷方法

回答一個問題：告警響了之後，在 MariaDB 11.4.13 與 MySQL 8.4.7 上查不查得出成因（誰擋誰、deadlock、執行中的語句、語句歷史），以及 percona-toolkit 3.7.2 對兩者能不能用。使用頁：[MariaDB](../../../../docs/usage/mariadb.md)、[MySQL](../../../../docs/usage/mysql.md)。

## 怎麼跑

```bash
./run.sh      # 全部情境（D0–D10），輸出 results/run-YYYYMMDD.md
./run.sh d4   # 只跑 D4 deadlock，輸出 results/run-d4-YYYYMMDD.md
```

compose project 是 `at-mydiag`，不開任何 host port，不起 exporter 與 Prometheus，結束時 `docker compose down -v`。

| 服務 | 映像 | 用途 |
|---|---|---|
| mdb | mariadb:11.4 | performance_schema 維持預設（關）、`innodb-print-all-deadlocks=ON` |
| mdbp | mariadb:11.4 | `performance-schema=ON` |
| my | mysql:8.4.7 | performance_schema 預設開、`innodb-print-all-deadlocks=ON` |
| pt | percona/percona-toolkit:3.7.2 | 只當 client 用 |

## 情境

| 代號 | 做什麼 |
|---|---|
| D0 | MariaDB 的預設值：plugin 有沒有載入、相關參數；MySQL 剛啟動時跑 `sys.diagnostics` |
| D1 | 閒置交易鎖住 `app.hot` 一列，另一條連線 UPDATE 同一列；查誰擋誰，並跑 `pt-kill --print` |
| D2 | 閒置交易讀過 `app.t2`，ALTER 排在後面，SELECT 再排在 ALTER 後面；查 metadata lock |
| D3 | MariaDB 的連線 `HANDLER t3 OPEN` 後閒置，沒有交易 |
| D4 | 兩個交易以相反順序更新兩列；看狀態輸出、error log、`pt-deadlock-logger` |
| D5 | 在三台跑 `CALL sys.diagnostics`，記結束碼與輸出行數 |
| D6 | 對執行中、閒置、已結束的連線取執行計畫（`SHOW EXPLAIN FOR`、`SHOW ANALYZE FOR`、`EXPLAIN FOR CONNECTION`） |
| D7 | 載入 `sql_errlog` 後做一次 1062 與一次 1205 |
| D8 | `events_statements_*` consumer 的預設值，與失敗語句查不查得到 |
| D9 | `pt-mysql-summary`、`pt-stalk --no-stalk`；MySQL 8.4 新帳號第一次連線 |
| D10 | MySQL 的預設值：instrument、`memory/temptable/%`、redo log 的狀態與參數 |

## 結果（2026-12-05）

`results/run-20261205.md`（全部）、`results/run-d4-20261205.md`（只跑 D4，多記了含 deadlock 字樣的行數）。

- MariaDB 在 `performance_schema=0` 時，`INNODB_LOCK_WAITS` 與 `sys.innodb_lock_waits` 列得出等待者、阻擋者與 `KILL` 字串；阻擋者閒置時 `blocking_query` 與 `INNODB_TRX.trx_query` 都是 NULL（D1）。
- MySQL 的阻擋者閒置時 `blocking_query` 也是 NULL，`sys.session` 的 `last_statement` 是 `UPDATE hot SET v=v+1 WHERE id=1`（D1）。
- MariaDB 的 `METADATA_LOCK_INFO` 只列已拿到的鎖（閒置連線的 `MDL_SHARED_READ`、ALTER 的 `MDL_SHARED_UPGRADABLE` 等 4 列）；等待要看 processlist 的 `Waiting for table metadata lock`（D2）。
- MySQL 的 `metadata_locks` 有 `EXCLUSIVE`（ALTER）與 `SHARED_READ`（SELECT）兩列 PENDING；`sys.schema_table_lock_waits` 4 列，其中 2 列的阻擋者是 ALTER 自己的 `SHARED_UPGRADABLE`（D2）。
- MariaDB 的 `HANDLER OPEN` 後閒置：`METADATA_LOCK_INFO` 有 `MDL_SHARED_READ`（`app.t3`），`INNODB_TRX` 0 列，processlist 是 `Sleep`（D3）。
- deadlock：MariaDB 的 error log 多 55 行，其中 1 行含 deadlock 字樣。MySQL 預設 `log_error_verbosity=2` 多 38 行、0 行含字樣，`performance_schema.error_log` 沒有列；改成 3 後多 46 行、1 行含字樣（`MY-012468`），`error_log` 有 1 列（D4）。
- `pt-deadlock-logger`：MySQL stdout 3 行（表頭加兩個交易），MariaDB stdout 0 行、結束碼 0（D4）。
- `SHOW EXPLAIN FOR` 與 `SHOW ANALYZE FOR` 對執行中的語句各回 2 列，ANALYZE 多 `r_rows`、`r_filtered`。`EXPLAIN FOR CONNECTION` 回 2 列（`Using join buffer (hash join)`）。對閒置連線，MariaDB 回 ERROR 1933，MySQL 回空結果；連線結束後兩者都回 ERROR 1094（D6）。
- `sql_errlog` 一行是時間、`root[root] @ localhost []`、`ERROR 1062: Duplicate entry '1' for key 'PRIMARY' : INSERT INTO app.hot VALUES (1,0)`；1205 那句記了兩行（D7）。
- MariaDB `performance_schema=ON` 時，三個 `events_statements_*` consumer 預設都是 NO；啟用後 `history_long` 有 `MYSQL_ERRNO` 1062 的那句 INSERT（D8）。
- MySQL 的 `current`、`history` 預設 YES，`history_long` NO；重複鍵的連線結束後，別的連線查 `MYSQL_ERRNO <> 0` 只看到 1064 的 `select $$`，同一條連線自己查得到 1062（D8）。
- `pt-kill` 連 MySQL 8.4.7 新帳號（`caching_sha2_password`）：DSN 不加 `s=1` 結束碼 255（`Authentication requires secure connection`）；加 `s=1` 結束碼 0；之後不加 `s=1` 結束碼也是 0（D9）。
- `pt-stalk --no-stalk` 兩台結束碼都是 0；MySQL 多 `ps-locks-transactions`、`replica-status`、`threads`，MariaDB 有 `slave-status`、沒有這三個（D9）。
- `sys.diagnostics(1, 1)` 與 `(4, 2)` 三台結束碼都是 0：mdb 1178／1192 行，mdbp 1741／1860 行，my 2591／2929 行（D5）。

## 限制

- 只看官方映像 `mariadb:11.4`、`mysql:8.4.7` 的預設，啟動參數只加了 `innodb-buffer-pool-size`、`innodb-print-all-deadlocks`（mdb、my）與 `performance-schema=ON`（mdbp）。
- `metadata_lock_info`、`sql_errlog` 預設沒有載入，要先 `INSTALL SONAME`。
- 每個情境只有一個等待者、一個阻擋者；deadlock 只做相反順序更新，沒有做 FK 造成的 deadlock。
- 阻擋者閒置時只看得到它最後一句（MySQL 的 `sys.session`），沒有試交易裡有多句的情況。
- `pt-stalk` 用 `--no-stalk` 直接收集，沒有測門檻觸發；只列檔名，沒有看內容。
- 容器裡沒有 gdb、strace，相關的收集沒有試。
- `sys.diagnostics` 只看結束碼與行數；沒有檢查報告內容，也沒有量測執行時的影響。
- 沒有查 `pt-deadlock-logger` 在 MariaDB 上為什麼沒有輸出，也沒有查 `sql_errlog` 的 1205 為什麼記兩行。
