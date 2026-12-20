# 狀態

最後更新：2026-12-20（VictoriaLogs 的可用空間規則：一條規則換成兩條、一個小實驗、架構頁一節、一張卡；MySQL 卡的元件地圖第一版與 36 項監控查詢、兩個新頁；第四輪實驗：每一筆更新的延遲與 `lock_sys` latch 的等待，MariaDB 卡與頁面補上結果）。

## 現況

- GitHub repo `HahaSula/alert-trust`，Pages 由 GitHub Actions 發布。
- 19 張卡（10 個監控與主機元件、9 個資料庫 target）、473 個訊號、631 條規則；`validate.py` 0 錯誤、1 個警告；`--strict` 建置通過。
- 原始碼參考 1787 筆（釘版本與行號），實驗參考多數已換成 `lab/` 的公開結果。

## 已完成

| 項目 | 位置 |
|---|---|
| 元件卡、契約、名詞表、來源與參考制度 | `catalog/` |
| 規則範本（Prometheus、Alertmanager、VM 系列、MySQL、PostgreSQL） | `rules/` |
| 網站：模型、元件卡、內部架構 8 頁、信任契約、計算器、名詞表、Target 怎麼監控、4 篇報告、10 張圖 | `docs/` |
| 覆蓋檢查器（含驗證 lab） | `tools/check_coverage.py`、`lab/coverage/` |
| 唯讀蒐集器 | `tools/collect.py` |
| Claude Code plugin：selfcheck、env-profile、prometheus、victoriametrics、alertmanager、database-targets、policy-lint | `plugins/`、`.claude-plugin/` |
| Lab：metric 名稱、MySQL／MariaDB（HA、效能與故障、SQL 追蹤）、PostgreSQL（HA、效能與故障、SQL 追蹤）、pending 抖動（10 組）、Alertmanager、rule 並行與查詢 slot、VictoriaMetrics／VictoriaLogs、Prometheus（從前身 repo 搬來） | `lab/` |
| 資料庫附錄：從 DB 原始碼到 exporter SQL 到 metric（MySQL／MariaDB、PostgreSQL） | `docs/targets/*-appendix.md` |
| 資料庫 target 依 9 個面向分類，每條範例規則附證據鏈（DB 原始碼、表或變數、exporter 原始碼與 SQL） | `catalog/targets/`、`docs/targets/` |
| MariaDB 的 ASH 缺口與取樣器原型 | `docs/targets/mariadb-ash.md`、`lab/targets/mysql/ash/` |
| Thanos v0.42.5、Grafana Alerting v13.3.0 元件卡、規則、架構頁與小 lab | `catalog/components/`、`rules/thanos/`、`rules/grafana/`、`lab/thanos/`、`lab/grafana/` |
| MySQL／MariaDB 與 PostgreSQL 的 exporter 盲點用 query-exporter 5.2.2 自訂查詢補上（lab 實測） | `queries/query-exporter/`、`lab/targets/*/custom-queries/` |
| 資料庫架構頁：關聯式（MySQL／InnoDB 對照 PostgreSQL） | `docs/architecture/db-relational.md` |
| 資料庫監控模型調查（exporter／內建 endpoint／collector／DB 內歷史／廠商方案）與官方告警規則 | `docs/targets/models.md` |
| Valkey 9.1／Redis 7.2、8 target（redis_exporter v1.97.0）與「記憶體 KV」架構頁，lab 實測 | `catalog/targets/redis_exporter.yaml`、`docs/targets/valkey*.md`、`lab/targets/valkey/` |
| etcd v3.7.3 target（第一張 `model: native`）與「共識（Raft）」架構頁，3 節點 lab 實測三方交叉判斷 | `catalog/targets/etcd.yaml`、`docs/targets/etcd*.md`、`lab/targets/etcd/` |
| TiDB v8.5.8 target（`model: native`，TiDB／TiKV／PD）與「分散式 SQL」架構頁；官方規則 5 類失效實測 | `catalog/targets/tidb.yaml`、`docs/targets/tidb*.md`、`lab/targets/tidb/` |
| YugabyteDB v2026.1.3.0 target（`model: native`），YSQL 與 PostgreSQL 監控對照（postgres_exporter 實測） | `catalog/targets/yugabytedb.yaml`、`docs/targets/yugabytedb*.md`、`lab/targets/yugabytedb/` |
| ClickHouse v26.10.2 target（內建 endpoint＋query-exporter 查 system 表）與「分析型」架構頁，2 副本＋3 Keeper lab | `catalog/targets/clickhouse.yaml`、`docs/targets/clickhouse*.md`、`queries/clickhouse/`、`lab/targets/clickhouse/` |
| MongoDB 8.0.34 target（Percona mongodb_exporter v0.54.0）與「文件型」架構頁，3 成員 replica set lab | `catalog/targets/mongodb_exporter.yaml`、`docs/targets/mongodb*.md`、`lab/targets/mongodb/` |
| 新章「從觸發到通知」：觸發 → notifier → Alertmanager API → dispatcher → aggregation group → receiver 的每一段延遲，`group_wait`／`group_interval`／`repeat_interval` 各一張圖與互動圖、最壞時間公式；lab 量到 repeat 被取整成 ⌈R ÷ G⌉ × G、加入已在響的 group 要等 tick、EndsAt 到期的假 resolved | `docs/architecture/alert-delivery.md`、`lab/alert-delivery/` |
| 盲測（4 個情境，受測者不知道考點、協調者扮演使用者、另一個 agent 依評分標準打分）：45／48，考點 33.5／34。依裁判建議改進：`for` 重置的證據要用 `stale` 模擬（範本 `docs/tools/templates/`）、第一句回答「多久內叫到人」並分列偵測／載入／路由／自我監控（`--notify-within`）、版本未知時不直接建議 `query_offset`、部署模式檢查、單一問題計數、Watchdog 路由、`MetaGroupSlow` 改為每個 group 的比例 | `plugins/core/skills/rule-review/`、`tools/` |
| 版本條件變成正式欄位：訊號 `versions: {min, max}`、rule annotation `alert_trust_min_version`；env 填版本後覆蓋檢查自動判斷不適用，沒填時標「需要回答：版本」 | `tools/`、`catalog/targets/` |
| MySQL 與 MariaDB 拆成兩張卡（各 55 個訊號，各引用自己的原始碼；只在 MariaDB 跑過的 lab 結果，MySQL 卡降為讀碼）；舊網址 `components/mysqld_exporter` 保留轉址頁；九個資料庫的版本差異頁（原始碼）與版本條件；各卡 blind_spots 指向主機卡；新增 10 個飽和訊號 | `catalog/targets/`、`docs/targets/versions/` |
| 一鍵入口 `tools/review.py`，各工具 `--inventory` 共用盤點；路由問題（缺 label、送進空 receiver、critical 不會叫人、inhibit 沒有 `equal`、DMS 路由沒有 Watchdog）；卡片 `key_metrics`／`metrics_any` | `tools/` |
| 盤點工具 `tools/inventory.py`：從 Prometheus／vmagent config、rule 檔、Alertmanager config 建環境模型（每個值標來源），含 Alertmanager 路由與 inhibit；計算錯誤修正（vmagent timeout 截斷、`--baseline` 下限、d = τ、dedup、正規式 job、subquery、沒資料的 rule、exporter 預設期限、`--prom-version`、覆蓋檢查的 Watchdog 歸屬與 `partial`） | `tools/` |
| 資料庫資源對照（連線、執行緒、記憶體池、IO／fsync、複寫 worker、背景工作、CPU）與共用的主機／容器卡（node_exporter、cAdvisor、kube-state-metrics），只讀碼 | `docs/architecture/db-resources.md`、`catalog/components/host.yaml`、`rules/host/` |
| rule-review 改為建議優先：第 0 輪只看檔案就給建議、缺資料用保守假設、每輪最多 3 題但可提前問；工具修正（覆蓋檢查比對 job、`features` 判斷不適用、`fit_contracts --config`、方案 B 可行性、`for` 被 stale 重置的提示、`always_fires`、缺 label 的提問、`validate.py --lint-rules`）；新頁「從哪裡開始」（五階） | `plugins/core/skills/rule-review/`、`tools/`、`docs/tools/start.md` |
| 時間契約複查（原始碼＋promtool 虛擬時鐘測試，Prometheus 3.13.5／2.51.2、VictoriaMetrics）：range-window 一般化為 `(n+k)·I + max(0, d − O)`、新增 `range-window-1sample`、vm-range-window 改為 `(n+k)·I + max(0, L − D)`、resend-endsat 最差情況 `4 × max − P`；各 range 函式需要的 sample 數表；`fit_contracts.py` 依函式判斷 n；視窗要保留語意時（`keep_range`）改給縮短 S、`query_offset`、`anchored` | `docs/contracts.md#range-functions`、`lab/promql-windows/` |
| scrape 與 evaluation 的基準值：官方預設與限制、來源比較、由耗時分布推導 S／τ／exporter 期限／E／k 的步驟；`fit_contracts.py` 檢查 τ、exporter 期限、截斷、p99、E ≥ S、VM dedup，`--baseline` 輸出建議值 | `docs/tools/baseline.md`、`tools/fit_contracts.py` |
| Skill 與工具跟上新卡片：覆蓋檢查器認得所有卡片 id 與常見別名、Thanos Ruler／Grafana 算 ruler；database-targets 依 `model` 分 exporter／native 兩條流程；selfcheck 分派 Thanos、Grafana；plugin 0.3.0 | `tools/check_coverage.py`、`plugins/`、`.claude-plugin/` |
| artifact 對照後的修正：VM 報告只留公開 lab 數字、VictoriaLogs storage-reachable 改規則（重跑 lab）、Prometheus retention／notifier／磁碟訊號、VM 系列第 2、3 級訊號 | `docs/reports/`、`catalog/components/`、`rules/`、`lab/vm/vl/` |
| 時間契約不合時給兩個方向：目前合格的 rule、方案 A 改 rule（最短合格視窗，可另存）、方案 B 改環境（`scrape_interval`、`query_offset`） | `tools/fit_contracts.py` |
| metric 來源檢查：每個 metric 要對到 config 的 scrape job、live 快照或使用者回答，不假定（使用者在 v0.1.0 用 opencode 時回報 AI 直接假定來源） | `tools/check_metric_sources.py`、`env/sources.example.yaml` |
| `rule-review` skill 與流程圖：先確認體系與基礎設施覆蓋，再看時間契約；離線用 `tools/rules_to_snapshot.py` | `plugins/core/skills/rule-review/`、`docs/tools/rule-review.md` |
| MariaDB／MySQL 告警之後的診斷方法（試點）與小 lab | `catalog/targets/mariadb.yaml`、`mysql.yaml` 的 `diagnostics`、`docs/usage/`、`lab/targets/mysql/diag/` |
| PostgreSQL、MongoDB、Valkey 告警之後的診斷方法與各一個小 lab | `catalog/targets/postgres_exporter.yaml`、`mongodb_exporter.yaml`、`redis_exporter.yaml` 的 `diagnostics`、`docs/usage/`、`lab/targets/{postgres,mongodb,valkey}/diag/`、`catalog/refs.d/{pg,mongodb,valkey}-diag.yaml` |
| CLI 與 rule-review 讀 Kubernetes 的 rule 物件（A1）：PrometheusRule、VMRule、`List`、多文件 YAML（helm render）、ConfigMap；共用讀檔函式 `tools/rulefile.py`，略過的物件與 0 個 group 都會警告；盤點記每條 rule 的物件與 label、依 rule 物件的 kind 判斷 ruler；`--write-fitted` 保留物件外層；欄位名稱與 operator 產生的 ConfigMap、scrape 設定取得方式釘在 prometheus-operator v0.95.2、VictoriaMetrics operator v0.76.0 | `tools/rulefile.py`、`docs/tools/rule-review.md#k8s-objects`、`plugins/core/skills/rule-review/` |
| 報告「Prometheus Retention 阻塞分析」：WAL 半筆寫入到 retention 停住的連鎖、啟動時 WAL 修復 log 的讀法、要查的 log、判斷表沒有列的三種情況、處置、上游狀態（2026-12-05 查）；原始碼參考 `p3-rb-*`、`p251-rb-*`（釘 v3.13.5、v2.51.2，上游狀態另釘 v3.13.6、v3.16.0、v3.17.0-rc.0）；實測句只引公開 lab 結果 | `docs/reports/retention-blocking.md`、`catalog/refs.d/retention-report.yaml` |
| 「正確使用」的沒做到會怎樣與「怎麼優化」：卡片新增選填欄位 `usage[].if_not`、`prevents`、`related`、`side` 與 `failure_modes[].side`（檢查在 `tools/catalog.py`）；缺口 G9（用法沒有 `if_not` 也沒有 `prevents`；後來 `bounds`、`reduces` 也算）、G10（沒有用法 `prevents` 指到的失效模式，後來 `bounds`、`reduces` 也算；依 `side` 小計）；資料庫使用頁每個機制改成「機制 → 會怎麼壞、怎麼觀察 → 怎麼優化、優化後看什麼」，最後一段分成「調資料庫」「調 SQL 與應用」兩個小表，沒寫怎麼調的失效模式列成「還沒有寫怎麼調」；「寫得不好的查詢」改名「SQL 與應用：從訊號找到語句」（錨點不變）；元件頁「正確使用」多一欄「沒做到會怎樣」 | `tools/`、`catalog/`、`docs/contributing.md#mechanisms` |
| 元件地圖第一張（Prometheus 行程內部）：卡片新增選填欄位 `map`（rows、parts、flows、cases）與訊號／silent_failures／blind_spots 的 `part`（檢查在 `tools/catalog.py`）；`tools/component_map.py` 產生 inline SVG（節點是連結，不用 JavaScript），架構頁新增「地圖」（`#map`，含線的依據與每一段的表）與「案例」（`#cases`，WAL 半筆紀錄與 compaction 用完空間兩條路徑，取自 retention 報告第 1 章）；15 條線中 13 條有帶註腳的句子支持，服務發現 → Scrape loop、Head → 查詢引擎是推論（虛線）；第三列「橫跨各段」放行程、磁碟與跨段的檢查（Watchdog、canary、根因）；案例一步裡混了實測與讀碼時用 `also` 拆開；`catalog/map.yaml` 加 `cards.prometheus.map`；連結檢查認得標記產生的錨點 | `catalog/components/prometheus.yaml`、`tools/component_map.py`、`hooks/refs.py`、`docs/architecture/prometheus.md#map`、`docs/contributing.md#component-map` |
| MariaDB 內部元件地圖與不良 SQL 的影響路徑：`map` 30 個元件、55 條線，分五個 view（讀取 17、排序／join／暫存 10、記憶體 6、寫入 16、等待 6），每個元件有說明、參數、status 計數與對到的訊號，線分「交給」與「卡住時影響」，`other_versions` 有 1 個元件與 1 條線（change buffer，11.4 之前），`map.counters` 47 個 status 名稱各有定義行的參考；依據是 MariaDB 11.4.13 的原始碼加一個本機小實驗；`bad_queries` 9 種查詢都有 `steps`（70 步）與 `spreads`（31 筆），新增 `heavy-join`、`large-sort`；`usage` 30 → 43 筆（新的 13 筆有 `why`／`limit`／`then`／`cost`，用 `prevents`／`bounds`／`reduces` 說明是避免、限縮還是降低機會），`silent_failures` 22 → 24；新頁 `docs/architecture/mariadb.md`（五張分主題的圖與每條線的依據）與 `mariadb-queries.md`（九種查詢各一節）；標記從三個變四個（加 `component-map-queries`），`map.page`、`map.queries_page` 指定標記放哪一頁，`map.rows[].parts` 可以放空位；用法頁的做法表標「避免／限縮／降低機會／相關」並列出每個做法的細節；`tools/catalog.py` 加 `check_component_map`、`check_bad_queries`、`check_not_covered_queries` 的新規則，`versions` 一律要有 `min` 或 `max`；`tools/component_map.py` 有 `views` 的卡走新版面與 `layout_problems`，Prometheus 的輸出沒變；G9、G10 把 `bounds`、`reduces` 也算進去（MariaDB 的 G9 14 → 13、G10 18 → 7，`trace-baseline.json` 沒改）；連結檢查也看標記展開後的連結與註腳；新增 `tests/test_card_map_fields.py`、`tests/test_component_map_views.py`，完整測試 503 個；實驗 `exp-mariadb-badsql`，25 個假設都通過；原始碼參考 781 → 1522 筆；之後加兩個做法 `wait-timeout-idle-connection`（閒置連線由 `wait_timeout` 關掉）與 `max-statement-time`（執行超過 `max_statement_time` 的語句被中斷），`usage` 43 → 45，`conn`、`sql` 兩個元件補上這兩個參數與 `Aborted_clients`、`Threads_connected`、`Max_statement_time_exceeded` 三個計數（`map.counters` 47 → 48），實驗 `exp-mariadb-timeouts`（`lab/targets/mysql/timeouts/`，16 個假設都通過），G10 7 → 6，原始碼參考 1522 → 1591 筆，完整測試 505 個；之後每個調校做法逐項寫明調完看什麼：新欄位 `usage[].after`（`setting` 設定有沒有生效、`trips` 上限有沒有在被觸發、`effect` 既有的訊號會怎麼變），19 個做法 39 筆（`setting` 18、`trips` 11、`effect` 10；`trips` 有訊號的 7 筆、沒有訊號的 4 筆），7 個有 `bounds` 的做法都寫了 `trips`；`usage[].queries`（`max-statement-time` 對九種查詢各一筆，原本寫在 `also`）；`bad_queries[].failure_modes`（4 種查詢、7 條連結：這種查詢是哪個失效模式的成因）；用法頁的小表加「上限被觸發時」、細節加「調完看什麼」「對各種查詢」，查詢頁每種查詢加「限住它的做法」；新缺口 G11（有 `bounds` 的用法上限被觸發時沒有訊號看得到；MariaDB 2：`idle-transaction-timeout`、`wait-timeout-idle-connection`，都只有 `Aborted_clients` 會動），`trace-baseline.json` 一起更新（MariaDB 的 G9 14 → 13、G10 18 → 6）；實驗 `exp-mariadb-settings`（`lab/targets/mysql/settings/`，8 個假設都通過：設定值與計數從 exporter 看不看得到）與 `exp-mariadb-trips`（`lab/targets/mysql/trips/`，12 個假設都通過：上限被觸發時語句錯誤計數與連線計數動不動）；其他卡片還沒有 `after`；完整測試 524 個；之後加第一個觸發計數的訊號 `statement-timeouts`（`Max_statement_time_exceeded`，預設 collector 就有、只算逾時）與規則 `MariaDBStatementTimeouts`，`max-statement-time` 那筆沒有訊號的 `trips` 改指到它（`trips` 有訊號的 8 筆、沒有訊號的 3 筆），`sql` 元件加這個訊號；`statement-errors` 依 `exp-mariadb-trips` 寫明 1205、1969、1197 算進去、語法錯（1064）不算，規則 `MariaDBStatementErrors` 的說明跟著改；G1 也把有 `bounds` 的用法的 `trips` 算成有失效模式指到（MariaDB 仍是 25）；用法頁小表同一個做法有多筆沒有訊號的 `trips` 時只印一次「沒有訊號」；完整測試 526 個；之後加第二個觸發計數的訊號 `aborted-clients`（`Aborted_clients`，預設 collector 就有；逾時被關、用戶端沒關就斷、`KILL CONNECTION`、語句超過 `max_allowed_packet` 都會加，計數分不出是哪一種）與規則 `MariaDBAbortedClients`，`idle-transaction-timeout`、`wait-timeout-idle-connection` 那兩筆沒有訊號的 `trips` 改指到它（`trips` 有訊號的 10 筆、沒有訊號的 1 筆），MariaDB 的 G11 2 → 0；`conn` 元件與 `large-result-set` 講 `end_connection` 的那一步改列這個訊號；`aborted-connects` 補上不握手就關也算；實驗 `exp-mariadb-aborted`（`lab/targets/mysql/aborted/`：這個計數的底噪與還有哪些事會讓它加）；用法頁小表同一個做法只要有一筆 `trips` 帶訊號就只列訊號；完整測試 527 個 | `catalog/targets/mariadb.yaml`、`docs/architecture/mariadb.md`、`docs/architecture/mariadb-queries.md`、`tools/catalog.py`、`tools/component_map.py`、`tools/check_trace.py`、`tools/check_docs_links.py`、`hooks/refs.py`、`lab/targets/mysql/badsql/`、`catalog/refs.d/mariadb-badsql.yaml`、`lab/targets/mysql/timeouts/`、`catalog/refs.d/mariadb-timeouts.yaml`、`lab/targets/mysql/settings/`、`catalog/refs.d/mariadb-settings.yaml`、`lab/targets/mysql/trips/`、`catalog/refs.d/mariadb-trips.yaml`、`lab/targets/mysql/aborted/`、`catalog/refs.d/mariadb-aborted.yaml`、`tools/build_pages.py`、`docs/contributing.md#component-map`、`docs/contributing.md#mechanisms` |
| VictoriaMetrics 系統地圖（第一張跨卡的地圖）：vmagent、VictoriaMetrics、vmalert 三張卡畫在同一張圖，一列一個行程；22 個方框（20 段＋2 個行程外的端點：Target、Alertmanager）、36 條線，分三個 view（寫入 17、查詢 10、通知與重啟還原 9）；每條線重述三個架構頁或 VictoriaMetrics 信任邊際報告已有的一句話，等級與註腳照原句，只出現在流程圖或原句沒有註腳的畫虛線；4 段沒有訊號（Queue、vminsert、latencyOffset、重啟與還原），2 段沒有線（儲存的行程、跨段的檢查），vmalert 的 1 個靜默失效沒有掛到段；新檔案種類 `catalog/systems/*.yaml`（`members`、段的 `card`／`external`、歸屬寫在段上、`rows[].label`），三張卡的 `silent_failures`、`blind_spots` 加 `id`（不影響頁面）；`tools/catalog.py` 加 `load_systems`、`check_system_map`、`check_item_ids`，卡片的 `map` 有 `views` 時用 `to: external` 改成明確的錯誤；`tools/component_map.py` 用 `system_card` 把系統地圖接到分 view 的畫法，Prometheus、MariaDB 的輸出沒變；`catalog/map.yaml` 加 `systems`；新增 `tests/test_system_map.py` | `catalog/systems/vm.yaml`、`docs/architecture/vm-system.md`、`tools/catalog.py`、`tools/component_map.py`、`tools/build_map.py`、`hooks/refs.py`、`docs/contributing.md#system-map` |
| MariaDB 版本差異表：`docs/targets/versions/mariadb.md` 新增 `#names`，地圖、查詢與做法用到的 182 個參數與 status 名稱在 10.6.28、10.11.19、11.4.13、11.8.9、12.3.3 五個 tag 逐一比對，列出不同的 27 個（有無不同 13、預設值或型別不同 8、只有範圍或旗標不同 6）；這一節由比對資料產生（`names:begin`／`names:end` 註解包住），資料與產生腳本目前不在 repo 裡 | `docs/targets/versions/mariadb.md#names` |
| MongoDB 的兩種 hot spot 查詢：`bad_queries` 5 → 7，新增 `hot-document-writes`（5 步、6 筆波及、1 個變形）與 `increasing-key-inserts`（4 步、2 筆波及）；最上層新欄位 `counters`（2 個，沒有 `map` 的卡用）與 `not_covered_queries`（2 筆：sharded cluster 的 shard key、讀取集中在少數文件）；步驟與波及印在使用頁；實驗 `exp-mongodb-hotspot`，6 個假設都通過 | `catalog/targets/mongodb_exporter.yaml`、`docs/usage/mongodb.md`、`lab/targets/mongodb/hotspot/`、`catalog/refs.d/mongodb-hotspot.yaml` |
| VM 三張卡與頁面的證據等級修正：三個小實驗 `exp-vm-stops`（停 vmalert、停 Alertmanager）、`exp-vm-state`（vmalert 的狀態寫回與重啟還原）、`exp-vm-up`（vmagent、VM single 自己停機時的 `up` 與資料新鮮度），假設都通過；vmalert、vmagent、VictoriaMetrics 三張卡的實測項目改用 `tested_by` 指到假設（`versions_checked` 改成帶元件名稱），實驗沒有量到的半句移到 `also` 標讀碼或推論，`group-ratio` 降成讀碼，新增 `vmalert#down-drops-alerts`、`vmagent#self-up-stays-one`；三個架構頁與 VictoriaMetrics 信任邊際報告跟著改（報告新增「另外三個小實驗」表）；新腳本 `lab/vm/faults/resend_lag.py` 重算 `-rule.resendDelay=3m` 晚到的次數（5／27、約 134–200 秒）；`lab/vm/state/summarize.py` 的 R2 寫回錯誤兩列改成列出三個取樣點；G7：vmalert 13 → 8、vmagent 4 → 2、VictoriaMetrics 10 → 9，vmalert 的 G5 1 → 2，`trace-baseline.json` 一起更新 | `catalog/components/vmalert.yaml`、`vmagent.yaml`、`victoriametrics.yaml`、`docs/architecture/vmalert.md`、`vmagent.md`、`victoriametrics.md`、`docs/reports/victoriametrics-trust.md`、`lab/vm/`、`catalog/refs.d/vm-stops.yaml`、`vm-state.yaml`、`vm-up.yaml`、`catalog/trace-baseline.json` |
| vmstorage 內部：架構頁 `#vmstorage` 從三點擴成六個小節（寫入到查得到 `#vmstorage-ingest`、收下了卻沒有存的資料 `#vmstorage-drops`、Retention 與分區 `#vmstorage-retention`、Merge 與磁碟空間 `#vmstorage-disk`、重啟與不正常關閉 `#vmstorage-restart`、查詢在 vmstorage 上的上限 `#vmstorage-query-limits`），「這對 rule 代表什麼」加 5 列；原始碼參考 77 筆（v1.155.0／v1.155.0-cluster，`gen_code_refs.py` 產生的版本、檔案、行號逐一核對過）；三個小實驗（single，每個情境一次）：`exp-vm-drops`（時間戳超出範圍、label 太多或太長、NaN、每小時 series 上限、重啟後的名額，寫入端都收到 204；官方 `RowsRejectedOnIngestion` 只丟一批時只到 pending）、`exp-vm-crash`（寫入後約 3 秒查得到、全新 series 約 9.4 秒；kill -9 每回丟 14–21 筆、正常關閉不丟；`MetaVMTooManyRestarts` 第 2 次啟動就響、`up` 看不到很快回來的 crash）、`exp-vm-disk`（唯讀時寫入 503；先唯讀再到 0 撐過約 120 秒、一下子到 0 會 panic；空間是 0 時起得來；官方三條磁碟規則一路沒有結果），假設都通過；VictoriaMetrics 卡：`disk-zero-panic` 改成實測、新增 silent_failures 5 筆、usage 4 筆、blind_spots 2 筆，`rows-dropped`、`restarts` 改成實測、`read-only` 加 `tested_by`、`disk-space` 的上游狀態改 partial；新訊號 `series-limit`（實測）與 `storage-query-queue`（讀碼，只在 cluster），新規則 `MetaVMRowsIgnored`、`MetaVMSeriesLimitNear`、`MetaVMStorageQueryQueueTimeout`（共三條；第二條 daily 那一半 lab 沒有測，第三條依原始碼、lab 沒有測）；系統地圖 `catalog/systems/vm.yaml` 多一列「vmstorage 內部」：五個方框（寫入到查得到、收下卻沒存、Retention、重啟、查詢上限）與五條線（都畫到 vmalert 的查詢，重述「這對 rule 代表什麼」與各小節的句子），放在 vmalert 那一列之後（放在儲存與 vmalert 之間時查詢 view 的線太擠），地圖現在 25 段＋2 個端點、43 條線（寫入 17、查詢 16、通知與重啟還原 10），`rows-dropped` 改掛「收下卻沒存」，「唯讀與磁碟」連到 `#vmstorage-disk`；`check_trace` 的 victoriametrics 那一列：G7 9 → 8、G5 維持 1（`storage-query-queue` 有規則但沒有實測）、G4.no_list 10 → 14（新訊號用到的 metric；這張卡沒有已存的 metric 名稱清單），`trace-baseline.json` 已照這個結果重寫（只動這兩個數字）。還沒做的：cluster 沒有測的（vminsert → vmstorage 的丟棄與計數、vmstorage 被 kill 時的處理佇列、vmstorage 寫到 0）；月初與重啟後 slow insert 的量；vmstorage 查詢排隊逾時 → partial response 沒有實測；可用空間在門檻附近來回（有沒有緩衝區間）；vmagent 收到 503 之後的重送；OOM | `docs/architecture/victoriametrics.md#vmstorage`、`catalog/components/victoriametrics.yaml`、`rules/victoriametrics/meta.yml`、`lab/vm/drops/`、`lab/vm/crash/`、`lab/vm/disk/`、`catalog/refs.d/vm-drops.yaml`、`vm-crash.yaml`、`vm-disk.yaml` |
| vmalert 的重啟與還原：架構頁 `#restore` 從四點擴成四個小節（怎麼還原 `#restore-how`、還原了但結果可能不是你以為的 `#restore-surprises`、沒有還原而且沒有任何訊息 `#restore-silent`、怎麼知道有沒有還原 `#restore-visible`），「和 Prometheus 的差別」的 `for` 還原那一列改寫；原始碼參考 29 筆（v1.155.0，`gen_code_refs.py` 產生的檔案與行號逐一核對過）；小實驗 `exp-vm-restore`（四輪、9 個假設都通過，秒數用 monotonic）：停機約 255 秒算進 `for`，重啟後約 14 秒第一次出現就是 firing，停機期間條件中斷過也一樣，比不重啟的對照組早約 180 秒；存著的狀態比 `-remoteRead.lookback` 舊、寫出去的路上多了 label、啟動後第一次評估時資料來源連不上，這三種都不還原，而且沒有還原相關的 log 或 metric（約 184、184、193 秒才 firing）；靠 `keep_firing_for` 撐著的 alert 重啟後不見（Alertmanager 上約 54 秒消失、沒有回來）；兩台設定相同時，重啟的那台還原成另一台比較晚的 `activeAt`，回到 pending、約 114 秒才再 firing，狀態用的 VictoriaMetrics 設了 dedup 也一樣；vmalert 卡：silent_failures 加 4 筆、usage 加 2 筆、`state-restore` 加 `tested_by`、blind spot `for-restore-result` 改寫（看 `restored` 欄位；沒有還原相關的 metric）；沒有新訊號或規則。還沒做的：兩台設定相同時還原查詢回哪個值的規則沒有讀原始碼；kill -9 後存著的狀態落後多久沒有測 | `docs/architecture/vmalert.md#restore`、`catalog/components/vmalert.yaml`、`lab/vm/restore/`、`catalog/refs.d/vm-restore.yaml` |
| vmagent 的 queue 什麼時候會少資料：架構頁 `#remote-write` 的表改寫，加三個小節（不會少資料的情況 `#queue-safe`、會少資料的情況 `#queue-loss` 五種、哪些看得到 `#queue-visible`），「這對 rule 代表什麼」加兩點；原始碼參考 50 筆（v1.155.0，逐一核對過）；小實驗 `exp-vm-queue`（四輪、15 個假設都通過；每 0.5 秒寫一筆、用序號比對，秒數用 monotonic 或筆數 × 0.5 秒）：SIGTERM 2 回 0 筆不見；遠端回 503 時 kill -9 3 回不見 33、33、34 筆，其中最前面的 32、31＋1、32 筆對上 worker 數 32，重啟後只有 `vm_app_prev_shutdown_unclean` 是 1；`metainfo.json` 不見、chunk 檔比 writer offset 小、block 的長度頭壞掉（都是手動做出來的），整段積壓 120 筆全部不見而丟棄數是 0，`metainfo.json` 不見時連 error 或 warn 的 log 都沒有；遠端回 503 不丟資料，但恢復後 30 秒內沒有重送，接著遠端回 400 時這 180 筆一起被拒收；回 400、409 的 block 直接丟（180 筆各有 179 筆不見），收過一次 400 之後請求改用 snappy；`MetaVMAgentDataDropped` 在 400 開始後約 94 秒 firing，官方 `for: 15m` 的兩條在約 495 秒內只到 pending；`-remoteWrite.disableOnDiskQueue` 時推進來的收到 429、自己 scrape 的直接丟（`vmagent_remotewrite_samples_dropped_total` 增加 43188），官方規則與 `MetaVMAgentDataDropped` 都沒有用到這個 metric（後來加了，見下一列）；vmagent 卡：silent_failures 加 4 筆、usage 加 3 筆並改寫 `keep-disk-queue`、blind_spots 加 3 筆，`data-dropped`、`remote-write-retries` 改成實測；沒有新訊號或規則；系統地圖：兩張卡新增的 8 個 silent failure、3 個 blind spot 掛到既有的方框（重啟與還原、Queue、磁碟 buffer、Worker 送出），兩條線的文字跟著頁面改，方框與線的數目不變；`check_trace` 的 vmagent 那一列：G5 3 → 1、G6 0 → 2（兩個新的 blind spot 是元件本身沒提供），`trace-baseline.json` 已照這個結果重寫；`lab/vm/README.md` 加這兩個實驗，「限制」的時鐘說明改成牆上時鐘會跳，`stops/`、`state/`、`up/` 的 README 引用這一條的那一句跟著改。還沒做的見待辦第 36 項 | `docs/architecture/vmagent.md#remote-write`、`catalog/components/vmagent.yaml`、`lab/vm/queue/`、`catalog/refs.d/vm-queue.yaml`、`catalog/systems/vm.yaml`、`catalog/trace-baseline.json`、`lab/vm/README.md` |
| VictoriaMetrics 的可用空間規則、vmagent 丟掉的 sample 進規則：`rules/victoriametrics/meta.yml` 新增 `MetaVMDiskSpaceLow`（可用空間 ÷ 總量 < 20%、`for: 5m`、warning）與 `MetaVMReadOnlySoon`（再加上照最近 6 小時的趨勢 4 小時內會低於唯讀門檻，而且 1 小時前有這個 series 的資料；`for: 5m`、critical），都不看空間是誰佔掉的；`MetaVMAgentDataDropped` 多一行 `vmagent_remotewrite_samples_dropped_total`；vmalert v1.155.0 `-dryRun` 通過。原始碼參考 40 筆（VictoriaMetrics v1.155.0 與 cluster、node_exporter v1.12.1 的 node-mixin，逐一核對過）：三個 metric 怎麼算、唯讀門檻預設 100MB、官方文件建議至少留 20%、`vm_total_disk_space_bytes` 是 v1.124.0 才有、官方 8 個規則檔沒有用到它、趨勢那條的寫法和 node-mixin 的 `NodeFilesystemSpaceFillingUp` 相同（不同的是這裡比唯讀門檻、`for` 是 5m 不是 1h）。小實驗 `exp-vm-freespace`（一輪約 96.7 分，7 個假設 6 個通過；200MB 的磁碟、門檻設成 10MB，秒數用 monotonic）：可用空間平平地停在約 15% 的約 61 分裡只有 `MetaVMDiskSpaceLow` 響（約 51 秒 pending、約 351 秒 firing）；每 90 秒多佔 1MiB 時 `MetaVMReadOnlySoon` 比切唯讀早 589 秒 firing；放出空間後約 71 秒三條都解除；沒有「1 小時前有資料」這個條件的對照寫法在開頭約 61–131 秒出現過 pending（第一版的規則就是這樣，所以加了這個條件再重跑）；沒通過的假設是「官方三條的算式都沒有結果」——`NodeBecomesReadonlyIn3Days` 在切唯讀前約 24 秒有過一次結果（它的 `for` 是 30m）。`exp-vm-queue` 多一輪 `nodisk-rule`（現在 16 個假設都通過）：`vmagent_remotewrite_samples_dropped_total` 第一次增加後約 95 秒 `MetaVMAgentDataDropped` firing，當時另外兩個丟棄數都是 +0；遠端恢復後看了 60 秒還沒有解除，解除時間沒有量。卡片：`victoriametrics#disk-space` 改成實測、掛兩條規則，usage 加 `keep-20pct-free`，blind_spots 加 3 筆（掉得太快、v1.124.0 之前、series 出現後的第一個小時）；vmagent 的 `data-dropped` 加第三個 metric，拿掉 blind spot `nodisk-scrape-drop-no-rule`。系統地圖：方框與線不變，blind spot 的位置跟著改。`check_trace`：victoriametrics「G4 沒有清單」14 → 16、vmagent 7 → 8（訊號多列了 metric，這兩張卡沒有存 metric 名稱清單），`trace-baseline.json` 照這個結果重寫。還沒做的見待辦第 35、36 項 | `rules/victoriametrics/meta.yml`、`docs/architecture/victoriametrics.md#vmstorage-free-space`、`docs/architecture/vmagent.md#queue-loss`、`catalog/components/victoriametrics.yaml`、`catalog/components/vmagent.yaml`、`lab/vm/freespace/`、`lab/vm/queue/`、`catalog/refs.d/vm-freespace.yaml`、`catalog/refs.d/vm-queue.yaml`、`catalog/systems/vm.yaml`、`catalog/trace-baseline.json` |
| VictoriaLogs 的可用空間規則：`rules/victoriametrics/meta.yml` 的 `MetaVLDiskRunsOutOfSpace`（官方算式，比的是 VL 自己的資料量）換成 `MetaVLDiskSpaceLow`（可用空間 ÷ 總量 < 20%、`for: 5m`、warning）與 `MetaVLReadOnlySoon`（再加上照最近 6 小時的趨勢 4 小時內會低於 10000000，而且 1 小時前有這個 series 的資料；`for: 5m`、critical），都不看空間是誰佔掉的；`MetaVLReadOnly` 的算式與 `for` 不變。VL 沒有輸出唯讀門檻的 metric（`/metrics` 只有 flag 那一行，數值在 label 裡），所以 10000000（`-storage.minFreeDiskSpaceBytes` 的預設值）寫死在算式裡，改了 flag 要跟著改。原始碼參考 41 筆（VictoriaLogs v1.53.0，最新的 v1.56.0 再釘 5 筆確認還在）：三個 metric 怎麼算、唯讀門檻預設 10MB 而且每次現算、沒有門檻的 metric、single 唯讀回 429、cluster 的 vlinsert 不擋用戶端而是停用那個節點 10 秒改送其他節點、官方 `DiskRunsOutOfSpace` 的算式、官方文件建議至少留 20%、`vl_total_disk_space_bytes` 是 v1.29.0 才有、依用量刪舊資料的兩個 flag 比的是 VL 自己的資料量。小實驗 `exp-vl-freespace`（VictoriaLogs v1.53.0 single，一輪約 100.1 分，13 個假設 11 個通過；200MB 的磁碟、門檻用預設值，秒數用 monotonic）：可用空間平平地停在約 15% 的約 61 分裡只有 `MetaVLDiskSpaceLow` 響（約 56 秒 pending、約 356 秒 firing）；每 90 秒多佔 1MiB 時 `MetaVLReadOnlySoon` 比切唯讀早約 536 秒 firing；`MetaVLReadOnly` 切唯讀後約 79 秒 firing；唯讀後 300 秒寫入都回 429；刪檔後約 79 秒三條都解除；官方 `DiskRunsOutOfSpace` 的算式從觀測端起來到切唯讀 360 次查詢都沒有結果；沒有「1 小時前有資料」條件的對照寫法在開頭 pending 三段。沒通過的兩個假設：`g6-readonly-429`（302 筆 429 裡第一筆和第一次讀到唯讀記到同一個毫秒，不算嚴格的「之後」）、`g7-flap-at-threshold`（唯讀後 300 秒沒有來回切換，試跑看到過）；這兩個不當實測的依據。卡片：`victorialogs#disk-space` 改成實測、`upstream` 改成 partial，`read-only` 加 `tested_by`，silent_failures 加官方規則看不到的那一句，usage 加 `keep-20pct-free`、`min-free-flag-in-rule`，blind_spots 加 4 筆（掉得太快、v1.29.0 之前、series 出現後的第一個小時、門檻附近來回切換）。還沒做的見待辦第 35 項 | `rules/victoriametrics/meta.yml`、`docs/architecture/victorialogs.md#disk-space`、`catalog/components/victorialogs.yaml`、`lab/vm/vl-freespace/`、`catalog/refs.d/vl-freespace.yaml`、`catalog/refs-code.src.json` |
| MySQL 卡的元件地圖（第一版）與監控查詢：`map` 19 個元件、7 列，只放監控查詢會讀到的元件，沒有線、`views` 與 status 計數（`counters`），方框上掛既有的訊號（`map.parts[].signals`）；`monitor_queries` 36 項、38 個 collector，順序同 MariaDB 卡，沒有寫 `placement`；依據是 MySQL 8.4.7 與 mysqld_exporter v0.21.0 的原始碼，原始碼參考 2757 → 3849 筆（新的 1092 筆由 `gen_code_refs.py` 產生，行號逐筆對過，舊的沒有變）；五句實測來自 `exp-mysql-collectors-2` 的 i1–i5（38 個全開時 `collector_success` 是 0 的 3 個 collector；T＝50／500／2000 時 `info_schema.tables` 與 `auto_increment.columns` 的中位數；T＝2000 時 `info_schema.schema_size` 的中位數；`Opened_tables` 的差值），寫成 `work`、`on_basis` 的 `also`；新頁 `docs/architecture/mysql.md`（元件地圖與每個元件）與 `docs/architecture/mysql-monitoring.md`（分類表、總圖、每項一節，最後一節「和 MariaDB 不一樣的地方」17 列，只重述兩張卡的句子）；`check_trace` 的 mysql 那一列沒有變。還沒做的見待辦第 38 項 | `catalog/targets/mysql.yaml`、`catalog/refs-code.src.json`、`docs/architecture/mysql.md`、`docs/architecture/mysql-monitoring.md`、`mkdocs.yml` |
| mysqld_exporter 第四輪實驗（MariaDB 11.4.13）：一條連線連續做單列更新、在伺服器裡量每一筆的延遲，同時連續抓或隔開抓（每次抓完等 0.15 秒）一個 collector，另起一個只開 `lock_latch` instrument 的資料庫量 `lock_sys` latch 的等待；18 條假設全部成立。500 筆開著的交易加 50 條等鎖的連線時，`engine_innodb_status` 每抓一次約 1 筆更新花超過 1000 微秒（0.97），`info_schema.innodb_trx` 隔開抓、每次重抓時也是（0.97，已扣掉對照），連續抓時走快取；沒有交易時兩個都量不到；只抓 exporter 首頁也讓更新迴圈變慢。MariaDB 卡：`innodb-status`、`innodb-trx`、`global-status` 的 `work.also` 加 11 筆，`innodb-status`、`innodb-trx` 的 `placement_why` 改寫；另外補 `pfs-memory-events` 的 `series.also`（第二輪的 sample 數 204／204／207）與 Purge 元件的 `also`（第三輪 u7、u8：交易開著時 History list 清不掉）。頁面新增「抓的時候拿的鎖擋別人多久」一節，上一節與「這個實驗沒有回答什麼」跟著改 | `lab/targets/mysql/collectors/results-4/`、`catalog/refs.d/mysql-collectors.yaml` 的 `exp-mysql-collectors-4`、`catalog/targets/mariadb.yaml`、`docs/architecture/mariadb-monitoring.md#split-locks` |

## 進行中

- 五段框架遷移（架構 → 正確使用 → 正確觀測 → 不正確使用時的觀測 → 目前無法觀測的痕跡）：第 1 步卡片欄位與驗證完成；第 2 步 19 張卡都已標 `section`、補 `usage`、blind_spots 加 `options`（含所有卡的 `bad_queries`）；第 3 步 `catalog/map.yaml`、元件頁改成五段、`docs/map.md` 完成；第 4 步拆成 11 個 plugin（`plugins/`，共用資料以 symlink 連到 repo 根目錄，從 git marketplace 安裝實測時會變成實體檔）、skill 依元件分、上層讀 `map.yaml` 匯集，完成；第 5 步盲測重跑兩輪（45/48、43/48），第二輪的退步（刻意的短視窗沒問就改長）與漏問已修：短視窗必問、卡片 `must_ask`、回答寫回、偵測時間的假設與敏感度、vmalert 證據標示、Patroni job 判斷。第三輪（退步的兩題）回到 23/24，短視窗先問再處理；第四輪（etcd）11/12，再修：`must_ask` 的 `effects`／`default`、通知時限必問、延後的題目保留、記錄「不知道」、同意與 `keep_range` 分開、`tools/proposal_check.py`。下一步：4 題全部重跑後打 v0.4.0

- 監控本身的消耗（待辦第 37 項，[issue 1](https://github.com/HahaSula/alert-trust/issues/1)）：mysqld_exporter 接 MariaDB 11.4.13 的部分做完了。38 個 collector 都寫進 MariaDB 卡的 `monitor_queries`（36 項；頁面 `docs/architecture/mariadb-monitoring.md`：分類表、總圖、每項一節、怎麼拆 job），四輪小實驗在 `lab/targets/mysql/collectors/`（第一輪 14 條假設 4 條成立，不引用；第二輪改成一句一件事、56 條全部成立；第三輪補表的樣子、資料量、開著的交易與等鎖的連線、binlog 檔數、回應大小與 exporter 的記憶體與 CPU，58 條假設 57 條成立；第四輪量每一筆更新的延遲與 `lock_sys` latch 的等待，18 條全部成立；卡片與頁面只引用第二、三、四輪成立的假設），exporter 的行為寫在 `docs/architecture/exporters.md#mysqld-exporter-behavior`。MySQL 8.4.7 有第一版（元件地圖與 36 項監控查詢，還缺的在待辦第 38 項）。之後的順序：postgres_exporter 的同一題 → mongodb_exporter、redis_exporter。做的過程發現缺的，開成 GitHub issue。

使用者同意的資料庫順序已全部完成；CockroachDB（專有授權）不做。資料庫架構頁依類型分頁：關聯式、記憶體 KV、共識（Raft）、分散式 SQL、分析型、文件型。

## 網站改版（2026-12-05）

導覽從「內容種類」改成「使用者要做的事」。既有頁面的路徑與錨點都沒有動（`runbook_url` 不受影響）。

| 項目 | 內容 |
|---|---|
| 導覽 | 最上層 8 個分頁：首頁、架構（了解／調整）、Rule 與 scrape、排查、持續改善、監控元件（元件卡與內部架構配成一組）、資料庫與主機、參考 |
| 首頁 | 五張任務卡加一張「其他常見情況」；首頁不顯示兩側欄，1280×800 第一個畫面看得到六張卡 |
| 路線頁（`docs/guide/`） | `understand`、`change-architecture`、`change-rules`、`debug`、`improve` 對應使用者列的五件事；`add-target`、`change-routing`、`upgrade`、`on-alert`、`tools` 是依常見情況增補的。骨架固定：開頭方框 → 步驟列 → 每步「做什麼／怎麼做／怎麼知道做對了／細節在哪」→ 卡住時 → 檢核 → 下一步 |
| 分頁 | `Prometheus`／`VictoriaMetrics` 與 `自己讀`／`CLI`／`Claude Code` 是全站連動的內容分頁（`content.tabs.link`） |
| 既有頁面 | 九頁標題下加一行回連；`tools/rule-review.md` 五個長段落加小標與錨點（文字與註腳不變，已比對）；元件頁開頭多一行依任務跳轉 |
| 新工具 | `tools/check_docs_links.py`：nav、相對連結、明確錨點、`[^key]`；CI 的 catalog job 會跑（`--strict` 建置不檢查註腳 key） |
| 新的原始碼參考 | Alertmanager 7 筆（通知 metric 的 label、API 端點清單、route 的 `continue`、webhook payload 的結構），給 `guide/improve.md` 用 |
| `.gitignore` | 加 `/report/`、`/snapshot/`、`/proposed/`（範例指令的輸出目錄原本沒有被忽略） |

**設計與驗收紀錄**在 repo 外（協調者的草稿目錄）。實作由子 agent 做，協調者驗收：`--strict` 建置通過、連結檢查 0 個問題、約 40 個說法逐條對照來源頁與原始碼、淺色／深色／手機截圖。

**限制與沒做的**：
- 路線頁只帶路，事實都來自既有頁面；`guide/improve.md` 的「記錄用的 route 加 `continue: true`」只有讀碼，沒有實測；逐則通知紀錄只有 lab 的 webhook 接收端一種做法。
- `guide/on-alert.md` 的「哪些其他告警不能信」有 8 列是「—」，因為卡片的「會安靜壞掉的方式」沒有寫。
- 報告頁的小節、`model.md` 的八個原則、`tools/rule-review.md`「第 2 步」沒有明確錨點，路線頁只能連到整頁。
- 中文全文搜尋沒有處理（Material 的搜尋要另外裝分詞才切得開中文，沒有驗證過現況）。
- 連動分頁的選擇存在瀏覽器裡，沒有在真的瀏覽器上逐頁點過，只看了截圖。
- `components/mysqld_exporter.md` 不在 nav 裡（改版前就是這樣）。

## 「資料庫使用」篇章（2026-12-05）

新的最上層分頁，讀者是用資料庫的人。每個資料庫一頁（`docs/usage/`，由 `build_pages.py` 產生，不 commit），依機制排：怎麼用比較好、會怎麼壞、看哪些訊號、訊號分不分得出成因；頁尾是寫得不好的查詢、出事當下怎麼診斷、其他設定與限制、監控要先設定的。頁面只排列卡片既有的欄位，不加新的事實。

| 項目 | 內容 |
|---|---|
| 第一次出現在網站上的資料 | 五張卡（MariaDB、MySQL、PostgreSQL、MongoDB、Valkey）的 37 個機制、85 個失效模式（實測 41、讀碼 10、推論 34） |
| 新的選填欄位 | `usage[].mechanism`、`usage[].kind: monitoring`、`mechanisms[].theme`（格式與檢查見 `docs/contributing.md#mechanisms`） |
| 用法歸類 | 五張卡 112 筆用法：32 筆歸到機制、68 筆是為了監控要做的設定、12 筆判斷不了沒有歸；只新增欄位，既有的 `text`、`evidence`、`refs` 沒有動 |
| 頁面與卡片的核對 | 85 個失效模式、37 個機制、171 筆用法、57 筆寫得不好的查詢：文字、註腳 key、訊號連結逐項比對一致，每筆用法只出現一次 |
| 「效能」的寫法 | 只寫哪種用法會碰到哪個機制的極限與它的依據；不寫沒有依據的效能比較，issue 的數字與因果仍是推論 |

限制：

- 「怎麼用比較好」偏少：37 個機制裡只有 22 個歸得到用法，其餘只有「會怎麼壞」。卡片的用法多數是監控設定，不是資料庫本身的用法。
- etcd、TiDB、YugabyteDB、ClickHouse 四頁沒有機制段（卡片還沒有 `mechanisms`）。
- 85 個失效模式裡有 66 個要靠診斷才知道成因（訊號分不出、有一塊 exporter 看不到、或沒有訊號）。五張卡都有診斷方法後，66 個裡有 50 個對得到，剩 16 個（MariaDB 7、MySQL 3、PostgreSQL 4、MongoDB 2、Valkey 0）；對不到的，頁面只列出失效模式與卡片已有的方案。
- 用法歸類與主題是一個人的判斷，主題只是導覽分組。
- 寬表格在手機上靠橫向捲動；沒有在真的瀏覽器裡操作過。

### 診斷方法（MariaDB、MySQL、PostgreSQL、MongoDB、Valkey）

第一批是 MariaDB、MySQL（試點），第二批是 PostgreSQL、MongoDB、Valkey，做法相同。五張卡新增選填欄位 `diagnostics`：告警響了之後，在資料庫上怎麼確認成因，以及每個方法怎麼接回監控。使用頁「出事當下怎麼診斷」一節由它產生；欄位格式與檢查見 `docs/contributing.md#diagnostics`，缺口檢查是 `tools/check_trace.py` 的 G8。

| 項目 | MariaDB | MySQL |
|---|---|---|
| 診斷方法筆數 | 22 | 23 |
| 依據 | 實測 10、讀碼 12 | 實測 10、讀碼 13 |
| 種類 | 當下的狀態 13、資料庫自己留的紀錄 5、自動收集或自己下結論 2、外部工具 2 | 當下的狀態 9、資料庫自己留的紀錄 5、自動收集或自己下結論 2、外部工具 7 |
| 接回監控的方式 | 告警後人工查 9、走 log 5、exporter 已經在收 3、可用自訂查詢轉成 metric 3、門檻或告警觸發的自動收集 2 | 告警後人工查 11、exporter 已經在收 5、走 log 3、門檻或告警觸發的自動收集 3、可用自訂查詢轉成 metric 1 |
| G8（之前 → 之後） | 18 → 7 | 13 → 3 |

兩張卡都沒有「要靠取樣器存成歷史」（`sampler`）的方法。

Lab：`lab/targets/mysql/diag/`。MariaDB 11.4.13、MySQL 8.4.7、percona-toolkit 3.7.2；21 個假設（`exp-mysql-diag`）全部通過。結果檔兩份：`results/run-20261205.md`、`results/run-d4-20261205.md`。

lab 看到、和直覺或文件讀法不同的（數字照 lab README）：

- MySQL 預設 `log_error_verbosity=2` 時，deadlock 的內容進了 error log（多 38 行），但 0 行含 deadlock 字樣，`performance_schema.error_log` 也沒有列；改成 3 後多 46 行、1 行含字樣（`MY-012468`）。MariaDB 多 55 行，其中 1 行含字樣。
- `pt-deadlock-logger` 3.7.2：MySQL stdout 3 行，MariaDB 11.4.13 stdout 0 行、結束碼 0。
- MySQL 的 `sys.schema_table_lock_waits` 有 4 列，其中 2 列的阻擋者是 ALTER 自己的 `SHARED_UPGRADABLE`。
- MySQL 重複鍵的連線結束後，別的連線查 `events_statements_history` 的 `MYSQL_ERRNO <> 0` 只看到 1064 的 `select $$`；同一條連線自己查得到 1062。
- `pt-kill` 連 MySQL 8.4.7 新帳號（`caching_sha2_password`）：DSN 不加 `s=1` 結束碼 255，加 `s=1` 結束碼 0。

限制：

- 方法清單不是窮舉：只整理了內建診斷、資料庫自己留的紀錄、sys schema、percona-toolkit。
- 45 筆裡 25 筆只讀碼（MariaDB 12、MySQL 13）。
- lab 只看官方映像的預設，每個情境一個等待者、一個阻擋者；沒有做 FK 造成的 deadlock，`pt-stalk` 沒有測門檻觸發。
- 沒有量測任何方法執行時的負擔，`cost` 只引參考原文。
- 「接回監控」是依 mysqld_exporter v0.21.0 的 collector 清單與查詢判斷的；`custom-query` 只是指出可以這樣接，沒有實作也沒有實測。
- 還沒有方法的 10 個失效模式：MariaDB 的 `deadlock-counter-in-find-cycle`、`optimistic-kill-misses-lock-wait`、`parallel-apply-not-parallelizable`、`connections-exhausted`、`galera-apply-stuck-on-certification`、`galera-sync-wait-lost-after-reset`、`binlog-cache-spill-with-full-tmpdir`；MySQL 的 `redo-consumer-blocks-new-connections`、`connections-exhausted`、`connection-storm`。
- PostgreSQL、MongoDB、Valkey 的做法與限制見下。

第二批（PostgreSQL、MongoDB、Valkey）：

| 項目 | PostgreSQL | MongoDB | Valkey |
|---|---|---|---|
| 診斷方法筆數 | 19 | 14 | 20 |
| 依據 | 實測 17、讀碼 2 | 實測 13、讀碼 1 | 實測 17、讀碼 3 |
| 種類 | 當下的狀態 10、資料庫自己留的紀錄 8、外部工具 1 | 當下的狀態 9、資料庫自己留的紀錄 3、自動收集或自己下結論 1、外部工具 1 | 當下的狀態 8、資料庫自己留的紀錄 6、自動收集或自己下結論 3、外部工具 3 |
| 接回監控的方式 | exporter 已經在收 7、走 log 8、可用自訂查詢轉成 metric 3、告警後人工查 1 | exporter 已經在收 8、告警後人工查 3、走 log 2、可用自訂查詢轉成 metric 1 | exporter 已經在收 8、走 log 5、告警後人工查 7 |
| G8（之前 → 之後） | 12 → 4 | 11 → 2 | 12 → 0 |

三張卡都沒有「要靠取樣器存成歷史」（`sampler`）與「門檻或告警觸發的自動收集」的方法。

Lab：`lab/targets/postgres/diag/`、`lab/targets/mongodb/diag/`、`lab/targets/valkey/diag/`；各有 `README.md` 與 `results/run-20261205.md`，`run.sh` 約 2 分鐘，不開 host port，不起 exporter 與 Prometheus。

- PostgreSQL：`postgres:17.11-alpine`、pgBadger v13.4；18 個假設（`exp-pg-diag`）全部通過。
- MongoDB：`mongo:8.0.34`（3 節點 replica set）、percona-toolkit 3.7.2；18 個假設（`exp-mongodb-diag`）全部通過。
- Valkey：`valkey/valkey:9.1.3-alpine`（主、複本、Sentinel）；20 個假設（`exp-valkey-diag`）全部通過。

lab 看到、和直覺或文件讀法不同的（數字照各 lab README）：

- PostgreSQL：預設 `log_lock_waits` off、`log_temp_files` -1 時，鎖等待與暫存檔都沒有在 log 留下任何一行（D1）。
- PostgreSQL：`log_lock_waits` 的 DETAIL 裡，SELECT 那一行的 holding 是閒置交易，和 `pg_blocking_pids` 給的不同（D2）。
- PostgreSQL：`log_autovacuum_min_duration` 預設 600000 時 autovacuum 跑了幾次但 log 沒有摘要；改成 0 後才有 `are dead but not yet removable`（D5）。
- PostgreSQL：pgbadger 預設期間的 log 鎖等待區段是 NO DATASET；Checkpoint causes 表只在 html 報告裡（D11）。
- MongoDB：log 的 key 是 `waitForWriteConcernDurationMillis`，profile 文件是 `waitForWriteConcernDuration`（D2、D3）。
- MongoDB：`configString` 在 `getCmdLineOpts` 的 `parsed` 裡（D6）；`$queryStats` 預設成功但 0 筆（D8）。
- MongoDB：pt-mongodb-query-digest 3.7.2 讀 8.0.34 時結束碼 0，但每段停在 `# Docs Scanned`，沒有 Namespace（D10）。
- MongoDB：`$indexStats` 與 `collectionScans` 在重啟後歸零（D7）。
- Valkey：busy-reply-threshold 超過後，EVAL 執行中 `PING`、`FUNCTION STATS`、`CLIENT LIST` 都收到 `BUSY`；FCALL 執行中 `FUNCTION STATS` 回 running_script，其他指令收到 `BUSY`（D2）。
- Valkey：`hide-user-data-from-log` 預設 yes，輸出緩衝斷線的 log 行裡 name 與 user 寫成 `*redacted*`（D6）。
- Valkey：`SLOWLOG` 在 9.1.3 仍可用，COMMANDLOG 每筆 6 段（D1）。
- Valkey：Sentinel 一直進 TILT；`SENTINEL DEBUG tilt-period 1000` 之後 pause v1 才看到 `+sdown`、`+odown`、`+switch-master`。這是在容器時鐘倒退的條件下看到的，`docker compose stop v1` 後名稱解析不到，Sentinel 沒有判 sdown（D11）。

第二批的限制（照各 lab README）：

- PostgreSQL：沒有 standby（`pg_stat_replication`、`pg_stat_wal_receiver`、`wal_status` 沒有試）；沒有 timed checkpoint；`kill -9` 是手動送的，不是 OOM killer；pgbadger 的 `-x json` 沒有試。
- MongoDB：沒有開認證、沒有 sharding；slowms 100 時等鎖約 6 秒的 insert 有沒有寫 Slow query 行，多次執行結果不一致，原因沒有查；cache 沒有 eviction，oplog 視窗變短沒有試。
- Valkey：沒有 ACL、TLS、cluster 與 AOF；`MEMORY DOCTOR` 只在小資料量下試過；複本的輸出緩衝斷線、backlog 不足的全量同步沒有試。
- 三個 lab 都沒有做 CPU、IO 或記憶體壓力。
- 還沒有方法的 16 個失效模式裡，這批剩 6 個：PostgreSQL 的 `autovacuum-cost-not-applied-before-16`、`pg-authid-freeze-stalls-autovacuum`、`standby-startup-stuck-on-bufferpin`、`exporter-leaks-connections-0-14`；MongoDB 的 `oplog-hole-slow-insert-batch`、`cache-pressure-aborts-oldest-txn`。Valkey 已經沒有。

## Harness 計畫與 review（2026-11-15）

目標：從 monitor of monitor 擴成「元件觀測與使用分析」，重用五段框架、證據等級、refs、lab、覆蓋檢查，不另起系統。

- **P0（完成）**：`tools/check_trace.py` 缺口報告（G3 有訊號沒偵測、G4 metric 存在性、G5 有 rule 非實測、G6 元件不提供；G1／G2 等 P1）、`catalog/trace-baseline.json` 棘輪、`validate.py` 的 E1（實測一定要引用實驗 ref）。
- **P1（MariaDB 試點完成第一版，2026-11-15）**：卡片加選填的 `mechanisms`、`failure_modes`、`blind_spots[].id`；`validate.py` 的 T1（引用不懸空）、T2（失效模式要有交代）、T3（機制至少一個失效模式或 `not_studied`）；`check_trace.py` 的 G1、G2（進基準檔）。格式見 `docs/contributing.md#mechanisms`。
  MariaDB 卡：6 個機制（purge、redo／checkpoint、row lock、MDL、複寫套用、連線）、14 個失效模式（實測 6、讀碼 1、推論 7，推論的都來自 issue 試點）；G1 29（44 個 misuse 訊號裡 29 個還沒有失效模式指到，主要是 Galera、備份與保護、容量、buffer pool、暫存表）、G2 1。
  還沒做：`bad_queries` 沒有併進來（P4 再決定）；元件頁不顯示這兩個欄位；`redo-checkpoint` 機制沒有讀碼（推論）；8 個推論的失效模式要釘 commit 或做小 lab 才能升級；`distinguishes` 只是說明欄。
- **P2（MariaDB 試點完成第一版，2026-11-15）**：實驗參考的 `hypotheses`、卡片項目的 `tested_by`；`validate.py` 的 E1（指到的假設要存在且 pass）、E2（假設的版本要和卡片的 `versions_checked`、項目的 `versions` 重疊）；`check_trace.py` 的 G7（實測但沒有 `tested_by`，進基準檔）。格式見 `docs/contributing.md#hypotheses`。
  已寫 6 個假設（`exp-mysql-ha` 4 個、`exp-mysql-perf` 2 個），MariaDB 卡 11 個項目指過去（6 個失效模式、5 個訊號）。全目錄 G7 = 574，MariaDB 卡 68。
  還沒做：E1、E2 只管有 `tested_by` 的項目，舊項目靠 G7 棘輪慢慢收；假設沒有連到結果檔的段落；`result` 是人填的，工具沒有去讀結果檔核對；rule 有沒有被觸發仍然沒有檢查（review 的第二點）。
- **P3**：研究流程盲測（從機制出發寫卡，不從 metric 清單）。**P4**：其他卡推廣，警告數只減不增。
- 分工：格式、懸空 id、實測有沒有實驗、版本重疊、metric 存在、缺口計數由工具判；機制與失效模式、假設與實驗設計由 agent 研究；範圍、要不要補替代方案或 rule、門檻由人決定。不追求 100% 覆蓋。

第七輪盲測（2026-11-15，commit 4b87e32，受測者與裁判都是 Sonnet）：原本四題 42／48（第五輪 45／48），另加兩個沒用來調過工具的保留情境 17／24。六題的第一句都直接回答了使用者的問題，沒有評分表列的錯誤建議。保留情境的得分率（71%）低於原四題（88%）：工具在沒調過的元件上較弱。依漏失做的通用修正（v0.4.0）：

- 卡片 `must_ask` 的 `effects.metrics` 可以寫前綴（`mongodb_ss_*`）；MongoDB 的 collector 旗標拆成兩題是非題並加預設值，ClickHouse 加 heavy metric 與 async metric 名稱形式兩題：使用者還沒回答或回「不知道」時，讀那些 metric 的 rule 依卡片預設算成沒有資料（標假設）。
- 「外部觀察者」的題目最晚第三輪進前 3 題（版本仍是第二輪）。
- 新發現 `replica_label_on_alerts`：`external_labels` 有區分副本的 label 而沒有 `alert_relabel_configs`；Prometheus 卡的 usage `ha-replica-label`（讀碼）。
- skill 與 AGENTS：事實題直接問事實，不要只要求貼指令輸出；有預設值的必問題在「不知道」時結論寫成條件式。

v0.4.0 之後再補的（2026-11-15）：新發現 `critical_route_muted`（critical 走的 route 有 `mute_time_intervals`／`active_time_intervals`）與 Alertmanager 卡 usage `mute-intervals-critical`（讀碼）；etcd 卡必問題 `readyz-probe`（第二路徑）、MongoDB 卡必問題 `exporter-topology`（一個 exporter 抓全部）；config 在手上而且沒有改寫 `job` 的 relabel 時，job 名稱題改成假設、不佔前 3 題；skill：決定題不佔事實題的位置。

以上修正都還沒有再盲測；那兩個保留情境已經用來改過工具，下一輪要另外準備新的。還沒處理：PostgreSQL 的 `--collection-timeout`（契約 exporter-deadline 不符只列在「之後再處理」）與 Patroni／DCS 沒有 scrape job 沒有拉到摘要的前 3 件事；`/scrapeall` 只有必問題、沒有從 `metrics_path` 自動判斷。

VictoriaMetrics 的環境模型改成三段（2026-11-15）：盤點多一個 `stages`（採集 vmagent、儲存與查詢、rule 評估 vmalert），各有自己的版本、寫到哪裡／查詢來源、有沒有被 scrape；三張卡各加一題必問題（`vmagent#remote-write-target`、`victoriametrics#mode`、`vmalert#datasource`）；vmagent 與儲存沒有 scrape job 時也算沒被抓；rule 檔是 vmalert 的而 config 只有 scrape 設定時當成 vmagent 的設定（原本只看檔名）。還沒做：single／cluster 的回答沒有接到「cluster 才有的 rule 不適用」的判斷；vmalert 查詢來源與 vmagent 寫入目的地是不是同一套只列出來、沒有比對；時間契約仍只用 L 與 dedup 兩個數字。

Rule 擺放（2026-11-15）：盤點多一個 `placement`（每個 rule 檔由哪台 ruler 評估；沒有回答時假設同一台），依卡片的 `evaluate_on: observer` 找出兩類 rule：`rule_on_monitored_ruler`（監控 ruler 自己、卻由同一台評估）與 `rule_needs_observer`（監控告警路徑上的元件、卻不在外部觀察者上）；答案寫在 answers.yaml 的 `placement` 與 `rulers`。限制：靠 alert 名稱和範本相同來認（改過名字的只認得「偵測 ruler 的 job 消失」這一種）；只到 rule 檔，不到 group；ruler 的查詢來源與通知目的地還沒有進這一層；`check_coverage.py`（有 env.yaml 時）原本就有自己的擺放判斷，兩邊還沒有合併。

Scrape 耗時的量法（2026-11-15）：原本只給 7 天的 p99 與一個 `max_over_time`，看不出尖峰是偶發還是常態。新增兩個查詢：每小時最大值的中位數、超過 0.8·τ 的小時數（`fit_contracts.peak_shape_queries`）；回答寫進 `measured.<job>.hourly_peak_p50`／`peak_hours` 後，盤點會寫出判讀（中位數不到最大值的一半是少數幾次尖峰，八成以上是常態）。`collect.py`、基準值頁、「從哪裡開始」、prometheus skill 都已更新。限制：判讀的門檻（50%、80%）是自訂的例子，沒有實驗依據；判讀還沒有接到 τ／S 的建議值；要看「發生在哪個時段」仍要自己畫圖。

MariaDB 卡的 usage 與失效模式第二批（2026-11-15）：第一批 Jira 試點標「新 usage」的 8 筆，逐筆找原始碼依據後寫進卡片的 `usage`（23 個釘版本的參考，`gen_code_refs.py` 逐一核對過關鍵字）；每一筆都只留原始碼能證明的部分，issue 裡的效能數字、因果說法沒有寫進去。第二批 Jira 掃描（Galera、備份與 binlog、buffer pool 與暫存空間、thread pool，10 張，在 repo 外的 `drafts/`）加了 3 個機制（galera-replication、buffer-pool、binlog）與 7 個失效模式（6 個推論、1 個讀碼）。MariaDB 卡現在 9 個機制、21 個失效模式；G1 29 → 25，G2 1 → 3（兩條寫明接受不偵測：`wsrep_sync_wait` 失效、thread pool 用完）。還沒做：其他資料庫的同樣整理；14 個推論的失效模式要釘 commit 或做小 lab 才能升級；第二批的修正版本只看了 Jira 欄位。

PostgreSQL 與 MySQL 卡的 usage（2026-11-16）：兩張卡第一批試點裡標「新 usage」的候選，逐筆找原始碼依據後寫進 `usage`。PostgreSQL 7 筆（19 個參考，PostgreSQL 17.11，版本差異另對 15、16、18；Patroni 一筆對 v4.1.5）；MySQL 9 筆候選裡寫進 5 筆（13 個參考，MySQL 8.4.7），另外 4 筆依據不足沒有放（一筆只有文件、一筆無法佐證、兩筆只是修正事實而不是用法）。每一筆都只留原始碼能證明的部分。MySQL 的候選這次用原始頁面重讀，試點紀錄有 6 處和原文不符（在 repo 外的 `drafts/mysql-issues/usage-candidates.md`），試點檔本身還沒改。PostgreSQL 的 committer 名單沒有核對到（wiki 頁已搬走）。還沒做：其他資料庫。

MySQL 與 PostgreSQL 卡的機制與失效模式（2026-11-16）：照 MariaDB 的做法各加 7 個機制、16 個失效模式。MySQL：實測 7、讀碼 2、推論 7；`exp-mysql-perf` 新增 3 個假設（MySQL 8.4.7 的數字）。PostgreSQL：實測 10、讀碼 1、推論 5；`pg-perf-exp` 新增 8 個假設（PostgreSQL 16.15）、`pg-exp-target` 新增 2 個（16.15 與 17.11 各依實際跑的那一組）。實測的每一條都用 `tested_by` 指到假設，數字對過 lab 的結果摘要。兩張卡的 blind spot 補了被引用到的 `id`。基準檔已更新（這兩張卡第一次有 G1／G2）。還沒做：推論的失效模式要釘 commit 或做小 lab；PostgreSQL 有兩條推論只讀了試點的整理、沒有重讀原始討論串；MySQL 試點其餘 11 則仍沒有對過原文；沒有 LWLock 類等待的訊號或 blind spot（SubtransSLRU 那條寫成接受不偵測）。

MongoDB 與 Valkey 卡（2026-12-05）：同樣兩步。usage：Valkey 6 筆（17 個參考，Valkey 9.1.3，版本差異另對 Valkey 8.1.9、Redis 7.2.9；含隨原始碼附的 valkey.conf）、MongoDB 4 筆（11 個參考，MongoDB 8.0.34，一筆對 8.2.12；7 筆候選裡 3 筆是內部參數或只有文件，沒放）。機制與失效模式：兩張卡各 7 個機制、16 個失效模式。MongoDB：實測 8、讀碼 4、推論 4，`mg-exp` 新增 8 個假設（MongoDB 8.0.34）。Valkey：實測 10、讀碼 1、推論 5，`vk-exp` 新增 8 個、`vk-exp2` 新增 1 個假設（都是 Valkey 9.1.3；Redis 沒跑過的情境不算進去）。注意：兩個 lab 都受這台機器容器時鐘的影響，假設的 `limits` 寫明秒數只當量級；Sentinel 只測到 TILT 期間狀態不變，failover 本身沒有測，相關失效模式是推論。MongoDB 沒有連線額滿的機制（lab 沒重現）。基準檔已更新。

Review 找到、還沒解決的問題：

- E1 很鬆：實測項目只靠少數實驗 ref，單一 ref 最多背 72 項。P2 的 `tested_by` 已能指到假設，但目前只有 MariaDB 卡的 11 項（G7 = 574 是剩下的量）。
- 「訊號是實測」不等於「rule 被觸發過」：CI 對 rule 範本只驗語法，沒有 rule 的單元測試。
- 盲測的過度擬合：第七輪加了 2 個保留情境並保存逐字對話，結果見上；之後每輪都要有新的保留情境。
- issue 試點（repo 外的 `drafts/`）：各元件「該如何／不該如何／怎麼監控」的素材，等 P1 欄位定了再進卡片；issue 的說法在釘到 commit 或小實驗重現前都是推論。
- （已完成）Alertmanager 卡的 usage `ha-memberlist-034`：0.34.0–0.34.2 用 memberlist v0.6.0，push/pull 的 user state 超過寫死的 20 MiB 就被拒；0.33.1 與 0.35.0 用 v0.5.4，沒有這道檢查。只讀碼，叢集分裂的現象來自 issue 回報，沒有在 lab 重現。

## 待辦（依建議順序）

1. **VM lab 沒重測到的項目**（`lab/vm/README.md`）：查詢飽和 429 與 `iteration_missed`、VL `allow_partial_response`、operator（磁碟突然 0 byte 的 panic 已在 `lab/vm/disk/` 實測，只測 single）。相關說法已降為「推論」。注意這台機器 Docker 容器的單調時鐘比牆鐘慢約 30%，時間類數字要以牆鐘解讀。2026-12-08 的三個新實驗（`drops/`、`crash/`、`disk/`）量到的是牆上時鐘大約每 30 秒往前跳約 3.3 秒（約一成），短的秒數改用「次數 × 間隔」，見各自的 README。
2. （已完成）Target 標準問題加入 role-detection、replication-lag、exporter-query-timeout；`aliases` 讓同義的訊號 id 也算數。
3. **剩下的未公開參考**：`exp-am-compat`（版本相容）、`exp-am-rules`（告警規則測試），在 `catalog/refs.d/reports.yaml`；重做或改引用。
4. **1 個第 1 級訊號沒有規則範本**：`observer#scrapes-all-infra`。
5. **規則範本的 job selector**：`PrometheusDown`、`PrometheusCrashLooping` 用 `job=~".*prometheus.*"`，job 名稱不同的環境會「規則在但沒資料」（`lab/coverage` 實測）。要在文件與 skill 強調必須調整，或改成 label 參數化。
6. **覆蓋狀態輸出成 metric**：讓 `check_coverage.py` 定期執行並輸出每個元件、每個訊號的狀態，由外部觀察者抓取並告警，讓 monitor of monitor 的缺口本身也會通知。
7. **CI 用的 policy lint**：舊 repo 的 `policy_lint.py`、`analyze_rules.py` 尚未改寫成讀新目錄。
8. （已完成）GitHub repo 已建立並 push，Pages 已上線；舊 repo 的實驗搬到 `lab/prometheus/`，舊 repo 已封存。
9. **待驗證**：Patroni（etcd 本身已有卡片與 lab）、pgBackRest 的規則只讀碼，可做小 lab；Galera 與 Group Replication 的 flow control 沒有觸發；MariaDB ASH 的 digest 回填未實測；query-exporter 輸出 MySQL／MariaDB 與 PostgreSQL 都已實測（PG16 只讀碼、PG18 未查）。
11. **Thanos／Grafana 沒實測的部分**：Thanos 的 sidecar 上傳失敗、Receive、HA；Grafana 的 HA、DB 中斷、外部 Alertmanager 失敗、UI 預設的 NoData／Error、Loki／SQL datasource。`docs/architecture/index.md` 的單序點對照表還沒加這兩個元件。
10. **小項目**：MySQL redo log 太小的情境沒有重現（`log_waits` 一直是 0）；`ThroughputDrop` 規則用「昨天同時段」比較，lab 沒有一天的資料無法驗證；MySQL `NoWritablePrimary` 修正後未重跑；PG17、`/probe`、auto-discover 只讀碼；契約頁的圖未截圖確認；Prometheus 報告的例子（30s／100s／120s）使用者尚未表示意見。
12. **架構頁發現的卡片缺口**：MySQL 卡沒有 checkpoint age 訊號（`innodb-pressure` 只有 `log_waits`、`wait_free`；lab 有量到 checkpoint age）；PG 卡沒有 `synchronous_commit` 訊號。
13. （已完成）內建 endpoint 型資料庫的標準問題：`target-pattern.yaml` 的 `required_signals_native`，卡片寫 `model: native`。
14. （已完成，實測）官方 TiDB 規則的失效：TiKV `name="apply_.*"`（tikv.rules.yml:173）對到 0 條；`job` 寫死；PD 規則以 `etcd_server_is_leader` 為前提，leader 抓不到時回傳空；`miss_peer_region_count` 用底線而 PD 輸出連字號；`tikv_pd_heartbeat_tick_total`、`tidb_monitor_keep_alive_total` 在 v8.5.8 不存在。TiDB 的慢磁碟、write stall、GC 卡住沒做實驗。
15. **Sentinel 沒測到**：這台機器上 Sentinel 一直進 TILT，failover、sdown、MISCONF 觸發 sdown 只讀碼。
16. **YugabyteDB lab 待補**：四個 job 改 `honor_timestamps: false` 重跑（舊值留約 5 分鐘、out-of-order 丟棄，目前只是推論可解）；`/api/v1/tablet-under-replication` 整段 lab 都空的原因；修正後的 `YBMasterLeaderProbeMissing` 只做過即時查詢，沒有整檔重跑；慢磁碟、write stall、記憶體拒絕、YCQL 在 master 失去 quorum 時沒做實驗。
17. **ClickHouse 待補**：修正後的 Keeper session 規則（5 分鐘內有變化）只看到 firing，沒等到解除；慢或滿的磁碟、慢 Keeper、卡住的 ON CLUSTER DDL、全伺服器記憶體上限只讀碼。
18. **query-exporter 排程跳過**：間隔對齊時較長間隔的查詢會被跳過（ClickHouse lab 錯開間隔後解決；MySQL lab 也看過 `misfire_grace_time` 1 秒的跳過）。PostgreSQL 的 5 分鐘查詢可能受影響，要檢查 `queries/query-exporter/postgres.yaml` 的間隔。
19. **artifact 對照的後續輕量 lab**：429 與 `iteration_missed`、帶 `for` 的 log rule、損毀 block（`reloads_failures_total`）、長查詢卡住 Compact（目前讀碼）。新增的 Prometheus／VM 規則只過 promtool／dryRun，沒有在 lab 觸發過。
20. **MongoDB 待補**：sharded cluster、WiredTiger cache／eviction 壓力、ticket 排隊、連線打滿、collStats 成本只讀碼；oplog 被釘住只讀碼。`docs/targets/models.md` 說「8.0、8.2 的 tag 沒有 OTel 程式碼」，MongoDB agent 回報 8.2.12 有 OTLP 檔案／HTTP 推送（沒有 Prometheus 檔案輸出），要附原始碼行號後修正。
21. **契約複查的後續**：`resend-endsat` 的續送間隔已在 `lab/alert-delivery` 量到 20–23s（符合 P 公式）；`d > S` 時 `I ≈ d` 仍只讀碼；`repeat_interval` 剛好是 `group_interval` 整數倍時多等一個 tick 只讀碼（這台 VM 的單調時鐘每 30s 慢約 2–9%，量不出來）；Grafana Alerting 的續送是否同樣「嚴格大於」才送未查。
22. **資源調查的後續**：各 target 卡的 blind_spots 改成 `covered_by` 主機卡；`#proposed` 表的 10 個飽和訊號；host 卡要不要新的 family；target-pattern 要不要加「主機層存在」。（主機卡小 lab 已完成：記憶體接近 limit、OOM 的主機部分、唯讀掛載實測；容器 OOM 計數在 WSL2 不增加、唯讀 remount 未測。）
23. **拆卡後續**：MySQL／MariaDB lab 的 compose 仍掛 `rules/targets/mysql.yml`，重跑 MariaDB 要改掛 `mariadb.yml`；新規則 `MariaDBBinlogNotPurged` 與 thread-cache、pending-fsyncs 訊號沒有 lab；MySQL 側多數參考仍釘在 8.4.7。
24. **五段遷移時沒有依據而沒寫的「正確使用」**：Prometheus `--query.max-samples`、VM `-search.max*`；Valkey 的 KEYS 改 SCAN、Lua 逾時、slowlog-max-len；MongoDB 建 index、16MB 上限、slowms；etcd 備份、watch／lease 用法；PostgreSQL auto-discover、query-exporter cache_seconds。etcd 請求過大回 InvalidArgument，現有錯誤率規則與 mixin 都不算這個 code。
25. **手寫 target 頁的五段整理**：「建議的 exporter 設定」與 query-exporter 帳號併入或連到 `usage`；「九個面向一覽」補上拆出的新 id；「效能與故障情境」改由 `bad_queries` 產生或精簡；PG「監測自檢」指向新的 observe 訊號；各頁版本段與「監控模型」段和 usage 重疊。
26. **bad_queries 沒有依據的部分**：YugabyteDB 鎖衝突與交易時間沒有訊號；Thanos query-errors 沒有 refs；VM `-search.max*` 沒有確認的 metric；PG、TiDB 沒有連線被拒的計數；Prometheus 碰到 `--query.max-samples` 的行為沒有讀碼。
27. **診斷方法的後續**：還沒有方法的 16 個失效模式（MariaDB 7、MySQL 3、PostgreSQL 4、MongoDB 2）；PostgreSQL、MongoDB、Valkey 的 lab 沒做的見「診斷方法」一節的限制；MariaDB、MySQL lab 沒做的：FK 造成的 deadlock、`pt-stalk` 門檻觸發、`pt-deadlock-logger` 對 MariaDB 沒有輸出的原因、`sql_errlog` 的 1205 記兩行的原因。
28. **A2：rule 物件有沒有被 operator 選到**：Prometheus／VMAlert 物件的 rule selector 與 namespace selector 對 rule 物件的 label（A1 只記下 `sources.objects` 的 label）。沒被選到的 rule 不會載入，是 Kubernetes 上特有的情況；先把 selector 的語意釘到 operator 原始碼再做。AlertmanagerConfig、VMAlertmanagerConfig 也還沒讀。
29. **補「怎麼調」**：G10 的失效模式（調查 → 整理 → 查核 → lab），每筆附釘版本的參考或實驗，只收對得到失效模式、調完有訊號回頭看的做法。
30. **使用頁的版本標籤**：頁首「依據的版本」連到 `targets/versions/<db>.md`；`failure_modes`、`usage`、`diagnostics` 的 `versions` 顯示成標籤；句子裡的版本只在那一筆的參考支持時改成 `versions` 欄位。
31. **其他元件與資料庫的元件地圖、系統層的地圖**：Prometheus 與 MariaDB 有了，其餘的元件卡與資料庫卡還沒有 `map`；跨元件（整條 alert 鏈）的地圖也還沒做。
32. **元件地圖與不良 SQL 的後續**：MariaDB 還有 7 個只有推論依據的做法沒有進卡片（要釘原始碼或做實驗）；`extra_port` 的實驗沒做；實驗裡看到會動、但還沒有對應訊號的計數（MariaDB 的排序與 join 相關 status、`Bytes_sent`；MongoDB 的 `writeConflicts` 與 `update conflicts`）還沒有收成訊號與規則；G7 沒有把 `map.flows` 算進去；`also` 的規則沒有套到 Prometheus 的 `cases`。
33. **MariaDB 版本差異表的資料**：`docs/targets/versions/mariadb.md#names` 的比對資料與產生腳本不在 repo 裡，要改那一節的內容要先補回。
34. **MongoDB hot spot 查詢的限制**：sharded cluster 沒有實驗；`increasing-key-inserts` 沒有確認對應的 exporter metric。
35. **VictoriaMetrics 可用空間規則留下的**（規則與小實驗已完成，見「已完成」）：(1) 兩條新規則只在 200MB 的小磁碟上測過一輪：VictoriaMetrics 自己的大型 merge 會不會讓它們誤報、`for: 5m` 夠不夠、6 小時的視窗填滿時反應多慢，都沒有正式環境的資料；(2) 空間掉得很快（從 20% 到唯讀不到 5 分鐘）時兩條都來不及，只剩 `MetaStorageReadOnly`；(3) cluster 的 vmstorage 沒有測（metric 相同是讀碼）；(4)（已完成，見「已完成」的 VictoriaLogs 可用空間規則那一列）VictoriaLogs 改成 `MetaVLDiskSpaceLow` 與 `MetaVLReadOnlySoon`；留下的：只跑一輪、只有一種減少的速度，「早約 536 秒」是這組條件下的數字；只有 single，cluster 的 vlinsert 改送其他節點是讀碼、沒有實測；門檻附近來回切換時 `MetaVLReadOnly` 的行為沒有量到（正式跑 0 次）；VL 自己的大型 merge 會不會讓兩條誤報、`for: 5m` 夠不夠沒有正式環境的資料；VL 自己的資料長大時官方 `DiskRunsOutOfSpace` 的反應沒有測；(5) `MetaVMAgentDataDropped` 多久解除沒有量。vmstorage 內部其他還沒做的（cluster 沒有測的幾件、月初與重啟後 slow insert 的量、vmstorage 查詢排隊逾時 → partial response 沒有實測、唯讀門檻附近來回、OOM）列在「已完成」的 vmstorage 內部那一列；那一列裡的「vmagent 收到 503 之後的重送」已經在 `exp-vm-queue` 做了。 另外這張卡沒有已存的 metric 名稱清單（`check_trace` 的「G4 沒有清單」16 個）；存一份 v1.155.0 single 與 cluster 的 `/metrics` 名稱清單就能逐一確認。
36. **vmalert 還原與 vmagent queue 留下的**：(1)（已完成）`vmagent_remotewrite_samples_dropped_total` 已加進 `MetaVMAgentDataDropped`，`lab/vm/queue` 的 `nodisk-rule` 輪驗證過；(2) 被強制結束或 queue 檔案被清掉時丟棄數不動，要靠寫入端與遠端的計數比對才看得到，沒有做成訊號；(3) 沒有實測的：`-remoteWrite.maxDiskUsagePerURL` 滿了丟最舊的、多個 `-remoteWrite.url` 加 `-remoteWrite.disableOnDiskQueue`、重複樣本對 `count_over_time` 之類算式的影響、遠端恢復後第一個請求是幾秒後、沒有持久磁碟的容器被重建時 unclean 記號跟著不見；(4) vmalert：兩台設定相同時還原查詢回哪個值沒有讀原始碼，還原沒有 metric（只有 log 與 `restored` 欄位）。
37. **監控本身的消耗（exporter 的 collector 花多少、什麼時候該拆）**：先做 mysqld_exporter。已經有的：exporter 每次 scrape 的連線數與並行上限（`docs/architecture/exporters.md`）、8 個 collector 實際送出的 SQL（`docs/targets/mariadb-appendix.md#sql`）、「慢的 collector 拆成另一個 job」與對規則視窗的影響（`docs/tools/baseline.md`）、`scrape_duration_seconds` 與 `mysql_exporter_collector_duration_seconds` 的訊號、MariaDB 內部元件地圖。還沒有的：(1) 全部 collector 的清單——各自送什麼 SQL、預設開不開、資料來源是哪一類；(2) 每個 collector 讀的是資料庫的哪個內部結構（對到元件地圖，並畫成圖）；(3) 每個 collector 的花費跟什麼成正比（表的數量、帳號數、連線數、statement digest 數…），對 exporter 與對資料庫各是什麼負擔，用小實驗量；(4) 連線池只有 2 條時各 collector 的時間怎麼疊成一次 scrape 的時間；(5) 依這些把 collector 分類：留在主要的 job、拆到間隔較長的 job、要用才開；(6) 拆了之後哪些規則受影響；(7) 同樣的問題在 postgres_exporter、mongodb_exporter、redis_exporter 上。mysqld_exporter 接 MariaDB 11.4.13 的 (1)–(6) 做完了（見「進行中」與 [issue 1](https://github.com/HahaSula/alert-trust/issues/1)）。還缺的：MySQL 卡沒有 `monitor_queries`（2026-12-20 已加，見第 38 項），exporter 的行為在 MySQL 8.4.7 上只量了每個 collector 的時間與 sample 數；第三輪量了 500 筆開著的交易與約 209 萬列資料；`engine_innodb_status` 與 `info_schema.innodb_trx` 拿的鎖擋別人多久，第四輪用每一筆更新的延遲與 `lock_sys` latch 的等待回答了（500 筆開著的交易加 50 條等鎖的連線時每抓一次約 1 筆更新花超過 1000 微秒，見 `docs/architecture/mariadb-monitoring.md#split-locks`），還沒有回答的是持有時間怎麼隨交易數變（只量了這一個級別）、MySQL 上的情形；userstat 四個 collector 的鎖只有原始碼依據；資料都在記憶體裡、抓的時候沒有持續寫入，真的磁碟與並行寫入沒有量；複製連線數、schema 數、InnoDB 以外的引擎沒有變過；`/probe` 模式沒有測；(7) 之後另外開 issue。
38. **MySQL 卡的監控查詢與元件地圖留下的**：MySQL 上 collector 的時間與拆 job 的建議還沒有（只有 T＝50／500／2000 那一組數字，所以 MySQL 那一頁沒有「怎麼拆 job」）；`placement` 沒填；地圖還沒有元件之間的線、分主題的圖（`views`）與 status 計數（`counters`）。

## 已做的決定

- Repo 名稱 `alert-trust`；舊 repo 保留不刪。
- Alertmanager 的長週期例子用 `group_interval` 1h、失敗告警視窗 `[2h]`。
- Plugin 拆成 `plugins/<name>/`（core、host、各資料庫），共用的 `catalog/`、`tools/`、`rules/`、`queries/`、`env/` 用 symlink；`docs/`、`lab/` 不進 plugin。舊 plugin 名稱 `alert-trust` 以 `renames` 改為 `alert-trust-core`。
- 卡片依 `family` 分組（prometheus、victoriametrics、shared、database）；target 卡的訊號依 9 個 `aspect` 分組：exporter、availability、workload、saturation、replication、cluster、maintenance、protection、capacity。不適用的面向要寫 `not_applicable_aspects` 並附 why 與 refs（例如 PostgreSQL 核心沒有共識機制）。
- 範圍與結構（使用者決定，2026-11-12）：所有元件用同一個五段框架；範圍以深度為界，只到 exporter／endpoint 輸出的那一層；「正確使用」只寫原始碼推理與本機小實驗；skill 依元件分、上層匯集，拆成多個 plugin（core 加各資料庫、主機），共用 catalog／tools 以 symlink；版號全部共用 repo 的 tag。
- MySQL 與 MariaDB 拆成兩張卡（使用者選擇，2026-11-10）：兩者原始碼不同，各自盤查；版本差異都從原始碼出發。
- 檢查使用者的 rule 檔時，一律先確認監控體系、每個 metric 的來源（不假定）、基礎設施覆蓋，最後才看時間契約（`rule-review`）。
- 網站每個分頁只放一種內容：開始使用、監控鏈（只有元件卡，依 alert 鏈順序）、資料庫（總覽＋每個 DB 的怎麼監控／監控訊號／深入頁／原始碼到 metric）、原理（契約、名詞、內部架構、來源）、實驗報告。頁內面向從大到小；深入頁先寫「要監控什麼」再寫工具與缺口。每張 target 卡必須列出 `blind_spots`（exporter 沒輸出／資料庫沒提供／要靠其他元件），資料庫總覽頁由卡片自動產生。
- 實驗數據不準時改用原始碼佐證。
