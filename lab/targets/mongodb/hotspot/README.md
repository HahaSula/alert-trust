# MongoDB：很多寫入打在同一份文件時看得到什麼

回答一個問題：在 MongoDB 8.0.34 上，幾條連線同時更新同一份文件時，`serverStatus().metrics.operation.writeConflicts` 與 `serverStatus().wiredTiger.transaction["update conflicts"]` 會不會動、兩者是否一致；用戶端看到什麼（不用與用 transaction）；`mongodb_exporter` 0.54.0 把這兩個計數輸出成什麼名稱。假設在 `catalog/refs.d/mongodb-hotspot.yaml`（`exp-mongodb-hotspot`）。

## 怎麼跑

```bash
./run.sh      # 全部情境（H0–H2），約 1 分鐘，輸出 results/run-YYYYMMDD.md
```

compose project 是 `at-mghotspot`，不開任何 host port，不起 Prometheus，結束時 `docker compose down -v`。寫入的連線在 `cli` 容器裡跑（每條一個 mongosh 行程，`w.js`），4 條用同一個起跑時間（先 sleep 到那個時間），寫入期間不讀計數。`/metrics` 從 m1 容器用 bash 的 `/dev/tcp` 讀（exporter 映像沒有 shell）。

| 服務 | 映像 | 用途 |
|---|---|---|
| m1 | mongo:8.0.34 | 單節點 replica set `rs0`，`--wiredTigerCacheSizeGB 0.25`，沒有開認證；mem_limit 512m |
| cli | mongo:8.0.34 | 只當 client 跑 mongosh；mem_limit 512m |
| exporter | percona/mongodb_exporter:0.54.0 | `--collector.diagnosticdata`；只在 H2 啟動 |

資料：`app.hot` 6 份文件（`_id` 1、2、100～103，`n` 都是 0）。

## 情境

| 代號 | 做什麼 |
|---|---|
| H0 | 兩個欄位在不在、初值；`wiredTiger.transaction` 裡含 conflict 的 key |
| H1 | 4 條連線 × 500 次 `updateOne({_id}, {$inc: {n: 1}})`：同一份文件（不用 transaction／每次一個 transaction、出錯不重試）、各自的文件（對照，兩種各一輪）；前後讀兩個計數 |
| H1 | 一個 transaction 改了 `_id 2` 不提交 3 秒，另一個 transaction 與一個一般更新改同一份文件 |
| H2 | exporter 的 `/metrics` 裡 `writeConflicts`、`update_conflicts` 相關的 metric |

## 結果（2026-12-05）

`results/run-20261205.md`。實際版本 8.0.34，mongosh 2.14.0。

- 兩個欄位都在，初值 0；`wiredTiger.transaction` 裡含 conflict 的 key 只有 `update conflicts`（H0）。
- 同一份文件、不用 transaction：4 條都 500 次成功、沒有錯誤；兩個計數都增加，增加量相等。衝突在伺服器內部重試掉，用戶端看不到（H1）。
- 同一份文件、每次一個 transaction：部分更新回 `WriteConflict`，全部帶 `TransientTransactionError` 標籤；錯誤總數等於 `writeConflicts` 的增加量，`update conflicts` 也相等（H1）。
- 各自的文件（對照）：兩輪都 +0、沒有錯誤（H1）。
- transaction 還沒提交時，另一個 transaction 改同一份文件立刻回 error 112 `WriteConflict`；一般更新沒有錯誤，等了超過 100 毫秒後成功，期間 `writeConflicts` 增加不只 1（H1）。
- exporter（`--collector.diagnosticdata`）：`mongodb_ss_metrics_operation_writeConflicts` 與 `mongodb_ss_wt_txn_update_conflicts`；另有 `historyStorageStats`、oplog、config 庫各 collection 的 `update_conflicts`，含 `update_conflicts` 的非 `#` 行共 8 行（H2）。

## 限制

- 單一 replica set member、4 條連線、每條 500 次；衝突的實際次數隨執行變動，只寫有沒有動、是否相等。
- 這幾輪裡兩個計數的增加量都相等；cache 壓力造成的 WriteConflict（不經過 WiredTiger 的衝突判定）沒有做，兩者會不會分開沒有看到。
- write ticket 的 `queueLength`／`available`、重試期間的退避時間、每第 1000 次衝突的 log 行沒有看。
- 用戶端重做整個 transaction、`maxTimeMS` 在重試迴圈裡是否被理會沒有試。
- exporter 只試 `--collector.diagnosticdata` 這一組旗標，讀一次 `/metrics`；sharded cluster 不做。
