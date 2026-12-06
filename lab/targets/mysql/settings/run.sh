#!/usr/bin/env bash
# 調校用的設定值與觸發計數，從 mysqld_exporter v0.21.0 的預設輸出看不看得到（MariaDB 11.4）。約 1 分鐘，結束後 docker compose down -v。
#   S0  版本、exporter 旗標、/metrics 行數、mysql_up、mysql_global_variables_／mysql_global_status_ 的行數
#   S1  變數清單（V）每個名稱：SHOW GLOBAL VARIABLES 的值、/metrics 有沒有 mysql_global_variables_<名稱>、值是否相同
#   S2  SET GLOBAL 之後 metric 會不會跟著變（wait_timeout、max_statement_time、innodb_lock_wait_timeout；max_statement_time 設小數）
#   S3  session 層級的值看不看得到；SET GLOBAL 之後，之前開著的連線與新連線的 session 值
#   S4  計數清單（C）每個名稱：SHOW GLOBAL STATUS 的值、/metrics 有沒有 mysql_global_status_<小寫名稱>
#   S5  帳號層級的上限（CREATE USER … WITH MAX_USER_CONNECTIONS 3）在 /metrics 裡看不看得到
# 比對由 table.py 做。整輪同時最多 3 條連線（含 exporter）。沒有資料表、沒有負載。
# 用法：./run.sh（輸出 results/run-YYYYMMDD.md）。
set -u
cd "$(dirname "$0")"
OUT=results/run-$(date +%Y%m%d).md
DC="docker compose -p at-mdbsettings"
log() { echo "$*" | tee -a "$OUT"; }
code() { log '```'; tee -a "$OUT"; log '```'; }
MDB="mariadb -uroot -prootpw"
q()  { echo "$1" | $DC exec -T mdb $MDB -N -f 2>&1 | grep -v 'Using a password'; }
qt() { echo "$1" | $DC exec -T mdb $MDB -t -f 2>&1 | grep -v 'Using a password'; }
section() { log ""; log "## $1  ($(date +%T))"; }
TMP=$(mktemp -d)
scrape() { $DC exec -T exporter wget -qO- http://localhost:9104/metrics > "$TMP/$1" 2>/dev/null; }
ready() { for i in $(seq 1 60); do scrape probe; grep -q '^mysql_up 1' "$TMP/probe" && return 0; sleep 2; done; return 1; }
# m <檔> <metric 名稱>：符合那個名稱（後面接空白）的行
m() { grep "^$2 " "$TMP/$1"; }

V="wait_timeout,interactive_timeout,max_statement_time,idle_transaction_timeout,idle_write_transaction_timeout,idle_readonly_transaction_timeout,innodb_lock_wait_timeout,innodb_rollback_on_timeout,lock_wait_timeout,max_connections,extra_max_connections,max_user_connections,innodb_max_purge_lag,innodb_max_purge_lag_delay,innodb_lru_scan_depth,innodb_log_file_size,binlog_cache_size,max_binlog_cache_size,binlog_commit_wait_count,binlog_commit_wait_usec,binlog_expire_logs_seconds,expire_logs_days,slave_connections_needed_for_purge,slave_parallel_mode,slave_parallel_threads,thread_pool_max_threads,thread_handling,wsrep_sync_wait,binlog_format"
# 非數字的變數另找的字串
VX="slave_parallel_mode=parallel_mode,optimistic,conservative;thread_handling=one-thread,pool-of-threads;binlog_format=mixed"
C="Aborted_clients,Aborted_connects,Max_statement_time_exceeded,Threads_connected,Connection_errors_max_connections,Innodb_row_lock_waits,Innodb_row_lock_current_waits,Innodb_row_lock_time,Innodb_deadlocks,Innodb_history_list_length,Innodb_buffer_pool_wait_free,Binlog_cache_use,Binlog_cache_disk_use,Slow_queries,Threadpool_threads,Threadpool_idle_threads,Slave_skipped_errors"
inlist() { echo "'$(echo "$1" | sed "s/,/','/g")'"; }

trap '$DC down -v >/dev/null 2>&1; rm -rf "$TMP"' EXIT
mkdir -p results; : > "$OUT"
$DC down -v >/dev/null 2>&1
T0=$(date +%s)
log "# run $(date '+%F %T')"
log ""
$DC up -d >/dev/null 2>&1 || { log "compose up 失敗"; $DC ps -a | code; exit 1; }
ready || { log "exporter 沒有在 120 秒內讀到 mysql_up 1"; exit 1; }
log "- 啟動參數：--innodb-buffer-pool-size=64M"
log "- compose up 完成 $(date +%T)"

# ---------- S0 ----------
section "S0 版本、exporter 旗標、/metrics 的規模"
scrape s0
log "SELECT VERSION()：$(q 'SELECT VERSION()')"
log "exporter 的旗標：$($DC config exporter 2>/dev/null | sed -n '/command:/,/environment:/p' | grep -- '- ' | sed 's/^ *- //' | tr '\n' ' ')（collector 旗標都沒有加，用預設）"
log "exporter 的版本：$(grep '^mysqld_exporter_build_info' "$TMP/s0" | grep -o '[{,]version="[^"]*"' | tr -d '{,')"
log "/metrics 總行數 $(wc -l < "$TMP/s0")；mysql_up：$(m s0 mysql_up)"
log "不含 # HELP／# TYPE 的行：mysql_global_variables_ 開頭 $(grep -c '^mysql_global_variables_' "$TMP/s0") 行；mysql_global_status_ 開頭 $(grep -c '^mysql_global_status_' "$TMP/s0") 行"
log "對照：SHOW GLOBAL VARIABLES $(q 'SHOW GLOBAL VARIABLES' | wc -l) 列；SHOW GLOBAL STATUS $(q 'SHOW GLOBAL STATUS' | wc -l) 列"

# ---------- S1 ----------
section "S1 變數清單（V）：SHOW GLOBAL VARIABLES 與 mysql_global_variables_<名稱>"
scrape s1
q "SHOW GLOBAL VARIABLES WHERE Variable_name IN ($(inlist "$V"))" > "$TMP/s1.show"
log "V 共 $(echo "$V" | tr ',' '\n' | wc -l) 個名稱。下表在同一次 /metrics 讀取之後立刻 SHOW GLOBAL VARIABLES："
log ""
python3 table.py var "$TMP/s1" "$TMP/s1.show" "$V" "$VX" | tee -a "$OUT"
log ""
log "其他相關的 metric（grep，不含 # HELP／# TYPE 行）："
grep -v '^#' "$TMP/s1" | grep -E '^mysql_(version_info|transaction_isolation|galera_)' | code

# ---------- S2 ----------
section "S2 SET GLOBAL 之後 metric 會不會跟著變"
MS="mysql_global_variables_wait_timeout mysql_global_variables_max_statement_time mysql_global_variables_innodb_lock_wait_timeout"
mm() { for n in $MS; do m "$1" "$n" || echo "$n （沒有）"; done; }
scrape s2a
log "改之前（@@GLOBAL：$(q 'SELECT CONCAT_WS(" / ", @@GLOBAL.wait_timeout, @@GLOBAL.max_statement_time, @@GLOBAL.innodb_lock_wait_timeout)')）的 /metrics："
mm s2a | code
q "SET GLOBAL wait_timeout=600; SET GLOBAL max_statement_time=30; SET GLOBAL innodb_lock_wait_timeout=7;" >/dev/null
scrape s2b
log "SET GLOBAL wait_timeout=600、max_statement_time=30、innodb_lock_wait_timeout=7 之後（@@GLOBAL：$(q 'SELECT CONCAT_WS(" / ", @@GLOBAL.wait_timeout, @@GLOBAL.max_statement_time, @@GLOBAL.innodb_lock_wait_timeout)')）的 /metrics："
mm s2b | code
q "SET GLOBAL max_statement_time=0.5;" >/dev/null
scrape s2c
log "SET GLOBAL max_statement_time=0.5 之後（@@GLOBAL.max_statement_time：$(q 'SELECT @@GLOBAL.max_statement_time')）："
m s2c mysql_global_variables_max_statement_time | code
q "SET GLOBAL wait_timeout=28800; SET GLOBAL max_statement_time=0; SET GLOBAL innodb_lock_wait_timeout=50;" >/dev/null
scrape s2d
log "還原成 28800 / 0 / 50 之後："
mm s2d | code

# ---------- S3 ----------
section "S3 session 層級的值看不看得到"
log "一條連線 SET SESSION wait_timeout=111、max_statement_time=2.5、innodb_lock_wait_timeout=33，保持開著約 8 秒；另一條連線在它開著時讀 /metrics、SET GLOBAL wait_timeout=222、開新連線讀 session 值。"
$DC exec -d -T mdb sh -c "(echo 'SET SESSION wait_timeout=111; SET SESSION max_statement_time=2.5; SET SESSION innodb_lock_wait_timeout=33; SELECT CONCAT(\"before: session=\", CONCAT_WS(\" / \", @@SESSION.wait_timeout, @@SESSION.max_statement_time, @@SESSION.innodb_lock_wait_timeout), \" global=\", CONCAT_WS(\" / \", @@GLOBAL.wait_timeout, @@GLOBAL.max_statement_time, @@GLOBAL.innodb_lock_wait_timeout)) AS x;'; sleep 6; echo 'SELECT CONCAT(\"after SET GLOBAL: session wait_timeout=\", @@SESSION.wait_timeout, \" global wait_timeout=\", @@GLOBAL.wait_timeout) AS x;') | $MDB -N -f >/tmp/sess.out 2>&1; echo exit=\$? >>/tmp/sess.out"
sleep 1.5
log "那條連線開著時，processlist 裡 root 的連線數（含讀的這條）：$(q "SELECT COUNT(*) FROM information_schema.PROCESSLIST WHERE USER='root'")"
scrape s3
log "那條連線開著時的 /metrics："
mm s3 | code
q "SET GLOBAL wait_timeout=222;" >/dev/null
log "SET GLOBAL wait_timeout=222 之後開的新連線：$(q 'SELECT CONCAT("new connection: session wait_timeout=", @@SESSION.wait_timeout, " global wait_timeout=", @@GLOBAL.wait_timeout)')"
sleep 6.5
log "開著的那條連線的輸出（SET SESSION 之後一句、約 6 秒後一句；SET GLOBAL 在兩句之間）："
$DC exec -T mdb sh -c "cat /tmp/sess.out" | grep -v 'Using a password' | code
q "SET GLOBAL wait_timeout=28800;" >/dev/null
log "還原後 @@GLOBAL.wait_timeout：$(q 'SELECT @@GLOBAL.wait_timeout')"

# ---------- S4 ----------
section "S4 計數清單（C）：SHOW GLOBAL STATUS 與 mysql_global_status_<小寫名稱>"
log "@@GLOBAL.thread_handling：$(q 'SELECT @@GLOBAL.thread_handling')"
scrape s4
q "SHOW GLOBAL STATUS WHERE Variable_name IN ($(inlist "$C"))" > "$TMP/s4.show"
log "C 共 $(echo "$C" | tr ',' '\n' | wc -l) 個名稱。下表在同一次 /metrics 讀取之後立刻 SHOW GLOBAL STATUS（Threads_connected 等會變動的值，兩次讀取之間可能不同）："
log ""
CX="Connection_errors_max_connections=connection_errors;Innodb_history_list_length=history_list;Innodb_deadlocks=deadlock;Innodb_row_lock_current_waits=row_lock;Slave_skipped_errors=skipped;Threadpool_threads=threadpool;Threadpool_idle_threads=threadpool"
python3 table.py status "$TMP/s4" "$TMP/s4.show" "$C" "$CX" | tee -a "$OUT"

# ---------- S5 ----------
section "S5 帳號層級的上限：CREATE USER … WITH MAX_USER_CONNECTIONS 3"
log "CREATE USER 'limited'@'%' … WITH MAX_USER_CONNECTIONS 3 的輸出（空的表示成功）：$(q "CREATE USER 'limited'@'%' IDENTIFIED BY 'limitedpw' WITH MAX_USER_CONNECTIONS 3;")"
log "mysql.user 裡的上限：$(q "SELECT CONCAT(User, '@', Host, ' max_user_connections=', max_user_connections) FROM mysql.user WHERE User='limited'")"
scrape s5
log "之後的 /metrics（不含 # HELP／# TYPE 行）：grep -i 'max_user_connections' 符合 $(grep -v '^#' "$TMP/s5" | grep -ci 'max_user_connections') 行："
grep -v '^#' "$TMP/s5" | grep -i 'max_user_connections' | code
log "grep -i 'limited' 符合 $(grep -v '^#' "$TMP/s5" | grep -ci 'limited') 行；grep -i 'user=' 符合 $(grep -v '^#' "$TMP/s5" | grep -ci 'user=') 行"
log "@@GLOBAL.userstat：$(q 'SELECT @@GLOBAL.userstat')"

log ""
log "# done $(date '+%F %T')（整輪 $(( $(date +%s) - T0 )) 秒）"
