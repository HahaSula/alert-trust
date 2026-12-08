# VictoriaMetrics single 不報錯就丟掉的資料

**回答什麼**：VictoriaMetrics single 收到 `POST /api/v1/import/prometheus` 時，哪些 sample 會被丟掉、寫入的一方卻照樣收到成功：時間戳超出保留範圍、label 太多或太長、每小時新 series 超過 `-storage.maxHourlySeries`。另外看丟掉時哪些計數會變、官方規則 `RowsRejectedOnIngestion`（`rate(vm_rows_ignored_total[5m]) > 0`、`for: 15m`）只丟一批時會不會響，以及重啟後 series 名額怎麼算。實驗參考：`exp-vm-drops`（`catalog/refs.d/vm-drops.yaml`）。

**結論**（VictoriaMetrics single、vmagent、vmalert v1.155.0；`-retentionPeriod=1d`、`-storage.maxHourlySeries=30`，其餘預設；每個情境做一次；牆上時間，約 ±5 秒）：

| 情境 | 寫入的一方 | 存了沒有 | 計數 |
|---|---|---|---|
| D1 時間戳：現在、−12 小時、＋1 天 | 204 | 存了 | `vm_rows_added_to_storage_total` +1 |
| D1 時間戳：−2 天、＋3 天 | **204** | **沒有**（export 查不到） | `vm_rows_ignored_total{reason="small_timestamp"}`／`{reason="big_timestamp"}` +1；`vm_rows_inserted_total` 也 +1 |
| D1 查超出保留範圍的時間（instant、`query_range`） | 200，`success`，0 條 | — | 不是錯誤 |
| D2 39 個 label | 204 | 存了，39 個 label 都在 | |
| D2 **40**、41 個 label（不含 `__name__`） | **204** | **整條沒有存**（不是截斷） | `too_many_labels` +1 |
| D2 label 名稱 256／257 字元 | 204／**204** | 存了／**沒有** | 257 時 `too_long_label_name` +1 |
| D2 label 值 4096／4097 字元 | 204／**204** | 存了／**沒有** | 4097 時 `too_long_label_value` +1 |
| D2 值是 `NaN` | 204 | **沒有** | `vm_rows_ignored_total` 各 reason +0；只有 `vm_rows_inserted_total`、`vm_rows_received_by_storage_total` 等收到的計數 +1 |
| D3 名額滿（30／30）後的 10 條新 series，寫兩次 | 每次 204 | 都沒有 | `hourly_limit_exceeded` 與 `vm_hourly_series_limit_rows_dropped_total` 各 +10 兩次 |
| D3 名額內的 24 條 series 再寫一筆 | 204 | 存了（每條 2 筆） | |
| D4 只丟一批後 | — | — | `LabRowsIgnored`（`increase(…[5m]) > 0`，沒有 `for`）約 31–60 秒 firing、約 350–365 秒消失；**`RowsRejectedOnIngestion` 只到 pending，整輪 0 筆 firing**；`LabSeriesLimitNear` 約 57 秒 firing |
| D5 `docker compose restart vm` 之後 | 每次 204 | 30 條全新的 series 存了；**原本名額內的 24 條全部沒存** | 名額 current 30 → 0；新的 30 條先佔滿，原本的 24 條各 `hourly_limit_exceeded` +1 |

- 被丟掉的 sample 一律回 204，寫入的一方看不到任何錯誤；被丟的也計入 `vm_rows_inserted_total`，所以「收到幾筆」不等於「存了幾筆」，要看 `vm_rows_ignored_total` 或 `vm_rows_added_to_storage_total`。
- label 上限是「不含 `__name__` 的 label 數 ≥ 40 就丟」：40 個自訂 label 已經被丟（`-maxLabelsPerTimeseries` 預設 40，推論是 `__name__` 也算一個，原因沒有查）。
- `NaN` 被丟掉，但不計入任何 `vm_rows_ignored_total` 的 reason（原因沒有查）。
- 重啟後名額歸零，先寫的 series 先佔；原本在名額內、已經有資料的 series 也被當成新的，被丟掉。
- 官方規則 `for: 15m` 比 `increase(…[5m])` 的視窗長很多：一次性的丟棄在 pending 約 5 分鐘後就消失，不會 firing。

## 怎麼跑

需要 Docker（compose v2）與 host 上的 python3（只用標準函式庫）。Host port 20100–20103，compose project `at-vm-drops`。

```bash
cd lab/vm/drops
python3 run.py                                  # 一輪約 12 分鐘
python3 summarize.py > results/run-YYYYMMDD.md
```

腳本結束時 `docker compose down -v`；中斷時手動跑 `docker compose -p at-vm-drops down -v`。

| 服務 | 映像 | port | 說明 |
|---|---|---|---|
| `vm` | `victoriametrics/victoria-metrics:v1.155.0` | 20100 | 被測的；`-retentionPeriod=1d -storage.maxHourlySeries=30`，不開 self scrape；`mem_limit` 384m |
| `vm-obs` | `victoriametrics/victoria-metrics:v1.155.0` | 20101 | 觀測端的儲存 |
| `vmagent-obs` | `victoriametrics/vmagent:v1.155.0` | 20102 | `scrape_interval` 15s 抓 `vm`（job `victoriametrics`），寫進 `vm-obs` |
| `vmalert-obs` | `victoriametrics/vmalert:v1.155.0` | 20103 | 查 `vm-obs`，`-notifier.blackhole`；`rules.yml`（group `interval` 15s）：`RowsRejectedOnIngestion`（官方 `alerts-health.yml` 的算式與 `for: 15m`）、`LabRowsIgnored`（`sum by (job, instance, reason) (increase(vm_rows_ignored_total[5m])) > 0`）、`LabSeriesLimitNear`（`vm_hourly_series_limit_current_series / (vm_hourly_series_limit_max_series > 0) > 0.9`） |

| 代號 | 做什麼 |
|---|---|
| D0 | 暖機 90 秒；記版本、相關旗標、`vm_rows_ignored_total` 的 reason、名額、容器與 host 的時間差、規則 health |
| D1 | 各寫一筆時間戳是現在、−12 小時、−2 天、＋1 天、＋3 天的 sample；查超出保留範圍的時間 |
| D2 | 39／40／41 個 label；label 名稱 256／257 字元；label 值 4096／4097 字元；值是 `NaN` |
| D3 | 寫新 series 把名額補到 30；再寫 10 條新的；名額內的每條寫第二筆；新的 10 條再寫一次 |
| D4 | D3 最後一次寫入後觀察 420 秒（腳本的 sleep；牆上約 467 秒），不再寫會被丟的資料 |
| D5 | `docker compose restart vm`；先寫 30 條全新的 series，再對原本名額內的每條寫一筆 |

取樣：背景每 5 秒讀 `vm` 的 `/metrics`（`vm_rows_ignored_total` 各 reason、名額 current／max、`vm_hourly_series_limit_rows_dropped_total`、`vm_rows_inserted_total`、`vm_rows_added_to_storage_total`）與 `vmalert-obs` 的 `/api/v1/alerts`。每個動作（D3、D5 是每一步）前後各讀一次 `/metrics` 算差值；寫完先等 3 秒再讀，因為這些計數約每秒批次更新一次（先試跑時寫完 0.2 秒讀，差值常是 0）。判斷有沒有存進去前等 10 秒，再用 `/api/v1/export`。

## 結果

完整的表與逐筆變化在 `results/run-20261208.md`（由 `summarize.py` 從 `results/drops.jsonl` 產生）。

## 限制

- 只測 single；cluster 的 vminsert → vmstorage（丟棄發生在哪一層、計數在哪個元件）沒有測。
- 只測 `/api/v1/import/prometheus`；remote write、vmagent 轉送等其他寫入路徑沒有測。
- 每個情境只做一次；D1、D2 每種情況各一筆，D3 每一步 10–24 個請求，D5 一次重啟。
- 時鐘：容器的牆上時間和 host 差不到 1 秒（`Date` 標頭與 `time()` 帶 `latency_offset=1ms` 都約 −0.7 秒）；預設的 `time()` 比 host 早約 30 秒，就是 `-search.latencyOffset` 的 30s。host 上腳本的 sleep 在牆上也偏長（90 秒約 100 秒、420 秒約 467 秒），所有秒數都是牆上時間，只代表量級。
- host 的牆上時鐘會跳：每 5 秒一筆的取樣裡，大約每 30 秒有一個間隔多出約 3.3 秒（這一輪 22 次，結果檔開頭有統計），`time.sleep()` 不受影響；上面的 sleep 在牆上偏長主要就是這個。alert 的秒數（約 31–60、350–365 秒）、整輪約 723 秒與 D5 的重啟秒數是牆上時間，約多算一成，沒有改算；筆數、計數與 alert 的狀態不受影響。
- 時間戳只測 −2 天與＋3 天兩點，邊界（剛好 `retentionPeriod`、剛好＋2 天）沒有測。
- 每小時名額只看一次重啟；跨過一小時的名額輪替沒有測（整輪不到 15 分鐘）。
- `RowsRejectedOnIngestion` 在持續丟資料 15 分鐘以上時會不會 firing 沒有測（只丟一批）。
- 寫入都帶 `Content-Type: text/plain`；其他 Content-Type 沒有測。
