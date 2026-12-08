# VictoriaMetrics single：寫入到查得到要多久、kill -9 會丟多少

**回答什麼**：VictoriaMetrics single 收到寫入（回 204）之後多久查得到——用 `/api/v1/export`、帶 `latency_offset=1ms` 的 instant 查詢、預設的 instant 查詢各量一次；正常關閉（SIGTERM）與 kill -9 時，已經回成功的寫入會不會不見、不見多少秒；以及 repo 的 `rules/victoriametrics/meta.yml` 裡 `MetaVMUncleanShutdown`、`MetaVMTooManyRestarts`、`MetaTargetDown` 在這些重啟裡的反應。實驗參考：`exp-vm-crash`（`catalog/refs.d/vm-crash.yaml`）。

**結論**（VictoriaMetrics single、vmagent、vmalert v1.155.0；`-retentionPeriod=1d`，其餘預設：`-inmemoryDataFlushInterval=5s`、`-search.latencyOffset=30s`；C1 (a)(b)(c) 按輪詢次數換算、C3 按筆數換算，其他秒數是牆上時間，見「限制」的時鐘一條）：

| 情境 | 結果 |
|---|---|
| C1 (a) 已存在的 series，export | 回 204 後約 2.8–3.6 秒查得到（中位數 3.0，10 回；1 回跨過時鐘跳動，牆上量到 6.36 秒） |
| C1 (b) 全新的 series，export（從 series 還不存在時就開始查） | 約 9.4–11.8 秒（中位數 9.4，10 回；3 回跨過時鐘跳動，牆上量到 12.8–15.23 秒） |
| C1 (c) 已存在的 series，instant 查詢 `latency_offset=1ms` | 約 3.0–3.6 秒（中位數 3.0，5 回） |
| C1 (d) 已存在的 series，預設的 instant 查詢 | 約 30.39–32.38 秒牆上時間（中位數 31.36，3 回；輪詢 28–30 次、每 1 秒，期間各跨過 1 次時鐘跳動） |
| C2 正常關閉（`docker compose stop`），2 回 | ExitCode 0，`docker compose stop` 約 0.37–0.53 秒；回成功的寫入**0 筆**不見；啟動後 `vm_app_prev_shutdown_unclean` 0 |
| C3 kill -9，5 回 | ExitCode 137；回成功的寫入**每回 14–21 筆不見（中位數 19）**，每 0.5 秒一筆，換算 **7.0–10.5 秒（中位數 9.5）**（牆上時間算出來的 k1 14.2、k5 14.6 秒是跨過時鐘跳動的結果）；不見的都在最後面，中間沒有缺；啟動後 `vm_app_prev_shutdown_unclean` 1 |
| C4 `MetaVMUncleanShutdown` | 第一次 kill 後的啟動約 52 秒 firing，之後每次 kill 都沒有中斷；最後一次啟動後約 651 秒消失；正常關閉後的兩次啟動都沒有響 |
| C4 `MetaVMTooManyRestarts`（`changes(vm_app_start_timestamp[15m]) > 2`） | **第 2 次啟動**（兩次正常關閉之後）約 76 秒就 firing；觀察結束時（最後一次啟動後約 743 秒）還在 |
| C4 `MetaTargetDown` | 7 次重啟都沒有 pending／firing；`vm-obs` 的 `up{job="victoriametrics"}` 整輪沒有一筆是 0（從下 stop／kill 指令到 `/health` 回 200 約 0.89–4.0 秒） |

- 剛寫入的 sample 約 3 秒後才查得到；預設的 instant 查詢再加上 `-search.latencyOffset` 的 30 秒。全新的 series 用 export 要約 9.4 秒，比已存在的 series 長（原因沒有查；輪詢是在 series 還不存在時就開始，推論是查不到的結果被快取）。
- kill -9 丟掉的是最後約 7–10.5 秒內（14–21 筆）、已經回 204 的寫入，量級和 `-inmemoryDataFlushInterval=5s` 再加上寫入到查得到的約 3 秒相近（推論）；正常關閉不丟。
- 連續 kill 時 `vm_app_prev_shutdown_unclean` 一直是 1，`vm-obs` 裡這個值整輪只變化 1 次（0→1）；`MetaVMUncleanShutdown` 分不出幾次 kill，只能看到「最近 600 秒內有過」。
- `MetaVMTooManyRestarts` 在兩次重啟後就 firing，比算式字面的「超過 2 次」早一次（原因沒有查；推論是 series 在 15 分鐘視窗內才出現時，第一個值也算一次變化）。

## 怎麼跑

需要 Docker（compose v2）與 host 上的 python3（只用標準函式庫）。Host port 20110–20113，compose project `at-vm-crash`。

```bash
cd lab/vm/crash
python3 run.py visible                          # C0＋C1，約 7 分鐘
python3 run.py crash                            # C0＋C2＋C3＋C4，約 25 分鐘
python3 summarize.py > results/run-YYYYMMDD.md
```

兩輪分開跑、一次只跑一輪。腳本結束時 `docker compose down -v`；中斷時手動跑 `docker compose -p at-vm-crash down -v`。不呼叫 `/internal/force_flush`。

| 服務 | 映像 | port | 說明 |
|---|---|---|---|
| `vm` | `victoriametrics/victoria-metrics:v1.155.0` | 20110 | 被測的；`-retentionPeriod=1d`，其餘預設；`/storage` 不掛 volume，停掉再啟動用同一個容器；`mem_limit` 384m |
| `vm-obs` | `victoriametrics/victoria-metrics:v1.155.0` | 20111 | 觀測端的儲存 |
| `vmagent-obs` | `victoriametrics/vmagent:v1.155.0` | 20112 | `scrape_interval` 15s 抓 `vm`（job `victoriametrics`），寫進 `vm-obs` |
| `vmalert-obs` | `victoriametrics/vmalert:v1.155.0` | 20113 | 查 `vm-obs`，`-notifier.blackhole`；唯讀掛 repo 的 `rules/victoriametrics/meta.yml`（`MetaTargetDown` 在 group `interval` 15s，`MetaVMUncleanShutdown`、`MetaVMTooManyRestarts` 在 30s 的 group） |

| 代號 | 做什麼 |
|---|---|
| C0 | 暖機 90 秒；記版本、旗標、第一次啟動的 `vm_app_prev_shutdown_unclean`、容器與 host 的時間差、`vmalert-obs` 的 group 與 rule |
| C1 | 每回寫一筆（時間戳用 host 的現在、值用遞增的序號），輪詢到看得到那個值：(a) 已存在的 series、export 每 0.2 秒，10 回；(b) 每回一條全新的 series、export，10 回；(c) instant 查詢 `latency_offset=1ms`，5 回；(d) 預設的 instant 查詢，每 1 秒、最多 90 秒，3 回 |
| C2 | 對一條 series 每 0.5 秒寫一筆，40 秒後 `docker compose stop vm`，寫入在第一次連不上時停止；`docker compose start vm`，等 `/health`，10 秒後 export 讀回；2 回，間隔 30 秒 |
| C3 | 同 C2，改成寫入 40 秒後再隨機等 0–2 秒 `docker kill -s KILL`；5 回，間隔 30 秒 |
| C4 | C3 最後一回啟動後觀察 660 秒（腳本的 sleep；牆上約 743 秒，差的主要是時鐘跳動）；最後用 `vm-obs` 的 export 數 `vm_app_prev_shutdown_unclean`、`vm_app_start_timestamp` 的變化次數 |

取樣：背景每 5 秒讀 `vm` 的 `vm_app_prev_shutdown_unclean`、`vm_app_start_timestamp`，`vm-obs` 的 `up{job="victoriametrics"}`，`vmalert-obs` 的 `/api/v1/alerts`。每一個寫入請求都記 HTTP 狀態碼。

## 結果

完整的表與逐筆變化在 `results/run-20261208.md`（由 `summarize.py` 從 `results/crash-visible.jsonl`、`results/crash-crash.jsonl` 產生）。

## 限制

- 只測 single；cluster 的 vminsert → vmstorage（vmstorage 被 kill 時丟多少、vminsert 的緩衝）沒有測。
- 只測 `/api/v1/import/prometheus`；remote write 與 vmagent 的重送沒有測。這裡的寫入端收到 204 就不再重送，真正的 vmagent 也一樣（它只在失敗時重送），所以 C3 不見的資料不會補回。
- 回數：C1 (a)(b) 各 10 回、(c) 5 回、(d) 3 回；C2 2 回；C3 5 回。流量極低（每 0.5 秒一筆）。
- C1 (b) 的輪詢從 series 還不存在時就開始查同一個條件；如果查詢有快取「查不到」的結果，秒數會比「等一下再第一次查」長。C1 用的都是預設查詢參數（沒有 `nocache`）。
- C1 的秒數解析度約一個輪詢間隔（0.2 秒；(d) 1 秒）；按輪詢次數換算的值不含每次查詢本身的時間（沒跨過時鐘跳動的回合，牆上時間和換算值差不到 0.1 秒）。
- kill 的時間是下 `docker kill` 的時間，指令本身不到 1 秒；C3「換算的秒數」是不見的筆數 × 0.5 秒，不含收到成功回應的最後一筆到 kill 之間不到 0.5 秒的空檔。結果檔另列牆上時間的換算（kill 的時間減去留下的最後一筆的時間戳）當參考。
- 時鐘：容器的牆上時間和 host 差不到 1 秒（`Date` 標頭與帶 `latency_offset=1ms` 的 `time()` 約 −0.6 到 −0.75 秒）；預設的 `time()` 比 host 早約 30 秒（`-search.latencyOffset`）。
- host 的牆上時鐘會跳：從原始取樣看，大約每 30 秒淨往前跳約 3.3 秒（有時單純往前，有時先往回約 4.1 秒、緊接著往前約 7.5 秒），`time.sleep()` 不受影響。`run.py` 的秒數都是牆上時間相減，跨過一次跳動的短秒數會多約 3.4 秒，所以 C1 (a)(b)(c) 改用輪詢次數換算、C3 改用不見的筆數換算；C1 (d) 比的是樣本時間戳與 VM 的現在時間，兩邊都是牆上時鐘，保留牆上時間。C4 的長秒數、每輪時間是牆上時間，約多算一成（660 秒的 sleep 在牆上約 743 秒），只代表量級。結果檔開頭有這一輪的跳動統計。
- 每次停機約 0.89–4.0 秒，短於 `scrape_interval`，`up` 沒有變 0；停機較久（超過 `scrape_interval`）時 `MetaTargetDown` 的反應見 `lab/vm/up/`，這裡沒有測。OOM 沒有測。
