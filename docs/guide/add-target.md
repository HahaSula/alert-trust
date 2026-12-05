# 監控一個資料庫或主機

<div class="at-brief" markdown>

- **什麼時候看這頁**：手上多了一個 MySQL、PostgreSQL、Valkey 或其他資料庫（或一批主機）要納入監控。
- **要準備**：知道它是哪一種資料庫、哪個版本，以及會由哪一台 Prometheus 或 vmagent 去抓。
- **做完你會有**：第 1 級規則裝在對的那台 ruler 上、確認規則真的讀得到資料，以及一份「這個資料庫哪些事看不到」的清單。

</div>

## 路線

<div class="at-route" markdown>

1. [選卡](#step-1)
1. [接上 exporter](#step-2)
1. [確認量得到](#step-3)
1. [裝規則](#step-4)
1. [用錯時看得到什麼](#step-5)
1. [看不到什麼](#step-6)

</div>

第 1 到 4 步要照順序做；第 5、6 步是讀卡片，知道規則裝好以後還有哪些事要靠別的方式查。

## 第 1 步：選卡 {#step-1}
**做什麼**：找出這個資料庫對應的頁面、元件卡、plugin 與規則範本。

**怎麼做**：

| 資料庫 | 怎麼監控 | 元件卡 | exporter 或內建端點（[總表](../targets/models.md#matrix)） | plugin | 規則範本 |
|---|---|---|---|---|---|
| MySQL | [MySQL](../targets/mysql.md) | [mysql](../components/mysql.md) | mysqld_exporter | `alert-trust-mysql` | `rules/targets/mysql.yml` |
| MariaDB | [MariaDB](../targets/mariadb.md) | [mariadb](../components/mariadb.md) | mysqld_exporter | `alert-trust-mariadb` | `rules/targets/mariadb.yml` |
| PostgreSQL | [PostgreSQL](../targets/postgres.md) | [postgres_exporter](../components/postgres_exporter.md) | postgres_exporter | `alert-trust-postgresql` | `rules/targets/postgres.yml` |
| Valkey／Redis | [Valkey／Redis](../targets/valkey.md) | [redis_exporter](../components/redis_exporter.md) | redis_exporter | `alert-trust-valkey` | `rules/targets/valkey.yml` |
| MongoDB | [MongoDB](../targets/mongodb.md) | [mongodb_exporter](../components/mongodb_exporter.md) | Percona mongodb_exporter | `alert-trust-mongodb` | `rules/targets/mongodb.yml` |
| etcd | [etcd](../targets/etcd.md) | [etcd](../components/etcd.md) | 內建 `/metrics` | `alert-trust-etcd` | `rules/targets/etcd.yml` |
| TiDB | [TiDB](../targets/tidb.md) | [tidb](../components/tidb.md) | 各元件 status port 的 `/metrics` | `alert-trust-tidb` | `rules/targets/tidb.yml` |
| YugabyteDB | [YugabyteDB](../targets/yugabytedb.md) | [yugabytedb](../components/yugabytedb.md) | 內建 `/prometheus-metrics` | `alert-trust-yugabytedb` | `rules/targets/yugabytedb.yml` |
| ClickHouse | [ClickHouse](../targets/clickhouse.md) | [clickhouse](../components/clickhouse.md) | 內建 `/metrics`（預設關） | `alert-trust-clickhouse` | `rules/targets/clickhouse.yml` |
| 主機與容器 | —（看元件卡） | [host](../components/host.md) | 見元件卡開頭的驗證版本 | `alert-trust-host` | `rules/host/meta.yml` |

MySQL 與 MariaDB 共用 mysqld_exporter，但原始碼與行為不同，各有一張卡（[mysql 卡的架構段](../components/mysql.md#architecture)）。

**怎麼知道做對了**：能說出要讀的元件卡、要裝的 plugin 和要放的規則範本檔名。

**細節在哪**：[總覽](../targets/index.md)、[各模型的取捨](../targets/models.md#tradeoffs)。

## 第 2 步：接上 exporter {#step-2}
**做什麼**：照卡片設定 exporter 的帳號、旗標與查詢期限，先回答卡片的必問項。

**怎麼做**：

| 要確認的 | 為什麼 | 去哪裡看 |
|---|---|---|
| 帳號權限與旗標 | 權限不夠時有些數字偏低，collector 卻回報成功（例如 MySQL 沒有 PROCESS）[^ver-ex-readme-grants][^my-innodb-trx-query] | 卡片的 `#usage`，例如 [mysql](../components/mysql.md#usage-exporter-account-grants)、[postgres_exporter](../components/postgres_exporter.md#usage-exporter-pg-monitor) |
| exporter 的查詢期限比 `scrape_timeout` 短 | 期限比較長時 Prometheus 先放棄，`up` 變 0、這個 target 的 series 全部消失[^exp-mysql][^exp-pg] | [Exporter 的查詢期限](../contracts.md#exporter-deadline)、[mysql 的 timeout-offset](../components/mysql.md#usage-timeout-offset) |
| 卡片的必問項 | 有些設定預設不輸出某些 metric，讀它的規則回傳空；例如 etcd `--metrics` 預設 basic，不註冊 server 端 gRPC histogram[^etcd-grpc-histogram-extensive][^etcd-exp-raw] | 卡片的 `#usage`；工具怎麼處理還沒回答的必問項見[回答前、答不出來、延後時](../tools/rule-review.md#unanswered) |
| 用 `/probe` 一個 exporter 抓多個 target 時 | postgres_exporter 的 `/probe` 沒有逾時[^pg-probe] | [Exporter 架構的對照](../architecture/exporters.md) |

=== "自己讀"

    打開第 1 步那張卡的「2 正確使用」，逐項對你的設定。帶版本號的項目先對你的版本。

=== "CLI"

    ```bash
    python3 tools/review.py --rules rules/targets/mysql.yml --config prometheus.yml --out report
    ```

    `report/inventory.md` 的「元件的必問事實（卡片 must_ask）」列出這張卡要先回答的題目；還沒回答、卡片有預設值的，列在「假設：預設值」。

=== "Claude Code"

    ```text
    /alert-trust-mysql:mysql
    ```

    換成第 1 步表格裡的 plugin 名稱，例如 `/alert-trust-postgresql:postgresql`。沒裝對應 plugin 時，`rule-review` 只做通用的正確觀測檢查，並告訴你要裝哪個（[說明](../tools/rule-review.md)）。

**怎麼知道做對了**：必問項都有答案或寫明「不知道」；exporter 期限比 `scrape_timeout` 短。

**細節在哪**：[信任契約](../contracts.md#exporter-deadline)、[Exporter 架構](../architecture/exporters.md)。

## 第 3 步：確認量得到 {#step-3}
**做什麼**：確認卡片第 1 級的訊號真的有資料，規則讀的每個 metric 都有來源。

**怎麼做**：

| 要確認的 | 去哪裡看 |
|---|---|
| exporter 自己活著、連得到資料庫、collector 成功 | 卡片的 `#observe`，例如 [mysql 的 exporter 段](../components/mysql.md#observe-exporter) |
| 每個 metric 對得到 scrape job、沒有被 relabel 丟掉 | [規則審查](../tools/rule-review.md)的「第 2 步：metric 的來源不能用猜的」 |

=== "自己讀"

    在 ruler 上查卡片第 1 級每個訊號的 metric，確認有 series，而且 `job` 和規則裡寫的一樣。

=== "CLI"

    ```bash
    python3 tools/collect.py --out snapshot --prom prom-a=http://localhost:9090
    python3 tools/check_metric_sources.py --rules rules/targets/mysql.yml --config prometheus.yml --live snapshot/prom-a/metric_jobs.json --out report
    ```

    狀態是「job 對不上」「被 relabel 丟掉」「live 查不到」的規則永遠回傳空（[狀態說明](../tools/rule-review.md)）。

=== "Claude Code"

    ```text
    /alert-trust-core:rule-review
    ```

    rule 裡有資料庫的 metric 時，它依 `catalog/map.yaml` 交給對應的 `/alert-trust-<db>:<db>`。

**怎麼知道做對了**：第 1 級的訊號都有 series；工具報告裡這個資料庫的規則沒有「job 對不上」「被 relabel 丟掉」「live 查不到」。

**細節在哪**：[規則審查](../tools/rule-review.md)。

## 第 4 步：裝規則 {#step-4}
**做什麼**：把規則範本放到抓這個 exporter 的那台 ruler，並讓 `job` 名稱對得上。

**怎麼做**：

| 要做的 | 為什麼 | 依據 |
|---|---|---|
| `rules/targets/<db>.yml`、`rules/host/meta.yml` 放在抓 exporter 的那台 | 資料只在這台：誰抓 exporter，誰評估 | [每一台要裝哪些規則](../architecture/placement.md#which-rules) |
| 規則裡的 `job` 改成你環境裡實際的 job 名稱 | 名稱不符時規則照常載入、永遠回傳空，沒有錯誤；K8s 上 ServiceMonitor 的 job 通常是 service 名稱[^exp-prom-k8s] | [共同模型](../model.md)原則 8、[k8s-selectors](../components/prometheus.md#usage-k8s-selectors) |
| 把 `rules/prometheus/targets.yml` 裡的 `critical-job-a` 換成這個 job | exporter 停機時它自己的 `*_up` 整條消失，只看 `*_up` 的規則回傳空；`up` 只有抓 target 的那台有[^p-scrape-report] | [每一台要裝哪些規則](../architecture/placement.md#which-rules) |

**怎麼知道做對了**：規則在 ruler 的 `/api/v1/rules` 看得到，而且第 3 步的檢查重跑一次沒有新的「job 對不上」。

**細節在哪**：[規則放在哪一台](../architecture/placement.md)、[調整 rule 與 scrape](change-rules.md)。

## 第 5 步：用錯時看得到什麼 {#step-5}
**做什麼**：知道這個資料庫被用錯時，哪些訊號會先變。

**怎麼做**：讀卡片的「4 不正確使用時的觀測」與最後的寫得不好的查詢表，例如 [mysql 的 `#misuse`](../components/mysql.md#misuse)、[mysql 的 `#bad-query-table`](../components/mysql.md#bad-query-table)。卡片開頭的「會安靜壞掉的方式」列出 exporter 或資料庫壞了卻沒有告警的情況，例如 [mysql](../components/mysql.md#silent-failures)、[postgres_exporter](../components/postgres_exporter.md#silent-failures)。

**怎麼知道做對了**：對你最在意的一兩種故障（例如複寫中斷、連線打滿），能指出卡片上對應的訊號。

**細節在哪**：各卡的 `#misuse` 與 `#silent-failures`；從用法出發、依資源整理會怎麼壞的，見[資料庫使用](../usage/index.md)。

## 第 6 步：看不到什麼 {#step-6}
**做什麼**：記下規則裝好以後仍然看不到的事。

**怎麼做**：讀卡片的「5 目前無法觀測的痕跡」，例如 [mysql 的 `#blind`](../components/mysql.md#blind)；[總覽](../targets/index.md)的「目前無法監控的範圍」依資料庫整理。

**怎麼知道做對了**：清單上每一項，你知道是接受它，還是要用 exporter 以外的方式（資料庫內的歷史與診斷資料）去查（[各模型的取捨](../targets/models.md#tradeoffs)）。

**細節在哪**：各卡的 `#blind`。

## 卡住時

| 情況 | 去哪裡 |
|---|---|
| 你的資料庫版本和卡片驗證過的不同 | `targets/versions/` 底下的版本差異，例如 [MySQL](../targets/versions/mysql.md)、[PostgreSQL](../targets/versions/postgres.md) |
| 主機或容器的資源（CPU、記憶體、磁碟） | [主機與容器資源](../components/host.md) |
| 規則在但沒資料 | 第 3 步；還是查不到時看[從症狀找原因](debug.md#no-data) |
| 不知道 exporter 掛在哪個 job | 工具會把同一個 exporter 的 metric 合成一題來問（[規則審查](../tools/rule-review.md)） |

## 做完的檢核

- 規則範本放在抓這個 exporter 的那台 ruler 上嗎？
- 規則裡的 `job` 和實際的 job 名稱一樣嗎？
- exporter 的查詢期限比 `scrape_timeout` 短嗎？
- 卡片的必問項都回答了嗎？
- 卡片第 1 級的訊號都有 series 嗎？
- 「看不到什麼」的清單寫下來了嗎？

## 下一步

- 調整這些規則的視窗：[調整 rule 與 scrape](change-rules.md)
- 規則響了在查：[收到告警時](on-alert.md)、[從症狀找原因](debug.md)
- 讓規則越來越好：[讓 rule 越來越好](improve.md)
