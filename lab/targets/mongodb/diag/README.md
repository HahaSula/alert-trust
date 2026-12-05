# MongoDB：告警響了之後的診斷方法

回答一個問題：告警響了之後，在 MongoDB 8.0.34 上查不查得出成因（誰拿著鎖、誰在等、閒置交易、慢操作、write concern 等待、退位與選舉），相關參數的預設值，以及 pt-mongodb-query-digest 3.7.2 能不能讀 8.0.34 的 `system.profile`。使用頁：[MongoDB](../../../../docs/usage/mongodb.md)。

## 怎麼跑

```bash
./run.sh      # 全部情境（D0–D11），約 2 分鐘，輸出 results/run-YYYYMMDD.md
```

compose project 是 `at-mgdiag`，不開任何 host port，不起 exporter 與 Prometheus，結束時 `docker compose down -v`。`run.sh` 用 `rs.initiate` 組 replica set，自己等到 m1 成為 primary、兩台 secondary 就緒、`init.js` 的 5000 筆查得到才開始。JSON log 用 host 上的 `python3 logq.py` 解析。

| 服務 | 映像 | 用途 |
|---|---|---|
| m1 | mongo:8.0.34 | replica set member（priority 2，第一個 primary）；另加 `enableTestCommands=1`，D1 用 `sleep` 指令拿 global 寫鎖 |
| m2 | mongo:8.0.34 | replica set member；只加 `--replSet` 與 cache 大小，D0 在這台查預設值；D7 在這台查詢後重啟 |
| m3 | mongo:8.0.34 | replica set member；另加 `--wiredTigerEngineConfigString cache_size=200M`（D6） |
| tool | percona/percona-toolkit:3.7.2 | 只當 client 跑 `pt-mongodb-query-digest` |

三台都是 `--wiredTigerCacheSizeGB 0.25`、`mem_limit: 512m`，沒有開認證；資料只有一個 5000 筆的 collection（`init.js`）。

## 情境

| 代號 | 做什麼 |
|---|---|
| D0 | m2 的預設值：FTDC、`transactionLifetimeLimitSeconds`、query stats 的參數（getParameter）；profiler 的 level、slowms、sampleRate（`profile: -1`） |
| D1 | `sleep`（`lock: "w"`）拿 global 寫鎖、另一條連線 insert 等鎖：`lockInfo`、`$currentOp` 的 `locks`／`waitingForLock`／`lockStats`；等過鎖的 Slow query 行 |
| D2 | slow query log：預設 slowms 100 與 slowms 0 下的欄位；三種 write concern 的 insert |
| D3 | profiler level 1 的門檻、level 2 的文件欄位、`system.profile` 的 options 與大小 |
| D4 | 閒置交易在 `$currentOp` 的欄位；`transactionLifetimeLimitSeconds=5` 之後的中止、log 與錯誤碼 |
| D5 | `diagnostic.data` 的檔案、`getDiagnosticData` 的 key、清檔訊息的行數 |
| D6 | `getCmdLineOpts` 的 `parsed` 是否含 `configString`；實際的 cache 上限 |
| D7 | secondary 上的 `$indexStats`、`$collStats` 的 `queryExecStats`；重啟前後 |
| D8 | `$queryStats`：預設、`internalQueryStatsRateLimit=-1` 之後的 key 與 metrics |
| D9 | `replSetGetStatus` 的欄位、`serverStatus` 的 oplog 區段、oplog 的 `$collStats` |
| D10 | `pt-mongodb-query-digest`：不給 `--database`、`-d app`（有 5 筆 profile 文件）、`-d admin` |
| D11 | `getLog` 的行數上限；停掉 m2、m3 後的 write concern 等待、退位與選舉的 log |

## 結果（2026-12-05）

`results/run-20261205.md`，整輪 125 秒。

- 預設 FTDC 開、週期 1000 ms、目錄 250 MB；`transactionLifetimeLimitSeconds` 60；`internalQueryStatsRateLimit`、`internalQueryStatsSampleRate` 都是 0；profiler level 0、slowms 100（D0）。
- `lockInfo` 的 granted 有持有者的 `clientInfo`（desc、connectionId、client、opid），pending 列出等待者；`$currentOp` 的等待者 `waitingForLock` true，`lockStats.Global` 有 `timeAcquiringMicros`（D1）。
- log 的 key 是 `waitForWriteConcernDurationMillis`，profile 文件是 `waitForWriteConcernDuration`；預設 write concern 記成 `{"w":"majority","wtimeout":0,"provenance":"implicitDefault"}`（D2、D3）。
- `system.profile` 是 capped 1048576 bytes（D3）。閒置交易是 `desc: inactive transaction`、`active: false`；期限到後 log id 20707，commit 收到 NoSuchTransaction（D4）。
- `configString` 在 `parsed` 裡，cache 上限取 `cache_size=200M`（D6）。`$indexStats` 與 `collectionScans` 在重啟後歸零（D7）。`$queryStats` 預設成功但 0 筆，key 有 `cmdNs`（D8）。
- pt-mongodb-query-digest 結束碼 0，但每段停在 `# Docs Scanned`，沒有 Namespace（D10）。
- `getLog` global 最多 1023 筆，長行時約 1 MB 為限；退位與選舉的兩行都在 `getLog` 裡（D11）。

## 限制

- 只看官方映像 `mongo:8.0.34`；沒有開認證，`lockInfo`、`getLog` 等需要的權限沒有試。
- 沒有 sharding；沒有試 collection 或 database 層級的鎖。
- slowms 100 時等鎖約 6 秒的 insert 有沒有寫 Slow query 行，多次執行結果不一致，原因沒有查。
- FTDC 目錄遠低於上限，清檔沒有發生；`diagnostic.data` 的內容沒有解碼。
- cache 很小但資料更小，沒有 eviction，`storage.timeWaitingMicros` 沒有出現。
- oplog 大小用預設（依磁碟），數值沒有記；oplog 視窗變短沒有試。
- 沒有做任何 CPU／IO 壓力，資料只有千筆級。
