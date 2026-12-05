# 收到告警時

<div class="at-brief" markdown>

- **什麼時候看這頁**：從告警的 `runbook_url` 點進來，或剛收到一條不熟的告警。
- **要準備**：告警的名稱與 label（`alertname`、`job`、`instance`、`tier`）。
- **做完你會有**：知道這條告警在保護什麼、是哪一段壞了，以及這段期間哪些其他告警不能信。

</div>

`rules/` 底下每條規則的 `runbook_url` 都指向元件卡上一個訊號的段落。先讀那一段，再回來看這頁的第 3 節。

## 1 這條告警在保護什麼 {#signal}

元件卡上每個訊號是一個小表格，依序是：

| 欄位 | 意思 |
|---|---|
| 級別 | 第 1、2、3 級，見下表 |
| 訊號 | 告警成立的條件 |
| Metric | 條件用到的 metric |
| 在哪裡評估 | 外部觀察者、被監控的元件自己、獨立的 ruler、外部服務，或盤點時檢查 |
| 證據 | 實測、讀碼、文件或推論，後面是來源 |
| 上游規則 | 上游（例如 mixin）有沒有同樣的規則：有、部分、無 |
| 契約 | 這條規則的視窗要符合的[信任契約](../contracts.md) |
| 規則範本 | `rules/` 底下的規則名稱 |

| 級別 | 名稱 |
|---|---|
| 第 1 級 | 基本 monitor of monitor：這個元件壞掉時，誰會知道 |
| 第 2 級 | 接近極限的預警 |
| 第 3 級 | 根因與容量 |

級別名稱與卡片的排法見[元件卡總覽](../components/index.md)與[範圍與結構](../map.md)。

## 2 先分兩類 {#two-kinds}

| 類別 | 規則檔 | 收到時先做什麼 |
|---|---|---|
| 監控系統自己的告警 | `rules/prometheus/meta.yml`、`rules/alertmanager/meta.yml`、`rules/victoriametrics/meta.yml`；canary 在 `rules/prometheus/canary.yml`、`rules/victoriametrics/canary.yml` | 看第 3 節：這一段壞了時，經過這一段的其他告警可能不響、晚響或假 resolved |
| 資料庫與主機的告警 | `rules/targets/<db>.yml`、`rules/host/meta.yml` | 先確認同一台 ruler 的監控告警沒有在響；有的話先處理監控那一條，因為基礎設施壞了時 rule 一起失效而且不報錯（[規則審查](../tools/rule-review.md)「為什麼順序不能反過來」） |

canary（`Watchdog`、`DataHeartbeat*`、`KnownTrueCanary`、`MetricsFresh`）正常時一直 firing，送到外部 dead man's switch；要擔心的是它**停止抵達**（[每一台要裝哪些規則](../architecture/placement.md#which-rules)）。規則放在受測那台時，它停了規則也停，所以監控元件自己的規則放在觀察者（[常見的放錯](../architecture/placement.md#mistakes)）。

## 3 監控系統的告警代表哪一段壞了 {#meta-alerts}

「哪些其他告警不能信」只寫元件卡「會安靜壞掉的方式」有寫的；沒有寫的留「—」。

| 告警 | 哪一段 | 這段期間哪些其他告警不能信 | 訊號 |
|---|---|---|---|
| `PrometheusDown` | Prometheus 行程 | — | [行程活著嗎](../components/prometheus.md#prometheus-down) |
| `PrometheusCrashLooping` | Prometheus 行程 | `vector(1)` 與不帶 `for` 的 heartbeat 每次啟動都立刻恢復，看不出重啟[^exp-prom-heartbeat] | [有沒有反覆重啟](../components/prometheus.md#crash-loop) |
| `ScrapeSlowerThanInterval` | 採集 | 這台帶 `for` 的 alert 可能反覆重置、永遠不 firing；`up` 是 1、失敗計數是 0[^exp-prom-silent][^p-alert-delete] | [scrape 耗時比](../components/prometheus.md#scrape-ratio) |
| `AlertForTimerResetting` | 評估 | 被重置的那條 alert 不會 firing[^exp-prom-silent] | [for 有沒有反覆重置](../components/prometheus.md#for-reset) |
| `RuleGroupMissingEvaluations` | 評估 | 這個 group 的 rule 被跳過評估，`/api/v1/rules` 的 `health` 仍是 `ok`[^exp-prom-cpu][^p-group-missed] | [Rule group 跑得完嗎](../components/prometheus.md#rule-group-ratio) |
| `RuleGroupStale` | 評估 | — | [每個 rule group 還在評估嗎](../components/prometheus.md#rule-group-running) |
| `NotificationsFailing` | 通知路由（Prometheus → Alertmanager） | — | [送得到 Alertmanager 嗎](../components/prometheus.md#notify-to-alertmanager) |
| `WALWriteFailed` | 寫入 | 磁碟寫滿再釋放後寫入看似恢復，要到下一次 checkpoint 才失敗[^exp-prom-storage] | [寫得進去嗎](../components/prometheus.md#wal-write-failed) |
| `CompactionFailing` | 寫入（TSDB 維護） | 可用空間被 compaction 用完時 reload 停止，retention 不再執行[^exp-prom-storage][^p-db-run] | [TSDB 維護停了嗎](../components/prometheus.md#tsdb-maintenance) |
| `AlertmanagerScrapeDown` | Alertmanager 行程 | — | [行程活著嗎](../components/alertmanager.md#alertmanager-down) |
| `AlertmanagerNotificationsFailing` | 接收 | `/-/healthy`、`/-/ready` 仍回 200[^exp-am-delivery][^am-healthy]；SMTP 不回應時整個 group 卡住、counter 不動，這條告警本身也可能不響[^exp-am-smtp] | [通知送出去了嗎](../components/alertmanager.md#delivery-failing) |
| `AlertmanagerClusterFailedPeers` | 通知路由（HA） | — | [叢集健康](../components/alertmanager.md#cluster-health) |
| `AlertmanagerConfigReloadFailed` | 通知路由 | — | [新設定生效了嗎](../components/alertmanager.md#config-reload) |
| `Watchdog`（vmalert） | 評估 → 通知 → 接收 | 停止抵達時：查詢失敗時 vmalert 不續送，約 2 分鐘後所有 alert 被標成 resolved[^exp-vm-faults][^vma-exec-send] | [通知鏈活著嗎](../components/vmalert.md#watchdog) |
| `MetaRuleErrors` | 評估（vmalert） | 這台 vmalert 的 alert 約 2 分鐘後被標成 resolved，連 Watchdog 也一樣[^exp-vm-faults][^vma-exec-send] | [查詢有沒有失敗](../components/vmalert.md#rule-errors) |
| `MetaNotifierErrors` | 通知路由（vmalert → Alertmanager） | — | [送得到 Alertmanager 嗎](../components/vmalert.md#notifier-errors) |
| `MetaNoRuleWrites` | 評估（狀態寫回） | — | [狀態寫得回去嗎](../components/vmalert.md#state-write) |
| `MetricsFresh` | 採集（vmagent） | vmagent 掛掉時條件型 alert 繼續 firing 約 6 分鐘才 resolved；資料補回後 rule 不補判[^exp-vm-faults] | [關鍵 job 有新資料嗎](../components/vmagent.md#job-freshness) |
| `MetaVMAgentDataDropped` | 寫入（vmagent） | 恢復後資料補回，圖上沒有缺口，但 rule 不補判[^exp-vm-faults] | [有沒有丟資料](../components/vmagent.md#data-dropped) |
| `MetaPartialResponses` | 查詢 | RF=1 時 increase 類的「數量太低」規則假觸發[^exp-vm-faults][^vms-partial] | [查詢結果完整嗎](../components/victoriametrics.md#partial-results) |
| `MetaStorageReadOnly` | 寫入（vmstorage） | vmstorage 唯讀時 rule 不報錯[^exp-vm-faults][^vst-readonly] | [還能寫入嗎](../components/victoriametrics.md#read-only) |

完整的規則清單在 `rules/prometheus/meta.yml`、`rules/alertmanager/meta.yml`、`rules/victoriametrics/meta.yml`；每條的 `runbook_url` 就是上表最後一欄的段落。

## 4 接著去哪 {#next}

| 情況 | 去哪裡 |
|---|---|
| 還在查原因 | [從症狀找原因](debug.md) |
| 資料庫或主機的告警，想知道訊號的細節 | 規則的 `runbook_url` 指向的元件卡段落；同一張卡的「不正確使用時的觀測」（[監控一個資料庫或主機第 5 步](add-target.md#step-5)） |
| 已經結束，要寫事故後的紀錄 | [讓 rule 越來越好](improve.md#step-5)的事故後清單 |
| 這條告警不該響或響太晚 | [調整 rule 與 scrape](change-rules.md)、[調整通知路由](change-routing.md) |
