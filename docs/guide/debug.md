# 從症狀找原因

<div class="at-brief" markdown>

- **什麼時候看這頁**：alert 該響沒響、太晚響、來回跳、通知沒到或太多，或監控系統自己壞了才發現。
- **要準備**：出問題的 alert 名稱與大概的時間；能查 ruler 與 Alertmanager 更好，只有 rule 檔也能從第 2 步開始。
- **做完你會有**：問題落在哪一段（偵測、載入、路由、自我監控）、依據是哪個訊號，以及要回到哪一頁修。

</div>

## 路線

<div class="at-route" markdown>

1. [排時間線](#step-1)
1. [四段分開問](#step-2)
1. [找到症狀那一節](#step-3)
1. <span>照檢查表依序查</span>
1. <span>回到調整頁修</span>

</div>

先用時間線找出 alert 停在哪一步，再到對應的症狀表依序檢查。每張表的「怎麼修」連回調整頁。

## 第 1 步：排時間線 {#step-1}
**做什麼**：找出 alert 停在「條件成立 → pending → firing → 送到 Alertmanager → 發出通知」的哪一步。

**怎麼做**：

=== "Prometheus"

    | 時間點 | 查什麼 | 細節 |
    |---|---|---|
    | 條件成立 | 把 rule 的表達式拿去查；`count(M)` 確認 selector 有資料 | [上線前要看什麼（報告 §6）](../reports/prometheus-trust.md) |
    | pending | `ALERTS{alertname="X"}` 的 `alertstate`；`changes(ALERTS_FOR_STATE{alertname="X"}[1h])` | [Alert 的 for 有沒有反覆重置](../components/prometheus.md#for-reset) |
    | firing | `ALERTS{alertstate="firing"}`；`/api/v1/rules` 的 `state`、`alerts[].activeAt` | [Alert 狀態](../architecture/prometheus.md#alert-state) |
    | 送到 Alertmanager | `prometheus_notifications_errors_total`、`prometheus_notifications_dropped_total`；Alertmanager `/api/v2/alerts` 的 `updatedAt` | [送得到 Alertmanager 嗎](../components/prometheus.md#notify-to-alertmanager)、[每一段](../architecture/alert-delivery.md#hops) |
    | 發出通知 | `alertmanager_notifications_failed_total`、`alertmanager_notifications_suppressed_total`；接收端自己的紀錄 | [通知送出去了嗎](../components/alertmanager.md#delivery-failing) |

=== "VictoriaMetrics"

    | 時間點 | 查什麼 | 細節 |
    |---|---|---|
    | 條件成立 | 把 rule 的表達式拿去查；資料延遲 `time() - timestamp(m)` | [vmalert 的視窗](../contracts.md#vm-range-window) |
    | pending、firing | vmalert 的 `/api/v1/rules`；寫回 `-remoteWrite.url` 的 `ALERTS`、`ALERTS_FOR_STATE` | [vmalert 架構](../architecture/vmalert.md#remote-write) |
    | 送到 Alertmanager | `vmalert_alerts_send_errors_total`；Alertmanager `/api/v2/alerts` 的 `updatedAt` | [送得到 Alertmanager 嗎](../components/vmalert.md#notifier-errors) |
    | 發出通知 | `alertmanager_notifications_failed_total`、`alertmanager_notifications_suppressed_total`；接收端自己的紀錄 | [通知送出去了嗎](../components/alertmanager.md#delivery-failing) |

**怎麼知道做對了**：說得出 alert 最後一個有紀錄的時間點，以及下一個時間點為什麼沒有發生。

**細節在哪**：[從觸發到通知](../architecture/alert-delivery.md#summary)、[Prometheus 報告第 8 節的告警規則](../reports/prometheus-trust.md#rules)。

## 第 2 步：四段分開問 {#step-2}
**做什麼**：把「X 分鐘內會不會有人被 page」拆成四段，各自回答。

| 段 | 問什麼 | 從哪裡看 |
|---|---|---|
| 偵測（rule 邏輯） | 條件與視窗在尖峰下成立嗎 | [信任契約](../contracts.md)、[計算器](../tools/calculator.md) |
| 載入 | rule 真的在 ruler 上、讀得到資料嗎 | [檢查 rule 檔：第 2 步](../tools/rule-review.md) |
| 路由 | Alertmanager 有送到對的 receiver 嗎 | [從觸發到通知](../architecture/alert-delivery.md#pitfalls) |
| 自我監控 | Watchdog、dead man's switch、觀察者還在嗎 | [規則放在哪一台](../architecture/placement.md#mistakes) |

**怎麼做**：

=== "自己讀"

    依上表四段各查一次，先查最上游的那一段。

=== "CLI"

    ```bash
    python3 tools/review.py --rules my-rules/*.yml --config prometheus.yml --alertmanager alertmanager.yml \
        --notify-within 5m --out report
    python3 tools/collect.py --out snapshot --prom prom-a=http://localhost:9090
    python3 tools/check_metric_sources.py --rules my-rules/*.yml --config prometheus.yml \
        --live snapshot/prom-a/metric_jobs.json --out report
    ```

=== "Claude Code"

    ```text
    /alert-trust-core:rule-review my-rules/*.yml
    ```

    直接問「5 分鐘內會不會有人被 page」，第一句會先回答這個，再分四段列。

**怎麼知道做對了**：四段各有一句結論，其中一段是「這裡斷了」或「未確認」。

**細節在哪**：[檢查 rule 檔](../tools/rule-review.md)、[偵測時間估算](../tools/rule-review.md#notify-estimate)。

## 第 3 步：找到症狀那一節 {#step-3}
**做什麼**：從下表找到最像的症狀，依該節的表格由上往下查。

**怎麼做**：

| 症狀 | 最常見的原因 | 跳到 |
|---|---|---|
| 條件成立，alert 沒有響 | 視窗內 sample 不夠，`for` 反覆重置 | [沒有響](#no-fire) |
| alert 很晚才響 | `group_interval`、重啟後 `for` 重新計時 | [很晚才響](#late) |
| pending 反覆歸零 | 一次 scrape 失敗寫入 stale 標記 | [pending 反覆歸零](#pending-reset) |
| firing 與 resolved 來回 | 續送中斷超過 EndsAt | [假 resolved](#fake-resolved) |
| firing 了但沒收到通知 | 路由、抑制、送出失敗 | [沒收到通知](#no-notification) |
| 通知重複或暴增 | 副本 label、叢集不一致 | [重複或暴增](#duplicates) |
| rule 永遠沒資料，或一直在響 | job 名稱對不上、被 relabel 丟掉 | [永遠沒資料](#no-data) |
| 監控系統自己壞了，事後才發現 | 規則放錯台 | [監控系統自己壞了](#self-failure) |
| 圖上看起來正常，當時卻沒告警 | 寫入失敗後資料補回，rule 不補判 | [事後補回](#backfilled) |
| scrape 失敗或逾時 | exporter 期限比 `scrape_timeout` 長 | [scrape 失敗](#scrape-fail) |
| dead man's switch 誤報或該報沒報 | 等待時間、Watchdog 沒有專用 route | [dead man's switch](#deadman) |
| 監控系統本身變慢或資源吃緊 | scrape、rule group 耗時接近 interval；查詢 slot、記憶體、磁碟 | [變慢或資源吃緊](#slow-monitoring) |

**怎麼知道做對了**：某一列的「看到什麼代表是這裡」和你看到的一致。

**細節在哪**：下面每一節；資料庫告警見[資料庫與主機的告警](#targets)。

## 條件成立，alert 沒有響 {#no-fire}

| # | 查什麼 | 看到什麼代表是這裡 | 為什麼 | 怎麼修 |
|---|---|---|---|---|
| 1 | `prometheus_config_last_reload_successful`；vmalert 對照預期 rule 數與 `/api/v1/rules` | 0（仍在跑舊設定）；rule 不在列表 | [Prometheus 設定生效了嗎](../components/prometheus.md#config-reload)、[vmalert rule 有載入嗎](../components/vmalert.md#rules-loaded)[^vma-eval-samples] | [上線前驗](change-rules.md#step-5) |
| 2 | `count(M)`，job 條件照 rule 寫 | 回空 | job 名稱不符時規則照常載入、永遠沒資料[^exp-prom-k8s] | [永遠沒資料](#no-data) |
| 3 | `count_over_time(M[R])` | 少於函式要的 n + k | 視窗內不足 2 點時 `rate` 回傳空[^exp-prom-silent][^p-alert-delete]（[視窗契約](../contracts.md#range-window)） | [算每條 rule](change-rules.md#step-3) |
| 4 | `scrape_duration_seconds` ÷ `scrape_interval`；`prometheus_target_interval_length_seconds` | 比值 > 1；實際間隔大於設定值 | tick 被丟掉，視窗內樣本變少[^p-scrape-run]（[Scrape 契約](../contracts.md#scrape-within-interval)、[訊號](../components/prometheus.md#scrape-ratio)） | [量](change-rules.md#step-1) |
| 5 | `changes(ALERTS_FOR_STATE{alertname="X"}[1h])` | 大於 0 而且從沒 firing | 沒報錯卻永遠無法 firing 時只有它會動[^exp-prom-silent]（[訊號](../components/prometheus.md#for-reset)、[抖動分析](../reports/pending-jitter.md)） | [算每條 rule](change-rules.md#step-3) |
| 6 | `prometheus_rule_group_last_duration_seconds` ÷ `prometheus_rule_group_interval_seconds`；vmalert `vmalert_iteration_duration_seconds` ÷ `vmalert_iteration_interval_seconds` | > 0.8 | 超過 1 時跳過評估[^exp-prom-cpu][^p-group-missed]（[Group 契約](../contracts.md#group-within-interval)） | [關鍵 alert 獨立成小 group](../components/prometheus.md#usage-group-layout) |
| 7 | `prometheus_engine_queries` ÷ `prometheus_engine_queries_concurrent_max` | 接近 1 | rule 與 API 搶同一組 slot[^exp-prom-query][^p-engine-queue]（[查詢 slot](../components/prometheus.md#query-slots)） | [先限制 dashboard 查詢](../components/prometheus.md#usage-query-concurrency) |
| 8 | vmalert：`time() - timestamp(m)` 的尖峰（L）對照 `eval_delay`（D） | L > D | 視窗內沒有可見 sample[^exp-vm-matrix]（[vmalert 的視窗](../contracts.md#vm-range-window)） | [算每條 rule](change-rules.md#step-3) |

## alert 很晚才響 {#late}

| # | 查什麼 | 看到什麼代表是這裡 | 為什麼 | 怎麼修 |
|---|---|---|---|---|
| 1 | `tools/review.py --notify-within 5m`，或[計算器](../tools/calculator.md)的偵測延遲上限 | 推算的最壞時間超過時限 | 上限由 I、d 或 O、E、T、F 組成（[公式從哪裡來](../tools/calculator.md)） | [算每條 rule](change-rules.md#step-3) |
| 2 | `amtool config routes test` 找出 alert 走的 route 與它的 `group_wait`、`group_interval` | alert 加入已經在響的 group | 已在響的 group 要等下一個 `group_interval` tick[^ad-am-group-interval][^exp-ad-group-interval] | [要快的 alert 分到短的 route](../architecture/alert-delivery.md#pitfalls) |
| 3 | `changes(process_start_time_seconds[15m])` | 那段時間重啟過 | `for` 小於 `--rules.alert.for-grace-period` 的 alert 重啟後重新計時[^p-forgrace] | [重啟的偵測空窗](../components/prometheus.md#usage-restart-gap) |
| 4 | 推算 vs 實際：Alertmanager `/api/v2/alerts` 的 `updatedAt` 與接收端收到的時間 | 卡在 Alertmanager 之後 | 新 group 等 `group_wait`[^ad-am-group-wait]；HA 第 N 台等 N × 15s[^ad-am-peer-timeout] | [最壞情況](../architecture/alert-delivery.md#worst-case) |

## pending 反覆歸零 {#pending-reset}

| # | 查什麼 | 看到什麼代表是這裡 | 為什麼 | 怎麼修 |
|---|---|---|---|---|
| 1 | `changes(ALERTS_FOR_STATE{alertname="X"}[1h])` | 值一直在變 | `ALERTS_FOR_STATE` 的值是 ActiveAt，pending 被刪除時重設[^p-alert-delete]（[抖動分析 §3](../reports/pending-jitter.md)） | 繼續查下兩列 |
| 2 | `sum by (job) (sum_over_time((up == bool 0)[7d:30s]))` | 有失敗 | scrape 失敗寫入 stale 標記，instant selector 立刻變空[^pqw-p3-failed-stale][^pqw-p3-instant-stale]（[沒有 range 的查詢](../contracts.md#lookback)） | 視窗容忍 k 次失敗；用 `stale` 的 promtool 測試證明（[怎麼測](../tools/rule-review.md#for-reset-test)） |
| 3 | `count_over_time(M[R])` 在不同評估時間的值 | 有時只有 1 | 視窗剛好等於 2S 時，加了 offset 仍有約 20% 空結果[^exp-jitter] | [算每條 rule](change-rules.md#step-3)，留餘裕 |

## firing 與 resolved 來回（假 resolved） {#fake-resolved}

| # | 查什麼 | 看到什麼代表是這裡 | 為什麼 | 怎麼修 |
|---|---|---|---|---|
| 1 | `prometheus_rule_evaluation_failures_total`；vmalert `vmalert_alerting_rules_errors_total` | 那段時間增加 | vmalert 查詢失敗時不續送，約 2 分鐘後被標成 resolved[^exp-vm-faults][^vma-exec-send] | [續送契約](../contracts.md#resend-endsat) |
| 2 | `prometheus_notifications_errors_total`；`vmalert_alerts_send_errors_total` | 增加 | 續送中斷超過 EndsAt，Alertmanager 自動 resolved[^ad-p-validuntil]（[和 ruler 的互動](../architecture/alert-delivery.md#interaction)） | [沒收到通知](#no-notification) 的第 1 列 |
| 3 | vmalert `flag{name="rule.resendDelay"}`；Prometheus `/api/v1/status/flags` 的 `rules.alert.resend-delay` | 中斷 > `4 × max(resend, E) − P` | EndsAt 從上一次送出起算[^vma-resend]（[vmalert 設定](../components/vmalert.md#resolve-settings)） | 拉長 resend，代價是 Watchdog 也更久才斷[^exp-vm-resend] |
| 4 | 觀察者上的 `up{job="prometheus"}` | 0 | ruler 停掉時也會送出假 resolved[^exp-ad-endsat] | [Prometheus 活著嗎](../components/prometheus.md#prometheus-down) |

## firing 了但沒收到通知 {#no-notification}

| # | 查什麼 | 看到什麼代表是這裡 | 為什麼 | 怎麼修 |
|---|---|---|---|---|
| 1 | `prometheus_notifications_errors_total`、`dropped_total`、`alertmanagers_discovered`；vmalert `vmalert_alerts_send_errors_total` | 增加，或 discovered < 1 | ruler 送不到 Alertmanager[^exp-prom-heartbeat][^p-notifier-sendall]（[Prometheus](../components/prometheus.md#notify-to-alertmanager)、[vmalert](../components/vmalert.md#notifier-errors)） | [改動目錄](change-architecture.md#step-3) |
| 2 | Alertmanager `/api/v2/alerts` | 沒有這條 alert | 還沒進 alert store（[每一段：第 4、5 段](../architecture/alert-delivery.md#hops)） | 回到第 1 列 |
| 3 | `alertmanager_notifications_suppressed_total`（依 `reason`）；`amtool config routes test` | 增加；route 走到非預期的 receiver | 被 inhibit、silence 或時間區間擋下[^ad-am-pipeline][^am-notify-suppressed-labels]（[通知流程](../architecture/alertmanager.md#pipeline)） | 改 route、inhibit 的 `equal` |
| 4 | `increase(alertmanager_notifications_failed_total{reason!="contextCanceled"}[2h])`（2h 換成 2 × 最大 `group_interval`） | > 0 | 失敗要整輪 flush 結束才計數[^exp-am-delivery][^exp-am-window]（[通知送出去了嗎](../components/alertmanager.md#delivery-failing)） | 修 receiver；早期訊號看[重試](../components/alertmanager.md#attempts-failing) |
| 5 | Watchdog 有沒有到外部 dead man's switch；email 的 canary 信箱 | counter 不動卻沒收到 | SMTP 不回應時整個 group 停止通知，counter 不動[^exp-am-smtp] | [端到端](../components/alertmanager.md#end-to-end) |

## 通知重複或暴增 {#duplicates}

| # | 查什麼 | 看到什麼代表是這裡 | 為什麼 | 怎麼修 |
|---|---|---|---|---|
| 1 | Alertmanager `/api/v2/alerts`：同一事件的 alert 是否只差副本 label | 有 | Alertmanager 以整組 label 當 key，不會合併[^am034-alerts-put-fingerprint] | [labeldrop 副本 label](../components/prometheus.md#usage-ha-replica-label) |
| 2 | `alertmanager_cluster_members`、`alertmanager_cluster_failed_peers`、`alertmanager_config_hash` | 成員數少於台數、hash 不一致 | 叢集分裂時各實例都會送（[報告 §1](../reports/alertmanager.md)）；存活那台重啟後 `failed_peers` 歸零[^exp-am-ha] | [叢集一致嗎](../components/alertmanager.md#cluster-health)、[0.34 memberlist](../components/alertmanager.md#usage-ha-memberlist-034) |
| 3 | `amtool config routes test`：route 的 `group_by`、`repeat_interval` | `group_by: ['...']`；`repeat_interval` 小於 `group_interval` | 每個 alert 都是新 group[^ad-am-groupby-all]；重送只落在 tick 上[^ad-am-repeat] | [常見的坑](../architecture/alert-delivery.md#pitfalls)、[repeat_interval](../architecture/alert-delivery.md#repeat-interval) |

## rule 永遠沒資料，或一直在響 {#no-data}

| # | 查什麼 | 看到什麼代表是這裡 | 為什麼 | 怎麼修 |
|---|---|---|---|---|
| 1 | `tools/check_metric_sources.py --rules … --config prometheus.yml --out report` | 「job 對不上」「被 relabel 丟掉」 | rule 讀的 metric 根本沒有人在抓（[第 2 步](../tools/rule-review.md)） | 改 rule 的 job 條件或 relabel |
| 2 | 同上加 `--live snapshot/<id>/metric_jobs.json` | 「live 查不到」 | 有 job 但這個 metric 不存在 | 確認 exporter 有沒有輸出 |
| 3 | `report/summary.md` 的「永遠不會響」「一直在響」 | `absent()` 對到空，一直在響 | `tools/review.py` 第一份報告就列出這兩類（[檢查 rule 檔](../tools/rule-review.md)） | 同第 1 列 |
| 4 | 卡片的必問題：exporter 或服務的預設設定（例如 etcd 的 `--metrics` 預設 basic） | 預設下這組 metric 不存在 | 回答前就用預設值套用，受影響的 rule 標「沒有資料」（[回答前、答不出來](../tools/rule-review.md#unanswered)） | 開啟該設定，或改用有輸出的 metric |

## 監控系統自己壞了，事後才發現 {#self-failure}

| # | 查什麼 | 看到什麼代表是這裡 | 為什麼 | 怎麼修 |
|---|---|---|---|---|
| 1 | `report/inventory.md` 的 rule 擺放表（`placement`） | 「監控 ruler 自己、卻由同一台評估」 | 它停了，這些規則也停了（[常見的放錯](../architecture/placement.md#mistakes)） | 移到觀察者（[改動目錄](change-architecture.md#step-3)） |
| 2 | 觀察者上的 `up`，每個監控元件一條 | 缺 series | 觀察者沒抓到它[^exp-prom-blackbox]（[抓得到每個元件嗎](../components/observer.md#scrapes-all-infra)） | [觀察者要抓什麼](../architecture/placement.md#observer-scrape) |
| 3 | 觀察者 `prometheus.yml` 的 `alerting` | 指向受測的 Alertmanager | 受測 Alertmanager 壞掉時 meta 告警一起送不出去[^exp-prom-heartbeat]（[告警路徑](../components/observer.md#separate-alert-path)） | 觀察者用自己的 Alertmanager |
| 4 | 觀察者自己的 Watchdog 有沒有到外部 dead man's switch | 沒有 | 觀察者停了也沒人知道（[自己的 DMS](../components/observer.md#own-deadman)） | 送到外部 dead man's switch |

## 圖上看起來正常，當時卻沒告警 {#backfilled}

| # | 查什麼 | 看到什麼代表是這裡 | 為什麼 | 怎麼修 |
|---|---|---|---|---|
| 1 | vmagent `vmagent_remotewrite_retries_count_total`、`vm_persistentqueue_bytes_dropped_total` | 那段時間增加 | 恢復後資料補回，圖上沒有缺口，但 rule 不補判[^exp-vm-faults]（[寫得出去嗎](../components/vmagent.md#remote-write-retries)） | 補判只有建議、沒有實測（[vmagent 無法觀測](../components/vmagent.md#blind)） |
| 2 | vmalert `vmalert_remotewrite_errors_total`、`vmalert_remotewrite_dropped_rows_total` | 增加 | 狀態寫不回去，重試超過時間就丟棄[^exp-vm-vl][^vma-rw-retry] | [狀態寫得回去嗎](../components/vmalert.md#state-write) |
| 3 | Prometheus：`scrape_duration_seconds` 與 `changes(ALERTS_FOR_STATE{alertname="X"}[1h])` | d 大、`for` 有重置 | 最新那段 d 的資料在評估時還沒寫入[^pqw-p3-scrape-time]，事後查卻看得到 | [記錄 rule 當下看到的資料](../reports/prometheus-trust.md#probe)；[加 offset](change-rules.md#step-4) |

## scrape 失敗或逾時 {#scrape-fail}

| # | 查什麼 | 看到什麼代表是這裡 | 為什麼 | 怎麼修 |
|---|---|---|---|---|
| 1 | `max by (job) (max_over_time(scrape_duration_seconds[7d]))` 對照 τ | 等於或超過 τ | 超過 τ 那一次失敗，series 立刻拿到 stale 標記[^bl-p3-scrape-ctx][^bl-p3-failed-stale][^bl-p3-up-health]（[逾時的後果](../tools/baseline.md#defaults)） | [定基準值](change-rules.md#step-2) |
| 2 | exporter 自己的期限：是否讀 `X-Prometheus-Scrape-Timeout-Seconds` | 不讀，而且期限比 τ 長 | postgres_exporter 預設 1m、redis_exporter 預設 15s[^bl-pg-coll-timeout-flag][^rx-flag-timeout]（[exporter 期限](../contracts.md#exporter-deadline)） | 期限設得比 τ 短 |
| 3 | exporter 自己的耗時 metric，例如 `redis_exporter_last_scrape_duration_seconds` | 比 `scrape_duration_seconds` 長 | d_max ≈ τ 時看到的是被截斷的值（[推導步驟 3](../tools/baseline.md#procedure)） | 暫時放寬 τ（仍 < S）再量 |
| 4 | `sum by (job) (sum_over_time((up == bool 0)[7d:30s]))` | 有失敗 | 一個慢查詢拖住單一連線的 exporter[^exp-pg]（[Exporter 架構](../architecture/exporters.md#postgres-exporter)） | [慢 job 的選項](../tools/baseline.md) |

## dead man's switch 誤報或該報沒報 {#deadman}

| # | 查什麼 | 看到什麼代表是這裡 | 為什麼 | 怎麼修 |
|---|---|---|---|---|
| 1 | `amtool config routes test` 帶 `alertname=Watchdog` | 走到主路由 | 重送週期變成主路由的 `repeat_interval`[^ad-am-route-inherit][^ad-am-repeat] | [Watchdog 專用 route](../components/alertmanager.md#usage-watchdog-route) |
| 2 | DMS 的等待對照 `4 × max(resend, E) + repeat_interval + group_interval` | 等待比它短 | ruler 停機後 Alertmanager 仍重送 Watchdog 到 EndsAt[^exp-prom-heartbeat] | [等待時間契約](../contracts.md#deadman-wait) |
| 3 | vmalert 的 Watchdog：`flag{name="rule.resendDelay"}` | 不是 0 | 設了以後查詢中斷時 Watchdog 也不會斷[^exp-vm-resend] | [放在獨立的 vmalert](../architecture/placement.md#which-rules) |

## 監控系統本身變慢或資源吃緊 {#slow-monitoring}

下面多數是元件卡第 2 級「接近極限的預警」的訊號。Prometheus 的在[第 2 級](../components/prometheus.md#misuse-tier-2)，VictoriaMetrics 的在 [VM](../components/victoriametrics.md#misuse)、[vmagent](../components/vmagent.md#misuse)、[vmalert](../components/vmalert.md#misuse)。

| # | 查什麼 | 看到什麼代表是這裡 | 為什麼 | 訊號 |
|---|---|---|---|---|
| 1 | `scrape_duration_seconds` ÷ `scrape_interval`；`prometheus_target_interval_length_seconds` | 比值接近 1；實際間隔大於設定值 | 抓不完時 tick 被丟掉，`for` 反覆重置[^exp-prom-silent][^p-scrape-run] | [Prometheus](../components/prometheus.md#scrape-ratio)、[vmagent](../components/vmagent.md#scrape-ratio) |
| 2 | `prometheus_rule_group_last_duration_seconds` ÷ `prometheus_rule_group_interval_seconds`；vmalert 用 `vmalert_iteration_duration_seconds` ÷ `vmalert_iteration_interval_seconds` | > 0.8 | 超過 interval 時跳過評估，`health` 仍是 `ok`[^exp-prom-cpu][^p-group-missed][^vma-missed] | [Prometheus](../components/prometheus.md#rule-group-ratio)、[vmalert](../components/vmalert.md#group-ratio) |
| 3 | `prometheus_engine_queries` ÷ `prometheus_engine_queries_concurrent_max`；VM 看 `vm_concurrent_select_limit_timeout_total` | 接近 1；VM 的 counter 增加 | Grafana 重查詢讓 rule group 從幾秒變 40 秒，scrape 不受影響[^exp-prom-query][^p-engine-queue][^vms-queue] | [查詢 slot](../components/prometheus.md#query-slots)、[VM 查詢飽和](../components/victoriametrics.md#query-saturation) |
| 4 | container working set ÷ memory limit | > 0.8 | K8s 實測：OOM 重啟時 Prometheus 自己查不到原因，因為當時沒有在抓資料[^exp-prom-k8s] | [記憶體](../components/prometheus.md#memory-limit) |
| 5 | `node_filesystem_avail_bytes`（K8s 用 `kubelet_volume_stats_available_bytes`）；VM 看 `vm_storage_is_read_only` | 低於 15% 或 24 小時內用完；VM 唯讀為 1 | Prometheus 自己的 metric 沒有磁碟剩餘空間（推論）[^exp-prom-storage]；vmstorage 唯讀時 rule 不報錯[^exp-vm-faults][^vst-readonly] | [Prometheus 磁碟](../components/prometheus.md#disk-free)、[VM 唯讀](../components/victoriametrics.md#read-only) |
| 6 | compaction、checkpoint 失敗；`reloads_total` 停止增加 | 失敗計數增加，或 reload 停了 | 空間被 compaction 用完時 reload 停止，retention 不再執行[^exp-prom-storage][^p-db-run] | [TSDB 維護](../components/prometheus.md#tsdb-maintenance) |
| 7 | vmagent `vm_persistentqueue_free_disk_space_bytes` ÷ deriv(`vm_persistentqueue_bytes_pending`[15m]) | < 4h | 上游規則以 4 小時為門檻；可用空間是 `-remoteWrite.maxDiskUsagePerURL` 減去已堆積量，和磁碟剩餘取小者[^vmag-rule-pq-4h][^vmag-maxdisk] | [buffer](../components/vmagent.md#buffer-time-to-full) |

## 資料庫與主機的告警 {#targets}

| 對象 | 怎麼監控 | 誤用或接近極限的訊號 | Claude Code |
|---|---|---|---|
| MySQL | [targets/mysql](../targets/mysql.md) | [不正確使用時的觀測](../components/mysql.md#misuse) | `/alert-trust-mysql:mysql` |
| MariaDB | [targets/mariadb](../targets/mariadb.md) | [不正確使用時的觀測](../components/mariadb.md#misuse) | `/alert-trust-mariadb:mariadb` |
| PostgreSQL | [targets/postgres](../targets/postgres.md) | [不正確使用時的觀測](../components/postgres_exporter.md#misuse) | `/alert-trust-postgresql:postgresql` |
| Valkey／Redis | [targets/valkey](../targets/valkey.md) | [不正確使用時的觀測](../components/redis_exporter.md#misuse) | `/alert-trust-valkey:valkey` |
| etcd | [targets/etcd](../targets/etcd.md) | [不正確使用時的觀測](../components/etcd.md#misuse) | `/alert-trust-etcd:etcd` |
| TiDB | [targets/tidb](../targets/tidb.md) | [不正確使用時的觀測](../components/tidb.md#misuse) | `/alert-trust-tidb:tidb` |
| YugabyteDB | [targets/yugabytedb](../targets/yugabytedb.md) | [不正確使用時的觀測](../components/yugabytedb.md#misuse) | `/alert-trust-yugabytedb:yugabytedb` |
| ClickHouse | [targets/clickhouse](../targets/clickhouse.md) | [不正確使用時的觀測](../components/clickhouse.md#misuse) | `/alert-trust-clickhouse:clickhouse` |
| MongoDB | [targets/mongodb](../targets/mongodb.md) | [不正確使用時的觀測](../components/mongodb_exporter.md#misuse) | `/alert-trust-mongodb:mongodb` |
| 主機與容器 | [主機卡](../components/host.md) | [不正確使用時的觀測](../components/host.md#misuse) | `/alert-trust-host:host` |

訊號分不出成因、要靠資料庫內的資料確認時，看[資料庫使用](../usage/index.md)各頁的「出事當下怎麼診斷」。

## 查不到的 {#blind}

有些痕跡元件有，但 exporter 或 endpoint 沒有輸出，任何查詢都看不到。每張卡的「目前無法觀測的痕跡」列出這些範圍與建議方案，例如 [Prometheus](../components/prometheus.md#blind)（哪一條 rule 造成查詢負載）、[vmalert](../components/vmalert.md#blind)、[Alertmanager](../components/alertmanager.md#blind)（SMTP 卡住的 group）、[vmagent](../components/vmagent.md#blind)、[外部觀察者](../components/observer.md#blind)。查到這些範圍時，結論寫成「看不到」，不要寫成「正常」。

## 卡住時

| 情況 | 怎麼辦 | 連結 |
|---|---|---|
| 以為 `resolve_timeout` 決定自動 resolved | Prometheus、vmalert 一定帶 EndsAt，`resolve_timeout` 只用在沒有 EndsAt 的 alert[^ad-am-api-resolve-timeout] | [常見的坑](../architecture/alert-delivery.md#pitfalls) |
| `/-/healthy` 正常，通知卻沒到 | 這兩個端點寫死回 200[^am-healthy] | [存活探測看不出](../components/alertmanager.md#blind) |
| 只有 rule 檔，連不到 ruler | 先跑只需要檔案的工具，「規則在但沒資料」要等連得到才判斷 | [檢查 rule 檔](../tools/rule-review.md) |
| 用的是 Thanos Ruler 或 Grafana Alerting | 看它卡片的「會安靜壞掉的方式」 | [Thanos](../components/thanos.md#silent-failures)、[Grafana](../components/grafana_alerting.md#silent-failures) |

## 做完的檢核

- alert 停在時間線的哪一步？
- 四段裡是哪一段斷了，依據是哪個訊號？
- 這個問題下一次會被哪個告警先抓到？沒有的話，記成缺口了嗎？
- 修法連到了哪一個調整頁的步驟？

## 下一步

- 修 rule 或 interval：[調整 rule 與 scrape](change-rules.md)
- 補觀察者、route、副本設定：[調整架構](change-architecture.md)
- 把這次事故的四段結論留下來：[讓 rule 越來越好](improve.md)
