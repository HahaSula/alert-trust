#!/usr/bin/env bash
# 上限被觸發時的錯誤與計數（MariaDB 11.4 + mysqld_exporter v0.21.0）。約 2 分鐘，結束後 docker compose down -v。
#   T0  版本、performance_schema、exporter 旗標；一句語法錯之後 (a)(b) 動不動（確認量法）
#   T1  max_statement_time=1 下 SELECT SLEEP(3) ×3
#   T2  等 row lock 時 innodb_lock_wait_timeout=1 先到期 ×2
#   T3  等 row lock 時 max_statement_time=1 先到期 ×2
#   T4  max_binlog_cache_size=4096 下，交易裡一句寫入超過這個量的 INSERT … SELECT ×2
#   T4b 同樣的上限下，一句只寫一列 8000 字元的 INSERT ×2；同一個交易裡兩句 ×1
#   T5  SET GLOBAL max_connections=3 的實際值；max_connections=10：一般帳號填滿、(i) 再一條一般帳號、(ii) CONNECTION ADMIN
#       帳號用額外名額、(iii) 再一條、(iv) 讀 /metrics；每步前後由一條事先開好的觀察連線讀四個連線計數
#   T6  idle_transaction_timeout=2 的連線開交易後閒置 4 秒，再送一句
# 每個情境（T5 除外）讀「前、後」兩次：(a) performance_schema 的 SUM(SUM_ERRORS)（by_digest 與
# global_by_event_name）、(b) /metrics 的 mysql_perf_schema_events_statements_sum_errors、(c) 該情境的 global status。
# 一次讀數的順序：(a)、(c)、讀 /metrics。每個情境先做「對照」：同樣的流程不設上限、不出錯，前後差＝讀數本身
# 與 exporter 的查詢造成的差。淨差＝差－對照的差（diff.py）。T5 以外同時最多 4 條連線（含 exporter）；T5 最多約 13 條（全部閒置）。
# 用法：./run.sh（輸出 results/run-YYYYMMDD.md）。小節標題的時刻用 host 的 wall clock。
set -u
cd "$(dirname "$0")"
OUT=results/run-$(date +%Y%m%d).md
DC="docker compose -p at-mdbtrips"
log() { echo "$*" | tee -a "$OUT"; }
code() { log '```'; tee -a "$OUT"; log '```'; }
ROOT="mariadb -uroot -prootpw"
APP="mariadb -uapp -papppw app"
ADM="mariadb -uadm -padmpw"
FILT="grep -v 'Using a password' | grep -v '^Bye\$' | grep -v '^--------------\$' | grep -v '^\$'"
q()  { echo "$1" | $DC exec -T mdb $ROOT -N -f app 2>&1 | grep -v 'Using a password'; }
qt() { echo "$1" | $DC exec -T mdb $ROOT -t -f app 2>&1 | grep -v 'Using a password'; }
# qx <shell 片段>：片段的 stdout 餵給 root 的 mariadb（-t -f -vv -n，出錯繼續、逐句印出）；最後一行是用戶端的結束碼
qx() { $DC exec -T mdb sh -c "($1) | $ROOT -t -f -vv -n --disable-reconnect app 2>&1; echo exit=\$?" | eval "$FILT"; }
# bg <名稱> <用戶端> <shell 片段>：背景一條連線，輸出寫到容器裡的 /tmp/<名稱>.out
bg() { $DC exec -d -T mdb sh -c "($3) | $2 -t -f -vv -n --disable-reconnect >/tmp/$1.out 2>&1; echo exit=\$? >>/tmp/$1.out"; }
bgout() { $DC exec -T mdb sh -c "cat /tmp/$1.out" | eval "$FILT"; }
# conn <用戶端>：開一條新連線送一句；印用戶端輸出與結束碼
conn() { $DC exec -T mdb sh -c "echo 'SELECT CURRENT_USER() AS connected_as;' | $1 -t 2>&1; echo exit=\$?" | grep -v 'Using a password'; }
section() { log ""; log "## $1  ($(date +%T))"; }
scrape() { $DC exec -T exporter wget -qO- http://localhost:9104/metrics 2>/dev/null; }
gstat() { q "SHOW GLOBAL STATUS WHERE Variable_name IN ($1)" | tr '\t' '=' | tr '\n' ' '; }
errs() { local e; e=$(grep -o 'ERROR [0-9]*' | sort | uniq -c | awk '{printf "%s%s %s ×%d", (NR>1?"、":""), $2, $3, $1}'); echo "${e:-沒有錯誤}"; }
DIG="SELECT IFNULL(SUM(SUM_ERRORS),0) FROM performance_schema.events_statements_summary_by_digest"
GBE="SELECT IFNULL(SUM(SUM_ERRORS),0) FROM performance_schema.events_statements_summary_global_by_event_name"
MET=mysql_perf_schema_events_statements_sum_errors
# snap <status 名稱清單>：設 SNAP（k=v）與 MLINE（/metrics 那一行原樣）
snap() {
  local d g st="" m
  d=$(q "$DIG"); g=$(q "$GBE")
  [ -n "$1" ] && st=$(gstat "$1")
  m=$(scrape)
  MLINE=$(echo "$m" | grep "^$MET " || echo "（/metrics 沒有 $MET 這一行）")
  SNAP="digest_SUM_ERRORS=$d global_by_event_name_SUM_ERRORS=$g metric=${MLINE##* } $st"
}
# measure <代號> <說明> <status 清單> <動作函式>：前讀、動作、後讀；把讀數與差寫進結果檔。設 MB、MA、MERR
measure() {
  snap "$3"; MB=$SNAP; local bl=$MLINE
  local o; o=$($4)
  snap "$3"; MA=$SNAP; local al=$MLINE
  MERR=$(echo "$o" | errs)
  log "$1 $2：用戶端輸出（exit 是用戶端的結束碼）："
  echo "$o" | code
  log "/metrics 前：\`$bl\`；後：\`$al\`"
  log "讀數前：$MB"
  log "讀數後：$MA"
  log "差：$(python3 diff.py "$MB" "$MA")"
}
# case <代號> <status 清單> <對照函式> <情境函式>：先對照、再情境；印摘要表
case_() {
  local id=$1 st=$2
  measure "$id" "對照" "$st" "$3"; local cb=$MB ca=$MA cerr=$MERR
  measure "$id" "情境" "$st" "$4"; local b=$MB a=$MA err=$MERR
  log ""
  log "$id 摘要（差＝後－前；淨差＝情境的差－對照的差）："
  log ""
  log "| 代號 | 用戶端收到 | 差 |"
  log "|---|---|---|"
  log "| $id 對照 | $cerr | $(python3 diff.py "$cb" "$ca" | head -1) |"
  log "| $id | $err | $(python3 diff.py "$b" "$a" | head -1) |"
  log ""
  log "$id $(python3 diff.py "$b" "$a" "$cb" "$ca" | tail -1)"
}

trap '$DC down -v >/dev/null 2>&1' EXIT
mkdir -p results; : > "$OUT"
$DC down -v >/dev/null 2>&1
T0=$(date +%s)
log "# run $(date '+%F %T')"
log ""
$DC up -d >/dev/null 2>&1 || { log "compose up 失敗"; $DC ps -a | code; exit 1; }
ready() {
  for i in $(seq 1 60); do
    if $DC logs mdb 2>&1 | grep -q 'init process done' && [ "$(q 'SELECT COUNT(*) FROM app.hot' 2>/dev/null)" = 2 ]; then return 0; fi
    sleep 2
  done; return 1
}
ready || { log "init.sql 沒有在 120 秒內完成"; exit 1; }
for i in $(seq 1 20); do scrape | grep -q '^mysql_up 1' && break; sleep 1; done
log "- 版本：$(q 'SELECT VERSION()')"
log "- 啟動參數：$($DC config mdb 2>/dev/null | sed -n '/command:/,/environment:/p' | grep -- '- ' | sed 's/^ *- //' | tr '\n' ' ')"
log "- exporter 的旗標：$($DC config exporter 2>/dev/null | sed -n '/command:/,/environment:/p' | grep -- '- ' | sed 's/^ *- //' | tr '\n' ' ')"
log "- compose up 完成 $(date +%T)"

# ---------- T0 ----------
section "T0 版本、performance_schema、exporter；一句語法錯之後 (a)(b) 動不動"
qt "SELECT VERSION(), @@performance_schema, @@log_bin, @@binlog_format, @@max_connections, @@extra_max_connections, @@innodb_lock_wait_timeout, @@max_statement_time; SELECT NAME, ENABLED FROM performance_schema.setup_consumers;" | code
log "帳號的權限："
qt "SELECT GRANTEE, GROUP_CONCAT(PRIVILEGE_TYPE ORDER BY PRIVILEGE_TYPE) AS global_privileges FROM information_schema.USER_PRIVILEGES WHERE GRANTEE IN (\"'exporter'@'%'\",\"'app'@'%'\",\"'adm'@'%'\") GROUP BY GRANTEE; SELECT GRANTEE, TABLE_SCHEMA, GROUP_CONCAT(PRIVILEGE_TYPE ORDER BY PRIVILEGE_TYPE) AS schema_privileges FROM information_schema.SCHEMA_PRIVILEGES WHERE GRANTEE IN (\"'exporter'@'%'\",\"'app'@'%'\",\"'adm'@'%'\") GROUP BY GRANTEE, TABLE_SCHEMA;" | code
M=$(scrape)
log "/metrics $(echo "$M" | wc -l) 行；$(echo "$M" | grep '^mysql_up ')；不含 # 行時含 $MET 的行數：$(echo "$M" | grep -v '^#' | grep -c "$MET")"
echo "$M" | grep "$MET" | code
GBEL="SELECT EVENT_NAME, COUNT_STAR, SUM_ERRORS FROM performance_schema.events_statements_summary_global_by_event_name WHERE SUM_ERRORS > 0 ORDER BY EVENT_NAME"
log "量法本身動不動：連續讀兩次 global_by_event_name 的 SUM(SUM_ERRORS)（中間不讀 /metrics），再讀一次 /metrics 後讀第三次："
g1=$(q "$GBE"); g2=$(q "$GBE"); scrape >/dev/null; g3=$(q "$GBE")
log "global_by_event_name SUM_ERRORS：$g1 → $g2（中間沒有讀 /metrics，+$((g2-g1))）→ $g3（中間讀了一次 /metrics，+$((g3-g2))）；by_digest SUM_ERRORS：$(q "$DIG")"
log "global_by_event_name 裡 SUM_ERRORS > 0 的列（這時只有 init 與讀數、exporter 的語句）："
qt "$GBEL" | code
t0c(){ qx "echo 'SELECT 1;'"; }
t0x() { qx "echo 'SELEC 1;'"; }
case_ T0 "" t0c t0x
log "語法錯之後，global_by_event_name 裡 SUM_ERRORS > 0 的列："
qt "$GBEL" | code
log "by_digest 裡 DIGEST_TEXT 含 SELEC 的列數：$(q "SELECT COUNT(*) FROM performance_schema.events_statements_summary_by_digest WHERE DIGEST_TEXT LIKE '%SELEC %'")"

# ---------- T1 ----------
section "T1 SET SESSION max_statement_time=1 後 SELECT SLEEP(3) ×3"
t1c() { qx "echo 'SET SESSION max_statement_time=0; SELECT SLEEP(3); SELECT SLEEP(3); SELECT SLEEP(3);'"; }
t1x() { qx "echo 'SET SESSION max_statement_time=1; SELECT SLEEP(3); SELECT SLEEP(3); SELECT SLEEP(3);'"; }
case_ T1 "'Max_statement_time_exceeded'" t1c t1x

# ---------- T2 / T3 ----------
# holder <名稱> <列>：背景連線鎖住 hot 的一列約 4 秒後 ROLLBACK
holder() { bg "$1" "$ROOT app" "echo 'BEGIN; UPDATE hot SET v=v+1 WHERE id=$2; SELECT \"locked\" AS holder;'; sleep 4; echo 'ROLLBACK;'"; sleep 0.5; }
holderout() { sleep 4; echo "--- 拿著鎖的那條連線："; bgout "$1"; }
LOCK2="UPDATE hot SET v=v+10 WHERE id=1; UPDATE hot SET v=v+10 WHERE id=1;"
section "T2 等 row lock 時 innodb_lock_wait_timeout=1 先到期 ×2（另一條連線鎖住 hot id=1；對照鎖住 id=2）"
t2c() { holder h2c 2; qx "echo 'SET SESSION innodb_lock_wait_timeout=1; $LOCK2'"; holderout h2c; }
t2x() { holder h2x 1; qx "echo 'SET SESSION innodb_lock_wait_timeout=1; $LOCK2'"; holderout h2x; }
case_ T2 "'Innodb_row_lock_waits'" t2c t2x

section "T3 等 row lock 時 max_statement_time=1 先到期 ×2（innodb_lock_wait_timeout 預設 $(q 'SELECT @@GLOBAL.innodb_lock_wait_timeout')；另一條連線鎖住 hot id=1；對照鎖住 id=2）"
t3c() { holder h3c 2; qx "echo 'SET SESSION max_statement_time=1; $LOCK2'"; holderout h3c; }
t3x() { holder h3x 1; qx "echo 'SET SESSION max_statement_time=1; $LOCK2'"; holderout h3x; }
case_ T3 "'Max_statement_time_exceeded','Innodb_row_lock_waits'" t3c t3x
log "hot 的內容（之後）：$(q 'SELECT GROUP_CONCAT(CONCAT(id,":",v) ORDER BY id) FROM hot')"

# ---------- T4 ----------
BC0=$(q 'SELECT @@GLOBAL.binlog_cache_size'); MBC0=$(q 'SELECT @@GLOBAL.max_binlog_cache_size')
section "T4 max_binlog_cache_size=4096、binlog_cache_size=4096 下，新連線在交易裡一句 INSERT … SELECT 寫入 50 列 × 1000 字元 ×2（session binlog_format=ROW）"
log "原本的值：binlog_cache_size=$BC0 max_binlog_cache_size=$MBC0；@@GLOBAL.binlog_format=$(q 'SELECT @@GLOBAL.binlog_format')（預設的 MIXED 下這類 INSERT 可能以語句寫入 binlog、不到 4096 bytes，所以兩邊都在 session 設 ROW）"
log "big 的列數（開始前）：$(q 'SELECT COUNT(*) FROM big')"
INS="SET SESSION binlog_format=ROW; BEGIN; INSERT INTO big (pad) SELECT REPEAT(\"y\",1000) FROM seq_1_to_50; COMMIT; BEGIN; INSERT INTO big (pad) SELECT REPEAT(\"y\",1000) FROM seq_1_to_50; COMMIT;"
setcache() { q "SET GLOBAL binlog_cache_size=4096; SET GLOBAL max_binlog_cache_size=4096;" >/dev/null; echo "--- SET GLOBAL 之後：binlog_cache_size=$(q 'SELECT @@GLOBAL.binlog_cache_size') max_binlog_cache_size=$(q 'SELECT @@GLOBAL.max_binlog_cache_size')"; }
restore() { q "SET GLOBAL max_binlog_cache_size=$MBC0; SET GLOBAL binlog_cache_size=$BC0;" >/dev/null; }
t4c() { qx "echo '$INS'"; }
t4x() { setcache; qx "echo '$INS'"; restore; }
case_ T4 "'Binlog_cache_use','Binlog_cache_disk_use'" t4c t4x
log "還原後：binlog_cache_size=$(q 'SELECT @@GLOBAL.binlog_cache_size') max_binlog_cache_size=$(q 'SELECT @@GLOBAL.max_binlog_cache_size')；big 的列數：$(q 'SELECT COUNT(*) FROM big')（對照寫入 100 列）"

section "T4b 同樣的上限下，一句只寫一列 8000 字元的 INSERT（每個交易一句）×2；同一個交易裡兩句 ×1"
INS1="SET SESSION binlog_format=ROW; BEGIN; INSERT INTO big (pad) VALUES (REPEAT(\"x\",8000)); COMMIT; BEGIN; INSERT INTO big (pad) VALUES (REPEAT(\"x\",8000)); COMMIT;"
INS2="SET SESSION binlog_format=ROW; BEGIN; INSERT INTO big (pad) VALUES (REPEAT(\"z\",8000)); INSERT INTO big (pad) VALUES (REPEAT(\"z\",8000)); COMMIT;"
t4bc() { qx "echo '$INS1'"; qx "echo '$INS2'"; }
t4bx() { setcache; qx "echo '$INS1'"; qx "echo '$INS2'"; restore; }
case_ T4b "'Binlog_cache_use','Binlog_cache_disk_use'" t4bc t4bx
log "還原後：max_binlog_cache_size=$(q 'SELECT @@GLOBAL.max_binlog_cache_size')；big 裡 pad 以 x 開頭的列數 $(q "SELECT COUNT(*) FROM big WHERE pad LIKE 'x%'")、以 z 開頭的列數 $(q "SELECT COUNT(*) FROM big WHERE pad LIKE 'z%'")（對照各寫入 2 列）"

# ---------- T5 ----------
section "T5 max_connections=3：設不到 3 時的實際值"
CS="SELECT GROUP_CONCAT(CONCAT(VARIABLE_NAME,\"=\",VARIABLE_VALUE) ORDER BY FIELD(VARIABLE_NAME,\"CONNECTION_ERRORS_MAX_CONNECTIONS\",\"ABORTED_CONNECTS\",\"THREADS_CONNECTED\",\"MAX_USED_CONNECTIONS\") SEPARATOR \" \") FROM information_schema.GLOBAL_STATUS WHERE VARIABLE_NAME IN (\"CONNECTION_ERRORS_MAX_CONNECTIONS\",\"ABORTED_CONNECTS\",\"THREADS_CONNECTED\",\"MAX_USED_CONNECTIONS\")"
log "開始前：@@GLOBAL.max_connections=$(q 'SELECT @@GLOBAL.max_connections')；$(q "$CS")"
log "SET GLOBAL max_connections=3 與 SHOW WARNINGS："
qx "echo 'SET GLOBAL max_connections=3; SHOW WARNINGS; SELECT @@GLOBAL.max_connections, @@GLOBAL.extra_max_connections;'" | code
log "information_schema.SYSTEM_VARIABLES 的範圍："
qt "SELECT VARIABLE_NAME, NUMERIC_MIN_VALUE, NUMERIC_MAX_VALUE FROM information_schema.SYSTEM_VARIABLES WHERE VARIABLE_NAME IN ('MAX_CONNECTIONS','EXTRA_MAX_CONNECTIONS')" | code
log "max_connections 實際是 $(q 'SELECT @@GLOBAL.max_connections')（不是 3）。以下 T5 各步用最小值 10。"

section "T5 max_connections=10：一般帳號填滿、CONNECTION ADMIN 的額外名額、exporter"
q "SET GLOBAL max_connections=10" >/dev/null
log "SET GLOBAL max_connections=10 之後：@@GLOBAL.max_connections=$(q 'SELECT @@GLOBAL.max_connections') @@GLOBAL.extra_max_connections=$(q 'SELECT @@GLOBAL.extra_max_connections')"
log "exporter 只在被讀 /metrics 時連線；T5 量測期間不讀 /metrics（(iv) 除外）。讀 global status 用一條事先開好的觀察連線（帳號 adm：CONNECTION ADMIN、PROCESS），之後不再用 root 開新連線，直到還原。"
# 觀察連線：tail -f 一個檔案餵給 mariadb；每次在檔案後面加一句、等輸出裡出現那個標記
$DC exec -T mdb sh -c ': > /tmp/obs.sql; : > /tmp/obs.out'
$DC exec -d -T mdb sh -c "(tail -f /tmp/obs.sql & echo \$! > /tmp/obs.pid; wait) | $ADM -N -n -f --disable-reconnect > /tmp/obs.out 2>&1"
obs() {  # obs <回傳一個值的 SQL>
  local tag="obs$(date +%s%N)" i line=""
  echo "SELECT CONCAT('$tag ', IFNULL(($1),'NULL'));" | $DC exec -T mdb sh -c 'cat >> /tmp/obs.sql'
  for i in $(seq 1 25); do
    line=$($DC exec -T mdb sh -c "grep '^$tag ' /tmp/obs.out" 2>/dev/null) && [ -n "$line" ] && break; sleep 0.2
  done
  echo "${line#$tag }"
}
obsx() { echo "$1" | $DC exec -T mdb sh -c 'cat >> /tmp/obs.sql'; sleep 0.5; }
sleep 1
log "觀察連線：$(obs 'SELECT CONCAT(CURRENT_USER(), " id=", CONNECTION_ID())' | sed 's/ id=[0-9]*//')；Threads_connected 等四個計數：$(obs "$CS")"
log "processlist 裡 exporter 帳號的列數：$(obs "SELECT COUNT(*) FROM information_schema.PROCESSLIST WHERE USER='exporter'")；全部的列數（含系統執行緒）：$(obs "SELECT COUNT(*) FROM information_schema.PROCESSLIST")；USER 與 COMMAND 的分布：$(obs "SELECT GROUP_CONCAT(CONCAT(USER,\"/\",COMMAND) ORDER BY USER SEPARATOR \", \") FROM information_schema.PROCESSLIST")"
ROWS=()
step() {  # step <代號> <做了什麼> <前> <後> <用戶端收到>
  ROWS+=("| $1 | $2 | $5 | $(python3 diff.py --delta "$3" "$4") |")
  log "$1 前：$3"
  log "$1 後：$4"
}
# 1. 一般帳號填滿
B=$(obs "$CS")
TC=$(echo "$B" | grep -o 'THREADS_CONNECTED=[0-9]*' | cut -d= -f2)
N=$((10 - TC))
log "1. 一般帳號 app 開 $N 條（10 − Threads_connected $TC），保持開著、閒置："
for n in $(seq 1 $N); do bg "app$n" "$APP" "echo 'SELECT CURRENT_USER() AS holding;'; sleep 60"; sleep 0.3; done
sleep 1.5
OKN=0; for n in $(seq 1 $N); do bgout "app$n" | grep -q 'app@%' && OKN=$((OKN+1)); done
log "$N 條裡連上的條數：$OKN；沒連上的輸出：$(for n in $(seq 1 $N); do bgout "app$n" | grep 'ERROR'; done | sort | uniq -c | tr -s ' ')"
A=$(obs "$CS"); step 1 "一般帳號 app 開 $N 條" "$B" "$A" "連上 $OKN 條"
# (i)
B=$A
log "(i) 再一條一般帳號 app："
O=$(conn "$APP"); echo "$O" | code
A=$(obs "$CS"); step "(i)" "再一條一般帳號 app" "$B" "$A" "$(echo "$O" | errs)"
# (ii)
B=$A
log "(ii) 只有 CONNECTION ADMIN 的帳號 adm 再連一條，保持開著："
bg adm2 "$ADM" "echo 'SELECT CURRENT_USER() AS adm2_connected;'; sleep 60"
sleep 1.5
bgout adm2 | code
A=$(obs "$CS"); step "(ii)" "CONNECTION ADMIN 帳號 adm 一條（保持開著）" "$B" "$A" "$(bgout adm2 | grep -q 'adm@%' && echo 連上 || bgout adm2 | errs)"
# (iii)
B=$A
log "(iii) (ii) 那條開著時，同一種帳號 adm 再連一條："
O=$(conn "$ADM"); echo "$O" | code
A=$(obs "$CS"); step "(iii)" "(ii) 開著時 adm 再一條" "$B" "$A" "$(echo "$O" | errs)"
# (iv)
B=$A
M=$(scrape)
A=$(obs "$CS")
log "(iv) 這時讀一次 /metrics（exporter 帳號沒有 CONNECTION ADMIN）：mysql_up 的行：$(echo "$M" | grep '^mysql_up ')；/metrics 總行數 $(echo "$M" | wc -l)；不含 # 行時 mysql_global_status_ 開頭的行數：$(echo "$M" | grep -v '^#' | grep -c '^mysql_global_status_')；mysql_perf_schema_ 開頭的行數：$(echo "$M" | grep -v '^#' | grep -c '^mysql_perf_schema_')"
step "(iv)" "讀一次 /metrics（exporter 連線）" "$B" "$A" "mysql_up $(echo "$M" | grep '^mysql_up ' | awk '{print $2}')"
# 關掉
B=$A
IDS=$(obs "SELECT GROUP_CONCAT(ID) FROM information_schema.PROCESSLIST WHERE USER IN ('app','adm') AND ID <> CONNECTION_ID()")
for id in ${IDS//,/ }; do obsx "KILL CONNECTION $id;"; done
sleep 1
A=$(obs "$CS")
log "觀察連線 KILL 了 app 與 adm 的其他連線（$(echo "${IDS//,/ }" | wc -w) 條）；app 與 adm 的其他連線還剩 $(obs "SELECT COUNT(*) FROM information_schema.PROCESSLIST WHERE USER IN ('app','adm') AND ID <> CONNECTION_ID()") 條"
step "關掉" "KILL app 與 adm 的其他連線" "$B" "$A" "—"
$DC exec -T mdb sh -c 'kill $(cat /tmp/obs.pid)'
sleep 1
log "觀察連線的輸出裡 ERROR <數字> 的行數：$(bgout obs | grep -c "ERROR [0-9]")（觀察連線的語句沒有出錯才不會污染 SUM_ERRORS）"
q "SET GLOBAL max_connections=151" >/dev/null
log "關掉觀察連線、還原後：@@GLOBAL.max_connections=$(q 'SELECT @@GLOBAL.max_connections')；$(q "$CS")"
log ""
log "T5 各步（四個計數由觀察連線在每步前後讀；差＝後－前）："
log ""
log "| 步驟 | 做了什麼 | 用戶端收到 | 四個計數的差 |"
log "|---|---|---|---|"
for r in "${ROWS[@]}"; do log "$r"; done
log ""
M=$(scrape)
log "還原後讀 /metrics："
for p in '^mysql_up ' '^mysql_global_status_connection_errors_total{error="max_connections"} ' '^mysql_global_status_aborted_connects ' '^mysql_global_status_max_used_connections '; do
  echo "$M" | grep "$p" || echo "（沒有 ${p#^} 這一行）"
done | code

# ---------- T6 ----------
section "T6 SET SESSION idle_transaction_timeout=2、BEGIN 後閒置 4 秒，再送一句"
t6c() { qx "echo 'BEGIN; SELECT 1 AS in_trx;'; sleep 4; echo 'SELECT 2 AS after_idle; COMMIT;'"; }
t6x() { qx "echo 'SET SESSION idle_transaction_timeout=2; BEGIN; SELECT 1 AS in_trx;'; sleep 4; echo 'SELECT 2 AS after_idle; COMMIT;'"; }
case_ T6 "'Aborted_clients','Threads_connected'" t6c t6x

log ""
log "# done $(date '+%F %T')（整輪 $(( $(date +%s) - T0 )) 秒）"
