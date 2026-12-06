#!/usr/bin/env bash
# wait_timeout 與 max_statement_time 的輕量實驗（MariaDB 11.4）。約 2 分鐘，結束後 docker compose down -v。
#   T0  預設值：相關參數與 status 有沒有
#   T1  wait_timeout 到期（不在交易中）：下一句的錯誤；Threads_connected、Aborted_*、processlist 在三個時間點；error log
#   T1b 語句執行中不算閒置：wait_timeout=2 的連線跑 SELECT SLEEP(4)
#   T2  wait_timeout 與交易：閒置交易拿著 row lock，到期後那筆更新與等待者
#   T2b 帶著 HANDLER OPEN 閒置時，另一條連線的 ALTER TABLE；對照：不設 wait_timeout
#   T3  max_statement_time 切掉執行中的查詢（無 index 的四表 join）；SET STATEMENT 寫法；SELECT SLEEP
#   T3b 只切那一句還是整個交易：被切掉的 SELECT、做到一半被切掉的多列 UPDATE
#   T3c 等 row lock 時到期
#   T3d 等 metadata lock 時到期；之後排在後面的 SELECT
#   T3e 被切掉的那一句與 slow log、Slow_queries；全域 max_statement_time 對 CALL
#   T4  mysqld_exporter 預設輸出裡有沒有這些計數
# 「差」的讀法見 delta.py：同一條連線在語句前後讀 SHOW SESSION STATUS 與 SHOW GLOBAL STATUS，
# 另開一條連線把語句換成 DO 1 做對照，淨差＝差－對照。連線被伺服器關掉的情境（T1、T2）讀不到那條連線
# 自己的 session 值，改由另一條連線讀 global。整輪同時最多 4 條連線（含 exporter）。
# 用法：./run.sh（輸出 results/run-YYYYMMDD.md）。時間差用伺服器的 NOW(6)；小節標題的時刻用 host 的 wall clock。
set -u
cd "$(dirname "$0")"
OUT=results/run-$(date +%Y%m%d).md
DC="docker compose -p at-mdbtimeouts"
log() { echo "$*" | tee -a "$OUT"; }
code() { log '```'; tee -a "$OUT"; log '```'; }
MDB="mariadb -uroot -prootpw"
FILT="grep -v 'Using a password' | grep -v '^Bye\$' | grep -v '^--------------\$' | grep -v '^\$'"
# q <sql>：-N；qt：表格；qx：表格並逐句印出語句（-vv）。用 stdin 送、-f（出錯繼續）、-n（每句之後 flush，讓錯誤與輸出照順序）
q()  { echo "$1" | $DC exec -T mdb $MDB -N -f app 2>&1 | grep -v 'Using a password'; }
qt() { echo "$1" | $DC exec -T mdb $MDB -t -f app 2>&1 | grep -v 'Using a password'; }
qx() { echo "$1" | $DC exec -T mdb $MDB -t -f -vv -n app 2>&1 | eval "$FILT"; }
D()  { python3 delta.py "$@" 2>&1; }
section() { log ""; log "## $1  ($(date +%T))"; }
ready() { for i in $(seq 1 60); do [ "$(q 'SELECT COUNT(*) FROM app.t' 2>/dev/null)" = 20000 ] && return 0; sleep 2; done; return 1; }
gstat() { q "SHOW GLOBAL STATUS WHERE Variable_name IN ($1)" | tr '\t' '=' | tr '\n' ' '; }
# bg <名稱> <shell 片段>：背景一條連線；片段的 stdout 餵給 mariadb，輸出寫到容器裡的 /tmp/<名稱>.out
bg() { $DC exec -d -T mdb sh -c "($2) | $MDB -t -f -vv -n --disable-reconnect app >/tmp/$1.out 2>&1; echo exit=\$? >>/tmp/$1.out"; }
bgout() { $DC exec -T mdb sh -c "cat /tmp/$1.out" | eval "$FILT"; }
# 從輸出裡取 <key>=<數字>
val() { grep -o "$1=[0-9][0-9.]*" | head -1 | cut -d= -f2; }
sub() { python3 -c "import sys; print(f'{float(sys.argv[1]) - float(sys.argv[2]):.1f}')" "$1" "$2" 2>/dev/null || echo "?"; }
absdiff() { python3 -c "import sys; print(f'{abs(float(sys.argv[1]) - float(sys.argv[2])):.1f}')" "$1" "$2" 2>/dev/null || echo "?"; }
loglines() { $DC logs mdb 2>&1 | wc -l; }
TS='CONCAT("ts=", UNIX_TIMESTAMP(NOW(6)))'

trap '$DC --profile exporter down -v >/dev/null 2>&1' EXIT
mkdir -p results; : > "$OUT"
$DC --profile exporter down -v >/dev/null 2>&1
T0=$(date +%s)
log "# run $(date '+%F %T')"
log ""
$DC up -d mdb >/dev/null 2>&1 || { log "compose up 失敗"; $DC ps -a | code; exit 1; }
ready || { log "init.sql 沒有在 120 秒內完成"; exit 1; }
log "- 版本：$(q 'SELECT VERSION()')"
log "- 資料：app.t $(q 'SELECT COUNT(*) FROM t') 列、app.j1 $(q 'SELECT COUNT(*) FROM j1') 列、app.j2 $(q 'SELECT COUNT(*) FROM j2') 列、app.ddl $(q 'SELECT COUNT(*) FROM ddl') 列"
log "- 啟動參數：--innodb-buffer-pool-size=64M"
log "- compose up 完成 $(date +%T)"

# ---------- T0 ----------
section "T0 預設值（還沒改任何設定）"
log "SELECT VERSION() 與 SHOW GLOBAL VARIABLES（列出的才存在）："
qt "SELECT VERSION(); SHOW GLOBAL VARIABLES WHERE Variable_name IN ('wait_timeout','interactive_timeout','max_statement_time','idle_transaction_timeout','idle_write_transaction_timeout','idle_readonly_transaction_timeout','net_read_timeout','net_write_timeout','log_warnings','thread_handling','lock_wait_timeout','innodb_lock_wait_timeout','log_error','long_query_time','slow_query_log')" | code
log "SHOW GLOBAL STATUS（列出的才存在）："
qt "SHOW GLOBAL STATUS WHERE Variable_name IN ('Aborted_clients','Aborted_connects','Max_statement_time_exceeded','Threads_connected')" | code
for s in Aborted_clients Aborted_connects Max_statement_time_exceeded Threads_connected; do
  n=$(q "SELECT COUNT(*) FROM information_schema.GLOBAL_STATUS WHERE VARIABLE_NAME='$s'")
  log "status $s：$([ "$n" = 1 ] && echo 有 || echo 沒有)"
done

# ---------- T1 ----------
AB="'Threads_connected','Aborted_clients','Aborted_connects'"
t1() {  # $1 = 說明
  L0=$(loglines)
  bg idle "echo 'SET SESSION wait_timeout=2; SELECT CONCAT(\"id=\", CONNECTION_ID()) AS id;'; sleep 5; echo 'SELECT 1 AS after_idle;'; echo 'SELECT 2 AS second;'"
  sleep 1
  ID=$(bgout idle | val id)
  pl() { q "SELECT COUNT(*) FROM information_schema.PROCESSLIST WHERE ID=$ID"; }
  log "閒置的那條連線（id 寫在輸出裡）SET SESSION wait_timeout=2 之後約 1 秒（還沒到期）：$(gstat "$AB")；processlist 裡那條連線的列數：$(pl)"
  sleep 2.5
  log "約 3.5 秒（已到期、那條連線還沒再送指令）：$(gstat "$AB")；processlist 裡那條連線的列數：$(pl)"
  sleep 3
  log "約 6.5 秒（那條連線在第 5 秒送了 SELECT 1 之後）：$(gstat "$AB")；processlist 裡那條連線的列數：$(pl)"
  log "閒置的那條連線的輸出（mariadb --disable-reconnect -f；exit 是用戶端的結束碼）："
  bgout idle | code
  L1=$(loglines)
  NEW=$($DC logs mdb 2>&1 | tail -n +$((L0+1)))
  log "這段時間 error log（docker logs）新增 $((L1-L0)) 行，其中含 Aborted connection 的 $(echo -n "$NEW" | grep -c 'Aborted connection') 行；含 Aborted connection 的行（去掉時間與連線 id）："
  echo -n "$NEW" | grep 'Aborted connection' | sed -E 's/^.*\[Warning\]/[Warning]/; s/connection [0-9]+/connection <id>/' | code
}
section "T1 wait_timeout=2 到期（不在交易中，log_warnings 預設）：閒置約 5 秒後再送一句"
log "@@GLOBAL.log_warnings：$(q 'SELECT @@GLOBAL.log_warnings')"
t1
section "T1 再做一次：SET GLOBAL log_warnings=1"
q "SET GLOBAL log_warnings=1" >/dev/null
log "@@GLOBAL.log_warnings：$(q 'SELECT @@GLOBAL.log_warnings')"
t1
q "SET GLOBAL log_warnings=2" >/dev/null

# ---------- T1b ----------
section "T1b wait_timeout=2 的連線跑 SELECT SLEEP(4)（執行中不算閒置）"
B=$(gstat "$AB")
qx "SET SESSION wait_timeout=2; SET @t=NOW(6); SELECT SLEEP(4); SELECT ROUND(TIMESTAMPDIFF(MICROSECOND,@t,NOW(6))/1e6,1) AS elapsed_s; SELECT 'still usable' AS after_sleep;" | code
log "global status 前：$B"
log "global status 後：$(gstat "$AB")"

# ---------- T2 ----------
section "T2 wait_timeout=2 與交易：BEGIN、UPDATE hot id=1、閒置 5 秒；另一條連線等同一列"
log "idle_transaction_timeout／idle_write_transaction_timeout／idle_readonly_transaction_timeout（global）：$(q 'SELECT CONCAT_WS(" / ", @@idle_transaction_timeout, @@idle_write_transaction_timeout, @@idle_readonly_transaction_timeout)')"
log "hot id=1 的 v（開始前）：$(q 'SELECT v FROM hot WHERE id=1')"
B=$(gstat "$AB,'Innodb_row_lock_waits'")
bg idle2 "echo 'SET SESSION wait_timeout=2; BEGIN; UPDATE hot SET v=v+1 WHERE id=1; SELECT $TS AS idle_from;'; sleep 5; echo 'SELECT v FROM hot WHERE id=1;'"
sleep 0.5
W=$(qx "SET SESSION innodb_lock_wait_timeout=20; UPDATE hot SET v=v+10 WHERE id=1; SELECT $TS AS got_lock;")
sleep 5
log "閒置交易的那條連線："
bgout idle2 | code
log "等待者（另一條連線，innodb_lock_wait_timeout=20）："
echo "$W" | code
log "等待者拿到鎖的時刻 − 閒置交易最後一句的時刻：$(sub "$(echo "$W" | val ts)" "$(bgout idle2 | val ts)") 秒"
log "hot id=1 的 v（之後）：$(q 'SELECT v FROM hot WHERE id=1')（閒置交易 +1、等待者 +10）"
log "global status 前：$B"
log "global status 後：$(gstat "$AB,'Innodb_row_lock_waits'")"

# ---------- T2b ----------
section "T2b wait_timeout=2 的連線 HANDLER ddl OPEN 後閒置；另一條連線 ALTER TABLE ddl（lock_wait_timeout=10）"
bg hnd "echo 'SET SESSION wait_timeout=2; HANDLER ddl OPEN; HANDLER ddl READ FIRST; SELECT $TS AS idle_from;'; sleep 6; echo 'HANDLER ddl CLOSE;'"
sleep 0.5
W=$(qx "SET SESSION lock_wait_timeout=10; SET @t=NOW(6); ALTER TABLE ddl ADD COLUMN c1 INT; SELECT ROUND(TIMESTAMPDIFF(MICROSECOND,@t,NOW(6))/1e6,1) AS alter_waited_s, $TS AS alter_done;")
sleep 6
log "ALTER 的那條連線："
echo "$W" | code
log "HANDLER 的那條連線："
bgout hnd | code
log "ALTER 結束的時刻 − HANDLER 那條連線最後一句的時刻：$(sub "$(echo "$W" | val ts)" "$(bgout hnd | val ts)") 秒；ddl 的欄位：$(q "SELECT GROUP_CONCAT(COLUMN_NAME ORDER BY ORDINAL_POSITION) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA='app' AND TABLE_NAME='ddl'")"

section "T2b 對照：HANDLER 的那條連線不設 wait_timeout（預設 $(q 'SELECT @@GLOBAL.wait_timeout')）"
bg hnd2 "echo 'HANDLER ddl OPEN; HANDLER ddl READ FIRST;'; sleep 12; echo 'HANDLER ddl CLOSE; SELECT 1 AS handler_conn_alive;'"
sleep 0.5
W=$(qx "SET SESSION lock_wait_timeout=10; SET @t=NOW(6); ALTER TABLE ddl ADD COLUMN c3 INT; SELECT ROUND(TIMESTAMPDIFF(MICROSECOND,@t,NOW(6))/1e6,1) AS alter_waited_s;")
sleep 2.5
log "ALTER 的那條連線："
echo "$W" | code
log "HANDLER 的那條連線（12 秒後 CLOSE）："
bgout hnd2 | code
log "ddl 的欄位：$(q "SELECT GROUP_CONCAT(COLUMN_NAME ORDER BY ORDINAL_POSITION) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA='app' AND TABLE_NAME='ddl'")"

# ---------- T3 ----------
Q="SELECT COUNT(*) FROM j1 a JOIN j2 b ON a.x=b.x JOIN j1 c ON c.x=b.x JOIN j2 d ON d.x=c.x;"
EL="SELECT ROUND(TIMESTAMPDIFF(MICROSECOND,@t,NOW(6))/1e6,2) AS elapsed_s;"
CT="Max_statement_time_exceeded,Handler_read_rnd_next,Aborted_clients"
section "T3 max_statement_time：$Q（join_cache_level=0，四張 500 列的表、x 沒有 index）"
log "不設上限（max_statement_time=0）：語句的位置放 SET @t、查詢、經過時間三句"
D --counters "$CT" --pre "SET SESSION join_cache_level=0;" --stmt "SET @t=NOW(6); $Q $EL" --show 4 | code
log "SET SESSION max_statement_time=0.1；語句的位置放 SET @t、查詢、經過時間、SELECT 'usable' 四句："
D --counters "$CT" --pre "SET SESSION join_cache_level=0; SET SESSION max_statement_time=0.1;" --stmt "SET @t=NOW(6); $Q $EL SELECT 'usable' AS after;" --show 4 | code
log "SET STATEMENT max_statement_time=0.1 FOR <同一句>（session 的 max_statement_time 維持 0）："
D --counters "$CT" --pre "SET SESSION join_cache_level=0;" --stmt "SET @t=NOW(6); SET STATEMENT max_statement_time=0.1 FOR $Q $EL SELECT 'usable' AS after;" --show 4 | code
log "SELECT SLEEP(3) 在 SET SESSION max_statement_time=1 下："
D --counters "Max_statement_time_exceeded,Aborted_clients" --pre "SET SESSION max_statement_time=1;" --stmt "SET @t=NOW(6); SELECT SLEEP(3) AS sleep_ret; $EL SELECT 'usable' AS after;" --show 4 | code
log "同上，逐句印出（mariadb -vv）並 SHOW WARNINGS："
qx "SET SESSION max_statement_time=1; SELECT SLEEP(3) AS sleep_ret; SHOW WARNINGS;" | code

# ---------- T3b ----------
section "T3b 只切那一句還是整個交易"
log "BEGIN、INSERT s 一列（pad='t3b-select'）、被切掉的查詢、@@in_transaction、COMMIT："
qx "SET SESSION join_cache_level=0; BEGIN; INSERT INTO s (pad) VALUES ('t3b-select'); SET STATEMENT max_statement_time=0.1 FOR $Q SELECT @@in_transaction; COMMIT;" | code
log "COMMIT 後從別的連線查 pad='t3b-select' 的列數：$(q "SELECT COUNT(*) FROM s WHERE pad='t3b-select'")"
log "開始前 app.t 裡 k >= 100000 的列數：$(q 'SELECT COUNT(*) FROM t WHERE k >= 100000')；不設上限時 UPDATE t SET k=k+100000（2 萬列）在交易裡要多久（之後 ROLLBACK）："
qx "BEGIN; SET @t=NOW(6); UPDATE t SET k=k+100000; $EL ROLLBACK;" | code
log "BEGIN、INSERT s 一列（pad='t3b-update'）、SET STATEMENT max_statement_time=0.01 FOR UPDATE t SET k=k+100000、交易內查改到的列數、@@in_transaction、COMMIT；前後讀 session 的 Handler_update："
qx "BEGIN; INSERT INTO s (pad) VALUES ('t3b-update'); SHOW SESSION STATUS LIKE 'Handler_update'; SET STATEMENT max_statement_time=0.01 FOR UPDATE t SET k=k+100000; SHOW SESSION STATUS LIKE 'Handler_update'; SELECT COUNT(*) AS changed_in_trx FROM t WHERE k >= 100000; SELECT @@in_transaction; COMMIT;" | code
log "COMMIT 後從別的連線查：app.t 裡 k >= 100000 的列數 $(q 'SELECT COUNT(*) FROM t WHERE k >= 100000')；pad='t3b-update' 的列數 $(q "SELECT COUNT(*) FROM s WHERE pad='t3b-update'")"

# ---------- T3c ----------
LW="'Max_statement_time_exceeded','Innodb_row_lock_waits','Aborted_clients'"
section "T3c 等 row lock 時到期：A 拿著 hot id=2 的鎖；B max_statement_time=1（innodb_lock_wait_timeout 預設 $(q 'SELECT @@GLOBAL.innodb_lock_wait_timeout')）更新同一列"
B=$(gstat "$LW")
bg holder "echo 'BEGIN; UPDATE hot SET v=v+1 WHERE id=2;'; sleep 4; echo 'ROLLBACK;'"
sleep 0.5
qx "SET SESSION max_statement_time=1; BEGIN; INSERT INTO s (pad) VALUES ('t3c'); SET @t=NOW(6); UPDATE hot SET v=v+1 WHERE id=2; $EL SELECT @@in_transaction; COMMIT;" | code
A=$(gstat "$LW")
log "COMMIT 後從別的連線查 pad='t3c' 的列數：$(q "SELECT COUNT(*) FROM s WHERE pad='t3c'")"
log "global status 前：$B"
log "global status 後：$A"
sleep 4

# ---------- T3d ----------
section "T3d 等 metadata lock 時到期：A 在交易中讀過 ddl；B max_statement_time=1、lock_wait_timeout=10 下 ALTER TABLE ddl；C 在 B 等待中 SELECT ddl"
bg mdlholder "echo 'BEGIN; SELECT COUNT(*) FROM ddl;'; sleep 5; echo 'COMMIT;'"
sleep 0.5
bg alter "echo 'SET SESSION max_statement_time=1; SET SESSION lock_wait_timeout=10; SET @t=NOW(6); ALTER TABLE ddl ADD COLUMN c2 INT; $EL SELECT $TS AS alter_end;'"
sleep 0.4
log "B 等待中的 processlist（app 庫、COMMAND=Query 的列）："
qt "SELECT COMMAND, STATE, LEFT(INFO,40) AS info FROM information_schema.PROCESSLIST WHERE DB='app' AND COMMAND='Query' AND ID <> CONNECTION_ID()" | code
C=$(qx "SET @t=NOW(6); SELECT COUNT(*) FROM ddl; $EL SELECT $TS AS select_end;")
sleep 0.5
log "B（ALTER）："
bgout alter | code
log "C（B 等待中送出的 SELECT）："
echo "$C" | code
log "C 回來的時刻與 B 收到錯誤後的時刻相差（絕對值）：$(absdiff "$(echo "$C" | val ts)" "$(bgout alter | val ts)") 秒；ddl 的欄位：$(q "SELECT GROUP_CONCAT(COLUMN_NAME ORDER BY ORDINAL_POSITION) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA='app' AND TABLE_NAME='ddl'")"
sleep 4

# ---------- T3e ----------
section "T3e 被切掉的那一句與 slow log；全域 max_statement_time 對 CALL"
q "SET GLOBAL slow_query_log=1, GLOBAL log_output='TABLE'; TRUNCATE mysql.slow_log;" >/dev/null
log "slow_query_log=1、log_output=TABLE；session long_query_time=0（讀 status 的語句本身也算慢查詢，所以對照不放任何語句、只讀 status）。被切掉的那一句（SET STATEMENT max_statement_time=0.1 FOR <T3 的查詢>）："
D --counters "Slow_queries,Max_statement_time_exceeded" --pre "SET SESSION join_cache_level=0; SET SESSION long_query_time=0;" --stmt "SET STATEMENT max_statement_time=0.1 FOR $Q" --baseline "" --show 2 | code
log "對照：沒被切掉的兩表 join（SELECT COUNT(*) FROM j1 a JOIN j2 b ON a.x=b.x）："
D --counters "Slow_queries,Max_statement_time_exceeded" --pre "SET SESSION join_cache_level=0; SET SESSION long_query_time=0;" --stmt "SELECT COUNT(*) FROM j1 a JOIN j2 b ON a.x=b.x;" --baseline "" --show 2 | code
log "mysql.slow_log 裡 sql_text 含 'JOIN j2' 的列（rows_examined 與 sql_text 前 70 字）："
qt "SELECT rows_examined, LEFT(sql_text,70) AS sql_text FROM mysql.slow_log WHERE sql_text LIKE '%JOIN j2%' ORDER BY start_time" | code
log "符合 'JOIN j2 d' 的列數：$(q "SELECT COUNT(*) FROM mysql.slow_log WHERE sql_text LIKE '%JOIN j2 d%'")；sql_text 恰為 'SELECT COUNT(*) FROM j1 a JOIN j2 b ON a.x=b.x' 的列數：$(q "SELECT COUNT(*) FROM mysql.slow_log WHERE sql_text = 'SELECT COUNT(*) FROM j1 a JOIN j2 b ON a.x=b.x'")"
q "SET GLOBAL slow_query_log=0;" >/dev/null
printf 'CREATE PROCEDURE p() BEGIN SET SESSION join_cache_level=0; %s END\n' "$Q" > /tmp/at-mdbtimeouts-proc.$$
log "建 procedure：$(cat /tmp/at-mdbtimeouts-proc.$$)"
{ echo "DELIMITER //"; sed 's/$/\/\//' /tmp/at-mdbtimeouts-proc.$$; } | $DC exec -T mdb $MDB -f app 2>&1 | grep -v 'Using a password' | code
rm -f /tmp/at-mdbtimeouts-proc.$$
log "app 庫裡的 procedure 數：$(q "SELECT COUNT(*) FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA='app'")"
q "SET GLOBAL max_statement_time=0.1" >/dev/null
log "SET GLOBAL max_statement_time=0.1 之後新連線 CALL p()："
D --counters "Max_statement_time_exceeded" --stmt "SELECT @@max_statement_time AS session_mst; SET @t=NOW(6); CALL p(); $EL" --show 4 | code
q "SET GLOBAL max_statement_time=0" >/dev/null
log "還原後 @@GLOBAL.max_statement_time：$(q 'SELECT @@GLOBAL.max_statement_time')"

# ---------- T4 ----------
section "T4 mysqld_exporter v0.21.0 的預設輸出"
$DC --profile exporter up -d exporter >/dev/null 2>&1
for i in $(seq 1 20); do $DC exec -T exporter wget -qO- http://localhost:9104/metrics 2>/dev/null | grep -q '^mysql_up 1' && break; sleep 1; done
M=/tmp/at-mdbtimeouts-metrics.$$
$DC exec -T exporter wget -qO- http://localhost:9104/metrics > $M 2>/dev/null
G=$(gstat "'Max_statement_time_exceeded','Aborted_clients','Aborted_connects','Threads_connected'")
log "exporter 的旗標：$($DC --profile exporter config exporter 2>/dev/null | sed -n '/command:/,/environment:/p' | grep -- '- ' | sed 's/^ *- //' | tr '\n' ' ')（collector 旗標都沒有加，用預設）"
log "/metrics $(wc -l < $M) 行；mysql_up：$(grep '^mysql_up ' $M)"
log "每個字串（不分大小寫）符合的行數（不含 # HELP／# TYPE 行），以及符合的行原樣："
for s in max_statement_time_exceeded aborted_clients aborted_connects threads_connected; do
  echo "$s：$(grep -v '^#' $M | grep -ci "$s") 行"
  grep -v '^#' $M | grep -i "$s"
done | code
log "讀完 /metrics 之後立刻 SHOW GLOBAL STATUS：$G"
log "mysql_global_status_max_statement_time_exceeded 的值 $(grep '^mysql_global_status_max_statement_time_exceeded ' $M | awk '{print $2}')；SHOW GLOBAL STATUS 的 Max_statement_time_exceeded $(echo "$G" | val Max_statement_time_exceeded)"
rm -f $M
$DC --profile exporter stop exporter >/dev/null 2>&1; $DC --profile exporter rm -f exporter >/dev/null 2>&1

log ""
log "# done $(date '+%F %T')（整輪 $(( $(date +%s) - T0 )) 秒）"
