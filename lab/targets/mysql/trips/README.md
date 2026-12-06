# MariaDB：上限被觸發時，語句錯誤計數動不動

回答一個監控的問題：規則 `rate(mysql_perf_schema_events_statements_sum_errors[5m]) > 1` 看的是所有語句錯誤、不分錯誤碼。在 MariaDB 11.4.13 上，`max_statement_time`（ERROR 1969）、`innodb_lock_wait_timeout`（ERROR 1205）、`max_binlog_cache_size`（ERROR 1197）、`idle_transaction_timeout`（ERROR 2006）被觸發時，這幾種錯誤算不算進 `performance_schema.events_statements_summary_by_digest` 的 `SUM_ERRORS`，以及 `mysqld_exporter` v0.21.0 的 `mysql_perf_schema_events_statements_sum_errors`；另外看管理連線的名額（CONNECTION ADMIN 的額外名額）被用掉時哪些連線計數會動、exporter 連不連得進去。假設在 `catalog/refs.d/mariadb-trips.yaml`（`exp-mariadb-trips`）。

## 怎麼跑

```bash
./run.sh      # 全部情境（T0–T6），約 2 分鐘，輸出 results/run-YYYYMMDD.md
```

compose project 是 `at-mdbtrips`，不開任何 host port，不起 Prometheus，結束時（含中途失敗）`docker compose down -v`。每個情境讀「前、後」兩次：(a) `SUM(SUM_ERRORS)`（`by_digest` 與 `global_by_event_name` 兩張表）、(c) 該情境的 global status、(b) 從 exporter 容器內讀一次 `/metrics`。每個情境先做「對照」：同樣的流程不設上限、不出錯；「淨差」＝情境的差－對照的差（`diff.py`）。T5 以外同時最多 4 條連線；T5 最多約 13 條，全部閒置。T5 不用前後讀 `/metrics`，改由一條事先開好的觀察連線（`adm`）在每步前後讀 `Connection_errors_max_connections`、`Aborted_connects`、`Threads_connected`、`Max_used_connections`。

| 服務 | 映像 | 用途 |
|---|---|---|
| mdb | mariadb:11.4 | `--performance-schema=ON`、`--log-bin`、`--innodb-buffer-pool-size=64M`；mem_limit 768m |
| exporter | prom/mysqld-exporter:v0.21.0 | `--mysqld.address`、`--mysqld.username` 加 `--collect.perf_schema.eventsstatementssum`（其他用預設 collector） |

資料（`init.sql`）：`app.hot` 2 列（row lock 用）、`app.big`（T4 的 INSERT 用，開始時 0 列）；帳號 `exporter`（沒有 CONNECTION ADMIN）、`app`（一般帳號）、`adm`（CONNECTION ADMIN 與 PROCESS）。

## 情境

| 代號 | 做什麼 |
|---|---|
| T0 | 版本、`setup_consumers`、exporter 旗標；量法本身動不動；一句語法錯（`SELEC 1`） |
| T1 | `max_statement_time=1` 下 `SELECT SLEEP(3)` ×3 |
| T2 | 另一條連線拿著 row lock，`innodb_lock_wait_timeout=1` 先到期 ×2 |
| T3 | 同上，`max_statement_time=1` 先到期（`innodb_lock_wait_timeout` 預設 50）×2 |
| T4 | `max_binlog_cache_size=4096` 下，交易裡一句 `INSERT … SELECT` 寫入 50 列 × 1000 字元 ×2（session `binlog_format=ROW`） |
| T4b | 同樣的上限下，每個交易一句只寫一列 8000 字元的 INSERT ×2；同一個交易裡兩句 ×1 |
| T5 | `SET GLOBAL max_connections=3` 之後的實際值；`max_connections=10`：一般帳號填滿、(i) 再一條一般帳號、(ii) CONNECTION ADMIN 帳號用額外名額、(iii) 再一條、(iv) 讀 `/metrics`、還原後再讀 |
| T6 | `idle_transaction_timeout=2`、`BEGIN` 後閒置 4 秒，再送一句 |

## 結果（2026-12-06）

`results/run-20261206.md`。實際版本 `11.4.13-MariaDB-ubu2404-log`。

| 代號 | 用戶端收到 | by_digest SUM_ERRORS 淨差 | metric 淨差 | 其他計數淨差 |
|---|---|---|---|---|
| T0 | ERROR 1064 ×1 | +0 | +0 | global_by_event_name +1（statement/sql/error） |
| T1 | ERROR 1969 ×3 | +3 | +3 | Max_statement_time_exceeded +3 |
| T2 | ERROR 1205 ×2 | +2 | +2 | Innodb_row_lock_waits +2 |
| T3 | ERROR 1969 ×2 | +2 | +2 | Innodb_row_lock_waits +2、Max_statement_time_exceeded +2 |
| T4 | ERROR 1197 ×2 | +2 | +2 | Binlog_cache_use −2、Binlog_cache_disk_use −2（失敗的交易不算，對照各 +2） |
| T4b | ERROR 1197 ×1 | +1 | +1 | 單列 8000 字元的那句沒有錯誤 |
| T6 | ERROR 2006 ×2 | +0 | +0 | Aborted_clients +1 |

- 1969、1205、1197 都算進 `by_digest` 的 `SUM_ERRORS`，metric 的值每次都與它相同。
- 語法錯（1064）不算進 `by_digest` 與 metric，只算進 `global_by_event_name` 的 `statement/sql/error`。
- exporter 每讀一次 `/metrics`，`global_by_event_name` 加 1（`statement/sql/error`），`by_digest` 與 metric 不動。
- `idle_transaction_timeout` 到期時伺服器關掉連線，用戶端那一句沒有送到伺服器：兩張表與 metric 都不動，只有 `Aborted_clients` +1。
- `max_connections` 的最小值是 10：設 3 時有 warning 1292，實際是 10。
- T5（`max_connections=10`，觀察連線佔一個一般名額）：

| 步驟 | 用戶端收到 | Connection_errors_max_connections | Aborted_connects | Threads_connected | Max_used_connections |
|---|---|---|---|---|---|
| 1 一般帳號再開 9 條 | 全部連上 | +0 | +0 | +9 | +8 |
| (i) 再一條一般帳號 | ERROR 1040 | +0 | +1 | +0 | +1 |
| (ii) CONNECTION ADMIN 帳號一條 | 連上（額外名額） | +0 | +0 | +1 | +0 |
| (iii) 同一種帳號再一條 | ERROR 2002（內含 1040） | +1 | +1 | +0 | +0 |
| (iv) 讀 `/metrics` | `mysql_up 0`，沒有 `mysql_global_status_` 行 | +1 | +1 | +0 | +0 |

- 一般名額滿時被拒只算 `Aborted_connects`；連額外名額也滿時被拒才算 `Connection_errors_max_connections`。還原後 `/metrics` 是 `mysql_up 1`、`connection_errors_total{error="max_connections"} 2`、`aborted_connects 3`。

## 限制

- T5 只試了 unix socket 上的 `mariadb` 用戶端；(i) 與 (iii) 算進不同計數、(iii) 是 TLS handshake 階段的錯誤，原因沒有查。只有一般名額滿時 exporter 被拒的樣子沒有試；SUPER 帳號、thread pool 的 extra_port 沒有試。
- T4 只試了 `binlog_format=ROW`；預設的 MIXED 下同樣的句子會不會觸發沒有試。單一事件超過上限卻不出錯（T4b）的原因沒有查。
- exporter 讀 `/metrics` 時哪一句出錯沒有查。
- 只在前後各讀一次 `/metrics`，沒有起 Prometheus、沒有算 `rate`。
- 原因沒有查：ERROR 2006 之前伺服器有沒有送錯誤封包。
