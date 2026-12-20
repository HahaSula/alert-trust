# VictoriaLogs single：可用空間低於 20%、慢慢減少到唯讀的時候

**回答什麼**：`rules/victoriametrics/meta.yml` 的兩條可用空間規則不管空間是誰佔掉的，只看 `vl_free_disk_space_bytes ÷ vl_total_disk_space_bytes` 與 `predict_linear(vl_free_disk_space_bytes[6h], 4 * 3600)`：`MetaVLDiskSpaceLow`（低於 20%，`for: 5m`，warning）與 `MetaVLReadOnlySoon`（低於 20%，而且照最近 6 小時的速度 4 小時內會低於 10000000，而且 1 小時前的 5 分鐘內有這個 series 的資料，`for: 5m`，critical）。另外看切唯讀之後的 `MetaVLReadOnly`（`max(vl_storage_is_read_only) == 1`，`for: 15s`）。這個 lab 看空間被別的東西佔掉時：可用空間平平地停在約 15% 的一個多小時裡各條規則有什麼反應、空間持續減少時 `MetaVLReadOnlySoon` 能不能在切唯讀之前 firing、在唯讀門檻附近停 300 秒時唯讀狀態會不會來回切換、寫入回什麼、空間回來後會不會解除。同一輪另外載入兩條對照組（`rules-variants.yml`，不是建議使用的規則）：沒有「1 小時前有資料」條件的 `LabVLReadOnlySoonNoHistory`，以及最近 2 分鐘內唯讀過就響的 `LabVLReadOnlyRecent`（`max_over_time(vl_storage_is_read_only[2m]) == 1`，沒有 `for`）。同時看官方 `DiskRunsOutOfSpace` 的算式有沒有結果。實驗參考：`exp-vl-freespace`（`catalog/refs.d/vl-freespace.yaml`，13 條假設在正式跑之前寫定，判定在結果檔結尾）。

**結論**（VictoriaLogs v1.53.0 single；vmagent、vmalert、觀測端 VictoriaMetrics v1.155.0；`-retentionPeriod=1d`，`-storage.minFreeDiskSpaceBytes` 用預設值；`/vl` 是 200MB 的 tmpfs；秒數都是 monotonic；只跑一輪，約 100.1 分）：

| 情境 | 結果 |
|---|---|
| F0 起始 | 總量 209715200 bytes；佔空間後可用 31449088 bytes，比值 0.1500。`/metrics` 的 flag 是 `flag{name="storage.minFreeDiskSpaceBytes", value="10000000", is_set="false"} 1`（預設值 10MB），沒有 `vl_max_disk_space_usage_bytes`，也沒有門檻的 metric。vmalert-obs 載入 4 個 group、28 條 rule，health 都是 ok |
| F1 可用空間不動約 3661.9 秒 | `MetaVLDiskSpaceLow` T0 後約 56.1 秒 pending、約 356.1 秒 firing，之後到刪檔一直 firing。`MetaVLReadOnlySoon` 733 筆取樣都沒有、算式 245 次查詢都沒有結果。對照組 `LabVLReadOnlySoonNoHistory` 在 T0 後約 66.1～256.1 秒之間 pending 三段（21 筆取樣），沒有到 firing：那段 `predict_linear` 最低到 −8.689e+07，觀測端剛開始只有幾個點時，vl 自己的空間起伏就被外推成 4 小時後低於 10MB。歷史條件在 T0 後約 3541.9 秒第一次有結果 |
| F2 每 90 秒多寫 1MiB | 寫 20 次，F2 開始後約 1730.2 秒切唯讀（可用 9965568 bytes，前一筆讀取 10006528 bytes）；`MetaVLReadOnlySoon` 約 909.2 秒 pending、約 1194.2 秒 firing，**比切唯讀早約 536 秒**；對照組約 904.2 秒 pending、約 1189.2 秒 firing，兩條的算式都在約 883.1 秒第一次有結果，差的 5 秒是取樣的間隔 |
| 唯讀後維持 300 秒（filler 不寫也不刪） | 唯讀狀態**一直是 1，沒有來回切換**（試跑在同樣的位置切換了 2 次，見「限制」）。寫入全部回 429（301 筆），內容是 `cannot add rows into storage in read-only mode; the storage can be in read-only mode because of lack of free disk space at -storageDataPath=/vl`。`MetaVLReadOnly` 切唯讀後約 64 秒 pending、約 79 秒 firing；`LabVLReadOnlyRecent` 約 59 秒直接 firing。兩條新規則與對照組都是 firing |
| F3 刪檔 | 約 2.3 秒切回可寫，約 1.6 秒寫入回 200；`MetaVLDiskSpaceLow`、`MetaVLReadOnlySoon`、`MetaVLReadOnly` 刪檔後約 78.6 秒解除（`LabVLReadOnlySoonNoHistory` 約 73.6 秒，`LabVLReadOnlyRecent` 約 163.6 秒），之後沒有再出現；收到 2xx 的 5695 筆讀回時都在，非 2xx 的 302 筆都不在 |
| 官方 `DiskRunsOutOfSpace` | T0 到切唯讀 360 次查詢都沒有結果；大於號左邊的比值只有 4.091e-05～0.0054，離 0.8 很遠：它比的是 VL 自己的資料量 |
| 三個時間點的 `/metrics` | 名稱含 error、drop、reject、discard、read_only、insert、ingest 的 35 個 series 裡，值有變的只有 `vl_bytes_ingested_total`、`vl_rows_ingested_total`、`vl_insert_flush_duration_seconds*` 與 `vl_storage_is_read_only`；`vl_rows_ingested_total` 在 F2 開始時 3666、維持結束時 5396，唯讀期間沒有增加。只記錄，不下結論 |

- 13 條假設 11 條成立、2 條不成立（見結果檔結尾「假設的判定」）：
  - `g6-readonly-429` 不成立的只有第一筆 429（序號 5397）：它的送出時刻和第一次讀到 `vl_storage_is_read_only` 是 1 的那一筆讀取記到同一個毫秒，不是嚴格的「之後」；其餘 301 筆都在範圍內。
  - `g7-flap-at-threshold` 不成立：這一輪唯讀後 300 秒沒有切回可寫。
- 空間被別的東西佔掉時官方規則看不到；`MetaVLDiskSpaceLow` 約 6 分鐘（pending＋`for: 5m`）firing，`MetaVLReadOnlySoon` 在這組數據比切唯讀早約 9 分鐘 firing。「1 小時前有資料」的條件把資料很少時的 pending 拿掉了，在空間持續減少時沒有讓 firing 變晚（差 5 秒，是取樣間隔）。

## 怎麼跑

需要 Docker（compose v2）與 host 上的 python3（只用標準函式庫）。Host port 20160–20163，compose project `at-vl-freespace`。

```bash
cd lab/vm/vl-freespace
python3 run.py free                            # F0–F3，約 100 分鐘
python3 summarize.py free > results/run-YYYYMMDD.md
```

`python3 run.py pilot` 是短的試跑（F1 4 分鐘、F2 每 20 秒寫 2MiB、唯讀後 90 秒、F3 2 分鐘），結果在 `results/pilot.jsonl`、`results/pilot-20261220.md`，只用來決定正式跑的假設門檻，不引用。

腳本結束時（含中途失敗）`docker compose down -v`（tmpfs volume 一起清掉）；中斷時手動跑 `docker compose -p at-vl-freespace down -v`。

| 服務 | 映像 | port | 說明 |
|---|---|---|---|
| `vl` | `victoriametrics/victoria-logs:v1.53.0` | 20160 | 被測的；`-storageDataPath=/vl -retentionPeriod=1d`，不設 `-storage.minFreeDiskSpaceBytes`；`/vl` 是 named volume `vl`（tmpfs，`size=200m`）；`mem_limit` 384m |
| `filler` | `python:3.12.7-alpine` | — | `sleep infinity`；同一個 `vl` volume 掛在 `/vl`，用 `docker compose exec filler dd` 在 `/vl/lab-fill/` 寫檔或 `rm` 刪檔控制可用空間，不碰 vl 的檔案 |
| `vm-obs` | `victoriametrics/victoria-metrics:v1.155.0` | 20161 | 觀測端的儲存 |
| `vmagent-obs` | `victoriametrics/vmagent:v1.155.0` | 20162 | `scrape_interval` 15s 抓 `vl:9428/metrics`（job `victorialogs`），寫進 `vm-obs` |
| `vmalert-obs` | `victoriametrics/vmalert:v1.155.0` | 20163 | 查 `vm-obs`，`-notifier.blackhole`；唯讀掛 repo 的 `rules/victoriametrics/meta.yml` 與這個 lab 的對照組 `rules-variants.yml`（group `lab-variants`，interval 15s） |

| 代號 | 做什麼 |
|---|---|
| F0 | 先只起 `vl` 與 `filler`；`filler` 用 `dd` 寫一個檔，讓可用空間約是總量的 15%（`filler` 的 `statvfs` 算要寫幾 MiB）；之後才起觀測的三個容器，所以觀測端的第一筆就低於 20%。T0 是觀測的三個容器的 `/health` 都回 200。記版本、flag 那一行、名稱含 disk／space／read_only 的行、`vmalert-obs` 的 group 與 rule |
| F1 | 可用空間不由 filler 改變，一直維持到 `max_over_time(vl_free_disk_space_bytes[5m] offset 1h)` 在 `vm-obs` 第一次有結果（主迴圈每 5 秒查一次），再多 120 秒；上限 T0 後 70 分鐘 |
| F2 | `filler` 每 90 秒寫一個 1MiB 的檔，直到 `vl_storage_is_read_only` 是 1（上限 60 分鐘）；唯讀後再 300 秒（不寫也不刪） |
| F3 | 刪掉 `filler` 寫的所有檔，觀察 300 秒；停止寫入、10 秒後用 `/select/logsql/query` 讀回整輪的序號 |

取樣：整輪每 1 秒（monotonic）`POST /insert/jsonline` 一行 JSON（`src=probe`、帶序號；`_stream_fields=src`、`_msg_field=msg`、`_time_field=_time`，`Content-Type: application/stream+json`；每一筆記 HTTP 狀態碼，不重送）；每 5 秒記 `vl` 的 `/metrics`（`vl_free_disk_space_bytes`、`vl_total_disk_space_bytes`、`vl_storage_is_read_only`、各 `type` 的 `vl_data_size_bytes`）、`filler` 看到的可用空間、`vmalert-obs` 的 `/api/v1/alerts`（每條 alert 的 state 與 `activeAt`，含對照組）；F2、F3 的主迴圈另外每 1 秒讀一次 `vl_storage_is_read_only` 與可用空間。從 T0 起每 15 秒對 `vm-obs` 做 instant 查詢：兩條新規則、`MetaVLReadOnly` 與兩條對照組的算式（從規則檔讀）、比值、`predict_linear(vl_free_disk_space_bytes[6h], 4 * 3600)`、歷史條件、官方 `DiskRunsOutOfSpace` 的算式（`rules-official.yml`，照抄 v1.53.0 的 `deployment/docker/rules/alerts-vlogs.yml` 第 7–22 行）與它大於號左邊的比值；只評估算式，不看 `for`。`vl` 的 `/metrics` 全文在 T0、F2 開始、唯讀後維持結束時各存一份。`vl` 的 log 在最後讀一次。

## 結果

完整的表、逐筆變化與「假設的判定」在 `results/run-20261220.md`（由 `summarize.py` 從 `results/free.jsonl` 產生）。正式跑只跑了一次，沒有重跑。

## 限制

- 磁碟是 200MB 的 tmpfs，空間是別的容器（`filler`）寫的檔佔掉的，不是 VictoriaLogs 自己的資料長大；官方 `DiskRunsOutOfSpace` 用 VL 自己的資料量算，VL 自己的資料長大時它的反應沒有測。
- 只跑一輪；只有 single。cluster 的 vlinsert 遇到唯讀的 vlstorage 時怎麼做沒有測。
- `MetaVLReadOnlySoon` 與對照組裡的 10000000 是 `-storage.minFreeDiskSpaceBytes` 的預設值（flag 那一行 `is_set="false"`）。VL 沒有輸出這個門檻的 metric，改過 flag 時規則要跟著改，這裡沒有測改過 flag 的情況。
- `vl` 自己的寫入讓可用空間有鋸齒狀的起伏：試跑 4 分鐘裡約 0.5MB；正式跑 F1 裡 30531584～31449088 bytes（最大減最小 917504），比同一段 `vl_data_size_bytes` 的增加（約 40KB）大得多，原因沒有查。
- 唯讀狀態會不會在門檻附近來回切換，這一輪和試跑不同：試跑切唯讀約 10 秒後可用空間回到 10260480 bytes、切回可寫 40 秒再唯讀；正式跑 300 秒都是唯讀（刪檔前可用 9895936 bytes）。取決於切唯讀時離門檻多近、vl 自己的寫入與合併剛好怎麼變，兩種情況都可能出現；`MetaVLReadOnly`（`for: 15s`）在試跑那種切換下 90 秒內沒有 firing。
- 只有一種減少的速度（每 90 秒 1MiB，從約 31MB 到 10MB 約 1730 秒），前面有一個多小時是平的，`[6h]` 視窗裡只有約 1.5 小時的資料；「比切唯讀早約 536 秒」是這組條件下的數字。
- 歷史條件的代價：series 出現後的第一個小時 `MetaVLReadOnlySoon` 不會有結果，那段時間只有 `MetaVLDiskSpaceLow`（warning）與切唯讀之後的 `MetaVLReadOnly`。
- 歷史條件第一次有結果在 T0 後約 3541.9 秒（monotonic），同一段牆上時間經過約 3641.6 秒：`offset 1h` 用資料的時間戳（牆上時間），這台機器的牆上時鐘會跳（這一輪往回 136 次、往前 155 次）。排程與所有秒數都用 monotonic。
- `vm-obs` 的資料比 `vl` 晚：`scrape_interval` 15s，加上預設查詢的 `-search.latencyOffset` 30s；alert 的秒數包含這段延遲，取樣每 5 秒一筆（誤差約 ±5 秒）。結果檔 F3 的表從 `rm` 結束起算，「假設的判定」從 `rm` 開始起算，兩者差約 0.4 秒。
- `results/pilot-*` 是試跑，只用來決定門檻、不引用。試跑之後改了腳本：唯讀後維持與 F3 改成 300 秒、加了 `LabVLReadOnlyRecent`、結果檔多了切換與狀態碼各段的列、三個時間點的 `/metrics` 全文與假設的判定；試跑的結果檔沒有重產。
