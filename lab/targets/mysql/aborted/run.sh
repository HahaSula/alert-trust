#!/usr/bin/env bash
# Aborted_clients 什麼時候會加、平常的底噪是多少（MariaDB 11.4 + mysqld_exporter v0.21.0）。約 2 分鐘，結束後 docker compose down -v。
#   A0  版本、log_warnings、wait_timeout、exporter 旗標；/metrics 裡的三個名稱
#   對照 同樣的量測、中間什麼都不做
#   A1  底噪：(i) 20 秒沒有任何用戶端連線（exporter 也不抓）；(ii) 連續抓 /metrics 10 次（間隔 1 秒）
#   A2  正常關閉：mariadb 用戶端連線、SELECT 1、正常結束 ×5
#   A3  用戶端閒置中（等輸入、沒有語句在跑）被 SIGKILL ×2
#   A4  用戶端在 SELECT SLEEP(8) 執行中被 SIGKILL；第 2 秒與第 10 秒看 processlist 與 Aborted_clients
#   A5  KILL CONNECTION 一條閒置的連線；被 kill 的用戶端之後再送一句
#   A6  KILL QUERY 一條在等 row lock 的連線；之後它再送 SELECT 1
#   A7  SET GLOBAL max_allowed_packet=1024 後新連線送約 4 KB 的語句；A7b 同樣送約 20 KB；之後還原
#   A8  對 3306 開 TCP 連線後不握手就關 ×3
#   A9  SET SESSION wait_timeout=2 的連線閒置 4 秒
# 每個情境的前、後各用一條新連線（mariadb -e，正常關閉）讀一次 global status 的 Aborted_clients、Aborted_connects、
# Connections、Threads_connected；這段時間 error log（docker logs）新增的行數，並原樣貼出含 Aborted connection 的行
# （時間與行首的 thread id 去掉、連線 id 換成 <id>、127.0.0.1 以外的 IP 換成 <ip>）。
# 「Connections 淨差」＝情境的差－對照的差（對照＝前、後兩次讀數之間什麼都不做；後那次讀數自己的連線算在差裡）。
# 情境中另開的輔助連線（kill、看 processlist、SET GLOBAL）也算在 Connections 的差裡，各小節寫明開了幾條。
# 用戶端都在 mdb 容器裡跑（unix socket，host 'localhost'）；A8 用容器裡 bash 的 /dev/tcp 連 127.0.0.1:3306。
# 整輪同時最多 4 條連線（含量測）。用法：./run.sh（輸出 results/run-YYYYMMDD.md）。小節標題的時刻用 host 的 wall clock。
set -u
cd "$(dirname "$0")"
OUT=results/run-$(date +%Y%m%d).md
DC="docker compose -p at-mdbaborted"
log() { echo "$*" | tee -a "$OUT"; }
code() { log '```'; tee -a "$OUT"; log '```'; }
MDB="mariadb -uroot -prootpw"
FILT="grep -v 'Using a password' | grep -v '^Bye\$' | grep -v '^--------------\$' | grep -v '^\$'"
q()  { echo "$1" | $DC exec -T mdb $MDB -N -f app 2>&1 | grep -v 'Using a password'; }
qt() { echo "$1" | $DC exec -T mdb $MDB -t -f app 2>&1 | grep -v 'Using a password'; }
section() { log ""; log "## $1  ($(date +%T))"; }
scrape() { $DC exec -T exporter wget -qO- http://localhost:9104/metrics 2>/dev/null; }
CNT="'Aborted_clients','Aborted_connects','Connections','Threads_connected'"
snap() { q "SHOW GLOBAL STATUS WHERE Variable_name IN ($CNT)" | tr '\t' '=' | tr '\n' ' ' | sed 's/ $//'; }
# dlt <前> <後>：四個計數的差
dlt() { python3 - "$1" "$2" <<'PY'
import sys
b = dict(x.split("=") for x in sys.argv[1].split())
a = dict(x.split("=") for x in sys.argv[2].split())
print(" ".join(f"{k} {int(a[k]) - int(b[k]):+d}" for k in ["Aborted_clients", "Aborted_connects", "Connections", "Threads_connected"]))
PY
}
dget() { echo "$1" | grep -o "$2 [-+][0-9]*" | awk '{print $2}'; }
# spawn <名稱> <shell 片段>：容器裡背景一條 mariadb 連線（片段的 stdout 當 stdin）；用戶端的 pid 寫到 /tmp/<名稱>.pid，
# 輸出寫到 /tmp/<名稱>.out，用戶端結束後補一行 exit=<結束碼>
spawn() { $DC exec -d -T mdb sh -c "($2) | $MDB -t -f -vv -n --disable-reconnect app >/tmp/$1.out 2>&1 & echo \$! >/tmp/$1.pid; wait \$!; echo exit=\$? >>/tmp/$1.out"; }
out() { $DC exec -T mdb sh -c "cat /tmp/$1.out" | eval "$FILT"; }
killc() { $DC exec -T mdb sh -c "p=\$(cat /tmp/$1.pid); echo \"送 SIGKILL 給 pid 的行程名稱：\$(cat /proc/\$p/comm)\"; kill -9 \$p"; }
CID=""
loglines() { docker logs "$CID" 2>&1 | wc -l; }
newlog() { docker logs "$CID" 2>&1 | tail -n +$(($1+1)) | head -n $(($2-$1)); }
mask() { sed -E 's/^.*\[(Warning|Note|ERROR)\]/[\1]/; s/connection [0-9]+/connection <id>/; s/127\.0\.0\.1/LOOPBACK/g; s/[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+/<ip>/g; s/LOOPBACK/127.0.0.1/g'; }
# 小結表用
declare -a ROWS
CTRL_CONN=0
# begin <代號>：記前讀數與 log 行數；end <代號>：記後讀數、印差、印 log
begin() { B=$(snap); L0=$(loglines); log "前：$B"; }
end() {
  local A D L1 NEW NA par net
  A=$(snap); L1=$(loglines)
  D=$(dlt "$B" "$A")
  log "後：$A"
  NEW=$(newlog "$L0" "$L1")
  NA=$(echo -n "$NEW" | grep -c 'Aborted connection')
  net=$(( $(dget "$D" Connections) - CTRL_CONN ))
  log "四個計數的差：$D（Connections 淨差 $(printf '%+d' $net)）"
  log "這段時間 error log（docker logs）新增 $((L1-L0)) 行，其中含 Aborted connection 的 $NA 行；含 Aborted connection 的行："
  echo -n "$NEW" | grep 'Aborted connection' | mask | code
  if [ $((L1-L0)) -gt "$NA" ]; then
    log "其他新增的行："
    echo -n "$NEW" | grep -v 'Aborted connection' | mask | code
  fi
  par=$(echo -n "$NEW" | grep 'Aborted connection' | grep -o '([^()]*)$' | tr -d '()' | sort | uniq -c | awk '{c=$1; $1=""; sub(/^ /,""); printf "%s%s ×%d", (NR>1?"／":""), $0, c}')
  ROWS+=("| $1 | Aborted_clients $(dget "$D" Aborted_clients) | Aborted_connects $(dget "$D" Aborted_connects) | Connections 淨 $(printf '%+d' $net) | ${par:-沒有} |")
}

trap '$DC --profile exporter down -v >/dev/null 2>&1' EXIT
mkdir -p results; : > "$OUT"
$DC --profile exporter down -v >/dev/null 2>&1
T0=$(date +%s)
log "# run $(date '+%F %T')"
log ""
$DC up -d mdb >/dev/null 2>&1 || { log "compose up 失敗"; $DC ps -a | code; exit 1; }
CID=$($DC ps -q mdb)
# readiness：官方映像先起一個暫時的伺服器跑 init.sql，再重啟；等 log 出現 init 完成之後，查得到 app.hot 3 列才開始
for i in $(seq 1 60); do
  docker logs "$CID" 2>&1 | grep -q 'init process done' && [ "$(q 'SELECT COUNT(*) FROM app.hot' 2>/dev/null)" = 3 ] && break
  sleep 2
done
[ "$(q 'SELECT COUNT(*) FROM app.hot' 2>/dev/null)" = 3 ] || { log "資料庫沒有在 120 秒內就緒"; exit 1; }
$DC --profile exporter up -d exporter >/dev/null 2>&1
# exporter 就緒：只讀首頁（不碰資料庫），不讀 /metrics
for i in $(seq 1 20); do $DC exec -T exporter wget -qO- http://localhost:9104/ >/dev/null 2>&1 && break; sleep 1; done
log "- 版本：$(q 'SELECT VERSION()')"
log "- 資料：app.hot $(q 'SELECT COUNT(*) FROM hot') 列"
log "- 啟動參數：--innodb-buffer-pool-size=64M；compose 沒有 healthcheck"
log "- 資料庫與 exporter 就緒 $(date +%T)；伺服器 Uptime $(q "SHOW GLOBAL STATUS LIKE 'Uptime'" | cut -f2) 秒"

# ---------- A0 ----------
section "A0 版本、參數、exporter 旗標與 /metrics 裡的三個名稱"
qt "SELECT VERSION(), @@log_warnings, @@wait_timeout, @@max_allowed_packet" | code
log "exporter 的旗標：$($DC --profile exporter config exporter 2>/dev/null | sed -n '/command:/,/environment:/p' | grep -- '- ' | sed 's/^ *- //' | tr '\n' ' ')（collector 旗標都沒有加，用預設）"
M=$(scrape)
log "/metrics $(echo "$M" | wc -l) 行；mysql_up：$(echo "$M" | grep '^mysql_up ')"
log "三個名稱（行首完全符合、後接空白）的行數與原樣："
for s in mysql_global_status_aborted_clients mysql_global_status_aborted_connects mysql_global_status_connections; do
  echo "$s：$(echo "$M" | grep -c "^$s ") 行"
  echo "$M" | grep "^$s "
done | code

# ---------- 對照 ----------
section "對照：前、後兩次讀數之間什麼都不做"
B=$(snap); L0=$(loglines)
A=$(snap); L1=$(loglines)
D=$(dlt "$B" "$A")
CTRL_CONN=$(dget "$D" Connections)
log "前：$B"
log "後：$A"
log "四個計數的差：$D；error log 新增 $((L1-L0)) 行"
log "之後各情境的 Connections 淨差＝差－$CTRL_CONN"

# ---------- A1 ----------
section "A1(i) 底噪：20 秒內沒有任何用戶端連線（exporter 在跑但沒有人讀 /metrics）"
begin
sleep 20
end "A1(i)"

section "A1(ii) 底噪：連續讀 /metrics 10 次（每次間隔 1 秒）"
begin
for i in $(seq 1 10); do M=$(scrape); UP[$i]=$(echo "$M" | grep '^mysql_up ' | awk '{print $2}'); sleep 1; done
log "10 次的 mysql_up：${UP[*]}"
end "A1(ii)"
log "(ii) 之後再讀一次 /metrics 的 mysql_up：$(scrape | grep '^mysql_up ')（這一次不算在上面的差裡）"

# ---------- A2 ----------
section "A2 正常關閉：mariadb 用戶端連線、SELECT 1、正常結束 ×5"
begin
for i in 1 2 3 4 5; do
  $DC exec -T mdb sh -c "$MDB -N -e 'SELECT 1' app; echo exit=\$?" 2>&1 | grep -v 'Using a password' | tr '\n' ' '; echo
done | code
end "A2"

# ---------- A3 ----------
section "A3 用戶端閒置中（連上後等輸入、沒有語句在跑）被 SIGKILL ×2"
log "每次：背景 mariadb 用戶端（stdin 接一個 15 秒的 sleep，所以停在讀輸入），1.5 秒後看 processlist、對用戶端行程送 SIGKILL，再等 1 秒。輔助連線：每次 1 條（看 processlist）"
begin
for i in 1 2; do
  spawn a3_$i "sleep 15"
  sleep 1.5
  log "第 $i 次 SIGKILL 前 processlist 裡 USER='root' 且 COMMAND='Sleep' 的列數（不含這條查詢）：$(q "SELECT COUNT(*) FROM information_schema.PROCESSLIST WHERE USER='root' AND COMMAND='Sleep' AND ID<>CONNECTION_ID()")"
  killc a3_$i | code
  sleep 1
done
end "A3"
log "（用戶端的輸出在最後一節貼：用戶端的 stdin 接著 15 秒的 sleep，結束碼要等 sleep 結束才寫出）"

# ---------- A4 ----------
section "A4 用戶端在 SELECT SLEEP(8) 執行中被 SIGKILL"
log "背景 mariadb 用戶端送 SELECT SLEEP(8)；等到它出現在 processlist（記為第 0 秒），第 1 秒對用戶端行程送 SIGKILL；第 2 秒與第 10 秒各看一次 processlist 與 Aborted_clients。輔助連線：等待輪詢若干條、第 2 秒與第 10 秒各 1 條"
begin
spawn a4 "echo 'SELECT SLEEP(8);'"
for i in $(seq 1 40); do [ "$(q "SELECT COUNT(*) FROM information_schema.PROCESSLIST WHERE INFO LIKE 'SELECT SLEEP(8)%'")" = 1 ] && break; sleep 0.25; done
TQ=$(date +%s.%N)
until python3 -c "import sys,time; sys.exit(0 if time.time() >= $TQ + 1 else 1)"; do sleep 0.05; done
killc a4 | code
PLQ="SELECT CONCAT('processlist 裡 SELECT SLEEP(8) 的列數=', COUNT(*), '；', IFNULL(GROUP_CONCAT(CONCAT('COMMAND=', COMMAND, ' STATE=', STATE, ' TIME=', TIME)), '')) FROM information_schema.PROCESSLIST WHERE INFO LIKE 'SELECT SLEEP(8)%'; SHOW GLOBAL STATUS LIKE 'Aborted_clients';"
until python3 -c "import sys,time; sys.exit(0 if time.time() >= $TQ + 2 else 1)"; do sleep 0.05; done
log "第 2 秒："
q "$PLQ" | tr '\t' '=' | code
until python3 -c "import sys,time; sys.exit(0 if time.time() >= $TQ + 10 else 1)"; do sleep 0.1; done
log "第 10 秒："
q "$PLQ" | tr '\t' '=' | code
end "A4"
log "用戶端的輸出："
out a4 | code

# ---------- A5 ----------
section "A5 KILL CONNECTION：另一條連線 kill 一條閒置的連線；被 kill 的用戶端 3 秒後再送一句"
log "被 kill 的連線先 SELECT 自己的 CONNECTION_ID()（從它的輸出讀 id），約 1 秒後另一條連線 KILL CONNECTION。輔助連線：2 條（看 processlist、KILL CONNECTION）"
begin
spawn a5 "echo 'SELECT CONCAT(\"id=\", CONNECTION_ID()) AS id;'; sleep 3; echo 'SELECT 1 AS after_kill;'"
ID=""
for i in $(seq 1 20); do sleep 0.25; ID=$(out a5 | grep -o 'id=[0-9][0-9]*' | head -1 | cut -d= -f2); [ -n "$ID" ] && break; done
sleep 1
log "KILL CONNECTION <id>（被 kill 的那條在 processlist 裡的 COMMAND：$(q "SELECT COMMAND FROM information_schema.PROCESSLIST WHERE ID=$ID")）："
q "KILL CONNECTION $ID; SELECT 'kill sent' AS r;" | code
sleep 3
end "A5"
log "被 kill 的用戶端的輸出（mariadb --disable-reconnect -f；exit 是用戶端的結束碼）："
out a5 | sed -E 's/id=[0-9]+/id=<id>/' | code

# ---------- A6 ----------
section "A6 KILL QUERY：一條連線在等 row lock，第三條連線 KILL QUERY 它；它之後再送 SELECT 1"
log "A 連線 BEGIN、UPDATE hot id=1 後拿著鎖 6 秒再 ROLLBACK；B 連線 UPDATE 同一列（innodb_lock_wait_timeout 預設 $(q 'SELECT @@innodb_lock_wait_timeout')），之後 3 秒送 SELECT 1；第三條連線在 B 等待中 KILL QUERY。輔助連線：讀 innodb_lock_wait_timeout 1 條（在前讀數之前）、看 processlist 1 條、KILL QUERY 1 條"
begin
spawn a6h "echo 'BEGIN; UPDATE hot SET v=v+1 WHERE id=1;'; sleep 6; echo 'ROLLBACK;'"
sleep 0.7
spawn a6w "echo 'UPDATE hot SET v=v+10 WHERE id=1;'; sleep 3; echo 'SELECT 1 AS after_kill_query;'"
sleep 1
WID=$(q "SELECT ID FROM information_schema.PROCESSLIST WHERE INFO LIKE 'UPDATE hot SET v=v+10%'")
log "KILL QUERY <B 的 id>："
q "KILL QUERY $WID; SELECT 'kill query sent' AS r;" | code
sleep 5
end "A6"
log "B（被 KILL QUERY 的那條）的輸出："
out a6w | code
log "A（拿著鎖的那條）的輸出："
out a6h | code

# ---------- A7 ----------
section "A7 封包太大：SET GLOBAL max_allowed_packet=1024 後，新連線送一句約 4 KB 的語句；之後還原"
MAP=$(q 'SELECT @@GLOBAL.max_allowed_packet')
log "原本的 @@GLOBAL.max_allowed_packet：$MAP。輔助連線：SET GLOBAL 1 條（在前讀數之前）、讀新值 1 條（在前讀數之前）、還原 1 條（在後讀數之後）"
q "SET GLOBAL max_allowed_packet=1024" >/dev/null
log "SET GLOBAL 之後新連線看到的 @@GLOBAL.max_allowed_packet：$(q 'SELECT @@GLOBAL.max_allowed_packet')"
log "同一時刻的 @@GLOBAL.net_buffer_length：$(q 'SELECT @@GLOBAL.net_buffer_length')（讀在前讀數之前，輔助連線 1 條）"
big() {  # big <字元數>：新連線送 SELECT LENGTH('<N 個 x>') 與 SELECT 1（mariadb -f --disable-reconnect；語句本身不印）
  printf "SELECT @@SESSION.max_allowed_packet AS session_map;\nSELECT LENGTH('%s') AS big_len;\nSELECT 1 AS after_big;\n" "$(python3 -c "print('x'*$1)")" \
    | $DC exec -T mdb sh -c "$MDB -t -f --disable-reconnect app 2>&1; echo exit=\$?" | grep -v 'Using a password' \
    | sed -E "s/'x{100,}'/'<$1 個 x>'/" | code
}
begin
log "新連線送 SELECT @@SESSION.max_allowed_packet、SELECT LENGTH('<4000 個 x>') AS big_len（語句約 4 KB）、SELECT 1 AS after_big（用戶端出錯時印出的語句裡，那一串 x 換成 <N 個 x>）："
big 4000
sleep 0.5
end "A7"
section "A7b 同上，語句約 20 KB（20000 個 x；比 net_buffer_length 大）"
log "任務的 A7 是約 4 KB；A7 的連線沒有被關，所以再用 20000 個字元做一次（max_allowed_packet 仍是 1024）"
begin
big 20000
sleep 0.5
end "A7b"
q "SET GLOBAL max_allowed_packet=$MAP" >/dev/null
log "還原後 @@GLOBAL.max_allowed_packet：$(q 'SELECT @@GLOBAL.max_allowed_packet')"

# ---------- A8 ----------
section "A8 對 3306 開 TCP 連線後不握手就關 ×3"
log "mdb 容器裡 bash 的 /dev/tcp 連 127.0.0.1:3306，開了立刻關，每次間隔 0.5 秒"
begin
$DC exec -T mdb bash -c 'for i in 1 2 3; do exec 3<>/dev/tcp/127.0.0.1/3306 && echo "open $i ok"; exec 3>&- 3<&-; sleep 0.5; done' 2>&1 | code
sleep 1
end "A8"

# ---------- A9 ----------
section "A9 對照組：SET SESSION wait_timeout=2 的連線閒置 4 秒"
begin
spawn a9 "echo 'SET SESSION wait_timeout=2; SELECT 1 AS before_idle;'; sleep 4"
sleep 4.5
end "A9"
log "用戶端的輸出："
out a9 | code

log ""
log "A3 用戶端的輸出（第 1、2 次；exit 是用戶端的結束碼，137＝SIGKILL）："
{ out a3_1; out a3_2; } | code

# ---------- 最後 ----------
section "最後：/metrics 的 aborted_clients 與同一時刻的 SHOW GLOBAL STATUS"
M=$(scrape)
G=$(q "SHOW GLOBAL STATUS LIKE 'Aborted_clients'" | tr '\t' '=')
log "讀完 /metrics 之後立刻 SHOW GLOBAL STATUS LIKE 'Aborted_clients'："
{ echo "$M" | grep '^mysql_global_status_aborted_clients '; echo "$G"; } | code
log "metric 的值 $(echo "$M" | grep '^mysql_global_status_aborted_clients ' | awk '{print $2}')；status 的值 $(echo "$G" | cut -d= -f2)"

section "總表"
log "Connections 淨＝差－對照（$CTRL_CONN）；包含各小節寫的輔助連線。最後一欄是 error log 裡 Aborted connection 行的括號內文字與行數。"
log ""
log "| 代號 | Aborted_clients 的差 | Aborted_connects 的差 | Connections 淨差 | error log 的 Aborted connection 行 |"
log "|---|---|---|---|---|"
for r in "${ROWS[@]}"; do log "$r"; done

log ""
log "# done $(date '+%F %T')（整輪 $(( $(date +%s) - T0 )) 秒）"
