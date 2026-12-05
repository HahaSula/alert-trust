# 讓 rule 越來越好

<div class="at-brief" markdown>

- **什麼時候看這頁**：rule 已經上線，想知道要留哪些紀錄，事故後與改動後要回頭看什麼。
- **要準備**：沒有也能開始；有 Watchdog、外部觀察者與 `ALERTS` 的留存，能回答的問題比較多。
- **做完你會有**：一張「你現在在第幾階」的表、ruler 與 Alertmanager 兩邊紀錄的對照，以及兩張回頭看的清單。

</div>

## 路線

<div class="at-route" markdown>

1. [你在第幾階](#step-1)
1. [ruler 的狀態紀錄](#step-2)
1. [Alertmanager 的結果](#step-3)
1. [兩邊接起來](#step-4)
1. [固定回頭看](#step-5)
1. [改 rule 的固定做法](#step-6)
1. [目前給不了的](#step-7)

</div>

第 1 步判斷缺什麼；第 2–4 步說每一種紀錄能回答什麼、不能回答什麼；第 5–6 步是固定的做法。

## 第 1 步：你需要的五樣東西 {#step-1}

**做什麼**：找出你在哪一階，下一階要補什麼。

**怎麼做**：

| 階 | 有什麼 | 能回答的問題 | 沒有時的後果 | 怎麼補 |
|---|---|---|---|---|
| 0 | 只有 rule 與 Alertmanager | 一切正常時，條件成立有沒有發通知 | ruler 停掉時，它身上的規則也停了，沒人知道 | [調整架構第 2 步](change-architecture.md#step-2) |
| 1 | Watchdog＋外部 dead man's switch | 評估 → Alertmanager → 接收端整條還活著嗎 | 整條斷掉時只有使用者發現 | [Watchdog](../components/prometheus.md#watchdog)[^exp-prom-heartbeat]、[等待時間契約](../contracts.md#deadman-wait) |
| 2 | ruler 的 alert 狀態序列有留存；ruler 與 Alertmanager 自己的 metric 由觀察者收 | 哪條 alert 何時 pending、何時 firing；`for` 有沒有反覆重置；通知失敗了幾輪 | rule 沒報錯但永遠無法 firing 時，看不出來[^exp-prom-silent] | [第 2 步](#step-2)、[第 3 步](#step-3) |
| 3 | 每一則通知都有紀錄（alert recording） | 哪一則通知、何時、送到哪個接收端 | Alertmanager 的 metric 只到 integration，答不出來[^am-notify-metric-labels] | [第 4 步](#step-4) |
| 4 | rule 的測試、每次改動後重算契約、報告前後比較 | 改動有沒有讓結論變好或變差 | 改動的效果無法比較 | [第 6 步](#step-6) |

**怎麼知道做對了**：說得出你在第幾階，以及下一階缺的是哪一項。

**細節在哪**：[共同模型：監控的層](../model.md)、[規則放在哪一台](../architecture/placement.md#which-rules)。

## 第 2 步：ruler 這邊：alert 的狀態紀錄 {#step-2}

**做什麼**：確認 `ALERTS`、`ALERTS_FOR_STATE` 有寫下來、留得夠久、觀察者看得到。

**怎麼做**：

| 序列 | 內容 | 誰寫、寫到哪裡 |
|---|---|---|
| `ALERTS` | 每條 alert 的 pending／firing 狀態 | Prometheus 寫進自己的 TSDB；vmalert 經 `-remoteWrite.url` 寫回 |
| `ALERTS_FOR_STATE` | 值是 ActiveAt；值一直在變代表 pending 一直被重設 | 同上 |

依據：[抖動分析 §7](../reports/pending-jitter.md)、[vmalert 架構](../architecture/vmalert.md#remote-write)。

=== "Prometheus"

    這兩個序列不在 `/metrics`[^p-scrape-report]，觀察者要經 `/federate` 拿（[觀察者要抓什麼](../architecture/placement.md#observer-scrape)、[federate 過來了嗎](../components/observer.md#federation)）。能回頭看多遠由保留時間決定，實際值看 `/api/v1/status/runtimeinfo`（[retention 設定](../components/prometheus.md#usage-retention-config)）。

=== "VictoriaMetrics"

    vmalert 把 `ALERTS` 與 recording 結果先放進記憶體 queue，重試超過 `-remoteWrite.retryMaxTime`（30s）就丟棄[^vma-rw-queue][^vma-rw-retry]。寫不回去時看 `vmalert_remotewrite_errors_total`、`vmalert_remotewrite_dropped_rows_total`（[狀態寫得回去嗎](../components/vmalert.md#state-write)）。

能從它算出的東西（查詢都是**例子**）：

| 問題 | 例子 |
|---|---|
| pending 被重設幾次 | `changes(ALERTS_FOR_STATE{alertname="X"}[1h])`（[訊號](../components/prometheus.md#for-reset)） |
| 哪些 alert 在這段時間 firing 過 | `count by (alertname) (count_over_time(ALERTS{alertstate="firing"}[7d]))` |
| 從沒響過的 rule | 拿 `/api/v1/rules` 的 alert 名稱，扣掉上一列出現過的 |
| 每條 alert firing 多久 | 上上列的樣本數乘以 E <span class="at-chip at-ev-inferred">推論</span> |

**怎麼知道做對了**：在觀察者上查得到受測 ruler 的 `ALERTS`，而且最早的樣本比你要回頭看的時間還早。

**細節在哪**：[Alert 狀態](../architecture/prometheus.md#alert-state)、[vmalert 重啟後的還原](../components/vmalert.md#usage-state-restore)。

## 第 3 步：Alertmanager 這邊：通知的結果 {#step-3}

**做什麼**：分清 Alertmanager 自己的 metric 能回答什麼、不能回答什麼。

**怎麼做**：

| 問題 | 看什麼 | 能不能回答 |
|---|---|---|
| 收到幾筆 alert | `alertmanager_alerts_received_total` | 能 |
| 每個 integration 送出與失敗 | `alertmanager_notifications_total`、`alertmanager_notifications_failed_total{reason}`、`alertmanager_notification_requests_failed_total` | 能，以 integration 分[^am-notify-metric-labels] |
| 被抑制或靜音多少 | `alertmanager_notifications_suppressed_total` | 只有 `reason`，看不出是哪條 alert[^am-notify-suppressed-labels] |
| 叢集一致嗎 | `alertmanager_cluster_members`、`alertmanager_config_hash` | 能（[叢集一致嗎](../components/alertmanager.md#cluster-health)） |
| 哪一則通知、何時、送給誰 | — | 不能：通知的 metric 只有 `integration` label（開了功能旗標才多 `receiver_name`），沒有 alert 或 group[^am-notify-metric-labels]；API 只有 status、receivers、silences、alerts、alerts/groups 這幾組端點，沒有查過去通知的[^am034-api-paths] |

另外兩點：

- Alertmanager 的通知紀錄（nflog）在第一次成功送出後寫入，給通知流程去重用，保留 2 × `repeat_interval`[^ad-am-nflog-ts][^ad-am-repeat]。
- 失敗要整輪 flush 結束才計數[^exp-am-window]；SMTP 不回應時 counter 不動[^exp-am-smtp]。2xx 或 SMTP 250 不代表有人看到（[報告 §2](../reports/alertmanager.md)）。

**怎麼知道做對了**：觀察者上查得到受測 Alertmanager 的上面這些 metric，而且你知道最後一列要靠第 4 步。

**細節在哪**：[通知送出去了嗎](../components/alertmanager.md#delivery-failing)、[重試中的早期訊號](../components/alertmanager.md#attempts-failing)、[無法觀測的痕跡](../components/alertmanager.md#blind)、[每一段](../architecture/alert-delivery.md#hops)、[Alertmanager 報告 §2、§3](../reports/alertmanager.md)。

## 第 4 步：兩邊都留才接得起來 {#step-4}

**做什麼**：把 ruler 的狀態紀錄、Alertmanager 的 metric、逐則通知紀錄放在一起，看各自能回答哪些問題。

**怎麼做**：

| 問題 | 只看 ruler 紀錄 | 只看 Alertmanager metric | 加上逐則通知紀錄 |
|---|---|---|---|
| 條件成立到有人收到花了多久 | 只到 pending、firing 的時間 | 只有每個 integration 的送出延遲分布 | 每則通知的收到時間可以和 firing 時間對 |
| 同一件事發了幾次 | firing 持續多久 | 每個 integration 的總數，分不出是哪件事 | 每則通知帶的 alert，可以逐件數 |
| 哪些 alert 常被靜音 | 看不到，靜音在 Alertmanager | 只有 `reason`[^am-notify-suppressed-labels] | 被靜音的不會送出，所以也不會出現[^ad-am-pipeline]；要看 `/api/v2/silences`[^am034-api-paths] |
| 通知有沒有真的送出 | 看不到 | 失敗的輪數 | 收到就有一筆；沒收到要對照第 1 階的 Watchdog |

要留逐則通知紀錄時：

| 要點 | 內容 | 依據 |
|---|---|---|
| 接收端怎麼記 | webhook 接收端每收到一則通知就記一筆事件與原始 payload，時間用接收端自己的牆鐘（[lab/alert-delivery](https://github.com/HahaSula/alert-trust/tree/main/lab/alert-delivery) 的做法） | <span class="at-chip at-ev-tested">實測</span>[^exp-ad-group-wait] |
| 每則通知帶什麼 | payload 有 `receiver`、`status`、`groupKey`；裡面每個 alert 有 `status`、`startsAt`、`fingerprint` | <span class="at-chip at-ev-code">讀碼</span>[^am034-webhook-message][^am034-template-data][^am034-template-alert] |
| 不影響原本的路由 | 子路由比對到、而且沒設 `continue: true` 時，就不再比對後面的同層路由；設了才會繼續往下比 | <span class="at-chip at-ev-code">讀碼</span>[^am034-route-continue] |
| 沒有測過的 | lab 只有單一 group、單一 receiver、沒有負載；「記錄用的 route 加 `continue: true` 放在正式路由前面」這種配置，本 repo 沒有實測 | — |

**怎麼知道做對了**：上表你最在意的問題，都有一欄答得出來。

**細節在哪**：[從觸發到通知](../architecture/alert-delivery.md#summary)、[Alertmanager 報告 §2](../reports/alertmanager.md)。

## 第 5 步：固定的回頭看 {#step-5}

**做什麼**：兩張清單，一張由事故觸發，一張由你定的週期或改動觸發。

**怎麼做**：

**每次事故後**，四段各問一句，結果對到三種處理：

| 段 | 問 | 答案是「沒抓到」時 |
|---|---|---|
| 偵測 | 條件與視窗在當時的尖峰下成立嗎？ | 改 rule（[調整 rule 與 scrape](change-rules.md#step-3)） |
| 載入 | rule 在 ruler 上、讀得到資料嗎？ | 改 rule 或補來源（[永遠沒資料](debug.md#no-data)） |
| 路由 | 通知有送到對的 receiver 嗎？ | 改 route（[沒收到通知](debug.md#no-notification)） |
| 自我監控 | 監控系統有沒有人知道它自己出事？ | 補訊號（[調整架構](change-architecture.md#step-2)） |

查得到的範圍以外的，記成「看不到」，連到該卡的[目前無法觀測的痕跡](debug.md#blind)。

可以直接複製到事故紀錄：

```text
事故後檢查（四段各一句）

1. 偵測：條件與視窗在當時的尖峰下成立嗎？
   結論：
   結果對到哪一類：沒問題／改 rule／看不到
2. 載入：rule 在 ruler 上、讀得到資料嗎？
   結論：
   結果對到哪一類：沒問題／改 rule 或補來源／看不到
3. 路由：通知有送到對的 receiver 嗎？
   結論：
   結果對到哪一類：沒問題／改 route／看不到
4. 自我監控：監控系統有沒有人知道它自己出事？
   結論：
   結果對到哪一類：沒問題／補訊號／看不到
```

**定期與每次改動後**：

- 重量 scrape 耗時與 group 耗時，用 `tools/fit_contracts.py` 重算契約（[第 1 階](../tools/start.md)）。
- 重跑 `tools/review.py` 與覆蓋檢查，和上一份報告逐項比。
- 看第 2 步的例子：從沒響過的 critical rule、一直在響的 rule。

=== "自己讀"

    照兩張清單逐項做，結果寫在同一份紀錄裡。

=== "CLI"

    ```bash
    python3 tools/review.py --rules my-rules/*.yml --config prometheus.yml --alertmanager alertmanager.yml \
        --merge report-prev/inventory.yaml --out report
    ```

=== "Claude Code"

    ```text
    /alert-trust-core:selfcheck
    ```

**怎麼知道做對了**：每次事故都有四段各一句的結論；每份新報告都和上一份比過。

**細節在哪**：[從症狀找原因](debug.md)、[檢查 rule 檔](../tools/rule-review.md)、[從哪裡開始](../tools/start.md)。

## 第 6 步：改 rule 的固定做法 {#step-6}

**做什麼**：每次改動都留下同一組東西，下一次才比得了。

**怎麼做**：

| 要留的 | 從哪裡來 |
|---|---|
| 改之前的量測值（scrape 與 group 耗時的尖峰） | [調整 rule 與 scrape 第 1 步](change-rules.md#step-1) |
| 契約計算結果 | `tools/fit_contracts.py` 的報告 |
| `promtool test rules` 的測試檔 | [上線前驗](change-rules.md#step-5) |
| 提案檔檢查 | `tools/proposal_check.py` |
| answers 檔、`report/inventory.yaml` | 每次回答都寫進去，答過的不再問 |

answers 與 `inventory.yaml` 是環境的記憶，記的是你的環境，要放在私有的地方，不要 commit 到公開 repo。

**怎麼知道做對了**：拿任何一次改動，都找得到改之前的數字、契約結果與測試。

**細節在哪**：[回答會寫回去](../tools/rule-review.md#answers)、[提案檔檢查](../tools/rule-review.md#proposal-check)。

## 第 7 步：目前給不了的 {#step-7}

**做什麼**：知道哪些問題目前沒有訊號可以回答，不要寫成「正常」。

**怎麼做**：看每張卡的「目前無法觀測的痕跡」：

| 範圍 | 連結 |
|---|---|
| 哪一條 rule 造成查詢負載；永遠回空的 rule | [Prometheus](../components/prometheus.md#blind) |
| 重啟後 `for` 有沒有還原成功 | [vmalert](../components/vmalert.md#blind) |
| SMTP 卡住的 group；存活探測看不出通知已經送不出去 | [Alertmanager](../components/alertmanager.md#blind) |
| 補回的資料 rule 不會補判 | [vmagent](../components/vmagent.md#blind) |
| 外部 dead man's switch 自己停機 | [外部觀察者](../components/observer.md#blind) |

**怎麼知道做對了**：事故紀錄裡「看不到」的項目，都對得到上表的一列。

**細節在哪**：[元件卡總覽](../components/index.md)。

## 卡住時

| 情況 | 怎麼辦 | 連結 |
|---|---|---|
| 沒有外部觀察者，`ALERTS` 只在受測那台 | 受測那台停掉時紀錄也跟著停；先補觀察者 | [調整架構](change-architecture.md#step-3) |
| vmalert 沒設 `-remoteWrite.url` | `ALERTS` 沒有寫回；重啟後 `for` 也無法還原 | [vmalert 卡](../components/vmalert.md#usage-state-restore) |
| 只有 Alertmanager 的 metric | 答得出失敗幾輪，答不出是哪一則 | [第 3 步](#step-3) |

## 做完的檢核

- 你在第幾階？下一階缺哪一項？
- 觀察者上查得到受測 ruler 的 `ALERTS` 嗎？能回頭看多久？
- 「條件成立到有人收到花了多久」，你用哪一種紀錄回答？
- 上一次事故的四段結論在哪裡？
- 上一次改動前後的報告，比過了嗎？

## 下一步

- 補觀察者與紀錄：[調整架構](change-architecture.md)
- 事故當下：[從症狀找原因](debug.md)
- 重新認識整個架構：[了解你的監控架構](understand.md)
