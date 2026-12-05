#!/usr/bin/env bash
# 診斷方法的輕量實驗（PostgreSQL 17.11）。約 2 分鐘，結束後 docker compose down -v。
#   D0  預設值：pg（沒改設定）的相關參數；pgx 的 preload 模組參數
#   D1  預設設定下：閒置交易擋住 UPDATE（pg_blocking_pids、pg_locks、pg_stat_activity）與一次暫存檔；log 有沒有留下
#   D2  log_lock_waits=on：row lock 與 DDL 佇列（ALTER 排在閒置交易後、SELECT 排在 ALTER 後）
#   D3  log_temp_files=0：暫存檔的 log 行與 pg_stat_database.temp_files
#   D4  log_min_duration_statement：門檻上下、與 log_statement=all 同時開
#   D5  autovacuum 摘要（門檻 600000 與 0）、手動 VACUUM 有無 VERBOSE
#   D6  checkpoint 的 log（CHECKPOINT 與 WAL 觸發）與 pg_stat_checkpointer、pg_stat_bgwriter、pg_stat_wal、pg_stat_io、pg_stat_slru
#   D7  backend 被 kill -9：server log 的三行
#   D8  pg_stat_statements：沒有 preload 時的錯誤；pgx 上的欄位；重啟後是否保留
#   D9  auto_explain：門檻上下
#   D10 replication slot：physical 與 logical slot 的欄位、spill、pg_ls_replslotdir、drop 之後
#   D11 pgbadger v13.4：離線讀 pg 的 log（D2 之前的一段、整段）
# pgbadger 的腳本在執行時從 GitHub 取 v13.4 tag 的原始檔（raw.githubusercontent.com），放在暫存目錄，結束時刪掉。
# 用法：./run.sh（輸出 results/run-YYYYMMDD.md）。時間用 host 的 wall clock。
set -u
cd "$(dirname "$0")"
OUT=results/run-$(date +%Y%m%d).md
DC="docker compose"
TMP=$(mktemp -d)
log() { echo "$*" | tee -a "$OUT"; }
code() { log '```'; tee -a "$OUT"; log '```'; }
PSQL="psql -X -h 127.0.0.1 -U postgres -d app"
q()  { $DC exec -T "$1" $PSQL -At -c "$2" 2>&1; }
qt() { $DC exec -T "$1" $PSQL -c "$2" 2>&1; }
qx() { $DC exec -T "$1" $PSQL -x -c "$2" 2>&1; }
# qs <svc> [psql 選項]：從 stdin 送多句（出錯繼續）
qs() { local s=$1; shift; $DC exec -T "$s" $PSQL "$@" 2>&1; }
# hold <svc> <application_name> <秒> <開頭 SQL> <結尾 SQL>：連線保持閒置（client 端 sleep）
hold() { $DC exec -d -T -e PGAPPNAME="$2" "$1" sh -c "(echo \"$4\"; sleep $3; echo \"$5\") | $PSQL -q >/dev/null 2>&1"; }
# bgq <svc> <application_name> <SQL>：背景跑一句
bgq() { $DC exec -d -T -e PGAPPNAME="$2" "$1" sh -c "$PSQL -q -c \"$3\" >/dev/null 2>&1"; }
section() { log ""; log "## $1  ($(date +%T))"; }
loglines() { $DC logs --no-log-prefix "$1" 2>&1 | wc -l; }
logdelta() { $DC logs --no-log-prefix "$1" 2>&1 | tail -n +$(($2+1)); }
# 把 log 行裡的時間與 pid 前綴換成固定字樣（只為了好讀；pid 的比對在換掉之前做）
strip() { sed -E 's/^[0-9-]+ [0-9:.]+ UTC \[[0-9]+\] /<ts> [<pid>] /' | cut -c1-200; }
pidof_app() { q pg "SELECT pid FROM pg_stat_activity WHERE application_name='$1' LIMIT 1"; }
terminate() { q "$1" "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE application_name IN ($2)" >/dev/null; }
wait_ready() { for i in $(seq 1 60); do [ "$(q "$1" 'SELECT count(*) FROM big' 2>/dev/null)" = 5000 ] && return 0; sleep 2; done; return 1; }
SPILL="SET work_mem='64kB'; SELECT count(*) FROM (SELECT pad FROM big ORDER BY pad) s;"

trap '$DC down -v >/dev/null 2>&1; rm -rf "$TMP"' EXIT
mkdir -p results; : > "$OUT"
$DC down -v >/dev/null 2>&1
log "# run $(date '+%F %T')"
log ""
curl -sSfL -o "$TMP/pgbadger" https://raw.githubusercontent.com/darold/pgbadger/v13.4/pgbadger || { log "pgbadger 下載失敗"; exit 1; }
$DC up -d --wait >/dev/null 2>&1 || { log "compose up 失敗"; $DC ps -a | code; exit 1; }
# 官方映像的初始化在只聽 unix socket 的暫時 server 上跑；q 走 127.0.0.1，等到正式 server 讀得到 big 的 5000 列
wait_ready pg; wait_ready pgx
$DC cp "$TMP/pgbadger" tool:/opt/pgbadger >/dev/null 2>&1
log "- 版本：pg $(q pg 'SHOW server_version')、pgx $(q pgx 'SHOW server_version')"
log "- pgbadger：$($DC exec -T tool perl /opt/pgbadger --version 2>&1 | head -1)；腳本 sha256 $(sha256sum "$TMP/pgbadger" | cut -c1-16)…；tool 容器 perl $($DC exec -T tool perl -e 'print $^V')"
log "- compose up 完成 $(date +%T)"

# ---------- D0 ----------
section "D0 預設值（pg：官方映像啟動後沒有改任何設定）"
log "pg_settings（setting、boot_val、source）："
qt pg "SELECT name, setting, unit, boot_val, source FROM pg_settings WHERE name IN ('log_lock_waits','deadlock_timeout','log_autovacuum_min_duration','log_checkpoints','log_temp_files','log_min_duration_statement','log_statement','track_io_timing','track_activity_query_size','shared_preload_libraries','session_preload_libraries','max_slot_wal_keep_size','compute_query_id','logical_decoding_work_mem','wal_level','log_line_prefix','log_destination','logging_collector','work_mem','max_wal_size','autovacuum_naptime') ORDER BY name" | code
log "auto_explain、pg_stat_statements 的參數在 pg 上（沒有載入模組）的列數：$(q pg "SELECT count(*) FROM pg_settings WHERE name LIKE 'auto_explain.%' OR name LIKE 'pg_stat_statements.%'")"
log "可用的 extension（pg_available_extensions）："
qt pg "SELECT name, default_version, installed_version FROM pg_available_extensions WHERE name IN ('pg_stat_statements','test_decoding','pg_buffercache') ORDER BY name" | code
section "D0 預設值（pgx：shared_preload_libraries=pg_stat_statements,auto_explain、wal_level=logical）"
qt pgx "SELECT name, setting, unit, boot_val, source FROM pg_settings WHERE name IN ('shared_preload_libraries','wal_level','compute_query_id','pg_stat_statements.max','pg_stat_statements.save','pg_stat_statements.track','auto_explain.log_min_duration','auto_explain.log_analyze') ORDER BY name" | code

# ---------- D1 ----------
section "D1 預設設定下：閒置交易鎖住 hot id=1，另一條連線 UPDATE 同一列；再做一次排序溢出"
L0=$(loglines pg)
TF0=$(q pg "SELECT temp_files FROM pg_stat_database WHERE datname='app'")
hold pg holder 12 "BEGIN; UPDATE hot SET v=v+1 WHERE id=1;" "COMMIT;"
sleep 2
bgq pg waiter "UPDATE hot SET v=v+10 WHERE id=1"
sleep 3
log "pg_blocking_pids（第三欄把 pid 換成 application_name）："
qt pg "SELECT a.application_name, pg_blocking_pids(a.pid) AS blocking_pids, (SELECT string_agg(b.application_name, ',') FROM pg_stat_activity b WHERE b.pid = ANY(pg_blocking_pids(a.pid))) AS blocked_by FROM pg_stat_activity a WHERE a.application_name IN ('holder','waiter') ORDER BY 1" | code
log "pg_locks（holder、waiter 的全部列）："
qt pg "SELECT a.application_name AS app, l.locktype, l.relation::regclass AS rel, l.mode, l.granted, l.waitstart IS NULL AS waitstart_is_null FROM pg_locks l JOIN pg_stat_activity a USING (pid) WHERE a.application_name IN ('holder','waiter') ORDER BY 1, 2, 4" | code
log "pg_stat_activity："
qt pg "SELECT application_name AS app, state, wait_event_type, wait_event, backend_xid IS NOT NULL AS has_xid, backend_xmin IS NOT NULL AS has_xmin, xact_start IS NOT NULL AS has_xact_start, left(query, 40) AS query FROM pg_stat_activity WHERE application_name IN ('holder','waiter') ORDER BY 1" | code
sleep 8
q pg "SELECT 1" >/dev/null
log "排序溢出（work_mem=64kB，排序 big 的 5000 列）："
qs pg -At <<<"$SPILL" | code
sleep 1
TF1=$(q pg "SELECT temp_files FROM pg_stat_database WHERE datname='app'")
log "pg_stat_database（app）的 temp_files：情境前 $TF0，溢出後 $TF1"
log "這段期間 pg 的 log 新增 $(($(loglines pg)-L0)) 行；含 still waiting 的 $(logdelta pg $L0 | grep -c 'still waiting') 行、含 temporary file 的 $(logdelta pg $L0 | grep -c 'temporary file') 行、含 duration: 的 $(logdelta pg $L0 | grep -c 'duration:') 行"
LA=$(loglines pg)

# ---------- D2 ----------
section "D2 log_lock_waits=on（ALTER SYSTEM + pg_reload_conf）：row lock 與 DDL 佇列"
q pg "ALTER SYSTEM SET log_lock_waits = on" >/dev/null; q pg "SELECT pg_reload_conf()" >/dev/null; sleep 1
log "log_lock_waits=$(q pg 'SHOW log_lock_waits')、deadlock_timeout=$(q pg 'SHOW deadlock_timeout')"
L0=$(loglines pg)
hold pg holder 8 "BEGIN; UPDATE hot SET v=v+1 WHERE id=2;" "COMMIT;"
sleep 2
bgq pg waiter "UPDATE hot SET v=v+10 WHERE id=2"
sleep 3
HP=$(pidof_app holder); WP=$(pidof_app waiter)
sleep 6
log "row lock：log 新增的行（等待 3 秒時查到 holder、waiter 的 pid；log 裡的 holder pid 是否等於 holder：$(logdelta pg $L0 | grep -q "Process holding the lock: $HP\. Wait queue: $WP\." && echo yes || echo no)）："
logdelta pg $L0 | grep -v 'checkpoint' | strip | code
L0=$(loglines pg)
hold pg idle_reader 10 "BEGIN; SELECT count(*) FROM t2;" "COMMIT;"
sleep 2
bgq pg alter "ALTER TABLE t2 ADD COLUMN c int"
sleep 1
bgq pg reader "SELECT count(*) FROM t2"
sleep 3
log "DDL 佇列：pg_blocking_pids（換成 application_name）與 pg_stat_activity："
qt pg "SELECT a.application_name AS app, a.state, a.wait_event_type, a.wait_event, (SELECT string_agg(b.application_name, ',') FROM pg_stat_activity b WHERE b.pid = ANY(pg_blocking_pids(a.pid))) AS blocked_by FROM pg_stat_activity a WHERE a.application_name IN ('idle_reader','alter','reader') ORDER BY 1" | code
log "pg_locks（t2 上的鎖）："
qt pg "SELECT a.application_name AS app, l.mode, l.granted, l.waitstart IS NULL AS waitstart_is_null FROM pg_locks l JOIN pg_stat_activity a USING (pid) WHERE l.relation = 't2'::regclass ORDER BY 1, 2" | code
IP=$(pidof_app idle_reader); AP=$(pidof_app alter); RP=$(pidof_app reader)
sleep 6
log "DDL 佇列：log 新增的行（reader 那一行的 holder 是 idle_reader：$(logdelta pg $L0 | grep -q "Process holding the lock: $IP\. Wait queue: $AP, $RP\." && echo yes || echo no)；Wait queue 依序是 alter、reader：$(logdelta pg $L0 | grep -q "Wait queue: $AP, $RP\." && echo yes || echo no)）："
logdelta pg $L0 | grep -v 'checkpoint' | strip | code

# ---------- D3 ----------
section "D3 log_temp_files=0（ALTER SYSTEM + reload）：再做兩次排序溢出"
q pg "ALTER SYSTEM SET log_temp_files = 0" >/dev/null; q pg "SELECT pg_reload_conf()" >/dev/null; sleep 1
L0=$(loglines pg)
for i in 1 2; do $DC exec -T -e PGAPPNAME=spill$i pg $PSQL -At <<<"$SPILL" >/dev/null 2>&1; done
sleep 1
TF2=$(q pg "SELECT temp_files FROM pg_stat_database WHERE datname='app'")
log "pg_stat_database（app）的 temp_files：D1 前 $TF0、D1 後 $TF1、這兩次之後 $TF2"
log "log 新增 $(($(loglines pg)-L0)) 行，含 temporary file 的 $(logdelta pg $L0 | grep -c 'temporary file') 行；每個 temporary file 行的下一行是同一個 pid 的 STATEMENT：$(logdelta pg $L0 | awk '/temporary file/{match($0,/\[[0-9]+\]/); p=substr($0,RSTART,RLENGTH); getline n; if (index(n,p" STATEMENT:")) ok++; else bad++} END{print (bad?"no":"yes")" ("ok+0" 組)"}')。新增的行："
logdelta pg $L0 | grep -v 'checkpoint' | strip | code

# ---------- D4 ----------
section "D4 log_min_duration_statement（同一條連線裡依序 SET）"
L0=$(loglines pg)
qs pg -q <<'EOF' >/dev/null
SET log_min_duration_statement = 250;
SELECT pg_sleep(0.05) AS below_threshold;
SELECT pg_sleep(0.3) AS above_threshold;
SET log_statement = 'all';
SELECT pg_sleep(0.3) AS above_with_log_statement;
EOF
sleep 1
log "送出的語句：門檻 250 ms；pg_sleep(0.05)、pg_sleep(0.3)；再 SET log_statement='all' 後 pg_sleep(0.3)。log 新增 $(($(loglines pg)-L0)) 行，含 below_threshold 的 $(logdelta pg $L0 | grep -c below_threshold) 行："
logdelta pg $L0 | grep -v 'checkpoint' | strip | code
log "含 duration: 的行裡同時有 statement: 的 $(logdelta pg $L0 | grep 'duration:' | grep -c 'statement:') 行、沒有的 $(logdelta pg $L0 | grep 'duration:' | grep -vc 'statement:') 行"

# ---------- D5 ----------
section "D5 autovacuum 與 VACUUM：閒置的 REPEATABLE READ 交易擋住 dead tuple 的回收"
q pg "ALTER SYSTEM SET autovacuum_naptime = '1s'" >/dev/null; q pg "SELECT pg_reload_conf()" >/dev/null
hold pg rr_holder 60 "BEGIN ISOLATION LEVEL REPEATABLE READ; SELECT count(*) FROM av;" "COMMIT;"
sleep 2
log "rr_holder 的 pg_stat_activity：$(q pg "SELECT state || ', backend_xmin ' || CASE WHEN backend_xmin IS NULL THEN 'NULL' ELSE 'set' END FROM pg_stat_activity WHERE application_name='rr_holder'")"
AC0=$(q pg "SELECT autovacuum_count FROM pg_stat_user_tables WHERE relname='av'")
L0=$(loglines pg)
q pg "DELETE FROM av WHERE id <= 1000" | code
for i in $(seq 1 30); do sleep 1; AC1=$(q pg "SELECT autovacuum_count FROM pg_stat_user_tables WHERE relname='av'"); [ "$AC1" -gt "$AC0" ] && break; done
sleep 2
AC1=$(q pg "SELECT autovacuum_count FROM pg_stat_user_tables WHERE relname='av'")
log "log_autovacuum_min_duration=$(q pg 'SHOW log_autovacuum_min_duration')（預設）、autovacuum_naptime=1s：av 的 autovacuum_count $AC0 → $AC1；這段 log 新增的行裡含 automatic vacuum 的 $(logdelta pg $L0 | grep -c 'automatic vacuum') 行"
L0=$(loglines pg)
log "手動 VACUUM av（沒有 VERBOSE）的 client 輸出："
qs pg <<<"VACUUM av;" | code
log "手動 VACUUM (VERBOSE) av 的 client 輸出："
qs pg <<<"VACUUM (VERBOSE) av;" | sed -E 's/[0-9]+ XIDs old/N XIDs old/; s/cutoff: [0-9]+/cutoff: X/; s/relfrozenxid: [0-9]+/relfrozenxid: X/' | grep -v -E '^(INFO|DETAIL):  *(avg |buffer usage|WAL usage|system usage)' | code
log "兩次手動 VACUUM 期間 server log 新增的行裡，含 dead but not yet removable 的 $(logdelta pg $L0 | grep -c 'dead but not yet removable') 行、含 vacuuming 的 $(logdelta pg $L0 | grep -c 'vacuuming') 行"
q pg "ALTER SYSTEM SET log_autovacuum_min_duration = 0" >/dev/null; q pg "SELECT pg_reload_conf()" >/dev/null
sleep 1
L0=$(loglines pg)
q pg "DELETE FROM av WHERE id BETWEEN 1001 AND 1200" | code
for i in $(seq 1 30); do sleep 1; logdelta pg $L0 | grep -q 'automatic vacuum of table "app.public.av"' && break; done
sleep 1
log "log_autovacuum_min_duration=0 之後，log 新增的第一段 automatic vacuum 摘要（N XIDs、cutoff 等數字換成字樣之外照原文）："
logdelta pg $L0 | sed -n '/automatic vacuum of table "app.public.av"/,/system usage/p' | head -12 | strip | sed -E 's/[0-9]+ XIDs old/N XIDs old/; s/cutoff: [0-9]+/cutoff: X/' | code
q pg "ALTER SYSTEM RESET log_autovacuum_min_duration" >/dev/null; q pg "ALTER SYSTEM RESET autovacuum_naptime" >/dev/null; q pg "SELECT pg_reload_conf()" >/dev/null
terminate pg "'rr_holder'"

# ---------- D6 ----------
section "D6 checkpoint：CHECKPOINT 指令與 WAL 觸發（max_wal_size=32MB，每次 INSERT 一列後 pg_switch_wal()）"
CK0=$(q pg "SELECT num_timed || ' ' || num_requested FROM pg_stat_checkpointer")
L0=$(loglines pg)
q pg "CHECKPOINT" | code
sleep 1
q pg "ALTER SYSTEM SET max_wal_size = '32MB'" >/dev/null; q pg "SELECT pg_reload_conf()" >/dev/null; sleep 1
for i in 1 2 3 4 5 6; do q pg "INSERT INTO hot VALUES (100+$i, 0); SELECT pg_switch_wal()" >/dev/null; done
for i in $(seq 1 15); do sleep 1; logdelta pg $L0 | grep -q 'checkpoint complete' && [ "$(logdelta pg $L0 | grep -c 'checkpoint starting')" -ge 2 ] && break; done
sleep 2
log "log 新增的 checkpoint 行（starting 與 complete；complete 行只取到 buffers 數）："
logdelta pg $L0 | grep -E 'checkpoint (starting|complete)' | strip | sed -E 's/(wrote [0-9]+ buffers \([0-9.]+%\)).*/\1 …/' | code
CK1=$(q pg "SELECT num_timed || ' ' || num_requested FROM pg_stat_checkpointer")
log "pg_stat_checkpointer 的 num_timed num_requested：前 $CK0，後 $CK1"
q pg "ALTER SYSTEM RESET max_wal_size" >/dev/null; q pg "SELECT pg_reload_conf()" >/dev/null
for v in pg_stat_checkpointer pg_stat_bgwriter pg_stat_wal pg_stat_io pg_stat_slru; do
  log "$v 的欄位：$(q pg "SELECT string_agg(attname, ', ' ORDER BY attnum) FROM pg_attribute WHERE attrelid = '$v'::regclass AND attnum > 0")；列數 $(q pg "SELECT count(*) FROM $v")"
done
log "pg_stat_io：track_io_timing=$(q pg 'SHOW track_io_timing') 時，read_time、write_time、fsync_time 任一大於 0 的列數 $(q pg 'SELECT count(*) FROM pg_stat_io WHERE read_time > 0 OR write_time > 0 OR fsync_time > 0')；reads 大於 0 的列數 $(q pg 'SELECT count(*) FROM pg_stat_io WHERE reads > 0')；fsyncs 大於 0 的列（backend_type、object、context、fsyncs）："
qt pg "SELECT backend_type, object, context, fsyncs FROM pg_stat_io WHERE fsyncs > 0 ORDER BY 1, 2, 3" | code
log "pg_stat_slru（全部列）："
qt pg "SELECT name, blks_zeroed, blks_hit, blks_read, blks_written, blks_exists, flushes, truncates FROM pg_stat_slru ORDER BY name" | code
log "pg_stat_wal："
qt pg "SELECT wal_records > 0 AS wal_records_gt0, wal_fpi > 0 AS wal_fpi_gt0, wal_bytes > 0 AS wal_bytes_gt0, wal_buffers_full FROM pg_stat_wal" | code

# ---------- D7 ----------
section "D7 backend 被 kill -9：執行 pg_sleep(30) 的連線"
L0=$(loglines pg)
bgq pg victim "SELECT pg_sleep(30) AS victim_query"
sleep 2
VP=$(pidof_app victim)
$DC exec -T pg kill -9 "$VP"
sleep 3
for i in $(seq 1 20); do q pg "SELECT 1" >/dev/null 2>&1 && break; sleep 1; done
log "log 新增的行（前 12 行；kill 的 pid 是不是 log 裡 terminated 那一行的 PID：$(logdelta pg $L0 | grep -q "(PID $VP) was terminated by signal 9" && echo yes || echo no)）："
logdelta pg $L0 | head -12 | strip | sed -E 's/\(PID [0-9]+\)/(PID N)/' | code
log "之後 pg 可以連線：$(q pg 'SELECT 1')"

# ---------- D8 ----------
section "D8 pg_stat_statements"
log "pg（沒有 preload）：CREATE EXTENSION 後查詢"
qs pg <<<"CREATE EXTENSION pg_stat_statements; SELECT count(*) FROM pg_stat_statements; DROP EXTENSION pg_stat_statements;" | code
q pgx "CREATE EXTENSION pg_stat_statements" >/dev/null
for i in 1 2 3; do qs pgx -At <<<"$SPILL" >/dev/null; done
PGSS="SELECT queryid IS NOT NULL AS has_queryid, calls, rows, temp_blks_written > 0 AS temp_blks_written_gt0, left(query, 60) AS query FROM pg_stat_statements WHERE query LIKE '%ORDER BY pad%' AND query NOT LIKE '%pg_stat_statements%'"
log "pgx：排序溢出跑 3 次之後："
qt pgx "$PGSS" | code
log "pg_stat_statements 的欄位數 $(q pgx "SELECT count(*) FROM pg_attribute WHERE attrelid='pg_stat_statements'::regclass AND attnum > 0")；含 userid、dbid、toplevel、queryid、temp_blks_written、wal_bytes：$(q pgx "SELECT count(*) FROM pg_attribute WHERE attrelid='pg_stat_statements'::regclass AND attname IN ('userid','dbid','toplevel','queryid','temp_blks_written','wal_bytes')") 個"
QID=$(q pgx "SELECT queryid FROM pg_stat_statements WHERE query LIKE '%ORDER BY pad%' AND query NOT LIKE '%pg_stat_statements%'")
$DC restart pgx >/dev/null 2>&1
for i in $(seq 1 30); do q pgx "SELECT 1" >/dev/null 2>&1 && break; sleep 1; done
log "docker compose restart pgx 之後（pg_stat_statements.save=$(q pgx 'SHOW pg_stat_statements.save')；同一個 queryid：$( [ "$(q pgx "SELECT queryid FROM pg_stat_statements WHERE query LIKE '%ORDER BY pad%' AND query NOT LIKE '%pg_stat_statements%'")" = "$QID" ] && echo yes || echo no)）："
qt pgx "$PGSS" | code

# ---------- D9 ----------
section "D9 auto_explain（pgx，同一條連線裡依序 SET）"
L0=$(loglines pgx)
qs pgx -q <<'EOF' >/dev/null
SELECT pg_sleep(0.3) AS default_minus1;
SET auto_explain.log_min_duration = 200;
SELECT pg_sleep(0.05) AS below_threshold;
SELECT pg_sleep(0.3) AS above_threshold;
EOF
sleep 1
log "送出的語句：預設（-1）下 pg_sleep(0.3)；門檻 200 ms 後 pg_sleep(0.05)、pg_sleep(0.3)。log 新增 $(($(loglines pgx)-L0)) 行，含 plan: 的 $(logdelta pgx $L0 | grep -c 'plan:') 行，含 default_minus1 的 $(logdelta pgx $L0 | grep -c default_minus1) 行，含 below_threshold 的 $(logdelta pgx $L0 | grep -c below_threshold) 行。新增的行："
logdelta pgx $L0 | strip | code

# ---------- D10 ----------
section "D10 replication slot（pgx，wal_level=logical）"
q pgx "SELECT pg_create_physical_replication_slot('phys1', true)" >/dev/null
q pgx "SELECT pg_create_logical_replication_slot('logi1', 'test_decoding')" >/dev/null
log "pg_replication_slots（建立後，沒有 consumer 連上）："
qx pgx "SELECT slot_name, slot_type, plugin, active, xmin, catalog_xmin IS NOT NULL AS has_catalog_xmin, restart_lsn IS NOT NULL AS has_restart_lsn, wal_status, safe_wal_size, invalidation_reason, inactive_since IS NOT NULL AS has_inactive_since FROM pg_replication_slots ORDER BY slot_name" | code
q pgx "INSERT INTO sp SELECT g, md5(g::text) FROM generate_series(1, 5000) g" >/dev/null
log "一個交易 INSERT sp 5000 列後，在 logical_decoding_work_mem=64kB 的連線用 pg_logical_slot_get_changes 讀 logi1："
qs pgx -At <<<"SET logical_decoding_work_mem = '64kB'; SELECT count(*) AS changes FROM pg_logical_slot_get_changes('logi1', NULL, NULL);" | code
sleep 2
log "pg_stat_replication_slots："
qx pgx "SELECT slot_name, spill_txns, spill_count, spill_bytes > 0 AS spill_bytes_gt0, stream_txns, total_txns, total_bytes > 0 AS total_bytes_gt0 FROM pg_stat_replication_slots" | code
log "pg_ls_replslotdir('logi1')（欄位與列）："
qt pgx "SELECT name, size, modification IS NOT NULL AS has_modification FROM pg_ls_replslotdir('logi1')" | code
log "pg_ls_replslotdir 的輸出欄位：$(q pgx "SELECT string_agg(a, ', ') FROM unnest((SELECT proargnames FROM pg_proc WHERE proname='pg_ls_replslotdir')) a")"
q pgx "SELECT pg_drop_replication_slot('logi1'), pg_drop_replication_slot('phys1')" >/dev/null
sleep 1
log "兩個 slot drop 之後：pg_replication_slots 列數 $(q pgx 'SELECT count(*) FROM pg_replication_slots')、pg_stat_replication_slots 列數 $(q pgx 'SELECT count(*) FROM pg_stat_replication_slots')"

# ---------- D11 ----------
section "D11 pgbadger v13.4（tool 容器，network_mode none）：讀 pg 的 docker log"
$DC logs --no-log-prefix pg > "$TMP/all.log" 2>&1
head -n "$LA" "$TMP/all.log" > "$TMP/a.log"
$DC cp "$TMP/a.log" tool:/tmp/a.log >/dev/null 2>&1; $DC cp "$TMP/all.log" tool:/tmp/all.log >/dev/null 2>&1
log "tool 容器的網路介面：$($DC exec -T tool sh -c 'ls /sys/class/net | tr "\n" " "')；有沒有 DBD::Pg：$($DC exec -T tool perl -e 'print eval { require DBD::Pg; 1 } ? "yes" : "no"')"
# HTML 報告的區段：去掉標籤後印前 260 字；沒有這個 id 就印「沒有這個區段」
HSEC='for my $id (qw(checkpoints-cause-table locks-types-table queries-most-frequent-waiting queries-generating-most-temporary-files)) { my $i = index($s, qq{id="$id"}); if ($i < 0) { print "$id: 沒有這個區段\n"; next } my $t = substr($s, $i, 3000); $t =~ s/<[^>]+>/ /g; $t =~ s/&nbsp;/ /g; $t =~ s/\s+/ /g; print substr($t, 0, 260), "\n" }'
for f in a all; do
  log ""
  log "### $f.log（$( [ $f = a ] && echo "D1 結束時的 log：log_lock_waits、log_temp_files 都是預設" || echo "整段：D0–D7")，$(wc -l < "$TMP/$f.log") 行）"
  log "pgbadger -f stderr --prefix '%m [%p] '，text 與 html 各跑一次：結束碼、stdout／stderr 行數、輸出檔大小"
  $DC exec -T tool sh -c "for x in text html; do perl /opt/pgbadger -q -f stderr --prefix '%m [%p] ' -x \$x -o /tmp/$f.\$x /tmp/$f.log >/tmp/$f.\$x.out 2>&1; echo \"\$x: exit=\$? out_lines=\$(wc -l < /tmp/$f.\$x.out) size=\$(wc -c < /tmp/$f.\$x)\"; done" | code
  log "text 報告：Overall statistics 的事件與暫存檔行、Locks by type 到 Most frequent queries 之間（不含 Example 行）："
  $DC exec -T tool sh -c "grep -E '^(Number of events|Number temporary files)' /tmp/$f.text; sed -n '/^- Locks by type/,/^- Most frequent queries/p' /tmp/$f.text | grep -v -E '^\s*$|Example|^--$|^- Most frequent queries'" | cut -c1-160 | code
  log "text 報告裡含 checkpoint 的行數：$($DC exec -T tool sh -c "grep -ci checkpoint /tmp/$f.text")"
  log "html 報告的四個區段（去掉標籤，前 260 字）："
  $DC exec -T tool perl -e 'local $/; open my $h, "<", $ARGV[0] or die; my $s = <$h>; '"$HSEC" /tmp/$f.html | code
done

log ""
log "# done $(date '+%F %T')"
