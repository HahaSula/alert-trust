# vmagent、VictoriaMetrics 自己停掉時，`up` 與資料新鮮度從哪裡看得到

**回答什麼**：三個標成實測的訊號——`vmagent` 卡的 `vmagent-down`（`up == 0`，由觀測端評估）與 `job-freshness`（`time() - max(timestamp(up{job="X"})) < 120`、`for: 1m`，正常時 firing，由外部判斷沒收到），`victoriametrics` 卡的 `components-up`（single 或 cluster 各元件的 `up`）——在被測的 vmagent 或 VictoriaMetrics single 停掉時，從被測的那一組自己看、從另一組觀測端看，各看得到什麼。`faults/` 的 vmagent 只抓假 target，結果裡沒有任何元件的 `up`。實驗參考：`exp-vm-up`（`catalog/refs.d/vm-up.yaml`）。

**結論**（VictoriaMetrics single、vmagent、vmalert v1.155.0，Alertmanager v0.27.0；兩個 vmagent 的 `scrape_interval` 15s；牆上時間，約 ±5 秒）：

| 情境 | 被測的一組自己看到的 | 觀測端看到的 |
|---|---|---|
| U0 起始狀態（兩輪） | `SelfFreshLab`、`SelfFreshAgent` 暖機結束時 firing 並在 Alertmanager；`SelfTargetDown` 沒有響；`vm` 的 `up` 有 `lab`、`vmagent`、`victoriametrics` 三個 job，都是 1 | `vm-obs` 的 `up` 有 `vmagent`、`victoriametrics`、`vmagent-obs`，都是 1；observer 載入 3 個 group、20 條 rule，health 都是 ok；輪 u1 暖機時 `MetaVMAgentRemoteWriteRetries{job="vmagent"}` pending，輪 u2 沒有任何 `Meta…` |
| U1 停 vmagent 300 秒 | `vm` 裡三個 job 的 `up` 停機約 292 秒內每一筆都是 **1**，沒有變 0、沒有查不到；`time() - max(timestamp(up{job="lab"}))` 一路長到約 272 秒；`SelfTargetDown` 沒有響；`SelfFreshLab` 約 143 秒、`SelfFreshAgent` 約 158 秒不再 firing，同時從 Alertmanager 消失 | `vm-obs` 的 `up{job="vmagent"}` 約 43 秒變 0；`MetaTargetDown{job="vmagent"}` 約 72 秒 pending、約 105 秒 firing |
| U1 啟動後 | `vm` 的 `up` 約 15–20 秒查不到、約 33–38 秒回來；`SelfFresh…` 約 58 秒 pending、約 125 秒 firing 並回到 Alertmanager；停機那 300 秒的 `up{job="lab"}` 原始樣本 0 筆（預期約 20 筆） | `up{job="vmagent"}` 約 43 秒回到 1；`MetaTargetDown` 約 72 秒解除 |
| U2 停 vm 240 秒 | 對 `vm` 的查詢 44／44 筆失敗（連不上）；`vmalert-self` 三條規則約 10–20 秒起 health 變 `err`，`lastError` 是 `error getting response from http://vm:8428/api/v1/query…`；`SelfFresh…` 的 state 44／44 筆仍是 firing，但約 48 秒從 Alertmanager 消失 | `vm-obs` 的 `up{job="victoriametrics"}` 約 33 秒變 0；`MetaTargetDown{job="victoriametrics"}` 約 53 秒 pending、約 87 秒 firing |
| U2 啟動後 | 約 5 秒查詢恢復；`SelfFresh…` 一直是 firing，約 15 秒回到 Alertmanager；停機那段的 `up{job="lab"}` 補回 15 筆（預期約 16 筆）；補回的資料裡有 vmagent 停機期間抓不到 `vm` 的 `up{job="victoriametrics"} = 0`，所以 `SelfTargetDown` 在**啟動後**約 15 秒 pending、約 48 秒 firing、約 67 秒解除 | `up{job="victoriametrics"}` 約 38 秒回到 1；`MetaTargetDown` 約 62 秒解除 |

- **vmagent 停掉時，它自己抓的 `up` 不會變 0**：沒有新 sample，`vm` 的即時查詢在停機約 292 秒內一直回最後一筆 1（啟動後約 15–20 秒，也就是最後一筆之後 5 分多鐘，才查不到）。`up == 0` 只有另一個 scraper（這裡的 `vmagent-obs`）看得到。被測這一組自己能察覺的只有新鮮度：`SelfFresh…` 停止 firing，要由外部判斷「心跳沒收到」。
- **VictoriaMetrics single 停掉時，被測這一組什麼 alert 都發不出來**：查詢失敗，規則 health 變 `err`、state 停在原值；Alertmanager 上的心跳約 48 秒消失（和 vmagent 停機時一樣，要由外部判斷）。`up{job="victoriametrics"} == 0` 一樣只有觀測端在停機當下看得到；被測這一組要等 `vm` 回來、vmagent 補寫之後才看到，那時已經恢復了。
- 停機約 40 秒才查到 0、心跳約 2 分半才停：推論是查詢的 latency offset 與 vmalert 的評估延遲疊加，和 `stops/` 一樣沒有另外驗證。`vm` 的即時查詢 5 分鐘左右內回最後一筆，推論是預設的查詢回看視窗（vmalert 的查詢也帶 `step=300s`，見 `lastError`），沒有另外驗證。

## 怎麼跑

需要 Docker（compose v2）與 host 上的 python3（只用標準函式庫）。Host port 20090–20097，compose project `at-vm-up`。

```bash
cd lab/vm/up
python3 run.py u1                         # U0 暖機 150 秒 → 停 vmagent 300 秒 → 啟動後 150 秒（約 11 分鐘）
python3 run.py u2                         # U0 暖機 150 秒 → 停 vm 240 秒 → 啟動後 150 秒（約 10 分鐘）
python3 summarize.py > results/run-YYYYMMDD.md
```

兩輪分開跑、一次只跑一輪，每輪不超過 12 分鐘，所以各自帶一段 U0。腳本結束時 `docker compose down -v`；中斷時手動跑 `docker compose -p at-vm-up down -v`。

| 服務 | 映像 | port | 說明 |
|---|---|---|---|
| `vm` | `victoriametrics/victoria-metrics:v1.155.0` | 20090 | 被測的儲存；`mem_limit` 384m |
| `vm-obs` | `victoriametrics/victoria-metrics:v1.155.0` | 20091 | 觀測端的儲存；`mem_limit` 384m |
| `vmagent` | `victoriametrics/vmagent:v1.155.0` | 20092 | 被測的採集：job `lab`（假 target）、`vmagent`（自己）、`victoriametrics`（`vm`），寫進 `vm`；`-remoteWrite.tmpDataPath` 在容器內，stop／start 之間保留 |
| `vmagent-obs` | `victoriametrics/vmagent:v1.155.0` | 20093 | 觀測端的採集：job `vmagent`（被測的 vmagent）、`victoriametrics`（`vm`）、`vmagent-obs`（自己），寫進 `vm-obs` |
| `vmalert-self` | `victoriametrics/vmalert:v1.155.0` | 20094 | 查 `vm`；`rules-self.yml`：`SelfFreshLab`、`SelfFreshAgent`（`time() - max(timestamp(up{job=…})) < 120`、`for: 1m`）、`SelfTargetDown`（`up == 0`、`for: 30s`），group `interval` 15s |
| `vmalert-observer` | `victoriametrics/vmalert:v1.155.0` | 20095 | 查 `vm-obs`；唯讀掛 repo 的 `rules/victoriametrics/meta.yml` |
| `alertmanager` | `prom/alertmanager:v0.27.0` | 20096 | 兩個 vmalert 都送這裡；receiver 是空的 `null` |
| `target` | `python:3.12.7-alpine` | 20097 | `lab_m 1` |

Driver 每 5 秒取樣一次，寫成 `results/up-u1.jsonl`、`up-u2.jsonl`：對 `vm` 查 `up`（各 job 的值）、`time() - max(timestamp(up{job="lab"}))`、`time() - max(timestamp(up{job="vmagent"}))`；對 `vm-obs` 查 `up`；`vmalert-self` 的 `/api/v1/alerts` 與 `/api/v1/rules`（三條規則的 `health`、`lastError`）；observer 的 `/api/v1/alerts`；Alertmanager `/api/v2/alerts?active=true`；被測 vmagent 的 `vmagent_remotewrite_pending_data_bytes`。查詢成功但沒有結果記空，連不上或回應錯誤記 null（另記錯誤文字），兩者分開。U0 結束時另記各元件版本與 observer 的 `/api/v1/rules`。每輪結束前用 `/api/v1/export` 讀 `vm` 裡 `up{job="lab"}` 的原始樣本時間戳。

## 結果

完整的表與逐筆變化在 `results/run-20261207.md`（由 `summarize.py` 從兩個 jsonl 產生）。秒數從 `docker compose stop`／`start` 回傳後算起（指令本身 0.3–0.6 秒），是第一筆符合條件的取樣。停機期間的計數差用停機 mark 前最後一筆與啟動 mark 那一筆（含）之前最後一筆；export 的停機區間是 stop 下指令到 start 下指令之間。

| 項目 | U1：停 vmagent | U2：停 vm |
|---|---|---|
| `vm` 的 `up`（被測這一組） | 54／54 筆都是 1 | 44／44 筆查詢失敗 |
| `vm-obs` 的 `up` 變 0（觀測端） | `job="vmagent"` 約 43 秒 | `job="victoriametrics"` 約 33 秒 |
| `MetaTargetDown` pending／firing（觀測端） | 約 72／105 秒 | 約 53／87 秒 |
| `SelfTargetDown`（被測這一組） | 沒有響（停機約 292 秒＋啟動後約 148 秒） | 停機期間沒有；啟動後約 15 秒 pending、約 48 秒 firing、約 67 秒解除 |
| `SelfFreshLab` 不再 firing／Alertmanager 上消失 | 約 143／143 秒 | state 一直是 firing／約 48 秒消失 |
| 啟動後心跳回到 Alertmanager | 約 125 秒（重新 pending → firing） | 約 15 秒 |
| 停機那段 `up{job="lab"}` 原始樣本 | 0 筆（預期約 20） | 15 筆（預期約 16） |
| 被測 vmagent 的 `vmagent_remotewrite_pending_data_bytes` | — | 停機前 0 → 啟動 mark 那一筆 72927；約 177 秒第一次大於 0，啟動後約 5 秒回到 0 |

- U2 停機期間 `vmalert-self` 的 alert state 沒有變，但送到 Alertmanager 的 alert 約 48 秒就消失了。原因沒有查；推論是查詢失敗時 vmalert 不續送，原本送出的到期（`stops/` 停 vmalert 時是約 53 秒）。
- U2 的 `vmagent_remotewrite_pending_data_bytes` 前約 3 分鐘是 0，原因沒有查。

## 限制

- **容器內的時鐘**：這台機器（Docker Desktop on WSL2）容器內的 monotonic 時鐘比牆上時鐘慢（見 `lab/vm/README.md` 的限制），所有秒數都是牆上時間，只代表量級。
- 每個情境只做一次；u1、u2 是兩次分開的啟動，U0 各記一次。
- 只測 VictoriaMetrics single。cluster 的 vminsert、vmselect、vmstorage 停掉時各自的 `up` 從哪裡看得到沒有測。
- 停機用 `docker compose stop`（正常結束）。OOM、kill -9、網路斷線（行程還在但連不到）沒有測；vmagent 被 kill 時是否一樣沒有 staleness marker 沒有測。
- 停機 300 秒、240 秒都短於或接近查詢回看的約 5 分鐘；更長的停機時 `vm` 的 `up` 會在停機中途查不到（U1 啟動後約 15–20 秒看到的就是這個），之後的行為沒有測。
- vmalert 的查詢設定（`-search.latencyOffset`、`-datasource.lookback`、`-rule.evalDelay` 等）都是預設值，沒有記錄、沒有調整。
- 一個假 target、幾條 series，流量極低；Alertmanager 的 receiver 是空的，「有沒有人被通知」與 dead man's switch 沒有測。
