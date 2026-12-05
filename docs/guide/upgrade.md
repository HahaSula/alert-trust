# 升級版本前

<div class="at-brief" markdown>

- **什麼時候看這頁**：要升 Prometheus、Alertmanager、VictoriaMetrics，或某個資料庫、exporter 之前。
- **要準備**：目前與目標的版本號；rule 檔與設定檔。
- **做完你會有**：這次升級會改變哪些行為的清單、要重驗的結論，以及升級後要看的訊號。

</div>

這頁只整理站上已經寫的版本差異，不新增說法。你的版本不在卡片「驗證版本」裡時，卡片的結論對你只能當推論（[假設要和卡片的版本重疊](../contributing.md#hypotheses)，E2）。

## 路線

<div class="at-route" markdown>

1. [這一版改了什麼去哪裡查](#step-1)
1. [哪些結論會跟著變](#step-2)
1. [升級前驗](#step-3)
1. [升級後看](#step-4)

</div>

## 第 1 步：這一版改了什麼去哪裡查 {#step-1}
**做什麼**：找到你要升的元件，版本差異寫在哪裡。

**怎麼做**：

| 元件 | 版本差異寫在哪 |
|---|---|
| Prometheus | 卡片開頭的「驗證版本」、[正確使用](../components/prometheus.md#usage)裡帶版本號的項目、[Prometheus 報告第 9 節「要不要升級」](../reports/prometheus-trust.md) |
| VictoriaMetrics、vmagent、vmalert | 各卡開頭的「驗證版本」與 `#usage`：[VictoriaMetrics](../components/victoriametrics.md#usage)、[vmagent](../components/vmagent.md#usage)、[vmalert](../components/vmalert.md#usage) |
| Alertmanager | [Alertmanager 報告第 6 節「版本 survey 與相容性」](../reports/alertmanager.md)、[卡片的 `#usage`](../components/alertmanager.md#usage) |
| 資料庫與 exporter | `targets/versions/<db>.md`，例如 [MySQL](../targets/versions/mysql.md)、[MariaDB](../targets/versions/mariadb.md)、[PostgreSQL](../targets/versions/postgres.md)、[Valkey／Redis](../targets/versions/valkey.md)、[MongoDB](../targets/versions/mongodb.md)、[etcd](../targets/versions/etcd.md) |
| 主機與容器 | [host 卡](../components/host.md)開頭的「驗證版本」 |

**怎麼知道做對了**：目前和目標的版本都找得到對應的段落；找不到的，記下來當推論處理。

**細節在哪**：[元件卡總覽](../components/index.md)、[資料庫總覽](../targets/index.md)。

## 第 2 步：哪些結論會跟著變 {#step-2}
**做什麼**：列出這次升級會改的行為，以及會讓規則沒資料的 metric 改名。

**怎麼做**：下表是站上已經寫的例子，不是完整清單。

| 升級 | 會變的 | 影響 | 依據 |
|---|---|---|---|
| Prometheus 2.51 → 2.53 以後 | 有 `query_offset`；2.51 要在每個 selector 寫 `offset` | 視窗契約的 O 從哪裡來 | [^p255-query-offset][^exp-prom-silent]、[query-offset](../components/prometheus.md#usage-query-offset) |
| Prometheus 2.x → 3.x | range 視窗從閉區間改成左開右閉 | 同一條 `rate(x[1m])` + 缺 1 次 scrape 的 alert，2.51.2 會 firing、3.13.5 不會 | [^pqw-p3-matrix-leftopen][^pqw-p2-matrix-closed][^pqw-lab-promtool]、[視窗契約](../contracts.md#range-functions) |
| Prometheus 3.9 → 3.10 以後 | notifier 從一條 queue 改成每台 Alertmanager 一條 | 3.9 以前每批等所有 Alertmanager 回應，一台慢拖累全部 | [^p3-notifier-queue]、[notifier-queue](../components/prometheus.md#usage-notifier-queue) |
| Alertmanager 到 0.33 以後 | `alertmanager_marked_alerts` 移除 | 讀它的 dashboard 與告警沒資料 | [^exp-am-compat]、[報告第 6 節](../reports/alertmanager.md) |
| Alertmanager 到 0.34 以後 | 401、403 計為 `reason="authError"`，429 計為 `rateLimited` | 用 `reason="clientError"` 篩選的告警漏掉這些失敗 | [^exp-am-delivery]、[報告第 5 節](../reports/alertmanager.md) |
| Alertmanager 到 0.31 以後 | 子路由的 `group_by: []` 不再繼承父路由 | 原本分開的 alert 合成一組；`check-config` 照樣通過 | [^exp-am-compat]、[empty-group-by](../components/alertmanager.md#usage-empty-group-by) |
| MySQL 8.0 → 8.4 | replication metric 全部改名（例如 `seconds_behind_master` 變成 `seconds_behind_source`） | 只寫舊名稱的規則升版後回傳空 | [^ver-my84-show-replica-only]、[MySQL 版本差異](../targets/versions/mysql.md#summary) |
| MySQL 8.0 → 8.4 | exporter 帳號用 `mysql_native_password` 時預設登不進去 | `mysql_up` 變 0 | [^ver-my84-native-pw-cached]、[exporter-auth-plugin](../components/mysql.md#usage-exporter-auth-plugin) |

**怎麼知道做對了**：第 1 步找到的每一段都讀過，列出「升級後哪些 rule 會沒資料、哪些視窗要重算」。

**細節在哪**：[信任契約](../contracts.md)、各卡的 `#usage`。

## 第 3 步：升級前驗 {#step-3}
**做什麼**：用目標版本的工具檢查設定與 rule。

**怎麼做**：

=== "自己讀"

    | 元件 | 檢查 | 依據 |
    |---|---|---|
    | Prometheus | 用目標版本的 promtool 跑 `promtool test rules`；本機 promtool 主版本和目標不同時，測試結果不代表目標的語意 | [規則審查](../tools/rule-review.md#notify-estimate)、[調整架構的改動目錄](change-architecture.md#step-3) |
    | Alertmanager | 照[報告第 6 節的升級檢查清單](../reports/alertmanager.md)：用目標版本的 `amtool check-config`、找空的 `group_by`、找要改的 dashboard 與告警；先備份 `nflog` 與 `silences`，先升非正式環境 | 報告第 6 節 |
    | 資料庫 | 照 `targets/versions/<db>.md` 找出改名或消失的 metric，搜尋你的 rule 檔有沒有用到 | 第 1 步的表 |

=== "CLI"

    ```bash
    python3 tools/review.py --rules my-rules/*.yml --config prometheus.yml --alertmanager alertmanager.yml --promtool-version 3.13.5 --out report
    ```

    `--promtool-version` 填本機 promtool 的版本（沒給時工具自己跑 `promtool --version`）；主版本和目標不同時，`report/summary.md` 的「假設」會警告。

=== "Claude Code"

    ```text
    /alert-trust-core:rule-review
    ```

    升 Alertmanager 時加跑 `/alert-trust-core:alertmanager`；升資料庫時跑對應的 `/alert-trust-<db>:<db>`。

**怎麼知道做對了**：目標版本的 promtool 測試與 `amtool check-config` 都通過；第 2 步列出的改名都已經在 rule 檔改好。

**細節在哪**：[規則審查](../tools/rule-review.md)、[Alertmanager 報告第 6 節](../reports/alertmanager.md)。

## 第 4 步：升級後看 {#step-4}
**做什麼**：確認新版本載入了設定、rule 沒有評估失敗、規則還讀得到資料。

**怎麼做**：

| 要確認的 | Prometheus | vmalert | Alertmanager |
|---|---|---|---|
| 新設定生效了嗎 | [config-reload](../components/prometheus.md#config-reload) | [config-reload](../components/vmalert.md#config-reload) | [config-reload](../components/alertmanager.md#config-reload) |
| rule 有沒有評估失敗 | [rule-failures](../components/prometheus.md#rule-failures) | [rule-errors](../components/vmalert.md#rule-errors) | — |
| rule 真的有載入嗎 | [rule-group-running](../components/prometheus.md#rule-group-running) | [rules-loaded](../components/vmalert.md#rules-loaded) | — |
| 通知送得出去嗎 | [notify-to-alertmanager](../components/prometheus.md#notify-to-alertmanager) | [notifier-errors](../components/vmalert.md#notifier-errors) | [delivery-failing](../components/alertmanager.md#delivery-failing) |

接著更新環境描述裡的版本（`env/<name>.yaml` 的 `components[].version`），重跑檢查，和升級前的報告比（[調整架構第 4 步](change-architecture.md#step-4)）。規則「在但沒資料」的查法見[從症狀找原因](debug.md#no-data)。

**怎麼知道做對了**：上表的訊號都正常；新報告沒有多出「job 對不上」或「live 查不到」的 rule。

**細節在哪**：各卡的 `#observe`、[調整架構第 4 步](change-architecture.md#step-4)。

## 卡住時

| 情況 | 去哪裡 |
|---|---|
| 升級後 alert 不響 | [從症狀找原因：該響沒響](debug.md#no-fire) |
| 升級後一直在響或沒資料 | [從症狀找原因：沒資料](debug.md#no-data) |
| 你的版本不在任何卡片的驗證版本裡 | 結論當推論；可以照[貢獻指南](../contributing.md#hypotheses)補實驗 |

## 做完的檢核

- 這次升級的版本差異去哪裡查，每個元件都找到了嗎？
- 有沒有 rule 用到這次改名或移除的 metric？
- promtool 是目標版本的嗎？
- 升級後設定重載、rule 評估、通知送出的訊號都正常嗎？
- 環境描述裡的版本更新了嗎？

## 下一步

- 升級牽動架構（換 ruler、加副本）：[調整架構](change-architecture.md)
- 升級後要調視窗：[調整 rule 與 scrape](change-rules.md)
- 讓這次的檢查變成固定流程：[讓 rule 越來越好](improve.md)
