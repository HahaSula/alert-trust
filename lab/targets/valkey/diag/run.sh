#!/usr/bin/env bash
# 診斷方法的輕量實驗（Valkey 9.1.3：primary、replica、sentinel 各一）。約 2 分鐘，結束後 docker compose down -v。
#   D0  預設值：commandlog、latency-monitor-threshold、hide-user-data-from-log、replica-ignore-maxmemory、busy-reply-threshold 等；DEBUG 的錯誤
#   D1  COMMANDLOG：三種清單、每筆的欄位、32 個參數與 128 位元組的截斷；SLOWLOG
#   D2  超過 busy-reply-threshold 的 EVAL 與 FCALL：PING、FUNCTION STATS、CLIENT LIST 收到什麼；log
#   D3  valkey-cli --latency／--latency-history：DEBUG SLEEP 時的 max
#   D4  LATENCY LATEST／HISTORY／DOCTOR：門檻 0 與 1
#   D5  BGSAVE：進行中與結束後的 INFO persistence、log；資料目錄不可寫時的失敗與 MISCONF
#   D6  pubsub 的 client-output-buffer-limit：CLIENT LIST 的 omem、斷線的 log 行、計數
#   D7  maxclients：新連線的錯誤、rejected_connections
#   D8  volatile-lru 而沒有 key 有 TTL：寫入的錯誤、INFO keyspace、TTL；replica-ignore-maxmemory
#   D9  valkey-cli --hotkeys／--bigkeys／--memkeys：輸出與伺服器端的 commandstats
#   D10 MEMORY DOCTOR、valkey-server --check-system、啟動時的 WARNING
#   D11 replica 的 primary 停掉：INFO replication、ROLE、log；Sentinel 的 INFO sentinel、SENTINEL MASTER、TILT 與 failover 的事件行
# 用法：./run.sh（輸出 results/run-YYYYMMDD.md）。時間用 host 的 wall clock。
set -u
cd "$(dirname "$0")"
OUT=results/run-$(date +%Y%m%d).md
DC="docker compose"
log() { echo "$*" | tee -a "$OUT"; }
code() { log '```'; tee -a "$OUT"; log '```'; }
# C <host> <args...>：在 tool 容器用 valkey-cli 對那台送一個指令（非 tty，預設 raw 輸出）
C() { local h=$1; shift; $DC exec -T tool valkey-cli -h "$h" "$@" 2>&1; }
# CN：同上但用 --no-raw，看得出巢狀結構
CN() { local h=$1; shift; $DC exec -T tool valkey-cli --no-raw -h "$h" "$@" 2>&1; }
S() { $DC exec -T tool valkey-cli -h s1 -p 26379 "$@" 2>&1; }
section() { log ""; log "## $1  ($(date +%T))"; }
loglines() { $DC logs --no-log-prefix "$1" 2>&1 | wc -l; }
logdelta() { $DC logs --no-log-prefix "$1" 2>&1 | tail -n +$(($2+1)); }
# 時間戳、pid、位址、id 換成固定字串，只為了讓輸出好比對
mask() { sed -E 's/^[0-9]+:([A-Z]) [0-9]{2} [A-Za-z]{3} [0-9]{4} [0-9:.]+/<pid>:\1 <ts>/; s/([0-9]{1,3}\.){3}[0-9]{1,3}/<ip>/g; s/pid [0-9]+/pid <n>/; s/id=[0-9]+ /id=<n> /'; }
info() { C "$1" INFO "$2" | tr -d '\r' | grep -E "^($3):"; }
SPIN='local t=redis.call("TIME"); local s=t[1]*1000000+t[2]; repeat local n=redis.call("TIME") until (n[1]*1000000+n[2])-s>tonumber(ARGV[1])*1000; return 1'

TMPD=$(mktemp -d)
trap '$DC down -v >/dev/null 2>&1; rm -rf "$TMPD"' EXIT
mkdir -p results; : > "$OUT"
$DC down -v >/dev/null 2>&1
T0=$(date +%s)
log "# run $(date '+%F %T')"
log ""
$DC up -d >/dev/null 2>&1 || { log "compose up 失敗"; $DC ps -a | code; exit 1; }
for h in v1 v2; do for i in $(seq 1 30); do [ "$(C $h PING)" = PONG ] && break; sleep 1; done; done
for i in $(seq 1 30); do [ "$(info v2 replication master_link_status)" = "master_link_status:up" ] && break; sleep 1; done
for i in $(seq 1 30); do S SENTINEL MASTER mymaster | grep -qx num-slaves && [ "$(S SENTINEL MASTER mymaster | grep -A1 -x num-slaves | tail -1)" = 1 ] && break; sleep 1; done
log "- 版本：v1 $(info v1 server valkey_version)、v2 $(info v2 server valkey_version)、s1 $(S INFO server | tr -d '\r' | grep -E '^(valkey_version|server_mode):' | tr '\n' ' ')；valkey-cli $($DC exec -T tool valkey-cli --version)"
log "- v2 $(info v2 replication 'role|master_link_status' | tr '\n' ' ')；s1 看到的 num-slaves $(S SENTINEL MASTER mymaster | grep -A1 -x num-slaves | tail -1)"
log "- compose up 與複寫就緒 $(date +%T)"

# ---------- D0 ----------
section "D0 預設值（v1：官方映像的預設指令，沒有設定檔、還沒有 CONFIG SET）"
log "CONFIG GET（每個參數一行 \`名稱 = 值\`）："
for p in 'commandlog-*' 'slowlog-*' latency-monitor-threshold latency-tracking hide-user-data-from-log replica-ignore-maxmemory replica-read-only busy-reply-threshold lua-time-limit maxmemory-policy maxmemory loglevel enable-debug-command repl-timeout repl-backlog-size client-output-buffer-limit appendonly save maxclients stop-writes-on-bgsave-error rdb-key-save-delay; do
  C v1 CONFIG GET "$p" | tr -d '\r' | paste - - | awk -F'\t' '{print $1 " = " $2}'
done | code
log "DEBUG SLEEP 0（v1，沒有加 enable-debug-command）："
C v1 DEBUG SLEEP 0 | code
log "v1 的 executable 與 config_file：$(info v1 server 'executable|config_file' | tr '\n' ' ')"

# ---------- D1 ----------
section "D1 COMMANDLOG（v1）：三種清單、欄位、截斷；SLOWLOG"
log "先把 large-request 門檻改 500、large-reply 門檻改 300（bytes）；slow 維持預設 10000 微秒。用 labcli 這個 client 名稱送 RPUSH（第一個值 200 bytes，共 41 個參數）、LRANGE 與一個約 50 毫秒的 EVAL："
C v1 CONFIG SET commandlog-request-larger-than 500 commandlog-reply-larger-than 300 | code
L200=$(printf 'x%.0s' $(seq 200)); A39=$(seq -f 'e%g' 1 39 | tr '\n' ' ')
printf 'CLIENT SETNAME labcli\nRPUSH biglist %s %s\nLRANGE biglist 0 -1\nEVAL "%s" 0 50\n' "$L200" "$A39" "$(echo "$SPIN" | sed 's/"/\\"/g')" | $DC exec -T tool valkey-cli -h v1 >/dev/null 2>&1
log "COMMANDLOG GET 20 large-request（只留 client 名稱 labcli 的那筆；--no-raw）："
CN v1 COMMANDLOG GET 20 large-request | awk '/^ *[0-9]+\) 1\) \(integer\)/{if(b~/"labcli"/)print b; b=""} {b=b $0 "\n"} END{if(b~/"labcli"/)print b}' | sed -E 's/\(integer\) 1[0-9]{9}/(integer) <ts>/; s/[0-9.]+:[0-9]+"/<ip>:<port>"/' | code
log "COMMANDLOG GET 20 large-reply 裡 labcli 的那筆（只列指令、值、名稱；raw 輸出每筆 6 段）："
CN v1 COMMANDLOG GET 20 large-reply | awk '/^ *[0-9]+\) 1\) \(integer\)/{if(b~/"labcli"/)print b; b=""} {b=b $0 "\n"} END{if(b~/"labcli"/)print b}' | sed -E 's/\(integer\) 1[0-9]{9}/(integer) <ts>/; s/[0-9.]+:[0-9]+"/<ip>:<port>"/' | code
log "COMMANDLOG GET 20 slow 裡 labcli 的那筆："
CN v1 COMMANDLOG GET 20 slow | awk '/^ *[0-9]+\) 1\) \(integer\)/{if(b~/"labcli"/)print b; b=""} {b=b $0 "\n"} END{if(b~/"labcli"/)print b}' | sed -E 's/\(integer\) 1[0-9]{9}/(integer) <ts>/; s/[0-9.]+:[0-9]+"/<ip>:<port>"/; s/\(integer\) [0-9]{5,}$/(integer) <微秒>/' | code
log "不存在的種類、COMMANDLOG LEN、SLOWLOG（舊指令）："
{ echo "COMMANDLOG GET 1 bogus → $(C v1 COMMANDLOG GET 1 bogus)"
  for t in slow large-request large-reply; do echo "COMMANDLOG LEN $t → $(C v1 COMMANDLOG LEN $t)"; done
  echo "SLOWLOG LEN → $(C v1 SLOWLOG LEN)"
  echo "SLOWLOG GET 1 的第 4 段（指令）→ $(CN v1 SLOWLOG GET 1 | sed -n '4,5p' | tr -s ' ' | tr '\n' ' ')"
  echo "SLOWLOG GET 1 的筆數（-1 表示全部）與 COMMANDLOG GET -1 slow 的筆數：$(CN v1 SLOWLOG GET -1 | grep -c '1) (integer)')、$(CN v1 COMMANDLOG GET -1 slow | grep -c '1) (integer)')"; } | code
C v1 CONFIG SET commandlog-request-larger-than 1048576 commandlog-reply-larger-than 1048576 >/dev/null

# ---------- D2 ----------
section "D2 超過 busy-reply-threshold 的腳本（v1）：EVAL 與 FCALL 各跑約 1500 毫秒"
log "busy-reply-threshold 改成 300（毫秒）；EVAL 在 Lua 裡用 TIME 迴圈約 1500 毫秒（只佔一個核心約 1.5 秒），0.8 秒後從另一條連線送 PING、FUNCTION STATS、CLIENT LIST、INFO server："
C v1 CONFIG SET busy-reply-threshold 300 >/dev/null
C v1 FUNCTION LOAD REPLACE "#!lua name=lab
redis.register_function('spin', function(keys, args) $(echo "$SPIN" | sed 's/ARGV/args/') end)" >/dev/null
L0=$(loglines v1)
$DC exec -d -T tool valkey-cli -h v1 EVAL "$SPIN" 0 1500
sleep 0.8
for c in PING "FUNCTION STATS" "CLIENT LIST" "INFO server"; do echo "[EVAL 執行中] $c → $(C v1 $c | head -1)"; done | code
sleep 2
log "同樣的迴圈寫成 function（FUNCTION LOAD，library lab、function spin），FCALL spin 0 1500，0.8 秒後："
$DC exec -d -T tool valkey-cli -h v1 FCALL spin 0 1500
sleep 0.8
{ echo "[FCALL 執行中] PING → $(C v1 PING)"; echo "[FCALL 執行中] FUNCTION STATS（--no-raw；duration_ms 換成 N）："; CN v1 FUNCTION STATS | sed -E 's/\(integer\) [0-9]+$/(integer) N/'; echo "[FCALL 執行中] CLIENT LIST → $(C v1 CLIENT LIST | head -1)"; } | code
sleep 2
log "結束後 FUNCTION STATS 的 running_script：$(CN v1 FUNCTION STATS | sed -n '1,2p' | tr -s ' ' | tr '\n' ' ')"
log "這段 v1 log 新增 $(($(loglines v1)-L0)) 行；含 Slow script detected 的 $(logdelta v1 $L0 | grep -c 'Slow script detected') 行："
logdelta v1 $L0 | grep 'Slow script detected' | mask | sed -E 's/after [0-9]+ milliseconds/after N milliseconds/; s/Script name is: [0-9a-f]{40}/Script name is: <sha1>/' | code
C v1 CONFIG SET busy-reply-threshold 5000 >/dev/null

# ---------- D3 ----------
section "D3 valkey-cli --latency（tool → v2）：平時與 DEBUG SLEEP 0.5 時"
log "非 tty 時 --latency 取樣 1 秒後印一行（min max avg samples）。先量一次平時；再開始量、0.2 秒後從另一條連線送 DEBUG SLEEP 0.5（v2 有 enable-debug-command yes）："
{ echo "平時：$(C v2 --latency)"
  ( sleep 0.2; C v2 DEBUG SLEEP 0.5 >/dev/null ) & BG=$!
  echo "DEBUG SLEEP 0.5 期間：$(C v2 --latency)"; wait $BG
  echo "結束後再量一次：$(C v2 --latency)"; } | code
D3MAX=$( ( sleep 0.2; C v2 DEBUG SLEEP 0.5 >/dev/null ) & C v2 --latency | awk '{print $2}'; wait)
log "再做一次同樣的量測，max 是否 ≥ 300 毫秒：$( [ "${D3MAX:-0}" -ge 300 ] && echo yes || echo no)"
log "--latency-history -i 1（timeout 3 秒結束），中間送 DEBUG SLEEP 0.5："
{ ( sleep 1.2; C v2 DEBUG SLEEP 0.5 >/dev/null ) & BG=$!
  $DC exec -T tool timeout 3 valkey-cli -h v2 --latency-history -i 1 > "$TMPD/lh" 2>&1; echo "timeout 結束碼 $?"; wait $BG
  echo "每個區間的最後一次累計（min max avg samples）與區間行："; tr '\r' '\n' < "$TMPD/lh" | grep -v '^$' | grep -B1 'seconds range'; } | code

# ---------- D4 ----------
section "D4 latency monitor（v2）：門檻 0 時的 LATENCY DOCTOR；門檻 1 後的 LATENCY LATEST／HISTORY／DOCTOR"
log "latency-monitor-threshold 預設值與 LATENCY LATEST 的筆數（還沒有事件）：$(C v2 CONFIG GET latency-monitor-threshold | tr '\n' ' ')；$(C v2 LATENCY LATEST | grep -c .) 行"
log "LATENCY DOCTOR（門檻 0、沒有事件）："
C v2 LATENCY DOCTOR | code
log "CONFIG SET latency-monitor-threshold 1，DEBUG SLEEP 0.2、0.3 各一次，BGSAVE 一次："
C v2 CONFIG SET latency-monitor-threshold 1 >/dev/null
C v2 DEBUG SLEEP 0.2 >/dev/null; C v2 DEBUG SLEEP 0.3 >/dev/null; C v2 BGSAVE >/dev/null; sleep 1
log "LATENCY LATEST（--no-raw；時間戳換成 <ts>）："
CN v2 LATENCY LATEST | sed -E 's/\(integer\) 1[0-9]{9}/(integer) <ts>/' | code
log "LATENCY HISTORY command（--no-raw）："
CN v2 LATENCY HISTORY command | sed -E 's/\(integer\) 1[0-9]{9}/(integer) <ts>/' | code
log "LATENCY DOCTOR（有事件）："
C v2 LATENCY DOCTOR | code
log "LATENCY RESET 的回應：$(C v2 LATENCY RESET)；之後 LATENCY LATEST $(C v2 LATENCY LATEST | grep -c .) 行"
C v2 CONFIG SET latency-monitor-threshold 0 >/dev/null

# ---------- D5 ----------
section "D5 BGSAVE（v1）：進行中與結束後的 INFO persistence；資料目錄不可寫時"
$DC exec -T tool sh -c "seq 1 2000 | awk '{print \"SET key:\"\$1\" \"\$1}' | valkey-cli -h v1 --pipe" | tail -1 | code
log "rdb-key-save-delay 改 1000（每個 key 延遲 1000 微秒，讓 BGSAVE 約 2 秒；不佔 CPU）；BGSAVE 後 1 秒查一次、結束後再查："
C v1 CONFIG SET rdb-key-save-delay 1000 >/dev/null
L0=$(loglines v1)
F='rdb_bgsave_in_progress|rdb_last_bgsave_status|rdb_current_bgsave_time_sec|current_fork_perc|current_save_keys_total|current_cow_size|rdb_last_cow_size'
{ echo "BGSAVE → $(C v1 BGSAVE)"; sleep 1; echo "[進行中] $(info v1 persistence "$F" | sed -E 's/^(current_cow_size|rdb_last_cow_size|rdb_current_bgsave_time_sec):[0-9]+/\1:N/' | tr '\n' ' ')"
  echo "[進行中] current_fork_perc > 0：$(info v1 persistence current_fork_perc | awk -F: '{print ($2>0)?"yes":"no"}')；current_cow_size > 0：$(info v1 persistence current_cow_size | awk -F: '{print ($2>0)?"yes":"no"}')"
  for i in $(seq 1 20); do [ "$(info v1 persistence rdb_bgsave_in_progress)" = rdb_bgsave_in_progress:0 ] && break; sleep 0.5; done
  echo "[結束後] $(info v1 persistence "$F" | sed -E 's/^(rdb_last_cow_size):[0-9]+/\1:N/' | tr '\n' ' ')"
  echo "INFO stats：$(info v1 stats 'total_forks' | tr '\n' ' ')；latest_fork_usec > 0：$(info v1 stats latest_fork_usec | awk -F: '{print ($2>0)?"yes":"no"}')"; } | code
log "這次 BGSAVE 的 log（loglevel notice）："
logdelta v1 $L0 | mask | sed -E 's/current [0-9]+ MB, peak [0-9]+ MB, average [0-9]+ MB/current N MB, peak N MB, average N MB/' | code
log "loglevel 改 verbose 再做一次（rdb-key-save-delay 1000）：新增的行裡含 Fork CoW 的行數與內容"
C v1 CONFIG SET loglevel verbose >/dev/null
L0=$(loglines v1); C v1 BGSAVE >/dev/null
for i in $(seq 1 20); do sleep 0.5; [ "$(info v1 persistence rdb_bgsave_in_progress)" = rdb_bgsave_in_progress:0 ] && break; done
log "含 Fork CoW 的 $(logdelta v1 $L0 | grep -c 'Fork CoW') 行；其中含 Fork CoW for RDB: current 的 $(logdelta v1 $L0 | grep -c 'Fork CoW for RDB: current') 行"
logdelta v1 $L0 | grep 'Fork CoW' | mask | sed -E 's/[0-9]+ MB/N MB/g; s/[0-9]+% /N% /' | code
C v1 CONFIG SET loglevel notice rdb-key-save-delay 0 >/dev/null
log "資料目錄不可寫：v1 容器內以 root 把 /data 改成 500（原本 $($DC exec -T v1 stat -c %a /data)），BGSAVE、SET、INFO persistence："
MODE=$($DC exec -T v1 stat -c %a /data)
$DC exec -T v1 chmod 500 /data
L0=$(loglines v1)
{ echo "BGSAVE → $(C v1 BGSAVE)"; sleep 1; echo "$(info v1 persistence 'rdb_last_bgsave_status|rdb_bgsave_in_progress' | tr '\n' ' ')"
  echo "SET d5 1 → $(C v1 SET d5 1)"; echo "GET key:1 → $(C v1 GET key:1)"; } | code
log "這段 v1 log："
logdelta v1 $L0 | mask | code
$DC exec -T v1 chmod "$MODE" /data
L0=$(loglines v1)
{ echo "恢復 /data 權限後 BGSAVE → $(C v1 BGSAVE)"; sleep 1; echo "$(info v1 persistence 'rdb_last_bgsave_status' )"; echo "SET d5 1 → $(C v1 SET d5 1)"; } | code

# ---------- D6 ----------
section "D6 client-output-buffer-limit（v1）：不讀資料的訂閱者"
log "client-output-buffer-limit 改成 pubsub 256kb 128kb 60；tool 容器開一個訂閱者（CLIENT SETNAME labsub、SUBSCRIBE labch，輸出接到不讀的 sleep），每次 PUBLISH 2 筆 10000 bytes，之後看 CLIENT LIST 裡 labsub 的 omem、tot-mem："
C v1 CONFIG SET client-output-buffer-limit "pubsub 256kb 128kb 60" >/dev/null
$DC exec -d -T tool sh -c "(printf 'CLIENT SETNAME labsub\nSUBSCRIBE labch\n'; sleep 20) | valkey-cli -h v1 | sleep 20"
for i in $(seq 1 20); do C v1 CLIENT LIST TYPE pubsub | grep -q 'name=labsub ' && break; sleep 0.5; done
L0=$(loglines v1)
M10K=$(head -c 10000 /dev/zero | tr '\0' m)
{ for b in $(seq 1 60); do
    C v1 -r 2 PUBLISH labch "$M10K" >/dev/null
    l=$(C v1 CLIENT LIST TYPE pubsub | grep 'name=labsub' | grep -oE 'flags=[^ ]+ |obl=[0-9]+ |oll=[0-9]+ |omem=[0-9]+ |tot-mem=[0-9]+ ' | tr -d '\n')
    if [ -z "$l" ]; then echo "第 $b 次之後：CLIENT LIST 裡沒有 labsub"; break; fi
    case "$l" in *"omem=0 "*) ;; *) echo "第 $b 次之後：$l";; esac
  done; } | code
log "INFO stats 的 client_output_buffer_limit_disconnections：$(info v1 stats client_output_buffer_limit_disconnections | cut -d: -f2)"
log "這段 v1 log 新增 $(($(loglines v1)-L0)) 行；含 for overcoming of output buffer limits 的 $(logdelta v1 $L0 | grep -c 'for overcoming of output buffer limits') 行（含 *redacted* 的 $(logdelta v1 $L0 | grep 'for overcoming of output buffer limits' | grep -c 'redacted')）："
logdelta v1 $L0 | grep 'for overcoming of output buffer limits' | mask | sed -E 's/(age|idle|fd|omem|tot-mem|tot-net-out|tot-net-in|oll|rbp)=[0-9]+/\1=N/g; s/:[0-9]+ laddr/:<port> laddr/' | code
log "同樣的情境，hide-user-data-from-log 改成 no 再做一次，這段 log 那一行的 name 與 user："
C v1 CONFIG SET hide-user-data-from-log no >/dev/null
$DC exec -d -T tool sh -c "(printf 'CLIENT SETNAME labsub2\nSUBSCRIBE labch\n'; sleep 20) | valkey-cli -h v1 | sleep 20"
for i in $(seq 1 20); do C v1 CLIENT LIST TYPE pubsub | grep -q 'name=labsub2' && break; sleep 0.5; done
L0=$(loglines v1)
for b in $(seq 1 60); do C v1 -r 2 PUBLISH labch "$M10K" >/dev/null; C v1 CLIENT LIST TYPE pubsub | grep -q 'name=labsub2' || break; done
logdelta v1 $L0 | grep 'for overcoming of output buffer limits' | grep -oE 'name=[^ ]+|user=[^ ]+|flags=[^ ]+|scheduled to be closed ASAP|closed for overcoming' | tr '\n' ' ' | code
C v1 CONFIG SET hide-user-data-from-log yes client-output-buffer-limit "pubsub 33554432 8388608 60" >/dev/null

# ---------- D7 ----------
section "D7 maxclients（v1）：額滿時的新連線"
log "一條連線送 CONFIG SET maxclients 1，2 秒後在同一條連線送 INFO stats 與改回 10000；中間 1 秒時另開連線送 PING："
R0=$(info v1 stats rejected_connections | cut -d: -f2)
{ (printf 'CONFIG SET maxclients 1\n'; sleep 2; printf 'INFO stats\nINFO clients\nCONFIG SET maxclients 10000\n') | $DC exec -T tool valkey-cli -h v1 2>&1 | tr -d '\r' | grep -E '^(OK|rejected_connections|connected_clients|maxclients):?' > "$TMPD/d7" & BG=$!
  sleep 1; echo "新連線 PING → $(C v1 PING)"; wait $BG; echo "既有連線的回應（之前 rejected_connections:$R0）："; cat "$TMPD/d7"; } | code
log "改回後 PING → $(C v1 PING)；CONFIG GET maxclients → $(C v1 CONFIG GET maxclients | tail -1)"
log "CLIENT LIST 一行的欄位名（tool 這條連線自己的那一行）：$(C v1 CLIENT INFO | tr ' ' '\n' | cut -d= -f1 | tr '\n' ' ')"

# ---------- D8 ----------
section "D8 maxmemory-policy volatile-lru 而沒有 key 有 TTL（v1）；replica-ignore-maxmemory（v2）"
{ echo "INFO keyspace：$(C v1 INFO keyspace | tr -d '\r' | grep '^db0')"
  echo "TTL key:1 → $(C v1 TTL key:1)；TTL nosuchkey → $(C v1 TTL nosuchkey)"
  echo "SCAN 0 COUNT 20 的第一批 key 數：$(C v1 SCAN 0 COUNT 20 | tail -n +2 | grep -c .)"
  U=$(info v1 memory used_memory | cut -d: -f2); M=$((U / 2))
  echo "maxmemory 設成 used_memory 的一半、policy volatile-lru：$(C v1 CONFIG SET maxmemory $M maxmemory-policy volatile-lru)"
  echo "SET d8 1 → $(C v1 SET d8 1)"
  echo "GET key:1 → $(C v1 GET key:1)"
  echo "INFO stats：$(info v1 stats 'evicted_keys' | tr '\n' ' ')；INFO keyspace：$(C v1 INFO keyspace | tr -d '\r' | grep '^db0')"
  echo "還原 maxmemory 0、noeviction：$(C v1 CONFIG SET maxmemory 0 maxmemory-policy noeviction)；SET d8 1 → $(C v1 SET d8 1)"
  echo "SET ttlkey 1 EX 600 之後 INFO keyspace：$(C v1 SET ttlkey 1 EX 600 >/dev/null; C v1 INFO keyspace | tr -d '\r' | grep '^db0')"; } | code
log "v2（replica，replica-ignore-maxmemory $(C v2 CONFIG GET replica-ignore-maxmemory | tail -1)）：maxmemory 1mb、allkeys-lru，之後在 v1 寫 10 個 key："
{ echo "v2 CONFIG SET → $(C v2 CONFIG SET maxmemory 1mb maxmemory-policy allkeys-lru)"
  C v1 MSET r1 1 r2 2 r3 3 r4 4 r5 5 r6 6 r7 7 r8 8 r9 9 r10 10 >/dev/null; sleep 1
  echo "DBSIZE：v1 $(C v1 DBSIZE)、v2 $(C v2 DBSIZE)；v2 used_memory > maxmemory：$( [ "$(info v2 memory used_memory | cut -d: -f2)" -gt 1048576 ] && echo yes || echo no)；v2 $(info v2 stats evicted_keys)"
  echo "v2 SET x 1 → $(C v2 SET x 1)"
  echo "v2 改 replica-ignore-maxmemory no 後 1 秒：$(C v2 CONFIG SET replica-ignore-maxmemory no >/dev/null; C v1 SET r11 11 >/dev/null; sleep 1; echo "DBSIZE v1 $(C v1 DBSIZE)、v2 $(C v2 DBSIZE)；v2 $(info v2 stats evicted_keys)")"; } | code
C v2 CONFIG SET replica-ignore-maxmemory yes maxmemory 0 maxmemory-policy noeviction >/dev/null
log "（v2 之後做一次 full resync 讓資料回到和 v1 一致：REPLICAOF NO ONE 後再 REPLICAOF v1 6379）"
C v2 REPLICAOF NO ONE >/dev/null; C v2 REPLICAOF v1 6379 >/dev/null
for i in $(seq 1 30); do [ "$(info v2 replication master_link_status)" = "master_link_status:up" ] && break; sleep 1; done
log "v2 $(info v2 replication master_link_status)；DBSIZE v1 $(C v1 DBSIZE)、v2 $(C v2 DBSIZE)"

# ---------- D9 ----------
section "D9 valkey-cli --hotkeys／--bigkeys／--memkeys（tool → v1）與伺服器端的 commandstats"
for i in $(seq 1 10); do echo "RPUSH list:$i $(seq -s ' ' 1 $((i*20)))"; echo "HSET hash:$i $(seq -s ' ' 1 $((i*20)))"; echo "SADD set:$i $(seq -s ' ' 1 $((i*10)))"; done | $DC exec -T tool valkey-cli -h v1 >/dev/null
C v1 SET big:str "$(head -c 5000 /dev/zero | tr '\0' s)" >/dev/null
log "資料：$(C v1 INFO keyspace | tr -d '\r' | grep '^db0')（字串 key:1～key:2000 等、list／hash／set 各 10 個、big:str 5000 bytes）"
CS() { C v1 INFO commandstats | tr -d '\r' | grep -E '^cmdstat_(scan|type|strlen|llen|hlen|scard|zcard|xlen|memory\|usage|object\|freq|dbsize|info|config\|get):' | sed -E 's/,usec=.*$//'; }
log "--hotkeys（maxmemory-policy noeviction）："
C v1 CONFIG RESETSTAT >/dev/null
{ $DC exec -T tool valkey-cli -h v1 --hotkeys 2>&1; echo "結束碼 $?"; } | code
log "這次的 commandstats（CONFIG RESETSTAT 之後；calls 以外的欄位略去）："
CS | code
C v1 CONFIG SET maxmemory-policy allkeys-lfu >/dev/null
for i in $(seq 1 3); do C v1 -r 50 GET key:7 >/dev/null; done; C v1 -r 20 GET key:8 >/dev/null
log "maxmemory-policy 改 allkeys-lfu，GET key:7 150 次、key:8 20 次之後 --hotkeys（Sampled 那幾行與 summary）："
C v1 CONFIG RESETSTAT >/dev/null
{ $DC exec -T tool valkey-cli -h v1 --hotkeys 2>&1 | grep -v -E '^\[[0-9.]+%\] Hot key' | tail -n 25; } | code
log "--hotkeys 輸出裡 hot key 那幾行（前 3 行，tab 換成 <TAB>）："
$DC exec -T tool valkey-cli -h v1 --hotkeys 2>&1 | grep 'hot key found with counter' | head -3 | sed 's/\t/<TAB>/g' | code
CS | code
C v1 CONFIG SET maxmemory-policy noeviction >/dev/null
log "--bigkeys 的 summary（-------- summary ------- 之後）與 commandstats："
C v1 CONFIG RESETSTAT >/dev/null
{ $DC exec -T tool valkey-cli -h v1 --bigkeys 2>&1 | sed -n '/[Ss]ummary/,$p'; echo "結束碼 ${PIPESTATUS[0]}"; } | code
CS | code
log "--memkeys 的 summary 與 commandstats："
C v1 CONFIG RESETSTAT >/dev/null
{ $DC exec -T tool valkey-cli -h v1 --memkeys 2>&1 | sed -n '/[Ss]ummary/,$p'; } | code
CS | code
log "-i 0.1 的 --bigkeys：耗時 $( s=$(date +%s%N); $DC exec -T tool valkey-cli -h v1 --bigkeys -i 0.1 >/dev/null 2>&1; echo $(( ($(date +%s%N)-s)/1000000 )) ) 毫秒（不加 -i 的約 $( s=$(date +%s%N); $DC exec -T tool valkey-cli -h v1 --bigkeys >/dev/null 2>&1; echo $(( ($(date +%s%N)-s)/1000000 )) ) 毫秒；host 時鐘，只當參考）"

# ---------- D10 ----------
section "D10 MEMORY DOCTOR（v1）、valkey-server --check-system（tool 容器）、啟動時的 WARNING"
log "v1 used_memory：$(info v1 memory 'used_memory_human')；MEMORY DOCTOR："
C v1 MEMORY DOCTOR | code
log "tool 容器裡 valkey-server --check-system："
{ $DC exec -T tool valkey-server --check-system 2>&1; echo "結束碼 $?"; } | code
log "v1 的 log 裡含 WARNING（大寫）的行數：$($DC logs --no-log-prefix v1 2>&1 | grep -c 'WARNING')；含 overcommit 的 $($DC logs --no-log-prefix v1 2>&1 | grep -ci overcommit) 行、含 transparent 的 $($DC logs --no-log-prefix v1 2>&1 | grep -ci transparent) 行。含 WARNING 的行："
$DC logs --no-log-prefix v1 2>&1 | grep 'WARNING' | mask | code
log "v1 log 的前 12 行："
$DC logs --no-log-prefix v1 2>&1 | head -12 | mask | code

# ---------- D11 ----------
section "D11 replica 的 primary 停掉（v2 的 INFO replication、ROLE、log）；Sentinel 的欄位與 failover 事件"
log "s1 的 INFO sentinel（還沒有動 v1；位址換成 <addr>）："
S INFO sentinel | tr -d '\r' | grep -E '^sentinel_|^master0' | sed -E 's/address=[^,]+/address=<addr>/' | code
log "SENTINEL MASTER mymaster 的欄位名與 flags、num-slaves、quorum："
{ S SENTINEL MASTER mymaster | tr -d '\r' | paste - - | cut -f1 | tr '\n' ' '; echo
  S SENTINEL MASTER mymaster | tr -d '\r' | paste - - | grep -E '^(flags|num-slaves|num-other-sentinels|quorum|down-after-milliseconds|failover-timeout|role-reported)	'; } | code
log "SENTINEL DEBUG（沒有參數時列出目前的週期與門檻，毫秒）中的 PING-PERIOD、TILT-TRIGGER、TILT-PERIOD："
S SENTINEL DEBUG | tr -d '\r' | paste - - | grep -E '^(PING-PERIOD|TILT-TRIGGER|TILT-PERIOD)	' | code
log "s1 從啟動到現在的 log 裡含 +tilt #tilt mode entered 的 $($DC logs --no-log-prefix s1 2>&1 | grep -c '+tilt #tilt mode entered') 行、含 -tilt #tilt mode exited 的 $($DC logs --no-log-prefix s1 2>&1 | grep -c -- '-tilt #tilt mode exited') 行（次數隨執行變動）；兩種行的樣子："
$DC logs --no-log-prefix s1 2>&1 | grep -E '[+-]tilt #tilt' | mask | sort -u -k3 | code
log "（一）docker compose stop v1，約 2 秒後 v2 的 INFO replication 與 ROLE："
LV=$(loglines v2); LS=$(loglines s1)
$DC stop v1 >/dev/null 2>&1
sleep 2
{ info v2 replication 'role|master_host|master_link_status|master_link_down_since_seconds|master_sync_in_progress|slave_read_only'
  echo "ROLE → $(C v2 ROLE | tr '\n' ' ')"; } | code
sleep 4
log "停掉約 6 秒後 v2 的 $(info v2 replication 'master_link_status|master_link_down_since_seconds' | tr '\n' ' ')；s1 的 flags：$(S SENTINEL MASTER mymaster | tr -d '\r' | grep -A1 -x flags | tail -1)"
log "這段 s1 log 含 Failed to resolve hostname 'v1' 的 $(logdelta s1 $LS | grep -c "Failed to resolve hostname 'v1'") 行、含 +sdown 的 $(logdelta s1 $LS | grep -c '+sdown') 行"
log "這段 v2 log（Connecting to PRIMARY、sync started、Error condition 的重試行略去，下面另計）："
logdelta v2 $LV | mask | grep -v -E 'Connecting to PRIMARY|PRIMARY <-> REPLICA sync started|Error condition on socket for SYNC' | sort -u -k3 | code
log "略去的行數：Connecting to PRIMARY $(logdelta v2 $LV | grep -c 'Connecting to PRIMARY')、Unable to connect to PRIMARY $(logdelta v2 $LV | grep -c 'Unable to connect to PRIMARY')（只列不重複的行）"
$DC start v1 >/dev/null 2>&1
for i in $(seq 1 30); do [ "$(info v2 replication master_link_status)" = "master_link_status:up" ] && break; sleep 1; done
log "docker compose start v1 之後：v2 $(info v2 replication master_link_status)；v2 這段 log 裡含 Partial resynchronization 或 Full resync 的行："
logdelta v2 $LV | grep -i -E 'partial resynchronization|full resync|PSYNC' | mask | sed -E 's/[0-9a-f]{40}(:[0-9]+)?/<replid>\1/g; s/:[0-9]+\./:<offset>./' | code
log "（二）failover：SENTINEL DEBUG tilt-period 1000（這台機器的容器時鐘會倒退，s1 一直進 TILT，預設 30000 毫秒的 TILT 期間 failover 做不了），再 docker compose pause v1（行程停住，名稱仍解析得到）："
log "SENTINEL DEBUG tilt-period 1000 → $(S SENTINEL DEBUG tilt-period 1000)"
LS=$(loglines s1); LV=$(loglines v2)
$DC pause v1 >/dev/null 2>&1
TS=$(date +%s)
for i in $(seq 1 40); do logdelta s1 $LS | grep -q '+switch-master' && break; sleep 1; done
log "+switch-master 出現：$(logdelta s1 $LS | grep -c '+switch-master') 行（pause 後約 $(( $(date +%s) - TS )) 秒，host 時鐘；只當參考）"
sleep 1
log "之後 v2：$(info v2 replication 'role' )；ROLE 第一行 $(C v2 ROLE | head -1)；s1 的 INFO sentinel：$(S INFO sentinel | tr -d '\r' | grep -E '^master0' | sed -E 's/address=[^,]+/address=<addr>/')"
log "s1 這段 log 的事件名（+tilt／-tilt 以外，依出現順序；位址與 id 略去）："
logdelta s1 $LS | grep -oE ' [#*] [-+][a-z-]+' | grep -v -E 'tilt' | awk '{print $2}' | awk '!seen[$0]++' | tr '\n' ' ' | code
log "s1 這段 log 的 +sdown、+odown、+switch-master 行（位址換成 <addr>）："
logdelta s1 $LS | grep -E '\+(sdown|odown|switch-master) ' | mask | sed -E 's/(\+switch-master mymaster) [^ ]+ [0-9]+ [^ ]+ [0-9]+/\1 <old addr> <new addr>/' | code
log "v2 這段 log 含 PRIMARY MODE enabled 的行："
logdelta v2 $LV | grep 'PRIMARY MODE enabled' | mask | sed -E 's/:[0-9]+ laddr/:<port> laddr/; s/fd=[0-9]+/fd=N/' | code
$DC unpause v1 >/dev/null 2>&1
for i in $(seq 1 40); do logdelta s1 $LS | grep -q '+convert-to-slave' && break; sleep 1; done
for i in $(seq 1 20); do [ "$(C v1 ROLE | head -1)" = slave ] && break; sleep 1; done
log "（二）這段 s1 log 含 +tilt #tilt mode entered 的 $(logdelta s1 $LS | grep -c '+tilt #tilt mode entered') 行、-tilt #tilt mode exited 的 $(logdelta s1 $LS | grep -c -- '-tilt #tilt mode exited') 行（次數隨執行變動）；-tilt 行的樣子："
logdelta s1 $LS | grep -- '-tilt #tilt mode exited' | mask | sort -u -k3 | code
log "unpause v1 之後：s1 log 含 +convert-to-slave 的 $(logdelta s1 $LS | grep -c '+convert-to-slave') 行；v1 的 ROLE 第一行 $(C v1 ROLE | head -1)"

log ""
log "# done $(date '+%F %T')（整輪 $(( $(date +%s) - T0 )) 秒）"
