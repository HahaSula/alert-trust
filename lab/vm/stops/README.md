# vmalert、Alertmanager 停機時看不看得到

**回答什麼**：`vmalert` 卡的兩個第 1 級訊號 `vmalert-down`（`up{job=~".*vmalert.*"} == 0`，規則 `MetaTargetDown`）與 `notifier-errors`（`vmalert_alerts_send_errors_total` 增加，規則 `MetaNotifierErrors`），在被測的 vmalert 停機、Alertmanager 停機時會不會動、要多久。`faults/` 只停過 vmstorage、vmselect、vminsert、vmagent，沒有停過 vmalert 或 Alertmanager。實驗參考：`exp-vm-stops`（`catalog/refs.d/vm-stops.yaml`）。

**結論**（VictoriaMetrics single、vmagent、vmalert v1.155.0，Alertmanager v0.27.0；`scrape_interval` 15s；牆上時間，約 ±5 秒）：

| 情境 | 結果 |
|---|---|
| S0 起始狀態（兩輪都一樣） | observer 載入 `meta.yml` 3 個 group、20 條 rule，health 都是 ok；暖機 150 秒內沒有任何 `Meta…` pending／firing；`LabAlways` 在 vmalert-main firing、在 Alertmanager active |
| S1 停 vmalert-main 240 秒 | `up{job="vmalert"}` 約 43 秒變 0；`MetaTargetDown{job="vmalert"}` 約 77 秒 pending、約 110 秒 firing（也送到 Alertmanager）；Alertmanager 的 `LabAlways` 約 53 秒從 active 清單消失（條件仍成立，等於假 resolved） |
| S1 啟動後 | `LabAlways` 約 10 秒 pending、約 43 秒 firing（重新等 `for: 30s`），同時回到 Alertmanager；`up` 約 33 秒回到 1；`MetaTargetDown` 約 67 秒解除 |
| S2 停 Alertmanager 240 秒 | vmalert-main 的 `vmalert_alerts_send_errors_total` +14、`vmalert_alerts_sent_total` +15、`vmalert_iteration_total` +15；`LabAlways` 44／44 筆都是 firing；`MetaTargetDown{job="alertmanager"}` 約 58 秒 pending、約 92 秒 firing；`MetaNotifierErrors` 約 100 秒 pending、約 133 秒 firing |
| S2 啟動後 | 約 5 秒 Alertmanager 又有 `LabAlways`；`MetaTargetDown{job="alertmanager"}` 約 67 秒解除；`MetaNotifierErrors` 觀察約 177 秒內**沒有解除**（各 job 的 `rate(vmalert_alerts_send_errors_total[2m])` 約 162 秒才都回到 0） |

- 兩條規則在各自的停機裡都 firing，而且都在 observer 上；但 Alertmanager 停機時 observer 的通知也送不出去（observer 自己的錯誤 +16），`MetaTargetDown{job="alertmanager"}` 與 `MetaNotifierErrors` 要等 Alertmanager 回來才送得到（啟動後約 5–15 秒出現在 active 清單）。Alertmanager 本身停機要靠 Alertmanager 以外的路徑（例如 dead man's switch）才通知得到人。
- `MetaNotifierErrors` firing 那一筆，`vmalert-observer` 的 rate 是 0：observer 在停機約 92 秒才有第一條 firing 的 alert 要送，約 100 秒才第一次送失敗；vmalert 沒有 alert 要送時不會累加錯誤。
- `vmalert_alerts_sent_total` 在送失敗時也增加（停機期間 +15，錯誤 +14），不能用它判斷有沒有送到。

## 怎麼跑

需要 Docker（compose v2）與 host 上的 python3（只用標準函式庫）。Host port 20070–20075，compose project `at-vm-stops`。

```bash
cd lab/vm/stops
python3 run.py s1                         # S0 暖機 150 秒 → 停 vmalert-main 240 秒 → 啟動後 180 秒（約 10 分鐘）
python3 run.py s2                         # S0 暖機 150 秒 → 停 Alertmanager 240 秒 → 啟動後 180 秒（約 10 分鐘）
python3 summarize.py > results/run-YYYYMMDD.md
```

兩輪分開跑、一次只跑一輪：三段合起來超過 12 分鐘，這台機器上一輪不超過 12 分鐘，所以各自帶一段 S0。腳本結束時 `docker compose down -v`；中斷時手動跑 `docker compose -p at-vm-stops down -v`。

| 服務 | 映像 | port | 說明 |
|---|---|---|---|
| `vm` | `victoriametrics/victoria-metrics:v1.155.0` | 20070 | single，`mem_limit` 384m |
| `vmagent` | `victoriametrics/vmagent:v1.155.0` | 20071 | 抓 6 個 job（`lab`、`vmalert`、`vmalert-observer`、`alertmanager`、`victoriametrics`、`vmagent`），`scrape_interval` 15s，寫進 `vm` |
| `vmalert-main` | `victoriametrics/vmalert:v1.155.0` | 20072 | 被測：`LabAlways: lab_m > 0`、`for: 30s`、group `interval` 15s；只設 datasource、notifier、rule，其他預設（`-rule.evalDelay` 30s、`-rule.resendDelay` 0、沒有 `-remoteWrite.url`／`-remoteRead.url`） |
| `vmalert-observer` | `victoriametrics/vmalert:v1.155.0` | 20073 | 觀測端：唯讀掛 repo 的 `rules/victoriametrics/meta.yml`，查同一個 `vm`，通知送同一個 Alertmanager |
| `alertmanager` | `prom/alertmanager:v0.27.0` | 20074 | receiver 是空的 `null` |
| `target` | `python:3.12.7-alpine` | 20075 | `lab_m 1` |

Driver 每 5 秒取樣一次，寫成 `results/stops-s1.jsonl`、`results/stops-s2.jsonl`：兩個 vmalert 的 `/api/v1/alerts`（連不上記 null）、Alertmanager `/api/v2/alerts?active=true`（連不上記 null）、對 `vm` 查 `up` 與 `sum by (job) (rate(vmalert_alerts_send_errors_total[2m]))`、vmalert-main 的 `/metrics`（`vmalert_alerts_sent_total`、`vmalert_alerts_send_errors_total`、`vmalert_iteration_total`、`vmalert_alerts_firing`）與 observer 的 `vmalert_alerts_send_errors_total`。S0 結束時另記各元件版本與 observer 的 `/api/v1/rules`。

## 結果

完整的表與逐筆變化在 `results/run-20261206.md`（由 `summarize.py` 從兩個 jsonl 產生）。秒數從 `docker compose stop`／`start` 回傳後算起（stop 指令本身約 0.4 秒），是第一筆符合條件的取樣。

| 項目 | S1：停 vmalert-main | S2：停 Alertmanager |
|---|---|---|
| 停掉的元件 `up` 第一次是 0 | 約 43 秒 | 約 38 秒 |
| 對應的 `MetaTargetDown` pending／firing | 約 77／110 秒 | 約 58／92 秒 |
| `MetaNotifierErrors` pending／firing | — | 約 100／133 秒 |
| Alertmanager 上 `LabAlways` | 約 53 秒消失 | 連不上（null） |
| 啟動後 `up` 回到 1 | 約 33 秒 | 約 43 秒 |
| 啟動後 `MetaTargetDown` 解除 | 約 67 秒 | 約 67 秒 |
| 啟動後 `LabAlways` 回到 Alertmanager | 約 43 秒（重新 pending → firing） | 約 5 秒 |
| 啟動後 `MetaNotifierErrors` 解除 | — | 觀察約 177 秒內沒有解除 |

- `up` 在停機後約 40 秒才查到 0，比 `scrape_interval` 15s 晚。推論是 VictoriaMetrics 即時查詢不看最近 `-search.latencyOffset`（預設 30s）內的 sample；這個值沒有記在結果檔裡，沒有另外驗證。
- S1 的 `LabAlways` 在 vmalert-main 停機約 53 秒後從 Alertmanager 消失。原因沒有查；推論是 vmalert 送出的 alert 帶有結束時間，停機後沒有人續送，到期就被當成 resolved。
- vmalert-main 重新啟動後 `LabAlways` 從 pending 開始，約 43 秒才 firing：狀態沒有還原，`for` 從頭算。

## 限制

- **容器內的時鐘**：這台機器（Docker Desktop on WSL2）容器內的 monotonic 時鐘比牆上時鐘慢（見 `lab/vm/README.md` 的限制），所有秒數都是牆上時間，只代表量級，正常機器上應該略短。
- 每個停機只做一次；S1、S2 是兩次分開的啟動，S0 各記一次。
- 停機用 `docker compose stop`（正常結束）。OOM、kill -9、網路斷線（行程還在但連不到）沒有測。
- vmalert-main 沒有設 `-remoteWrite.url`／`-remoteRead.url`，所以沒有測重啟後還原 alert 狀態的情況。
- `MetaNotifierErrors` 啟動後 180 秒內沒有解除，實際解除時間沒有量到。
- 一個假 target、一條 `lab_m`，流量極低；沒有 dead man's switch，Alertmanager 停機時「有沒有人被通知」沒有測。
