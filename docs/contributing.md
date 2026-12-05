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

**寫得不好的查詢**用卡片的 `bad_queries` 列出：`[{case, signals, visible, not_visible, refs}]`，每一種壞用法對應到哪些 misuse 訊號、看得到什麼、exporter 看不到什麼。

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
| `usage[].side` | 選填，這筆做法由哪一側動手：`db`、`sql`、`ops`（見下）；`kind: monitoring` 的用法不標 |
| `failure_modes[].side` | 選填，`trigger` 寫的成因在哪一側：`db`、`sql`、`ops` |

這三個欄位決定[資料庫使用](usage/index.md)各頁的分組：歸到機制的用法放在那個機制底下，`kind: monitoring` 放在「監控要先設定的」，其餘放在「其他設定與限制」。

`side` 的三個值（中文名稱在 `tools/catalog.py` 的 `SIDES`）：

| 值 | 意思 |
|---|---|
| `db` | 資料庫：參數、容量、拓撲 |
| `sql` | SQL 與應用：語句、交易寫法、schema、index、資料模型、連線方式。MongoDB、Valkey 指查詢、指令的用法與 key／文件的設計 |
| `ops` | 操作與版本：操作程序（什麼時候做 DDL、備份與重啟的順序）、升級到修正的版本 |

使用頁每個機制的「怎麼優化、優化後看什麼」依 `usage[].side` 分成「調資料庫」（`db`、`ops`）與「調 SQL 與應用」（`sql`）兩個小表；沒有任何用法 `prevents` 指到的失效模式，依它的 `side` 在對應的小表列一行「還沒有寫怎麼調」。「做了之後看哪個訊號」由 `prevents` 指到的失效模式的 `detected_by.signals` 帶出來。

寫 `if_not`、`prevents` 的兩條規則：

1. `if_not` 的每個子句都要被這筆的參考或 `tested_by` 支持；寫不出依據就不寫。
2. `prevents` 只在失效模式的 `trigger` 就是「沒照這筆做」（同一個參數、同一種寫法或同一個設定）時才連；只是同一個機制不算，那種用 `related`。

`validate.py` 的三道檢查：T1 指到的 id 都存在（含 `usage[].mechanism`、`prevents`、`related`）；T2 每個失效模式都有交代；T3 每個機制至少一個失效模式，或有 `not_studied`。`evidence` 用一般的四級，只有 `inferred` 可以沒有 `refs`。從 issue 來的說法，在釘到 commit（原始碼參考）或 lab 重現之前一律是 `inferred`。

`check_trace.py` 對有這兩個欄位的卡多報兩個缺口：G1 是沒有任何失效模式指到的 misuse 訊號；G2 是沒有訊號、只靠 `accepted` 或沒有 `options` 的 blind spot 交代的失效模式。兩者只報告，計數進基準檔，只能減少。另有兩個缺口，同樣只報告、只能減少：G9 是沒有 `if_not` 也沒有 `prevents` 的用法（所有卡都算）；G10 是沒有任何用法 `prevents` 指到的失效模式（知道會壞、還沒寫怎麼調；只算有 `failure_modes` 的卡），報告另外印各 `side` 的小計。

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

「實測」原本只指到整個實驗。一個實驗有很多情境，為了說清楚是哪個情境證明了哪句話，實驗參考可以列出假設，卡片項目再用 `tested_by` 指過去。目前只有 MariaDB 卡與它的兩個 lab 有。

| 欄位 | 位置 | 內容 |
|---|---|---|
| `hypotheses: [{id, claim, versions, method, expect, result, limits}]` | `kind: experiment` 的參考 | `claim` 要證明的句子；`versions` 實際跑的版本（例如 `"MariaDB 11.4.13"`）；`method` 哪個情境、怎麼做；`expect.appear`／`expect.disappear` 預期出現或消失的訊號；`result` 是 `pass`／`fail`／`inconclusive`；`limits` 這個情境沒有證明什麼（選填） |
| `tested_by: ["<實驗 ref>#<假設 id>"]` | 任何 `evidence: tested` 的卡片項目 | 這個項目靠哪些假設成立 |

`validate.py` 對有 `tested_by` 的項目檢查：

- **E1**：項目是 `tested`；實驗參考同時列在 `refs`；假設存在，而且每個都是 `pass`。沒有通過的假設不能當實測的依據，要降級。
- **E2**：版本要重疊。卡片有 `versions_checked` 時，至少一個假設跑在其中一個版本上（只在 MySQL 跑過的情境不能支持 MariaDB 卡）；項目自己有 `versions` 範圍時，至少一個假設的版本在範圍內。

還沒有 `tested_by` 的實測項目由 `check_trace.py` 計成 G7，進基準檔，只能減少。假設只寫 lab 結果檔裡實際有的數字；另一個版本的結果不同時寫在 `limits`，不要併進同一個假設。

## 元件地圖 {#component-map}

元件卡可以加選填的最上層欄位 `map`，在卡片的架構頁畫出「元件裡有哪幾段、每段有哪些訊號、段與段之間的線、已知的案例經過哪幾段」。圖是 `tools/component_map.py` 產生的 inline SVG，節點是一般連結，不用 JavaScript。目前只有 Prometheus 卡有（[架構頁 #map](architecture/prometheus.md#map)）。

| 欄位 | 內容 |
|---|---|
| `map.rows: [{id, title, parts}]` | 由上到下的列；`parts` 是這一列由左到右的 part id。每個 part 恰好出現在一列 |
| `map.parts: [{id, name, anchor?}]` | 一段。`anchor` 是卡片 `architecture` 頁的錨點（`{#anchor}`），節點連到那一段；沒有對應段落就不寫，節點連到 parts 表那一列（`#part-<id>`）。id 不能是 `external` |
| `map.flows: [{from, to, to_name?, text, evidence, refs?}]` | 一條線。行程外的終點寫 `to: external` 加 `to_name`（例如 Alertmanager），畫成不能點、虛線框的方框，不算 part |
| `map.cases: [{id, title, report, steps, outcome?, signals?}]` | 一個已知案例。`report` 是 `docs/` 底下的頁面；`steps: [{part, text, evidence, refs?, also?}]` 依先後順序；`outcome: {text, evidence, refs?, title?, also?}` 是結果，`title` 是顯示在前面的標題（預設「結果」）；`signals` 是這張卡的訊號 id |
| `signals[].part`、`silent_failures[].part`、`blind_spots[].part` | 這一筆屬於哪一段。卡片有 `map` 時每個訊號都要有 `part` |

**箭頭的意思**：A → B 是 A 的資料或工作交給 B，或 A 卡住、出問題時 B 會受影響；是哪一種寫在 `text` 裡。

**畫線的規則**：只畫既有頁面已經有、帶註腳的說法。`text` 取自那一句（可以縮短，不能加新的事實），`refs` 用那一句原本的註腳 id，`evidence` 用那一句的等級。找不到帶註腳的句子支持時寫 `evidence: inferred`、不帶 `refs`，圖上畫虛線。不要為了補線去找新的來源；需要新的依據時，先把它寫進頁面（附參考），再畫線。

**案例的規則**：每一步取自 `report` 頁的句子與它的註腳，數字逐字照抄。一句裡混了不同證據等級時拆開：主句放觀察到的現象，選填的 `also: [{text, evidence, refs?}]`（步驟與 `outcome` 都可以用，檢查規則和步驟相同）放機制或推算，各自顯示證據標籤與註腳；不要用一個等級蓋過整句。

**頁面上的標記**（獨立一行，只能放在卡片的 `architecture` 頁）：

| 標記 | 換成 |
|---|---|
| `<!-- component-map: <卡片 id> -->` | 地圖與「線的依據」表（`#map-flows`）：每條線的說明、證據等級與註腳 |
| `<!-- component-map-parts: <卡片 id> -->` | 「每一段有什麼」表（`#map-parts`）：每段的訊號（連到元件頁）、靜默失效、盲區、出現在哪個案例；每列有 `#part-<id>` |
| `<!-- component-map-cases: <卡片 id> -->` | 每個案例一節（`#case-<id>`）：標上步驟編號的圖、步驟、結果、看哪些訊號、完整內容的連結 |

`hooks/refs.py` 在其他處理之前替換標記，所以表裡的 `[^key]` 會變成註腳。`tools/validate.py` 檢查欄位（`tools/catalog.py` 的 `check_component_map`）與標記；`tools/check_docs_links.py` 把標記產生的錨點算進頁面。`catalog/map.yaml` 的 `cards.<id>.map` 是同一份資料的文字版（parts 的訊號與筆數、flows 的起訖與證據、cases 的步驟順序與訊號），給 skill 與 AI 讀，不用讀圖。`map` 裡的項目重述既有頁面的句子，不計入 G7。檢查版面：`python3 tools/component_map.py <卡片 id> [--case <案例 id>]` 印出 SVG。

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
