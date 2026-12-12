# VictoriaMetrics single：可用空間低於 20%、慢慢減少到唯讀的時候

**回答什麼**：`rules/victoriametrics/meta.yml` 的兩條可用空間規則不管空間是誰佔掉的，只看 `vm_free_disk_space_bytes ÷ vm_total_disk_space_bytes` 與 `predict_linear(vm_free_disk_space_bytes[6h], 4 * 3600)`：`MetaVMDiskSpaceLow`（低於 20%，`for: 5m`，warning）與 `MetaVMReadOnlySoon`（低於 20%，而且照最近 6 小時的速度 4 小時內會低於 `vm_free_disk_space_limit_bytes`，而且 1 小時前的 5 分鐘內有這個 series 的資料，`for: 5m`，critical）。這個 lab 看空間被別的東西佔掉時：可用空間平平地停在約 15% 的一個多小時裡兩條各有什麼反應、空間持續減少時 `MetaVMReadOnlySoon` 能不能在切唯讀之前 firing、空間回來後會不會解除；同一輪另外載入一條沒有「1 小時前有資料」條件的對照組（`rules-variants.yml` 的 `LabReadOnlySoonNoHistory`，不是建議使用的規則），看兩種寫法的差別；同時看官方三條磁碟規則（`DiskRunsOutOfSpaceIn3Days`、`NodeBecomesReadonlyIn3Days`、`DiskRunsOutOfSpace`）的算式有沒有結果。實驗參考：`exp-vm-freespace`（`catalog/refs.d/vm-freespace.yaml`）。

**結論**（VictoriaMetrics single、vmagent、vmalert v1.155.0；`-retentionPeriod=1d`、`-storage.minFreeDiskSpaceBytes=10000000`，其餘預設；`/storage` 是 200MB 的 tmpfs；秒數都是 monotonic；只跑一輪，約 96.7 分）：

| 情境 | 結果 |
|---|---|
| F0 起始 | 總量 209715200 bytes、門檻 10000000 bytes（flag `is_set="true"`）；佔空間後可用 31444992 bytes，比值 0.1499；觀測端第一次查得到比值（T0 後約 45 秒）時就已經低於 0.2 |
| F1 可用空間不動約 60.9 分 | `MetaVMDiskSpaceLow` T0 後約 50.6 秒 pending、約 350.6 秒 firing。`MetaVMReadOnlySoon` 731 筆取樣都沒有、算式 244 次查詢都沒有結果。對照組 `LabReadOnlySoonNoHistory` 在 T0 後約 60.6～130.6 秒 pending（15 筆取樣，算式約 60 秒起有結果 5 次），沒有到 firing；T0 後 600 秒起到 F1 結束（611 筆取樣）都沒有。歷史條件 `max_over_time(vm_free_disk_space_bytes[5m] offset 1h)` 在 T0 後約 3531.4 秒第一次有結果 |
| F2 每 90 秒多寫 1MiB | 寫 21 次，F2 開始後約 1803.2 秒切唯讀（可用空間 9179136 bytes）；`MetaVMReadOnlySoon` 約 929.2 秒 pending、約 1214.2 秒 firing，**比切唯讀早約 589 秒**；對照組約 924.2 秒 pending、約 1209.2 秒 firing，兩條的算式都在約 908.6 秒第一次有結果，差的 5 秒是取樣的間隔；`MetaStorageReadOnly` 切唯讀後約 71.0 秒 pending、約 86.0 秒 firing；唯讀期間兩條新規則與對照組都是 firing；寫入唯讀後 503 共 90 筆 |
| F3 刪檔 | 約 1.2 秒切回可寫，約 0.8 秒寫入回 204；`MetaVMDiskSpaceLow`、`MetaVMReadOnlySoon`、`MetaStorageReadOnly` 刪檔後約 70.8 秒解除（對照組約 65.8 秒），之後沒有再出現；收到 204 卻查不到的 0 筆 |
| 官方三條磁碟規則 | T0 到切唯讀之間 364 次查詢：`DiskRunsOutOfSpaceIn3Days`、`DiskRunsOutOfSpace` 0 次有結果；`NodeBecomesReadonlyIn3Days` **1 次**（F2 開始後約 1779 秒，切唯讀前約 24 秒，值 2.59e+05 秒，剛好小於 3 天），唯讀期間 6 次裡又 1 次（1.648e+05）；這條有 `for: 30m`，零星一兩次不會 firing。`DiskRunsOutOfSpace` 的比值只有 0.0016～0.0083，離 0.8 很遠 |

- 空間被別的東西佔掉時，官方三條在唯讀前幾乎看不到；`MetaVMDiskSpaceLow` 約 6 分鐘（pending＋`for: 5m`）firing，`MetaVMReadOnlySoon` 在這組數據比切唯讀早約 10 分鐘 firing。
- 「1 小時前有資料」的條件把資料很少時的 pending 拿掉了（對照組這一輪又出現了一次，和上一版規則的結果相同），在空間持續減少時沒有讓 firing 變晚（差 5 秒，是取樣間隔）。代價見「限制」。

## 怎麼跑

需要 Docker（compose v2）與 host 上的 python3（只用標準函式庫）。Host port 20150–20153，compose project `at-vm-freespace`。

```bash
cd lab/vm/freespace
python3 run.py free                            # F0–F3，約 100 分鐘
python3 summarize.py > results/run-YYYYMMDD.md
```

腳本結束時（含中途失敗）`docker compose down -v`（tmpfs volume 一起清掉）；中斷時手動跑 `docker compose -p at-vm-freespace down -v`。

| 服務 | 映像 | port | 說明 |
|---|---|---|---|
| `vm` | `victoriametrics/victoria-metrics:v1.155.0` | 20150 | 被測的；`-storageDataPath=/storage -retentionPeriod=1d -storage.minFreeDiskSpaceBytes=10000000`；`/storage` 是 named volume `storage`（tmpfs，`size=200m`）；`mem_limit` 384m |
| `filler` | `python:3.12.7-alpine` | — | `sleep infinity`；同一個 `storage` volume 掛在 `/storage`，用 `docker compose exec filler dd` 寫檔或 `rm` 刪檔控制可用空間 |
| `vm-obs` | `victoriametrics/victoria-metrics:v1.155.0` | 20151 | 觀測端的儲存 |
| `vmagent-obs` | `victoriametrics/vmagent:v1.155.0` | 20152 | `scrape_interval` 15s 抓 `vm`（job `victoriametrics`），寫進 `vm-obs` |
| `vmalert-obs` | `victoriametrics/vmalert:v1.155.0` | 20153 | 查 `vm-obs`，`-notifier.blackhole`；唯讀掛 repo 的 `rules/victoriametrics/meta.yml` 與這個 lab 的對照組 `rules-variants.yml`（group `lab-variants`，interval 15s） |

| 代號 | 做什麼 |
|---|---|
| F0 | 先只起 `vm` 與 `filler`；`filler` 用 `dd` 寫一個檔，讓可用空間約是總量的 15%（`filler` 的 `statvfs` 算要寫幾 MiB）；之後才起觀測的三個容器，所以觀測端的第一筆就低於 20%。T0 是觀測的三個容器的 `/health` 都回 200。記版本、flag、四個 metric、容器與 host 的時間差、`vmalert-obs` 的 group 與 rule |
| F1 | 可用空間不動，一直維持到 `max_over_time(vm_free_disk_space_bytes[5m] offset 1h)` 在 `vm-obs` 第一次有結果（主迴圈每 5 秒查一次），再多 120 秒；上限 T0 後 70 分鐘 |
| F2 | `filler` 每 90 秒寫一個 1MiB 的檔，直到 `vm_storage_is_read_only` 是 1（上限 40 分鐘）；唯讀後再 90 秒（不再寫檔） |
| F3 | 刪掉 `filler` 寫的所有檔，觀察 240 秒；停止寫入、10 秒後用 `/api/v1/export` 讀回整輪的 `free_probe` |

取樣：整輪每 1 秒（monotonic）`POST /api/v1/import/prometheus` 一筆 `free_probe`（時間戳用 host 的現在、值用序號，每一筆記 HTTP 狀態碼，不重送）；每 5 秒記 `vm` 的 `/metrics`（`vm_free_disk_space_bytes`、`vm_free_disk_space_limit_bytes`、`vm_total_disk_space_bytes`、`vm_storage_is_read_only`）、`filler` 看到的可用空間、`vmalert-obs` 的 `/api/v1/alerts`（每條 alert 的 state 與 `activeAt`，含對照組）；F2、F3 的主迴圈另外每 1 秒讀一次 `vm_storage_is_read_only`。從 T0 起每 15 秒對 `vm-obs` 做 instant 查詢：兩條新規則與對照組的算式（從規則檔讀）、比值、`predict_linear(vm_free_disk_space_bytes[6h], 4 * 3600)`、`max_over_time(vm_free_disk_space_bytes[5m] offset 1h)`、`vm_free_disk_space_limit_bytes`、官方三條的算式（`rules-official.yml`，和 `lab/vm/disk/` 的同一份，照抄 v1.155.0 的 `deployment/docker/rules/alerts-single-node.yml` 第 12–67 行）、`DiskRunsOutOfSpace` 大於號左邊的比值；只評估算式，不看 `for`。`vm` 的 log 在最後讀一次：各等級行數、切唯讀與切回可寫的行全部留下，唯讀期間每筆寫入一行的 503 warn 只留第一行與總數。

## 結果

完整的表與逐筆變化在 `results/run-20261209.md`（由 `summarize.py` 從 `results/free.jsonl` 產生）。

## 限制

- 門檻：v1.155.0 的 `-storage.minFreeDiskSpaceBytes` 預設是 100MB（`lab/vm/disk/` 沒有設這個 flag，量到 100000000）。這個 lab 的磁碟只有 200MB，用預設值時門檻佔一半，先把可用空間壓到 15% 時 vm 一開始就是唯讀，20% 那條線落在唯讀門檻底下，和一般大小的磁碟相反。所以這裡把門檻設成 10MB，讓兩條線的先後和一般磁碟一樣（先低於 20%，再低於唯讀門檻）。兩條規則比的是 `vm_free_disk_space_limit_bytes` 這個 metric，不是寫死的數字。
- 只有一種減少的速度（每 90 秒 1MiB，從約 31MB 到 10MB 約 30 分鐘），而且前面有一個多小時是平的，`[6h]` 視窗裡只有約 1.5 小時的資料；「比切唯讀早約 589 秒」是這組條件下的數字。減少得更慢（例如幾天才用完）或更快（幾分鐘內寫滿，見 `lab/vm/disk/` 的 K4）都沒有測。只跑一輪。
- 歷史條件的代價：series 出現後的第一個小時 `MetaVMReadOnlySoon` 不會有結果，那段時間只有 `MetaVMDiskSpaceLow`（warning）與切唯讀之後的 `MetaStorageReadOnly`。新裝的 VictoriaMetrics、換了 `job`／`instance` label、或觀測端的資料斷過一小時以上時都是這種情況；這段時間裡空間快速減少，critical 不會先響。
- 歷史條件第一次有結果在 T0 後約 3531.4 秒（monotonic），比 3600 秒早：同一段牆上時間經過約 3635.7 秒。`offset 1h` 用的是資料的時間戳（牆上時間），這台機器的牆上時鐘比 monotonic 走得快（這一輪往回 96 次、往前 124 次），所以用 monotonic 量起來不到 1 小時。
- 磁碟是 200MB 的 tmpfs，空間是 `filler` 寫的檔佔掉的，不是 VictoriaMetrics 自己的資料長大；官方三條用 VM 自己的資料量（`vm_data_size_bytes`）或寫入速度算。`NodeBecomesReadonlyIn3Days` 的 1 次結果出現在可用空間減到離門檻很近時（分子「可用 − 門檻」很小），VM 自己的資料長大時官方規則的反應沒有測。
- 20% 是比例：磁碟很大時 20% 可能是很多空間、離唯讀很遠，磁碟很小時離唯讀很近；這裡只測了 200MB。
- 唯讀前的寫入有 1 筆 503（序號 5460）：它和每 1 秒一次的 `vm_storage_is_read_only` 讀到 1 幾乎同時（`vm` 已經切唯讀、那一次讀取還沒看到）。
- 時鐘：排程與所有秒數都用 monotonic；寫入的時間戳是牆上時間，比對只用值。容器與 host 的牆上時間差不到 1 秒（`Date` 標頭與帶 `latency_offset=1ms` 的 `time()` 約 −0.2 到 −0.9 秒）。
- `vm-obs` 的資料比 `vm` 晚：`scrape_interval` 15s，加上預設查詢的 `-search.latencyOffset` 30s；alert 的秒數包含這段延遲，取樣每 5 秒一筆（誤差約 ±5 秒）。
