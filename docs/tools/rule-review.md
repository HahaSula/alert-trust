# 檢查 rule 檔的流程

這頁是[〈調整 rule 與 scrape〉第 4 步](../guide/change-rules.md#step-4)的細節。
{: .at-crumb }

**輸出是建議，不是判決。**第一次回覆就給只看檔案說得出的建議（永遠不會響或一直在響的 rule、job 對不上、監控系統本身沒被監控、timeout 設定），缺的資料先用保守假設並寫明，再逐輪補問、更新同一份報告。手上只有部分資料時，見[從哪裡開始](start.md)。

拿到別人的 rule 檔時，**先確認監控體系與每個 metric 的來源，再確認監控基礎設施，最後才看每條 rule**。只看 rule 的時間契約，會漏掉更根本的兩類問題：

- rule 讀的 metric 根本沒有人在抓：job 名稱對不上、被 `metric_relabel_configs` 丟掉。這種 rule 永遠回傳空、永遠不會響。
- 負責評估這些 rule 的 Prometheus 或 vmalert 自己變慢、掛掉、寫不進去時，沒有人知道。

<!-- figure: rule-review-flow -->

**圖**　`rule-review` 的五個步驟。第 3 步和第 4 步之間是一道關卡：基礎設施的第 1 級缺口沒有處理前，後面的結論都要加註。
{: .at-caption }

## 怎麼跑

用 Claude Code plugin（安裝 `alert-trust-core`，資料庫另裝 `alert-trust-<db>`，見[參與與擴充](../contributing.md#plugins)）：

```text
/alert-trust-core:rule-review my-rules/*.yml
```

rule 裡有資料庫的 metric 時，它依 `catalog/map.yaml` 把每個資料庫交給對應的 `/alert-trust-<db>:<db>`；沒裝的只做通用的正確觀測檢查，並告訴你要裝哪個 plugin。

不用 skill、自己跑工具時，先用一鍵入口（盤點 → metric 來源 → lint → 時間契約）：

```bash
python3 tools/review.py --rules my-rules/*.yml --config prometheus.yml --alertmanager alertmanager.yml --out report
```

單獨跑某一步時，加 `--inventory report/inventory.yaml` 共用同一份盤點：

```bash
# 第 2 步：每個 metric 的來源（有 prometheus.yml 就一定要給）
python3 tools/check_metric_sources.py --rules my-rules/*.yml --config prometheus.yml --out report
# 回答報告最後的問題，寫進 env/<name>.sources.yaml（格式見 env/sources.example.yaml），再跑一次
python3 tools/check_metric_sources.py --rules my-rules/*.yml --config prometheus.yml --answers env/<name>.sources.yaml --out report

# 第 3 步，只有檔案時（離線）
python3 tools/rules_to_snapshot.py --out snapshot --ruler prom-a my-rules/*.yml --ruler meta meta-rules/*.yml
python3 tools/check_coverage.py --env env/<name>.yaml --snapshot snapshot --out report

# 第 2、3 步，連得到 ruler 時（以實際資料為準）
python3 tools/collect.py --out snapshot --prom prom-a=http://localhost:9090
python3 tools/check_metric_sources.py --rules my-rules/*.yml --config prometheus.yml --live snapshot/prom-a/metric_jobs.json --out report
python3 tools/check_coverage.py --env env/<name>.yaml --snapshot snapshot --out report --live
```

```bash
# 第 4 步：時間契約；不合格時同時給「改 rule」與「改環境」兩個方向
python3 tools/fit_contracts.py --rules my-rules/*.yml --stack prometheus \
    --scrape-interval 30s --scrape-duration 20s --eval-interval 30s --job-interval mysql=60s --job-duration mysql=45s \
    --out report --write-fitted report/fitted-rules.yml
```

第 4 步的公式見[信任契約](../contracts.md)，也可以用[契約計算器](calculator.md)手動代入數字。

還沒有基準值（不知道 `scrape_interval`、`scrape_timeout` 該設多少）時，先看 [scrape 與 evaluation 的基準值怎麼定](baseline.md)，再用 `fit_contracts.py --baseline` 由量到的耗時推出建議值。

## 第 4 步：不合規格時給兩個方向

`fit_contracts.py` 的報告不是只列 FAIL，而是照這個順序：

1. **環境本身合不合**：scrape 耗時有沒有超過 `scrape_interval`、rule group 有沒有在 interval 內跑完、lookback。不合時開頭就寫「目前規格不合」與怎麼改。
2. **在目前規格下合格的 rule**，附邊際。
3. **不合格的 rule**：
    - 方案 A：改 rule 配合現在的環境。工具算出最短的合格視窗，`--write-fitted` 另存一份改好的 rule 檔，原檔不動。代價是視窗變長，短暫尖峰反應變慢。
    - 方案 B：不改 rule，改環境。該 job 的 `scrape_interval` 至多多少，或加 `query_offset` ≥ 尖峰 scrape 耗時（Prometheus 2.53 起）。代價是 scrape 負載增加，或每條 rule 都晚判斷。
4. **一次讓所有 rule 合格的環境設定**，依 job 分列。

### 視窗是刻意選的時候 {#keep-range}

`[1m]` 這種短視窗常常就是要「最近 1 分鐘」的語意，拉長會改變 rule 的意思。

- 視窗 ≤ 2 倍 `scrape_interval` 或短於契約最短值時，工具會先問「這個視窗是刻意的嗎？」：每條 rule 一題（`keep_range.<rule>`），每輪第一條還沒回答的一定排在前 3 題，某幾條答「不知道」不影響其他條。
- 短不短和 `fit_contracts.py` 用同一個公式（job 的 S、`-dedup.minScrapeInterval`、vmalert 的 L − D；沒量時 d = τ、k 至少 1）。
- 報告先列保留語意的做法、再列改視窗，`--write-fitted` 也不會改這些 rule（標 `keep_range: unknown`）。
- 和原檔不同的視窗一律標「語意已改，未確認」，不算符合。
- 回答方式：rule 加 annotation `keep_range: "true"`、用 `--keep-range <rule 名稱>`，或在 answers 檔寫 `keep_range.<rule>: true／false`。

保留時，報告列的做法：

| 做法 | 效果 | 代價 |
|---|---|---|
| 縮短該 job 的 `scrape_interval` | 視窗內 sample 變多，「最近 R」才真的有 R 的精度 | scrape 負載與 sample 數增加 |
| 加 `query_offset` ≥ d | 視窗不必多涵蓋 d | 每條 rule 晚 d 判斷 |
| Prometheus 3.x `anchored`（實驗功能，`--enable-feature=promql-extended-range-selectors`） | `rate`、`increase`、`delta`、`changes`、`resets` 用視窗前的最後一個 sample 當起點，視窗內只要 1 個 sample；不外推，值是兩端的實際差 | 實驗功能，語法和行為可能改；只能在開了 flag 的 Prometheus 上用 |

### 回答會寫回去 {#answers}

每個回答寫進 answers 檔或 `report/inventory.yaml`（標 `confirmed: true`），加 `--merge` 重跑後再看下一輪問題；答過的不會再問。

- 問題依「答案可能推翻幾個結論 × 答錯的代價」排序，卡片上的 `must_ask`（例如 etcd 的 `--metrics`、exporter 的逾時 flag、vmalert 的資料延遲 L 與 dedup）只要環境裡有那個元件就會排在前面。
- 卡片的 `must_ask[].effects` 寫了回答會改變什麼：例如 etcd `--metrics` 答 basic 後，讀 `grpc_server_handling_seconds_bucket` 的 rule 標「這個設定下沒有資料」，時間契約算「沒有資料」，摘要的偵測那一列與覆蓋檢查也跟著改。
- answers 檔的 `facts` 可以寫巢狀（`facts: {etcd: {metrics-level: basic}}`）或扁平（`facts: {etcd.metrics-level: basic}`）。
- 有 critical rule 而沒有給通知時限時，「這類故障要在幾分鐘內通知到人？」是必問；回答寫成 `notify_within: 5m`，摘要會把推算的最壞時間和它比，超過的逐條列出。

### 回答前、答不出來、延後時 {#unanswered}

卡片的 must_ask 有 `default`（例如 etcd `--metrics` 預設 basic）時，回答前就用預設值套用 effects，標「假設：預設值」，受影響的 rule 照算「沒有資料」。

- 上一輪在前 3 題、還沒回答的 must_ask，`--merge` 後記進 `deferred`，下一輪排第 1 題，直到回答或寫進 `answered`／`unknown`；其他要延後的題目寫 `deferred: [題目 id]`。
- 答「不知道／沒權限」寫 `unknown: [題目 id]` 或把值寫 `unknown`：不再問，摘要的「假設」寫出改用的假設。
- `unknown`／`deferred`／`answered` 的 id 和 `approved` 的 rule 對不到任何題目或 rule 時，工具警告並列出相近的 id（`inventory.md`「沒有對到題目的 id」）；`failrun`、`max_consecutive_failures` 代表所有 job 的「最長連續失敗」題。
- `keep_range` 只記「這個視窗是刻意的嗎？」的直接回答；同意提案寫 `approved: [{rule, change, round}]`；沒有 range selector 的 rule 不記 `keep_range`。

### 提案檔檢查 {#proposal-check}

- `review.py`（或單獨跑 `tools/proposal_check.py`）把交付檔案裡的 `.invalid`、`example.com` 佔位值列成「上線前要換」，不當成環境的發現；
- 加 `--original <原 rule> --original-config <原 prometheus.yml>` 時，只改了 `scrape_interval` 沒改 group `interval`（或反過來）的 group 標「E 與 S 不一致」；
- 新加的 rule 沒有 firing／不 firing 的 promtool 測試（`--tests`），或和上游 ref 同名卻沒寫釘住的 url、也沒標「依結構改寫，非原文」時列出來。

- rule group 有 `interval` 時，報告的假設寫明那個 group 的 E 用 group `interval`。

### 偵測時間估算 {#notify-estimate}

- `--notify-within` 會列出每個輸入值的來源（檔案、預設或假設）與敏感度（d、L、k 各多一步時總時間變多少），離需求不到 30 秒時警告；
- 建議改了 `scrape_timeout` 時，舊的 scrape 耗時標「需要重新量」：舊的 d_max 被截斷時，工具不拿 d = τ 推新的 τ 下限（τ ≥ τ ÷ 0.9 永遠不成立），方案 B 與基準值都停在「需要重新量」。


- **d 分失敗路徑與值路徑**：`up == 0`、`absent(up)`、`absent()`（series 消失）要等 scrape 失敗才成立，target 沒有回應時最多等 τ 才寫入（逾時後 `up` 變 0、series 寫入 stale 標記[^bl-p3-scrape-ctx][^bl-p3-failed-stale][^bl-p3-up-health]），所以用 d = τ；讀成功 scrape 的值的 rule 才用量到的 d，表格每列寫明。
- 量到的 d_max 大於有效 τ（或 S）時，報告與盤點標「量到的耗時超過期限，可能是 timeout 被截斷前的值或設定和實際不符」，列成問題，不拿來算。
- vmalert 的 `-dedup.minScrapeInterval` 大於 S 時不加進通知時間：持續的條件在 dedup 30s 與沒有 dedup 時 alert 時間相同（8 次），但只持續一次 scrape 的失敗 6 次有 2 次被 dedup 去掉、沒有響[^exp-vm-dedup-notify][^vm-dedup-samples]，工具在 dedup 的輸入旁註明。
- k 只有在量到最長連續失敗（answers 的 `measured.<job>.max_consecutive_failures` 或 `--job-failrun`）時才標 measured（量到 0 次寫「取下限 k = 1」）；只有失敗次數（`up0_count`、`failures_per_window` 或 `--job-k-assumed`）時標「上限／假設」，盤點會問「最長連續失敗幾次？」並附查詢。
- 本機 promtool 的主版本和目標 Prometheus 不同（例如 2.x 對 3.x）時，報告的假設會警告 promtool 測試的結果不代表目標的語意（3.x 的 range 視窗左開）。
- 預期失敗的示範測試，檔名用 `*.expect-fail.test.yml`、檔頭註解「預期失敗」。
- ruler 是 vmalert 時，promtool 測試結果只代表 Prometheus 語意，`vmalert -dryRun` 只驗語法。

### 視窗與 recording rule {#window-notes}

視窗內實際看得到的 sample 數約是 R ÷ I。`scrape_interval` 比 R 的一半還長時，「最近 R」的精度其實由 `scrape_interval` 決定，不是由 R 決定。各函式需要幾個 sample 見[各 range 函式需要的視窗](../contracts.md#range-functions)。

讀 recording rule 的 rule，要調的是上游 recording rule 所在 group 的 `interval`，不是 `scrape_interval`；工具會分開標示。

### 「一次 scrape 失敗會讓 `for` 重新計時」要怎麼測 {#for-reset-test}

說「一次失敗就重新計時、改成 `last_over_time` 就不會」時，證據是一對 promtool 測試：原本的 rule 在失敗下被重置、提案的寫法照常 firing。**模擬 scrape 失敗要用 `stale`，不要用 `_`。**

| `input_series` 的值 | 對應的情況 | instant selector 在下一次評估 |
|---|---|---|
| `stale` | scrape 失敗：Prometheus 寫入 staleness marker | 立刻變空，pending 被刪、`for` 從頭算 |
| `_` | 這個時間點沒有 sample（不是失敗） | lookback 內仍看得到前一個 sample，**不會**重置 |

用 `_` 的測試裡原本的 rule 也不會被重置，所以證明不了宣稱的事。範本：[for-reset.rules.yml](templates/for-reset.rules.yml)、[for-reset.test.yml](templates/for-reset.test.yml)，`promtool test rules for-reset.test.yml`（Prometheus 2.54.1 與 3.13.5 的 promtool 都通過）。把兩條 rule 換成要比較的寫法，保留三組測試：`stale` 下原本的 rule 被重置、`stale` 下提案的照常 firing、`_` 的對照。

## 第 2 步：metric 的來源不能用猜的

`check_metric_sources.py` 把每條 rule 裡的每個 metric selector，對到 Prometheus config 的 scrape job：

| 狀態 | 意思 | 要做什麼 |
|---|---|---|
| job 對不上 | selector 的 `job` 條件在 config 裡找不到任何 job | rule 永遠回傳空，先回報 |
| 被 relabel 丟掉 | 符合的 job 用 `metric_relabel_configs` 丟掉了這個 metric | 同上 |
| live 查不到 | 有 live 快照，但符合的 job 裡沒有這個 metric | 同上 |
| 要問人 | 從檔案判斷不了 | 照報告最後的問題問使用者 |
| 使用者確認、live 看得到 | 有來源 | 繼續 |
| recording rule、內建 | 由 recording rule 產生，或是 `up`、`scrape_*`、`ALERTS` | 繼續 |

**目錄只是提示，不是來源。**目錄卡片知道 `mysql_up` 通常由 mysqld_exporter 產生，但你的 mysqld_exporter 掛在哪個 job、有沒有被 relabel，只有 config、實際資料或你自己知道。所以沒有回答之前，工具一律標「要問人」，不會自己假定。

同一個 exporter 的 metric 合成一題，例如「這 12 個 metric 通常來自 mysqld_exporter，實際是哪個 job？」。`relabel_configs` 或 `honor_labels` 會改寫 job 時，config 裡的 `job_name` 不等於最後的 job label，工具會先問改寫之後實際有哪些 job 名稱。

## Kubernetes 上的 rule 物件 {#k8s-objects}

工具不連叢集。把物件匯出成檔案（或直接貼物件的 YAML），和一般 rule 檔一樣用 `--rules` 給。所有讀使用者 rule 檔的工具（`inventory.py`、`review.py`、`check_metric_sources.py`、`fit_contracts.py`、`rules_to_snapshot.py`、`proposal_check.py`、`validate.py --lint-rules`）都認得下面這些形式：

| 給的檔案 | 工具讀哪裡 |
|---|---|
| 一般 rule 檔 | 最上層的 `groups` |
| 多文件 YAML（`---`，例如 `helm template` 的輸出） | 每份文件各自讀；空文件略過 |
| `kind: PrometheusRule`（`monitoring.coreos.com/*`） | `spec.groups`[^k8s-po-groups] |
| `kind: VMRule`（`operator.victoriametrics.com/*`） | `spec.groups`[^k8s-vmo-groups] |
| `kind: List`，或任何有 `items` 的 `*List` | 每個 item |
| `kind: ConfigMap` | `data` 裡每個能讀出 `groups` 的值 |
| 其他 kind | 不是 rule：略過，並計數 |

匯出的指令都是唯讀的：

```bash
kubectl get prometheusrules -A -o yaml > prometheusrules.yaml
kubectl get vmrules -A -o yaml > vmrules.yaml
helm template <release> <chart> -f values.yaml > rendered.yaml   # 在本機 render，不碰叢集
```

### 欄位名稱 {#k8s-fields}

group 與 rule 的欄位名稱和 rule 檔相同，工具照原樣讀，不用轉換。下表以 prometheus-operator v0.95.2 與 VictoriaMetrics operator v0.76.0 的型別定義為準：

| 欄位 | PrometheusRule | VMRule |
|---|---|---|
| group `interval` | 有[^k8s-po-interval] | 有[^k8s-vmo-interval] |
| group `query_offset` | 有[^k8s-po-query-offset] | 沒有 |
| group `eval_offset`、`eval_delay`、`eval_alignment` | 沒有 | 有[^k8s-vmo-eval-offset][^k8s-vmo-eval-delay][^k8s-vmo-eval-alignment] |
| rule `for` | 有[^k8s-po-for] | 有[^k8s-vmo-for] |
| rule `keep_firing_for` | 有[^k8s-po-keep-firing] | 有[^k8s-vmo-keep-firing] |

rule 物件的 kind 也是 ruler 種類的線索：給的 rule 物件全部是 VMRule 時，盤點把 ruler 記成 vmalert（來源「檔案」）；全部是 PrometheusRule 時記成 Prometheus。兩種都有時照 rule 欄位判斷，並在盤點註明兩種都有。

### 會看到什麼 {#k8s-notes}

| 情況 | 輸出 |
|---|---|
| 檔案裡有不是 rule 的物件 | `警告：<檔案>：略過 3 個不是 rule 的物件：Deployment × 1、Service × 1、ServiceMonitor × 1`（stderr）；盤點的 `findings_from_files` 多一筆 `rule_file_skipped_objects` |
| 一個 group 都讀不到 | `警告：<檔案>：讀不到任何 rule group（看到的是：…）`，括號裡是看到的 kind 與個數，或最上層的 key；盤點多一筆 `rule_file_no_groups`。結束碼不變 |
| rule 來自物件 | 盤點每條 rule 記 `object`（kind、namespace、name），`inventory.md` 的 rule 表寫成 `HighErrors（monitoring/demo）`；物件的 `metadata.labels` 記在 `sources.objects` |

`fit_contracts.py --write-fitted` 遇到物件時保留原來的外層：輸出是多文件 YAML，每個物件的 `apiVersion`、`kind`、`metadata` 與 `spec` 的其他欄位照舊，只換 `groups`；不是 rule 的物件也照原樣輸出。只有一般 rule 檔時，輸出和以前一樣是一份 `groups:`。

### operator 實際載入的 rule {#k8s-loaded}

`kubectl get prometheusrules` 匯出的是叢集裡所有的物件，不代表都有被載入。operator 產生的 ConfigMap 只放它選中的 rule：

- prometheus-operator 寫進 Prometheus 所在 namespace 的 ConfigMap `prometheus-<名稱>-rulefiles-<n>`[^k8s-po-rulefiles-prefix][^k8s-po-rulefiles-name]。每個 PrometheusRule 一個 `data` key，`<namespace>-<name>-<uid>.yaml`[^k8s-po-rulefiles-key][^k8s-po-rulefiles-data]，內容是物件的 `spec`[^k8s-po-rulefiles-spec]。匯出這些 ConfigMap 直接給 `--rules`。
- VictoriaMetrics operator 寫進 ConfigMap `vm-<名稱>-rulefiles-<i>`[^k8s-vmo-rulefiles-name]，內容是 gzip 壓縮後放在 `binaryData` 的 `rules.yaml`[^k8s-vmo-rulefiles-key][^k8s-vmo-rulefiles-gzip]。工具不讀 `binaryData`（會在略過的計數寫「只有 binaryData，沒有讀」），要先解開；解開後是只有 `groups` 的 rule 檔[^k8s-vmo-rulefiles-spec]：

```bash
kubectl -n <namespace> get configmap vm-<名稱>-rulefiles-0 -o jsonpath='{.binaryData.rules\.yaml}' | base64 -d | gunzip > vmalert-rules.yml
```

### scrape 設定怎麼給 {#k8s-scrape}

ServiceMonitor、PodMonitor、VMServiceScrape、ScrapeConfig 這類物件由 operator 轉成 scrape 設定[^k8s-po-servicemonitor][^k8s-vmo-servicescrape]，存進 Secret（gzip 壓縮的 `prometheus.yaml.gz`[^k8s-po-config-secret]、`vmagent.yaml.gz`[^k8s-vmo-config-secret]）。工具不解析這些物件，吃的是轉換後的設定。Prometheus 與 vmagent 都在 `/api/v1/status/config` 回傳目前的設定，YAML 放在 `data.yaml`[^k8s-prom-status-config][^k8s-prom-status-config-yaml][^k8s-vmagent-status-config]：

```bash
curl -s http://<prometheus>:9090/api/v1/status/config | jq -r .data.yaml > prometheus.yml
curl -s http://<vmagent>:8429/api/v1/status/config | jq -r .data.yaml > vmagent.yml
```

`collect.py --prom` 已經把 Prometheus 的這個回應存成 `config.json`。

### 這一輪沒有做的 {#k8s-not-done}

- **物件有沒有被 operator 選到。**Prometheus／VMAlert 物件的 rule selector 與 namespace selector 沒有比對，沒被選到的 rule 不會載入。工具只把物件的 label 記下來，不下結論。要確認時，改給上一節 operator 產生的 ConfigMap。
- AlertmanagerConfig、VMAlertmanagerConfig 不讀。
- 不直接連叢集掃描。

## 為什麼順序不能反過來

- **體系決定公式。**Prometheus 與 vmalert 的視窗契約不同，Prometheus 2.53 以前也沒有 `query_offset`。不先確認體系，第 4 步會用錯公式。
- **讀不到資料的 rule，時間契約沒有意義。**job 對不上的 rule，視窗算得再對也不會響。
- **基礎設施壞了，rule 一起失效而且不報錯。**實驗中 scrape 比 interval 慢時，一條永遠成立的 alert 跑 25 分鐘都沒有 firing，`rule_evaluation_failures_total` 是 0、`up` 是 1。只有 scrape 耗時與 rule group 耗時的告警看得出來。
- **離線也能做第 2、3 步。**有 config 就能找出 job 對不上與被丟掉；`rules_to_snapshot.py` 把 rule 檔轉成快照，覆蓋檢查器就能找出「缺少」與「只在自己身上」。「規則在但沒資料」要連到真的 ruler（`--live`）。
