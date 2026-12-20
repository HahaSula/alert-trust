# 調整 rule 與 scrape

<div class="at-brief" markdown>

- **什麼時候看這頁**：要改 `scrape_interval`、`scrape_timeout`、`evaluation_interval`，或改、新增一條 rule。
- **要準備**：Prometheus 或 VictoriaMetrics 的查詢權限（第 1 步）；沒有也能先用 rule 檔與 `prometheus.yml` 從第 3 步開始，工具會用保守假設。
- **做完你會有**：每個 job 的基準值、每條 rule 的視窗結論，以及上線前跑過的驗證（`promtool`、提案檔檢查）。

</div>

## 路線

<div class="at-route" markdown>

1. [量](#step-1)
1. [定基準值](#step-2)
1. [算每條 rule](#step-3)
1. [不合時選方向](#step-4)
1. [上線前驗](#step-5)
1. [上線後看](#step-6)

</div>

照順序走一次；只改一條 rule 時可以從中間開始，見下面的分流表。

### 符號速查

| 符號 | 意思 | 去哪裡量或看 |
|---|---|---|
| S | `scrape_interval` | `/api/v1/targets` 的 `scrapeInterval` |
| τ | `scrape_timeout` | 設定檔；`scrape_timeout_seconds`（Prometheus 要 `extra_scrape_metrics`） |
| d | scrape 耗時的尖峰 | `max_over_time(scrape_duration_seconds[7d])` |
| E | rule group 的 `evaluation_interval`（group `interval` 覆寫） | `prometheus_rule_group_interval_seconds` |
| T | rule group 耗時的尖峰 | `prometheus_rule_group_last_duration_seconds`；vmalert `vmalert_iteration_duration_seconds` |
| R | range selector 長度 | rule 檔的 `[5m]` |
| O | 查詢 offset | `query_offset` 或表達式的 `offset` |
| F | alert 的 `for` | `/api/v1/rules` 的 `duration` |
| k | 要容忍的連續 scrape 失敗次數 | `up == 0` 的連續次數 |
| I | 實際的資料間隔 | `prometheus_target_interval_length_seconds` |
| L | vmalert 體系的資料延遲 | `time() - timestamp(m)` 的尖峰 |
| D | vmalert 的查詢延遲（`eval_delay`） | vmalert 的 `/flags` |

完整定義見[信任契約：符號](../contracts.md)。

### 我要改的是哪一種

| 要改的 | 從哪一步開始 |
|---|---|
| `scrape_interval`、`scrape_timeout`、`evaluation_interval` | 第 1 步 |
| 某條 rule 的視窗或 `for` | 第 3 步 |
| 新增一條 rule | 第 3 步，再到第 5 步 |
| 整份 rule 檔體檢 | 直接看[檢查 rule 檔](../tools/rule-review.md) |

## 第 1 步：量 {#step-1}
**做什麼**：量每個 job 的 scrape 耗時分布與失敗次數，至少 7 天，要涵蓋尖峰時段。

**怎麼做**：

=== "Prometheus"

    ```promql
    max by (job) (quantile_over_time(0.99, scrape_duration_seconds[7d]))
    max by (job) (max_over_time(scrape_duration_seconds[7d]))
    # 每小時最大值的中位數，和上一行的最大值比：不到一半是少數幾次尖峰，八成以上是每小時都這樣
    max by (job) (quantile_over_time(0.5, (max_over_time(scrape_duration_seconds[1h]))[7d:1h]))
    sum by (job) (sum_over_time((up == bool 0)[7d:30s]))     # 30s 換成那個 job 的 scrape_interval
    ```

=== "VictoriaMetrics"

    `collect.py --vm` 對 VictoriaMetrics 跑的尖峰查詢（vmagent 的 scrape metric 要有寫進 VictoriaMetrics 才有結果）：

    ```promql
    max by (job) (max_over_time(scrape_duration_seconds[7d]))
    max by (job) (quantile_over_time(0.5, (max_over_time(scrape_duration_seconds[1h]))[7d:1h]))
    min by (job) (min_over_time(up[7d]))
    ```

    vmalert 另外要量資料延遲 L：`time() - timestamp(m)` 的尖峰。

**為什麼用尖峰**：τ 只管 HTTP 階段，超過 τ 的那一次會失敗，`up` 變 0，這個 target 的所有 series 立刻拿到 stale 標記[^bl-p3-scrape-ctx][^bl-p3-failed-stale][^bl-p3-up-health]。所以 τ 要蓋過觀察到的尖峰，不是平均。

**怎麼知道做對了**：每個 job 都有 p99、最大值、每小時尖峰的中位數、失敗次數四個數字；最大值剛好等於現在的 τ 時，標成「可能被截斷」。

**細節在哪**：[第 1 階：只有數字](../tools/start.md)、[推導步驟 1–3](../tools/baseline.md#procedure)。

## 第 2 步：定基準值 {#step-2}
**做什麼**：照 S → τ → exporter 期限 X → E 的順序定每個 job 的值。

**怎麼做**：

| 順序 | 定什麼 | 規則 |
|---|---|---|
| 1 | S | 硬性條件 `d_max ≤ S`，建議 `d_max ≤ 0.8 S` |
| 2 | τ | `τ ≥ max(d_max / 0.9, d_p99 / 0.8)`，取整後必須 `< S` |
| 3 | X | `X = τ − margin`；讀 header 的 exporter 用它的 offset 參數 |
| 4 | E | `E = S` |
| 5 | k | 最長連續失敗次數，至少 1 |

例子（假設值，見[例子 B](../tools/baseline.md#procedure)）：S = 30s、d_p99／d_max = 8s／12s 時，τ = 15s、X = 13.5s、E = 30s，`rate` 類視窗至少 102s，寫成 `[2m]`。

=== "自己讀"

    照[推導步驟](../tools/baseline.md#procedure)逐步算。

=== "CLI"

    ```bash
    python3 tools/fit_contracts.py --baseline --stack prometheus --scrape-interval 30s --eval-interval 30s \
        --job-duration mysql=12s --job-p99 mysql=8s --job-failrun mysql=1 --out report
    ```

=== "Claude Code"

    ```text
    /alert-trust-core:rule-review my-rules/*.yml
    ```

    它會先給只看檔案說得出的建議，再問量到的數字。

**怎麼知道做對了**：每個 job 都有 `X < τ < S`；postgres_exporter、redis_exporter 這類不讀 header 的 exporter，期限手動設得比 τ 短[^bl-pg-ctx-background][^rx-flag-timeout]。

**細節在哪**：[預設值與硬性限制](../tools/baseline.md#defaults)、[推導步驟](../tools/baseline.md#procedure)、[exporter 期限契約](../contracts.md#exporter-deadline)。

## 第 3 步：算每條 rule {#step-3}
**做什麼**：確認每條 rule 的視窗裡至少有函式需要的 sample 數。

**怎麼做**：

=== "Prometheus"

    `R ≥ (n + k) × I + max(0, d − O)`。`rate`、`increase`、`irate`、`delta` 這類 n = 2；`*_over_time` n = 1。不足時 `rate` 回傳空，pending 被刪除、`for` 歸零，沒有任何錯誤[^exp-prom-silent][^p-alert-delete]。

=== "VictoriaMetrics"

    `R ≥ (1 + k) × I + max(0, L − D)`。MetricsQL 的 `rate` 會用視窗前的 sample；用 `rate_prometheus` 這類函式，或 `-datasource.queryStep` 比 I 小時，改用 n = 2。違反時查詢回空，`for` 永遠歸零[^exp-vm-matrix]。

工具三種做法：

=== "自己讀"

    把數字代入[契約計算器](../tools/calculator.md)，可以直接貼 rule 的表達式。

=== "CLI"

    ```bash
    python3 tools/fit_contracts.py --rules my-rules/*.yml --stack prometheus \
        --scrape-interval 30s --scrape-duration 20s --eval-interval 30s --job-interval mysql=60s --job-duration mysql=45s \
        --out report --write-fitted report/fitted-rules.yml
    ```

=== "Claude Code"

    ```text
    /alert-trust-core:rule-review my-rules/*.yml
    ```

**怎麼知道做對了**：每條 rule 都有邊際（大於 1 才成立）；`for` 至少涵蓋最短視窗。

**細節在哪**：[視窗契約](../contracts.md#range-window)、[1 個 sample 就有值的函式](../contracts.md#range-window-1sample)、[vmalert 的視窗](../contracts.md#vm-range-window)、[各 range 函式需要的視窗](../contracts.md#range-functions)。

## 第 4 步：不合時選方向 {#step-4}
**做什麼**：先確認短視窗是不是刻意的，再在三個方向裡選一個。

**怎麼做**：

| 方向 | 做法 | 代價 |
|---|---|---|
| 改 rule | 工具算出最短的合格視窗，`--write-fitted` 另存一份，原檔不動 | 視窗變長，短暫尖峰反應變慢 |
| 改環境 | 該 job 的 `scrape_interval` 縮短，或加 `query_offset` ≥ 尖峰 scrape 耗時（Prometheus 2.53 起[^p255-query-offset]） | scrape 負載增加，或每條 rule 都晚判斷 |
| 保留視窗 | 縮短 `scrape_interval`、加 `query_offset`，或 Prometheus 3.x 的 `anchored`（實驗功能） | 見保留視窗的做法表 |

`[1m]` 這種短視窗常常就是要「最近 1 分鐘」的語意，拉長會改變 rule 的意思。工具會先問「這個視窗是刻意的嗎？」，答案記在 `keep_range.<rule>`。

**怎麼知道做對了**：每條不合的 rule 都有一個選定的方向；改過視窗而沒確認的 rule，報告標「語意已改，未確認」。

**細節在哪**：[檢查 rule 檔：視窗是刻意選的時候](../tools/rule-review.md#keep-range)、[S 變小的代價](../tools/baseline.md)。

## 第 5 步：上線前驗 {#step-5}
**做什麼**：改過的檔案放在 `proposed/`，跑過語法、測試與提案檔檢查才上線。

**怎麼做**：

| 檢查 | 指令 | 注意 |
|---|---|---|
| 語法 | `promtool check rules <檔>`；vmalert 用 `vmalert -dryRun` | `vmalert -dryRun` 只驗語法 |
| 行為 | `promtool test rules <test 檔>` | 模擬 scrape 失敗用 `stale`，不要用 `_` |
| 提案檔 | `python3 tools/proposal_check.py --rules proposed/*.yml --original my-rules/*.yml --tests proposed/*.test.yml` | 列出 `.invalid`、`example.com` 佔位值與沒有測試的新 rule |

範本：[for-reset.rules.yml](../tools/templates/for-reset.rules.yml)、[for-reset.test.yml](../tools/templates/for-reset.test.yml)。佔位值（例如 `https://dms.example.invalid/ping`）上線前要換成真的。

**怎麼知道做對了**：`promtool test rules` 全過；提案檔檢查沒有「上線前要換」以外的項目，而那些佔位值都已換掉。

**細節在哪**：[一次 scrape 失敗會讓 `for` 重新計時要怎麼測](../tools/rule-review.md#for-reset-test)、[提案檔檢查](../tools/rule-review.md#proposal-check)。

## 第 6 步：上線後看什麼 {#step-6}
**做什麼**：改完後盯三個比值，確認改動沒有讓別的地方變差。

**怎麼做**：

=== "Prometheus"

    | 盯什麼 | 訊號 |
    |---|---|
    | scrape 耗時對 `scrape_interval` | [Scrape 耗時接近 scrape_interval 了嗎](../components/prometheus.md#scrape-ratio) |
    | rule group 耗時對 interval | [Rule group 跑得完嗎](../components/prometheus.md#rule-group-ratio) |
    | `for` 反覆重置 | [`changes(ALERTS_FOR_STATE[1h])`](../components/prometheus.md#for-reset) |

=== "VictoriaMetrics"

    | 盯什麼 | 訊號 |
    |---|---|
    | scrape 耗時對 `scrape_interval` | [vmagent：Scrape 耗時接近 scrape_interval 了嗎](../components/vmagent.md#scrape-ratio) |
    | group 耗時對 interval | [vmalert：Group 跑得完嗎](../components/vmalert.md#group-ratio) |
    | rule 長期回空 | [vmalert：`vmalert_alerting_rules_last_evaluation_samples`](../components/vmalert.md#rules-loaded) |

**怎麼知道做對了**：group 耗時在 interval 的 0.8 以下（預警門檻；比值超過 1 才開始跳過評估[^exp-prom-cpu][^p-group-missed]）；scrape 耗時在 0.8 S 以下（[推導步驟 4](../tools/baseline.md#procedure) 的建議）；`for` 沒有反覆重置。

**細節在哪**：[Group 契約](../contracts.md#group-within-interval)、[Scrape 契約](../contracts.md#scrape-within-interval)；之後的定期檢查接到[讓 rule 越來越好](improve.md)。

## 寫一條新 rule 的檢查表 {#new-rule}

前四項是 `python3 tools/validate.py --lint-rules my-rules/*.yml` 實際檢查的；它只印建議與引用錯誤，不檢查目錄。

| 檢查 | 不符時 | 來源 |
|---|---|---|
| `x == 0`、`x != 1`、`x < 1` 這類寫法，搭配 `absent`／`unless`／`or` | `x` 消失時這條規則回傳空，正好在來源不見時不響 | `tools/validate.py` 的 presence lint |
| 沒有搭配時，用 `annotations.absence_covered_by` 指出補位的規則 | 指向不存在的規則時是引用錯誤 | 同上 |
| `absence_covered_by` 指向的規則選的是同一個 job | 這條的資料消失時，補位的規則不會響 | 同上 |
| 每個被讀的 job 有 `up{job="…"} == 0` 或 `absent(up{job="…"})` 規則 | exporter 掛掉時這個 job 的規則一起回傳空、沒有人知道；範本見 `rules/targets/` | 同上 |
| `labels.tier`（字串）與 `annotations.runbook_url` | 收到告警的人找不到這條規則保護什麼（[收到告警時](on-alert.md)） | [參與與擴充](../contributing.md)「新增一個監控元件或 target」第 3 點 |
| 視窗符合契約 | `rate` 類回傳空，pending 被刪除、`for` 歸零 | [第 3 步](#step-3)、[視窗契約](../contracts.md#range-window) |
| 有 firing 與不 firing 的 promtool 測試；模擬 scrape 失敗用 `stale` | 證明不了 rule 在失敗下的行為 | [第 5 步](#step-5)、[for 重新計時要怎麼測](../tools/rule-review.md#for-reset-test) |

連得到監控系統、想把這些檢查變成可以重跑的 policy 時，用 `/alert-trust-core:policy-lint`：它讀 `collect.py` 的快照，依目錄的契約列出哪一條 policy、哪個對象違反、為什麼、建議改成多少（`plugins/core/skills/policy-lint/SKILL.md`）。

## 卡住時

| 情況 | 怎麼辦 | 連結 |
|---|---|---|
| 只改了 `scrape_interval`，沒改 group `interval` | E 與 S 要一起改；`proposal_check.py --original-config` 會標「E 與 S 不一致」 | [提案檔檢查](../tools/rule-review.md#proposal-check) |
| rule 讀的是 recording rule | 要調上游 recording rule 所在 group 的 `interval`，不是 `scrape_interval` | [檢查 rule 檔](../tools/rule-review.md) |
| Prometheus 版本未知，想用 `query_offset` | 標成「需要 Prometheus ≥ 2.53（版本未知）」；2.51 把 `offset` 寫在每個 selector，實驗確認有效[^exp-prom-silent] | [視窗契約](../contracts.md#range-window) |
| 量到的 d 超過 τ | 這是矛盾：可能是逾時截斷前的值，或設定和實際不符；不要拿來算，先問清楚 | [偵測時間估算](../tools/rule-review.md#notify-estimate) |
| d 接近或超過 S | 先試 exporter 端縮短期限、快取，或把慢的 collector 拆成另一個 job | [平常 < 5 秒、偶爾超過時](../tools/baseline.md#occasional-slow)；mysqld_exporter 的例子：[怎麼拆 job](../architecture/mariadb-monitoring.md#split-job) |

## 做完的檢核

- 每個 job 的 S、τ、exporter 期限都滿足 `X < τ < S` 嗎？
- 每條 rule 的視窗都算過 n 與 k 嗎？
- 短視窗都問過是不是刻意的嗎？
- `promtool test rules` 用的是 `stale` 嗎？
- 上線後 scrape 與 group 的耗時比都在 0.8 以下嗎？

## 下一步

- 改完後 alert 行為不對：[從症狀找原因](debug.md)
- 每次改動都留下紀錄：[讓 rule 越來越好](improve.md)
- 改動牽涉 ruler 或版本：[調整架構](change-architecture.md)
