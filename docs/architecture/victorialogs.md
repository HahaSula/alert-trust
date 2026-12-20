# VictoriaLogs 架構

VictoriaLogs 是 log 的儲存與查詢。Log rule 由 vmalert 評估（`type: vlogs`），狀態寫到 VictoriaMetrics，所以 **log 告警同時依賴 VictoriaLogs 和 VictoriaMetrics**。

以 v1.53.0 與實驗結果為準；這一頁的內部細節主要來自故障注入，原始碼只讀了和 rule 相關的部分。

```mermaid
flowchart LR
  A[App] --> VA[vlagent<br>磁碟 buffer]
  VA --> I[vlinsert]
  I --> S1[vlstorage 1]
  I --> S2[vlstorage 2]
  Q[vlselect] --> S1
  Q --> S2
  R[vmalert type: vlogs] --> Q
  R -->|狀態| VM[VictoriaMetrics]
```

## Single 與 cluster

| 項目 | Single | Cluster |
|---|---|---|
| 元件 | 一個行程 | `vlinsert`、`vlselect`、`vlstorage`，同一個執行檔 |
| Replication | 交給磁碟層 | **沒有**，只做 sharding |
| 缺節點時查詢 | 不存在這個狀態 | **預設回 502**，可用 `allow_partial_response=1` 改成 partial（502 實測[^exp-vm-vl]；partial 讀碼[^vl-select-502]） |

同樣是 cluster，VictoriaMetrics 和 VictoriaLogs 的預設行為相反：VictoriaMetrics 給不完整的答案，VictoriaLogs 不給答案。同一份 alert 設計不能直接套用兩邊。

## 寫入 {#ingest}

- Cluster 停 1 台 vlstorage 時，vlinsert 仍回 200，把資料轉送到剩下的節點；之後是否全部查得到，lab 沒有逐筆核對。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-vl-reachable]
- 全部 vlstorage 停時，vlinsert 每秒重試、資料留在記憶體[^vl-insert-retry]；緩衝上限與停多久會丟資料沒有測。<span class="at-chip at-ev-code">讀碼</span>
- Single 唯讀時寫入回 429（shipper 看得到），但 rule 不報錯，新 log 查不到。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-vl] 什麼時候切唯讀、cluster 的 vlinsert 遇到唯讀的 vlstorage 怎麼做，見[磁碟空間與唯讀](#disk-space)的「唯讀時寫入端看到什麼」。
- Content-Type 錯誤時 ingestion 回 200，`vl_rows_ingested_total` 卻維持 0：不帶 header 可以收，`application/x-www-form-urlencoded`（Python urllib 的預設）收不到。`vl_http_requests_total` 照樣增加，所以「有請求、沒收進」可以當規則。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-vl][^exp-vm-vl-ingested]
- vlinsert 的 `vl_insert_remote_is_reachable` 只在真的要寫資料到某台 vlstorage、而且失敗時才變 0[^vl-insert-disable]；一條 stream 的前 1000 行固定寫到同一台[^vl-insert-route]。Stream 少時，停掉的那台可能沒有資料要寫，這個 metric 就一直是 1。查詢端的 `vl_select_remote_send_errors_total` 每次查詢失敗都會增加[^vl-select-send-errors]。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-vl-reachable]

## 磁碟空間與唯讀 {#disk-space}

**兩條規則**

[`rules/victoriametrics/meta.yml`](https://github.com/HahaSula/alert-trust/blob/main/rules/victoriametrics/meta.yml) 有兩條只看可用空間的規則，不看空間是誰用掉的：

```promql
# MetaVLDiskSpaceLow（for: 5m，warning）
vl_free_disk_space_bytes / vl_total_disk_space_bytes < 0.2

# MetaVLReadOnlySoon（for: 5m，critical）
(vl_free_disk_space_bytes / vl_total_disk_space_bytes < 0.2)
  and (predict_linear(vl_free_disk_space_bytes[6h], 4 * 3600) < 10000000)
  and (max_over_time(vl_free_disk_space_bytes[5m] offset 1h))
```

- `MetaVLDiskSpaceLow`：可用空間 ÷ 總量低於 20%。
- `MetaVLReadOnlySoon`：三個條件同時成立——同一個比值低於 20%；照最近 6 小時的資料，4 小時後的可用空間低於唯讀門檻的預設值 10000000；1 小時前的 5 分鐘內有這個 series 的資料。第三個條件只看有沒有資料，它的值不影響結果。
- 趨勢那條的寫法和 VictoriaMetrics 的 `MetaVMReadOnlySoon` 相同，和 node-mixin 的比較、`predict_linear` 的行為見 [VictoriaMetrics 那一頁](victoriametrics.md#vmstorage-free-space)；不同的是門檻寫死在算式裡（見下面的「唯讀門檻」）。

切唯讀之後響的是 `MetaVLReadOnly`（`max(vl_storage_is_read_only) == 1`，`for: 15s`）。

**三個 metric**

- `vl_free_disk_space_bytes`[^vl-free-disk]、`vl_total_disk_space_bytes`[^vl-metric-total-disk]、`vl_storage_is_read_only`[^vl-metric-is-read-only] 都只有 `path` 一個 label。<span class="at-chip at-ev-code">讀碼</span>
- Linux 上可用空間是 statfs 的 `Bavail × Bsize`[^vl-fs-bavail]，總量是 `Blocks × Bsize`[^vl-fs-blocks]；可用空間的值有 2 秒的快取[^vl-fs-cache-2s]。<span class="at-chip at-ev-code">讀碼</span>
- 官方的 metric 說明：可用空間要對照 `-storage.minFreeDiskSpaceBytes` 看[^vl-doc-metrics-free-desc]；`vl_total_disk_space_bytes` 是拿來和可用空間一起算使用率的[^vl-doc-metrics-total]；`vl_storage_is_read_only` 在可用空間低於門檻時自動變成 1[^vl-doc-metrics-readonly-desc]。<span class="at-chip at-ev-doc">文件</span>
- 最新的 v1.56.0 這幾行還在：兩個 metric[^vl-latest-metric-total-disk][^vl-latest-metric-is-read-only]、門檻的預設值[^vl-latest-flag-minfree]與比較[^vl-latest-isreadonly-cmp]。<span class="at-chip at-ev-code">讀碼</span>

**唯讀門檻**

- `-storage.minFreeDiskSpaceBytes` 預設 10e6（10MB）[^vl-flag-minfree]；VictoriaMetrics 是 100MB（見 [VictoriaMetrics 那一頁](victoriametrics.md#vmstorage-disk)）。<span class="at-chip at-ev-code">讀碼</span>
- 判斷是「可用空間 < 門檻」，每次問的時候現算，沒有緩衝區間[^vl-storage-isreadonly-cmp]。<span class="at-chip at-ev-code">讀碼</span> lab 裡第一次讀到唯讀的那一筆可用 9965568 bytes，前一筆 10006528 bytes。<span class="at-chip at-ev-tested">實測</span>[^exp-vl-freespace]
- **VL 沒有輸出門檻的 metric。**`/metrics` 只有 `flag{name="storage.minFreeDiskSpaceBytes", value="…", is_set="…"} 1` 這一行[^vl-flagmetric-print]，數值在 label 裡，不能拿來比大小。<span class="at-chip at-ev-code">讀碼</span> lab 的 `/metrics` 裡這一行是 `flag{name="storage.minFreeDiskSpaceBytes", value="10000000", is_set="false"} 1`，名稱含 disk、space、read_only 的只有上面三個 metric。<span class="at-chip at-ev-tested">實測</span>[^exp-vl-freespace]
- 所以 `MetaVLReadOnlySoon` 把 10000000 寫死在算式裡，改了這個 flag 就要跟著改規則。<span class="at-chip at-ev-code">讀碼</span>[^vl-flag-minfree][^vl-flagmetric-print] VictoriaMetrics 那條比的是 `vm_free_disk_space_limit_bytes`，不用改（見 [VictoriaMetrics 那一頁](victoriametrics.md#vmstorage-free-space)）。

**20% 從哪裡來**

- 官方文件建議資料目錄至少留 20% 可用空間（single[^vl-doc-capacity-20pct]、cluster 的 vlstorage[^vl-doc-cluster-20pct]），太少時寫入與查詢都會明顯變慢，因為新的小 part 沒辦法合併成大 part[^vl-doc-capacity-slowdown]。<span class="at-chip at-ev-doc">文件</span>
- `vl_total_disk_space_bytes` 是 v1.29.0（2025-08-22）加的[^vl-chlog-total-disk][^vl-chlog-total-disk-ver][^vl-chlog-total-disk-date]。<span class="at-chip at-ev-doc">文件</span>

**官方的 `DiskRunsOutOfSpace`**

- 算式是「VL 自己的資料量 ÷（可用空間 + VL 自己的資料量）> 0.8」[^vl-rule-disk][^vl-rule-disk-expr1][^vl-rule-disk-expr2][^vl-rule-disk-expr3][^vl-rule-disk-expr4]、`for: 30m`[^vl-rule-disk-for]，不是整顆磁碟的使用率。<span class="at-chip at-ev-code">讀碼</span>
- 空間被別的東西佔掉時，這個比值不會升高：lab 從觀測端起來到切唯讀，比值只有 4.091e-05～0.0054，算式 360 次查詢都沒有結果。<span class="at-chip at-ev-tested">實測</span>[^exp-vl-freespace] 空間是被 VL 自己的資料用掉時，比值會先超過 0.8。<span class="at-chip at-ev-inferred">推論</span>（從算式推的，lab 沒有這個情境）
- v1.53.0 的 `deployment/docker/rules/` 底下的規則檔裡，用到 `vl_free_disk_space_bytes` 的只有這一條[^vl-rule-disk-expr2]；沒有一條用到 `vl_total_disk_space_bytes` 或 `vl_storage_is_read_only`。<span class="at-chip at-ev-code">讀碼</span> 最新的 v1.56.0 裡分母的那一行還在[^vl-latest-rule-disk-expr2]。<span class="at-chip at-ev-code">讀碼</span>

**依用量刪舊資料的兩個 flag**

- `-retention.maxDiskSpaceUsageBytes`[^vl-ret-flag-bytes]、`-retention.maxDiskUsagePercent`[^vl-ret-flag-percent] 比的是 VL 自己各 partition 的資料量加總[^vl-ret-sum-parts]，而且至少留最後兩天的 partition[^vl-ret-keep-two]。<span class="at-chip at-ev-code">讀碼</span>
- 官方文件說：用量是定期檢查的，兩次檢查之間磁碟可能滿，這時 VL 切成唯讀，沒辦法照設定刪資料[^vl-doc-retention-readonly]；所以要留夠可用空間，不要讓它進唯讀[^vl-doc-retention-reserve]。<span class="at-chip at-ev-doc">文件</span>
- 這兩個 flag 不會因為別的東西佔掉空間而刪資料。<span class="at-chip at-ev-inferred">推論</span>（從比的對象推的[^vl-ret-sum-parts]）

**唯讀時寫入端看到什麼**

- Single：寫入前先檢查是不是唯讀[^vl-jsonline-canwrite][^vl-vlstorage-canwrite]，是的話回 429[^vl-vlstorage-429]。<span class="at-chip at-ev-code">讀碼</span> lab 唯讀後的 300 秒寫入都回 429（301 筆），內容是 `cannot add rows into storage in read-only mode; the storage can be in read-only mode because of lack of free disk space at -storageDataPath=/vl`。<span class="at-chip at-ev-tested">實測</span>[^exp-vl-freespace] 這和[寫入](#ingest)那一節的「Single 唯讀時寫入回 429」是同一件事。
- Cluster：vlinsert 自己不擋用戶端（不是本機儲存時一律可以寫[^vl-vlstorage-canwrite-nonlocal]）；vlstorage 收到 vlinsert 送來的資料時檢查唯讀[^vl-internalinsert-canwrite]，回 429 給 vlinsert。vlinsert 收到非 2xx 就把那個節點停用 10 秒[^vl-netinsert-disable-10s]，把這批資料改送其他節點[^vl-netinsert-reroute-log]。全部節點都不可用時每秒重試[^vl-insert-retry]，重試被取消時才丟掉這批資料並寫 error log[^vl-netinsert-drop]。<span class="at-chip at-ev-code">讀碼</span>（cluster 沒有實測）

**實測**

條件：VictoriaLogs single v1.53.0；`/vl` 是 200MB 的 tmpfs（`vl_total_disk_space_bytes` 209715200）；`-storage.minFreeDiskSpaceBytes` 用預設值；空間是另一個容器寫檔佔掉的；觀測端 vmagent、vmalert、VictoriaMetrics v1.155.0，`scrape_interval` 15s、規則的 group `interval` 15s；秒數是 monotonic；只跑一輪，約 100.1 分。同一輪另外載入兩條只給實驗用的對照規則：`LabVLReadOnlySoonNoHistory`（和 `MetaVLReadOnlySoon` 一樣，但沒有「1 小時前有資料」那個條件）、`LabVLReadOnlyRecent`（`max_over_time(vl_storage_is_read_only[2m]) == 1`，沒有 `for`）。<span class="at-chip at-ev-tested">實測</span>[^exp-vl-freespace]

| 情境 | 結果 | 證據 |
|---|---|---|
| 可用空間平平地停在約 15%（比值 0.1500）約 3661.9 秒 | `MetaVLDiskSpaceLow` 在觀測端起來後約 56.1 秒 pending、約 356.1 秒 firing，之後到刪檔一直 firing。`MetaVLReadOnlySoon` 733 筆取樣都沒有出現 | <span class="at-chip at-ev-tested">實測</span>[^exp-vl-freespace] |
| 同一段，「1 小時前有資料」的條件 | 觀測端起來後 3600 秒內，`MetaVLReadOnlySoon` 的算式 240 次查詢都沒有結果；這個條件在約 3541.9 秒第一次有結果。對照規則 `LabVLReadOnlySoonNoHistory` 在約 66.1～256.1 秒之間 pending 三段（21 筆取樣），沒有到 firing；那段 `predict_linear(vl_free_disk_space_bytes[6h], 4 * 3600)` 最低到 −8.689e+07（觀測端剛開始只有幾個點時，VL 自己的空間起伏被外推成 4 小時後低於 10MB） | <span class="at-chip at-ev-tested">實測</span>[^exp-vl-freespace] |
| 每 90 秒多佔 1MiB（20 次） | 開始後約 1730.2 秒切唯讀（可用 9965568 bytes，前一筆 10006528 bytes）。`MetaVLReadOnlySoon` 約 909.2 秒 pending、約 1194.2 秒 firing，**比切唯讀早約 536 秒**。對照規則約 904.2 秒 pending、約 1189.2 秒 firing；兩條的算式都在約 883.1 秒第一次有結果，差的 5 秒是取樣間隔 | <span class="at-chip at-ev-tested">實測</span>[^exp-vl-freespace] |
| 唯讀後維持 300 秒（不寫也不刪） | `vl_storage_is_read_only` 一直是 1，沒有切回 0（刪檔前可用 9895936 bytes）。寫入都回 429（301 筆）。`MetaVLReadOnly` 切唯讀後約 64 秒 pending、約 79 秒 firing；`LabVLReadOnlyRecent` 約 59 秒直接 firing。兩條新規則在唯讀期間都維持 firing | <span class="at-chip at-ev-tested">實測</span>[^exp-vl-freespace] |
| 刪掉佔空間的檔 | 從 `rm` 結束起算約 2.3 秒切回可寫，約 1.6 秒寫入回到 200；`MetaVLDiskSpaceLow`、`MetaVLReadOnlySoon`、`MetaVLReadOnly` 約 78.6 秒解除，之後沒有再出現；`LabVLReadOnlyRecent` 約 163.6 秒才解除。整輪收到 2xx 的 5695 筆讀回時都在 | <span class="at-chip at-ev-tested">實測</span>[^exp-vl-freespace] |
| 官方 `DiskRunsOutOfSpace` 的算式（觀測端起來到切唯讀，360 次查詢） | 0 次有結果；大於號左邊的比值只有 4.091e-05～0.0054 | <span class="at-chip at-ev-tested">實測</span>[^exp-vl-freespace] |
| 三個時間點（觀測端起來、開始減少、唯讀後維持結束）的 `/metrics` | 名稱含 error、drop、reject、discard、read_only、insert、ingest 的 35 個 series 裡，值有變的只有 `vl_bytes_ingested_total`、`vl_rows_ingested_total`、`vl_insert_flush_duration_seconds*` 與 `vl_storage_is_read_only`；`vl_rows_ingested_total` 在唯讀期間沒有增加。這三個時間點比下來，沒有看到跟著 429 增加的計數 | <span class="at-chip at-ev-tested">實測</span>[^exp-vl-freespace] |

- 可用空間低於 20% 但沒有在減少的一個多小時裡，只有 warning 的 `MetaVLDiskSpaceLow` 響。「1 小時前有資料」這個條件拿掉了開頭只有幾個點時的 pending（對照規則有），空間持續減少時沒有讓 firing 明顯變晚（差 5 秒，是取樣間隔）。<span class="at-chip at-ev-tested">實測</span>[^exp-vl-freespace]
- 和 VictoriaMetrics 的同一個實驗比，對照規則開頭的 pending 比較久、分成三段（那邊是一段 15 筆取樣，見 [VictoriaMetrics 那一頁](victoriametrics.md#vmstorage-free-space)）。<span class="at-chip at-ev-tested">實測</span>[^exp-vl-freespace][^exp-vm-freespace] 原因可能是 VL 的可用空間起伏比較大（這一段 30531584～31449088 bytes）。<span class="at-chip at-ev-inferred">推論</span>
- 這一輪刪檔後約 63 秒，`MetaVLRowsNotIngested` 出現過 pending（唯讀期間有寫入請求、沒有列被收進去）。這不是事先寫定要驗證的項目，只是這一輪看到的。<span class="at-chip at-ev-tested">實測</span>[^exp-vl-freespace]

**另一種「已經唯讀」的寫法**

`LabVLReadOnlyRecent` 用 `max_over_time(vl_storage_is_read_only[2m]) == 1`、沒有 `for`：最近 2 分鐘內唯讀過就響，短暫切回可寫時不會解除。同一輪裡比 `MetaVLReadOnly` 早約 20 秒 firing（約 59 秒對約 79 秒），代價是空間回來後晚約 85 秒解除（約 163.6 秒對約 78.6 秒）。<span class="at-chip at-ev-tested">實測</span>[^exp-vl-freespace] 正式跑沒有量到來回切換，所以 `meta.yml` 沒有換成這個寫法。

**限制**

- 只跑一輪、只有一種減少的速度（每 90 秒 1MiB），前面有約 61 分鐘是平的；「早約 536 秒」是這組條件下的數字。磁碟只有 200MB，空間是別的容器佔掉的。<span class="at-chip at-ev-tested">實測</span>[^exp-vl-freespace]
- 只有 single；cluster 的 vlinsert 改送其他節點、用戶端看不到錯誤是讀碼，沒有實測。<span class="at-chip at-ev-code">讀碼</span>[^vl-vlstorage-canwrite-nonlocal][^vl-netinsert-reroute-log]
- 門檻 10000000 寫死在 `MetaVLReadOnlySoon` 裡，改了 `-storage.minFreeDiskSpaceBytes` 要跟著改；lab 沒有測改過 flag 的情況。<span class="at-chip at-ev-code">讀碼</span>[^vl-flag-minfree][^vl-flagmetric-print]
- 空間掉得很快時兩條都來不及：從 20% 掉到唯讀門檻的時間比 `for: 5m` 短，兩條都不會在唯讀之前 firing，只剩切唯讀之後的 `MetaVLReadOnly`。<span class="at-chip at-ev-inferred">推論</span>（從算式）
- v1.29.0 之前沒有 `vl_total_disk_space_bytes`[^vl-chlog-total-disk][^vl-chlog-total-disk-ver]。<span class="at-chip at-ev-doc">文件</span> 這時兩條規則的比值沒有資料，所以沒有結果，也不報錯。<span class="at-chip at-ev-inferred">推論</span>（從算式）
- 「1 小時前有資料」這個條件的代價：這個 series 出現後的第一個小時，`MetaVLReadOnlySoon` 沒有結果，那段時間只有 `MetaVLDiskSpaceLow` 與 `MetaVLReadOnly`。lab 裡這個條件在觀測端起來後約 3541.9 秒才第一次有結果。<span class="at-chip at-ev-tested">實測</span>[^exp-vl-freespace] 新裝的 VictoriaLogs、`job`／`instance` label 換了、觀測端中斷超過 1 小時之後，都是這種情況。<span class="at-chip at-ev-inferred">推論</span>（從算式）
- 門檻附近來回切換時：唯讀的判斷每次現算、沒有緩衝區間[^vl-storage-isreadonly-cmp]，VL 自己的寫入讓可用空間有起伏，所以 `vl_storage_is_read_only` 可能在 1 與 0 之間來回，來回時 `MetaVLReadOnly` 的 `for: 15s` 會重新計時。<span class="at-chip at-ev-inferred">推論</span> 正式跑唯讀後的 300 秒裡切換 0 次，沒有量到這種情況。<span class="at-chip at-ev-tested">實測</span>[^exp-vl-freespace] 試跑看到過一次切回可寫再唯讀，正式跑沒有重現（見 [lab 的 README](https://github.com/HahaSula/alert-trust/blob/main/lab/vm/vl-freespace/README.md)）。
- VL 自己的大型 merge 會不會讓這兩條誤報、`for: 5m` 夠不夠，沒有正式環境的資料。<span class="at-chip at-ev-inferred">推論</span>
- 磁碟很小時：預設門檻 10MB，總量小於 50MB 時門檻比 20% 還高，會先切唯讀才低於 20%，兩條規則在唯讀之前都不會響。<span class="at-chip at-ev-inferred">推論</span>（從算式與預設值算的[^vl-flag-minfree]）

## Log rule 的視窗 {#log-rule-window}

沒有寫 `_time` 的 log rule，vmalert 預設只查 `[ts − interval, ts]`，視窗**不重疊**，而 `ts` 已經減掉 `eval_delay`。

- Log 延遲 `L ≤ eval_delay` 時保證涵蓋；`L > eval_delay + interval` 時事件必定漏掉，而且事後查得到。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-vl]
- 查詢故障期間的事件不會補判；改用較長的 `_time` 視窗，恢復後才能抓到。<span class="at-chip at-ev-inferred">推論</span>（lab 沒有測 vlselect 停）
- 帶 `for` 的 log rule 要注意資料密度：視窗常常是空的時候，pending 會一直被刪除。<span class="at-chip at-ev-inferred">推論</span>[^vma-vlogs-window]（lab 的 log rule 都沒有 `for`）
- `* | stats count()` 在沒有 log 時仍回傳 0，不能當 canary；要加 `filter c:>0`。<span class="at-chip at-ev-tested">實測</span>[^exp-vm-vl]

對應的時間條件見[信任契約](../contracts.md#vl-log-delay)。
