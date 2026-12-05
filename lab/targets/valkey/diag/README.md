# Valkey：告警響了之後的診斷方法

回答一個問題：告警響了之後，在 Valkey 9.1.3 上查不查得出成因（慢指令與大請求、腳本占住主執行緒、延遲事件、BGSAVE 失敗、client 因輸出緩衝被斷線、連線額滿、volatile 政策下寫入被拒、複寫斷線與 Sentinel 換主），相關參數的預設值，以及 `valkey-cli` 的特殊模式（`--latency`、`--hotkeys`、`--bigkeys`、`--memkeys`）在伺服器端下了什麼指令。使用頁：[Valkey](../../../../docs/usage/valkey.md)。

## 怎麼跑

```bash
./run.sh      # 全部情境（D0–D11），約 2 分鐘，輸出 results/run-YYYYMMDD.md
```

compose project 是 `at-vkdiag`，不開任何 host port，不起 exporter 與 Prometheus，結束時 `docker compose down -v`。`run.sh` 自己等到 v2 的 `master_link_status:up`、s1 看到 1 個 replica 才開始。所有指令都從 tool 容器用 `valkey-cli` 送。

| 服務 | 映像 | 用途 |
|---|---|---|
| v1 | valkey/valkey:9.1.3-alpine | 官方映像的預設指令（沒有設定檔）；D0 在這台查預設值，之後的情境用 `CONFIG SET` 改、做完改回 |
| v2 | valkey/valkey:9.1.3-alpine | v1 的 replica，另加 `--enable-debug-command yes`（D3、D4 用 `DEBUG SLEEP` 做長指令） |
| s1 | valkey/valkey:9.1.3-alpine | `valkey-sentinel`，monitor v1（名稱 mymaster、quorum 1、down-after-milliseconds 3000、failover-timeout 10000） |
| tool | valkey/valkey:9.1.3-alpine | 只當 client：`valkey-cli` 的各模式、`valkey-server --check-system` |

每個容器 `mem_limit: 128m`；資料只有約 2000 個小字串與各 10 個 list、hash、set。

## 情境

| 代號 | 做什麼 |
|---|---|
| D0 | v1 的預設值：commandlog 的門檻與長度、`latency-monitor-threshold`、`hide-user-data-from-log`、`replica-ignore-maxmemory`、`busy-reply-threshold`、`maxmemory-policy`、`loglevel`、`enable-debug-command` 等；沒有開 `enable-debug-command` 時 `DEBUG` 的錯誤 |
| D1 | `COMMANDLOG GET` 的三種清單、每筆 6 個欄位、41 個參數與 200 bytes 參數的截斷格式；`SLOWLOG` |
| D2 | `busy-reply-threshold` 300 下約 1500 毫秒的 EVAL 與 FCALL（Lua 迴圈）：`PING`、`FUNCTION STATS`、`CLIENT LIST` 的回應；log |
| D3 | `valkey-cli --latency`、`--latency-history`：平時與 `DEBUG SLEEP 0.5` 時的 max |
| D4 | `LATENCY DOCTOR`（門檻 0、沒有事件）；門檻 1 後的 `LATENCY LATEST`、`LATENCY HISTORY`、`LATENCY DOCTOR` |
| D5 | `rdb-key-save-delay` 讓 BGSAVE 約 2 秒：進行中與結束後的 `INFO persistence`、log（notice 與 verbose）；`/data` 不可寫時的失敗、MISCONF |
| D6 | pubsub 的 `client-output-buffer-limit` 256kb：不讀資料的訂閱者的 omem、斷線的 log 行（`hide-user-data-from-log` yes／no） |
| D7 | `maxclients` 1：新連線的錯誤、`rejected_connections`；`CLIENT INFO` 的欄位（自己這條連線） |
| D8 | `volatile-lru` 而沒有 key 有 TTL 時寫入的錯誤、`INFO keyspace`、`TTL`；replica 的 `replica-ignore-maxmemory` yes／no |
| D9 | `--hotkeys`（noeviction 與 allkeys-lfu）、`--bigkeys`、`--memkeys` 的輸出與伺服器端 `INFO commandstats` 的次數 |
| D10 | `MEMORY DOCTOR`、`valkey-server --check-system`、v1 log 的 WARNING |
| D11 | 停掉 v1 後 v2 的 `INFO replication`、`ROLE`、log；Sentinel 的 `INFO sentinel`、`SENTINEL MASTER`、TILT；pause v1 後的 failover 事件 |

## 結果（2026-12-05）

`results/run-20261205.md`，整輪 134 秒。

- 預設：commandlog 三種的門檻 10000 微秒／1048576／1048576、長度都是 128；`latency-monitor-threshold` 0、`hide-user-data-from-log` yes、`replica-ignore-maxmemory` yes、`busy-reply-threshold` 5000、`enable-debug-command` no（D0）。
- COMMANDLOG 每筆 6 段（id、時間戳、值、指令與參數、ip:port、client 名稱）；超過 32 個參數時第 32 個變成 `... (N more arguments)`，超過 128 bytes 的參數接 `... (N more bytes)`；`SLOWLOG` 仍可用（D1）。
- 超過 busy-reply-threshold 的 EVAL 執行中，`PING`、`FUNCTION STATS`、`CLIENT LIST` 都收到 `BUSY`；FCALL 執行中 `FUNCTION STATS` 回 running_script（name、command、duration_ms），其他指令收到 `BUSY`（D2）。
- `DEBUG SLEEP 0.5` 期間 `--latency` 的 max 約 500 毫秒（D3）。門檻 1 後 `LATENCY LATEST` 一個事件 6 個值，事件名 command（D4）。
- `/data` 不可寫時 log 有 `Failed opening the temp RDB file`、`Background saving error`，寫入收到 MISCONF（D5）。
- 輸出緩衝斷線的 log 行是 `scheduled to be closed ASAP for overcoming of output buffer limits.`，name 與 user 寫成 `*redacted*`（D6）。
- 在這台機器上 Sentinel 一直進 TILT；把 tilt-period 改成 1000 後，pause v1 才看到 `+sdown`、`+odown`、`+switch-master`（D11）。

## 限制

- 只看官方映像 `valkey/valkey:9.1.3-alpine`；沒有設定檔、沒有 ACL 使用者、沒有 TLS、沒有 cluster 模式（`CLUSTER NODES` 等沒有試）。
- 長指令用 `DEBUG SLEEP`（v2）與 Lua 的 TIME 迴圈（v1，各約 1.5 秒）；沒有做 CPU、IO 或記憶體壓力。
- 沒有 AOF；`aof-write-*` 延遲事件、`Asynchronous AOF fsync is taking too long` 沒有試。fork 的延遲事件在這個資料量下沒有超過 1 毫秒。
- `MEMORY DOCTOR` 只在小資料量（低於 5MB）下試過，其他檢查沒有出現。
- 複本的輸出緩衝斷線、backlog 不足的全量同步沒有試；只做了 pubsub 的 client。
- 容器時鐘會倒退，Sentinel 啟動後就多次進 TILT；failover 是在 `SENTINEL DEBUG tilt-period 1000` 之後做的。`docker compose stop v1` 後名稱解析不到，Sentinel 沒有判 sdown。
- 不起 exporter，exporter 的行為不在這組實驗裡。
