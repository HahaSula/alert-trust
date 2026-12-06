#!/usr/bin/env bash
# hot spot 的輕量實驗（MongoDB 8.0.34，單節點 replica set）。約 1 分鐘，結束後 docker compose down -v。
#   H0 啟動後 metrics.operation.writeConflicts 與 wiredTiger.transaction["update conflicts"] 的初值
#   H1 4 條連線同時各更新 500 次：同一份文件（不用／用 transaction）、各自的文件（對照），前後讀兩個計數；
#      另做一次「transaction 改了文件還沒提交，另一個 transaction 與一個一般更新改同一份文件」
#   H2 mongodb_exporter 0.54.0（--collector.diagnosticdata）的 /metrics 裡和這兩個計數對應的 metric
# 寫入的連線都在 cli 容器跑 mongosh（每條一個行程）；讀計數在 m1 上跑 mongosh，寫入期間不讀。
# 用法：./run.sh（輸出 results/run-YYYYMMDD.md）。時間用 host 的 wall clock。
set -u
cd "$(dirname "$0")"
OUT=results/run-$(date +%Y%m%d).md
DC="docker compose"
N=500
log() { echo "$*" | tee -a "$OUT"; }
code() { log '```'; tee -a "$OUT"; log '```'; }
Mq() { $DC exec -T m1 mongosh --quiet --eval "$1" 2>&1 | tr -d '\r'; }
section() { log ""; log "## $1  ($(date +%T))"; }
# snap：一行「writeConflicts=<n> update_conflicts=<n>」
SNAPJS='const s = db.serverStatus(); const t = (s.wiredTiger || {}).transaction || {}; print("writeConflicts=" + s.metrics.operation.writeConflicts + " update_conflicts=" + t["update conflicts"]);'
snap() { Mq "$SNAPJS"; }
val() { echo "$1" | tr ' ' '\n' | grep "^$2=" | cut -d= -f2; }
delta() {
  DW=$(( $(val "$2" writeConflicts) - $(val "$1" writeConflicts) )); DU=$(( $(val "$2" update_conflicts) - $(val "$1" update_conflicts) ))
  log "前：$1"; log "後：$2"; log "差：writeConflicts +$DW、update conflicts +$DU"
  log "兩個差相等：$([ $DW = $DU ] && echo true || echo false)；writeConflicts 的差大於 0：$([ $DW -gt 0 ] && echo true || echo false)"
}
# round <mode> <txn>：4 條連線同一個起跑時間，各更新 N 次，等全部結束後印每條的結果
round() {
  local start=$(( $(date +%s%3N) + 5000 ))
  for w in 0 1 2 3; do
    $DC exec -d -T -e W=$w -e N=$N -e START=$start -e MODE=$1 -e TXN=$2 cli sh -c "mongosh --quiet 'mongodb://m1:27017/?directConnection=true' /w.js >/tmp/w$w.out 2>&1"
  done
  for i in $(seq 1 90); do
    [ "$($DC exec -T cli sh -c 'cat /tmp/w0.out /tmp/w1.out /tmp/w2.out /tmp/w3.out 2>/dev/null' | grep -c '^{')" = 4 ] && break; sleep 1
  done
  $DC exec -T cli sh -c 'cat /tmp/w0.out /tmp/w1.out /tmp/w2.out /tmp/w3.out; rm -f /tmp/w?.out' | tr -d '\r' > "$TMPF"
  code < "$TMPF"
  OKS=$(grep -o '"ok":[0-9]*' "$TMPF" | cut -d: -f2 | paste -sd+ | bc)
  WCE=$(grep -o '"WriteConflict":[0-9]*' "$TMPF" | cut -d: -f2 | paste -sd+ | bc); WCE=${WCE:-0}
  log "4 條合計：成功 $OKS 次、WriteConflict 錯誤 $WCE 次"
}

TMPF=$(mktemp)
trap '$DC --profile exporter down -v >/dev/null 2>&1; rm -f "$TMPF"' EXIT
mkdir -p results; : > "$OUT"
$DC --profile exporter down -v >/dev/null 2>&1
T0=$(date +%s)
log "# run $(date '+%F %T')"
log ""
$DC up -d m1 cli >/dev/null 2>&1 || { log "compose up 失敗"; $DC ps -a | code; exit 1; }
for i in $(seq 1 60); do Mq 'print(db.adminCommand({ping:1}).ok)' 2>/dev/null | grep -qx 1 && break; sleep 1; done
Mq 'rs.initiate({_id:"rs0", members:[{_id:0, host:"m1:27017"}]})' >/dev/null
for i in $(seq 1 60); do [ "$(Mq 'print(db.hello().isWritablePrimary)')" = true ] && break; sleep 1; done
Mq 'const a = db.getSiblingDB("app"); a.hot.insertMany([1, 2, 100, 101, 102, 103].map(i => ({_id: i, n: 0}))); print(a.hot.countDocuments({}))' >/dev/null
log "- 版本：$(Mq 'print(db.version())')；mongosh $($DC exec -T cli mongosh --version | tr -d '\r')"
log "- replica set：$(Mq 'print(rs.status().members.map(m => m.name + " " + m.stateStr).join(", "))')；app.hot $(Mq 'print(db.getSiblingDB("app").hot.countDocuments({}))') 份文件（_id 1、2、100～103，n 都是 0）"
log "- 啟動完成 $(date +%T)"

# ---------- H0 ----------
section "H0 初值（rs.initiate 與插入 6 份文件之後，還沒有並行寫入）"
log "serverStatus 裡兩個欄位在不在、值："
Mq 'const s = db.serverStatus(); const t = (s.wiredTiger || {}).transaction || {};
print("metrics.operation 有 writeConflicts：" + ("writeConflicts" in s.metrics.operation) + "，值 " + s.metrics.operation.writeConflicts);
print("wiredTiger.transaction 有 \"update conflicts\"：" + ("update conflicts" in t) + "，值 " + t["update conflicts"]);
print("wiredTiger.transaction 裡含 conflict 的 key：" + Object.keys(t).filter(k => /conflict/i.test(k)).join(" | "));
print("metrics.operation 的 key：" + Object.keys(s.metrics.operation).join(", "));' | code

# ---------- H1 ----------
for r in "same 0 同一份文件（_id 1），不用 transaction" "same 1 同一份文件（_id 1），每次更新包在自己的 transaction 裡、出錯不重試" "own 0 各自的文件（_id 100～103），不用 transaction（對照）" "own 1 各自的文件（_id 100～103），每次更新包在自己的 transaction 裡（對照）"; do
  set -- $r
  section "H1 4 條連線 × $N 次 updateOne(\$inc)：${*:3}"
  B=$(snap)
  round $1 $2
  A=$(snap)
  delta "$B" "$A"
  log "WriteConflict 錯誤次數等於 writeConflicts 的差：$([ $WCE = $DW ] && echo true || echo false)"
done
log ""
log "文件的 n（每次成功的 \$inc 加 1）：$(Mq 'print(db.getSiblingDB("app").hot.find().sort({_id:1}).toArray().map(d => d._id + "=" + d.n).join(" "))')"

section "H1 transaction 改了 _id 2 還沒提交（3 秒），另一個 transaction 與一個一般更新改同一份文件"
B=$(snap)
$DC exec -d -T cli mongosh --quiet 'mongodb://m1:27017/?directConnection=true' --eval 's = db.getMongo().startSession(); s.startTransaction(); s.getDatabase("app").hot.updateOne({_id: 2}, {$inc: {n: 1}}); sleep(3000); s.commitTransaction(); print("holder committed")'
sleep 1.5
log "另一個 transaction（第二條連線）："
$DC exec -T cli mongosh --quiet 'mongodb://m1:27017/?directConnection=true' --eval 's = db.getMongo().startSession(); s.startTransaction(); try { s.getDatabase("app").hot.updateOne({_id: 2}, {$inc: {n: 10}}); s.commitTransaction(); print("ok") } catch (e) { print("error " + e.code + " " + e.codeName + "；errorLabels " + JSON.stringify(e.errorLabels)); try { s.abortTransaction() } catch (_) {} }' 2>&1 | tr -d '\r' | code
log "一般更新（第三條連線，不用 transaction；只記耗時是否超過 100 與 1000 毫秒）："
$DC exec -T cli mongosh --quiet 'mongodb://m1:27017/?directConnection=true' --eval 't0 = Date.now(); r = db.getSiblingDB("app").hot.updateOne({_id: 2}, {$inc: {n: 100}}); d = Date.now() - t0; print("modifiedCount " + r.modifiedCount + "；超過 100 毫秒：" + (d > 100) + "；超過 1000 毫秒：" + (d > 1000))' 2>&1 | tr -d '\r' | code
sleep 2
A=$(snap)
delta "$B" "$A"
log "writeConflicts 的差大於 1（另一個 transaction 的 WriteConflict 只占 1）：$([ $DW -gt 1 ] && echo true || echo false)"
log "_id 2 的 n：$(Mq 'print(db.getSiblingDB("app").hot.findOne({_id: 2}).n)')（持有者 +1、另一個 transaction +10、一般更新 +100）"

# ---------- H2 ----------
section "H2 mongodb_exporter 0.54.0 的 /metrics"
$DC --profile exporter up -d exporter >/dev/null 2>&1
fetch() { $DC exec -T m1 bash -c 'exec 3<>/dev/tcp/exporter/9216 && printf "GET /metrics HTTP/1.0\r\nHost: exporter\r\n\r\n" >&3 && cat <&3' 2>/dev/null | tr -d '\r'; }
for i in $(seq 1 30); do fetch | grep -q '^mongodb_ss_metrics_operation_writeConflicts' && break; sleep 1; done
M=$(fetch | sed '1,/^$/d')
log "exporter 的旗標：$($DC --profile exporter config exporter 2>/dev/null | sed -n '/command:/,/image:/p' | grep -- '- ' | sed 's/^ *- //' | tr '\n' ' ')"
log "/metrics $(echo "$M" | wc -l) 行"
log "每個字串（不分大小寫）在非 # 行裡符合的行數，與符合行的 metric（去掉值）："
for s in writeConflicts write_conflicts update_conflicts "update conflicts"; do
  n=$(echo "$M" | grep -v '^#' | grep -ci "$s")
  echo "$s：$n 行"
  echo "$M" | grep -v '^#' | grep -i "$s" | sed 's/{.*//' | sed 's/^/  /'
done | code
log "上面這些 metric 的 # HELP 行："
echo "$M" | grep '^# HELP' | grep -iE 'writeConflicts|update_conflicts' | cut -c1-200 | code

log ""
log "# done $(date '+%F %T')（整輪 $(( $(date +%s) - T0 )) 秒）"
