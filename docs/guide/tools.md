# 工具與 skill：怎麼選、怎麼裝

全站路線頁的「CLI」「Claude Code」分頁都從這裡延伸：CLI 是 repo 裡的 Python 工具，Claude Code 是 repo 附的 plugin 與 skill。兩者讀同一份目錄（`catalog/`）；skill 會替你跑這些工具、逐輪問問題。

## 1 哪個任務用哪個 {#by-task}

| 任務 | CLI | skill | 要給什麼 | 產出 |
|---|---|---|---|---|
| [了解你的監控架構](understand.md) | `tools/review.py` | `/alert-trust-core:env-profile` | `prometheus.yml`、rule 檔、`alertmanager.yml` | `report/inventory.md`、`inventory.yaml`；skill 寫 `env/<name>.yaml` |
| [調整架構](change-architecture.md) | `tools/collect.py`、`tools/check_coverage.py` | `/alert-trust-core:selfcheck` | `env/<name>.yaml`；唯讀 URL 或 rule 檔 | `coverage.md`、`coverage.json` |
| [調整 rule 與 scrape](change-rules.md) | `tools/fit_contracts.py`、`tools/review.py` | `/alert-trust-core:rule-review`、`/alert-trust-core:prometheus`、`/alert-trust-core:victoriametrics` | scrape 耗時的數字，或 rule 檔與設定檔 | `contracts-fit.md`、`contracts-fit.json` |
| [從症狀找原因](debug.md) | `tools/review.py --notify-within`、`tools/collect.py`、`tools/check_metric_sources.py` | `/alert-trust-core:rule-review` | rule 檔、設定檔；連得到時加快照 | `summary.md`、`metric-sources.md` |
| [讓 rule 越來越好](improve.md) | `tools/review.py --merge` | `/alert-trust-core:rule-review`、`/alert-trust-core:policy-lint` | 上一輪的 `inventory.yaml`；policy-lint 要 `collect.py` 的快照 | 同一份報告的新版本 |
| [監控一個資料庫或主機](add-target.md) | `tools/review.py`、`tools/check_metric_sources.py` | `/alert-trust-<db>:<db>` | `rules/targets/<db>.yml`、`prometheus.yml` | `inventory.md`、`metric-sources.md` |
| [調整通知路由](change-routing.md) | `tools/review.py --alertmanager` | `/alert-trust-core:alertmanager` | `alertmanager.yml`、rule 檔 | `summary.md`、`inventory.md` |
| [升級版本前](upgrade.md) | `tools/review.py --promtool-version` | `/alert-trust-core:rule-review` | rule 檔、設定檔 | `summary.md` 的「假設」 |
| [收到告警時](on-alert.md) | — | — | 告警的 `runbook_url` | — |

Skill 名稱以 `catalog/map.yaml` 為準；資料庫的 plugin 名稱見[監控一個資料庫或主機的第 1 步](add-target.md#step-1)。

## 2 CLI {#cli}

| 項目 | 內容 |
|---|---|
| 需要什麼 | Python 3 與 PyYAML（`pip install pyyaml`，見 repo 的 README） |
| 一鍵入口 | `python3 tools/review.py --rules <rule 檔...> [--config prometheus.yml] [--alertmanager alertmanager.yml] --out report`：盤點 → metric 來源 → lint → 時間契約；給 `--env` 時加跑覆蓋檢查 |
| 單獨跑某一步 | 加 `--inventory report/inventory.yaml` 共用同一份盤點（[規則審查](../tools/rule-review.md)） |
| 沒有檔案、只有數字 | `tools/fit_contracts.py --baseline`（[從哪裡開始](../tools/start.md)） |

`--out report` 底下的檔案：

| 檔案 | 內容 |
|---|---|
| `summary.md` | 先看這份：會不會通知到人、建議先處理的 3 件事、假設、接下來想問的題目（最多 3 題） |
| `inventory.md`、`inventory.yaml` | 工具從檔案理解的環境：監控體系、scrape job、rule 擺放、Alertmanager、必問事實 |
| `metric-sources.md`、`metric-sources.json` | 每個 metric 對到哪個 scrape job |
| `lint.md` | 規則的 lint 結果 |
| `contracts-fit.md`、`contracts-fit.json` | 每條 rule 的時間契約 |
| `coverage.json` | 給 `--env` 時的覆蓋檢查 |
| `proposal-check.json` | 提案檔檢查：佔位值、沒有 promtool 測試的新 rule；給 `--original` 時比對原本的檔案 |

回答問題有兩種寫法：直接改 `report/inventory.yaml` 再加 `--merge report/inventory.yaml` 重跑，改過的值會保留；或寫 answers 檔，用 `--answers` 帶入。答「不知道」寫 `unknown`，之後不再問，摘要的「假設」寫出改用的假設（[回答會寫回去](../tools/rule-review.md#answers)、[回答前、答不出來、延後時](../tools/rule-review.md#unanswered)）。

## 3 Claude Code plugin {#plugin}

安裝（和 repo 的 README 相同）：

```text
/plugin marketplace add HahaSula/alert-trust
/plugin install alert-trust-core@alert-trust
/plugin install alert-trust-mysql@alert-trust      # 依你的環境換成 mariadb、postgresql、valkey、mongodb、etcd、tidb、yugabytedb、clickhouse、host
/alert-trust-core:selfcheck
```

plugin 與目錄的對應、skill 的分派方式見[參與與擴充](../contributing.md#plugins)。下表由 `catalog/map.yaml` 產生：

<!-- map: plugins -->

Skill 怎麼問：

| 規則 | 依據 |
|---|---|
| 能偵測、能從檔案判斷的不問；每輪最多 3 題 | `plugins/core/skills/env-profile/SKILL.md`、`rule-review/SKILL.md` |
| 題目由工具依「答案可能推翻幾個結論 × 答錯的代價」排序 | [AGENTS.md](https://github.com/HahaSula/alert-trust/blob/main/AGENTS.md) |
| 答不出來記「未知」或 `unknown`，不再問，改用寫明的假設 | [回答前、答不出來、延後時](../tools/rule-review.md#unanswered) |
| 第一次回覆就有建議：先給只看檔案就說得出的結論，再問 | [從哪裡開始](../tools/start.md) |

沒裝對應的資料庫 plugin 時，上層 skill 只做通用的正確觀測檢查，並提示要裝哪個（[參與與擴充](../contributing.md#plugins)）。

## 4 你的資料放哪 {#data}

| 路徑 | 內容 | 在 `.gitignore` 嗎 |
|---|---|---|
| `env/<name>.yaml` | 環境描述（範例檔除外） | 是（`/env/*.yaml`） |
| `reports/` | `selfcheck` 的覆蓋矩陣、policy-lint 的結果 | 是 |
| `selfcheck-data/` | `selfcheck` 用 `collect.py` 存的快照 | 是 |
| `report/`（範例指令的 `--out report`） | 工具的報告 | 是 |
| `snapshot/`（範例指令的 `--out snapshot`） | `collect.py` 的快照 | 是 |
| `proposed/` | 改過、還沒上線的 rule 與設定檔 | 是 |
| 其他 `--out` 目錄 | 你自己取的名稱 | **否**；放在 repo 外，或用上面幾個名稱 |

env 檔、快照、報告可能含內部主機名、label、拓撲與設定，留在本機，不要 commit 到公開 repo（`plugins/core/skills/selfcheck/SKILL.md`）。檢查流程每個階段產生什麼，見[共同模型的檢查流程](../model.md#flow)。
