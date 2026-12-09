# vmalert 重啟後的還原：什麼時候不是使用者以為的

**回答什麼**：`vmalert` 同時設 `-remoteWrite.url` 與 `-remoteRead.url` 時，重啟後會從 `ALERTS_FOR_STATE` 還原 `for` 的計時（`lab/vm/state`，`exp-vm-state#r1-restore-firing`）。這個 lab 看 v1.155.0 上還原的結果和直覺不同的七種情況：停機時間算不算進 `for`、停機期間條件中斷過還會不會還原、停機超過 `-remoteRead.lookback`、`keep_firing_for`、寫出去的路上多了 label、第一次評估時資料來源連不上、兩台設定相同的 vmalert。實驗參考：`exp-vm-restore`（`catalog/refs.d/vm-restore.yaml`）。

**結論**（VictoriaMetrics single、vmagent、vmalert v1.155.0，Alertmanager v0.27.0；`for: 3m`、group `interval` 15s、`scrape_interval` 15s；秒數是 monotonic、每 5 秒取樣、約 ±5 秒；每個情境一次）：

| 情境 | 結果 |
|---|---|
| 停機時間算進 `for`（`LabSteady`，停機前 pending，停約 255 秒） | 重啟後約 14 秒第一次出現就是 **firing**、`restored` true、`activeAt` 和停機前相同，沒有任何一筆 pending |
| 停機期間條件中斷過（`LabGap`：停機後設 0、啟動前約 60 秒設回 1） | 一樣直接 **firing**、`activeAt` 是停機前的值；不重啟的對照組在中斷後以新的 `activeAt` 重新計時，比被測的晚約 180 秒 firing |
| 停機超過 lookback（`-remoteRead.lookback=2m`，同樣停約 255 秒） | 還原查詢有送（`max_lookback=120s`），但 `LabShort` 是 pending、`restored` false、`activeAt` 新的，約 184 秒才 firing；log 沒有任何含 restor 的行 |
| `keep_firing_for`（`LabKeep`：條件已不成立、靠 `keep_firing_for: 15m` 撐著） | 停機後 Alertmanager 上的 `LabKeep` 約 54 秒從 active 清單消失（`endsAt` 到期）；重啟後 vmalert 上沒有這個 alert、Alertmanager 上也沒有回來；對照組整段 firing |
| 路上多了 label（經過 `-remoteWrite.label=site=lab` 的 vmagent） | 還原查詢有送，series 帶 `site="lab"`；`LabRelay` 是 pending、`restored` false，約 184 秒才 firing；log 沒有任何含 restor 的行 |
| 第一次評估時資料來源連不上（停 `vm-data` 時重啟） | 狀態還在（`vm-state` 查得到重啟前的 `ALERTS_FOR_STATE`），但整輪沒有收到任何還原查詢；`vm-data` 回來後 `LabSteady` 是 pending、`activeAt` 新的，約 193 秒才 firing；log 只有 `failed to execute query`，沒有含 restor 的行；Alertmanager 上消失約 200 秒（約 60 到 260 秒） |
| 兩台設定相同（HA），狀態用的 VM 不設 dedup | `ALERTS_FOR_STATE` 是同一條 series；同一個時間戳存了兩個值（TA、TB），查詢回 TB；已經 firing 的那台（TA）重啟後還原成 **TB**，回到 pending、約 114 秒才再 firing；Alertmanager 上空了 13 筆取樣 |
| 同上，`-dedup.minScrapeInterval=15s` | 每個時間戳只剩一個值（TB）；結果相同：還原成 TB、約 114 秒才再 firing、Alertmanager 上空了 14 筆取樣 |

- 還原只有在 log 的 `restored to state at …`（每個還原的 alert 一行）與 `/api/v1/alerts` 的 `restored` 欄位看得到；沒有還原時（超過 lookback、多了 label、第一次評估失敗）vmalert 的 log 沒有任何含 restor 的行，`/metrics` 也沒有名稱含 restor 的 metric。
- HA 這一項（TB 晚於 TA）的結果是：還原沒有挑「最早」的值，firing 的那台重啟後會變回 pending。查詢回哪個值的規則沒有讀原始碼。

## 怎麼跑

需要 Docker（compose v2）與 host 上的 python3（只用標準函式庫）。Host port 20130–20139，compose project `at-vm-restore`。

```bash
cd lab/vm/restore
python3 run.py downtime     # D0–D3，約 14 分
python3 run.py nodata       # N0–N1，約 11 分
python3 run.py ha           # H0–H2，約 10 分
python3 run.py ha-dedup     # 同上，vm-state 加 -dedup.minScrapeInterval=15s
python3 summarize.py > results/run-YYYYMMDD.md
```

一次只跑一輪；每一輪用 compose profile 只啟動那一輪的容器，結束時（含中途失敗）`docker compose down -v`。中斷時手動跑 `docker compose -p at-vm-restore --profile downtime --profile nodata --profile ha down -v`。每一步開始前 driver 檢查前提（例如停機前兩個 alert 都是 pending），不成立就停下這一輪。

| 服務 | 映像 | port | 輪 | 說明 |
|---|---|---|---|---|
| `vm-data` | `victoriametrics/victoria-metrics:v1.155.0` | 20130 | 全部 | 資料：vmagent 寫進它，每台 vmalert 的 `-datasource.url`；`mem_limit` 384m |
| `vm-state` | 同上 | 20131 | 全部 | 只放 vmalert 的狀態（`-remoteWrite.url`、`-remoteRead.url`）；`-search.logSlowQueryDuration=1us` 讓每個查詢寫一行 log（看還原查詢的參數）；ha-dedup 加 `-dedup.minScrapeInterval=15s` |
| `vmagent` | `victoriametrics/vmagent:v1.155.0` | 20132 | 全部 | 抓假 target，`scrape_interval` 15s |
| `target` | `python:3.12.7-alpine` | 20133 | 全部 | `lab_a`、`lab_b`、`lab_k`；`GET /set?name=lab_b&value=0` 改值 |
| `alertmanager` | `prom/alertmanager:v0.27.0` | 20134 | 全部 | receiver 是空的 `null` |
| `vmalert-main` | `victoriametrics/vmalert:v1.155.0` | 20135 | downtime、nodata | 被測：`LabSteady: lab_a > 0`、`LabGap: lab_b > 0`（都 `for: 3m`）、`LabKeep: lab_k > 0`（`for: 30s`、`keep_firing_for: 15m`） |
| `vmalert-short` | 同上 | 20136 | downtime | 被測：同 main 的旗標加 `-remoteRead.lookback=2m`；`LabShort: lab_a > 0`（`for: 3m`） |
| `vmalert-relay` | 同上 | 20137 | downtime | 被測：`-remoteWrite.url` 是 `vmagent-relay`；`LabRelay: lab_a > 0`（`for: 3m`） |
| `vmagent-relay` | `victoriametrics/vmagent:v1.155.0` | 20138 | downtime | 不抓 target，加 `-remoteWrite.label=site=lab` 後轉寫到 `vm-state` |
| `vmalert-control` | `victoriametrics/vmalert:v1.155.0` | 20139 | downtime | 對照：和 main 同一個 rule 檔，`-notifier.blackhole`，不設 remoteWrite／remoteRead，整輪不重啟 |
| `vmalert-a`、`vmalert-b` | 同上 | 20135、20136 | ha、ha-dedup | 設定完全相同：`LabHA: lab_a > 0`（`for: 3m`） |

其他旗標（`-rule.evalDelay`、`-rule.resendDelay`、`-remoteWrite.*` 等）都是預設值。

### 怎麼量

這台機器的牆上時鐘大約每 30 秒跳一次，所以 driver 的排程一律用 `time.monotonic()`，每一筆取樣與每個步驟的標記同時記 `mono` 與 `wall`；所有「幾秒後」都是 `mono` 相減（從 `docker compose` 指令回傳或改值算起，到第一筆符合條件的取樣）。`activeAt`、原始樣本的時間戳、log 的時間是牆上時間，只比一不一樣、誰早誰晚。

每 5 秒取樣一次，寫成 `results/<輪>.jsonl`：這一輪每台 vmalert 的 `/api/v1/alerts`（`name`、`state`、`activeAt`、`restored`，連不上記 null）、Alertmanager `/api/v2/alerts?active=true`（alertname、`startsAt`、`endsAt`）、對 `vm-state` 即時查 `ALERTS_FOR_STATE` 與 `last_over_time(ALERTS_FOR_STATE[1h])`、假 target 的三個值；nodata 另記 `vmalert-main` 的 `/api/v1/rules` 與名稱含 error 的 `vmalert_` metric。每輪開始記版本、各台 vmalert 的 `/flags`、載入的 rule 數、名稱含 restor 的 metric。每輪結束前用 `/api/v1/export` 讀 `vm-state` 的 `ALERTS_FOR_STATE` 原始樣本（stale marker 的值是 null），每台 vmalert 的 log 存成 `results/<容器>-<輪>.log`（只留含 `restor|error|warn|fail` 的行，IPv4 換成 `<ip>`，第一行寫總行數、留下的行數、含 `restored to state at` 的行數、含 restor 的行數），`vm-state` 的 log 只留 requestURI 含 `max_lookback` 的行存成 `results/vm-state-<輪>.log`（ha 兩輪另含 driver 在 H1 用同樣參數形式查的 5 行，它們的 `time` 是 epoch 秒，vmalert 送的是 RFC3339）。

## 結果

完整的表與 log 原句在 `results/run-20261208.md`（由 `summarize.py` 從四個 jsonl 與 log 產生）。

| 輪 | 步驟 | 看到的 |
|---|---|---|
| downtime | D1 T0+75 | 7 項前提都成立：LabSteady、LabGap、LabShort、LabRelay pending；LabKeep 在 main 與 control firing；Alertmanager 有 LabKeep |
| downtime | D2 | 停約 255 秒；control 的 LabGap 在 lab_b=0 後約 75 秒消失、lab_b=1 後約 75 秒以新的 `activeAt` 再出現；Alertmanager 的 LabKeep 在 stop 後約 54 秒消失 |
| downtime | D3 | main：LabSteady、LabGap 約 14 秒 firing（restored、`activeAt` 不變）；short、relay：約 4 秒 pending、約 184 秒 firing；main 沒有 LabKeep；control：LabSteady T0 後約 255 秒、LabGap 約 540 秒 firing |
| nodata | N1 | 重啟後約 60 秒內沒有任何 alert、`lastError` 是連不上 `vm-data`；`vm-data` 回來後約 13 秒 pending、約 193 秒 firing；Alertmanager 上 42／75 筆取樣沒有 LabSteady |
| ha | H1、H2 | TB 比 TA 晚約 210 秒（牆上時間）；同一時間戳 TA、TB 都在；a 重啟後還原成 TB、pending、約 114 秒 firing；Alertmanager 13／51 筆沒有 LabHA |
| ha-dedup | H1、H2 | 每個時間戳一個值；a 重啟後還原成 TB、pending、約 114 秒 firing；Alertmanager 14／51 筆沒有 LabHA |

- 每一輪跨到的時鐘跳動：downtime 往前 3 次、nodata 往前 1 次、ha 往回 1 次往前 4 次、ha-dedup 往前 3 次（結果檔各輪開頭）。秒數都是 monotonic，不受影響。
- 還原查詢 requestURI 的 `time` 比 `vm-state` 收到它時 log 的時間早約 44 秒（`results/vm-state-<輪>.log`，牆上時間）；推論是評估時間（預設 `-rule.evalDelay` 30s 加上對齊到 15 秒與啟動延遲），沒有分開驗證。

## 限制

- 每個情境只做一次。
- `for`、間隔都刻意設得很短：`for: 3m`、group `interval` 15s、`-remoteRead.lookback=2m` 是縮小版（lookback 預設 1h）；停機只測了約 255 秒一種長度，沒有找 lookback 的確切邊界。
- 停機用 `docker compose stop`（SIGTERM）；kill -9、OOM、網路斷線、查詢逾時、5xx 沒有測。
- LabGap 的條件在啟動前約 60 秒就恢復，所以第一次評估時已經成立；若第一次評估時條件還不成立，alert 不會被建立、也就不會還原，這個組合沒有測。
- HA 的兩個不同 `activeAt` 是用「狀態用的 VictoriaMetrics 停著時啟動第二台」做出來的，而且是 activeAt 較晚的那台（TB）後寫；順序相反、或滾動重啟兩台的情況沒有測。同一個時間戳有兩個值時查詢回哪一個、dedup 留哪一個，規則沒有讀原始碼。
- 只測 single；cluster（vmselect／vminsert）、Prometheus 當 `-remoteRead.url` 沒有測。
- 這台機器（Docker Desktop on WSL2）的牆上時鐘大約每 30 秒跳一次（先往回約 4 秒再往前約 8 秒，或只往前約 3.3 秒），整體比 monotonic 快約一成；vmalert 的 `activeAt`、評估時間、Alertmanager 的 `endsAt` 都是牆上時間，所以「約 54 秒消失」這類以 `endsAt` 到期決定的秒數在 monotonic 上會略短。
- Alertmanager 的 receiver 是空的，通知端實際收到 firing／resolved 的時間沒有測；「沒有送 resolved」是從 vmalert 上沒有那個 alert 推得。
- 一個假 target、三個 gauge，流量極低。
