# Prometheus Retention 阻塞分析

啟動 log 出現 WAL 修復訊息、資料超過 retention 卻沒被刪時，這頁說明事情的先後、log 怎麼讀、怎麼處置。

**WAL 損毀本身不是 retention 停住的原因。**刪除清單由 `reloadBlocks` 呼叫 `blocksToDelete` 取得[^p3-rb-blocks-to-delete][^p251-rb-blocks-to-delete]，`reloadBlocks` 的註解寫明它不碰 head[^p3-rb-reloadblocks-nohead][^p251-rb-reloadblocks-nohead]。這頁討論的停住路徑有：reload 停止或失敗、沒有新 block，以及第 4 章的三種情況。判斷表與 metric 的陷阱在[Retention 不前進時怎麼判斷](../architecture/prometheus.md#retention-diagnosis)，實驗數字在[Prometheus Rule 信任邊際](prometheus-trust.md)，這頁只補它們沒有的部分。<span class="at-chip at-ev-code">讀碼</span>

!!! info "範圍與限制"
    原始碼參考釘在 v3.13.5 與 v2.51.2；上游狀態另查 v3.13.6、v3.16.0、v3.17.0-rc.0 與 main，查詢日期 2026-12-05。實驗在單機 Docker、固定大小的 tmpfs 上跑，驗證機制與順序，秒數與大小不能直接套用。範圍是 server mode 的 TSDB。**沒有涵蓋：**out-of-order 的 WBL 修復、Agent mode、WAL replay 的記憶體尖峰。沒有查原因的地方會直接寫出來。

<span class="at-chip at-ev-tested">實測</span> 公開 lab 量到　<span class="at-chip at-ev-code">讀碼</span> 由原始碼確認　<span class="at-chip at-ev-upstream">社群</span> 上游 issue 或 PR 的回報　<span class="at-chip at-ev-inferred">推算</span> 由讀碼的結果算出，沒有實測

## 1. 連鎖過程

這一章的連鎖與下面的兩條路徑在 Prometheus 內部經過哪幾段、先後順序，畫在[架構頁的案例](../architecture/prometheus.md#cases)。

1. **寫入中途失敗。**一筆紀錄跨頁時 flush 失敗，已進 buffer 的部分留下、其餘被丟棄；原始碼的 TODO 註明這個缺陷。讀取時，紀錄序列不合會回傳 `unexpected full record` 或 `unexpected first record`；`Reader` 的讀取迴圈呼叫這個檢查[^p3-rb-reader-validate][^p251-rb-reader-validate]。
    - 機制：<span class="at-chip at-ev-code">讀碼</span>[^p3-rb-wal-todo][^p251-rb-wal-todo][^p3-rb-unexpected-full][^p3-rb-unexpected-first]
    - 磁碟寫滿再重啟：2.51.2、3.13.5 的 log 各計到 3 行 `unexpected full record`<span class="at-chip at-ev-tested">實測</span>[^exp-prom-disk-logs]。`EVIDENCE.md` 寫 2.55.1、3.15.1 印的是 `unexpected first record`，只有文字，沒有計數[^exp-prom-storage]
2. **釋放空間後 checkpoint 失敗。**`Compact` 先把 Head 寫成 block 並 reload（retention 在這裡執行），之後才 `truncateWAL`；`Checkpoint` 失敗時，`truncateWAL` 回傳錯誤，不會執行 `Truncate`。
    - 順序與截斷條件：<span class="at-chip at-ev-code">讀碼</span>[^p3-rb-compact-order][^p3-compacthead-reload][^p3-wal-truncate-call]
    - log 出現 `create checkpoint` 與 `WAL truncation in Compact` 各 2 行：<span class="at-chip at-ev-tested">實測</span>[^exp-prom-disk-logs]
    - 這個錯誤每 2 小時重複：<span class="at-chip at-ev-upstream">社群</span>[#13027](https://github.com/prometheus/prometheus/issues/13027)
3. **WAL 持續長大。**實驗中釋放空間 18 分鐘後，WAL 從 83MB 長到 135MB。<span class="at-chip at-ev-tested">實測</span>[^exp-prom-disk-logs][^exp-prom-storage]
    - 設了 `retention.size` 時，WAL 與 Head chunk 都算進用量，block 可能被提早刪除：<span class="at-chip at-ev-code">讀碼</span>[^p3-size-retention-wal][^p3-head-size]
    - 舊 WAL 一直沒被截斷：<span class="at-chip at-ev-upstream">社群</span>[#13152](https://github.com/prometheus/prometheus/issues/13152)
4. **重啟。**先 reload 再 replay WAL，replay 遇到損毀就走修復（第 2 章）。<span class="at-chip at-ev-code">讀碼</span>[^p3-rb-open-reload][^p251-rb-open-reload]

Retention 停住有兩條路徑，條件不同，用 `reloads_total` 與 `compactions_failed_total` 分辨[^exp-prom-storage]。時間表與兩條路徑的並排比較見[磁碟被 compaction 用完：reload 真的會停](prometheus-trust.md#compaction-reload)，這裡只列原因：

| | 磁碟突然寫滿 | 空間被 compaction 用完 |
|---|---|---|
| reload | 正常 | 停止 |
| 原因 | WAL 與 rule 寫入失敗，block 數不變；time retention 以最新 block 的 `MaxTime` 為基準（block 依 `MaxTime` 由新到舊排序）[^p3-time-retention][^p3-rb-sort-newest]，沒有新 block，基準就不動 | `dbAppender.Commit` 不論成功或失敗，只要 `head.compactable()` 就送 compaction 訊號[^p3-rb-commit-signal]，`DB.run` 每一圈重建 reload 的計時器[^p3-rb-run-timer][^p251-rb-run-timer]，計時到不了。實驗的 alert（定義在[`meta-rules.yml`](https://github.com/HahaSula/alert-trust/blob/main/lab/prometheus/config/meta-rules.yml)）第一次 firing：`M_WalWriteFailed`（`increase(prometheus_tsdb_wal_writes_failed_total[5m]) > 0`，沒有 `for`）在 360s／370s；`M_ReloadStalled`（`increase(prometheus_tsdb_reloads_total[5m]) == 0`，`for: 3m`）在 565s／575s，這是 alert 的時間，不是 reload 停止的時間。由定義倒推，最後一次 reload 約在 85s／95s（倒推值，不是直接量到，誤差是 evaluation 與 scrape 的間隔），所以 reload 停止後 WAL 還有一段時間寫得進去，之後也失敗[^exp-prom-storage][^exp-prom-diskgap-freed] |
| 證據 | <span class="at-chip at-ev-tested">實測</span>[^exp-prom-storage]　<span class="at-chip at-ev-code">讀碼</span> | <span class="at-chip at-ev-tested">實測</span>[^exp-prom-diskgap-freed]　<span class="at-chip at-ev-code">讀碼</span> |

## 2. 啟動時看到 WAL 修復的 log，可以判斷什麼

修復訊息依序有五行，兩個版本都是；格式是訊息樣板，`…` 是會變的值。

```text
msg="Encountered WAL read error, attempting repair" err="…"   # Warn，db.go 的 open()
msg="Starting corruption repair" segment=… offset=…           # Warn，wlog.Repair
msg="Deleting all segments newer than corrupted segment" segment=…
msg="Rewrite corrupted segment" segment=…
msg="Successfully repaired WAL"                               # Info，db.go 的 open()
```

五行的來源：[^p3-rb-open-repair-warn][^p3-rb-repair-start][^p3-rb-repair-delete][^p3-rb-repair-rewrite][^p3-rb-open-repaired]（v2.51.2：[^p251-rb-open-repair-warn][^p251-rb-repair-start][^p251-rb-repair-delete][^p251-rb-repair-rewrite][^p251-rb-open-repaired]）。<span class="at-chip at-ev-code">讀碼</span>公開 lab 的磁碟寫滿再重啟實驗，只計了第 1、2、5 行，各出現 1 次；第 3、4 行沒有計。<span class="at-chip at-ev-tested">實測</span>[^exp-prom-disk-logs]

- **印第 1、5 行並呼叫 `wal.Repair` 的，是 `db.go` 裡的 `open()`**：`head.Init` 回傳錯誤、且不是 WBL 錯誤時走這一處。`head.Init` 排在 `db.reload()` 之後。`open()` 也對 WBL 呼叫 `Repair`，那時第 1 行是 `Encountered WBL read error`。這些 log 沒有顯示損毀發生的時間，要查之前的 log（第 3 章）。<span class="at-chip at-ev-code">讀碼</span>[^p3-rb-open-repair-warn][^p251-rb-open-repair-warn][^p3-rb-open-wbl-warn][^p251-rb-open-wbl-warn]
- **啟動時先 reload，再 replay WAL。**`open()` 先呼叫 `db.reload()`，失敗就直接回傳錯誤，之後才 `head.Init`（replay）。所以看到修復訊息，代表這次啟動的 reload 成功；reload 包含一次 retention 評估[^p3-rb-reloadblocks-doc]，但評估過不等於有刪，要看 block 的時間。<span class="at-chip at-ev-code">讀碼</span>[^p3-rb-open-reload][^p251-rb-open-reload]
- **修復會丟資料。**損毀 segment 之後的 segment 全部刪除[^p3-rb-repair-delete][^p251-rb-repair-delete]，損毀 segment 重寫時，讀到損毀點的 offset 就停[^p3-rb-repair-offset][^p251-rb-repair-offset]；原始碼註解寫「discards all data after the corruption」[^p3-rb-repair-doc][^p251-rb-repair-doc]。`Repair` 列出並刪除的是 WAL 目錄裡的 segment[^p3-rb-repair-start]。丟了多少筆沒有量。<span class="at-chip at-ev-code">讀碼</span>
- **缺最後一行，代表修復沒完成。**`Repair` 回傳錯誤時，`open()` 回傳 `repair corrupted WAL: …`，不印第 5 行；`main` 回傳 `opening storage failed: …`。lab 裡的修復都成功，沒有量到失敗的情況。<span class="at-chip at-ev-code">讀碼</span>[^p3-rb-open-repaired][^p3-rb-log-open-storage]
- **`err` 含 `backfill checkpoint`，是 checkpoint 的 `loadWAL` 失敗時加上的前綴。**原始碼註解寫損毀的 checkpoint 是 hard error、需要人工介入。`Repair` 怎麼處理這種情況沒有查。<span class="at-chip at-ev-code">讀碼</span>[^p3-rb-cp-hard-error][^p251-rb-cp-hard-error]

## 3. 要查的 log

要看起因，把範圍拉到重啟之前。樣式裡每個字串都能對到印它的那一行；`no space left` 是作業系統的錯誤文字，不是 Prometheus 的訊息，出處是 lab 的 log。

```bash
grep -E 'no space left|write to WAL|Scrape commit failed|compaction failed|WAL truncation in Compact|create checkpoint|unexpected (full|first) record|reloadBlocks|corrupted block|Failed to read meta.json|Deleting obsolete block|Head compaction took longer|Encountered WAL read error|Starting corruption repair|Deleting all segments newer|Rewrite corrupted segment|Successfully repaired WAL|backfill checkpoint|opening storage failed' prometheus.log
```

| 看到什麼 | 代表什麼 | 出處 |
|---|---|---|
| `no space left`、`write to WAL`、`Scrape commit failed` | WAL 寫入因空間不足失敗；lab 用寫滿磁碟重現 | <span class="at-chip at-ev-code">讀碼</span>[^p3-rb-log-write-wal][^p3-rb-log-scrape-commit]；<span class="at-chip at-ev-tested">實測</span>[^exp-prom-disk-logs] |
| `compaction failed` | `DB.run` 的 compaction 失敗，錯誤內容在 `err`。`compact head` 是 `compactHead` 失敗的外層包裝，裡面可能是 `persist head block`、`reloadBlocks blocks` 或 `head memory truncate`[^p3-compacthead-reload][^p3-rb-compact-order][^p251-rb-compact-order]；若同時 `reloads_total` 停止，是第 1 章的第二條路徑。實驗 log 在 3.13.5 計到 18 行 `persist head block`，2.51.2 是 0 行，原因沒有查 | <span class="at-chip at-ev-code">讀碼</span>[^p3-log-compaction-failed][^p251-rb-log-compaction-failed]；<span class="at-chip at-ev-tested">實測</span>[^exp-prom-diskgap-freed] |
| `WAL truncation in Compact` | `truncateWAL` 回錯，WAL 沒有截斷；後面接的字串決定是哪一步：`get segment range`、`next segment`、`create checkpoint`（checkpoint 失敗，其後的 `read segments` 是讀 segment 失敗）。`WAL truncation in Compact defer` 是 `Compact` 結束時再呼叫一次 `truncateWAL` 的變體，同一個樣式也會命中 | <span class="at-chip at-ev-code">讀碼</span>[^p3-log-wal-trunc-compact][^p3-rb-trunc-segrange][^p3-rb-trunc-nextseg][^p3-log-checkpoint][^p3-rb-checkpoint-read-segments][^p3-rb-trunc-defer]（v2.51.2：[^p251-rb-log-wal-trunc][^p251-rb-trunc-segrange][^p251-rb-trunc-nextseg][^p251-rb-log-checkpoint][^p251-rb-checkpoint-read-segments][^p251-rb-trunc-defer]）；實驗涵蓋的是 `create checkpoint` 失敗：<span class="at-chip at-ev-tested">實測</span>[^exp-prom-disk-logs] |
| `unexpected full record`、`unexpected first record` | 半筆寫入。2.51.2、3.13.5 的實驗 log 計到 full，`EVIDENCE.md` 寫 2.55.1、3.15.1 印 first，訊息取決於紀錄序列怎麼不合，告警不要依賴文字 | <span class="at-chip at-ev-code">讀碼</span>[^p3-rb-unexpected-full][^p3-rb-unexpected-first][^p3-rb-reader-validate]；<span class="at-chip at-ev-tested">實測</span> full 見[^exp-prom-disk-logs]；first 只見於 `EVIDENCE.md` 的文字[^exp-prom-storage] |
| `reloadBlocks`（Error，`DB.run` 印的那一行）、`corrupted block` | reload 失敗。有 corrupted block 且沒有已載入的 child 時，`reloadBlocks` 在 `deleteBlocks` 之前回傳錯誤，這一次不會刪 block | <span class="at-chip at-ev-code">讀碼</span>[^p3-log-reloadblocks][^p3-log-corrupted][^p3-reload-corrupted][^p251-rb-log-reloadblocks][^p251-rb-log-corrupted][^p251-rb-reload-corrupted] |
| `reloadBlocks` 的其他命中 | 樣式的 `reloadBlocks` 也會命中 `Failed to read meta.json … during reloadBlocks. Skipping`（略過，不是失敗，見第 4 章）、`Overlapping blocks found during reloadBlocks`（Warn）、`compact head: reloadBlocks blocks:`（`compactHead` 裡的 reload 失敗，外層是 `compact head`） | <span class="at-chip at-ev-code">讀碼</span>[^p3-rb-compact-order][^p3-rb-log-meta][^p3-rb-overlap-warn][^p3-compacthead-reload][^p251-rb-overlap-warn] |
| `Failed to read meta.json` | 見第 4 章第三種 | <span class="at-chip at-ev-code">讀碼</span>[^p3-rb-log-meta][^p251-rb-log-meta] |
| `Deleting obsolete block` 長時間沒出現 | 沒有 block 被刪。compaction 取代舊 block 時也印這行，所以出現這行不代表 retention 正常 | <span class="at-chip at-ev-code">讀碼</span>[^p3-rb-log-obsolete][^p3-rb-parents-deletable][^p251-rb-log-obsolete] |
| `Head compaction took longer` | 一次 Head compaction 的耗時超過 block 時間範圍，訊息自己寫「falling behind」 | <span class="at-chip at-ev-code">讀碼</span>[^p3-rb-log-head-slow][^p251-rb-log-head-slow] |
| `opening storage failed` | `open()` 回傳錯誤時，`main` 回傳這個訊息（例如 reload 失敗或修復失敗，見第 2 章） | <span class="at-chip at-ev-code">讀碼</span>[^p3-rb-log-open-storage][^p251-rb-log-open-storage] |
| 修復五行、`backfill checkpoint` | 見第 2 章 | <span class="at-chip at-ev-code">讀碼</span> |

## 4. 判斷表沒有列的三種情況

### 只設 `retention.size`，time retention 停用

- **原因：**v2.51.2 在 time 與 size 旗標都沒設時才套預設值 15d[^p251-rb-retention-default][^p251-rb-retention-15d]。v3.13.5 同樣是旗標都沒設才套 15d[^p3-rb-retention-default][^p3-rb-retention-15d]；設定檔的 `retention:` 區段（`TSDBConfig` 的 `Retention` 欄位[^p3-rb-retention-yaml]）解析前會先清成 0，只寫 `size` 時 time 是 0[^p3-rb-retention-section]，這個值再成為 `RetentionDuration`[^p3-rb-retention-from-config]。
- **後果：**time 為 0 時 `BeyondTimeRetention` 不標記任何 block[^p3-time-retention][^p251-rb-time-retention]。
- **確認：**`prometheus_tsdb_retention_limit_seconds` 是 0：這個 metric 由 `RetentionDuration` 設定[^p3-rb-retention-metric-name][^p251-rb-retention-metric-name][^p3-rb-retention-metric][^p251-rb-retention-metric]。
- 證據：<span class="at-chip at-ev-code">讀碼</span>

### 晚刪在一個 block 的範圍內是預期

- **原因：**只能整個 block 刪；block 的 `MaxTime` 比最新 block 早 retention 以上才進刪除清單，3.13.5 是 `>=`，2.51.2 是 `>`；block 依 `MaxTime` 由新到舊排序，排第一的是最新的[^p3-time-retention][^p251-rb-time-retention][^p3-rb-sort-newest][^p251-rb-sort-newest]。
- **範圍：**block 範圍的上限是 min(retention 的 10%, 31d)；compaction 的層級從最小 block 時間（預設 2h）起、每級 ×3，超過上限的層級被去掉。上限來自隱藏旗標 `--storage.tsdb.max-block-duration`，沒設時才用上面的算法[^p3-rb-maxblock][^p251-rb-maxblock][^p3-rb-ranges-cap][^p251-rb-ranges-cap][^p3-rb-minblock-flag][^p251-rb-minblock-flag][^p3-rb-maxblock-flag][^p251-rb-maxblock-flag]。
- **例子：**retention 15d，上限 36h，層級是 2h、6h、18h，最大 block 18h。最舊資料可以比 retention 多約 18h，再加最新 block 到現在之間還在 Head 的時間。
- 證據：<span class="at-chip at-ev-code">讀碼</span>；例子的算術是<span class="at-chip at-ev-inferred">推算</span>，沒有實測。

### `meta.json` 讀不到的 block 被略過

- **原因：**`openBlocks` 讀不到 `meta.json` 就 `continue`，這個 block 不在載入清單裡，retention 看不到它[^p3-rb-log-meta][^p251-rb-log-meta]。
- **特徵：**這一步沒有回傳錯誤；`reloads_failures_total` 只在 `reloadBlocks` 回傳錯誤時增加[^p3-rb-reloads-failed][^p251-rb-reloads-failed][^p3-rb-reloads-failed-name][^p251-rb-reloads-failed-name]。log 會印 `Failed to read meta.json … Skipping`。
- **沒有查的：**有沒有其他程式清理這種 block。確認時用 `du` 對照 block 目錄與載入的 block 數。
- 證據：<span class="at-chip at-ev-code">讀碼</span>

## 5. 處置

### 恢復

- **先釋放或擴充空間。**兩條路徑都從空間不足開始。實測：釋放空間後寫入立刻恢復。<span class="at-chip at-ev-tested">實測</span>[^exp-prom-storage]
- **空間被 compaction 用完：釋放後 reload 自己恢復，沒有重啟。**diskgap 的釋放階段，`reloads_total` 每 5 分鐘平均約 4 次，和釋放前的基準（約 4.2）相近，2.51.2 與 3.13.5 相同。<span class="at-chip at-ev-tested">實測</span>[^exp-prom-diskgap-freed]
    - Retention 在 reload 裡執行，reload 恢復後它才有機會執行；恢復所需時間沒有量。<span class="at-chip at-ev-code">讀碼</span>[^p3-rb-blocks-to-delete]
    - 這個實驗沒有檢查 WAL 是否已損毀；log 若已有 `create checkpoint` 失敗，照下一條處理。
- **log 已出現 `create checkpoint` 失敗：釋放空間不會修 WAL，要重啟。**3.13.5 的實驗釋放 18 分鐘後 WAL 是 135MB，重啟後回到 40MB<span class="at-chip at-ev-tested">實測</span>[^exp-prom-disk-logs]；`wal_corruptions_total` 在釋放後仍是 0、重啟後是 1，只見於 `EVIDENCE.md` 的表[^exp-prom-storage]。`WAL truncation in Compact` 的其他原因（`get segment range`、`next segment`）沒有試，釋放空間後會不會自己恢復沒有實測。
    - 這個錯誤每 2 小時重複，下一次 checkpoint 還會失敗：<span class="at-chip at-ev-upstream">社群</span>[#13027](https://github.com/prometheus/prometheus/issues/13027)
- **重啟的代價：**修復丟掉損毀點之後的 WAL 紀錄（第 2 章），丟了多少筆沒有量。<span class="at-chip at-ev-code">讀碼</span>[^p3-rb-repair-delete]

### 不要做的事

- **不要只手動刪單一 segment。**社群回報只刪損毀的那個 segment，啟動會失敗：`opening storage failed: get segment range: segments are not sequential`。<span class="at-chip at-ev-upstream">社群</span>[#13027](https://github.com/prometheus/prometheus/issues/13027)　原始碼裡 `listSegments` 在 segment 編號不連續時回傳 `segments are not sequential`，`Repair` 也先呼叫它。<span class="at-chip at-ev-code">讀碼</span>[^p3-rb-segments-seq][^p3-rb-repair-start]
- **`retention.size` 不要貼近磁碟容量。**用量包含 WAL 與 Head chunk[^p3-size-retention-wal]，而且由 `reloadBlocks` 呼叫的刪除清單計算[^p3-time-retention][^p3-rb-blocks-to-delete]；compaction 先寫新 block，reload 後才刪舊 block[^p3-compacthead-reload]，WAL 在 Head 落成 block 之後才截斷[^p3-rb-compact-order]，所以這兩處用量都是先升後降。<span class="at-chip at-ev-code">讀碼</span>另有社群回報：`retention.size` 設成約 90% 磁碟的實例，WAL 佔滿了磁碟；issue 內容沒有指出設定是原因。<span class="at-chip at-ev-upstream">社群</span>[#12882](https://github.com/prometheus/prometheus/issues/12882)　安全比例沒有實測。

## 6. 上游狀態

查詢日期：2026-12-05（`gh api`，issue 與 PR 的 state、merged 日期、tag 內的原始碼與 changelog）。

| 問題 | 修正 | 狀態 | 對 server mode 的影響 |
|---|---|---|---|
| WAL 半筆寫入 | [#13027](https://github.com/prometheus/prometheus/issues/13027)、[#13152](https://github.com/prometheus/prometheus/issues/13152)、[#12882](https://github.com/prometheus/prometheus/issues/12882) 都是 open | `wlog.go` 的 TODO 在 v3.13.6、v3.16.0、v3.17.0-rc.0 與 main（683552c）都還在[^p3-rb-v3136-wal-todo][^p3-rb-v3160-wal-todo][^p3-rb-v3170rc0-wal-todo][^p3-rb-main-wal-todo] | 升級是否避免沒有實測，TODO 仍在這些版本；見[WAL 半筆寫入：升級也修不好](prometheus-trust.md#wal) |
| Agent mode 的 WAL 損毀 | [PR #19700](https://github.com/prometheus/prometheus/pull/19700)，2026-09-16 merged | v3.15.0 的 changelog 列出 | 只改 `tsdb/agent`；PR 描述寫明不處理 #13027 的半頁寫入，server mode 用不到 |
| checkpoint 讀到損毀時 `wal_corruptions_total` 不增加 | commit `b04c10f8e`（[PR #19858](https://github.com/prometheus/prometheus/pull/19858)），2026-09-29 merged | v3.16.0 起；v3.16.0 的 `head.go` 已改檢查 `wlog.CorruptionErr`[^p3-rb-v3160-cp-corruption]，v3.15.1、v3.13.6、v3.13.5、v2.51.2 仍檢查 `chunks.CorruptionErr`[^p3-rb-v3151-cp-corruption][^p3-rb-v3136-cp-corruption][^p3-checkpoint-fail][^p251-rb-log-checkpoint] | 讀碼：v3.16.0 的 checkpoint 那一處檢查的是 `wlog.CorruptionErr`；這個 metric 在 3.16 以上的實際行為沒有實測 |
| Reload timer 被重置 | [PR #20161](https://github.com/prometheus/prometheus/pull/20161)，2026-10-26 merged | v3.17.0-rc.0（預發布）改用常駐 ticker[^p3-rb-v3170rc0-ticker]；v3.16.0 與 v3.13.6 仍是每圈 `time.After`[^p3-rb-v3160-run-timer][^p3-rb-v3136-run-timer] | PR 描述的情境是關閉 auto-compaction；修正版本沒有實測。磁碟突然寫滿時 reload 本來正常，沒有被餓死，這個修正預期沒有影響（未實測）。見[Reload timer：修的是什麼](prometheus-trust.md#reload-timer) |
