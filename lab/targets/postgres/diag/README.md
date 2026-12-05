# PostgreSQL：告警響了之後的診斷方法

回答一個問題：告警響了之後，在 PostgreSQL 17.11 上查不查得出成因（誰擋誰、暫存檔、慢語句、vacuum 被擋、checkpoint 的原因、backend 被殺），各種 log 參數的預設值，以及 pgbadger v13.4 離線讀 log 能整理出什麼。使用頁：[PostgreSQL](../../../../docs/usage/postgres.md)。

## 怎麼跑

```bash
./run.sh      # 全部情境（D0–D11），約 2 分鐘，輸出 results/run-YYYYMMDD.md
```

compose project 是 `at-pgdiag`，不開任何 host port，不起 exporter 與 Prometheus，結束時 `docker compose down -v`。pgBadger 沒有對應 v13.4 的公開映像，`run.sh` 在執行時用 curl 取 `https://raw.githubusercontent.com/darold/pgbadger/v13.4/pgbadger`（單一 perl 腳本，結果檔記下 sha256 的開頭），放在暫存目錄，`docker compose cp` 到 tool 容器後用 `perl` 直接跑，結束時刪掉。

| 服務 | 映像 | 用途 |
|---|---|---|
| pg | postgres:17.11-alpine | 官方映像的預設；D0 在這台查預設值，之後的情境用 `ALTER SYSTEM`／`SET` 改 |
| pgx | postgres:17.11-alpine | `shared_preload_libraries=pg_stat_statements,auto_explain`、`wal_level=logical` |
| tool | perl:5.40.5-slim | 跑 pgbadger；`network_mode: none`，連不到資料庫 |

兩台資料庫都是 `mem_limit: 256m`，`shared_buffers` 等維持預設；資料只有幾張千列以下的小表（`init.sql`）。

## 情境

| 代號 | 做什麼 |
|---|---|
| D0 | pg 的預設值（log 參數、`track_io_timing`、`max_slot_wal_keep_size`、`compute_query_id` 等）；pgx 的模組參數 |
| D1 | 預設設定下，閒置交易擋住 UPDATE：`pg_blocking_pids`、`pg_locks`、`pg_stat_activity`；再做一次寫暫存檔的排序；log 有沒有留下 |
| D2 | `log_lock_waits=on`：row lock；閒置交易、ALTER、SELECT 排成的 DDL 佇列 |
| D3 | `log_temp_files=0`：暫存檔的 log 行、`pg_stat_database.temp_files` |
| D4 | `log_min_duration_statement`：門檻上下；與 `log_statement='all'` 同時開 |
| D5 | 閒置的 REPEATABLE READ 交易擋住回收：autovacuum 摘要（門檻 600000 與 0）、手動 `VACUUM` 有無 `VERBOSE` |
| D6 | `CHECKPOINT` 與 WAL 觸發的 checkpoint（`max_wal_size=32MB`）；`pg_stat_checkpointer`、`pg_stat_bgwriter`、`pg_stat_wal`、`pg_stat_io`、`pg_stat_slru` |
| D7 | 對執行中的 backend 送 `kill -9`，看 server log |
| D8 | `pg_stat_statements`：沒有 preload 時的錯誤、欄位、`temp_blks_written`、重啟後是否保留 |
| D9 | `auto_explain`：預設與門檻上下 |
| D10 | physical 與 logical slot：`pg_replication_slots` 欄位、logical decoding 的 spill、`pg_ls_replslotdir`、drop 之後 |
| D11 | pgbadger 讀 pg 的 docker log：D1 結束時的前段、整段；text 與 html |

## 結果（2026-12-05）

`results/run-20261205.md`，整輪約 1 分 45 秒。

- 預設 `log_lock_waits` off、`log_temp_files` -1、`log_min_duration_statement` -1、`log_autovacuum_min_duration` 600000、`log_checkpoints` on、`track_io_timing` off、`max_slot_wal_keep_size` -1、`log_line_prefix` `%m [%p] `（D0）。預設下鎖等待與暫存檔都沒有在 log 留下任何一行（D1）。
- `pg_blocking_pids` 對等待者回傳持有者；`pg_locks` 同時列出 granted t 與 f 的列，等待中的列 `waitstart` 有值、持有中的是 null（D1）。DDL 佇列裡 SELECT 的擋住者是 ALTER（D2）。
- `log_lock_waits` 的 DETAIL 是 `Process holding the lock: <pid>. Wait queue: <pid>, <pid>.`；SELECT 那一行的 holding 是閒置交易，與 `pg_blocking_pids` 給的不同（D2）。
- `temporary file` 行有 pid 前綴，下一行是同一個 pid 的 STATEMENT；`temp_files` 是累計值 0、1、3（D3）。
- `log_statement` 已記下的語句，耗時行只有 `duration: N ms`（D4）。
- 門檻 600000 時 autovacuum 跑了幾次但 log 沒有摘要；改成 0 後有 `are dead but not yet removable` 與 `removable cutoff`。`VACUUM (VERBOSE)` 的摘要只送到 client（D5）。
- checkpoint 的 log 有 `immediate force wait` 與 `wal` 旗標；`num_requested` 1 → 8（D6）。`pg_stat_slru` 8 列、`pg_stat_io` 35 列（D6）。
- `kill -9` 後 log 有 `was terminated by signal 9`、`Failed process was running:` 與 `terminating any other active server processes`（D7）。
- `pg_stat_statements` 在正常重啟後保留（D8）；`auto_explain` 只記超過門檻的語句（D9）。
- logical decoding 後 `spill_txns` 1、`spill_count` 13；slot drop 後兩個 view 都是 0 列（D10）。
- pgbadger 在沒有網路的容器裡結束碼 0；預設期間的 log 鎖等待區段是 NO DATASET；Checkpoint causes 表只在 html 報告裡（D11）。

## 限制

- 只看官方映像 `postgres:17.11-alpine`；pgx 的啟動參數只加了 `shared_preload_libraries` 與 `wal_level`。
- 沒有 standby：`pg_stat_replication`、`pg_stat_wal_receiver`、WAL 保留量與 `wal_status` 的轉換沒有試；`pg_stat_progress_vacuum` 要在 vacuum 進行中查，小表跑太快，沒有試。
- 沒有 timed checkpoint（沒有等 `checkpoint_timeout`）；`num_requested` 增加 7 而 log 只有 4 次 checkpoint，原因沒有查。
- `kill -9` 是手動送的，不是 OOM killer。
- pgbadger 的 `-x json` 需要 JSON::XS，容器裡沒有，沒有試；只看報告的幾個區段。
- 沒有做任何 CPU／IO 壓力；`pg_stat_io`、`pg_stat_slru` 的數字只是這個小 lab 的計數，沒有製造競爭。
