#!/usr/bin/env bash
# bad SQL 的輕量實驗（MariaDB 11.4）。約 3 分鐘，結束後 docker compose down -v。
#   B0 預設值：相關參數與 status 有沒有
#   B1 全表掃描：Select_scan、Handler_read_rnd_next、buffer pool 的計數；Slow_queries；重啟後第一次與第二次掃描
#   B2 heavy join：join_cache_level 0／預設、join_buffer_size 最小；slow log 的 Rows_examined
#   B3 大排序：sort_buffer_size 預設／最小／32K；max_length_for_sort_data 最小
#   B4 暫存表：GROUP BY 在不同的 tmp_table_size／max_heap_table_size 下；blob 的 DISTINCT；tmp_disk_table_size 最小
#   B5 回傳大量資料：Bytes_sent 的 session 與 global
#   B6 連線上限：max_connections 的下限；max_user_connections=1
#   B7 checkpoint age 與 mysqld_exporter 預設輸出裡有沒有這些計數
#   B8 idle_transaction_timeout、innodb_lock_wait_timeout、max_binlog_cache_size、binlog_cache_size
# 「差」的讀法見 delta.py：同一條連線在語句前後讀 SHOW SESSION STATUS 與 SHOW GLOBAL STATUS，
# 另開一條連線把語句換成 DO 1 做對照，淨差＝差－對照。整輪同時最多 3 條連線（含 exporter）。
# 用法：./run.sh（輸出 results/run-YYYYMMDD.md）。時間用 host 的 wall clock。
set -u
cd "$(dirname "$0")"
OUT=results/run-$(date +%Y%m%d).md
DC="docker compose"
log() { echo "$*" | tee -a "$OUT"; }
code() { log '```'; tee -a "$OUT"; log '```'; }
MDB="mariadb -uroot -prootpw"
# q <sql>：-N；qt：表格；qv：直式。用 stdin 送、-f（出錯繼續）
q()  { echo "$1" | $DC exec -T mdb $MDB -N -f app 2>&1 | grep -v 'Using a password'; }
qt() { echo "$1" | $DC exec -T mdb $MDB -t -f app 2>&1 | grep -v 'Using a password'; }
qv() { echo "$1" | $DC exec -T mdb $MDB -E -f app 2>&1 | grep -v 'Using a password'; }
D()  { python3 delta.py "$@" 2>&1; }
section() { log ""; log "## $1  ($(date +%T))"; }
ready() { for i in $(seq 1 60); do [ "$(q 'SELECT COUNT(*) FROM app.t' 2>/dev/null)" = 20000 ] && return 0; sleep 2; done; return 1; }
gstat() { q "SHOW GLOBAL STATUS WHERE Variable_name IN ($1)" | tr '\t' '=' | tr '\n' ' '; }
# bgsql <名稱> <sql>：背景一條連線，輸出寫到容器裡的 /tmp/<名稱>.out
bgsql() { $DC exec -d -T mdb sh -c "printf '%s\n' \"$2\" | $MDB -t -f -vv --disable-reconnect app >/tmp/$1.out 2>&1"; }
bgout() { $DC exec -T mdb sh -c "grep -v 'Using a password' /tmp/$1.out | grep -v '^Bye\$' | grep -v '^--------------\$' | grep -v '^\$'"; }

trap '$DC --profile exporter down -v >/dev/null 2>&1' EXIT
mkdir -p results; : > "$OUT"
$DC --profile exporter down -v >/dev/null 2>&1
T0=$(date +%s)
log "# run $(date '+%F %T')"
log ""
$DC up -d mdb >/dev/null 2>&1 || { log "compose up 失敗"; $DC ps -a | code; exit 1; }
ready || { log "init.sql 沒有在 120 秒內完成"; exit 1; }
log "- 版本：$(q 'SELECT VERSION()')"
log "- 資料：app.t $(q 'SELECT COUNT(*) FROM t') 列、app.j1 $(q 'SELECT COUNT(*) FROM j1') 列、app.j2 $(q 'SELECT COUNT(*) FROM j2') 列"
log "- 啟動參數：--innodb-buffer-pool-size=64M --innodb-buffer-pool-dump-at-shutdown=0 --innodb-buffer-pool-load-at-startup=0 --log-bin=mdb-bin --server-id=1"
log "- compose up 完成 $(date +%T)"

# ---------- B0 ----------
section "B0 預設值（還沒改任何設定）"
log "SHOW GLOBAL VARIABLES（列出的才存在）："
qt "SHOW GLOBAL VARIABLES WHERE Variable_name IN ('version','join_cache_level','join_buffer_size','sort_buffer_size','tmp_table_size','tmp_memory_table_size','max_heap_table_size','tmp_disk_table_size','query_cache_type','innodb_adaptive_hash_index','innodb_doublewrite','innodb_undo_tablespaces','log_slow_filter','long_query_time','idle_transaction_timeout','innodb_lock_wait_timeout','max_user_connections','extra_port','slow_query_log','min_examined_row_limit','max_connections','binlog_format','binlog_cache_size','max_binlog_cache_size','innodb_rollback_on_timeout')" | code
for v in join_cache_level join_buffer_size sort_buffer_size tmp_table_size tmp_memory_table_size max_heap_table_size tmp_disk_table_size query_cache_type innodb_adaptive_hash_index innodb_doublewrite innodb_undo_tablespaces log_slow_filter long_query_time idle_transaction_timeout innodb_lock_wait_timeout max_user_connections extra_port; do
  [ "$(q "SELECT COUNT(*) FROM information_schema.GLOBAL_VARIABLES WHERE VARIABLE_NAME='$v'")" = 1 ] || log "變數 $v：沒有"
done
log "SHOW GLOBAL STATUS（列出的才存在）："
qt "SHOW GLOBAL STATUS WHERE Variable_name IN ('Innodb_checkpoint_age','Innodb_checkpoint_max_age','Bytes_sent','Tmp_space_used','Innodb_os_log_fsyncs','Binlog_cache_disk_use','Slave_skipped_errors')" | code
for s in Innodb_checkpoint_age Innodb_checkpoint_max_age Bytes_sent Tmp_space_used Innodb_os_log_fsyncs Binlog_cache_disk_use Slave_skipped_errors; do
  n=$(q "SELECT COUNT(*) FROM information_schema.GLOBAL_STATUS WHERE VARIABLE_NAME='$s'")
  log "status $s：$([ "$n" = 1 ] && echo 有 || echo 沒有)"
done

# ---------- B1 ----------
BP="Select_scan,Handler_read_rnd_next,Innodb_buffer_pool_read_requests,Innodb_buffer_pool_reads,Innodb_buffer_pool_read_ahead,Innodb_data_reads,Slow_queries"
SCAN="SELECT COUNT(*) FROM t WHERE k = 500;"
section "B1 全表掃描：$SCAN（k 沒有 index，2 萬列）"
log "EXPLAIN："
qt "EXPLAIN $SCAN" | code
log "第一次掃描（buffer pool 裡已有 init.sql 寫入的頁；slow_query_log=0、long_query_time=10）："
D --counters "$BP" --stmt "$SCAN" | code
LQ="SET SESSION long_query_time=0; $SCAN SET SESSION long_query_time=10;"
LQB="SET SESSION long_query_time=0; SET SESSION long_query_time=10;"
log "語句的位置放三句：$LQ（對照：$LQB）。slow_query_log=0："
D --counters "Slow_queries" --stmt "$LQ" --baseline "$LQB" | code
q "SET GLOBAL slow_query_log=1, GLOBAL log_output='TABLE'" >/dev/null
log "SET GLOBAL slow_query_log=1、log_output='TABLE' 之後，同樣的三句："
D --counters "Slow_queries" --stmt "$LQ" --baseline "$LQB" | code
log "log_slow_filter 只留 not_using_index、long_query_time 維持預設 10（slow_query_log=1）："
D --counters "Slow_queries,Select_scan" --pre "SET SESSION log_slow_filter='not_using_index';" --stmt "$SCAN" | code
log "同上，另把 log_queries_not_using_indexes 設成 ON："
D --counters "Slow_queries,Select_scan" --pre "SET SESSION log_slow_filter='not_using_index'; SET SESSION log_queries_not_using_indexes=ON;" --stmt "$SCAN" | code
log "這時 mysql.slow_log 裡含 k = 500 的列（query_time 只看是否小於 1 秒）："
qt "SELECT query_time < 1 AS under_1s, rows_sent, rows_examined, LEFT(sql_text,45) AS sql_text FROM mysql.slow_log WHERE sql_text LIKE '%k = 500%'" | code
log "@@log_slow_filter 預設值（全域）：$(q 'SELECT @@GLOBAL.log_slow_filter')；@@log_queries_not_using_indexes：$(q 'SELECT @@GLOBAL.log_queries_not_using_indexes')"
q "TRUNCATE mysql.slow_log" >/dev/null
log ""
log "重啟 mdb（docker compose restart；buffer pool 不 dump 也不 load）："
$DC restart mdb >/dev/null 2>&1
for i in $(seq 1 60); do [ "$(q 'SELECT 1' 2>/dev/null)" = 1 ] && break; sleep 1; done
log "重啟後（只用 SELECT 1 確認連得上，沒有碰 app.t）Innodb_buffer_pool_pages_data：$(q "SELECT VARIABLE_VALUE FROM information_schema.GLOBAL_STATUS WHERE VARIABLE_NAME='INNODB_BUFFER_POOL_PAGES_DATA'")"
log "重啟後第一次掃描："
D --counters "$BP" --stmt "$SCAN" | code
log "第二次掃描："
D --counters "$BP" --stmt "$SCAN" | code
q "SET GLOBAL slow_query_log=1, GLOBAL log_output='TABLE'" >/dev/null

# ---------- B2 ----------
JOIN="SELECT COUNT(*) AS LBL FROM j1 JOIN j2 ON j1.x = j2.x;"
JC="Select_full_join,Select_scan,Handler_read_rnd_next,Innodb_buffer_pool_read_requests"
section "B2 heavy join：$JOIN（j1、j2 各 500 列，x 沒有 index）"
for v in "lvl0|SET SESSION join_cache_level=0;" "lvl2|" "minbuf|SET SESSION join_buffer_size=128;"; do
  n=${v%%|*}; pre=${v#*|}
  log "設定 $n（pre：${pre:-沒有，join_cache_level 與 join_buffer_size 都是預設}）。EXPLAIN 的 Extra："
  q "$pre EXPLAIN ${JOIN/LBL/$n}" | cut -f10 | code
  D --counters "$JC" --pre "$pre SET SESSION long_query_time=0;" --stmt "${JOIN/LBL/$n}" --post "SET SESSION long_query_time=10;" | code
done
log "mysql.slow_log 裡這三句的 rows_examined（long_query_time=0 時記下）："
qt "SELECT rows_sent, rows_examined, LEFT(sql_text,60) AS sql_text FROM mysql.slow_log WHERE sql_text LIKE 'SELECT COUNT(*) AS %' ORDER BY start_time" | code
log "join 後加 GROUP BY（預設設定）："
D --counters "Select_full_join,Created_tmp_tables,Handler_tmp_write,Sort_scan,Sort_rows" --stmt "SELECT j1.x, COUNT(*) FROM j1 JOIN j2 ON j1.x = j2.x GROUP BY j1.x;" | code

# ---------- B3 ----------
SORT="SELECT id, c FROM t ORDER BY c;"
SC="Sort_scan,Sort_rows,Sort_merge_passes,Created_tmp_files,Handler_read_rnd,Handler_read_rnd_next"
section "B3 大排序：$SORT（c 沒有 index，2 萬列送回用戶端）"
log "EXPLAIN 的 Extra：$(q "EXPLAIN $SORT" | cut -f10)"
for v in "預設（sort_buffer_size $(q 'SELECT @@sort_buffer_size')）|" "sort_buffer_size=1024（允許的最小值）|SET SESSION sort_buffer_size=1024;" "sort_buffer_size=32768|SET SESSION sort_buffer_size=32768;" "max_length_for_sort_data=4（允許的最小值），sort_buffer_size 預設|SET SESSION max_length_for_sort_data=4;"; do
  log "${v%%|*}："
  D --counters "$SC" --pre "${v#*|}" --stmt "$SORT" | code
done

# ---------- B4 ----------
GRP="SELECT c, COUNT(*) FROM t GROUP BY c;"
TC="Created_tmp_tables,Created_tmp_disk_tables,Handler_tmp_write,Created_tmp_files,Sort_merge_passes"
section "B4 暫存表：$GRP（c 沒有 index，2 萬種值）"
log "EXPLAIN 的 Extra：$(q "EXPLAIN $GRP" | cut -f10)"
MINV=$(q "SET SESSION tmp_table_size=0, max_heap_table_size=0; SELECT CONCAT_WS('、', @@tmp_table_size, @@max_heap_table_size)")
for v in "不調參數|" "tmp_table_size=0、max_heap_table_size=0（各自允許的最小值；設完是 $MINV）|SET SESSION tmp_table_size=0, max_heap_table_size=0;" "tmp_table_size=16384、max_heap_table_size=16384|SET SESSION tmp_table_size=16384, max_heap_table_size=16384;"; do
  log "${v%%|*}："
  D --counters "$TC" --pre "${v#*|}" --stmt "$GRP" | code
done
DIST="SELECT DISTINCT b FROM t;"
log "帶 blob（TEXT）欄位的 DISTINCT：$DIST（10 種值），不調參數。EXPLAIN 的 Extra：$(q "EXPLAIN $DIST" | cut -f10)"
D --counters "$TC" --stmt "$DIST" --show 0 | code
# qn <sql>：只印輸出的行數與錯誤行
qn() { echo "$1" | $DC exec -T mdb $MDB -N -f app 2>&1 | grep -v 'Using a password' | awk '/^ERROR/ {print; next} {n++} END {print "輸出 " n+0 " 行"}'; }
for v in "tmp_table_size=0、max_heap_table_size=0|SET SESSION tmp_table_size=0, max_heap_table_size=0;" "tmp_table_size=16384、max_heap_table_size=16384|SET SESSION tmp_table_size=16384, max_heap_table_size=16384;"; do
  log "tmp_disk_table_size=1024（允許的最小值）、${v%%|*}：$GRP 與 $DIST"
  qn "SET SESSION tmp_disk_table_size=1024; ${v#*|} $GRP" | code
  qn "SET SESSION tmp_disk_table_size=1024; ${v#*|} $DIST" | code
done
log "另一條連線在語句執行時連續查 processlist 的 STATE（約 3000 次；tmp_table_size=16384、max_heap_table_size=16384）："
$DC exec -d -T mdb sh -c "yes \"SELECT STATE FROM information_schema.PROCESSLIST WHERE INFO LIKE 'SELECT c, COUNT(*) FROM t GROUP BY c%';\" | head -3000 | $MDB -N app >/tmp/poll.out 2>&1"
sleep 0.5
q "SET SESSION tmp_table_size=16384, max_heap_table_size=16384; $GRP" >/dev/null
sleep 3
R=$($DC exec -T mdb sh -c "grep -v 'Using a password' /tmp/poll.out | sort | uniq -c"); echo "${R:-（沒有看到：3000 次查詢都沒有對到那一句）}" | code

# ---------- B5 ----------
section "B5 回傳大量資料：SELECT * FROM t（2 萬列）；沒有其他連線"
log "其他連線：$(q "SELECT COUNT(*) FROM information_schema.PROCESSLIST WHERE COMMAND <> 'Daemon' AND ID <> CONNECTION_ID()") 條（不含這一句自己）"
D --counters "Bytes_sent,Bytes_received,Handler_read_rnd_next" --stmt "SELECT * FROM t;" --show 0 | code
log "同一條連線再做一次："
D --counters "Bytes_sent" --stmt "SELECT * FROM t;" --show 0 --no-baseline | code

# ---------- B6 ----------
section "B6 連線上限"
log "SET GLOBAL max_connections=1："
qt "SET GLOBAL max_connections=1; SHOW WARNINGS; SELECT @@max_connections; SET GLOBAL max_connections=151;" | code
CS="'Aborted_connects','Connection_errors_max_connections','Max_used_connections','Connections','Access_denied_errors','Aborted_clients'"
log "SET GLOBAL max_user_connections=1（伺服器以預設 0 啟動）："
qt "SET GLOBAL max_user_connections=1; SELECT @@GLOBAL.max_user_connections;" | code
log "改用帳號層級：ALTER USER u1 WITH MAX_USER_CONNECTIONS 1。u1 第一條連線閒置 8 秒；2 秒後 u1 第二條連線："
q "ALTER USER u1 WITH MAX_USER_CONNECTIONS 1" >/dev/null
B=$(gstat "$CS")
$DC exec -d -T mdb sh -c "(echo 'SELECT 1;'; sleep 8) | mariadb -uu1 -pu1pw app >/tmp/u1a.out 2>&1"
sleep 2
log "這時 u1 的連線：$(q "SELECT CONCAT(USER, ' ', COMMAND) FROM information_schema.PROCESSLIST WHERE USER='u1'")"
$DC exec -T mdb sh -c "mariadb -uu1 -pu1pw app -e 'SELECT 2'; echo exit=\$?" 2>&1 | grep -v 'Using a password' | code
A=$(gstat "$CS")
log "global status 前：$B"
log "global status 後：$A"
log "（前後之間 root 另開了 2 條連線，u1 開了 2 條）"
sleep 7

# ---------- B7 ----------
section "B7 Innodb_checkpoint_age 與 mysqld_exporter v0.21.0 的預設輸出"
log "寫入前：$(gstat "'Innodb_checkpoint_age','Innodb_checkpoint_max_age','Innodb_lsn_current','Innodb_lsn_last_checkpoint'")"
q "INSERT INTO s (pad) SELECT MD5(seq) FROM seq_1_to_5000" >/dev/null
log "INSERT 5000 列（app.s）之後：$(gstat "'Innodb_checkpoint_age','Innodb_checkpoint_max_age','Innodb_lsn_current','Innodb_lsn_last_checkpoint'")"
$DC --profile exporter up -d exporter >/dev/null 2>&1
for i in $(seq 1 20); do $DC exec -T exporter wget -qO- http://localhost:9104/metrics 2>/dev/null | grep -q '^mysql_up 1' && break; sleep 1; done
$DC exec -T exporter wget -qO- http://localhost:9104/metrics > /tmp/at-mdbbadsql-metrics.$$ 2>/dev/null
log "exporter 的旗標：$($DC --profile exporter config exporter 2>/dev/null | sed -n '/command:/,/environment:/p' | grep -- '- ' | sed 's/^ *- //' | tr '\n' ' ')（collector 旗標都沒有加，用預設）"
log "/metrics $(wc -l < /tmp/at-mdbbadsql-metrics.$$) 行；mysql_up：$(grep '^mysql_up ' /tmp/at-mdbbadsql-metrics.$$)"
log "每個字串（不分大小寫）符合的行數、以及符合的 metric 名稱（不含 # HELP／# TYPE 行）："
for s in innodb_checkpoint_age innodb_checkpoint_max_age bytes_sent binlog_cache_disk_use slave_skipped_errors select_full_join sort_merge_passes created_tmp_disk_tables created_tmp_files innodb_data_pending_fsyncs; do
  n=$(grep -v '^#' /tmp/at-mdbbadsql-metrics.$$ | grep -ci "$s")
  names=$(grep -v '^#' /tmp/at-mdbbadsql-metrics.$$ | grep -i "$s" | sed 's/ [^ ]*$//' | head -3 | tr '\n' ' ')
  echo "$s：$n 行 ${names}"
done | code
rm -f /tmp/at-mdbbadsql-metrics.$$
$DC --profile exporter stop exporter >/dev/null 2>&1; $DC --profile exporter rm -f exporter >/dev/null 2>&1

# ---------- B8 ----------
LS="'Aborted_clients','Aborted_connects','Innodb_row_lock_waits','Innodb_row_lock_current_waits','Binlog_cache_use','Binlog_cache_disk_use'"
section "B8a idle_transaction_timeout=3（session）：閒置交易拿著 hot id=1 的鎖，另一條連線等同一列"
B=$(gstat "$LS")
$DC exec -d -T mdb sh -c "(echo 'SET SESSION idle_transaction_timeout=3; BEGIN; UPDATE hot SET v=v+1 WHERE id=1;'; sleep 7; echo 'SELECT v FROM hot WHERE id=1;'; echo 'SELECT 1;') | $MDB -f -vv --disable-reconnect app >/tmp/idle.out 2>&1; echo exit=\$? >>/tmp/idle.out"
sleep 1
bgsql waiter "SET SESSION innodb_lock_wait_timeout=20; SET @t=UNIX_TIMESTAMP(NOW(3)); UPDATE hot SET v=v+10 WHERE id=1; SELECT ROUND(UNIX_TIMESTAMP(NOW(3))-@t) AS waited_s;"
sleep 8
log "閒置的那條連線（idle_transaction_timeout 到期後送 SELECT）："
bgout idle | code
log "等待者（另一條連線）："
bgout waiter | code
log "hot id=1 現在的 v：$(q 'SELECT v FROM hot WHERE id=1')（閒置交易 +1、等待者 +10）"
A=$(gstat "$LS")
log "global status 前：$B"
log "global status 後：$A"

section "B8b innodb_lock_wait_timeout=1（session）：交易裡先 INSERT id=10，再 UPDATE 被鎖住的 id=2"
q "DELETE FROM hot WHERE id >= 10" >/dev/null
B=$(gstat "$LS")
$DC exec -d -T mdb sh -c "(echo 'BEGIN; UPDATE hot SET v=v+1 WHERE id=2;'; sleep 6; echo 'ROLLBACK;') | $MDB app >/dev/null 2>&1"
sleep 1
echo "SET SESSION innodb_lock_wait_timeout=1; BEGIN; INSERT INTO hot VALUES (10,0); UPDATE hot SET v=v+1 WHERE id=2; SELECT COUNT(*) AS id10_in_trx FROM hot WHERE id=10; SELECT @@in_transaction; COMMIT;" | $DC exec -T mdb $MDB -t -f -vv app 2>&1 | grep -v 'Using a password' | grep -v '^Bye$' | grep -v '^--------------$' | grep -v '^$' | code
log "COMMIT 後從別的連線查 hot id=10 的列數：$(q 'SELECT COUNT(*) FROM hot WHERE id=10')；@@innodb_rollback_on_timeout：$(q 'SELECT @@innodb_rollback_on_timeout')"
A=$(gstat "$LS")
log "global status 前：$B"
log "global status 後：$A"
sleep 6

section "B8c max_binlog_cache_size=4096（允許的最小值）：交易寫入超過"
DEF=$(q 'SELECT @@max_binlog_cache_size')
qt "SET GLOBAL max_binlog_cache_size=4096; SHOW WARNINGS; SELECT @@GLOBAL.max_binlog_cache_size;" | code
for n in 200 1000; do
  B=$(gstat "$LS")
  N0=$(q "SELECT COUNT(*) FROM s")
  log "新連線（binlog_format=ROW）：BEGIN; 先 INSERT 1 列; 再 INSERT $n 列（每列 100 字元）; COMMIT; 之後查 s 的列數（交易前 $N0 列）："
  echo "SET SESSION binlog_format=ROW; BEGIN; INSERT INTO s (pad) VALUES ('first'); INSERT INTO s (pad) SELECT REPEAT('x',100) FROM seq_1_to_$n; SELECT @@in_transaction; COMMIT; SELECT COUNT(*) AS rows_in_s FROM s;" | $DC exec -T mdb $MDB -t -f -vv app 2>&1 | grep -v 'Using a password' | grep -v '^Bye$' | grep -v '^--------------$' | grep -v '^$' | code
  A=$(gstat "$LS")
  log "global status 前：$B"
  log "global status 後：$A"
done
q "SET GLOBAL max_binlog_cache_size=$DEF" >/dev/null

section "B8d binlog_cache_size：預設 32768 與 4096（允許的最小值）時，同一個約 10KB 的交易"
for sz in 32768 4096; do
  q "SET GLOBAL binlog_cache_size=$sz" >/dev/null
  B=$(gstat "'Binlog_cache_use','Binlog_cache_disk_use'")
  q "SET SESSION binlog_format=ROW; BEGIN; INSERT INTO s (pad) SELECT REPEAT('y',100) FROM seq_1_to_80; COMMIT;" >/dev/null
  A=$(gstat "'Binlog_cache_use','Binlog_cache_disk_use'")
  log "binlog_cache_size=$sz（新連線、binlog_format=ROW、INSERT 80 列）：前 $B → 後 $A"
done
q "SET GLOBAL binlog_cache_size=32768" >/dev/null

log ""
log "# done $(date '+%F %T')（整輪 $(( $(date +%s) - T0 )) 秒）"
