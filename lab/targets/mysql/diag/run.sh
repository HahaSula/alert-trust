#!/usr/bin/env bash
# 診斷方法的輕量實驗。約 5 分鐘，結束後 docker compose down -v。
#   D1 row lock：閒置交易鎖住一列，另一條連線等它。誰擋誰查不查得到
#   D2 metadata lock：閒置交易讀過表，ALTER 排在後面，再一條 SELECT 排在 ALTER 後面
#   D3 HANDLER OPEN（MariaDB）：沒有交易的閒置連線持有 MDL，看不看得到
#   D4 deadlock：兩個交易相反順序更新兩列。狀態輸出、error log、pt-deadlock-logger
#   D5 sys.diagnostics：在 MariaDB（performance_schema 關／開）與 MySQL 上跑不跑得起來
#   D6 SHOW EXPLAIN FOR／SHOW ANALYZE FOR（MariaDB）：對執行中的語句取計畫
#   D7 sql_errlog plugin（MariaDB）：1062 與 1205 有沒有被記下來
#   D8 events_statements_history（MariaDB，performance_schema=ON）：consumer 預設值、錯誤碼
#   D9 percona-toolkit 3.7.2：pt-kill --print、pt-mysql-summary、pt-stalk --no-stalk 對兩種資料庫；
#      MySQL 8.4 新帳號不走 TLS 的第一次連線
#   D0／D10 預設值：plugin 有沒有載入、相關參數、performance_schema 的 consumer 與 instrument
# 用法：./run.sh（全部，輸出 results/run-YYYYMMDD.md）；./run.sh d4（只跑 D4，約 1 分鐘，輸出 results/run-d4-YYYYMMDD.md）。
# 時間用 host 的 wall clock。
set -u
cd "$(dirname "$0")"
MODE=${1:-all}
if [ "$MODE" = d4 ]; then OUT=results/run-d4-$(date +%Y%m%d).md; else OUT=results/run-$(date +%Y%m%d).md; fi
DC="docker compose"
log() { echo "$*" | tee -a "$OUT"; }
code() { log '```'; tee -a "$OUT"; log '```'; }
# cli <svc>：那一台用的 client 指令
cli() { case "$1" in my) echo "mysql -uroot -prootpw";; *) echo "mariadb -uroot -prootpw";; esac; }
q()   { $DC exec -T "$1" sh -c "$(cli "$1") -N -e \"$2\"" 2>&1 | grep -v 'Using a password'; }
qt()  { $DC exec -T "$1" sh -c "$(cli "$1") -t -e \"$2\"" 2>&1 | grep -v 'Using a password'; }
qv()  { $DC exec -T "$1" sh -c "$(cli "$1") -E -e \"$2\"" 2>&1 | grep -v 'Using a password'; }
# bg <svc> <sql>：背景跑一句（或幾句）就結束
bg()  { $DC exec -d -T "$1" sh -c "$(cli "$1") app -e \"$2\" >/tmp/bg.\$\$.log 2>&1"; }
# hold <svc> <秒> <開頭的 SQL> <結尾的 SQL>：連線保持閒置（client 端 sleep），期間不執行任何語句
hold() { $DC exec -d -T "$1" sh -c "(echo \"$3\"; sleep $2; echo \"$4\") | $(cli "$1") app >/tmp/hold.\$\$.log 2>&1"; }
pt()  { $DC exec -T pt "$@" 2>&1; }
# dsn <svc>：percona-toolkit 的連線字串。MySQL 8.4 的帳號是 caching_sha2_password，perl 寫的工具不加 s=1（走 TLS）連不上
dsn() { case "$1" in my) echo "h=my,u=root,p=rootpw,s=1";; *) echo "h=$1,u=root,p=rootpw";; esac; }
section() { log ""; log "## $1  ($(date +%T))"; }
# loglines <svc>：容器 log 目前的行數；logsince <svc> <行數> <最多幾行>：那之後新增的行
loglines() { $DC logs "$1" 2>&1 | wc -l; }
logdelta() { $DC logs "$1" 2>&1 | tail -n +$(($2+1)); }
logsince() { logdelta "$1" "$2" | head -"$3" | cut -c1-180; }
deadlock() { bg "$1" "BEGIN; UPDATE hot SET v=v+1 WHERE id=1; SELECT SLEEP(2); UPDATE hot SET v=v+1 WHERE id=2; COMMIT"
             bg "$1" "BEGIN; UPDATE hot SET v=v+1 WHERE id=2; SELECT SLEEP(2); UPDATE hot SET v=v+1 WHERE id=1; COMMIT"; sleep 6; }

d4() {
for s in mdb my; do
section "D4 deadlock（$s）：兩個交易以相反順序更新 app.hot 的 id=1、id=2"
L0=$(loglines $s)
deadlock $s
log "SHOW ENGINE INNODB STATUS 的 LATEST DETECTED DEADLOCK 段（前 24 行）："
q $s "SHOW ENGINE INNODB STATUS" | tr '\\' '\n' | sed 's/^n//' | sed -n '/LATEST DETECTED DEADLOCK/,/^TRANSACTIONS/p' | head -24 | code
L1=$(loglines $s)
log "容器 log（error log）在這次 deadlock 期間多了 $((L1-L0)) 行（innodb_print_all_deadlocks=ON，log 的詳細程度是預設值），其中含 deadlock 字樣（不分大小寫）的有 $(logdelta $s $L0 | grep -ci deadlock) 行。前 6 行："
logsince $s $L0 6 | code
if [ $s = my ]; then
  log "這時 performance_schema.error_log 裡含 deadlock 的列："
  R=$(qt my "SELECT LOGGED, PRIO, ERROR_CODE, SUBSYSTEM, LEFT(DATA,60) AS DATA FROM performance_schema.error_log WHERE DATA LIKE '%eadlock%'"); echo "${R:-（沒有任何列）}" | code
  log "log_error_verbosity 預設值：$(q my 'SELECT @@log_error_verbosity')。改成 3 之後再做一次同樣的 deadlock："
  q my "SET GLOBAL log_error_verbosity=3" >/dev/null
  deadlock my
  L2=$(loglines my)
  log "容器 log 多了 $((L2-L1)) 行，其中含 deadlock 字樣的有 $(logdelta my $L1 | grep -ci deadlock) 行。前 6 行："
  logsince my $L1 6 | code
  log "performance_schema.error_log 裡含 deadlock 的列："
  qt my "SELECT LOGGED, PRIO, ERROR_CODE, SUBSYSTEM, LEFT(DATA,60) AS DATA FROM performance_schema.error_log WHERE DATA LIKE '%eadlock%'" | code
fi
log "pt-deadlock-logger（跑一次；結束碼、stdout 行數、stdout 前 4 行、stderr 前 3 行）："
pt sh -c "pt-deadlock-logger $(dsn $s) --run-time 1 --interval 1 >/tmp/dl.out 2>/tmp/dl.err; echo exit=\$?; echo stdout_lines=\$(wc -l < /tmp/dl.out); head -4 /tmp/dl.out | cut -c1-260; head -3 /tmp/dl.err | cut -c1-260" | code
done
}

trap '$DC down -v >/dev/null 2>&1' EXIT
mkdir -p results; : > "$OUT"
$DC down -v >/dev/null 2>&1
log "# run $(date '+%F %T')"
log ""
$DC up -d --wait >/dev/null 2>&1 || { log "compose up 失敗"; $DC ps -a | code; exit 1; }
# healthcheck 在 init.sql 跑完之前就會過，所以另外等到三台都讀得到 app.big 的 10000 列
for s in mdb mdbp my; do for i in $(seq 1 60); do [ "$(q $s 'SELECT COUNT(*) FROM app.big' 2>/dev/null)" = 10000 ] && break; sleep 2; done; done
log "- 版本：mdb $(q mdb 'SELECT VERSION()')（performance_schema=$(q mdb 'SELECT @@performance_schema')）、mdbp $(q mdbp 'SELECT VERSION()')（performance_schema=$(q mdbp 'SELECT @@performance_schema')）、my $(q my 'SELECT VERSION()')（performance_schema=$(q my 'SELECT @@performance_schema')）"
log "- percona-toolkit：$(pt pt-deadlock-logger --version)"
log "- compose up 完成 $(date +%T)"

if [ "$MODE" = d4 ]; then d4; log ""; log "# done $(date '+%F %T')"; exit 0; fi

# ---------- D0：預設值（還沒改任何設定、還沒載入任何 plugin） ----------
section "D0 預設值（mdb，MariaDB）"
log "plugin metadata_lock_info、sql_errlog、thread_pool 相關（沒有列出＝沒有載入）："
qt mdb "SELECT PLUGIN_NAME, PLUGIN_STATUS FROM information_schema.PLUGINS WHERE PLUGIN_NAME IN ('METADATA_LOCK_INFO','SQL_ERROR_LOG','THREAD_POOL_GROUPS','THREAD_POOL_QUEUES')" | code
log "參數："
qv mdb "SELECT @@slow_query_log, @@log_slow_verbosity, @@innodb_status_output, @@innodb_status_output_locks, @@thread_handling, @@extra_port, @@performance_schema, @@innodb_deadlock_report" | code
section "D0 sys.diagnostics（my，剛啟動、還沒做任何情境）"
log "CALL sys.diagnostics(1, 1, 'current')：結束碼、輸出行數、錯誤訊息"
$DC exec -T my sh -c "mysql -uroot -prootpw -e \"CALL sys.diagnostics(1, 1, 'current')\" >/tmp/diag.out 2>/tmp/diag.err; echo exit=\$?; wc -l < /tmp/diag.out; grep -v 'Using a password' /tmp/diag.err | head -3" 2>&1 | code

# ---------- D1：row lock ----------
for s in mdb my; do
section "D1 row lock（$s）：閒置交易鎖住 app.hot id=1，另一條連線 UPDATE 同一列"
hold $s 14 "BEGIN; UPDATE hot SET v=v+1 WHERE id=1;" "COMMIT;"
sleep 2
bg $s "UPDATE hot SET v=v+10 WHERE id=1"
sleep 3
if [ $s = mdb ]; then
  log "information_schema.INNODB_LOCK_WAITS："
  qt $s "SELECT * FROM information_schema.INNODB_LOCK_WAITS" | code
  log "information_schema.INNODB_TRX（部分欄位）："
  qt $s "SELECT trx_id, trx_state, trx_mysql_thread_id, trx_query, trx_rows_locked, trx_rows_modified FROM information_schema.INNODB_TRX" | code
else
  log "performance_schema.data_lock_waits（部分欄位）："
  qt $s "SELECT REQUESTING_ENGINE_TRANSACTION_ID, REQUESTING_THREAD_ID, BLOCKING_ENGINE_TRANSACTION_ID, BLOCKING_THREAD_ID FROM performance_schema.data_lock_waits" | code
fi
log "sys.innodb_lock_waits（部分欄位）："
qv $s "SELECT wait_age_secs, locked_table, locked_index, waiting_pid, waiting_query, blocking_pid, blocking_query, sql_kill_blocking_connection FROM sys.innodb_lock_waits" | code
log "processlist（等待者與阻擋者）："
qt $s "SELECT ID, COMMAND, TIME, STATE, LEFT(INFO,50) AS INFO FROM information_schema.PROCESSLIST WHERE DB='app'" | code
if [ $s = my ]; then
  log "sys.session（部分欄位）："
  qt $s "SELECT conn_id, command, trx_state, LEFT(current_statement,40) AS current_statement, LEFT(last_statement,40) AS last_statement FROM sys.session WHERE db='app'" | code
fi
log "SHOW ENGINE INNODB STATUS 裡有沒有等待的那一段："
q $s "SHOW ENGINE INNODB STATUS" | tr '\\' '\n' | sed 's/^n//' | grep -E "TRX HAS BEEN WAITING|WAITING FOR THIS LOCK|LOCK WAIT" | head -5 | code
log "pt-kill --print（找閒置超過 2 秒的連線，不真的 kill）："
pt pt-kill $(dsn $s) --match-command Sleep --match-db app --idle-time 2 --print --run-time 2 --interval 1 | head -5 | code
sleep 12
done

# ---------- D2：metadata lock ----------
q mdb "INSTALL SONAME 'metadata_lock_info'" >/dev/null
for s in mdb my; do
section "D2 metadata lock（$s）：閒置交易讀過 app.t2，ALTER 排在後面，SELECT 再排在 ALTER 後面"
hold $s 14 "BEGIN; SELECT COUNT(*) FROM t2;" "COMMIT;"
sleep 2
bg $s "SET lock_wait_timeout=20; ALTER TABLE t2 ADD COLUMN c$RANDOM INT"
sleep 1
bg $s "SELECT COUNT(*) FROM t2"
sleep 3
log "processlist："
qt $s "SELECT ID, COMMAND, TIME, STATE, LEFT(INFO,45) AS INFO FROM information_schema.PROCESSLIST WHERE DB='app'" | code
if [ $s = mdb ]; then
  log "information_schema.METADATA_LOCK_INFO（plugin）："
  qt $s "SELECT * FROM information_schema.METADATA_LOCK_INFO" | code
else
  log "performance_schema.metadata_locks（app.t2）："
  qt $s "SELECT OBJECT_NAME, LOCK_TYPE, LOCK_DURATION, LOCK_STATUS, OWNER_THREAD_ID FROM performance_schema.metadata_locks WHERE OBJECT_SCHEMA='app'" | code
  log "sys.schema_table_lock_waits（部分欄位）："
  qv $s "SELECT object_name, waiting_pid, waiting_query, waiting_query_secs, blocking_pid, blocking_lock_type, sql_kill_blocking_connection FROM sys.schema_table_lock_waits" | code
fi
sleep 12
done

# ---------- D3：HANDLER OPEN ----------
section "D3 HANDLER OPEN（mdb）：連線 HANDLER app.t3 OPEN 之後閒置，沒有交易"
hold mdb 8 "HANDLER t3 OPEN;" "HANDLER t3 CLOSE;"
sleep 3
log "information_schema.METADATA_LOCK_INFO："
qt mdb "SELECT * FROM information_schema.METADATA_LOCK_INFO" | code
log "INNODB_TRX 的列數：$(q mdb 'SELECT COUNT(*) FROM information_schema.INNODB_TRX')"
log "processlist："
qt mdb "SELECT ID, COMMAND, TIME, STATE, LEFT(INFO,45) AS INFO FROM information_schema.PROCESSLIST WHERE DB='app'" | code
sleep 7

# ---------- D4：deadlock ----------
d4

# ---------- D5：sys.diagnostics ----------
for s in mdb mdbp my; do
section "D5 sys.diagnostics（$s）"
for args in "1, 1" "4, 2"; do
log "CALL sys.diagnostics($args, 'current')：結束碼、輸出行數、錯誤訊息"
$DC exec -T $s sh -c "$(cli $s) -e \"CALL sys.diagnostics($args, 'current')\" >/tmp/diag.out 2>/tmp/diag.err; echo exit=\$?; wc -l < /tmp/diag.out; grep -v 'Using a password' /tmp/diag.err | head -3" 2>&1 | code
done
if [ $s = my ]; then
  log "CALL sys.diagnostics(1, 1, 'current') 再連續跑 5 次，每次的結束碼、輸出行數、錯誤訊息："
  for i in 1 2 3 4 5; do
    $DC exec -T my sh -c "mysql -uroot -prootpw -e \"CALL sys.diagnostics(1, 1, 'current')\" >/tmp/diag.out 2>/tmp/diag.err; echo \"$i: exit=\$? lines=\$(wc -l < /tmp/diag.out) \$(grep -v 'Using a password' /tmp/diag.err | head -1)\"" 2>&1
  done | code
fi
done

# ---------- D6：SHOW EXPLAIN FOR ----------
section "D6 SHOW EXPLAIN FOR／SHOW ANALYZE FOR（mdb）：對執行中的語句取計畫"
bg mdb "SELECT COUNT(*) FROM big a, big b WHERE a.pad > b.pad"
sleep 2
ID=$(q mdb "SELECT ID FROM information_schema.PROCESSLIST WHERE INFO LIKE 'SELECT COUNT(*) FROM big a%' LIMIT 1")
log "執行中的語句的連線 id：${ID:-（沒有找到，語句已經結束）}"
if [ -n "$ID" ]; then
  log "information_schema.PROCESSLIST 的 MariaDB 欄位："
  qt mdb "SELECT ID, TIME_MS, STAGE, MAX_STAGE, PROGRESS, MEMORY_USED, EXAMINED_ROWS FROM information_schema.PROCESSLIST WHERE ID=$ID" | code
  log "SHOW EXPLAIN FOR $ID："
  qt mdb "SHOW EXPLAIN FOR $ID" | code
  log "SHOW ANALYZE FOR $ID："
  qt mdb "SHOW ANALYZE FOR $ID" | code
  q mdb "KILL QUERY $ID" >/dev/null
  sleep 1
  log "語句結束後再 SHOW EXPLAIN FOR $ID（那條連線已經結束）："
  qt mdb "SHOW EXPLAIN FOR $ID" | code
fi
hold mdb 6 "SELECT 1;" "SELECT 2;"
sleep 2
ID=$(q mdb "SELECT ID FROM information_schema.PROCESSLIST WHERE COMMAND='Sleep' AND DB='app' LIMIT 1")
log "對一條閒置（Sleep）的連線 $ID 執行 SHOW EXPLAIN FOR："
R=$(qt mdb "SHOW EXPLAIN FOR $ID"); echo "${R:-（沒有任何輸出：空的結果，也沒有錯誤）}" | code
sleep 5

section "D6 EXPLAIN FOR CONNECTION（my）：對執行中的語句取計畫"
bg my "SELECT COUNT(*) FROM big a, big b WHERE a.pad > b.pad"
sleep 2
ID=$(q my "SELECT ID FROM information_schema.PROCESSLIST WHERE INFO LIKE 'SELECT COUNT(*) FROM big a%' LIMIT 1")
log "執行中的語句的連線 id：${ID:-（沒有找到，語句已經結束）}"
if [ -n "$ID" ]; then
  log "EXPLAIN FOR CONNECTION $ID："
  qt my "EXPLAIN FOR CONNECTION $ID" | code
  q my "KILL QUERY $ID" >/dev/null
  sleep 1
  log "語句結束後再 EXPLAIN FOR CONNECTION $ID（那條連線已經結束）："
  qt my "EXPLAIN FOR CONNECTION $ID" | code
fi
hold my 6 "SELECT 1;" "SELECT 2;"
sleep 2
ID=$(q my "SELECT ID FROM information_schema.PROCESSLIST WHERE COMMAND='Sleep' AND DB='app' LIMIT 1")
log "對一條閒置（Sleep）的連線 $ID 執行 EXPLAIN FOR CONNECTION："
R=$(qt my "EXPLAIN FOR CONNECTION $ID"); echo "${R:-（沒有任何輸出：空的結果，也沒有錯誤）}" | code
sleep 5

# ---------- D7：sql_errlog ----------
section "D7 sql_errlog plugin（mdb）：重複鍵（1062）與 lock wait timeout（1205）"
q mdb "INSTALL SONAME 'sql_errlog'" >/dev/null
log "INSTALL SONAME 'sql_errlog' 之後的參數："
qt mdb "SHOW GLOBAL VARIABLES LIKE 'sql_error_log%'" | code
q mdb "INSERT INTO app.hot VALUES (1,0)" | code
hold mdb 6 "BEGIN; UPDATE hot SET v=v+1 WHERE id=3;" "COMMIT;"
sleep 1
q mdb "SET innodb_lock_wait_timeout=1; UPDATE app.hot SET v=v+1 WHERE id=3" | code
log "datadir 裡的 sql_errors.log："
$DC exec -T mdb sh -c 'cat /var/lib/mysql/sql_errors.log' 2>&1 | cut -c1-220 | code
sleep 6

# ---------- D8：events_statements_history ----------
section "D8 events_statements_history（mdbp，performance_schema=ON）"
log "setup_consumers 的預設值："
qt mdbp "SELECT NAME, ENABLED FROM performance_schema.setup_consumers WHERE NAME LIKE 'events_statements%'" | code
q mdbp "UPDATE performance_schema.setup_consumers SET ENABLED='YES' WHERE NAME IN ('events_statements_current','events_statements_history','events_statements_history_long')" >/dev/null
q mdbp "INSERT INTO app.hot VALUES (1,0)" | code
log "啟用後，events_statements_history_long 裡有錯誤碼的語句："
qt mdbp "SELECT THREAD_ID, MYSQL_ERRNO, ROWS_EXAMINED, LEFT(SQL_TEXT,50) AS SQL_TEXT FROM performance_schema.events_statements_history_long WHERE MYSQL_ERRNO <> 0" | code

section "D8 語句歷史與錯誤計數（my，沒有改任何設定）"
log "setup_consumers 的預設值："
qt my "SELECT NAME, ENABLED FROM performance_schema.setup_consumers WHERE NAME LIKE 'events_statements%'" | code
log "另一條連線做一次重複鍵（做完就斷線）："
q my "INSERT INTO app.hot VALUES (1,0)" | code
log "從別的連線查 events_statements_history 裡有錯誤碼的語句（第一欄是查詢者自己的 thread id）："
qt my "SELECT PS_CURRENT_THREAD_ID() AS me, THREAD_ID, MYSQL_ERRNO, LEFT(SQL_TEXT,50) AS SQL_TEXT FROM performance_schema.events_statements_history WHERE MYSQL_ERRNO <> 0" | code
log "同一條連線裡先重複鍵、再查自己的 events_statements_history（語句從 stdin 送，--force）："
$DC exec -T my sh -c "(echo 'INSERT INTO app.hot VALUES (1,0);'; echo 'SELECT THREAD_ID, EVENT_ID, MYSQL_ERRNO, LEFT(SQL_TEXT,45) AS SQL_TEXT FROM performance_schema.events_statements_history WHERE THREAD_ID = PS_CURRENT_THREAD_ID();') | mysql -uroot -prootpw -f -t" 2>&1 | grep -v 'Using a password' | code
log "performance_schema.events_errors_summary_global_by_error（1062、1205、1213）："
qt my "SELECT ERROR_NUMBER, ERROR_NAME, SUM_ERROR_RAISED, LAST_SEEN FROM performance_schema.events_errors_summary_global_by_error WHERE ERROR_NUMBER IN (1062,1205,1213)" | code

# ---------- D9：percona-toolkit 其他工具 ----------
for s in mdb my; do
section "D9 percona-toolkit 對 $s"
log "pt-mysql-summary（結束碼與前幾行）："
pt sh -c "pt-mysql-summary --host $s --user root --password rootpw >/tmp/sum.$s 2>/tmp/sum.$s.err; echo exit=\$?; wc -l < /tmp/sum.$s; grep -m4 -E 'Version|Uptime|Databases|Processlist' /tmp/sum.$s; head -3 /tmp/sum.$s.err" | cut -c1-200 | code
if [ $s = my ]; then
  log "新建帳號 ptu（還沒有連過線）；它的驗證 plugin：$(q my "CREATE USER 'ptu'@'%' IDENTIFIED BY 'ptpw'; GRANT PROCESS ON *.* TO 'ptu'@'%'; SELECT plugin FROM mysql.user WHERE user='ptu'")"
  for d in "h=my,u=ptu,p=ptpw" "h=my,u=ptu,p=ptpw,s=1" "h=my,u=ptu,p=ptpw"; do
    log "pt-kill $d --print（結束碼與 stderr 前 2 行）："
    pt sh -c "pt-kill $d --print --run-time 1 --interval 1 --busy-time 60 >/tmp/k.out 2>/tmp/k.err; echo exit=\$?; head -2 /tmp/k.err | cut -c1-220" | code
  done
fi
log "pt-stalk --no-stalk（不等門檻，直接收集一次 5 秒；列出收到的檔案）："
pt sh -c "rm -rf /tmp/stalk.$s; pt-stalk --no-stalk --iterations 1 --run-time 5 --sleep 0 --dest /tmp/stalk.$s --host $s --user root --password rootpw >/tmp/stalk.$s.log 2>&1; echo exit=\$?; ls /tmp/stalk.$s 2>/dev/null | sed 's/^[0-9_]*-//' | sort | tr '\n' ' '; echo; tail -3 /tmp/stalk.$s.log" | cut -c1-600 | code
done

# ---------- D10：MySQL 的預設值 ----------
section "D10 預設值（my，MySQL 8.4.7；log_error_verbosity 在 D4 被改成 3，其餘沒有改）"
log "performance_schema.setup_instruments："
qt my "SELECT NAME, ENABLED, TIMED FROM performance_schema.setup_instruments WHERE NAME='wait/lock/metadata/sql/mdl' OR NAME LIKE 'memory/temptable/%'" | code
log "memory_summary_global_by_event_name 的 memory/temptable/%："
qt my "SELECT EVENT_NAME, CURRENT_NUMBER_OF_BYTES_USED FROM performance_schema.memory_summary_global_by_event_name WHERE EVENT_NAME LIKE 'memory/temptable/%'" | code
log "SHOW GLOBAL STATUS LIKE 'Innodb_redo_log%lsn'："
qt my "SHOW GLOBAL STATUS LIKE 'Innodb_redo_log%lsn'" | code
log "參數："
qv my "SELECT @@innodb_redo_log_capacity, @@slow_query_log, @@log_slow_extra, @@performance_schema_events_statements_history_size, @@performance_schema_events_statements_history_long_size" | code
qv my "SELECT @@temptable_use_mmap" | code

log ""
log "# done $(date '+%F %T')"
