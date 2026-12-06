# MariaDB：調校的設定值與觸發計數，從 mysqld_exporter 看不看得到

回答一個監控的問題：在 MariaDB 11.4.13 上調了逾時、連線上限、purge、binlog、複寫、thread pool 相關的設定之後，`mysqld_exporter` v0.21.0 的預設輸出能不能確認「設定有沒有生效」（有沒有把那個變數的值輸出成 metric、值對不對得上、改了會不會跟著變），以及上限被觸發時會動的 status 計數看不看得到。只確認「有或沒有、值對不對得上」，不重做各參數到期的行為。假設在 `catalog/refs.d/mariadb-settings.yaml`（`exp-mariadb-settings`）。

## 怎麼跑

```bash
./run.sh      # 全部情境（S0–S5），約 20 秒，輸出 results/run-YYYYMMDD.md
```

compose project 是 `at-mdbsettings`，不開任何 host port，不起 Prometheus，結束時（含中途失敗）`docker compose down -v`。`/metrics` 從 exporter 容器內用 `wget` 讀；`SHOW GLOBAL VARIABLES`／`STATUS` 在同一次讀取之後立刻查。兩邊的比對由 `table.py` 做：只認完全相同的 metric 名稱（`mysql_global_variables_<小寫名稱>`、`mysql_global_status_<小寫名稱>`）；兩邊都是數字時以浮點數比，`ON`／`OFF` 以 1／0 比；沒有完全相同名稱時再用 `grep -i` 找名稱本身與幾個相近的字串，記找的字串與符合行數。整輪同時最多 3 條連線（含 exporter），沒有資料表、沒有負載。

| 服務 | 映像 | 用途 |
|---|---|---|
| mdb | mariadb:11.4 | 官方映像預設，只加 `--innodb-buffer-pool-size=64M`；mem_limit 512m |
| exporter | prom/mysqld-exporter:v0.21.0 | 只帶 `--mysqld.address`、`--mysqld.username`（預設 collector） |

`init.sql` 只建 exporter 的帳號（不設帳號層級的連線上限）。

## 情境

| 代號 | 做什麼 |
|---|---|
| S0 | `VERSION()`、exporter 旗標與版本、`/metrics` 總行數、`mysql_up`、`mysql_global_variables_`／`mysql_global_status_` 開頭的行數 |
| S1 | 29 個變數：`SHOW GLOBAL VARIABLES` 的值、`/metrics` 有沒有同名 metric、值是否相同；非數字的變數另用 `grep -i` 找 |
| S2 | `SET GLOBAL` 改 `wait_timeout`、`max_statement_time`、`innodb_lock_wait_timeout` 前後的 metric；`max_statement_time` 設 0.5 |
| S3 | 一條連線改 session 值並開著時的 metric；`SET GLOBAL` 之後那條連線與新連線的 session 值 |
| S4 | 17 個 status 計數：`SHOW GLOBAL STATUS` 的值、`/metrics` 有沒有同名 metric；`thread_handling` 是預設值時的 `Threadpool_*` |
| S5 | `CREATE USER … WITH MAX_USER_CONNECTIONS 3` 之後，`/metrics` 裡有沒有帶這個帳號上限的 metric |

## 結果（2026-12-06）

`results/run-20261206.md`。實際版本 `11.4.13-MariaDB-ubu2404`、exporter `version="0.21.0"`。

- `/metrics` 2858 行；`mysql_global_variables_` 開頭 497 行（`SHOW GLOBAL VARIABLES` 674 列）、`mysql_global_status_` 開頭 536 行（`SHOW GLOBAL STATUS` 555 列）（S0）。
- 29 個變數裡 26 個有同名 metric，值都與 `SHOW GLOBAL VARIABLES` 相同；`innodb_rollback_on_timeout` 的 `OFF` 輸出成 0；大數輸出成浮點數寫法（`innodb_log_file_size 1.00663296e+08`、`max_binlog_cache_size 1.8446744073709548e+19`）（S1）。
- 值不是數字的 `slave_parallel_mode`（optimistic）、`thread_handling`（one-thread-per-connection）、`binlog_format`（MIXED）沒有輸出：同名、去掉前綴的名稱與值本身用 `grep -i` 都是 0 行（S1）。
- `SET GLOBAL` 之後下一次讀 `/metrics` 就是新值；`max_statement_time` 設 0.5 時 metric 是 `0.5`（`SHOW` 是 `0.500000`）（S2）。
- metric 只反映 global 值：一條連線把三個變數的 session 值改成 111／2.5／33 並開著時，metric 仍是 28800／0／50。`SET GLOBAL wait_timeout=222` 之後，之前開著的那條連線 session 值仍是 111，新連線是 222（S3）。
- 17 個計數裡 16 個有同名 metric；`Connection_errors_max_connections` 沒有同名 metric，改以 `mysql_global_status_connection_errors_total{error="max_connections"}` 輸出。`thread_handling` 預設時 `Threadpool_threads`、`Threadpool_idle_threads` 都是 0，metric 也有（S4）。
- 帳號層級的 `MAX_USER_CONNECTIONS 3` 沒有任何 metric：`grep -i max_user_connections` 只有全域變數 `mysql_global_variables_max_user_connections 0` 一行，帳號名稱 0 行（S5）。

## 限制

- 只看預設 collector；`info_schema.userstats` 等要旗標的 collector 沒有開（`userstat` 也是 0）。
- 計數只確認名稱有輸出、值與 `SHOW GLOBAL STATUS` 對得上，沒有讓它們真的增加（觸發的行為由其他實驗涵蓋）。
- 沒有複寫、沒有 Galera、沒有開 thread pool；那些設定在這些環境下的 metric 沒有看。
- `Threads_connected` 的 metric（2）比讀完之後 `SHOW GLOBAL STATUS`（1）多 1；讀取時 exporter 自己也有一條連線，但這次沒有另外確認，原因沒有查。
- 只讀幾次 `/metrics`，沒有起 Prometheus；其他 exporter 版本沒有試。
