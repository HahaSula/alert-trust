# 參與與擴充

這頁說明怎麼新增一個元件或 target、怎麼引用證據、怎麼加實驗。給 AI agent 的完整指引在 repo 根目錄的 `AGENTS.md`。

## 五段框架 {#five-sections}

每張卡（監控系統或被監控的 target）都回答同樣的五段。範圍的界線是深度：只到 exporter 或 endpoint 實際輸出的那一層。

| 段落 | 回答什麼 | 卡片欄位 | 依據 |
|---|---|---|---|
| 1. 架構 | 使用時會留下哪些痕跡 | `architecture`（連到架構頁的段落） | 原始碼 |
| 2. 正確使用 | 怎麼設定、限制在哪 | `usage: [{id, text, evidence, refs}]`，`evidence` 只能是 `tested`（本機小實驗）、`code`（原始碼推理）、`doc`（官方文件） | 原始碼推理、本機小實驗 |
| 3. 正確觀測 | 看到的數字是不是真的 | 訊號的 `section: observe` | 原始碼、本機小實驗 |
| 4. 不正確使用時的觀測 | 誤用或故障時看得到什麼，包含寫得不好的查詢（資料庫的 SQL／命令，監控系統的 PromQL、MetricsQL、LogsQL 與 rule） | 訊號的 `section: misuse` | 原始碼、本機小實驗 |
| 5. 目前無法觀測的痕跡 | 有痕跡但 exporter／endpoint 沒輸出 | `blind_spots`；方案寫在 `options`，一行、點到為止 | 原始碼；方案標為建議 |

驗證順序以第 2 段為起點：先依原始碼確認「該怎麼用」，再判斷哪些痕跡代表看得準（第 3 段）、哪些代表用錯了（第 4 段）。

**同一類訊號在監控系統與 target 的歸屬**：監控系統本身就是觀測的路徑，所以它的存活、重啟、設定 reload、rule 評估是否成功都屬於「正確觀測」；target 的重啟、OOM 則是「不正確使用時的觀測」。

**寫得不好的查詢**用卡片的 `bad_queries` 列出：`[{case, signals, visible, not_visible, refs}]`，每一種壞用法對應到哪些 misuse 訊號、看得到什麼、exporter 看不到什麼。選填欄位把一種查詢拆成它在元件裡走過的路：

| 欄位 | 內容 |
|---|---|
| `id`、`definition`、`order_note` | kebab-case 的 id（卡片內不重複）；哪些語句算這一種；步驟先後的把握程度 |
| `steps: [{part, text, counters?, metrics?, signals?, evidence \| cites, refs?, missing?, also?, versions?}]` | 依先後的每一步。卡片有 `map` 時 `part` 是 `map.parts` 的 id、`counters` 要在 `map.counters` 有定義行；沒有 `map` 時 `part` 是自由文字、`counters` 要在最上層的 `counters` 有定義行。`inferred` 要有 `missing`。`metrics` 是 exporter 的 metric 名稱，只用在有 `evidence: tested` 的 `also` 的步驟 |
| `variants: [{name, text, evidence \| cites, refs?, missing?, also?}]` | 同一種負載的變形（例如包在多文件交易裡），規則同步驟，沒有 `part` |
| `spreads: [{via, to, text, evidence \| cites, refs?, missing?, tested_by?, also?}]` | 波及誰：經過哪個元件（`via`），波及到元件 id 或一句話（`to`）。本身是實測的寫 `evidence: tested`＋`tested_by`，`refs` 含那個實驗 |
| `continues: [id, ...]` | 接到另一種查詢的路徑（要存在） |
| `failure_modes: [{id, why}]` | 這種查詢是它成因（或成因裡的一方）的失效模式：`id` 是這張卡 `failure_modes` 的 id（不重複），`why` 一句話寫這種查詢在什麼條件下是成因的哪一方。非空清單，只有有 `id` 的查詢可以用 |

沒有 `map` 的卡另有兩個最上層的選填欄位：`counters: {<名稱>: {ref, member?, note?}}` 是步驟用到的計數的定義行（`ref` 要存在，沒有用到的不放；`note` 寫明名稱和定義行的關係沒有讀到的部分，`map.counters` 也可以有 `note`）；`not_covered_queries: [{id, title, text, evidence, refs}]` 是研究過、但沒有收成一種查詢的情況與原因。兩者都印在資料庫使用頁「寫得不好的查詢」那一節。

`failure_modes` 只收「查詢就是成因，或成因裡的一方」的連結。查詢頁每種查詢的「限住它的做法」會把指到那個失效模式的做法（`prevents`、`bounds`、`reduces`）列到查詢底下；只是結果相同（例如同樣讓 purge 卡住，但成因不是這種查詢）的連結，會把不適用的做法帶進來，所以不連。

有 `steps` 的查詢可以 `signals: []`（步驟沒有碰到這張卡的任何訊號），這時 `visible` 寫明只有哪些計數會動、卡片沒有對應的訊號。`visible`、`not_visible` 的每個子句都要指得到一個步驟或一個 lab 假設；`not_visible` 只寫步驟、`spreads` 或假設的 `limits` 已經說「沒有讀」「沒有試」「分不出」的。

同一個主題同時有「量得準不準」和「數值異常」兩面時，拆成兩個訊號：例如「複寫延遲量的是不是真的」是 `observe`，「延遲太大」是 `misuse`。`validate.py` 會列出還沒有 `section` 的訊號數（遷移中只是警告）。

## 機制與失效模式（試點） {#mechanisms}

目前只有 MariaDB 卡有。目的是從「元件內部怎麼運作、會怎麼壞」出發檢查卡片，而不是從 metric 清單出發。兩個欄位都是選填。

| 欄位 | 內容 |
|---|---|
| `mechanisms: [{id, name, resource, text, evidence, refs}]` | 一個內部機制，以及它會用完、排隊或被擋住的資源。還沒整理失效模式時寫 `not_studied`（一句話說還沒研究什麼） |
| `failure_modes: [{id, mechanism, trigger, effect, detected_by, evidence, refs}]` | 機制的一種壞法：`trigger` 是用法或設定，`effect` 是內部結果。選填：`distinguishes`（`true`／`false`／`"partial"`，訊號分不分得出這個成因）、`versions`（格式同訊號）、`sources`（issue 編號，純文字，不算證據） |
| `detected_by` | 至少一項：`signals`（這張卡的訊號 id）、`blind_spots`（這張卡 blind_spots 的 `id`）、`accepted`（一句話寫明為什麼接受不偵測） |
| `blind_spots[].id` | 選填，kebab-case；要被 failure mode 指到的才需要 |
| `mechanisms[].theme` | 選填，跨資料庫對照用的主題（導覽分組，不是事實宣稱）：`connections`、`locks`、`mvcc`、`replication`、`memory`、`log-storage`、`execution`、`monitoring`、`other`；中文標題在 `tools/catalog.py` 的 `MECHANISM_THEMES` |
| `usage[].mechanism` | 選填，這筆用法歸在同一張卡的哪個機制底下；判斷不了就不標 |
| `usage[].kind` | 選填，只能是 `monitoring`：exporter、collector、帳號這類為了監控要做的設定；不能和 `mechanism` 同時出現 |
| `usage[].if_not` | 選填，非空字串：沒照這筆做、或碰到這筆寫的上限時會怎樣。和這筆共用 `evidence`、`refs`、`tested_by`；所有卡都可以寫 |
| `usage[].prevents` | 選填，非空的 id 清單：這筆避免的失效模式（同一張卡的 `failure_modes`），不重複 |
| `usage[].related` | 選填，格式同 `prevents`：講同一件事、但這筆沒有叫人做什麼的失效模式（只用來互相連結）；和 `prevents` 不能有相同的 id |
| `usage[].bounds`、`limit` | 選填：這筆不能避免、但能給上限（多久、多少）的失效模式，格式同 `prevents`；有 `bounds` 一定要有 `limit`（限縮的是什麼、上限多少） |
| `usage[].reduces` | 選填，格式同 `prevents`：這筆讓它比較少發生或比較輕、但沒有上限的失效模式。同一個 id 在 `prevents`、`bounds`、`reduces`、`related` 裡只能出現一次 |
| `usage[].why`、`then`、`cost` | 選填，非空字串：為什麼有效（參考顯示的機制）、照做之後會怎樣、代價。和這筆共用 `evidence`、`refs` |
| `usage[].also`、`versions` | 選填：證據等級不同的句子（`[{text, evidence, refs?, tested_by?, missing?}]`，`tested` 要有 `tested_by`、`inferred` 要有 `missing`），例如主項是讀碼、實驗看到的事放在 `also`；版本範圍格式同訊號的 `versions` |
| `usage[].after` | 選填：調完看什麼，`[{kind, signal?, none?, counters?, metrics?, text, evidence, refs?, tested_by?, missing?}]`，順序是 `setting` → `trips` → `effect`。`setting`（設定有沒有生效）：恰好有 `metrics`（exporter 輸出設定值的 metric，非空清單）或 `none: true` 其中之一，不能有 `signal`。`trips`（上限有沒有在被觸發，只用在有 `bounds` 的用法）：恰好有 `signal`（這張卡的訊號 id）或 `none: true` 其中之一。`effect`（既有的訊號會怎麼變）：一定要有 `signal`，不能有 `none`。`counters`（status 名稱，不要求在 `map.counters` 有定義行）與 `metrics`（字串，不檢查存在性）都可以帶。`text` 必填，其餘同 `also` 的規則 |
| `usage[].queries` | 選填：這個做法對某一種不良查詢的具體說法，`[{query, effect, text, evidence, refs?, tested_by?, missing?}]`：`query` 是這張卡 `bad_queries` 的 id（同一項裡不重複），`effect` 是短的標籤（例如「有作用」「只對等的那一方有」），其餘同 `also` 的規則 |
| `silent_failures[].also` | 選填，格式同 `usage[].also` |
| `usage[].side` | 選填，這筆做法由哪一側動手：`db`、`sql`、`ops`（見下）；`kind: monitoring` 的用法不標 |
| `failure_modes[].side` | 選填，`trigger` 寫的成因在哪一側：`db`、`sql`、`ops` |

這三個欄位決定[資料庫使用](usage/index.md)各頁的分組：歸到機制的用法放在那個機制底下，`kind: monitoring` 放在「監控要先設定的」，其餘放在「其他設定與限制」。

`side` 的三個值（中文名稱在 `tools/catalog.py` 的 `SIDES`）：

| 值 | 意思 |
|---|---|
| `db` | 資料庫：參數、容量、拓撲 |
| `sql` | SQL 與應用：語句、交易寫法、schema、index、資料模型、連線方式。MongoDB、Valkey 指查詢、指令的用法與 key／文件的設計 |
| `ops` | 操作與版本：操作程序（什麼時候做 DDL、備份與重啟的順序）、升級到修正的版本 |

使用頁每個機制的「怎麼優化、優化後看什麼」依 `usage[].side` 分成「調資料庫」（`db`、`ops`）與「調 SQL 與應用」（`sql`）兩個小表；沒有任何用法 `prevents` 指到的失效模式，依它的 `side` 在對應的小表列一行「還沒有寫怎麼調」。「做了之後看哪個訊號」由 `prevents` 指到的失效模式的 `detected_by.signals` 帶出來；做法有 `after` 的 `trips` 時，同一格接著列「上限被觸發時：」與那些訊號（全部都是 `none: true` 時印「沒有訊號」與它們的 `counters`；只要有一筆帶 `signal`，這一格只列訊號，`none: true` 的那幾筆只印在細節塊）。做法的細節塊在「另外」之前印「調完看什麼」（依 `setting`、`trips`、`effect` 分三小段）與「對各種查詢」（`queries` 的小表）。

寫 `after` 的目的是把上限的另一面寫出來：上限會把看得到的症狀變成安靜的症狀（例如設了 `max_statement_time` 之後，鎖等待不再堆積、錯誤 1205 不再出現，只剩 `Max_statement_time_exceeded` 在動）。上限被觸發時有沒有訊號看得到，`trips` 要明寫：有就寫 `signal`，沒有就寫 `none: true` 並在 `counters` 列出會動的計數。

寫 `if_not`、`prevents` 的兩條規則：

1. `if_not` 的每個子句都要被這筆的參考或 `tested_by` 支持；寫不出依據就不寫。
2. `prevents` 只在失效模式的 `trigger` 就是「沒照這筆做」（同一個參數、同一種寫法或同一個設定）時才連；只是同一個機制不算，那種用 `related`。

`validate.py` 的三道檢查：T1 指到的 id 都存在（含 `usage[].mechanism`、`prevents`、`related`）；T2 每個失效模式都有交代；T3 每個機制至少一個失效模式，或有 `not_studied`。`evidence` 用一般的四級，只有 `inferred` 可以沒有 `refs`。從 issue 來的說法，在釘到 commit（原始碼參考）或 lab 重現之前一律是 `inferred`。

`check_trace.py` 對有這兩個欄位的卡多報兩個缺口：G1 是沒有任何失效模式指到的 misuse 訊號（有 `bounds` 的用法在 `after` 的 `trips` 寫了這個訊號，也算有失效模式指到）；G2 是沒有訊號、只靠 `accepted` 或沒有 `options` 的 blind spot 交代的失效模式。兩者只報告，計數進基準檔，只能減少。另有兩個缺口，同樣只報告、只能減少：G9 是沒有 `if_not`、也沒有 `prevents`／`bounds`／`reduces` 的用法（只有 `related` 仍算缺口；所有卡都算）；G10 是沒有任何用法的 `prevents`／`bounds`／`reduces` 指到的失效模式（知道會壞、還沒寫怎麼調；只算有 `failure_modes` 的卡），報告另外印各 `side` 的小計；G11 是有 `bounds` 的用法，`after` 裡沒有任何一筆帶 `signal` 的 `trips`（上限被觸發時沒有訊號看得到；沒寫 `after` 的也算；所有卡都算），清單每一行印做法 id，括號裡是 `trips` 寫的 `counters`。

## 診斷方法（試點） {#diagnostics}

選填的最上層欄位 `diagnostics`：告警之後怎麼確認成因，以及每個方法怎麼接回監控。

| 欄位 | 內容 |
|---|---|
| `id` | 必填，kebab-case，卡內唯一；使用頁的錨點是 `#d-<id>` |
| `kind` | 必填：`builtin-live`（當下的狀態）、`builtin-history`（資料庫自己留的紀錄）、`self-diagnosis`（自動收集或自己下結論）、`external-tool`（外部工具） |
| `tool`、`answers` | 必填：指令、表名或工具名（照原樣顯示）；能回答什麼（只寫依據顯示的） |
| `bridge` | 必填，怎麼接回監控：`collector`、`custom-query`、`sampler`、`log`、`runbook`、`triggered-capture`；中文標題在 `tools/catalog.py` 的 `DIAG_BRIDGES` |
| `needs`、`keeps`、`cost`、`bridge_note`、`limits` | 選填：前提；留多久、留幾筆、重啟後在不在；依據明寫的代價；為什麼是這座橋、接到哪個訊號或 collector；依據沒有顯示的事 |
| `covers` | 選填，這張卡 `failure_modes` 或 `blind_spots` 的 id（併入 T1） |
| `evidence`、`refs`、`tested_by`、`versions` | 和其他項目相同的規則 |

`check_trace.py` 的 G8：要靠診斷才知道成因的失效模式（`distinguishes` 是 `false` 或 `"partial"`、`detected_by.blind_spots` 有東西，或只有 `accepted`；和使用頁「要靠診斷才知道成因的失效模式」那張表是同一個判斷）當中，沒有任何診斷方法涵蓋的。涵蓋是指 `covers` 含這個失效模式的 id，或含它 `detected_by.blind_spots` 的任一個 id。只算有 `failure_modes` 的卡，計數進基準檔，只能減少。

## 實驗的假設（試點） {#hypotheses}

「實測」原本只指到整個實驗。一個實驗有很多情境，為了說清楚是哪個情境證明了哪句話，實驗參考可以列出假設，卡片項目再用 `tested_by` 指過去。目前用到的卡：target 卡 MariaDB、MySQL、PostgreSQL、MongoDB、Valkey（`redis_exporter`），元件卡 vmalert、vmagent、VictoriaMetrics。

| 欄位 | 位置 | 內容 |
|---|---|---|
| `hypotheses: [{id, claim, versions, method, expect, result, limits}]` | `kind: experiment` 的參考 | `claim` 要證明的句子；`versions` 實際跑的版本（例如 `"MariaDB 11.4.13"`）；`method` 哪個情境、怎麼做；`expect.appear`／`expect.disappear` 預期出現或消失的訊號；`result` 是 `pass`／`fail`／`inconclusive`；`limits` 這個情境沒有證明什麼（選填） |
| `tested_by: ["<實驗 ref>#<假設 id>"]` | 任何 `evidence: tested` 的卡片項目 | 這個項目靠哪些假設成立 |

`validate.py` 對有 `tested_by` 的項目檢查：

- **E1**：項目是 `tested`；實驗參考同時列在 `refs`；假設存在，而且每個都是 `pass`。沒有通過的假設不能當實測的依據，要降級。
- **E2**：版本要重疊。卡片有 `versions_checked` 時，至少一個假設跑在其中一個版本上（只在 MySQL 跑過的情境不能支持 MariaDB 卡）；項目自己有 `versions` 範圍時，至少一個假設的版本在範圍內。

還沒有 `tested_by` 的實測項目由 `check_trace.py` 計成 G7，進基準檔，只能減少。假設只寫 lab 結果檔裡實際有的數字；另一個版本的結果不同時寫在 `limits`，不要併進同一個假設。

## 元件地圖 {#component-map}

元件卡可以加選填的最上層欄位 `map`，在卡片的架構頁畫出「元件裡有哪幾段、每段有哪些訊號、段與段之間的線、已知的案例經過哪幾段」。圖是 `tools/component_map.py` 產生的 inline SVG，節點是一般連結，不用 JavaScript。Prometheus 卡有圖（[架構頁 #map](architecture/prometheus.md#map)）；MariaDB 卡分成五張主題圖（[內部元件地圖](architecture/mariadb.md)、[不良 SQL 的影響路徑](architecture/mariadb-queries.md)）。

| 欄位 | 內容 |
|---|---|
| `map.rows: [{id, title, parts}]` | 由上到下的列；`parts` 是這一列由左到右的 part id。每個 part 恰好出現在一列。`~` 是空位，讓元件對齊上下列相關的元件（一列不能全是空位）；元件不換列 |
| `map.page`、`map.queries_page` | 選填：`component-map`、`-parts`、`-cases` 放的頁（預設是卡片的 `architecture` 頁），與 `component-map-queries` 放的頁（預設是 `page`）。頁面要存在；有 `page` 時那一頁要有 `component-map` 與 `component-map-parts`；有 `steps` 的 `bad_queries` 時 `queries_page` 要有 `component-map-queries` |
| `map.parts: [{id, name, anchor?}]` | 一段。`anchor` 是卡片 `architecture` 頁的錨點（`{#anchor}`），節點連到那一段；沒有對應段落就不寫，節點連到 parts 表那一列（`#part-<id>`）。id 不能是 `external` |
| `map.flows: [{from, to, to_name?, text, evidence, refs?}]` | 一條線。行程外的終點寫 `to: external` 加 `to_name`（例如 Alertmanager），畫成不能點、虛線框的方框，不算 part |
| `map.cases: [{id, title, report, steps, outcome?, signals?}]` | 一個已知案例。`report` 是 `docs/` 底下的頁面；`steps: [{part, text, evidence, refs?, also?}]` 依先後順序；`outcome: {text, evidence, refs?, title?, also?}` 是結果，`title` 是顯示在前面的標題（預設「結果」）；`signals` 是這張卡的訊號 id |
| `signals[].part`、`silent_failures[].part`、`blind_spots[].part` | 這一筆屬於哪一段。卡片有 `map` 而且用這種寫法時，每個訊號都要有 `part` |
| `map.basis` | 選填：這張圖每一句依據的版本（例如 `MariaDB 11.4.13`） |
| `map.views: [{id, title}]` | 選填：把線分成幾張圖。有 `views` 時每條線都要有 `view`，每個 view 至少一條線 |
| `map.parts[]` 的 `title`、`text`、`scope`、`when`、`params`、`counters`、`signals`、`evidence`／`refs` 或 `cites`、`also`、`versions` | 選填。`name` 是方框上的短名稱，`title` 是完整名稱；`text` 說這一段是什麼，有 `text` 就要有 `evidence`（＋`refs`）或 `cites`；`scope` 是 `per-connection`、`per-statement`、`shared`、`os` 之一；`params` 是設定名稱；`counters` 是 status 名稱，每個都要在 `map.counters`；`signals` 是這張卡的訊號 id，一個訊號可以出現在多個元件 |
| `map.flows[]` 的 `kind`、`view`、`cites`、`versions` | 選填。`kind` 是 `handoff`（交給對方）或 `blocks`（from 卡住、用完或被佔住時 to 受影響）；同一組 from、to、kind 只能有一條 |
| `map.other_versions: {parts, flows}` | 選填：`basis` 那個版本沒有、其他版本才有的元件與線，格式同 `parts`、`flows`（線不用 `view`），`versions` 必填；元件 id 不能和 `parts` 重複，也不放進 `rows` |
| `map.counters: {<status 名稱>: {ref, member}}` | 選填：每個 status 名稱的定義行（`ref` 要存在）。元件與 `bad_queries` 步驟用到的名稱都要有一筆（`other_versions` 的元件除外，它們的定義行在其他版本，見元件的 `refs`），沒有用到的不放 |
| `cites: [id, ...]` | 元件、線、`bad_queries` 的步驟與 `spreads` 可用：這一句是這張卡某個機制或失效模式的重述，依據看那一項；和 `evidence`＋`refs` 二選一 |
| `map.parts[].signals` | 訊號歸屬的第二種寫法：寫在元件上，一個訊號可以屬於多個元件，exporter 與監控層這類不屬於任何內部元件的訊號可以不寫。一張卡只能用一種寫法（和 `signals[].part` 混用會報錯） |

**箭頭的意思**：A → B 是 A 的資料或工作交給 B，或 A 卡住、出問題時 B 會受影響；有 `kind` 的線由 `kind` 標明，沒有的寫在 `text` 裡。

**`also` 的規則**（`usage[].after` 與 `usage[].queries` 的每一筆也照這個規則）：元件、`bad_queries` 的步驟與 `spreads`、`usage`、`silent_failures` 的 `also` 每筆是 `{text, evidence, refs?, tested_by?, missing?}`：`tested` 要有 `tested_by`（同樣受 E1／E2 檢查），`inferred` 要有 `missing`。案例（`cases`）的 `also` 維持原本的格式。

**畫線的規則**：只畫既有頁面已經有、帶註腳的說法。`text` 取自那一句（可以縮短，不能加新的事實），`refs` 用那一句原本的註腳 id，`evidence` 用那一句的等級。找不到帶註腳的句子支持時寫 `evidence: inferred`、不帶 `refs`，圖上畫虛線。不要為了補線去找新的來源；需要新的依據時，先把它寫進頁面（附參考），再畫線。

**案例的規則**：每一步取自 `report` 頁的句子與它的註腳，數字逐字照抄。一句裡混了不同證據等級時拆開：主句放觀察到的現象，選填的 `also: [{text, evidence, refs?}]`（步驟與 `outcome` 都可以用，檢查規則和步驟相同）放機制或推算，各自顯示證據標籤與註腳；不要用一個等級蓋過整句。

**頁面上的標記**（獨立一行；前三個放在 `map.page`，`component-map-queries` 放在 `map.queries_page`，沒寫時都是卡片的 `architecture` 頁）：

| 標記 | 換成 |
|---|---|
| `<!-- component-map: <卡片 id> -->` | 地圖與「線的依據」表（`#map-flows`）：每條線的說明、證據等級與註腳 |
| `<!-- component-map-parts: <卡片 id> -->` | 「每一段有什麼」表（`#map-parts`）：每段的訊號（連到元件頁）、靜默失效、盲區、出現在哪個案例；每列有 `#part-<id>` |
| `<!-- component-map-cases: <卡片 id> -->` | 每個案例一節（`#case-<id>`）：標上步驟編號的圖、步驟、結果、看哪些訊號、完整內容的連結 |
| `<!-- component-map-queries: <卡片 id> -->` | 每種有 `steps` 的 `bad_queries` 一節（`#query-<id>`）：定義、圖（步驟的元件用強調色與步驟編號，`spreads` 提到的元件只有強調色框線，只畫兩端都在這兩類元件裡的線）、步驟、「波及誰」表、看得到與看不到、接著會走到、順序；卡片有任何 `usage[].queries` 或 `bad_queries[].failure_modes` 時，最後是「限住它的做法」（`queries` 指到這種查詢的做法，與 `failure_modes` 連到的失效模式各自被哪些做法避免、限縮或降低機會） |

**兩種元件寫法各自的輸出**：卡片有 `map.views` 時，`component-map` 每個 view 一節（`#view-<id>`），各有一張只畫那個 view 的線的圖（方框位置每張都一樣，沒畫到線的元件淡化）與線的表（從 → 到、種類、說明、依據）；`kind: handoff` 是細線箭頭，`kind: blocks` 是粗線平頭。方框第二行是訊號數與 status 計數數。元件有 `text` 時，`component-map-parts` 依列分節（`#row-<id>`），每個元件一塊（`#part-<id>`：名稱、範圍、依據、說明、什麼時候用到、參數、status 計數、訊號、另外、版本、線、出現在哪些查詢），最後是「其他版本才有的」（`#map-other-versions`）；這時頁面自己的標題帶 `#map-parts`。沒有 `views`、元件沒有 `text` 的卡（Prometheus）輸出照舊。

**依據這一格**：有 `evidence` 的印證據標籤與註腳（`tested` 也是標籤加實驗的註腳）；用 `cites` 的寫「同」加上那個機制或失效模式在資料庫使用頁的連結；有 `versions` 的加版本標籤與 `note`；`also` 每句各自帶標籤與註腳；`inferred` 的句子後面印「缺：」加 `missing`。沒有 `map` 的卡，`bad_queries` 的步驟與波及印在資料庫使用頁「寫得不好的查詢」表下面（`steps[].part` 是純文字，不畫圖）。

`hooks/refs.py` 在其他處理之前替換標記，所以表裡的 `[^key]` 會變成註腳。`tools/validate.py` 檢查欄位（`tools/catalog.py` 的 `check_component_map`）與標記；`tools/check_docs_links.py` 把標記產生的錨點算進頁面，並檢查標記產生的連結與註腳。`catalog/map.yaml` 的 `cards.<id>.map` 是同一份資料的文字版（parts 的訊號與筆數、flows 的起訖與證據、cases 的步驟順序與訊號；有新欄位時另有 `basis`、`views`、每條線的 `kind`／`view`／`cites`、元件的 `scope`、`counters`，以及有 `steps` 的查詢 `queries: [{id, case, steps, spreads: [{via, to}], continues}]`；`rows` 不含空位），給 skill 與 AI 讀，不用讀圖。`map` 的元件、線、`other_versions` 與它們的 `also` 都經過 E1／E2 檢查；`cases` 不檢查。G7 不算 `cases` 與 `flows`（Prometheus 卡的線與案例重述既有頁面的句子）。檢查版面：`python3 tools/component_map.py <卡片 id> [--case <案例 id> | --view <view id> | --query <查詢 id>]` 印出 SVG；有 `views` 的卡，`tests/test_component_map_views.py` 對每張圖檢查線段不穿過方框與列標題、同一邊的落點至少隔 8、沒有兩條線段重疊、字級不小於 10。

### 系統地圖（跨卡） {#system-map}

系統地圖把幾張卡畫在同一張圖上：一列一個行程，方框是行程裡的一段，線是段與段的關係，每張卡的訊號掛在各自的段上。它不是任何一張卡的 `map`（成員卡之後還可以有自己的內部地圖），是獨立的檔案 `catalog/systems/<名稱>.yaml`。目前有一張：[VictoriaMetrics 系統地圖](architecture/vm-system.md)（`catalog/systems/vm.yaml`，成員是 vmagent、VictoriaMetrics、vmalert）。

| 欄位 | 內容 |
|---|---|
| `id`、`name` | `id` 是 kebab-case，不能和卡片 id 或另一個系統地圖相同，頁面上的標記用它；`name` 是圖的標題 |
| `members: [卡片 id, ...]` | 畫進這張圖的卡 |
| `map.basis`、`map.page` | `basis` 選填（依據的版本）；`page` 必填，那一頁要有 `<!-- component-map: <id> -->` 與 `<!-- component-map-parts: <id> -->`，標記不能放在別頁 |
| `map.views`、`map.rows` | 和卡片的 `map` 相同：必須分 view，每條線一個 view、每個 view 至少一條線；`rows` 可以放空位（`~`）。`rows[].label` 選填：列標題太長、會擋到進方框上緣的線時，圖上的色帶改印這個短名稱，表格仍用 `title` |
| `map.parts[]` 的 `card`、`anchor` | 這一段屬於哪張成員卡（必填）；`anchor` 是那張卡 `architecture` 頁的 `{#anchor}`，表格裡的段名連到那裡 |
| `map.parts[]` 的 `signals`、`silent_failures`、`blind_spots` | 歸屬寫在段上：那張卡的訊號 id、`silent_failures[].id`、`blind_spots[].id`（不同卡的 id 相同也只在自己的卡裡找）。每張成員卡的每個訊號都要掛在至少一段，一個訊號可以掛多段；靜默失效與盲區可以不掛，沒掛的會列在表後 |
| `map.parts[]` 的 `external: true` | 行程外的端點（被抓的 target、Alertmanager）：只有 `id`、`name`、`title`，排在某一列裡，畫成不能點、虛線框的方框；線照一般的線寫它的 id。系統地圖不用 `to: external`／`to_name` |
| `map.flows: [{from, to, kind, view, text, evidence, refs?}]` | 和卡片的線相同 |
| 卡片的 `silent_failures[].id` | 選填，kebab-case，同一張卡裡不重複，也不和 `blind_spots[].id` 相同；只當系統地圖引用的把手，不改變任何頁面 |

和卡片 `map` 的差別：沒有 `cites`、`counters`、`cases`、`other_versions`、`queries_page`，段沒有 `text`、`scope`、`when`、`params`（出現就報錯）；只有 `component-map` 與 `component-map-parts` 兩個標記。**畫線的規則和卡片的地圖相同**：每條線重述成員卡的架構頁或報告已有的一句話，`refs` 用那一句的註腳、`evidence` 用那一句的等級，找不到帶註腳的句子就寫 `inferred`（虛線）。

輸出：`component-map` 每個 view 一張圖與線的表（行程外的端點後面加「（行程外）」）；`component-map-parts` 依列分節（`#row-<id>`），每列一張表（段落｜行程｜訊號｜靜默失效｜盲區，每段有 `#part-<id>`），表後列出沒有訊號的段、任何一張圖都沒有線的段、成員卡裡沒有掛到任何一段的靜默失效與盲區。`catalog/map.yaml` 的 `systems.<id>` 是同一份資料的文字版。檢查在 `tools/catalog.py` 的 `check_system_map`；`python3 tools/component_map.py <系統 id> --view <view id>` 印出一張圖的 SVG。

## 監控查詢 {#monitor-queries}

元件卡可以加選填的最上層欄位 `monitor_queries`：exporter 每個 collector 送的 SQL 在資料庫裡依序讀哪些元件、工作量與 series 數跟什麼成正比、拿哪些別的工作也要的鎖、在 `map.basis` 版本上的結果。一筆是一個 collector，或送同一類 SQL、讀同一處的幾個 collector。目前 MariaDB 卡有三筆（[監控查詢讀哪裡](architecture/mariadb-monitoring.md)）。

| 欄位 | 內容 |
|---|---|
| `id` | kebab-case，卡片裡不重複；頁面錨點是 `#mq-<id>` |
| `collectors: [名稱, ...]` | exporter 的 collector 名稱；一個名稱只能出現在一筆 |
| `default` | `true` 或 `false`：不加旗標時這個 collector 會不會跑 |
| `sends: {text, evidence, refs}` | 一次 scrape 送什麼 SQL、送幾條、一條對應什麼 |
| `work: {by, text, evidence, refs, missing?, also?}` | 資料庫回答它的工作量跟什麼成正比 |
| `series: {by, text, evidence, refs, missing?, also?}` | 送出的 series 數跟什麼成正比 |
| `by` | 非空清單，值是 `fixed`（固定）、`connections`（連線數）、`tables`（表的數量）、`transactions`（交易數）、`accounts`（帳號數）、`buffers`（performance_schema 緩衝的大小）、`files`（檔案數）、`channels`（複寫通道或 worker 數）、`statements`（不同語句的種類數）、`schemas`（schema 數）；`fixed` 不能和別的值一起 |
| `holds: [{part, text, evidence, refs}]` | 途中拿的、別的工作也要拿的鎖；沒有寫 `[]`。`part` 是 `map.parts` 的 id，而且要是這一筆的某一步 |
| `steps` | 依序讀到的元件，格式與檢查同 `bad_queries[].steps`（另外 `tested` 要有 `tested_by`）。`on_basis.state` 是 `fails` 或 `absent` 時可以沒有 |
| `order_note` | 選填：步驟的順序有多確定 |
| `on_basis: {state, text, evidence, refs, also?}` | 在 `map.basis` 版本上的結果。`state`：`ok`（有資料）、`empty`（成功但沒有列，`text` 寫哪個設定打開後才有列）、`fails`（語句失敗）、`absent`（預設安裝沒有那個引擎或 plugin） |
| `placement`、`placement_why` | 選填，兩個一起寫：`main`（留在主要的 job）、`slow`（移到間隔較長的 job）、`on-demand`（平常不開，要查時才開），與一句理由 |

每一句照證據的規則：`inferred` 要有 `missing`，`tested` 要有 `tested_by`；只寫讀過的原始碼行撐得住的話。`map.monitor_page`（選填，預設是 `map.page`）那一頁要有獨立一行的 `<!-- component-map-monitor: <卡片 id> -->`，換成：

- 分類總表（`#mq-table`）：依 `work.by` 的第一個值分組（`#mq-by-<值>`，順序同上表，`fixed` 最後），每筆一列：collector、預設、送什麼、工作量、拿的鎖、series 數、在基準版本上；有任何一筆寫了 `placement` 才多一欄「建議」。
- 總圖（`#mq-map`）：方框位置和元件地圖相同，每個方框標上讀到它的筆數，沒讀到的淡化，不畫線；下面是方框 → collector 的表。
- 每筆一節（`#mq-<id>`）：標上步驟編號的圖（不畫線）、送什麼、工作量、series 數、拿的鎖、在基準版本上、步驟、順序。

`component-map-parts` 的每個元件會多一行「讀這裡的監控查詢」，連到那一筆的那一步。`catalog/map.yaml` 的 `cards.<id>.monitor_queries` 是文字版（`id`、`collectors`、`default`、`work_by`、`series_by`、`on_basis`、`placement`、`steps` 的元件 id）。檢查在 `tools/catalog.py` 的 `check_monitor_queries`；`python3 tools/component_map.py <卡片 id> --monitor <id 或 all>` 印出一張圖的 SVG。

## 新增一個監控元件或 target

1. 在 `catalog/components/`（監控元件）或 `catalog/targets/`（exporter 加上它背後的服務）新增 `<id>.yaml`，格式照 `catalog/components/prometheus.yaml`。必填：`id`、`name`、`kind`、`family`、`status`、`stages`、`role`、`signals`。
2. 每個訊號要有：`id`、`tier`（1 基本 monitor of monitor／2 預警／3 根因）、`question`、`signal`、`metrics`、`evaluate_on`、`evidence`、`source`、`refs`、`upstream`、`rules`。Target 卡另外要回答 `catalog/target-pattern.yaml` 的標準問題，訊號可用 `aspect` 分成 exporter、stability、usage、ha。
3. 規則放在 `rules/<id>/` 或 `rules/targets/`。每條要有 `labels.tier`（字串）與 `annotations.runbook_url`，指向 `https://hahasula.github.io/alert-trust/components/<卡片 id>/#<訊號 id>`。`x == 0` 這類資料消失時會回傳空的規則，要搭配 `absent`／`unless`，或用 `annotations.absence_covered_by` 指出補位的規則。
4. 新來源放 `catalog/sources.d/<id>.yaml`，新參考放 `catalog/refs.d/<id>.yaml`。
5. 執行：

```bash
python3 tools/validate.py
python3 tools/build_pages.py
python3 -m unittest discover -s tests
promtool check rules rules/<id>/*.yml
```

## Plugin 與 skill {#plugins}

Claude Code plugin 依元件拆開，全部列在 `.claude-plugin/marketplace.json`，版號相同（每個 `plugin.json` 的 `version` 一致，marketplace 的項目不寫版號）：

| Plugin | 目錄 | Skill（`/<plugin>:<skill>`） |
|---|---|---|
| `alert-trust-core` | `plugins/core/` | `selfcheck`、`env-profile`、`rule-review`、`prometheus`、`victoriametrics`、`alertmanager`、`policy-lint`；共同流程 `references/five-sections.md` |
| `alert-trust-host` | `plugins/host/` | `host` |
| `alert-trust-<db>` | `plugins/<db>/` | `<db>`：mysql、mariadb、postgresql、valkey、mongodb、etcd、tidb、yugabytedb、clickhouse |

- 每個資料庫與主機的 plugin 依賴 core（`plugin.json` 的 `dependencies`）。plugin 讀不到別的 plugin 的檔案，所以共用的資料用 symlink 放進每個 plugin 目錄：`catalog`、`tools`、`rules`、`env` 指到 repo 根目錄，`references` 指到 `../core/references`，資料庫 plugin 另有 `queries`。從 git marketplace 安裝時 symlink 會被複製成實際檔案；`docs/`、`lab/` 不帶，skill 改讀網站。
- 元件 skill 照 `plugins/core/references/five-sections.md` 檢查自己的卡片；skill 裡只寫這個元件專屬的部分，訊號清單在執行時從 `catalog/` 讀。
- 上層 skill（`selfcheck`、`rule-review`）讀 `catalog/map.yaml` 的 `cards.<id>.plugin` 與 `plugins.<name>.skills` 分派；元件 plugin 沒裝時只做通用的正確觀測檢查，並提示要裝哪個。
- 不裝 plugin、直接讀 repo（例如 opencode）時，skill 裡的 `$AT` 是 repo 根目錄、`$REF` 是 `plugins/core/references`。

新增一個資料庫：卡片加進 `tools/build_map.py` 的 `PLUGINS`（`dir`、`skills`），建立 `plugins/<db>/.claude-plugin/plugin.json`、`plugins/<db>/skills/<db>/SKILL.md` 與上面的 symlink，再加進 `marketplace.json`。`tests/test_plugins.py` 會檢查這些是否一致。

## 證據怎麼引用

| 證據 | 寫法 |
|---|---|
| 原始碼 | 加到 `catalog/refs-code.src.json`：`"key": [repo, tag, path, 關鍵字]`，再跑 `python3 tools/gen_code_refs.py` 產生釘在行號的連結 |
| 實驗 | 在 `catalog/refs.d/` 加 `kind: experiment`，`url` 指向 `lab/` 的結果檔 |
| 頁面 | 句子後面寫 `[^key]`，建置時自動變成註腳 |
| 元件卡 | 訊號或失效方式加 `refs: [key]` |

只有實際觀察到的結果才標 `tested`。圖說分開寫機制（原始碼）與這組數據（實驗條件）。

## 加一個實驗

- 放在 `lab/<名稱>/`：`README.md`（怎麼跑、限制）、`compose.yml`、腳本、`results/`（原始輸出與摘要）。
- 保持輕量：小容器、短時間、不做負載測試；用自己的 compose project 名稱與 port，結束後清掉。
- 每組條件只跑一次時，要說明相位或抖動造成的波動；能跑多組就跑多組。

## 公開範圍

可以放可重現的實驗、機制、版本比較與通用範本。不要放特定環境的數字、主機名稱、拓撲或內部決策；真實環境的 `env/*.yaml` 與報告不要 commit。
