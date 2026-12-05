# 了解你的監控架構

<div class="at-brief" markdown>

- **什麼時候看這頁**：第一次接手一套監控系統，或答不出「監控系統自己壞掉時，誰會知道」。
- **要準備**：知道 ruler 是 Prometheus 還是 vmalert 就能開始；有 `prometheus.yml`、rule 檔、`alertmanager.yml` 時，第 4 步可以交給工具代填。
- **做完你會有**：一張填好的架構表（第 4 步），以及「哪一段壞掉時沒有人知道」的清單。

</div>

## 路線

<div class="at-route" markdown>

1. [一條 alert 經過哪六段](#step-1)
1. [誰在看監控系統](#step-2)
1. [通知怎麼出去](#step-3)
1. [畫出你自己的](#step-4)
1. [三個要先懂的結論](#step-5)

</div>

前三步只要讀；第 4 步是產出，可以自己填、用 CLI 或 Claude Code；第 5 步是讀完要記住的三件事。

## 第 1 步：一條 alert 經過哪六段 {#step-1}
**做什麼**：把「採集 → 寫入 → 查詢 → 評估 → 通知路由 → 接收」六段，對到你環境裡的行程。

**怎麼做**：選你的體系，表格逐段列出這段壞掉時表面上看到什麼、哪個訊號會讓人知道。

=== "Prometheus"

    Prometheus 一個行程包了前五段（[共同模型](../model.md)），所以它不能只監控自己。

    | 段 | 哪個行程 | 這段壞掉時表面上看到什麼 | 誰會知道 | 內部細節 |
    |---|---|---|---|---|
    | 採集 | Prometheus | scrape 耗時超過 `scrape_interval`：`for` 反覆重置、alert 不 firing，失敗計數是 0、`up` 是 1[^exp-prom-silent] | 觀察者經 `/federate` 看 [scrape 耗時比](../components/prometheus.md#scrape-ratio) | [scrape loop](../architecture/prometheus.md#scrape-loop) |
    | 寫入 | Prometheus | 磁碟寫滿時 Watchdog 不受影響[^exp-prom-storage] | [寫得進去嗎](../components/prometheus.md#wal-write-failed) | [WAL](../architecture/prometheus.md#wal) |
    | 查詢 | Prometheus | Grafana 重查詢讓 rule group 從幾秒變 40 秒，scrape 不受影響[^exp-prom-query] | [rule group 還在評估嗎](../components/prometheus.md#rule-group-running) | [查詢引擎](../architecture/prometheus.md#query-engine) |
    | 評估 | Prometheus | group 耗時超過 interval 時跳過評估，`/api/v1/rules` 的 `health` 仍是 `ok`[^exp-prom-cpu][^p-group-missed] | [rule group 跑得完嗎](../components/prometheus.md#rule-group-ratio) | [rule group](../architecture/prometheus.md#rule-group) |
    | 通知路由 | notifier → Alertmanager | receiver 全部失敗時 `/-/healthy`、`/-/ready` 仍回 200[^exp-am-delivery][^am-healthy] | [送得到 Alertmanager 嗎](../components/prometheus.md#notify-to-alertmanager)、[通知送出去了嗎](../components/alertmanager.md#delivery-failing) | [notifier](../architecture/prometheus.md#notifier)、[Alertmanager](../architecture/alertmanager.md#pipeline) |
    | 接收 | 接收端 | SMTP 不回應時整個 group 停止通知，counter 不動[^exp-am-smtp] | [端到端真的收得到嗎](../components/alertmanager.md#end-to-end) | [aggregation group](../architecture/alertmanager.md#aggregation-group) |

=== "VictoriaMetrics"

    VictoriaMetrics 是三個行程：vmagent 採集、single／cluster 儲存與查詢、vmalert 評估（[共同模型](../model.md)）。版本與故障各自獨立，一段的結論不要套到另一段。

    | 段 | 哪個行程 | 這段壞掉時表面上看到什麼 | 誰會知道 | 內部細節 |
    |---|---|---|---|---|
    | 採集 | vmagent | 掛掉後 rule 不報錯，條件型 alert 繼續 firing 約 6 分鐘才 resolved[^exp-vm-faults] | [vmagent 活著嗎](../components/vmagent.md#vmagent-down)、[關鍵 job 有新資料嗎](../components/vmagent.md#job-freshness) | [vmagent scrape](../architecture/vmagent.md#scrape) |
    | 寫入 | vmagent → vminsert／vmstorage | 恢復後資料補回，圖上沒有缺口，但 rule 不補判[^exp-vm-faults] | [有沒有丟資料](../components/vmagent.md#data-dropped)、[寫得出去嗎](../components/vmagent.md#remote-write-retries) | [remote write](../architecture/vmagent.md#remote-write)、[vmstorage](../architecture/victoriametrics.md#vmstorage) |
    | 查詢 | vmselect 或 single | RF=1 時一台 vmstorage 掛掉會 partial response，increase 類的「數量太低」規則假觸發[^exp-vm-faults][^vms-partial] | [partial response](../components/victoriametrics.md#partial-results) | [vmselect](../architecture/victoriametrics.md#vmselect) |
    | 評估 | vmalert | 查詢失敗時不續送，約 2 分鐘後 Alertmanager 把所有 alert 標成 resolved，連 Watchdog 也一樣[^exp-vm-faults][^vma-exec-send] | [vmalert 活著嗎](../components/vmalert.md#vmalert-down)、[查詢有沒有失敗](../components/vmalert.md#rule-errors) | [vmalert group](../architecture/vmalert.md#group) |
    | 通知路由 | vmalert → Alertmanager | 一台 Alertmanager 慢，同 group 的評估時間跟著拉長[^vma-exec-send] | [送得到 Alertmanager 嗎](../components/vmalert.md#notifier-errors)、[通知送出去了嗎](../components/alertmanager.md#delivery-failing) | [vmalert 送通知](../architecture/vmalert.md#notify) |
    | 接收 | 接收端 | SMTP 不回應時整個 group 停止通知，counter 不動[^exp-am-smtp] | [端到端真的收得到嗎](../components/alertmanager.md#end-to-end) | [aggregation group](../architecture/alertmanager.md#aggregation-group) |

**怎麼知道做對了**：六段每一段都寫得出一個行程名稱和一個「誰會知道」的訊號。寫不出來的那一段，記到第 4 步的表裡。

**細節在哪**：[各元件哪裡會卡住](../architecture/index.md)；每張元件卡的「會安靜壞掉的方式」與第 1 級訊號，例如 [Prometheus](../components/prometheus.md#silent-failures)、[vmalert](../components/vmalert.md#silent-failures)、[Alertmanager](../components/alertmanager.md#silent-failures)。

### 依你的環境，先看這幾件事 {#by-setup}

| 你的環境 | 最容易出事的點 | 先看 |
|---|---|---|
| 單台 Prometheus，沒有觀察者 | 自己無法回報自己死掉：它停了，評估在它身上的規則也停 | [常見的放錯](../architecture/placement.md#mistakes)、[調整架構](change-architecture.md) |
| Prometheus 多副本 | `external_labels` 的副本 label 沒在 `alert_relabel_configs` 去掉時，同一個 alert 在 Alertmanager 不會合併[^p313-notifier-relabel-after-external][^am034-alerts-put-fingerprint] | [ha-replica-label](../components/prometheus.md#usage-ha-replica-label) |
| VictoriaMetrics 三段 | vmalert 查詢失敗時不續送，約 2 分鐘後所有 alert 被標成 resolved，連 Watchdog 也一樣[^exp-vm-faults][^vma-exec-send]；Watchdog 要放在不設 `-rule.resendDelay` 的獨立 vmalert[^exp-vm-resend] | [vmalert 卡](../components/vmalert.md#silent-failures)、[每一台要裝哪些規則](../architecture/placement.md#which-rules) |
| 兩個體系混用 | 共用 Alertmanager 時它一壞兩邊一起斷；每個 ruler 各一條 Watchdog | [依 infra 組合選卡片](../model.md) |
| Kubernetes 上的 kube-prometheus-stack | ServiceMonitor 的 job 通常是 service 名稱；chart 預設丟棄 `container_spec_memory_limit_bytes`。寫錯時規則 health=ok 卻永遠沒資料[^exp-prom-k8s] | [k8s-selectors](../components/prometheus.md#usage-k8s-selectors) |
| 加了 Thanos | Querier 對失敗的 StoreAPI 不再查詢，之後的查詢回 success、沒有 warning，`count(up) > 0` 這類 alert 被當成真的 resolved 送出[^exp-thanos-store-loss] | [Thanos 卡](../components/thanos.md#silent-failures) |
| 用 Grafana Alerting | `no_data_state` 或 `exec_err_state` 設成 OK 時，資料消失或查詢失敗的下一次評估就送 resolved[^exp-graf-modes] | [Grafana Alerting 卡](../components/grafana_alerting.md#silent-failures) |
| `group_interval` 設得很長 | 通知失敗要整輪 flush 結束才計數，`group_interval` 1h 時 `rate(...[5m])` 的寫法完全抓不到[^exp-am-window]；加入已在響的 group 的 alert 要等下一個 tick[^ad-am-group-interval] | [Alertmanager 報告第 4 節](../reports/alertmanager.md)、[調整通知路由](change-routing.md) |

## 第 2 步：誰在看監控系統 {#step-2}
**做什麼**：分清三個角色，確認每個角色在你的環境裡是哪一台。

**怎麼做**：

| 角色 | 做什麼 | 放哪些規則（`rules/` 底下） |
|---|---|---|
| 受測的 ruler | 評估業務、資料庫、主機規則，以及 canary | `targets/<db>.yml`、`host/meta.yml`、`prometheus/targets.yml`、`prometheus/canary.yml` |
| 外部觀察者 | 在不同故障域評估監控元件自己的規則，通知走自己的路徑 | `prometheus/meta.yml`、`alertmanager/meta.yml`；有用才放 `victoriametrics/meta.yml`、`thanos/meta.yml`、`grafana/meta.yml` |
| 外部 dead man's switch | 不放規則，只設「多久沒收到 Watchdog 就叫人」 | — |

<!-- figure: mom-placement -->

**圖**　兩個故障域。受測那台放資料庫規則與 canary；觀察者放 meta 規則，通知走自己的路徑。兩邊的 Watchdog 都送到外部 dead man's switch。說明見[規則放在哪一台](../architecture/placement.md)。
{: .at-caption }

只看 HTTP 200 的存活探測不夠：`/-/healthy`、`/-/ready` 在 8 種故障裡只明確抓到 2 種[^exp-prom-blackbox]，所以觀察者要抓 `/metrics` 並驗證回應內容。

**怎麼知道做對了**：能指出 `PrometheusDown`（或 vmalert 的存活規則）在哪一台評估、觀察者的告警走哪一台 Alertmanager、觀察者自己的 Watchdog 送到哪裡。

**細節在哪**：[每一台要裝哪些規則](../architecture/placement.md#which-rules)、[觀察者要抓什麼](../architecture/placement.md#observer-scrape)、[常見的放錯](../architecture/placement.md#mistakes)、[外部觀察者卡](../components/observer.md#observe-tier-1)。

## 第 3 步：通知怎麼出去 {#step-3}
**做什麼**：知道 alert 從 ruler 到接收端要等哪幾段，三個 Alertmanager interval 各管哪一段。

**怎麼做**：先看結論，需要再看每一段的細節。

| 這一段 | 決定延遲的設定（預設） | 依據 |
|---|---|---|
| pending → firing | `for`，只在評估時檢查，⌈`for` ÷ E⌉ × E | [^ad-p-firing] |
| 送到 Alertmanager | 送出逾時 10s；失敗整批丟、不重試 | [^ad-p-am-timeout][^ad-p-drop] |
| 新 group 的第一次通知 | `group_wait`（30s） | [^ad-am-group-wait][^exp-ad-group-wait] |
| 已在響的 group 有新 alert、resolved | 下一個 `group_interval` tick（5m） | [^ad-am-group-interval][^exp-ad-group-interval] |
| 沒變化時重送 | `repeat_interval`（4h），只在 tick 上比對 | [^ad-am-repeat][^exp-ad-repeat] |
| ruler 停了，alert 自動 resolved | EndsAt（4 × max(resend, E)）＋ 下一個 tick | [^ad-p-validuntil][^ad-am-flush-resolved][^exp-ad-endsat] |

**怎麼知道做對了**：能用[最壞情況表](../architecture/alert-delivery.md#worst-case)，算出你最重要那條 alert 從條件成立到通知的最壞時間。

**細節在哪**：[從觸發到通知：結論](../architecture/alert-delivery.md#summary)、[每一段](../architecture/alert-delivery.md#hops)、[常見的坑](../architecture/alert-delivery.md#pitfalls)。

## 第 4 步：畫出你自己的 {#step-4}
**做什麼**：填下面這張表。答不出來的寫「未知」，繼續往下填。

| # | 問題 | 你的答案 | `env/<name>.yaml` 的欄位 | `report/inventory.yaml` 的欄位 |
|---|---|---|---|---|
| 1 | ruler 是哪一種、什麼版本 | | `components[].type`、`version` | `stack.ruler`、`stack.version` |
| 2 | 資料從哪裡來（scrape job；VM 時 vmagent 寫到哪裡） | | `targets[].job`、`scraped_by` | `jobs[]`；VM 時 `stages` |
| 3 | 每個 rule 檔由哪一台評估 | | —（回答寫在 answers 的 `placement`、`rulers`） | `placement.files`、`placement.rulers` |
| 4 | 告警走哪一台 Alertmanager | | `components[]`（`type: alertmanager`）、vmalert 的 `notifiers` | `stack.alertmanagers` |
| 5 | 有沒有外部觀察者，它在哪個故障域、通知走哪裡 | | `observers[].failure_domain`、`notify_via` | `stack.external_observer` |
| 6 | 觀察者抓了誰、從誰 federate | | `observers[].scrapes`、`federates_from` | — |
| 7 | dead man's switch 是什麼、多久沒收到就叫人 | | `deadman.receiver`、`deadman.max_silence` | — |
| 8 | 最重要的 alert 與通知時限 | | `critical.alerts`、`critical.notify_within` | answers 的 `notify_within` |

**怎麼做**：

=== "自己讀"

    照上表填。格式見 [env.example.yaml](https://github.com/HahaSula/alert-trust/blob/main/env/env.example.yaml)。這個檔案描述你的環境，不要 commit 到公開 repo。

=== "CLI"

    ```bash
    python3 tools/review.py --rules my-rules/*.yml --config prometheus.yml --alertmanager alertmanager.yml --out report
    ```

    看 `report/inventory.md`：rule 檔由哪一台評估的表（`placement`），以及 VictoriaMetrics 時採集、儲存與查詢、rule 評估三段各自的版本與有沒有被 scrape（`stages`）。不對的值直接改 `report/inventory.yaml`，再加 `--merge report/inventory.yaml` 重跑（[從哪裡開始](../tools/start.md)）。

=== "Claude Code"

    ```text
    /alert-trust-core:env-profile
    ```

    先自動偵測能偵測的版本與設定，再分輪問，每輪最多 3 題，寫出 `env/<name>.yaml`。

**怎麼知道做對了**：8 題都有答案或寫明「未知」；第 1 步裡「誰會知道」寫不出來的段，都在第 3、5、7 題看得出原因。

**細節在哪**：[檢查流程的階段 1](../model.md#flow)、[規則放在哪一台：和工具的對應](../architecture/placement.md#tools)。

## 第 5 步：三個要先懂的結論 {#step-5}
**做什麼**：讀完這三條，回頭看第 4 步的表。

**怎麼做**：

| 結論 | 為什麼 | 依據 |
|---|---|---|
| 存活不等於能用 | `up` 是 1 時 alert 可以永遠不 firing；Alertmanager 的 `/-/healthy`、`/-/ready` 寫死回 200，receiver 全失敗也一樣 | [^exp-prom-silent][^exp-am-delivery][^am-healthy] |
| 自己無法回報自己死掉 | 規則放在受測那台時，它停了規則也停；觀察者要在不同故障域、走不同的 Alertmanager，自己也要有 dead man's switch | [常見的放錯](../architecture/placement.md#mistakes)[^exp-prom-heartbeat] |
| 失敗計數為 0 不代表正常 | 查詢飽和時 group 沒跑完，`rule_evaluation_failures_total` 沒有動；要看耗時與 interval 的比值 | [^exp-prom-query][^p-group-missed] |

**怎麼知道做對了**：第 4 步表裡每個「未知」，都說得出它會讓哪一條結論不成立。

**細節在哪**：[共同模型的「跨元件都成立的原則」](../model.md)（共 8 條）。

## 卡住時

| 情況 | 怎麼辦 | 連結 |
|---|---|---|
| 兩種 ruler 混用 | 兩邊的卡都要；共用 Alertmanager 時它一壞兩邊一起斷，每個 ruler 各一條 Watchdog | [依 infra 組合選卡片](../model.md) |
| 用 Thanos 或 Grafana Alerting 評估 rule | 先讀它的元件卡的「會安靜壞掉的方式」 | [Thanos](../components/thanos.md#silent-failures)、[Grafana Alerting](../components/grafana_alerting.md#silent-failures) |
| 不知道 rule 檔在哪一台評估 | 先假設全部在同一台；工具會列出監控 ruler 自己卻由同一台評估的規則 | [和工具的對應](../architecture/placement.md#tools) |
| 沒有外部觀察者 | 這就是第一個缺口，照「調整架構」補 | [調整架構](change-architecture.md) |

## 做完的檢核

- 評估 rule 的那台停掉時，誰會發通知？走哪一台 Alertmanager？
- Alertmanager 停掉時，誰會知道？
- 外部觀察者停掉時，誰會知道？
- 一條新的 critical alert 從條件成立到通知，最壞要多久？
- 第 4 步的表裡還有幾個「未知」？

## 下一步

- 要補缺口：[調整架構](change-architecture.md)
- 要改 interval 或 rule：[調整 rule 與 scrape](change-rules.md)
- 已經有 alert 出問題：[從症狀找原因](debug.md)
- 要讓這張表一直是對的：[讓 rule 越來越好](improve.md)
