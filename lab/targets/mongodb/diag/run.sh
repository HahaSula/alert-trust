#!/usr/bin/env bash
# 診斷方法的輕量實驗（MongoDB 8.0.34，3 member 的 replica set）。約 2 分鐘，結束後 docker compose down -v。
#   D0  預設值：profiler、slowms、FTDC、transactionLifetimeLimitSeconds、query stats 的參數
#   D1  sleep 指令拿 global 寫鎖，另一個 insert 等鎖：lockInfo、$currentOp 的 locks／waitingForLock／lockStats
#   D2  slow query log：預設 slowms 100 與 slowms 0 下的欄位、預設 write concern
#   D3  database profiler：level 1 的門檻、level 2 的文件欄位、system.profile 的大小
#   D4  閒置交易：$currentOp 的 desc／active／transaction；transactionLifetimeLimitSeconds=5 之後的中止
#   D5  FTDC：diagnostic.data 的檔案、getDiagnosticData 的頂層 key、清檔的 log 行
#   D6  getCmdLineOpts：--wiredTigerEngineConfigString 有沒有在 parsed 裡；實際的 cache 上限
#   D7  $indexStats 與 $collStats：查詢後的計數、collection scan、重啟後
#   D8  $queryStats：預設與打開取樣後
#   D9  replSetGetStatus 的欄位、serverStatus 的 oplog 區段、oplog 的 $collStats
#   D10 pt-mongodb-query-digest 3.7.2 讀 system.profile
#   D11 getLog：global 的行數上限；停掉兩個 secondary 後的 write concern 等待、退位與選舉的 log
# 用法：./run.sh（輸出 results/run-YYYYMMDD.md）。時間用 host 的 wall clock。
set -u
cd "$(dirname "$0")"
OUT=results/run-$(date +%Y%m%d).md
DC="docker compose"
TMP=$(mktemp -d)
log() { echo "$*" | tee -a "$OUT"; }
code() { log '```'; tee -a "$OUT"; log '```'; }
# M <svc>：從 stdin 讀 JS，用 mongosh 在那個 member 上跑（直接連線，沒有認證）
JSH='const J = x => EJSON.stringify(x); const A = db.getSiblingDB("app"); const AD = db.getSiblingDB("admin");'
M() { $DC exec -T "$1" mongosh --quiet --eval "$JSH $(cat)" 2>&1; }
# Mq <svc> <js>：一行
Mq() { $DC exec -T "$1" mongosh --quiet --eval "$JSH $2" 2>&1 | tr -d '\r'; }
section() { log ""; log "## $1  ($(date +%T))"; }
loglines() { $DC logs --no-log-prefix "$1" 2>&1 | wc -l; }
logdelta() { $DC logs --no-log-prefix "$1" 2>&1 | tail -n +$(($2+1)); }
state() { Mq "$1" 'try { print(db.hello().isWritablePrimary ? "PRIMARY" : (db.hello().secondary ? "SECONDARY" : "OTHER")) } catch (e) { print("DOWN") }'; }
wait_state() { for i in $(seq 1 60); do [ "$(state "$1")" = "$2" ] && return 0; sleep 1; done; return 1; }
primary() { for s in m1 m2 m3; do [ "$(state $s)" = PRIMARY ] && { echo $s; return; }; done; echo none; }

trap '$DC down -v >/dev/null 2>&1; rm -rf "$TMP"' EXIT
mkdir -p results; : > "$OUT"
$DC down -v >/dev/null 2>&1
T0=$(date +%s)
log "# run $(date '+%F %T')"
log ""
$DC up -d >/dev/null 2>&1 || { log "compose up 失敗"; $DC ps -a | code; exit 1; }
for s in m1 m2 m3; do for i in $(seq 1 60); do Mq $s 'print(db.adminCommand({ping:1}).ok)' 2>/dev/null | grep -qx 1 && break; sleep 1; done; done
Mq m1 'print(rs.initiate({_id:"rs0", members:[{_id:0, host:"m1:27017", priority:2}, {_id:1, host:"m2:27017"}, {_id:2, host:"m3:27017"}]}).ok)' >/dev/null
wait_state m1 PRIMARY || { log "m1 沒有成為 primary"; exit 1; }
wait_state m2 SECONDARY; wait_state m3 SECONDARY
M m1 < init.js >/dev/null
for i in $(seq 1 30); do [ "$(Mq m1 'print(A.items.countDocuments({}))')" = 5000 ] && break; sleep 1; done
log "- 版本：m1 $(Mq m1 'print(db.version())')、m2 $(Mq m2 'print(db.version())')、m3 $(Mq m3 'print(db.version())')；mongosh $($DC exec -T m1 mongosh --version | tr -d '\r')"
log "- pt-mongodb-query-digest：$($DC exec -T tool pt-mongodb-query-digest --version 2>&1 | grep -E '^(Version|Commit)' | tr '\n' ' ')"
log "- replica set：$(Mq m1 'print(rs.status().members.map(m => m.name + " " + m.stateStr).join(", "))')；app.items $(Mq m1 'print(A.items.countDocuments({}))') 筆"
log "- compose up 與 rs.initiate 完成 $(date +%T)"

# ---------- D0 ----------
section "D0 預設值（m2：只加 --replSet 與 --wiredTigerCacheSizeGB 0.25）"
log "getParameter（每個參數一行；查不到的印錯誤）與 app 庫的 profile -1："
M m2 <<'EOF' | code
for (const n of ["diagnosticDataCollectionEnabled", "diagnosticDataCollectionPeriodMillis", "diagnosticDataCollectionDirectorySizeMB", "diagnosticDataCollectionFileSizeMB", "transactionLifetimeLimitSeconds", "featureFlagQueryStats", "internalQueryStatsRateLimit", "internalQueryStatsSampleRate", "enableTestCommands", "slowms", "slowOpSampleRate"]) {
  try { const r = db.adminCommand({getParameter: 1, [n]: 1}); print(n + " = " + J(r[n])); }
  catch (e) { print(n + "：錯誤 " + e.codeName + "：" + e.message); }
}
const p = A.runCommand({profile: -1});
print("profile -1（app）：was " + p.was + ", slowms " + p.slowms + ", sampleRate " + p.sampleRate);
print("app 庫的 collection：" + A.getCollectionNames().sort().join(", "));
EOF

# ---------- D1 ----------
section "D1 sleep 指令拿 global 寫鎖（m1，lock: \"w\"，8 秒），另一條連線 insert 等鎖"
$DC exec -d -T m1 mongosh --quiet --eval 'db.adminCommand({sleep: 1, secs: 8, lock: "w", $comment: "lock_holder"})'
sleep 1
L0=$(loglines m1)
$DC exec -d -T m1 mongosh --quiet --eval 'db.getSiblingDB("app").runCommand({insert: "items", documents: [{_id: "w1"}], comment: "lock_waiter"})'
sleep 2
log "lockInfo：有 granted X 或有 pending 的資源（每筆列 mode 與 clientInfo.desc；連線編號換成 connN；opid 和 sleep 操作相同的標成 =holder）："
M m1 <<'EOF' | code
const ops = AD.aggregate([{$currentOp: {}}, {$match: {$or: [{"command.$comment": "lock_holder"}, {"command.comment": "lock_waiter"}]}}]).toArray();
const holder = ops.find(o => o.command.$comment === "lock_holder");
const li = db.adminCommand({lockInfo: 1}).lockInfo;
const fmt = e => e.mode + " " + (e.clientInfo.desc || "").replace(/^conn[0-9]+$/, "connN") + (holder && e.clientInfo.opid === holder.opid ? "(=holder)" : "");
for (const r of li) {
  if (!r.granted.some(e => e.mode === "X") && r.pending.length === 0) continue;
  print(r.resourceId + "  granted [" + r.granted.map(fmt).join(", ") + "]  pending " + r.pending.length + " [" + r.pending.map(fmt).join(", ") + "]");
}
print("granted 每筆的 key：" + Object.keys(li[0].granted[0]).join(", "));
print("clientInfo 的 key（使用者連線）：" + Object.keys(li.flatMap(r => r.granted).find(e => e.clientInfo.connectionId !== undefined).clientInfo).join(", "));
print("lockInfo 裡 opid 等於 sleep 操作的 granted 項目數：" + li.flatMap(r => r.granted).filter(e => holder && e.clientInfo.opid === holder.opid).length);
EOF
log "\$currentOp（預設參數）裡這兩個操作的鎖欄位："
M m1 <<'EOF' | code
const ops = AD.aggregate([{$currentOp: {}}, {$match: {$or: [{"command.$comment": "lock_holder"}, {"command.comment": "lock_waiter"}]}}]).toArray();
for (const o of ops) {
  const role = o.command.$comment || o.command.comment;
  print("[" + role + "] op " + o.op + ", ns " + o.ns + ", active " + o.active + ", waitingForLock " + o.waitingForLock);
  print("  locks " + J(o.locks));
  const ls = JSON.parse(J(o.lockStats));
  if (ls.Global && ls.Global.timeAcquiringMicros) ls.Global.timeAcquiringMicros = Object.fromEntries(Object.entries(ls.Global.timeAcquiringMicros).map(([k, v]) => [k, v > 0 ? "N>0" : v]));
  print("  lockStats " + J(ls));
  print("  queues " + J(Object.keys(o.queues || {})) + "；key 裡有 secs_running：" + ("secs_running" in o));
}
const w = db.adminCommand({currentOp: 1, waitingForLock: true});
print("currentOp 指令加 waitingForLock: true 的筆數中，comment 是 lock_waiter 的：" + w.inprog.filter(o => o.command && o.command.comment === "lock_waiter").length);
EOF
sleep 7
log "insert 結束後，它的 Slow query 行（等鎖約 6 秒，超過預設 slowms 100）："
logdelta m1 $L0 | python3 logq.py slow lock_waiter | code
log "lock_waiter 那一行：$(logdelta m1 $L0 | python3 logq.py wd lock_waiter)"
log "同樣的鎖等待再做一次，這次先把 slowms 設成 0（profile 指令，level 0），holder 5 秒："
Mq m1 'A.runCommand({profile: 0, slowms: 0})' >/dev/null
L0=$(loglines m1)
$DC exec -d -T m1 mongosh --quiet --eval 'db.adminCommand({sleep: 1, secs: 5, lock: "w", $comment: "lock_holder_s0"})'
sleep 1
$DC exec -d -T m1 mongosh --quiet --eval 'db.getSiblingDB("app").runCommand({insert: "items", documents: [{_id: "w2"}], comment: "lock_waiter_s0"})'
sleep 7
Mq m1 'A.runCommand({profile: 0, slowms: 100})' >/dev/null
logdelta m1 $L0 | python3 logq.py slow lock_waiter_s0 | grep -E '^\[|locks|writeConcern' | sed -E 's/"timeAcquiringMicros":\{"w":[0-9]+\}/"timeAcquiringMicros":{"w":N}/' | code
log "lock_waiter_s0 那一行：$(logdelta m1 $L0 | python3 logq.py wd lock_waiter_s0)"

# ---------- D2 ----------
section "D2 slow query log：預設 slowms 100、再改 slowms 0（profile 指令，level 0）"
L0=$(loglines m1)
M m1 <<'EOF' | code
A.items.find({v: {$gte: 4990}}).comment("scan_default").toArray();
A.items.find({_id: 1, $where: "sleep(150) || true"}).comment("where_150ms").toArray();
print("slowms 0：" + J(A.runCommand({profile: 0, slowms: 0}).ok));
A.items.find({v: {$gte: 4990}}).comment("scan_slowms0").toArray();
A.items.insertOne({_id: "d2a", k: -1}, {comment: "ins_default_wc"});
A.items.insertOne({_id: "d2b", k: -1}, {writeConcern: {w: 1}, comment: "ins_w1"});
A.items.insertOne({_id: "d2c", k: -1}, {writeConcern: {w: "majority"}, comment: "ins_wmajority"});
A.runCommand({profile: 0, slowms: 100});
print("slowms 回到 " + A.runCommand({profile: -1}).slowms);
EOF
sleep 1
log "這段期間 m1 的 log 新增 $(($(loglines m1)-L0)) 行、其中 Slow query $(logdelta m1 $L0 | grep -c '"Slow query"') 行。各 comment 的第一行："
logdelta m1 $L0 | python3 logq.py slow scan_default where_150ms scan_slowms0 ins_default_wc ins_w1 ins_wmajority | code
log "這段 log 裡含 waitForWriteConcernDuration 的行數：$(logdelta m1 $L0 | grep -c waitForWriteConcernDuration)；app.* 的 Slow query 行裡 storage 是 {} 的：$(logdelta m1 $L0 | grep '"Slow query"' | grep '"ns":"app\.' | grep -c '"storage":{}')、storage 有內容的：$(logdelta m1 $L0 | grep '"Slow query"' | grep '"ns":"app\.' | grep '"storage":{"' -c)"

# ---------- D3 ----------
section "D3 database profiler（m1 的 app 庫）：level 1（slowms 100）與 level 2"
M m1 <<'EOF' | code
print("level 1：" + J(A.runCommand({profile: 1}).ok) + "，profile -1 → " + J((({was, slowms, sampleRate}) => ({was, slowms, sampleRate}))(A.runCommand({profile: -1}))));
A.items.find({v: {$gte: 4995}}).comment("p1_fast_scan").toArray();
A.items.find({_id: 2, $where: "sleep(150) || true"}).comment("p1_where_150ms").toArray();
const c = n => A.system.profile.countDocuments({"command.comment": n});
print("level 1 下 system.profile 的筆數：p1_fast_scan " + c("p1_fast_scan") + "、p1_where_150ms " + c("p1_where_150ms"));
A.runCommand({profile: 2});
A.items.find({v: {$gte: 4990}}).comment("p2_scan").toArray();
A.items.find({_id: 3}).comment("p2_by_id").toArray();
A.items.insertOne({_id: "d3a", k: -1}, {comment: "p2_ins_default_wc"});
A.items.updateOne({_id: 4}, {$set: {v: -4}}, {comment: "p2_update"});
A.runCommand({profile: 0});
print("level 0 之後 profile -1 的 was：" + A.runCommand({profile: -1}).was);
for (const n of ["p1_where_150ms", "p2_scan", "p2_by_id", "p2_ins_default_wc", "p2_update"]) {
  const d = A.system.profile.findOne({"command.comment": n});
  if (!d) { print("[" + n + "] 沒有文件"); continue; }
  print("[" + n + "] key：" + Object.keys(d).join(", "));
  const pick = {};
  for (const f of ["op", "ns", "planSummary", "keysExamined", "docsExamined", "nreturned", "ninserted", "nModified", "writeConcern", "waitForWriteConcernDuration", "waitForWriteConcernDurationMillis", "flowControl", "storage"]) pick[f] = (f in d) ? d[f] : "（沒有）";
  print("  " + J(pick));
}
const info = A.getCollectionInfos({name: "system.profile"})[0];
print("system.profile 的 options：" + J(info.options));
const st = A.system.profile.aggregate([{$collStats: {storageStats: {}}}]).next().storageStats;
print("system.profile 的 storageStats：capped " + st.capped + ", maxSize " + st.maxSize + ", count " + st.count);
EOF

# ---------- D4 ----------
section "D4 閒置交易（m1）：\$currentOp 的欄位；transactionLifetimeLimitSeconds=5 之後"
# txn_a：預設 60 秒的期限；開交易、insert 一筆後 client 端 sleep 8 秒再 commit
$DC exec -T m1 mongosh --quiet --eval 'const s = db.getMongo().startSession(); s.startTransaction(); s.getDatabase("app").tx.insertOne({n: "txn_a"}); sleep(8000); try { s.commitTransaction(); print("txn_a commit ok") } catch (e) { print("txn_a commit 錯誤 " + e.codeName + " code " + e.code) }' > "$TMP/txn_a.out" 2>&1 &
PA=$!
sleep 3
M m1 <<'EOF' | code
const sel = o => o.transaction && o.transaction.parameters;
const all = AD.aggregate([{$currentOp: {}}, {$match: {"transaction.parameters": {$exists: true}}}]).toArray();
print("$currentOp（預設參數）裡有 transaction 的筆數：" + all.length);
for (const o of all) {
  print("desc " + o.desc + ", active " + o.active + ", type " + o.type);
  print("top-level key：" + Object.keys(o).join(", "));
  print("transaction 的 key：" + Object.keys(o.transaction).join(", "));
  print("transaction.parameters 的 key：" + Object.keys(o.transaction.parameters).join(", "));
  const t = o.transaction;
  print("timeOpenMicros > 0：" + (t.timeOpenMicros > 0) + "；timeInactiveMicros > 0：" + (t.timeInactiveMicros > 0));
  print("expiryTime − startWallClockTime（秒）：" + Math.round((new Date(t.expiryTime) - new Date(t.startWallClockTime)) / 1000));
}
print("$currentOp idleSessions:false 的筆數：" + AD.aggregate([{$currentOp: {idleSessions: false}}, {$match: {"transaction.parameters": {$exists: true}}}]).toArray().length);
print("$currentOp 加 active:true 條件的筆數：" + AD.aggregate([{$currentOp: {}}, {$match: {"transaction.parameters": {$exists: true}, active: true}}]).toArray().length);
print("currentOp 指令（預設）的筆數：" + db.adminCommand({currentOp: 1}).inprog.filter(o => o.transaction && o.transaction.parameters).length);
print("currentOp 指令加 $all: true 的筆數：" + db.adminCommand({currentOp: 1, $all: true}).inprog.filter(o => o.transaction && o.transaction.parameters).length);
EOF
wait $PA
log "txn_a 的 client 輸出：$(tr -d '\r' < "$TMP/txn_a.out")"
log "setParameter transactionLifetimeLimitSeconds=5：$(Mq m1 'print(J(db.adminCommand({setParameter: 1, transactionLifetimeLimitSeconds: 5}).was))')（was）"
L0=$(loglines m1)
$DC exec -T m1 mongosh --quiet --eval 'const s = db.getMongo().startSession(); s.startTransaction(); s.getDatabase("app").tx.insertOne({n: "txn_b"}); sleep(20000); try { s.commitTransaction(); print("txn_b commit ok") } catch (e) { print("txn_b commit 錯誤 " + e.codeName + " code " + e.code + "：" + e.message) }' > "$TMP/txn_b.out" 2>&1 &
PB=$!
TS=$(date +%s)
sleep 2
log "txn_b 開始 2 秒後：expiryTime − startWallClockTime（秒）$(Mq m1 'const o = AD.aggregate([{$currentOp: {}}, {$match: {"transaction.parameters": {$exists: true}}}]).toArray()[0]; print(o ? Math.round((new Date(o.transaction.expiryTime) - new Date(o.transaction.startWallClockTime)) / 1000) : "沒有")')"
GONE=""
for i in $(seq 1 25); do sleep 1; n=$(Mq m1 'print(AD.aggregate([{$currentOp: {}}, {$match: {"transaction.parameters": {$exists: true}}}]).toArray().length)'); [ "$n" = 0 ] && { GONE=$(( $(date +%s) - TS )); break; }; done
log "txn_b 從 \$currentOp 消失：${GONE:-沒有在 27 秒內消失}（開始後秒數，host 時鐘；只當參考）"
wait $PB
log "txn_b 的 client 輸出（client 端 sleep 20 秒後 commit）："
tr -d '\r' < "$TMP/txn_b.out" | code
log "這段期間 m1 新增 $(($(loglines m1)-L0)) 行；含 transactionLifetimeLimitSeconds 的 $(logdelta m1 $L0 | grep -c transactionLifetimeLimitSeconds) 行；含 Aborting 的 $(logdelta m1 $L0 | grep -ci aborting) 行。含 transactionLifetimeLimitSeconds 的行（lsid、txnNumber 等換成 X，只取 c、id、msg 與 attr 的 key）："
logdelta m1 $L0 | grep -i -E 'transactionLifetimeLimitSeconds|Aborting' | python3 -c '
import json, sys
for raw in sys.stdin:
    try: d = json.loads(raw)
    except ValueError: continue
    print(json.dumps({"s": d.get("s"), "c": d.get("c"), "id": d.get("id"), "msg": d.get("msg"), "attr_keys": list(d.get("attr", {}).keys())}, ensure_ascii=False))
' | code
log "app.tx 裡的文件（n 欄）：$(Mq m1 'print(J(A.tx.find({}, {_id: 0, n: 1}).toArray().map(d => d.n)))')"
Mq m1 'db.adminCommand({setParameter: 1, transactionLifetimeLimitSeconds: 60})' >/dev/null

# ---------- D5 ----------
section "D5 FTDC（m1）：diagnostic.data、getDiagnosticData、清檔的 log 行"
log "diagnostic.data 的檔案（檔名裡的時間換成 <ts>；大小是 bytes）："
$DC exec -T m1 sh -c 'cd /data/db/diagnostic.data && for f in *; do echo "$f $(stat -c %s "$f")"; done' | sed -E 's/[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}-[0-9]{2}-[0-9]{2}Z/<ts>/' | code
M m1 <<'EOF' | code
const r = db.adminCommand({getDiagnosticData: 1});
print("getDiagnosticData 的頂層 key：" + Object.keys(r).filter(k => !k.startsWith("$") && k !== "operationTime").join(", "));
print("data 的 key：" + Object.keys(r.data).join(", "));
print("data.serverStatus 有 oplog：" + ("oplog" in r.data.serverStatus) + "；有 lockContentionMetrics 相關的 locks：" + ("locks" in r.data.serverStatus) + "；有 sharding：" + ("sharding" in r.data.serverStatus));
print("data.replSetGetStatus.members 的筆數：" + r.data.replSetGetStatus.members.length);
EOF
log "m1 的 log 共 $(loglines m1) 行；含 Cleaning file over full-time diagnostic data capture quota 的 $($DC logs --no-log-prefix m1 2>&1 | grep -c 'Cleaning file over full-time diagnostic data capture quota') 行；c 是 FTDC 的 $($DC logs --no-log-prefix m1 2>&1 | grep -c '"c":"FTDC"') 行"

# ---------- D6 ----------
section "D6 getCmdLineOpts 與實際的 cache 上限（m3：--wiredTigerCacheSizeGB 0.25 --wiredTigerEngineConfigString cache_size=200M）"
M m3 <<'EOF' | code
const r = db.adminCommand({getCmdLineOpts: 1});
print("argv：" + J(r.argv));
print("parsed：" + J(r.parsed));
EOF
log "serverStatus 的 wiredTiger.cache[\"maximum bytes configured\"]：m2 $(Mq m2 'print(db.serverStatus().wiredTiger.cache["maximum bytes configured"])')、m3 $(Mq m3 'print(db.serverStatus().wiredTiger.cache["maximum bytes configured"])')"

# ---------- D7 ----------
section "D7 \$indexStats 與 \$collStats（建 k_1 後在 m2 上查詢；docker compose restart m2 前後）"
Mq m1 'print(A.items.createIndex({k: 1}))' >/dev/null
for i in $(seq 1 30); do Mq m2 'print(A.items.getIndexes().length)' | grep -qx 2 && break; sleep 1; done
IS='print(J(A.items.aggregate([{$indexStats: {}}]).toArray().map(x => ({name: x.name, ops: x.accesses.ops, since_is_date: x.accesses.since instanceof Date, key: Object.keys(x).join("|")})).sort((a, b) => a.name < b.name ? -1 : 1)))'
CS='const s = A.items.aggregate([{$collStats: {queryExecStats: {}}}]).next(); print(J(s.queryExecStats))'
log "m2（secondary）建好 index 後、還沒查詢：$(Mq m2 "$IS")"
SINCE0=$(Mq m2 'print(A.items.aggregate([{$indexStats: {}}, {$match: {name: "k_1"}}]).next().accesses.since.getTime())')
log "\$collStats queryExecStats（查詢前）：$(Mq m2 "$CS")"
M m2 <<'EOF' | code
for (let i = 0; i < 3; i++) A.items.find({k: 5 + i}).toArray();
print("k 查 3 次（筆數各 50）；v 的範圍查 1 次（沒有 index）：" + A.items.find({v: {$gte: 4990}}).toArray().length + " 筆");
print("explain 的 winningPlan：k → " + A.items.find({k: 5}).explain().queryPlanner.winningPlan.inputStage.stage + "，v → " + A.items.find({v: {$gte: 4990}}).explain().queryPlanner.winningPlan.stage);
EOF
log "查詢後 \$indexStats：$(Mq m2 "$IS")"
log "查詢後 \$collStats queryExecStats：$(Mq m2 "$CS")"
$DC restart m2 >/dev/null 2>&1
wait_state m2 SECONDARY
log "docker compose restart m2 之後（state $(state m2)）：\$indexStats $(Mq m2 "$IS")"
log "k_1 的 since 比重啟前晚：$( [ "$(Mq m2 'print(A.items.aggregate([{$indexStats: {}}, {$match: {name: "k_1"}}]).next().accesses.since.getTime())')" -gt "$SINCE0" ] && echo yes || echo no)；\$collStats queryExecStats：$(Mq m2 "$CS")"

# ---------- D8 ----------
section "D8 \$queryStats（m1）：預設、打開取樣（internalQueryStatsRateLimit=-1）後"
M m1 <<'EOF' | code
try { const r = AD.aggregate([{$queryStats: {}}]).toArray(); print("預設：成功，筆數 " + r.length); } catch (e) { print("預設：錯誤 " + e.codeName + " code " + e.code + "：" + e.message); }
print("setParameter internalQueryStatsRateLimit=-1 的 was：" + db.adminCommand({setParameter: 1, internalQueryStatsRateLimit: -1}).was);
for (const k of [11, 12, 13]) A.items.find({k: k}).toArray();
A.items.find({v: {$gte: 4990}}).toArray();
const r = AD.aggregate([{$queryStats: {}}, {$match: {"key.queryShape.cmdNs.coll": "items"}}]).toArray();
print("items 的查詢形狀筆數：" + r.length);
for (const x of r) {
  print("key 的 key：" + Object.keys(x.key).join(", ") + "；key.queryShape：" + J(x.key.queryShape));
  print("  metrics 的 key：" + Object.keys(x.metrics).join(", "));
  print("  execCount " + x.metrics.execCount + "；keysExamined 的 key：" + Object.keys(x.metrics.keysExamined || {}).join(", ") + "；docsExamined.sum " + (x.metrics.docsExamined ? x.metrics.docsExamined.sum : "（沒有）"));
}
print("internalQueryStatsRateLimit 改回 0 的 was：" + db.adminCommand({setParameter: 1, internalQueryStatsRateLimit: 0}).was);
EOF

# ---------- D9 ----------
section "D9 replSetGetStatus、serverStatus 的 oplog 區段、oplog 的 \$collStats"
M m1 <<'EOF' | code
const s = db.adminCommand({replSetGetStatus: 1});
print("writeMajorityCount " + s.writeMajorityCount + "；optimes 的 key：" + Object.keys(s.optimes).join(", "));
for (const m of s.members) {
  print(m.name + " " + m.stateStr + "：optimeDurable " + ("optimeDurable" in m) + "、lastHeartbeatMessage " + J(m.lastHeartbeatMessage) + "、syncSourceHost " + J(m.syncSourceHost) + "、pingMs " + ("pingMs" in m) + "、infoMessage " + J(m.infoMessage));
}
print("serverStatus() 預設有 oplog 區段：" + ("oplog" in db.serverStatus()));
const o = db.serverStatus({oplog: 1}).oplog;
print("serverStatus({oplog: 1}).oplog 的 key：" + Object.keys(o).join(", ") + "；latestOptime − earliestOptime > 0 秒：" + (o.latestOptime.t - o.earliestOptime.t > 0));
const st = db.getSiblingDB("local").oplog.rs.aggregate([{$collStats: {storageStats: {}}}]).next().storageStats;
print("local.oplog.rs 的 storageStats：capped " + st.capped + "、maxSize > 0 " + (st.maxSize > 0) + "、size > 0 " + (st.size > 0) + "、有 max 這個 key " + ("max" in st));
EOF

# ---------- D10 ----------
section "D10 pt-mongodb-query-digest 3.7.2（tool 容器）讀 m1 的 app.system.profile（D3 留下的文件，profiler 已回到 level 0）"
log "system.profile 的文件數：$(Mq m1 'print(A.system.profile.countDocuments({}))')"
$DC exec -T tool sh -c 'pt-mongodb-query-digest -c mongodb://m1:27017 > /tmp/nodb.out 2>&1; echo "沒有 --database：exit=$? out_lines=$(wc -l < /tmp/nodb.out)"; head -3 /tmp/nodb.out; pt-mongodb-query-digest -c -d app mongodb://m1:27017 > /tmp/app.out 2>&1; echo "-d app：exit=$? out_lines=$(wc -l < /tmp/app.out)"' | code
log "-d app 的完整輸出（時間戳換成 <ts>）："
$DC exec -T tool cat /tmp/app.out | sed -E 's/[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9:.]+( [+-][0-9]{4} [A-Z]+)?/<ts>/g' | code
log "-d app 的輸出裡含 Namespace 的行數 $($DC exec -T tool grep -c Namespace /tmp/app.out)、含 Fingerprint 的行數 $($DC exec -T tool grep -c -i Fingerprint /tmp/app.out)、含 # Query 的行數 $($DC exec -T tool grep -c '^# Query' /tmp/app.out)、最後一行：$($DC exec -T tool tail -1 /tmp/app.out)"
log "對 admin 庫（profiler 關、system.profile 沒有文件）："
$DC exec -T tool sh -c 'pt-mongodb-query-digest -c -d admin mongodb://m1:27017 > /tmp/adm.out 2>&1; echo "-d admin：exit=$? out_lines=$(wc -l < /tmp/adm.out)"; cat /tmp/adm.out' | sed -E 's/time="[^"]+"/time="<ts>"/' | code

# ---------- D11 ----------
section "D11 getLog 與 replica set 失去多數（停掉 m2、m3）"
M m1 <<'EOF' | code
let g = db.adminCommand({getLog: "global"});
print("getLog * 的 names：" + J(db.adminCommand({getLog: "*"}).names));
print("global：totalLinesWritten " + (g.totalLinesWritten > 1024 ? "> 1024" : g.totalLinesWritten) + "，log 的筆數 " + g.log.length + "，每筆的型別 " + typeof g.log[0]);
print("slowms 0 後 findOne 1100 次：" + A.runCommand({profile: 0, slowms: 0}).ok);
for (let i = 0; i < 1100; i++) A.items.findOne({_id: i});
A.runCommand({profile: 0, slowms: 100});
g = db.adminCommand({getLog: "global"});
print("之後 global：totalLinesWritten > 1024 " + (g.totalLinesWritten > 1024) + "，log 的筆數 " + g.log.length + "，log 字串的總長度 " + g.log.reduce((a, s) => a + s.length, 0) + " bytes 以內（> 1000000：" + (g.log.reduce((a, s) => a + s.length, 0) > 1000000) + "）");
print("global 裡含 Election succeeded, assuming primary role 的筆數：" + g.log.filter(s => s.includes("Election succeeded, assuming primary role")).length + "（初次選舉那一行已被擠掉時是 0）");
EOF
L0=$(loglines m1)
$DC stop m2 m3 >/dev/null 2>&1
TS=$(date +%s)
log "停掉 m2、m3（docker compose stop），m1 的 state：$(state m1)"
$DC exec -T m1 mongosh --quiet --eval 'try { const r = db.getSiblingDB("app").items.insertOne({_id: "d11_default"}, {comment: "maj_default_wc"}); print("default wc：ok " + r.acknowledged) } catch (e) { print("default wc：錯誤 " + e.codeName + " code " + e.code) }' > "$TMP/wd.out" 2>&1 &
PW1=$!
$DC exec -T m1 mongosh --quiet --eval 'try { db.getSiblingDB("app").items.insertOne({_id: "d11_wt"}, {writeConcern: {w: "majority", wtimeout: 4000}, comment: "maj_wtimeout4000"}); print("w majority wtimeout 4000：ok") } catch (e) { print("w majority wtimeout 4000：錯誤 " + e.codeName + " code " + e.code + "；writeConcernError " + JSON.stringify(e.writeConcernError ? e.writeConcernError.codeName : null)) }' > "$TMP/wt.out" 2>&1 &
PW2=$!
sleep 2
log "停掉 2 秒後，\$currentOp 裡這兩個 insert："
M m1 <<'EOF' | code
for (const o of AD.aggregate([{$currentOp: {}}, {$match: {"command.comment": {$in: ["maj_default_wc", "maj_wtimeout4000"]}}}]).toArray()) {
  print("[" + o.command.comment + "] active " + o.active + "、waitForWriteConcernDurationMillis " + (("waitForWriteConcernDurationMillis" in o) ? (o.waitForWriteConcernDurationMillis > 0 ? "N>0" : o.waitForWriteConcernDurationMillis) : "（沒有）") + "、msg " + J(o.msg) + "、waitingForLock " + o.waitingForLock);
}
EOF
wait $PW2
log "wtimeout 4000 的 client 輸出：$(tr -d '\r' < "$TMP/wt.out")"
for i in $(seq 1 30); do [ "$(state m1)" != PRIMARY ] && break; sleep 1; done
log "m1 不再是 primary（停掉後約 $(( $(date +%s) - TS )) 秒，host 時鐘；只當參考）：state $(state m1)"
wait $PW1
log "default wc 的 client 輸出：$(tr -d '\r' < "$TMP/wd.out")"
sleep 1
log "m1 的 docker log 新增的行裡：含 Can't see a majority of the set, relinquishing primary 的 $(logdelta m1 $L0 | grep -c "Can't see a majority of the set, relinquishing primary") 行；兩個 insert 的 Slow query 行："
logdelta m1 $L0 | python3 logq.py slow maj_wtimeout4000 maj_default_wc | grep -E '^\[|writeConcern|waitForWriteConcern|errName|errCode' | sed -E 's/(waitForWriteConcernDurationMillis|waitForWriteConcernDuration): [0-9]+/\1: N/' | code
log "m1 的 getLog global 裡含 Can't see a majority of the set, relinquishing primary 的筆數：$(Mq m1 'print(db.adminCommand({getLog: "global"}).log.filter(s => s.includes("Can'"'"'t see a majority of the set, relinquishing primary")).length)')"
$DC start m2 m3 >/dev/null 2>&1
for i in $(seq 1 60); do P=$(primary); [ "$P" != none ] && break; sleep 1; done
log "啟動 m2、m3 後的 primary：$P（priority 2 的 m1 之後會再接手）"
wait_state m1 PRIMARY
sleep 1
log "各 member 的 getLog global 裡含 Election succeeded, assuming primary role 的筆數：m1 $(Mq m1 'print(db.adminCommand({getLog: "global"}).log.filter(s => s.includes("Election succeeded, assuming primary role")).length)')、m2 $(Mq m2 'print(db.adminCommand({getLog: "global"}).log.filter(s => s.includes("Election succeeded, assuming primary role")).length)')、m3 $(Mq m3 'print(db.adminCommand({getLog: "global"}).log.filter(s => s.includes("Election succeeded, assuming primary role")).length)')；m1 的 docker log 這段新增的行裡 $(logdelta m1 $L0 | grep -c 'Election succeeded, assuming primary role') 行"
log "m1 getLog 裡那一行的 c、id、msg：$(Mq m1 'const s = db.adminCommand({getLog: "global"}).log.filter(s => s.includes("Election succeeded, assuming primary role")).pop(); if (s) { const d = JSON.parse(s); print(JSON.stringify({c: d.c, id: d.id, msg: d.msg})) } else print("沒有")')"
log "最後的 replica set：$(Mq m1 'print(rs.status().members.map(m => m.name + " " + m.stateStr).join(", "))')"

log ""
log "# done $(date '+%F %T')（整輪 $(( $(date +%s) - T0 )) 秒）"
