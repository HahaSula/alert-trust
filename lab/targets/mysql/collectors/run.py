"""mysqld_exporter v0.21.0：每個 collector 單獨抓要多久、隨表／連線／帳號的數量怎麼變、連線池怎麼疊、期限、collect[]。

用法：python3 run.py [--out results-2] all   （全部，依序 up → r0 r1 r2 r3 r4 r5 r5d r6 r7 r9 r10 → down → r8 → down）
      python3 run.py [--out DIR] up | r0 | r1 | r2 | r3 | r4 | r5 | r5d | r6 | r7 | r9 | r10 | down   （MariaDB 那一組，要先 up）
      python3 run.py [--out DIR] r8   （先把 MariaDB 那一組 down -v，再起 MySQL 8.4.7，跑 R0 與 R1，最後 down -v）
每一輪寫 <DIR>/<輪次>.jsonl（DIR 預設 results-2；重跑會覆蓋那一輪）；一次 scrape 一行。只用標準函式庫，外加 docker 與 curl。
results/ 是第一輪，用的是這個檔案較早的版本（差別見 README）；這個版本只用來產生第二輪（results-2/）。
這台機器的牆上時鐘會跳：所有經過時間用 time.monotonic()、curl 的 time_total 或 exporter 自己回報的 duration。

第一輪的假設（量之前寫下，之後不改寫；寫錯的保留原文、另外加一條）：
H0  r0-mariadb：MariaDB 11.4 上 38 個全部抓（不帶 collect[]）HTTP 200、mysql_up 1；
    info_schema.innodb_tablespaces 與 perf_schema.replication_applier_status_by_worker 單獨抓 5 次的 collector_success 都是 0，
    exporter log 的錯誤是欄位不存在（Unknown column）。
H1  r1-duration-tables：「隨表的數量增加」定義為單獨抓 5 次的 duration 中位數 T=2000 ≥ T=50 的 3 倍，而且多出 20ms 以上。
    MariaDB 11.4 上符合的正好是 info_schema.tables、info_schema.schema_size、auto_increment.columns 三個；其他 35 個都不符合。
H2  r1-samples-tables：MariaDB 11.4 上單獨抓的 sample 數 T=2000 比 T=50 多的，是 info_schema.tables、auto_increment.columns、
    perf_schema.tableiowaits、perf_schema.indexiowaits、perf_schema.tablelocks、perf_schema.file_instances、info_schema.tablestats，
    以及 perf_schema.eventsstatements（但它最多 250 個 digest，所以 T=500 到 T=2000 不再增加）；其他 collector 的 sample 數三級都一樣。
H3  r8-mysql：MySQL 8.4.7 上 info_schema.tables、info_schema.schema_size、auto_increment.columns 三個也符合 H1 的增加定義，
    而且三個在 T=2000 的中位數都比 MariaDB 11.4 的 T=2000 中位數小。
H4  r2-connections：「隨連線數增加」定義為約 200 條連線時的中位數 ≥ 同一輪開連線前的 2 倍，而且多出 5ms 以上。
    符合的正好是 info_schema.processlist 與 sys.user_summary 兩個。
H5  r3-accounts：建 500 個帳號後，sample 數增加的只有 mysql.user（至少多 2000 個）；沒有任何 collector 的 duration
    符合「中位數 ≥ 建帳號前 2 倍且多 5ms 以上」。
H6  r4-wait-included：collector_duration_seconds 包含等連線的時間。連線池 1 條、heartbeat 慢 3 秒時，10 次裡至少 5 次，
    其他五個 collector 至少一個的 duration ≥ 2.5 秒；heartbeat 不慢（SLEEP 0）時，10 次的其他五個都 < 0.5 秒。
H7  r4-pool2：連線池 2 條與 4 條時，heartbeat 慢 3 秒的 10 次裡，其他五個的 duration 都 < 0.5 秒；
    三種連線池、兩種 SLEEP 下，curl 的 time_total 減去最慢的那個 collector 的 duration 都在 0～0.3 秒之間；connection 那一筆都 < 0.1 秒。
H8  r5a-deadline：heartbeat 慢 8 秒、帶標頭 3（offset 預設 0.25，期限 2.75 秒）時，5 次都在 2.7～3.5 秒內回來、HTTP 200、有 mysql_up 1；
    heartbeat 的 collector_success 0，其他五個 1 且它們的 metric 都在；exporter 回應之後資料庫的 processlist 裡那條查詢還在跑，
    要到請求開始後約 8 秒才消失。
H9  r5bc-no-deadline：不帶標頭時 5 次都要 ≥ 7.9 秒才回來、heartbeat 的 collector_success 1；--timeout-offset 3 配標頭 3 時同樣 ≥ 7.9 秒，
    exporter log 有一行說 timeout offset 太大的錯誤。
H10 r6-collect：collect[] 只能縮小：(a) ex-all 帶 global_status 只有 collect.global_status；(b) ex-all 帶不存在的名稱時 collector label 的集合
    與不帶參數相同；(c) ex-default 帶啟動時沒開的 info_schema.innodb_trx 時與 ex-default 不帶參數相同（預設的 6 個）；
    (d) ex-default 帶 global_status 與 info_schema.innodb_trx 時只有 collect.global_status。
H11 r7-concurrency：heartbeat 慢 5 秒、同時送兩個請求時，資料庫看到 exporter 帳號的連線數最大值是兩個請求各自連線池的總和：
    ex-all 是 4、ex-pool4 是 8（5 次都是）。
H9b（看過 R5 的資料後才加，H9 原文不改）r5bc-waits-for-query：不帶標頭、或 --timeout-offset 3 配標頭 3 時，exporter 等慢的查詢自己結束才回應：
    10 次的 heartbeat collector_success 都是 1，而且 monotonic 經過時間減去 heartbeat 的 duration 都 < 0.1 秒。
    （H9 用「≥ 7.9 秒」當門檻，但有幾次 SLEEP(8) 本身就比 8 秒早結束，見結果檔的時鐘一節。）
H12 r1-opened-tables：MariaDB 11.4、T=2000 時，info_schema.tables、info_schema.schema_size、auto_increment.columns 單獨抓一次，
    Opened_tables 或 Opened_table_definitions 的差值（扣掉只讀計數本身的對照）至少 1000；T=50 時不到 100；
    perf_schema.* 的 collector 在 T=2000 時兩個差值都不到 10。

第二輪的假設（id 與 claim 逐字照任務的清單，跑之前寫定，之後不改；「中位數」是單獨抓 5 次的 collector duration 中位數，「經過時間」是 monotonic）：
  a1-up-with-failed-collectors：38 個 collector 全開、不帶 collect[] 抓 5 次：每次都是 HTTP 200、mysql_up 1，collector_success 是 0 的正好是 engine_tokudb_status、info_schema.rocksdb_perf_context、perf_schema.replication_applier_status_by_worker、perf_schema.replication_group_member_stats、perf_schema.replication_group_members、slave_hosts 這 6 個
  a2-applier-by-worker-fails：perf_schema.replication_applier_status_by_worker 單獨抓 5 次的 collector_success 都是 0，exporter log 的錯誤含 Unknown column 'WORKER_ID'
  a3-innodb-tablespaces-ok：info_schema.innodb_tablespaces 單獨抓 5 次的 collector_success 都是 1，sample 數大於 0
  a4-slave-hosts-needs-grant：slave_hosts 單獨抓 5 次的 collector_success 都是 0、錯誤是 1227 且訊息含 REPLICATION MASTER ADMIN；給 exporter 帳號 REPLICATION MASTER ADMIN 之後單獨抓 5 次都是 1
  a5-success-without-data：info_schema.query_response_time 與 info_schema.replica_host 單獨抓 5 次的 collector_success 都是 1，sample 數都是 0
  b1-info-schema-three-grow：info_schema.tables、info_schema.schema_size、auto_increment.columns 三個的中位數，T=2000 都至少是 T=50 的 3 倍，而且多出 20ms 以上
  b2-per-table-five-grow：perf_schema.tableiowaits、perf_schema.indexiowaits、perf_schema.tablelocks、perf_schema.file_instances、info_schema.innodb_tablespaces 五個的中位數，T=2000 都至少是 T=50 的 3 倍，而且多出 10ms 以上
  b3-status-like-flat：global_status、global_variables、slave_status、binlog_size、info_schema.processlist、info_schema.innodb_metrics、info_schema.innodb_trx、engine_innodb_status 八個的中位數，T=2000 比 T=50 多不到 10ms
  b4-auto-increment-largest：T=2000 時 38 個 collector 裡中位數最大的是 auto_increment.columns，至少 300ms
  b5-all-together-time：38 個全部一起抓 5 次的經過時間中位數，T=2000 至少是 T=50 的 5 倍，而且至少 1.0 秒
  b6-samples-per-table：單獨抓的 sample 數，T=2000 減 T=50 的差正好是：info_schema.tables 9750、info_schema.innodb_tablespaces 5850、auto_increment.columns 3900、perf_schema.tableiowaits 15600、perf_schema.indexiowaits 23400、perf_schema.tablelocks 39000（每多一張表各多 5、3、2、8、12、20 個）
  b6f-file-instances-samples：perf_schema.file_instances 單獨抓的 sample 數，T=2000 比 T=50 至少多 15000
  b7-all-together-samples：38 個全部一起抓的 sample 數，T=50 時 5 次都少於 10000，T=2000 時 5 次都多於 100000
  b8-first-scrape-opens-tables：T=2000（table_open_cache 2000）時，info_schema.schema_size 與 auto_increment.columns 單獨抓的第 1 次，Opened_tables 的差值都至少 1000；T=500 時都少於 100
  b9-overflows-every-scrape：T=2000（table_open_cache 2000）時，info_schema.schema_size 單獨抓的 5 次裡至少 4 次，Table_open_cache_overflows 的差值至少 1000
  b9t-tables-reopens-too：T=2000（table_open_cache 2000）時，info_schema.tables 單獨抓的 5 次裡至少 3 次，Opened_tables 的差值至少 1000
  b10-bigger-cache-no-overflow：把 table_open_cache 與 table_definition_cache 都調到 4000 並暖身之後（R1c），info_schema.schema_size 單獨抓的 5 次，Table_open_cache_overflows 的差值都少於 50
  b11-statements-sum-grows：perf_schema.eventsstatementssum 的中位數，T=2000（跑過 2000 種不同的語句）至少是 T=50 的 3 倍
  b12-eventsstatements-capped：perf_schema.eventsstatements 單獨抓的 sample 數，T=500 與 T=2000 相同，而且大於 0
  c1-global-status-flat-at-200：約 200 條閒著的連線時（Threads_connected 至少 200），global_status 的中位數比開連線前多不到 5ms
  c2-processlist-doubles：約 200 條連線時，info_schema.processlist 的中位數至少是開連線前的 2 倍
  c3-user-summary-grows：約 200 條連線時，sys.user_summary 的中位數至少是開連線前的 1.5 倍
  d1-mysql-user-samples：建 500 個帳號後，mysql.user 單獨抓的 sample 數正好多 2000
  d2-mysql-user-duration：建 500 個帳號後，mysql.user 的中位數至少是建帳號前的 3 倍
  e1-pool1-duration-includes-wait：連線池 1 條、heartbeat 慢 3 秒時，10 次裡至少 5 次，其他五個 collector 至少有一個的 duration 不小於 2.5 秒；heartbeat 不慢時 10 次的其他五個都小於 0.5 秒
  e2-pool2-one-slow-no-wait：連線池 2 條與 4 條、heartbeat 慢 3 秒時，各 10 次的其他五個 collector 的 duration 都小於 0.5 秒
  e3-pool2-two-slow-wait：連線池 2 條、heartbeat 慢 3 秒再加上 auto_increment.columns（T=2000）時，10 次裡至少 5 次，其餘四個 collector 至少有一個的 duration 不小於 0.3 秒
  e4-pool4-two-slow-no-wait：同樣的六個 collector 在連線池 4 條時，10 次的其餘四個 collector 的 duration 都小於 0.3 秒
  e5-connection-duration-small：R4 與 R4t 的每一次抓取，collector 是 connection 的那一筆 duration 都小於 0.1 秒
  f1-deadline-response：heartbeat 慢 8 秒（SLEEP）、標頭 3 時，5 次的經過時間都在 2.6 到 3.2 秒之間，都是 HTTP 200、mysql_up 1，heartbeat 的 collector_success 是 0，其他五個是 1
  f2-deadline-others-present：同一組 5 次回應裡，其他五個 collector 各自的 metric 都在
  f3-deadline-log：同一組 5 次，exporter log 有 scraper=heartbeat 且錯誤是 context deadline exceeded 的行
  f4-sleep-query-still-running：同一組 5 次，exporter 回應之後第一次讀 processlist 時，那條 SLEEP 的查詢都還在
  f5-sleep-query-gone-before-8s：同一組 5 次，那條 SLEEP 的查詢第一次讀不到的時間都在請求開始後 4.0 到 6.5 秒之間
  f6-compute-query-runs-to-end：慢的查詢改成純計算（直接跑的中位數 D 至少 6 秒）、標頭 3 時（R5d），5 次回應的經過時間都小於 3.2 秒，而那條查詢最後一次還在 processlist 的時間都不早於請求開始後 0.8×D 秒
  f7-no-header-waits：不帶標頭時，5 次的 heartbeat collector_success 都是 1，經過時間都至少 6 秒，而且經過時間減 heartbeat 的 duration 都小於 0.1 秒
  f8-offset-ge-header-waits：--timeout-offset 3 配標頭 3 時，5 次的 heartbeat collector_success 都是 1，經過時間都至少 6 秒，exporter log 有含 timeout offset 的錯誤行
  f9-lock-wait-two-seconds：另一條連線鎖住 heartbeat 讀的表時（R9），heartbeat 單獨抓 5 次的 collector_success 都是 0，duration 都在 1.5 到 3.5 秒之間，exporter log 的錯誤含 Lock wait timeout exceeded
  f10-lock-wait-set-by-exporter：general_log 裡 exporter 的連線送了一條把 lock_wait_timeout 設成 2 的語句
  g1-collect-narrows：38 個全開的 exporter 帶 collect[]=global_status 時，5 次的 collector_success 都只有 collect.global_status 一個
  g2-unknown-name-runs-all：38 個全開的 exporter 帶 collect[]=no_such_collector 時，5 次的 collector_success 都是 38 個 collector，和不帶參數相同
  g3-disabled-name-runs-default：只開預設 6 個的 exporter 帶 collect[]=info_schema.innodb_trx 時，5 次的 collector_success 都是預設的 6 個，和不帶參數相同
  g4-mixed-keeps-enabled-only：只開預設 6 個的 exporter 帶 collect[]=global_status 與 collect[]=info_schema.innodb_trx 時，5 次都只有 collect.global_status 一個
  g5-known-plus-unknown：38 個全開的 exporter 帶 collect[]=global_status 與 collect[]=no_such_collector 時，5 次都只有 collect.global_status 一個
  h1-two-requests-four-connections：連線池 2 條、heartbeat 慢 5 秒、同時兩個請求時，5 次量到的 exporter 帳號連線數最大值都是 4
  h2-limit3-single-ok：exporter 帳號 MAX_USER_CONNECTIONS 3、連線池 2 條、一次只有一個請求時，5 次的六個 collector 都是 collector_success 1
  h3-limit3-two-requests-fail：MAX_USER_CONNECTIONS 3、連線池 2 條、同時兩個請求時，5 次的每一次，兩個回應合起來至少有一個 collector 的 collector_success 是 0
  h4-limit3-two-requests-still-200：同一組 5 次，兩個回應都是 HTTP 200
  h5-limit3-log：同一組，exporter log 有含 max_user_connections 的錯誤行
  h6-limit3-three-requests-fail：MAX_USER_CONNECTIONS 3、連線池 2 條、同時三個請求時，5 次的每一次，三個回應合起來至少有一個 collector 的 collector_success 是 0 或有一個回應的 mysql_up 是 0
  h7-limit3-pool1-two-ok：MAX_USER_CONNECTIONS 3、連線池 1 條、同時兩個請求時，5 次的兩個回應裡六個 collector 都是 collector_success 1
  i1-mysql-up-with-failed-collectors：MySQL 8.4.7 上 38 個全開、不帶 collect[] 抓 5 次：每次都是 HTTP 200、mysql_up 1，collector_success 是 0 的正好是 engine_tokudb_status、info_schema.rocksdb_perf_context、slave_hosts 這 3 個
  i2-mysql-two-grow：MySQL 8.4.7 上 info_schema.tables 與 auto_increment.columns 的中位數，T=2000 都至少是 T=50 的 3 倍，而且多出 20ms 以上
  i3-mysql-auto-increment-slower：T=2000 時 auto_increment.columns 的中位數，MySQL 8.4.7 比同一輪的 MariaDB 11.4 大
  i4-mysql-schema-size-small：MySQL 8.4.7 上 T=2000 時 info_schema.schema_size 的中位數小於 50ms
  i5-mysql-no-table-opens：MySQL 8.4.7 上 T=2000 時，info_schema.tables、info_schema.schema_size、auto_increment.columns 單獨抓的第 1 次，Opened_tables 的差值都少於 100
"""
import json, os, re, subprocess, sys, tempfile, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
OUTDIR = "results-2"
if "--out" in sys.argv:
    _k = sys.argv.index("--out")
    OUTDIR = sys.argv[_k + 1]
    del sys.argv[_k:_k + 2]
assert OUTDIR != "results", "results/ 是第一輪，不要覆蓋"
RES = os.path.join(HERE, OUTDIR)
COMPOSE = os.path.join(HERE, "compose.yml")
PROJECT = "at-mycollectors"
HDR = "X-Prometheus-Scrape-Timeout-Seconds"
REPS = 5

COLLECTORS = [
    "global_status", "global_variables", "slave_status", "info_schema.processlist", "mysql.user",
    "info_schema.tables", "info_schema.schema_size", "info_schema.innodb_tablespaces", "info_schema.innodb_metrics",
    "info_schema.innodb_trx", "auto_increment.columns", "binlog_size", "perf_schema.tableiowaits",
    "perf_schema.indexiowaits", "perf_schema.tablelocks", "perf_schema.eventsstatements",
    "perf_schema.eventsstatementssum", "perf_schema.eventswaits", "perf_schema.file_events",
    "perf_schema.file_instances", "perf_schema.memory_events", "perf_schema.replication_group_members",
    "perf_schema.replication_group_member_stats", "perf_schema.replication_applier_status_by_worker",
    "sys.user_summary", "info_schema.userstats", "info_schema.clientstats", "info_schema.tablestats",
    "info_schema.schemastats", "info_schema.innodb_cmp", "info_schema.innodb_cmpmem",
    "info_schema.query_response_time", "engine_tokudb_status", "engine_innodb_status", "heartbeat",
    "slave_hosts", "info_schema.replica_host", "info_schema.rocksdb_perf_context",
]
SIX = ["heartbeat", "global_status", "global_variables", "info_schema.innodb_metrics",
       "info_schema.innodb_trx", "info_schema.processlist"]
COUNTERS = ["Opened_tables", "Opened_table_definitions", "Open_tables", "Table_open_cache_misses",
            "Table_open_cache_overflows", "Handler_read_rnd_next", "Created_tmp_tables", "Created_tmp_disk_tables"]
EXCLUDE = ("mysql_exporter_", "mysql_up", "go_", "process_", "promhttp_", "mysqld_exporter_")
PORTS = {"ex-all": 22701, "ex-pool1": 22702, "ex-pool4": 22703, "ex-default": 22704, "ex-offset": 22704, "ex-my": 22701}
POOL = {"ex-all": 2, "ex-pool1": 1, "ex-pool4": 4, "ex-default": 2, "ex-offset": 2, "ex-my": 2}
TABLE_LEVELS = [50, 500, 2000]
SCHEMAS = 4

# 目前連的是哪一台：MariaDB（mdb、mariadb 用戶端）或 MySQL（my、mysql 用戶端）
DB = {"svc": "mdb", "client": "mariadb", "ex": "ex-all"}
STATE = {"T": 0, "conns": None, "users": 0, "sleep": 0}


# ---------- docker ----------

def dc(*args, check=True):
    cmd = ["docker", "compose", "-p", PROJECT, "-f", COMPOSE, *args]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)}\n{r.stderr}")
    return r.stdout


def cname(svc):
    return f"{PROJECT}-{svc}-1"


def down():
    subprocess.run(["docker", "compose", "-p", PROJECT, "-f", COMPOSE, "--profile", "mariadb", "--profile", "offset",
                    "--profile", "mysql", "down", "-v", "--remove-orphans"], capture_output=True, text=True)


def sql(q, user="root", pw="rootpass", tcp=False, check=True, stdin=None):
    """在資料庫容器裡用映像內的用戶端跑 SQL（不經過 exporter）；回傳 tab 分隔的列。"""
    cmd = ["docker", "exec", "-i", cname(DB["svc"]), DB["client"], f"-u{user}", f"-p{pw}", "-N", "-B"]
    if tcp:
        cmd += ["-h127.0.0.1", "--protocol=TCP"]
    if q is not None:
        cmd += ["-e", q]
    r = subprocess.run(cmd, capture_output=True, text=True, input=stdin)
    if check and r.returncode != 0:
        raise RuntimeError(f"SQL 失敗：{(q or '<stdin>')[:200]}\n{r.stderr}")
    return [l.split("\t") for l in r.stdout.splitlines() if l.strip()]


def status(names):
    rows = sql("SHOW GLOBAL STATUS WHERE Variable_name IN (%s)" % ",".join(f"'{n}'" for n in names))
    d = {k: int(v) for k, v in rows}
    return {n: d.get(n) for n in names}


def variables(names):
    rows = sql("SHOW GLOBAL VARIABLES WHERE Variable_name IN (%s)" % ",".join(f"'{n}'" for n in names))
    return dict(rows)


def set_sleep(secs):
    sql(f"UPDATE heartbeat.ctl SET secs={secs}, mode='sleep' WHERE id=1")
    STATE["sleep"] = secs
    STATE.pop("bench", None)


def set_bench(n):
    """heartbeat 的 view 改用 BENCHMARK(n, MD5(n))：純計算，不睡。"""
    sql(f"UPDATE heartbeat.ctl SET n={n}, mode='bench' WHERE id=1")
    STATE["sleep"] = 0
    STATE["bench"] = n


def exporter_conns():
    return int(sql("SELECT COUNT(*) FROM information_schema.processlist WHERE user='exporter'")[0][0])


def threads_connected():
    return status(["Threads_connected"])["Threads_connected"]


def log_lines(svc):
    r = subprocess.run(["docker", "logs", cname(svc)], capture_output=True, text=True)
    return (r.stdout + r.stderr).splitlines()


# ---------- scrape ----------

def parse(text):
    succ, dur, up, samples, fams, build = {}, {}, None, 0, set(), None
    for l in text.splitlines():
        if not l or l.startswith("#"):
            continue
        name = re.split(r"[{ ]", l, 1)[0]
        m = re.match(r'mysql_exporter_collector_(success|duration_seconds)\{collector="([^"]+)"\} (\S+)', l)
        if m:
            (succ if m.group(1) == "success" else dur)[m.group(2)] = float(m.group(3))
        elif name == "mysql_up":
            up = float(l.rsplit(" ", 1)[1])
        elif name == "mysqld_exporter_build_info":
            build = l
        if not name.startswith(EXCLUDE):
            samples += 1
            fams.add(name)
    return succ, dur, up, samples, fams, build


def scrape(ex, collect=None, timeout_hdr=10, keep_fams=False):
    port = PORTS[ex]
    q = "&".join(f"collect[]={c}" for c in (collect or []))
    url = f"http://127.0.0.1:{port}/metrics" + (f"?{q}" if q else "")
    fd, path = tempfile.mkstemp()
    os.close(fd)
    cmd = ["curl", "-s", "-m", "60", "-o", path, "-w", "%{http_code} %{time_total}"]
    if timeout_hdr is not None:
        cmd += ["-H", f"{HDR}: {timeout_hdr}"]
    t0 = time.monotonic()
    r = subprocess.run(cmd + [url], capture_output=True, text=True)
    t1 = time.monotonic()
    code, ttot = (r.stdout.split() + ["0", "0"])[:2]
    with open(path, errors="replace") as f:
        text = f.read()
    os.unlink(path)
    succ, dur, up, samples, fams, build = parse(text)
    rec = {"exporter": ex, "pool": POOL[ex], "collect": collect or [], "header": timeout_hdr, "http": int(code),
           "time_total": float(ttot), "mono_start": round(t0, 4), "mono_end": round(t1, 4),
           "mono_elapsed": round(t1 - t0, 4), "mysql_up": up, "success": succ, "duration": dur, "samples": samples,
           "cond": dict(STATE)}
    if keep_fams:
        rec["families"] = sorted(fams)
    rec["_build"] = build
    return rec


class Out:
    def __init__(self, name):
        os.makedirs(RES, exist_ok=True)
        self.f = open(os.path.join(RES, f"{name}.jsonl"), "w")
        self.name = name
        self.m0 = time.monotonic()
        self.lock = threading.Lock()

    def put(self, kind, **kw):
        kw.pop("_build", None)
        rec = {"round": self.name, "kind": kind, "mono": round(time.monotonic(), 4), **kw}
        with self.lock:
            self.f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self.f.flush()
        return rec

    def scrape(self, phase, ex, collect=None, timeout_hdr=10, keep_fams=False, **extra):
        r = scrape(ex, collect, timeout_hdr, keep_fams)
        r.pop("_build", None)
        return self.put("scrape", phase=phase, **r, **extra)

    def close(self):
        self.put("end", elapsed=round(time.monotonic() - self.m0, 2))
        self.f.close()
        print(f"== {self.name}：{time.monotonic() - self.m0:.1f} 秒（monotonic）", flush=True)


def errors_since(svc, n0, collector):
    """exporter log 第 n0 行以後，這個 collector 的錯誤（去掉 time=，去重）。"""
    lines = log_lines(svc)
    out = []
    for l in lines[n0:]:
        if "level=ERROR" in l and (f"scraper={collector} " in l or l.endswith(f"scraper={collector}")):
            s = re.sub(r"^time=\S+ ", "", l)
            if s not in out:
                out.append(s)
    return out, len(lines)


def solo_counters(out, phase, ex, collectors=None, every=True):
    """每個 collector 單獨抓 REPS 次；every=True 時每一次前後都讀計數（先讀 before，scrape，再讀 after）。"""
    n = len(log_lines(ex))
    for c in (collectors or COLLECTORS):
        for i in range(REPS):
            if every or i == 0:
                before = status(COUNTERS)
                r = scrape(ex, [c])
                after = status(COUNTERS)
                r.pop("_build", None)
                out.put("scrape", phase=phase, rep=i + 1, **r, counters_before=before, counters_after=after,
                        counters_delta={k: (after[k] - before[k]) if after[k] is not None and before[k] is not None
                                        else None for k in COUNTERS})
            else:
                out.scrape(phase, ex, [c], rep=i + 1)
        errs, n = errors_since(ex, n, c)
        out.put("log", phase=phase, exporter=ex, collector=c, errors=errs)


def solo(out, phase, ex):
    n = len(log_lines(ex))
    for c in COLLECTORS:
        for i in range(REPS):
            out.scrape(phase, ex, [c], rep=i + 1)
        errs, n = errors_since(ex, n, c)
        out.put("log", phase=phase, exporter=ex, collector=c, errors=errs)


def control_counters(out, phase, k=3):
    """只讀計數本身的影響：連讀兩次、記差值（k 次）。"""
    for i in range(k):
        a = status(COUNTERS)
        b = status(COUNTERS)
        out.put("control", phase=phase, rep=i + 1, cond=dict(STATE),
                counters_delta={n: (b[n] - a[n]) if a[n] is not None and b[n] is not None else None for n in COUNTERS})


# ---------- 起停 ----------

def wait_ready(timeout=240):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        try:
            rows = sql("SELECT server_id FROM heartbeat.heartbeat", user="exporter", pw="exporterpass", tcp=True)
            if rows:
                return time.monotonic() - t0
        except RuntimeError:
            pass
        time.sleep(2)
    raise RuntimeError("資料庫沒有在時限內就緒")


def wait_http(port, timeout=60):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        r = subprocess.run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", f"http://127.0.0.1:{port}/"],
                           capture_output=True, text=True)
        if r.stdout == "200":
            return
        time.sleep(0.5)
    raise RuntimeError(f"exporter {port} 沒有就緒")


def up_mariadb():
    down()
    dc("--profile", "mariadb", "up", "-d")
    w = wait_ready()
    for ex in ("ex-all", "ex-pool1", "ex-pool4", "ex-default"):
        wait_http(PORTS[ex])
    print(f"MariaDB 就緒：{w:.1f} 秒", flush=True)


def env(out):
    ver = sql("SELECT VERSION()")[0][0]
    v = variables(["table_open_cache", "table_definition_cache", "performance_schema_digests_size",
                   "performance_schema_max_table_instances", "performance_schema", "userstat", "max_connections",
                   "innodb_open_files", "open_files_limit", "general_log"])
    builds = {}
    exs = ["ex-my"] if DB["svc"] == "my" else ["ex-all", "ex-pool1", "ex-pool4", "ex-default"]
    for ex in exs:
        builds[ex] = scrape(ex, ["global_status"])["_build"]
    out.put("env", version=ver, variables=v, build_info=builds)


# ---------- 輪次 ----------

def r0(name="r0"):
    out = Out(name)
    set_sleep(0)
    env(out)
    out.put("cond", cond=dict(STATE))
    n = len(log_lines(DB["ex"]))
    for i in range(REPS):
        out.scrape("all", DB["ex"], None, rep=i + 1)
    out.put("log", phase="all", exporter=DB["ex"], collector="*",
            errors=[re.sub(r"^time=\S+ ", "", l) for l in log_lines(DB["ex"])[n:] if "level=ERROR" in l][:80])
    solo(out, "solo", DB["ex"])
    if DB["svc"] == "mdb":
        # slave_hosts 要 REPLICATION MASTER ADMIN：給權限後單獨抓 5 次，再收回（後面的輪次維持原本的權限）
        sql("GRANT REPLICATION MASTER ADMIN ON *.* TO 'exporter'@'%'")
        out.put("cond", phase="slave_hosts-grant", grants=sql("SHOW GRANTS FOR 'exporter'@'%'"))
        n = len(log_lines(DB["ex"]))
        for i in range(REPS):
            out.scrape("slave_hosts-grant", DB["ex"], ["slave_hosts"], rep=i + 1)
        errs, _ = errors_since(DB["ex"], n, "slave_hosts")
        out.put("log", phase="slave_hosts-grant", exporter=DB["ex"], collector="slave_hosts", errors=errs)
        sql("REVOKE REPLICATION MASTER ADMIN ON *.* FROM 'exporter'@'%'")
        out.put("cond", phase="slave_hosts-revoked", grants=sql("SHOW GRANTS FOR 'exporter'@'%'"))
    out.close()


def create_tables(n_from, n_to):
    stmts = [f"CREATE DATABASE IF NOT EXISTS lab{s};" for s in range(1, SCHEMAS + 1)]
    for i in range(n_from + 1, n_to + 1):
        s = (i % SCHEMAS) + 1
        stmts.append(f"CREATE TABLE lab{s}.t{i:04d} (id INT AUTO_INCREMENT PRIMARY KEY, v INT, KEY k_v (v)) ENGINE=InnoDB;")
    sql(None, stdin="\n".join(stmts) + "\n")


def count_all(n):
    """每張表各 SELECT COUNT(*) 一次；先 USE 那個 schema，讓 digest 的 SCHEMA_NAME 不是 NULL。"""
    stmts = []
    for s in range(1, SCHEMAS + 1):
        stmts.append(f"USE lab{s};")
        stmts += [f"SELECT COUNT(*) FROM t{i:04d};" for i in range(1, n + 1) if (i % SCHEMAS) + 1 == s]
    sql(None, stdin="\n".join(stmts) + "\n")


def r1(name="r1"):
    out = Out(name)
    set_sleep(0)
    prev = 0
    for T in TABLE_LEVELS:
        t0 = time.monotonic()
        create_tables(prev, T)
        t1 = time.monotonic()
        count_all(T)
        t2 = time.monotonic()
        prev = T
        STATE["T"] = T
        n_tables = int(sql("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema LIKE 'lab%'")[0][0])
        out.put("cond", phase=f"T{T}", cond=dict(STATE), tables_in_db=n_tables,
                create_s=round(t1 - t0, 2), count_s=round(t2 - t1, 2), status=status(COUNTERS + ["Threads_connected"]))
        control_counters(out, f"T{T}")
        solo_counters(out, f"T{T}", DB["ex"])
        for i in range(REPS):
            out.scrape(f"T{T}-all", DB["ex"], None, rep=i + 1)
    if DB["svc"] == "mdb":
        r1c(out)
    out.close()


R1C = ["info_schema.tables", "info_schema.schema_size", "auto_increment.columns"]


def r1c(out):
    """T=2000 之後：table_open_cache、table_definition_cache 調到 4000，暖身，再三個 collector 各單獨抓 5 次；最後改回原值。"""
    orig = variables(["table_open_cache", "table_definition_cache"])
    sql("SET GLOBAL table_open_cache=4000, table_definition_cache=4000")
    STATE["cache"] = 4000
    now = variables(["table_open_cache", "table_definition_cache"])
    t0 = time.monotonic()
    count_all(TABLE_LEVELS[-1])
    for c in R1C:
        r = scrape(DB["ex"], [c])
        r.pop("_build", None)
        out.put("warm", phase="T2000c-warm", **r)
    out.put("cond", phase="T2000c", cond=dict(STATE), variables_before=orig, variables_set=now,
            warm_s=round(time.monotonic() - t0, 2), status=status(COUNTERS))
    control_counters(out, "T2000c")
    solo_counters(out, "T2000c", DB["ex"], R1C)
    sql(f"SET GLOBAL table_open_cache={orig['table_open_cache']}, table_definition_cache={orig['table_definition_cache']}")
    STATE.pop("cache", None)
    out.put("cond", phase="T2000c-restored", variables=variables(["table_open_cache", "table_definition_cache"]))


def r2():
    out = Out("r2")
    set_sleep(0)
    STATE["T"] = TABLE_LEVELS[-1]
    base = status(["Threads_connected", "Threads_running"])
    STATE["conns"] = base["Threads_connected"]
    out.put("cond", phase="base", cond=dict(STATE), status=base)
    solo(out, "base", DB["ex"])
    t0 = time.monotonic()
    subprocess.run(["docker", "exec", "-d", cname(DB["svc"]), "bash", "-c",
                    "for i in $(seq 200); do mariadb -uload -ploadpass -h127.0.0.1 --protocol=TCP "
                    "-e 'SELECT SLEEP(1800)' >/dev/null 2>&1 & done; wait"], check=True)
    tc = None
    while time.monotonic() - t0 < 90:
        tc = threads_connected()
        if tc >= base["Threads_connected"] + 198:
            break
        time.sleep(1)
    load_n = int(sql("SELECT COUNT(*) FROM information_schema.processlist WHERE user='load'")[0][0])
    STATE["conns"] = tc
    out.put("cond", phase="load", cond=dict(STATE), threads_connected=tc, load_conns=load_n,
            open_s=round(time.monotonic() - t0, 2), status=status(["Threads_connected", "Threads_running"]))
    solo(out, "load", DB["ex"])
    after_load = status(["Threads_connected", "Threads_running"])
    load_n2 = int(sql("SELECT COUNT(*) FROM information_schema.processlist WHERE user='load'")[0][0])
    out.put("cond", phase="load-end", status=after_load, load_conns=load_n2)
    ids = sql("SELECT id FROM information_schema.processlist WHERE user='load'")
    sql(None, stdin="".join(f"KILL {r[0]};\n" for r in ids), check=False)
    t0 = time.monotonic()
    while time.monotonic() - t0 < 60:
        tc = threads_connected()
        if tc <= base["Threads_connected"]:
            break
        time.sleep(1)
    STATE["conns"] = tc
    out.put("cond", phase="released", cond=dict(STATE), status=status(["Threads_connected", "Threads_running"]),
            release_s=round(time.monotonic() - t0, 2))
    STATE["conns"] = None
    out.close()


def r3():
    out = Out("r3")
    set_sleep(0)
    STATE["T"] = TABLE_LEVELS[-1]
    n0 = int(sql("SELECT COUNT(*) FROM mysql.user")[0][0])
    out.put("cond", phase="base", cond=dict(STATE), mysql_user_rows=n0)
    solo(out, "base", DB["ex"])
    sql(None, stdin="".join(f"CREATE USER 'u{i:04d}'@'%' IDENTIFIED BY 'x{i}';\n" for i in range(1, 501)))
    STATE["users"] = 500
    n1 = int(sql("SELECT COUNT(*) FROM mysql.user")[0][0])
    out.put("cond", phase="users", cond=dict(STATE), mysql_user_rows=n1)
    solo(out, "users", DB["ex"])
    out.close()


def r4():
    out = Out("r4")
    STATE.update(T=TABLE_LEVELS[-1], users=500)
    for secs in (0, 3):
        set_sleep(secs)
        out.put("cond", phase=f"sleep{secs}", cond=dict(STATE))
        for ex in ("ex-pool1", "ex-all", "ex-pool4"):
            for i in range(10):
                out.scrape(f"sleep{secs}", ex, SIX, rep=i + 1)
    # R4t：兩個慢的（heartbeat SLEEP 3 與 T=2000 時本來就慢的 auto_increment.columns）
    set_sleep(3)
    out.put("cond", phase="two-slow", cond=dict(STATE))
    for ex in ("ex-all", "ex-pool4"):
        for i in range(10):
            out.scrape("two-slow", ex, TWO_SLOW, rep=i + 1)
    set_sleep(0)
    out.close()


TWO_SLOW = ["heartbeat", "auto_increment.columns", "global_status", "global_variables",
            "info_schema.innodb_metrics", "info_schema.innodb_trx"]


def wait_no_exporter(limit=30):
    t0 = time.monotonic()
    while time.monotonic() - t0 < limit:
        if exporter_conns() == 0:
            return round(time.monotonic() - t0, 2)
        time.sleep(0.5)
    return None


def poll_hb_query(start_mono, limit=15):
    """回應之後，每次（docker exec 一次約 0.2 秒）看 processlist 裡 exporter 的 heartbeat 查詢；記到消失為止。"""
    seen = []
    t0 = time.monotonic()
    while time.monotonic() - t0 < limit:
        rows = sql("SELECT id, command, time, IFNULL(state,''), REPLACE(IFNULL(info,''),'\\n',' ') "
                   "FROM information_schema.processlist WHERE user='exporter'")
        now = time.monotonic()
        hb = [r for r in rows if "heartbeat" in r[4]]
        seen.append({"t": round(now - start_mono, 3), "exporter_rows": rows, "hb_running": len(hb)})
        if not hb:
            break
        time.sleep(0.1)
    return seen


def r5():
    out = Out("r5")
    STATE.update(T=TABLE_LEVELS[-1], users=500)
    set_sleep(8)
    out.put("cond", phase="a", cond=dict(STATE))
    for i in range(REPS):
        wait_no_exporter()
        n = len(log_lines("ex-all"))
        r = scrape("ex-all", SIX, 3, keep_fams=True)
        seen = poll_hb_query(r["mono_start"])
        r.pop("_build", None)
        errs = [re.sub(r"^time=\S+ ", "", l) for l in log_lines("ex-all")[n:] if "level=" in l and "INFO" not in l]
        out.put("scrape", phase="a", rep=i + 1, **r, processlist_after=seen, log=errs)
    wait_no_exporter()
    for i in range(REPS):
        wait_no_exporter()
        out.scrape("b", "ex-all", SIX, None, keep_fams=True, rep=i + 1)
    # c：暫時停 ex-default，用同一個埠起 --timeout-offset=3 的 ex-offset
    wait_no_exporter()
    dc("--profile", "mariadb", "stop", "ex-default")
    dc("--profile", "offset", "up", "-d", "ex-offset")
    wait_http(PORTS["ex-offset"])
    for i in range(REPS):
        wait_no_exporter()
        n = len(log_lines("ex-offset"))
        r = scrape("ex-offset", SIX, 3, keep_fams=True)
        r.pop("_build", None)
        lg = [re.sub(r"^time=\S+ ", "", l) for l in log_lines("ex-offset")[n:]]
        out.put("scrape", phase="c", rep=i + 1, **r, log=lg)
    out.put("log", phase="c", exporter="ex-offset", collector="*",
            errors=[re.sub(r"^time=\S+ ", "", l) for l in log_lines("ex-offset") if "level=INFO" not in l])
    dc("--profile", "offset", "rm", "-s", "-f", "ex-offset")
    dc("--profile", "mariadb", "start", "ex-default")
    wait_http(PORTS["ex-default"])
    wait_no_exporter()
    set_sleep(0)
    out.close()


def r6():
    out = Out("r6")
    STATE.update(T=TABLE_LEVELS[-1], users=500)
    set_sleep(0)
    cases = [("none-all", "ex-all", None), ("a", "ex-all", ["global_status"]),
             ("b", "ex-all", ["no_such_collector"]), ("none-default", "ex-default", None),
             ("c", "ex-default", ["info_schema.innodb_trx"]),
             ("d", "ex-default", ["global_status", "info_schema.innodb_trx"]),
             ("e", "ex-all", ["global_status", "no_such_collector"])]
    for phase, ex, col in cases:
        for i in range(REPS):
            out.scrape(phase, ex, col, rep=i + 1)
    out.close()


def concurrent(out, phase, ex, n_req, rep, collect=SIX, log_svc=None):
    """同時送 n_req 個請求；期間每 0.5 秒（monotonic 排程，太晚的格子跳過）數 exporter 帳號的連線。"""
    wait_no_exporter()
    nlog = len(log_lines(log_svc)) if log_svc else 0
    res, ticks, stop = [None] * n_req, [], threading.Event()

    def poll():
        t0 = time.monotonic()
        k = 0
        while not stop.is_set():
            target = t0 + 0.5 * k
            now = time.monotonic()
            if now < target:
                time.sleep(target - now)
            m = time.monotonic()
            c = exporter_conns()
            ticks.append({"t": round(m - t0, 3), "late": round(m - target, 3), "conns": c})
            k += 1
            while t0 + 0.5 * k < time.monotonic():  # 太晚的格子跳過，不補
                k += 1

    def go(j):
        res[j] = scrape(ex, collect, 10)

    p = threading.Thread(target=poll)
    p.start()
    time.sleep(0.3)
    th = [threading.Thread(target=go, args=(j,)) for j in range(n_req)]
    for t in th:
        t.start()
    for t in th:
        t.join()
    time.sleep(0.6)
    stop.set()
    p.join()
    for j in range(n_req):
        res[j].pop("_build", None)
    starts = [r["mono_start"] for r in res]
    extra = {}
    if log_svc:
        lines = []
        for l in log_lines(log_svc)[nlog:]:
            if "level=INFO" in l:
                continue
            l2 = re.sub(r"^time=\S+ ", "", l)
            if l2 not in lines:
                lines.append(l2)
        extra["log"] = lines
    out.put("concurrent", phase=phase, exporter=ex, n_req=n_req, rep=rep, cond=dict(STATE), scrapes=res, ticks=ticks,
            max_conns=max(t["conns"] for t in ticks), start_gap=round(max(starts) - min(starts), 4), **extra)


def r7():
    out = Out("r7")
    STATE.update(T=TABLE_LEVELS[-1], users=500)
    set_sleep(5)
    out.put("cond", cond=dict(STATE))
    for ex in ("ex-all", "ex-pool4"):
        for i in range(REPS):
            concurrent(out, ex, ex, 2, i + 1)
    wait_no_exporter()
    set_sleep(0)
    out.close()


def r5d():
    """被丟下的查詢在算東西：view 改用 BENCHMARK。先校正次數，讓直接跑一次約 7–10 秒。"""
    out = Out("r5d")
    STATE.update(T=TABLE_LEVELS[-1], users=500)
    n, cal = 2_000_000, []
    for _ in range(8):
        set_bench(n)
        t0 = time.monotonic()
        sql("SELECT ts FROM heartbeat.heartbeat")
        d = time.monotonic() - t0
        cal.append({"n": n, "s": round(d, 3)})
        if 7.0 <= d <= 10.0:
            break
        n = int(n * 8.5 / max(d, 0.05))
    out.put("calibrate", steps=cal)
    direct = []
    for i in range(3):
        t0 = time.monotonic()
        sql("SELECT ts FROM heartbeat.heartbeat")
        direct.append(round(time.monotonic() - t0, 3))
    out.put("direct", n=n, runs=direct, cond=dict(STATE))
    for i in range(REPS):
        wait_no_exporter(limit=40)
        nlog = len(log_lines("ex-all"))
        r = scrape("ex-all", SIX, 3, keep_fams=True)
        seen = poll_hb_query(r["mono_start"], limit=30)
        r.pop("_build", None)
        errs = [re.sub(r"^time=\S+ ", "", l) for l in log_lines("ex-all")[nlog:] if "level=" in l and "INFO" not in l]
        out.put("scrape", phase="d", rep=i + 1, **r, processlist_after=seen, log=errs)
    wait_no_exporter(limit=40)
    set_sleep(0)
    out.close()


def r9():
    """等鎖：另一條連線 LOCK TABLES heartbeat.ctl WRITE 撐住，heartbeat 單獨抓 5 次；第 3 次前後開關 general_log。"""
    out = Out("r9")
    STATE.update(T=TABLE_LEVELS[-1], users=500)
    set_sleep(0)
    holder = subprocess.Popen(["docker", "exec", cname(DB["svc"]), DB["client"], "-uroot", "-prootpass", "-e",
                               "LOCK TABLES heartbeat.ctl WRITE; SELECT SLEEP(300);"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    hid = None
    t0 = time.monotonic()
    while time.monotonic() - t0 < 20 and not hid:
        rows = sql("SELECT id FROM information_schema.processlist WHERE info='SELECT SLEEP(300)'")
        hid = rows[0][0] if rows else None
        time.sleep(0.3)
    STATE["lock"] = "heartbeat.ctl WRITE"
    orig = variables(["general_log", "log_output"])
    out.put("cond", cond=dict(STATE), holder_id=hid, variables=orig)
    n = len(log_lines("ex-all"))
    for i in range(REPS):
        glog = i == 2
        if glog:
            sql("TRUNCATE TABLE mysql.general_log")
            sql("SET GLOBAL log_output='TABLE'; SET GLOBAL general_log=ON")
        r = scrape("ex-all", ["heartbeat"], 10)
        r.pop("_build", None)
        extra = {}
        if glog:
            sql("SET GLOBAL general_log=OFF")
            rows = sql("SELECT thread_id, command_type, REPLACE(CONVERT(argument USING utf8mb4),'\\n',' ') "
                       "FROM mysql.general_log WHERE user_host LIKE 'exporter%' ORDER BY event_time")
            extra["general_log_exporter"] = rows
            sql(f"SET GLOBAL log_output='{orig['log_output']}'")
        out.put("scrape", phase="lock", rep=i + 1, **r, **extra)
    errs, _ = errors_since("ex-all", n, "heartbeat")
    out.put("log", phase="lock", exporter="ex-all", collector="heartbeat", errors=errs)
    if hid:
        sql(f"KILL {hid}", check=False)
    holder.wait(timeout=30)
    STATE.pop("lock", None)
    out.put("cond", phase="released", variables=variables(["general_log", "log_output"]))
    out.close()


def r10():
    """帳號的連線上限：MAX_USER_CONNECTIONS 3，SLEEP 5，六個 collector。"""
    out = Out("r10")
    STATE.update(T=TABLE_LEVELS[-1], users=500)
    set_sleep(5)
    sql("ALTER USER 'exporter'@'%' WITH MAX_USER_CONNECTIONS 3")
    STATE["max_user_connections"] = 3
    out.put("cond", cond=dict(STATE), user=sql("SELECT user, host, max_user_connections FROM mysql.user WHERE user='exporter'"))
    for phase, ex, k in (("a", "ex-all", 1), ("b", "ex-all", 2), ("c", "ex-all", 3), ("d", "ex-pool1", 2)):
        for i in range(REPS):
            concurrent(out, phase, ex, k, i + 1, log_svc=ex)
    wait_no_exporter()
    sql("ALTER USER 'exporter'@'%' WITH MAX_USER_CONNECTIONS 0")
    STATE.pop("max_user_connections", None)
    set_sleep(0)
    out.put("cond", phase="restored", user=sql("SELECT user, host, max_user_connections FROM mysql.user WHERE user='exporter'"))
    out.close()


def r8():
    down()
    DB.update(svc="my", client="mysql", ex="ex-my")
    STATE.update(T=0, conns=None, users=0, sleep=0)
    dc("--profile", "mysql", "up", "-d")
    w = wait_ready()
    wait_http(PORTS["ex-my"])
    print(f"MySQL 就緒：{w:.1f} 秒", flush=True)
    try:
        r0("r8-r0")
        r1("r8-r1")
    finally:
        down()


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    steps = {"r0": r0, "r1": r1, "r2": r2, "r3": r3, "r4": r4, "r5": r5, "r5d": r5d, "r6": r6, "r7": r7,
             "r9": r9, "r10": r10}
    if mode == "up":
        up_mariadb()
    elif mode == "down":
        down()
    elif mode in steps:
        steps[mode]()
    elif mode == "r8":
        r8()
    elif mode == "all":
        try:
            up_mariadb()
            for k in ("r0", "r1", "r2", "r3", "r4", "r5", "r5d", "r6", "r7", "r9", "r10"):
                steps[k]()
        finally:
            down()
        r8()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
