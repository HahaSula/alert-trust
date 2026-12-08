# VictoriaMetrics single：磁碟快滿、滿了的時候

**回答什麼**：VictoriaMetrics single 的可用空間低於 `-storage.minFreeDiskSpaceBytes` 時多快切成唯讀、寫入回什麼、空間回來後多快恢復、唯讀那段的寫入事後查不查得到；可用空間到 0 時，「先唯讀、再到 0」與「寫入正常時一下子到 0」各會不會 panic、空間還是 0 時能不能再啟動；官方三條磁碟規則（`DiskRunsOutOfSpaceIn3Days`、`NodeBecomesReadonlyIn3Days`、`DiskRunsOutOfSpace`）的算式與 repo 的 `rules/victoriametrics/meta.yml` 裡 `MetaStorageReadOnly`、`MetaTargetDown`、`MetaVMUncleanShutdown` 在這些情況下的反應。實驗參考：`exp-vm-disk`（`catalog/refs.d/vm-disk.yaml`）。

**結論**（VictoriaMetrics single、vmagent、vmalert v1.155.0；`-retentionPeriod=1d`，其餘預設，`-storage.minFreeDiskSpaceBytes` 是 100000000；`/storage` 是 200MB 的 tmpfs；牆上時間，跨過時鐘跳動的短秒數不採用，見「限制」；每個情境一次）：

| 情境 | 結果 |
|---|---|
| K1 切唯讀（可用空間比門檻少約 10MB） | 約 1–2 秒內切成唯讀（沒有跨過時鐘跳動的量測：K3 的 log 約 1.1 秒、取樣約 2.0 秒，K4 的 log 約 1.1 秒；K1 量到的 4.4／5.0 秒跨過一次跳動，不採用；`vm_storage_is_read_only` = 1；log 是一行 warn：`switching the storage at /storage to read-only mode…`）；之後寫入**每一筆回 HTTP 503**（`…cannot store metrics: the storage is in read-only mode; check -storage.minFreeDiskSpaceBytes…`），約 116 秒內 99 筆；查詢照常回 200；容器一直 running；觀測端 `MetaStorageReadOnly` 約 61.5 秒 pending、約 79.8 秒 firing |
| K2 恢復（刪檔，可用空間回到約 209MB） | 約 0.4–1.2 秒切回可寫，約 1.3 秒寫入回 204；唯讀時被拒絕的 99 筆事後 export 裡 0 筆（寫入端不重送就是不見），收到成功回應卻查不到的 0 筆；`MetaStorageReadOnly` 約 63.5 秒解除 |
| K3 先唯讀、約 30 秒後再寫到 0 | 可用空間 0 的約 120 秒內容器一直 running，log 只有 warn（沒有 error、panic），查詢 200、寫入全部 503；放空間後約 2.1 秒寫入恢復 |
| K4 寫入正常時一下子寫到 0 | 約 1.1 秒 log 先寫切唯讀，約 1.9 秒 **panic**：`FATAL: cannot flush buffered data to file ".../metaindex.bin": … no space left on device`，容器結束、ExitCode 2；dd 開始前已經回 204 的 13 筆（每 1 秒一筆；牆上約 11.5 秒，期間沒有時鐘跳動）加上 dd 之後回 204 的 1 筆事後都不見；觀測端 `up` 約 54 秒變 0、`MetaTargetDown` 約 87 秒 pending |
| K4 (a) 空間仍是 0 時再啟動 | **起得來**：running、`/health` 200、`vm_storage_is_read_only` 1、寫入 503、查詢 200；`vm_app_prev_shutdown_unclean` 1，`MetaVMUncleanShutdown` 啟動後約 77 秒 firing |
| K4 (b) 刪檔 | (a) 已經起來，沒有再啟動；約 2.0 秒切回可寫，約 2.2 秒寫入回 204 |
| 官方三條磁碟規則的算式 | 唯讀前、唯讀期間、恢復後都**沒有結果**；`NodeBecomesReadonlyIn3Days` 的分子（可用空間 − 門檻）唯讀後在觀測端變成負的（約 −1e+07），式子最後的 `> 0` 濾掉；只有可用空間是 0 時，`DiskRunsOutOfSpace` 的比值是 1 而有結果（K4 容器結束後沒有資料，也沒有結果） |

- 唯讀不是錯誤等級：log 是 warn，寫入端看到的是 503，查詢照常。要知道「現在已經唯讀」只能看 `vm_storage_is_read_only`（例如 `MetaStorageReadOnly`），官方三條規則都沒有直接看它。
- 「先唯讀、再到 0」這次撐過約 120 秒；「寫入正常時一下子到 0」約 2 秒就 panic，已經回 204 的最後 13 筆（約 11.5 秒）寫入不見，量級和 `lab/vm/crash/` 的 kill -9（每回 14–21 筆、每 0.5 秒一筆，約 7–10.5 秒）相近。panic 前約 0.8 秒 log 已經切唯讀，但每 0.5 秒的 `/metrics` 取樣沒有讀到 1。
- 空間還是 0 時重新啟動會直接進唯讀，不會再 panic；這時 `MetaTargetDown` 解除、`MetaStorageReadOnly` 接著響。

## 怎麼跑

需要 Docker（compose v2）與 host 上的 python3（只用標準函式庫）。Host port 20120–20123，compose project `at-vm-disk`。

```bash
cd lab/vm/disk
python3 run.py readonly                        # K0＋K1＋K2，約 6 分鐘
python3 run.py zero                            # K0＋K3＋K4，約 11 分鐘
python3 summarize.py > results/run-YYYYMMDD.md
```

兩輪分開跑、一次只跑一輪。腳本結束時 `docker compose down -v`（tmpfs volume 一起清掉）；中斷時手動跑 `docker compose -p at-vm-disk down -v`。

| 服務 | 映像 | port | 說明 |
|---|---|---|---|
| `vm` | `victoriametrics/victoria-metrics:v1.155.0` | 20120 | 被測的；`-storageDataPath=/storage -retentionPeriod=1d`，其餘預設；`/storage` 是 named volume `storage`（tmpfs，`size=200m`）；`mem_limit` 384m |
| `filler` | `python:3.12.7-alpine` | — | `sleep infinity`；同一個 `storage` volume 掛在 `/storage`，用 `docker compose exec filler dd` 寫檔或 `rm` 刪檔控制可用空間；整輪不停 |
| `vm-obs` | `victoriametrics/victoria-metrics:v1.155.0` | 20121 | 觀測端的儲存 |
| `vmagent-obs` | `victoriametrics/vmagent:v1.155.0` | 20122 | `scrape_interval` 15s 抓 `vm`（job `victoriametrics`），寫進 `vm-obs` |
| `vmalert-obs` | `victoriametrics/vmalert:v1.155.0` | 20123 | 查 `vm-obs`，`-notifier.blackhole`；唯讀掛 repo 的 `rules/victoriametrics/meta.yml` |

| 代號 | 做什麼 |
|---|---|
| K0 | 暖機 120 秒；開頭用 `filler` 寫 10MiB、看 `vm` 的 `vm_free_disk_space_bytes` 有沒有跟著少，再刪掉（確認兩個容器看到同一個檔案系統）；記版本、`-storage.minFreeDiskSpaceBytes`、容器與 host 的時間差、`vmalert-obs` 的 group 與 rule |
| K1 | `filler` 用 `dd` 寫一個檔，讓可用空間比門檻少約 10MB，維持約 120 秒 |
| K2 | 刪掉那個檔，觀察約 90 秒；最後 `/api/v1/export` 讀回整輪的 `disk_probe` |
| K3 | 和 K1 一樣先切唯讀，約 30 秒後再用 `dd` 寫到 `No space left on device`，維持約 120 秒；刪掉所有佔空間的檔，觀察約 60 秒 |
| K4 | 可用空間在門檻以上、寫入正常時，`dd` 一次寫到沒有空間，維持約 120 秒；容器結束時 (a) 空間仍是 0 時 `docker compose start vm` 一次、等 30 秒，(b) 刪檔（容器沒有在跑才再 start），觀察約 120 秒；最後 export |

取樣：整輪每 1 秒用 `POST /api/v1/import/prometheus` 寫一筆 `disk_probe`（時間戳用 host 的現在、值用序號，每一筆都記 HTTP 狀態碼，連不上記 null，不重送）；每 5 秒記 `vm` 的 `/metrics`（`vm_free_disk_space_bytes`、`vm_free_disk_space_limit_bytes`、`vm_total_disk_space_bytes`、`vm_storage_is_read_only`、`vm_app_prev_shutdown_unclean`）、`vm` 容器的狀態與 `ExitCode`、`filler` 看到的可用空間、對 `vm` 的查詢 `count(disk_probe)`、`vm-obs` 的 `up{job="victoriametrics"}` 與 `vm_storage_is_read_only`、`vmalert-obs` 的 `/api/v1/alerts`；佔空間與放空間前後約 40–60 秒另外每 0.5 秒讀 `vm_storage_is_read_only`。每 15 秒對 `vm-obs` 做官方三條磁碟規則算式的 instant 查詢（`rules-official.yml`，照抄 v1.155.0 的 `deployment/docker/rules/alerts-single-node.yml` 第 12–67 行），另查去掉最後比較的版本與 `NodeBecomesReadonlyIn3Days` 的分子；只評估算式，不看 `for`。`vm` 的 log 在每個情境結束時讀，記各等級行數與非 info 的行。

## 結果

完整的表與逐筆變化在 `results/run-20261208.md`（由 `summarize.py` 從 `results/disk-readonly.jsonl`、`results/disk-zero.jsonl` 產生）。

## 限制

- 只測 single；cluster 的 vmstorage 唯讀時 vminsert 的反應見 `lab/vm/faults/`，vmstorage 寫到 0 沒有測。
- 磁碟是 200MB 的 tmpfs，門檻 100MB 佔了一半。官方用比例或「幾天後用完」算的規則（例如 `DiskRunsOutOfSpace` 的 80%）在這麼小、寫入這麼少（每秒 1 筆）的磁碟上的數值不代表正式環境，這裡只記「有沒有結果」。
- 空間是 `filler` 寫的檔佔掉的，不是 VictoriaMetrics 自己的資料長大；放空間時可用空間一下子回到約 209MB，剛好高出門檻一點點時的行為（有沒有緩衝區間）沒有測。
- 每個情境只做一次。K4 panic 的是哪一段寫入取決於寫滿時剛好在做什麼（這次是 in-memory part 寫成檔時的 `metaindex.bin`），其他路徑沒有測；K3 撐過的 120 秒裡沒有出現需要寫磁碟的背景 merge。
- 只測 `/api/v1/import/prometheus`；remote write 與 vmagent 收到 503 後的重送沒有測。這裡的寫入端不重送，所以唯讀期間的資料直接不見。
- 時鐘：容器與 host 的牆上時間差不到 1 秒（`Date` 標頭與帶 `latency_offset=1ms` 的 `time()` 約 −0.2 到 −0.5 秒）。
- 這台機器（Docker Desktop on WSL2）的牆上時鐘每 30 秒左右跳一次，淨往前約 3.3 秒（容器時鐘的一般限制見 `lab/vm/README.md`）。從相鄰兩筆寫入的時間戳看得到兩種：單純往前（差約 +4.33 秒；readonly 7 次、zero 12 次），先往回、緊接著往前（差約 −3.2 秒接 +12.8 秒，往回約 4.2 秒、往前約 7.6 秒；readonly 3 次、zero 6 次，另有 1 次在輪的最後只看到往回）。所有秒數都是牆上時間；結果檔開頭列出兩種跳動的次數，30 秒以內的秒數起點到終點之間有任何一種跳動就加註次數與淨秒數。K1 的切唯讀、第一個 503、最後一筆成功寫入（約 4.0–5.0 秒）與 K3「第一次 dd 開始後約 30 秒寫滿」各跨過一次跳動（淨約 +3.3 秒）；K2、K3、K4 其他 0.4–5.5 秒的量測與 K4 不見的那 13 筆（約 11.5 秒）沒有跨過。長秒數（alert 的 pending／firing、`up` 變 0…）每 30 秒左右多算約 3 秒（約一成），只代表量級。
- `vm-obs` 的資料比 `vm` 晚：`scrape_interval` 15s，加上預設查詢的 `-search.latencyOffset` 30s；觀測端的秒數包含這段延遲。
