---
hide:
  - navigation
  - toc
---

# alert-trust

**Rule 回報正常，不代表 alert 正確。**實驗中一條永遠成立的 alert 跑 25 分鐘都沒有 firing，而 `rule_evaluation_failures_total`、`iterations_missed_total` 都是 0，`up` 也是 1。[^exp-prom-silent]

alert-trust 檢查兩件事：監控鏈壞在哪一段時有沒有人知道，以及尖峰時 rule 還能不能信。照你要做的事選一張卡。

<div class="at-tasks" markdown>

- [了解我的監控架構](guide/understand.md)

    得到：一張你環境的監控架構表，標出哪一段壞掉時沒人知道。

    要準備：知道 ruler 是 Prometheus 還是 vmalert 就能開始。

- [調整架構](guide/change-architecture.md)

    得到：改動的先後順序、要一起改的設定、改完怎麼驗。

    要準備：現在的架構表（卡 1 的產出），或 `env/<name>.yaml`。

- [調整 rule 與 scrape](guide/change-rules.md)

    得到：新的 `scrape_interval`、`scrape_timeout`、視窗，以及上線前的驗證。

    要準備：幾個 scrape 耗時的查詢結果，或要改的 rule 檔。

- [排查問題](guide/debug.md)

    得到：從症狀到「該查哪一段、查什麼」的檢查表。

    要準備：出問題的 alert 名稱與大概的時間。

- [讓 rule 越來越好](guide/improve.md)

    得到：要留哪些紀錄，以及每次事故後、每次改動後回頭看的清單。

    要準備：沒有也能開始；有 Watchdog 與外部觀察者更好。

- 其他常見情況

    [收到告警時](guide/on-alert.md)｜[要監控新的資料庫或主機](guide/add-target.md)｜[要改通知路由](guide/change-routing.md)｜[升級版本前](guide/upgrade.md)｜[工具與 skill 怎麼選](guide/tools.md)

</div>

## 不確定從哪張開始

| 問自己 | 答不出來或答「是」 |
|---|---|
| 監控系統自己壞掉時，有人會知道嗎？ | 答不出來 → [了解我的監控架構](guide/understand.md) |
| 有 alert 該響沒響、或太晚響？ | 是 → [排查問題](guide/debug.md) |
| 要改 interval 或寫新 rule？ | 是 → [調整 rule 與 scrape](guide/change-rules.md) |

## 三種用法

| 用法 | 適合 | 怎麼開始 |
|---|---|---|
| 讀網站 | 想先懂機制，或手上只有幾個數字 | 從上面五張卡選一張 |
| CLI（`tools/*.py`） | 有 rule 檔、`prometheus.yml`、`alertmanager.yml`，要一份報告 | `python3 tools/review.py --rules …`，見[手上有什麼就從哪開始](tools/start.md) |
| Claude Code plugin | 要邊問邊改，讓它依序追問缺的資料 | 安裝 `alert-trust-core`，skill：`/alert-trust-core:rule-review`、`selfcheck`、`env-profile`、`prometheus`、`victoriametrics`、`alertmanager`、`policy-lint`；資料庫另裝 `alert-trust-<db>`。見[參與與擴充](contributing.md#plugins) |

## 查資料

- [監控元件卡](components/index.md)：Prometheus、vmalert、Alertmanager 等每個元件的分級訊號。
- [資料庫與主機](targets/index.md)：九個資料庫與主機怎麼監控、哪些看不到。
- [資料庫使用](usage/index.md)：從用法出發，每個資料庫依資源整理怎麼用、會怎麼壞、怎麼監控、出事當下怎麼診斷。
- [信任契約](contracts.md)：rule 的時間不等式，以及[計算器](tools/calculator.md)。
- [名詞：設定與 metric](reference/terms.md)：每個設定與 metric 的位置、預設值、觀察方式。

收到告警想知道它在保護什麼：告警的 `runbook_url` 會連到對應的訊號。每張卡用同一個五段框架，見[範圍與結構](map.md)。

## 證據與參考

每個結論都附參考，點註腳就能看到依據：原始碼連到**釘在版本與行號**的位置，實驗連到結果檔。標「未公開」的實驗，原始報告還含有特定環境的資訊，整理後會公開。

證據分四級：<span class="at-chip at-ev-tested">實測</span> 故障注入實驗量到、<span class="at-chip at-ev-code">讀碼</span> 由原始碼或官方文件確認、<span class="at-chip at-ev-upstream">上游</span> 來自上游官方規則、<span class="at-chip at-ev-inferred">推論</span> 尚未單獨驗證。

實驗都是小規模的單機 Docker，**驗證的是機制和訊號出現的順序**，門檻和時間不能直接套到大型環境。

## 和其他專案的關係

| 專案 | 做什麼 | alert-trust 怎麼用它 |
|---|---|---|
| Prometheus／Alertmanager mixin、VM 官方規則、kube-prometheus | 各元件本身健不健康 | 當第 2、3 級訊號的來源；每張卡標出它們沒涵蓋的第 1 級 |
| [awesome-prometheus-alerts](https://github.com/samber/awesome-prometheus-alerts) | 依元件收集的規則 | 參考與比對門檻 |
| [cloudflare/pint](https://github.com/cloudflare/pint) | 單條 rule 寫得對不對 | 「規則在但沒資料」與它的 `promql/series` 同概念；時間契約是 pint 沒有的部分 |

alert-trust 疊在這些專案之上：它們回答「元件健康嗎」「這條 rule 語法對嗎」，alert-trust 回答「整條鏈有沒有人在看」「尖峰時還能不能信」。
