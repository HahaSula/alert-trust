# 調整架構

<div class="at-brief" markdown>

- **什麼時候看這頁**：要加觀察者、加 dead man's switch、加副本、換 ruler、升級版本，或搬 rule 到另一台之前。
- **要準備**：現在的架構表（[了解你的監控架構](understand.md)第 4 步）或 `env/<name>.yaml`；沒有也能從第 1 步的檢查開始。
- **做完你會有**：一份依序做的改動清單、每項要一起改的設定，以及改完重跑的覆蓋檢查報告。

</div>

## 路線

<div class="at-route" markdown>

1. [先看現況的缺口](#step-1)
1. [決定先後順序](#step-2)
1. [查改動目錄](#step-3)
1. [改完重跑並比較](#step-4)

</div>

先找缺口，再照順序補；每一項改動都查第 3 步的目錄，看要一起改什麼、容易漏掉什麼。

## 第 1 步：先看現況的缺口 {#step-1}
**做什麼**：對每個監控元件的第 1 級訊號，判斷現在是哪一種結果。

| 結果 | 意思 |
|---|---|
| 涵蓋 | 有規則、有資料，在獨立的觀察者上評估 |
| 只在自己身上 | 規則在被監控的元件上跑，它壞掉時規則跟著停 |
| 規則在但沒資料 | 規則載入了，selector 永遠是空的 |
| 缺少 | 沒有任何規則引用這個訊號 |
| 不適用 | 環境沒有這個情況，要寫明理由 |

**怎麼做**：

=== "自己讀"

    逐張打開你用到的元件卡，看「第 1 級」的每個訊號：規則在哪一台、selector 查不查得到 series。判斷方式見[檢查流程的階段 3](../model.md#flow)。

=== "CLI"

    ```bash
    # 只有檔案時（離線）
    python3 tools/rules_to_snapshot.py --out snapshot --ruler prom-a my-rules/*.yml --ruler meta meta-rules/*.yml
    python3 tools/check_coverage.py --env env/<name>.yaml --snapshot snapshot --out report
    # 連得到 ruler 時，加 --live 才判斷得出「規則在但沒資料」
    python3 tools/collect.py --out snapshot --prom prom-a=http://localhost:9090
    python3 tools/check_coverage.py --env env/<name>.yaml --snapshot snapshot --out report --live
    ```

=== "Claude Code"

    ```text
    /alert-trust-core:selfcheck
    ```

    依序建立環境描述、蒐集唯讀快照、列出缺口，最後合成報告。

**怎麼知道做對了**：每個用到的元件都有一張缺口表，「只在自己身上」與「缺少」依影響排在前面。

**細節在哪**：[檢查流程](../model.md#flow)、[第 4 階：連得到監控系統](../tools/start.md)、[和工具的對應](../architecture/placement.md#tools)。

## 第 2 步：建議的先後順序 {#step-2}
**做什麼**：缺口很多時，照下表由上往下補。每一列都假設上一列已經做了。

**怎麼做**：

| 順序 | 做什麼 | 沒做時哪種故障沒人知道 | 規則範本（`rules/`） | 依據 |
|---|---|---|---|---|
| 1（L0） | 每個 ruler 一條 Watchdog，專用短週期 route 送到外部 dead man's switch | 評估 → Alertmanager → 接收端整條斷掉 | `prometheus/canary.yml`、`victoriametrics/canary.yml` 的 `Watchdog` | [Watchdog](../components/prometheus.md#watchdog)[^exp-prom-heartbeat] |
| 2 | 獨立故障域的觀察者，走自己的通知路徑，也有自己的 Watchdog | ruler 停掉、rule group 卡住、通知送不出去 | `prometheus/meta.yml`、`alertmanager/meta.yml` | [每一台要裝哪些規則](../architecture/placement.md#which-rules)、[外部觀察者](../components/observer.md#observe-tier-1) |
| 3（L1） | 每個關鍵 job 的資料新鮮度 | exporter 停機時 `mysql_up == 0`、`pg_up == 0` 都回傳空[^exp-mysql][^exp-pg] | `prometheus/targets.yml`（`TargetJobDown`、`TargetJobMissing`）、`prometheus/canary.yml`（`DataHeartbeatMyJob`）、`victoriametrics/canary.yml`（`MetricsFresh`） | [每個關鍵 job 都有新資料嗎](../components/prometheus.md#job-freshness) |
| 4（L2） | 帶 `for` 的 canary，放在和真實 rule 相同負載的 group | crash loop 時 `vector(1)` 與不帶 `for` 的 heartbeat 每次啟動都立刻恢復[^exp-prom-heartbeat] | `prometheus/canary.yml`（`KnownTrueCanary`） | [依賴真實資料的判斷會成立嗎](../components/prometheus.md#known-true-canary) |
| 5（L3） | 各元件卡的第 2 級訊號（邊際） | 元件慢慢接近極限，直到第 1 級出事才知道 | 各 `meta.yml` | 各元件卡的[正確觀測](../components/index.md) |

資料庫與主機（L4）照各自的卡片補，見[資料庫與主機](../targets/index.md)。

**怎麼知道做對了**：重跑第 1 步，第 1–2 列對應的訊號從「缺少」「只在自己身上」變成「涵蓋」。

**細節在哪**：[共同模型：監控的層](../model.md)、[規則放在哪一台](../architecture/placement.md#which-rules)。

## 第 3 步：我要做的改動 {#step-3}
**做什麼**：找到你要做的那一列，照「要一起改的」改，對著「容易漏掉的」檢查。

**怎麼做**：

| 改動 | 為什麼做 | 要一起改的 | 容易漏掉的 | 改完怎麼驗 | 依據 |
|---|---|---|---|---|---|
| 加外部觀察者 | 自己無法回報自己死掉 | 觀察者 scrape 每個監控元件的 `/metrics`；`up`、`scrape_duration_seconds`、`ALERTS`、`ALERTS_FOR_STATE` 經 `/federate` 拿[^p-scrape-report]；meta 規則移過去 | 只 federate 卻沒有規則用它們；觀察者告警也送到受測的 Alertmanager；觀察者沒有自己的 Watchdog | 覆蓋檢查的「只在自己身上」變「涵蓋」 | [觀察者要抓什麼](../architecture/placement.md#observer-scrape)、[常見的放錯](../architecture/placement.md#mistakes) |
| 加 dead man's switch | 整條通知鏈斷掉時，只有外部服務會發現 | Watchdog 專用 route；DMS 等待 > `4 × max(resend, E) + repeat_interval + group_interval` | Watchdog 繼承主路由時重送週期變 4h5m[^ad-am-route-inherit][^ad-am-repeat]；等待太短會誤報[^exp-prom-heartbeat]；`repeat_interval` 是 `group_interval` 整數倍時多一個 tick | 用 `amtool config routes test` 確認 Watchdog 走專用 route | [Watchdog route](../components/alertmanager.md#usage-watchdog-route)、[等待時間契約](../contracts.md#deadman-wait)、[repeat_interval](../architecture/alert-delivery.md#repeat-interval) |
| Prometheus 多副本 | 單台停機時還有另一台評估 | `alerting.alert_relabel_configs` 用 labeldrop 去掉區分副本的 label | 不去掉時 Alertmanager 以整組 label 當 key，不會合併[^p313-notifier-relabel-after-external][^am034-alerts-put-fingerprint]；兩台一樣的 Prometheus 互為備援不等於 monitor of monitor（推論） | 同一事件只收到一則通知 | [副本 label](../components/prometheus.md#usage-ha-replica-label)、[常見的放錯](../architecture/placement.md#mistakes) |
| Alertmanager HA | 單台 Alertmanager 停機時通知全斷 | Prometheus 送給每個實例，中間不放負載平衡；第 N 順位先等 N × `--cluster.peer-timeout`（15s） | 不要停在 0.34.0–0.34.2[^ml060-userstate-limit][^am034-gomod-memberlist]；存活那台重啟後 `failed_peers` 會歸零[^exp-am-ha] | `alertmanager_cluster_members`、`alertmanager_config_hash` 各台一致 | [HA 等待](../components/alertmanager.md#usage-ha-peer-timeout)、[0.34 memberlist](../components/alertmanager.md#usage-ha-memberlist-034)、[叢集一致嗎](../components/alertmanager.md#cluster-health)、[Alertmanager 報告 §1、§6](../reports/alertmanager.md) |
| 改用或加上 VictoriaMetrics 三段 | 改用 vmagent、VictoriaMetrics、vmalert 時 | 契約換成 [vmalert 的視窗](../contracts.md#vm-range-window)；Watchdog 放在不設 `-rule.resendDelay` 的獨立 vmalert[^exp-vm-resend]；要還原 `for` 時同時設 `-remoteWrite.url` 與 `-remoteRead.url`[^vma-rr-lookback] | vmagent 的 `scrape_timeout` 大於 `scrape_interval` 時自動截斷、不報錯[^bl-vmag-timeout-clamp]；多台 vmagent 時 `-dedup.minScrapeInterval` 必須等於 `scrape_interval`[^bl-vm-doc-dedup-vmagent]；Operator 兩個 selector 都沒設時一條 rule 都不選[^op-vmalert-selector] | 盤點的 `stages` 三段各有版本、都被 scrape | [placement](../architecture/placement.md#which-rules)、[vmalert 卡](../components/vmalert.md#usage)、[vmagent 卡](../components/vmagent.md#usage) |
| 加 Thanos | 要經 Thanos 查詢或評估 rule 時 | 關鍵 StoreAPI 設 strict；Prometheus 本地保留 > 上傳中斷 + 2h + store gateway 同步；有狀態的 Ruler 加成 querier 的 endpoint | 非 strict 的 store 斷線後查詢回 success、沒有 warning，abort 也不失敗[^exp-thanos-store-loss][^th-es-queryable] | `thanos/meta.yml` 放在觀察者 | [Thanos 卡](../components/thanos.md#usage)、[partial response 契約](../contracts.md#thanos-partial-abort) |
| 用 Grafana Alerting | rule 寫在 Grafana 裡時 | 重要 rule 的 `no_data_state`、`exec_err_state` 設成 NoData／Error；`DatasourceError`／`DatasourceNoData` 要有路由 | API 與 provisioning 沒寫時 `execErrState` 是 Alerting[^graf-api-defaults][^graf-prov-err-default]；送外部 Alertmanager 要有 org 的 admin config[^exp-graf-admin][^graf-router-choice]；續送寫死 30s[^graf-resend-fixed] | 停掉資料來源，看外部 Alertmanager 收到哪個 alert | [Grafana 卡](../components/grafana_alerting.md#usage)、[資料消失時的處理方式](../contracts.md#grafana-nodata-error) |
| [升級 Prometheus 2.x → 3.x](upgrade.md) | 要升級時 | `query_offset` 2.53 起才有[^p255-query-offset]；3.x 的視窗改成左開區間[^pqw-p3-matrix-leftopen][^pqw-p2-matrix-closed]；3.10 起 notifier 每台 Alertmanager 一條 queue[^p3-notifier-queue] | 同一條 `rate(x[1m])` + 缺 1 次 scrape 的 alert，2.51.2 會 firing、3.13.5 不會[^pqw-lab-promtool]；本機 promtool 主版本和目標不同時，測試結果只能當推論 | 用目標版本的 promtool 重跑 `promtool test rules` | [各 range 函式需要的視窗](../contracts.md#range-functions)、[Prometheus 報告 §9](../reports/prometheus-trust.md) |
| 把 rule 搬到另一台 ruler | 換 ruler 或分擔負載 | answers 的 `placement` 改成新的那台；從 Prometheus 搬到 vmalert 時契約換成 vmalert 的 | `up`、`ALERTS_FOR_STATE` 不在 `/metrics`，只在抓 target 的那台查得到[^p-scrape-report]；監控 ruler 自己的 rule 不能搬到它自己身上 | `check_metric_sources.py` 沒有「job 對不上」；覆蓋檢查沒有「規則在但沒資料」 | [每一台要裝哪些規則](../architecture/placement.md#which-rules)、[檢查 rule 檔：第 2 步](../tools/rule-review.md) |
| 改 job 名稱或 `external_labels` | — | 每條 rule 的 job 條件；Alertmanager 的 route 與 inhibit 用到的 label（route 依 alert 的 label 比對[^ad-am-route-match]） | job 名稱不符時規則照常載入、永遠沒資料[^exp-prom-k8s]；notifier 先補 external labels 再跑 alert relabel[^p313-notifier-external-labels][^p313-notifier-relabel-after-external] | `check_metric_sources.py` 沒有「job 對不上」；`amtool config routes test` 走到預期的 receiver | [K8s selector](../components/prometheus.md#usage-k8s-selectors)、[副本 label](../components/prometheus.md#usage-ha-replica-label) |

**怎麼知道做對了**：每一列的「改完怎麼驗」都有結果；第 4 步的報告裡，這項改動對應的缺口消失。

**細節在哪**：各元件卡的[正確使用](../components/index.md)、[常見的放錯](../architecture/placement.md#mistakes)、[從觸發到通知的常見的坑](../architecture/alert-delivery.md#pitfalls)、[Alertmanager 報告 §6 版本 survey](../reports/alertmanager.md)。

## 第 4 步：改完之後 {#step-4}
**做什麼**：讓環境描述跟上改動，重跑檢查，和改之前的報告比。

**怎麼做**：

1. 更新 `env/<name>.yaml`（`components`、`observers`、`deadman`），或 answers／`report/inventory.yaml` 的 `placement`、`rulers`。
2. 重跑第 1 步的覆蓋檢查，輸出到新的目錄。
3. 和改之前的報告逐項比：消失的缺口、新出現的缺口。

`env/*.yaml` 描述的是你的環境，已在 `.gitignore`，不要 commit 到公開 repo。

**怎麼知道做對了**：新報告裡這次要補的缺口不見了，也沒有多出新的「只在自己身上」。

**細節在哪**：[和工具的對應](../architecture/placement.md#tools)、[第 4、5 階](../tools/start.md)。

## 卡住時

| 情況 | 怎麼辦 | 連結 |
|---|---|---|
| 觀察者和受測那台只能放在同一個叢集 | 至少分開節點與儲存；故障域無法從 metric 判斷，要寫進環境描述 | [觀察者卡的無法觀測](../components/observer.md#blind) |
| 外部 dead man's switch 自己停了 | 它是監控鏈的最後一段，沒有更外層的觀察者 | [觀察者卡的無法觀測](../components/observer.md#blind) |
| 不確定 Watchdog 該等多久 | 用等待時間契約代入 resend、E、`repeat_interval`、`group_interval` | [等待時間契約](../contracts.md#deadman-wait) |
| Alertmanager 版本要跳過哪幾版 | 看「該升到哪一版」 | [Alertmanager 報告 §6](../reports/alertmanager.md) |

## 做完的檢核

- 這次改動的每一列，「容易漏掉的」都檢查過了嗎？
- 觀察者停掉時，誰會知道？
- 改動後 Watchdog 還走專用 route 嗎？
- 新報告和舊報告比，缺口少了哪幾個？
- `env/<name>.yaml` 和 answers 都更新了嗎？

## 下一步

- 改了 ruler 或版本後，重算每條 rule 的視窗：[調整 rule 與 scrape](change-rules.md)
- 改動後出現不明的告警行為：[從症狀找原因](debug.md)
- 把這次的前後報告留下來：[讓 rule 越來越好](improve.md)
