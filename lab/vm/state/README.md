# vmalert 的狀態寫回與重啟還原

**回答什麼**：`vmalert` 卡的訊號 `state-write`（`vmalert_remotewrite_errors_total`、`vmalert_remotewrite_dropped_rows_total` 增加，規則 `MetaNoRuleWrites`）、用法 `state-restore`（同時設 `-remoteWrite.url` 與 `-remoteRead.url`，啟動時從 `ALERTS_FOR_STATE` 還原 `for`），以及架構頁「還原失敗只寫 log，評估照常繼續；狀態用的 VictoriaMetrics 掛掉時 vmalert 重啟，`for` 從頭計時」這三件事在 v1.155.0 上實際會怎樣。`lab/vm/` 底下其他 lab 的 vmalert 都沒有設 `-remoteWrite.url`／`-remoteRead.url`。實驗參考：`exp-vm-state`（`catalog/refs.d/vm-state.yaml`）。

**結論**（VictoriaMetrics single、vmagent、vmalert v1.155.0，Alertmanager v0.27.0；`LabAlways` 的 `for: 2m`、group `interval` 15s；`scrape_interval` 15s；牆上時間，約 ±5 秒）：

| 情境 | 結果 |
|---|---|
| R0 起始狀態（三輪都一樣） | `ALERTS_FOR_STATE` 寫進 `vm-state`，值等於 `activeAt` 的 epoch 秒；`vmalert_remotewrite_errors_total` 是 0；沒有任何 `Meta…` pending／firing；`/metrics` 沒有名稱含 restore 的 metric |
| R1 `vm-state` 正常時重啟 vmalert-main | 啟動後約 18 秒 `LabAlways` 第一次出現就是 **firing**，`activeAt` 和重啟前相同；log：`restored to state at …`；Alertmanager 上沒有消失過、`startsAt` 沒變 |
| R2 停 `vm-state` 150 秒 | `errors_total`、`dropped_rows_total` 各 +18，停機後約 53 秒才第一次增加（先重試約 30 秒才丟）；`vmalert_iteration_total` +10、`LabAlways` 28／28 筆 firing（評估照常）；`MetaNoRuleWrites` 約 110 秒 pending、約 143 秒 firing，啟動後約 147 秒內沒有解除；停機那段沒有補寫（原始樣本空洞約 135 秒） |
| R3 `vm-state` 停著時重啟 vmalert-main | vmalert 照常啟動；log：`error while restoring ruleState …`；`LabAlways` 約 10 秒 **pending**、約 143 秒才 firing，`activeAt` 是新的（`for` 從頭算）；`vm-state` 回來之後沒有變回去；Alertmanager 上的 `LabAlways` 消失約 110 秒 |

- 訊號 `state-write` 與「還原失敗只寫 log、`for` 從頭計時」都和實測一致；`state-restore` 只驗證了「兩個都設時會還原」，只設其中一個時不還原這一半沒有測。補充：`errors_total` 不是每次失敗都加，是重試超過 `-remoteWrite.retryMaxTime`（預設 30s）、丟掉資料時才加，所以和 `dropped_rows_total` 一起動、比停機晚約 50 秒；`MetaNoRuleWrites` 再加上 `rate[2m]` 與 `for: 30s`，停機約 2 分半才 firing。
- R3 的 `for` 從頭算會讓已經 firing 的 alert 在 Alertmanager 上消失約 110 秒（重新 pending 期間不送，原本送出的到期），條件一直成立。
- 寫回失敗期間 vmalert 不會在本機留住資料：停機那段的 `ALERTS_FOR_STATE`、`ALERTS`、recording 結果在 `vm-state` 回來後只補回重試時間內的最後一段。

## 怎麼跑

需要 Docker（compose v2）與 host 上的 python3（只用標準函式庫）。Host port 20080–20086，compose project `at-vm-state`。

```bash
cd lab/vm/state
python3 run.py a                          # R0 → R1：重啟 vmalert-main（停 20 秒），之後 150 秒（約 7 分鐘）
python3 run.py b                          # R0 → R2：停 vm-state 150 秒，之後 150 秒（約 9 分鐘）
python3 run.py c                          # R0 → R3：停 vm-state 240 秒，期間重啟 vmalert-main，之後 120 秒（約 10 分鐘）
python3 summarize.py > results/run-YYYYMMDD.md
```

三輪分開跑、一次只跑一輪，每輪不超過 12 分鐘，所以各自帶一段 R0（暖機到 `LabAlways` firing 之後再 30 秒）。腳本結束時 `docker compose down -v`；中斷時手動跑 `docker compose -p at-vm-state down -v`。

| 服務 | 映像 | port | 說明 |
|---|---|---|---|
| `vm-data` | `victoriametrics/victoria-metrics:v1.155.0` | 20080 | 資料與觀測用：vmagent 寫進它，兩個 vmalert 的 `-datasource.url` 都指它；`mem_limit` 384m |
| `vm-state` | `victoriametrics/victoria-metrics:v1.155.0` | 20081 | 狀態用：只給 vmalert-main 當 `-remoteWrite.url` 與 `-remoteRead.url`；`mem_limit` 384m |
| `vmagent` | `victoriametrics/vmagent:v1.155.0` | 20082 | 抓 7 個 job（`lab`、`vmalert`、`vmalert-observer`、`alertmanager`、`vm-data`、`vm-state`、`vmagent`），`scrape_interval` 15s |
| `vmalert-main` | `victoriametrics/vmalert:v1.155.0` | 20083 | 被測：`LabAlways: lab_m > 0`、`for: 2m`，同 group 一條 recording rule `lab:m:copy`；只設 datasource、remoteWrite、remoteRead、notifier、rule，其他預設（`-remoteRead.lookback` 1h、`-remoteWrite.retryMaxTime` 30s、`-rule.evalDelay` 30s） |
| `vmalert-observer` | `victoriametrics/vmalert:v1.155.0` | 20084 | 觀測端：唯讀掛 repo 的 `rules/victoriametrics/meta.yml`，查 `vm-data`，不設 remoteWrite／remoteRead |
| `alertmanager` | `prom/alertmanager:v0.27.0` | 20085 | receiver 是空的 `null` |
| `target` | `python:3.12.7-alpine` | 20086 | `lab_m 1` |

Driver 每 5 秒取樣一次，寫成 `results/state-a.jsonl`、`-b.jsonl`、`-c.jsonl`：vmalert-main 的 `/api/v1/alerts`（`LabAlways` 的 state 與 `activeAt`，連不上記 null）與 `/metrics`（所有 `vmalert_remotewrite_` 開頭的 metric（不含 `_bucket`）、`vmalert_iteration_total`、`vmalert_alerts_firing`、`vmalert_alerts_pending`、名稱含 restore 的 metric）；observer 的 `/api/v1/alerts`；對 `vm-data` 查 `sum by (job) (rate(vmalert_remotewrite_errors_total[2m]))`；Alertmanager `/api/v2/alerts?active=true`；對 `vm-state` 查 `ALERTS_FOR_STATE{alertname="LabAlways"}` 與 `ALERTS{alertname="LabAlways"}`。R0 結束時另記各元件版本、observer 的 `/api/v1/rules`、vmalert-main 的 `/flags`。輪 b、c 結束前用 `/api/v1/export` 讀 `vm-state` 的原始樣本時間戳。每輪結束前把 vmalert-main 的 log 存成 `results/vmalert-main-<輪>.log`：只留含 `restor|remote|error|warn|fail`（不分大小寫）的行，IPv4 位址換成 `<ip>`，第一行寫總行數與留下的行數。

## 結果

完整的表、log 原句與逐筆變化在 `results/run-20261207.md`（由 `summarize.py` 從三個 jsonl 與三個 log 產生）。秒數從 `docker compose stop`／`start` 回傳後算起（指令本身約 0.3–0.4 秒，R3 的 stop vmalert-main 1.9 秒），是第一筆符合條件的取樣。

| 項目 | R1：`vm-state` 正常 | R2：停 `vm-state`、不重啟 | R3：`vm-state` 停著時重啟 |
|---|---|---|---|
| 啟動後 `LabAlways` 第一次出現 | 約 18 秒，firing | — | 約 10 秒，pending |
| 啟動後 `LabAlways` firing | 約 18 秒 | 一直 firing（28／28 筆） | 約 143 秒 |
| `activeAt` 和重啟前相同 | 是 | 是（整輪 1 個） | 否；`vm-state` 回來後也沒有變回去 |
| Alertmanager 上 `LabAlways` | 沒有消失 | 沒有消失 | `vm-state` 停機後約 92 秒消失、約 202 秒回來 |
| `errors_total`／`dropped_rows_total` | 0／0 | 停機期間各 +18，約 53 秒第一次增加 | 重啟前沒有增加（重啟在停機後約 35 秒） |
| `MetaNoRuleWrites` pending／firing | 沒有 | 約 110／143 秒；啟動後約 147 秒內沒有解除 | 約 179／212 秒（從 `vm-state` 停機算） |
| log | `restored to state at …` | `attempt 1 to send request failed …`、約 33 秒後 `… dropping 1 time series` | `error while restoring ruleState …` |

- R0 的 `activeAt` 比第一筆看到 pending 的取樣早約 53–56 秒，firing 比 `activeAt` 晚約 171–174 秒（`for: 2m` 是 120 秒）。`vm-state` 裡最新一筆樣本的時間戳也比牆上時間早約 60–74 秒。推論是 vmalert 用的評估時間比牆上時間晚（預設 `-rule.evalDelay` 30s 加上取整），沒有分開驗證。
- R2 的原始樣本空洞在時間戳上是「停機前約 55 秒到停機後約 80 秒」，因為時間戳是評估時間；停機最後約 30 秒評估的結果在重試時間內，`vm-state` 回來後寫進去了。
- R3 的 `MetaNoRuleWrites` 比 R2 晚，推論是 vmalert-main 重啟讓 counter 歸零、`rate[2m]` 要重新累積，沒有驗證。

## 限制

- **容器內的時鐘**：這台機器（Docker Desktop on WSL2）容器內的 monotonic 時鐘比牆上時鐘慢（見 `lab/vm/README.md` 的限制），所有秒數都是牆上時間，只代表量級。
- 每個情境只做一次；三輪是三次分開的啟動，R0 各記一次。
- 停機用 `docker compose stop`，連線錯誤都是 DNS 查不到主機。連得到但回 5xx、寫入或查詢很慢、網路斷線、OOM、kill -9 沒有測。
- 只有一條 alerting rule、一條 recording rule；`-remoteRead.lookback`、`-remoteWrite.retryMaxTime`、`-remoteWrite.maxQueueSize` 都是預設值，停機超過 lookback、queue 滿的情況沒有測。
- `MetaNoRuleWrites` 實際解除的秒數沒有量到（R2 啟動後觀察約 147 秒內沒有解除）。
- 停機前同長度那段的原始樣本也只有 6 筆（不是約 10 筆），原因沒有查。
- 一個假 target、一條 `lab_m`，流量極低；Alertmanager 的 receiver 是空的，「有沒有人被通知」沒有測。
