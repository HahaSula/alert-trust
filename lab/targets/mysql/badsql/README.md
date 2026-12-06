# MariaDB：bad SQL 動到哪些計數、調參數之後看到什麼

回答兩個問題：在 MariaDB 11.4.13 上，全表掃描、heavy join、大排序、暫存表落到磁碟、大量回傳這幾種查詢各讓哪些 status 計數動、動多少；以及 `idle_transaction_timeout`、`innodb_lock_wait_timeout`、`max_binlog_cache_size`、`binlog_cache_size`、連線上限設下去之後，用戶端看到什麼錯誤、哪個計數會動。另外確認 `mysqld_exporter` v0.21.0 預設有沒有輸出這些計數。假設在 `catalog/refs.d/mariadb-badsql.yaml`（`exp-mariadb-badsql`）。

## 怎麼跑

```bash
./run.sh      # 全部情境（B0–B8），約 80 秒，輸出 results/run-YYYYMMDD.md
```

compose project 是 `at-mdbbadsql`，不開任何 host port，不起 Prometheus，結束時 `docker compose down -v`。「差」由 `delta.py` 讀：同一條連線在語句前後讀 `SHOW SESSION STATUS` 與 `SHOW GLOBAL STATUS`，另開一條連線把語句換成 `DO 1` 做對照，「淨」＝差－對照。InnoDB 的計數沒有 session 值，兩種讀到的都是全域值。整輪同時最多 3 條連線。

| 服務 | 映像 | 用途 |
|---|---|---|
| mdb | mariadb:11.4 | buffer pool 64M、`log-bin`、重啟時不 dump／load buffer pool；mem_limit 512m |
| exporter | prom/mysqld-exporter:v0.21.0 | 只帶 `--mysqld.address`、`--mysqld.username`（預設 collector）；只在 B7 啟動 |

資料（`init.sql`）：`app.t` 2 萬列（`k`、`c`、`b` 沒有 index，`b` 是 TEXT）、`app.j1`／`app.j2` 各 500 列（join 欄位沒有 index）。為了讓排序與暫存表落到磁碟，調的是 session 參數（調到允許的最小值），不是加大資料量。

## 情境

| 代號 | 做什麼 |
|---|---|
| B0 | 相關參數的預設值；幾個 status 有沒有 |
| B1 | 全表掃描的計數；`long_query_time=0` 與 `log_slow_filter=not_using_index` 下的 `Slow_queries`；重啟後第一次與第二次掃描 |
| B2 | join 欄位沒有 index：`join_cache_level` 0／預設、`join_buffer_size` 最小；slow log 的 `rows_examined`；join 後 GROUP BY |
| B3 | ORDER BY 沒有 index 的欄位：`sort_buffer_size` 預設／最小／32768；`max_length_for_sort_data` 最小 |
| B4 | GROUP BY 在不同的 `tmp_table_size`／`max_heap_table_size` 下；TEXT 的 DISTINCT；`tmp_disk_table_size` 最小；另一條連線看 processlist |
| B5 | `SELECT *` 2 萬列的 `Bytes_sent`（session 與 global） |
| B6 | `max_connections` 的下限；`max_user_connections`（全域與帳號層級） |
| B7 | 寫入前後的 `Innodb_checkpoint_age`；exporter 的 `/metrics` 裡有沒有 10 個名稱 |
| B8 | `idle_transaction_timeout`、`innodb_lock_wait_timeout`、`max_binlog_cache_size`、`binlog_cache_size` 各一個最小情境 |

## 結果（2026-12-05）

`results/run-20261205.md`。實際版本 `11.4.13-MariaDB-ubu2404-log`。

- 全表掃描 2 萬列：`Select_scan` 淨 +1、`Handler_read_rnd_next` 淨 +20001；頁在 buffer pool 時 `Innodb_buffer_pool_reads` +0，重啟後第一次 +87、`Innodb_data_reads` +89，預讀 +0（B1）。
- `long_query_time=0` 時那一句讓 `Slow_queries` 加 1，`slow_query_log` 關著也一樣；`log_slow_filter` 只留 `not_using_index` 時，10 秒門檻下同一句也加 1（B1）。
- join：`Handler_read_rnd_next` 在 `join_cache_level=0` 是 251001、預設 1002、`join_buffer_size=128` 是 8517；slow log 的 `rows_examined` 分別是 250500、500、500——用 join cache 時兩者不一致（B2）。
- 排序：預設 `sort_buffer_size` 下這個排序也有 `Sort_merge_passes` +1、`Created_tmp_files` +2；32768 時 +8、+3；最小值 1024 回 ERROR 1038；`max_length_for_sort_data=4` 時 `Handler_read_rnd` +20000（B3）。
- 暫存表：記憶體暫存表轉成 Aria 時 `Created_tmp_tables` +2、`Created_tmp_disk_tables` +1；`tmp_table_size=0` 時直接建在磁碟（+1、+1）；TEXT 的 DISTINCT 不調參數也 +1、+1；`Created_tmp_files` 都沒有動；`tmp_disk_table_size=1024` 時 GROUP BY 回 ERROR 1114（B4）。
- `Bytes_sent`：session 淨 +1036845；沒有其他連線時 global 的差比 session 多幾個位元組（B5）。
- `max_connections` 下限是 10；伺服器以 `max_user_connections=0` 啟動時不能在執行中改（ERROR 1290），帳號層級的上限被超過時回 ERROR 1226，`Aborted_connects` +1、`Connection_errors_max_connections` 不動（B6）。
- exporter 預設輸出裡 10 個名稱都有（`mysql_global_status_*`，各 1 行）（B7）。
- `idle_transaction_timeout`：閒置交易被 rollback、連線被關，下一句 ERROR 2006，等待者放行，`Aborted_clients` +1。`innodb_lock_wait_timeout`：ERROR 1205，只 rollback 那一句。`max_binlog_cache_size`：交易超過 `binlog_cache_size` 時才回 ERROR 1197，只 rollback 那一句。`binlog_cache_size=4096` 時 10KB 的交易讓 `Binlog_cache_disk_use` +1（B8）。

## 限制

- 只看官方映像 `mariadb:11.4` 的預設；啟動參數加了 buffer pool 大小、binlog，並關掉 buffer pool 的 dump／load（讓重啟後的頁不在池裡）。
- `max_connections` 超過上限要開 11 條以上的連線，超過這個實驗的連線數限制，沒有做；extra port 要啟動參數，沒有做。
- 全域 `max_user_connections` 要用啟動參數設，沒有做；只做了帳號層級。
- processlist 的 `Converting HEAP to Aria` 只在試跑時偶爾看到，最後一次執行沒有看到（語句太快）。
- 複寫、Galera、thread pool 的做法沒有測（要多台或啟動參數的組合）。長交易、row lock、deadlock、DDL 排隊已有別的實驗（`lab/targets/mysql/` 底下），沒有重做。
- 預讀沒有觸發（表約 90 頁）；`net_write_timeout` 與 `Aborted_clients` 的寫入逾時路徑沒有做。
- 原因沒有查：global 的 `Bytes_sent` 為什麼比 session 多幾個位元組、`tmp_disk_table_size=1024` 為什麼沒有擋下 TEXT 的 DISTINCT、ERROR 1197 時 `Binlog_cache_disk_use` 為什麼沒有動。
