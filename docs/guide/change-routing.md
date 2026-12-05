# 調整通知路由

<div class="at-brief" markdown>

- **什麼時候看這頁**：要改 Alertmanager 的 route、`group_wait`／`group_interval`／`repeat_interval`、receiver、靜音時段或 inhibit。
- **要準備**：目前的 `alertmanager.yml`、rule 檔；有 `prometheus.yml` 更好（工具要用它找 label 從哪裡來）。
- **做完你會有**：改動前算好的最壞通知時間、跟著要改的告警與 DMS 設定，以及上線前後的檢查結果。

</div>

## 路線

<div class="at-route" markdown>

1. [通知最壞要多久](#step-1)
1. [我要改的是哪一種](#step-2)
1. [要一起改的](#step-3)
1. [上線前驗](#step-4)
1. [上線後看](#step-5)

</div>

目的只有一個：改完以後，該叫人的告警還是叫得到人。

## 第 1 步：通知最壞要多久 {#step-1}
**做什麼**：知道三個 interval 各管哪一段，先算出改動前後的最壞時間。

**怎麼做**：

| 設定（預設） | 管哪一段 | 依據 |
|---|---|---|
| `group_wait`（30s） | 新 group 的第一次通知 | [^ad-am-group-wait][^exp-ad-group-wait] |
| `group_interval`（5m） | 已在響的 group 來了新 alert，或有 alert resolved，等下一個 tick | [^ad-am-group-interval][^exp-ad-group-interval] |
| `repeat_interval`（4h） | 沒變化時多久重送，只在 `group_interval` 的 tick 上比對 | [^ad-am-repeat][^exp-ad-repeat] |

用預設值、`for: 5m` 時，新 group 的第一個 alert 最壞約 7.5 分鐘，加入已在響的 group 最壞約 12 分鐘（推算，見[最壞情況表](../architecture/alert-delivery.md#worst-case)）。

**怎麼知道做對了**：對你最重要的一條 critical alert，寫得出改動前、改動後兩個最壞時間。

**細節在哪**：[從觸發到通知：結論](../architecture/alert-delivery.md#summary)、[最壞情況](../architecture/alert-delivery.md#worst-case)。

## 第 2 步：我要改的是哪一種 {#step-2}
**做什麼**：找到你的改動那一列，讀它的注意事項。

**怎麼做**：

| 改什麼 | 要注意的 | 依據 | 細節 |
|---|---|---|---|
| `group_wait` | 每個新 group 的第一次通知都等這麼久 | [^ad-am-group-wait] | [group_wait](../architecture/alert-delivery.md#group-wait) |
| `group_interval` | 加入已在響的 group 的 alert、resolved 都等下一個 tick；也決定通知失敗 counter 多久加一次 | [^ad-am-group-interval][^exp-am-window] | [group_interval](../architecture/alert-delivery.md#group-interval) |
| `repeat_interval` | 實際重送是 `group_interval` 的整數倍；設成整數倍時再多一個 `group_interval` | [^exp-ad-repeat][^ad-am-nflog-ts] | [repeat_interval](../architecture/alert-delivery.md#repeat-interval) |
| `group_by` | 只用 `alertname` 時，第一個 instance 之後的 alert 都要等 tick；子路由的 `group_by: []` 在 0.31 起不再繼承父路由 | [^ad-am-group-labels][^exp-am-compat] | [group-by](../components/alertmanager.md#usage-group-by)、[empty-group-by](../components/alertmanager.md#usage-empty-group-by) |
| 新增或改 receiver | route 指到空的或不存在的 receiver 時，走這條 route 的告警沒有人收到 | 工具檢查（第 4 步） | [inventory.py 的路由發現](https://github.com/HahaSula/alert-trust/blob/main/tools/inventory.py) |
| 靜音時段 `mute_time_intervals`／`active_time_intervals` | 對走這條 route 的所有 alert 生效，不分 severity；每條 route 用自己設定的值，不從父 route 繼承 | [^am034-route-mute-per-route][^am034-time-mute-stage] | [mute-intervals-critical](../components/alertmanager.md#usage-mute-intervals-critical) |
| inhibit | 第 4 步的工具會列出沒有 `equal` 的 inhibit，以及一定會被抑制的 rule | 工具檢查（第 4 步） | — |
| Watchdog 的 route | 繼承主路由時重送週期變 4h5m，DMS 要等 4 小時以上 | [^ad-am-route-inherit][^ad-am-repeat][^exp-ad-repeat] | [watchdog-route](../components/alertmanager.md#usage-watchdog-route) |
| 多副本 Prometheus 的 replica label | `external_labels` 裡區分副本的 label 要在 `alert_relabel_configs` 用 labeldrop 去掉，否則同一個 alert 不會合併 | [^p313-notifier-external-labels][^p313-notifier-relabel-after-external][^am034-alerts-put-fingerprint] | [ha-replica-label](../components/prometheus.md#usage-ha-replica-label) |
| `resolve_timeout` | 只用在沒有 EndsAt 的 alert；Prometheus、vmalert 都帶 EndsAt | [^ad-am-api-resolve-timeout] | [resolve-timeout](../components/alertmanager.md#usage-resolve-timeout) |

**怎麼知道做對了**：每一項改動都對到上表的一列，並讀過它的細節。

**細節在哪**：[常見的坑](../architecture/alert-delivery.md#pitfalls)、[Alertmanager 的正確使用](../components/alertmanager.md#usage)。

## 第 3 步：要一起改的 {#step-3}
**做什麼**：改 interval 或 route 時，把跟著它算的告警與 DMS 一起改。

**怎麼做**：

| 你改了 | 要一起改的 | 規則 | 依據 |
|---|---|---|---|
| 任何 route 的 `group_interval` 變長 | 通知失敗告警的視窗 | 告警視窗 `≥ 2 × 最大的 group_interval`；`group_interval` 1h 時 `rate(...[5m]) > 0` 加 `for: 5m` 完全抓不到 | [契約](../contracts.md#am-failure-window)[^exp-am-window] |
| Watchdog 那條 route 的 `repeat_interval`、`group_interval` | 外部 DMS 的等待時間 | DMS 等待 `> 4 × max(resend, E) + repeat_interval + group_interval` | [契約](../contracts.md#deadman-wait)[^exp-prom-heartbeat] |
| route 的順序或 matcher | Watchdog 仍要落在專用 route | 落到主路由時會繼承主路由的 timing | [常見的坑](../architecture/alert-delivery.md#pitfalls)[^ad-am-route-inherit] |

**怎麼知道做對了**：通知失敗告警的視窗與 DMS 等待時間，都是用改動後的值重新算過的。

**細節在哪**：[信任契約](../contracts.md#am-failure-window)、[Alertmanager 報告第 4 節「長 `group_interval` 帶來什麼」](../reports/alertmanager.md)。

## 第 4 步：上線前驗 {#step-4}
**做什麼**：用工具讀設定檔，找出會讓告警沒人收到的路由問題。

**怎麼做**：

=== "自己讀"

    對每條 critical rule，用 `amtool config routes test` 帶它的 label，看它走到哪條 route、哪個 receiver。Alertmanager 沒有 per-route 的 metric，路由錯了從 metric 看不出來（[報告第 2 節](../reports/alertmanager.md)）。

=== "CLI"

    ```bash
    python3 tools/review.py --rules my-rules/*.yml --config prometheus.yml --alertmanager alertmanager.yml --out report
    ```

    `report/summary.md` 與 `report/inventory.md` 會列出下表這些發現（種類以 `tools/inventory.py` 為準）。

=== "Claude Code"

    ```text
    /alert-trust-core:alertmanager
    ```

| 發現 | 意思 |
|---|---|
| `routed_to_empty_receiver` | rule 走到的 receiver 是空的 |
| `receiver_undefined` | rule 走到的 receiver 不在 receivers 清單 |
| `critical_not_paging` | critical rule 的 receiver 只有 email 或空的 |
| `critical_route_muted` | critical rule 走的 route 有 `mute_time_intervals` 或 `active_time_intervals` |
| `route_label_missing` | route 的 matcher 要的 label，alert 帶不出來 |
| `route_label_value_mismatch` | route 要的 label 值和 rule 的很接近但不同，例如 `job="etcd"` 與 `kube-etcd` |
| `inhibit_no_equal` | inhibit 沒有 `equal` |
| `always_inhibited` | 某條 source alert 在響時，這條 rule 一定被抑制 |
| `watchdog_no_dedicated_route` | Watchdog 落在沒有 `alertname` matcher 的 route，繼承它的 timing |
| `dms_route_without_rule` | 有 `alertname="Watchdog"` 的 route，但沒有這條 rule |
| `no_watchdog_rule` | 沒有 Watchdog rule |
| `replica_label_on_alerts` | `external_labels` 有 replica label，而且沒有 `alert_relabel_configs` |

升級 Alertmanager 版本時，另外照[報告第 6 節的升級檢查清單](../reports/alertmanager.md)用目標版本的 `amtool check-config` 檢查。`check-config` 對引用不存在模板的設定也回 SUCCESS，要在非正式環境實際發一次。

**怎麼知道做對了**：上表的發現在你的 critical rule 上都是 0，或每一個都知道為什麼可以接受。

**細節在哪**：[規則審查](../tools/rule-review.md)、[Alertmanager 報告](../reports/alertmanager.md)。

## 第 5 步：上線後看 {#step-5}
**做什麼**：確認新設定生效、通知送得出去、接收端真的收到。

**怎麼做**：

| 要確認的 | 訊號 | 依據 |
|---|---|---|
| 新設定生效了嗎 | `alertmanager_config_last_reload_successful` == 0 就是沒生效；設定無效時回 500，繼續跑舊設定 | [新設定生效了嗎](../components/alertmanager.md#config-reload)[^am-reload][^exp-am-ha] |
| 通知送出去了嗎 | increase(`alertmanager_notifications_failed_total`{reason!="contextCanceled"}[2 × `group_interval`]) > 0 | [通知送出去了嗎](../components/alertmanager.md#delivery-failing)[^exp-am-delivery][^exp-am-window] |
| 端到端收得到嗎 | Watchdog 走專用短週期路由送外部 DMS；email 走 canary 信箱 | [端到端真的收得到嗎](../components/alertmanager.md#end-to-end) |

Reload 時進行中的通知會被取消，`reason="contextCanceled"`，所以失敗告警要排除這個 reason[^am-reload]。

**怎麼知道做對了**：reload 成功、上線後沒有新的送出失敗、DMS 和 canary 信箱在預期時間內收到。

**細節在哪**：[重啟與 reload](../architecture/alertmanager.md#restart)、[Alertmanager 卡的第 1 級](../components/alertmanager.md#observe-tier-1)。

## 卡住時

| 情況 | 去哪裡 |
|---|---|
| 改了以後通知變慢或沒來 | [從症狀找原因：通知太晚](debug.md#late)、[沒收到通知](debug.md#no-notification) |
| 通知變多、重複 | [從症狀找原因：重複通知](debug.md#duplicates) |
| DMS 響了但其實沒壞 | [從症狀找原因：DMS](debug.md#deadman) |
| 不確定 Alertmanager 版本行為 | [Alertmanager 報告第 6 節](../reports/alertmanager.md)、[升級版本前](upgrade.md) |

## 做完的檢核

- 最重要的 critical alert，改動後最壞多久通知到人？
- 通知失敗告警的視窗是不是至少 2 倍最大的 `group_interval`？
- DMS 等待時間是不是用改動後 Watchdog route 的值算的？
- 有沒有 critical rule 走到有靜音時段的 route？
- reload 之後 `alertmanager_config_last_reload_successful` 是 1 嗎？

## 下一步

- 改 rule 的視窗：[調整 rule 與 scrape](change-rules.md)
- 改架構（多一台 Alertmanager、加觀察者）：[調整架構](change-architecture.md)
- 升級 Alertmanager：[升級版本前](upgrade.md)
