"""mysqld_exporter v0.21.0 第三輪：表的樣子、資料量、交易與鎖、binlog 檔數、回應大小與 exporter 的記憶體。

用法：python3 run3.py --out DIR [--reps N] all   （A：up-a → r13 → r12 → r11 → down；B：r14；C：r15；最後 down）
      python3 run3.py --out DIR [--reps N] up-a | r13 | r12 | r11 | down   （A 的三輪要先 up-a，照 r13 → r12 → r11 的順序）
      python3 run3.py --out DIR [--reps N] r14 | r15   （各自先 down -v，起 B 或 C，跑完再 down -v）
DIR 不能是 results 或 results-2（前兩輪）。REPS 是每個量的次數（預設 5）。
每一輪寫 <DIR>/<輪次>.jsonl（重跑會覆蓋那一輪）；一次 scrape 一行。只用標準函式庫，外加 docker 與 curl。
這台機器的牆上時鐘會跳：所有經過時間用 time.monotonic() 或 exporter 自己回報的 duration。

環境（每個都是全新的資料庫，換場之前 down -v）：
  A：compose-3.yml profile a（mdb-a：max_connections 1200、沒有 binlog；ex-all；cli 是用戶端容器）→ R13、R12、R11（含 R11b）
  B：compose-3.yml profile b（mdb-b：同 A 再加 --log-bin；ex-all）→ R14
  C：compose.yml profile mariadb 的 mdb 與 ex-all（原封不動）→ R15

第三輪的假設（id 與 claim 逐字照任務的清單，跑之前寫定，之後不改；試跑 results-3-pilot/ 只用來決定門檻、不被引用。
「中位數」沒有另外說時，是那個 collector 在那個階段單獨抓 5 次的 collector duration 的中位數；「sample 數」是扣掉排除清單之後的行數；
說「正好」「都是」「相同」時那個階段的 5 次要全部一樣，算差值用那個階段 5 次的值（5 次相同）；「經過時間」是 monotonic；
R11b 的「中位數」是那種做法在那個級別 5 回更新迴圈經過時間的中位數，「抓取次數」是迴圈時間內完成的抓取數；MiB 是 1048576 位元組）：
  s1-plain-per-table：每多一張一般的表（主鍵加一個次要索引），單獨抓的 sample 數正好多：info_schema.tables 5、info_schema.innodb_tablespaces 3、auto_increment.columns 2、perf_schema.tableiowaits 8、perf_schema.indexiowaits 12、perf_schema.tablelocks 20（P1 減 P0 的差除以 100）
  s2-index-count：每多一張 6 個索引的表，perf_schema.indexiowaits 單獨抓的 sample 數正好多 36（P2 減 P1 的差除以 100）
  s3-index-others-same：每多一張 6 個索引的表，info_schema.tables、info_schema.innodb_tablespaces、auto_increment.columns、perf_schema.tableiowaits、perf_schema.tablelocks 單獨抓的 sample 數正好多 5、3、2、8、20，和一般的表相同
  s4-partition-tablespaces：每多一張 8 個分區的表，info_schema.innodb_tablespaces 單獨抓的 sample 數正好多 24（P3 減 P2 的差除以 50）
  s5-partition-file-instances：每多一張 8 個分區的表，perf_schema.file_instances 單獨抓的 sample 數至少多 36
  s6-partition-others-same：每多一張 8 個分區的表，info_schema.tables、auto_increment.columns、perf_schema.tableiowaits、perf_schema.indexiowaits、perf_schema.tablelocks 單獨抓的 sample 數正好多 5、2、8、12、20，和一般的表相同
  s7-plain-file-instances：每多一張一般的表，perf_schema.file_instances 單獨抓的 sample 數多 8 到 9 個（P1 減 P0 的差除以 100，介於 8 與 9）
  s8-schema-size-per-schema：info_schema.schema_size 單獨抓的 sample 數，P0 到 P1、P1 到 P2、P2 到 P3 各正好多 1（每一步多一個 schema）
  d1-rows-loaded：shp_plain 全部表的 COUNT(*) 加總，D1 是 2000000，D2 是 2090000
  d2-seven-flat：info_schema.tables、info_schema.schema_size、info_schema.innodb_tablespaces、perf_schema.tableiowaits、perf_schema.indexiowaits、perf_schema.tablelocks、perf_schema.file_instances 七個的中位數，D1 與 D2 都比 D0 多不到 5ms
  d3-auto-increment-flat：auto_increment.columns 的中位數，D1 與 D2 都比 D0 多不到 15ms
  d4-all-together-flat：全部一起抓 5 次的經過時間中位數，D1 與 D2 都比 D0 多不到 50ms
  d5-samples-same：info_schema.tables、info_schema.schema_size、auto_increment.columns、info_schema.innodb_tablespaces 四個單獨抓的 sample 數，D0、D1、D2 三個狀態相同
  d6-index-none-row：perf_schema.indexiowaits 單獨抓的 sample 數，D1 比 D0 多 80 到 95 個（灌了 10 張表），D2 比 D1 多 720 到 735 個（再灌 90 張表）
  t1-trx-samples：info_schema.innodb_trx 單獨抓 5 次的 sample 數：L0 都是 0，L100 與 L500 都是 2，L500W50 都是 4
  t2-trx-counts：info_schema.innodb_trx 單獨抓的回應裡 mysql_info_schema_innodb_trx_transactions 的值：state 是 RUNNING 的在 L100 的 5 次都是 100、在 L500 與 L500W50 的 5 次都是 500；state 是 LOCK WAIT 的在 L500W50 的 5 次都是 50
  t3-trx-duration-small：info_schema.innodb_trx 的中位數在四個級別都小於 10ms
  t4-trx-duration-grows：info_schema.innodb_trx 的中位數，L500W50 至少是 L0 的 2 倍
  t5-status-grows：engine_innodb_status 的中位數，L500 至少是 L0 的 10 倍，而且多出 3ms 以上
  t6-status-per-trx：engine_innodb_status 的中位數，L500 至少是 L100 的 2 倍
  t7-status-one-sample：engine_innodb_status 單獨抓的 sample 數，四個級別的每一次都是 1
  t8-status-under-50ms：L500W50 時 engine_innodb_status 單獨抓 5 次的 duration 都小於 50ms
  t9-status-text-grows：用戶端直接跑 SHOW ENGINE INNODB STATUS 的輸出長度，L0 少於 5000 位元組，L500 至少 80000 位元組
  t10-processlist-grows：info_schema.processlist 的中位數，L500 至少是 L0 的 3 倍，而且多出 2ms 以上
  t11-processlist-samples：info_schema.processlist 單獨抓的 sample 數，L100 與 L500 相同
  t12-user-summary-grows：sys.user_summary 的中位數，L500 至少是 L0 的 3 倍，而且多出 5ms 以上
  t13-global-status-small：global_status 的中位數，L500W50 比 L0 多不到 10ms
  t14-innodb-metrics-flat：info_schema.innodb_metrics 的中位數，四個級別裡最大的比最小的多不到 2ms
  t15-row-lock-waits-visible：global_status 單獨抓的回應裡 mysql_global_status_innodb_row_lock_current_waits 的值，L500 的 5 次都是 0，L500W50 的 5 次都是 50
  t16-all-together：全部一起抓 5 次的經過時間中位數，L500W50 比 L0 多不到 150ms
  u1-scraping-costs-without-trx：L0（沒有開著的交易）時，連續抓 engine_innodb_status、info_schema.innodb_trx、global_status 三種做法的中位數，都比 alone 的中位數多至少 8%
  u2-status-like-control-at-l0：L0 時 engine_innodb_status 那種做法的中位數，和 global_status 那種做法的中位數相差不到 8%
  u3-status-slower-with-trx：L500W50 時 engine_innodb_status 那種做法的中位數，比 global_status 那種做法的中位數多至少 5%
  u4-trx-like-control-with-trx：L500W50 時 info_schema.innodb_trx 那種做法的中位數，比 global_status 那種做法的中位數多不到 5%
  u5-stall-per-scrape：L500W50 時，engine_innodb_status 那種做法的中位數減 global_status 那種做法的中位數，再除以 engine_innodb_status 那種做法 5 回抓取次數的中位數，小於 10 毫秒
  u6-status-duration-under-loop：L500W50 連續抓 engine_innodb_status 的 5 回裡，每一次抓取 exporter 回報的 duration 都小於 100ms
  u7-history-not-purged：L500W50 的 R11b 前後，History list length 的增加量至少是這段期間更新迴圈做的更新次數（回數乘 n）的 99%
  u8-history-purged-without-trx：L100 級別確認狀態時讀到的 History list length（L0 的 R11b 做完、開了 100 條連線之後），小於 L0 的 R11b 做的更新次數（回數乘 n）的 10%
  l1-binlog-samples-fixed：binlog_size 單獨抓的 sample 數，三個級別的每一次都是 3
  l2-binlog-files-value：binlog_size 單獨抓的回應裡 mysql_binlog_files 的值，F100 的 5 次都是 100，F1000 的 5 次都是 1000
  l3-binlog-duration-grows：binlog_size 的中位數，F1000 至少是起始級別的 3 倍
  l4-binlog-duration-small：binlog_size 的中位數在 F1000 小於 20ms
  l5-file-instances-per-binlog：perf_schema.file_instances 單獨抓的 sample 數，F1000 比 F100 至少多 3600（每多一個 binlog 檔至少 4 個）
  l6-file-instances-eight：perf_schema.file_instances 單獨抓的 sample 數，F1000 比 F100 多 7200 到 7300 個（每多一個 binlog 檔 8 個）
  l7-all-together-samples：全部一起抓 5 次的 sample 數中位數，F1000 比 F100 至少多 6000
  l8-global-status-flat：global_status 的中位數，F1000 比起始級別多不到 5ms
  z1-body-2000：T=2000 時全部一起抓、不壓縮的回應，5 次都大於 12000000 位元組
  z2-gzip-2000：T=2000 時帶 Accept-Encoding: gzip 全部一起抓收到的位元組數，5 次都小於 800000
  z3-bytes-per-sample：全部一起抓、不壓縮時每個 sample 平均的位元組數（回應的位元組數除以 sample 數），T=50、500、2000 的每一次都在 100 到 135 之間
  z4-samples-2000：T=2000 時全部一起抓、不壓縮的 sample 數，5 次都多於 120000
  z5-rss-2000：T=2000 時全部一起抓、不壓縮的第 2 到第 5 次回應裡，process_resident_memory_bytes 都大於 64 MiB
  z6-rss-50：T=50 時全部一起抓、不壓縮的 5 次回應裡，process_resident_memory_bytes 都小於 48 MiB
  z7-peak-under-limit：T=2000 那一級做完時 ex-all 容器的 memory.peak 大於 96 MiB、小於 256 MiB（容器的上限），而且這一級的每一次抓取都是 HTTP 200
  z8-cpu-2000：T=2000 時全部一起抓、不壓縮的 5 次，相鄰兩次回應的 process_cpu_seconds_total 差（4 個）都至少 0.4 秒
  z9-cpu-50：T=50 時全部一起抓、不壓縮的 5 次，相鄰兩次回應的 process_cpu_seconds_total 差（4 個）都小於 0.2 秒
  z10-alloc-2000：T=2000 時全部一起抓、不壓縮的 5 次，相鄰兩次回應的 go_memstats_alloc_bytes_total 差（4 個）都至少 80 MiB
  z11-tablelocks-largest：T=2000 時八個單獨抓裡回應位元組數的中位數最大的是 perf_schema.tablelocks，至少 3500000 位元組
  z12-four-pfs-share：T=2000 時 perf_schema.tablelocks、perf_schema.indexiowaits、perf_schema.file_instances、perf_schema.tableiowaits 四個單獨抓的回應位元組數中位數加起來，超過全部一起抓、不壓縮的回應位元組數中位數的 70%
"""
import gzip, json, os, re, subprocess, sys, tempfile, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
OUTDIR = None
REPS = 5
_argv = sys.argv[1:]
_rest = []
_i = 0
while _i < len(_argv):
    if _argv[_i] == "--out":
        OUTDIR = _argv[_i + 1]
        _i += 2
    elif _argv[_i] == "--reps":
        REPS = int(_argv[_i + 1])
        _i += 2
    else:
        _rest.append(_argv[_i])
        _i += 1
MODE = _rest[0] if _rest else ""
RES = os.path.realpath(os.path.join(HERE, OUTDIR)) if OUTDIR else None
for _old in ("results", "results-2"):
    if RES and RES == os.path.realpath(os.path.join(HERE, _old)):
        sys.exit(f"{_old}/ 是前兩輪的結果，不要寫進去")

COMPOSE3 = os.path.join(HERE, "compose-3.yml")
COMPOSE = os.path.join(HERE, "compose.yml")
PROJECT = "at-mycollectors"
HDR = "X-Prometheus-Scrape-Timeout-Seconds"
EX = "ex-all"
PORT = 22701
EXCLUDE = ("mysql_exporter_", "mysql_up", "go_", "process_", "promhttp_", "mysqld_exporter_")
PROC = ["process_resident_memory_bytes", "process_cpu_seconds_total", "go_memstats_heap_inuse_bytes",
        "go_memstats_alloc_bytes_total"]

EIGHT = ["info_schema.tables", "info_schema.schema_size", "auto_increment.columns", "info_schema.innodb_tablespaces",
         "perf_schema.tableiowaits", "perf_schema.indexiowaits", "perf_schema.tablelocks", "perf_schema.file_instances"]
SIX_LOCK = ["info_schema.innodb_trx", "engine_innodb_status", "global_status", "info_schema.processlist",
            "sys.user_summary", "info_schema.innodb_metrics"]
LOCK_SERIES = (["mysql_info_schema_innodb_trx_", "mysql_engine_innodb_", "mysql_info_schema_processlist_"],
               ["mysql_global_status_innodb_row_lock_current_waits", "mysql_global_status_innodb_row_lock_waits",
                "mysql_global_status_threads_connected"])
BINLOG3 = ["binlog_size", "global_status", "slave_status", "perf_schema.file_instances"]
BINLOG_SERIES = ([], ["mysql_binlog_files", "mysql_binlog_size_bytes", "mysql_binlog_file_number"])
SPIN_METHODS = ["alone", "engine_innodb_status", "info_schema.innodb_trx", "global_status"]
TABLE_LEVELS = [50, 500, 2000]
SCHEMAS = 4
CLI_LIMIT = 2_600_000_000   # cli 的記憶體超過這個就停（上限 3g）
DB_LIMIT = 2_700_000_000    # 資料庫容器超過這個就停（上限 3g）

# 目前的環境：A、B 用 compose-3.yml，C 用 compose.yml
DB = {"svc": "mdb-a", "compose": COMPOSE3, "env": "A"}
STATE = {"env": None}


# ---------- docker ----------

def cname(svc):
    return f"{PROJECT}-{svc}-1"


def down():
    for f, profs in ((COMPOSE3, ["a", "b"]), (COMPOSE, ["mariadb", "offset", "mysql"])):
        cmd = ["docker", "compose", "-p", PROJECT, "-f", f]
        for p in profs:
            cmd += ["--profile", p]
        subprocess.run(cmd + ["down", "-v", "--remove-orphans"], capture_output=True, text=True)


def dc(compose, *args):
    cmd = ["docker", "compose", "-p", PROJECT, "-f", compose, *args]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)}\n{r.stderr}")
    return r.stdout


def sql(q, user="root", pw="rootpass", tcp=False, check=True, stdin=None, svc=None):
    """在資料庫容器裡用映像內的用戶端跑 SQL（不經過 exporter）；回傳 tab 分隔的列。"""
    cmd = ["docker", "exec", "-i", cname(svc or DB["svc"]), "mariadb", f"-u{user}", f"-p{pw}", "-N", "-B"]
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


def log_lines(svc):
    r = subprocess.run(["docker", "logs", cname(svc)], capture_output=True, text=True)
    return (r.stdout + r.stderr).splitlines()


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


def cgroup_mem(svc):
    """容器 cgroup 的 memory.current 與 memory.peak（位元組；讀不到記 null）。"""
    out = {}
    for k in ("memory.current", "memory.peak"):
        r = subprocess.run(["docker", "exec", cname(svc), "cat", f"/sys/fs/cgroup/{k}"], capture_output=True, text=True)
        out[k] = int(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip().isdigit() else None
    return out


def docker_stats(svcs):
    r = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.Name}}\t{{.MemUsage}}\t{{.CPUPerc}}",
                        *[cname(s) for s in svcs]], capture_output=True, text=True)
    out = {}
    for l in r.stdout.splitlines():
        p = l.split("\t")
        if len(p) == 3:
            out[p[0]] = {"mem_usage": p[1], "cpu": p[2]}
    return out


# ---------- scrape ----------

def parse(text, want=None):
    succ, dur, up, samples, proc, series, build = {}, {}, None, 0, {k: None for k in PROC}, [], None
    pre, exact = want or ([], [])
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
        elif name in proc:
            proc[name] = float(l.rsplit(" ", 1)[1])
        if not name.startswith(EXCLUDE):
            samples += 1
        if want and (name in exact or any(name.startswith(p) for p in pre)):
            lab = l[len(name):].rsplit(" ", 1)[0].strip()
            series.append([name, lab, float(l.rsplit(" ", 1)[1])])
    return succ, dur, up, samples, proc, series, build


def scrape(collect=None, timeout_hdr=10, gz=False, want=None):
    q = "&".join(f"collect[]={c}" for c in (collect or []))
    url = f"http://127.0.0.1:{PORT}/metrics" + (f"?{q}" if q else "")
    fd, path = tempfile.mkstemp()
    os.close(fd)
    fh, hpath = tempfile.mkstemp()
    os.close(fh)
    cmd = ["curl", "-s", "-m", "60", "-o", path, "-D", hpath, "-w", "%{http_code} %{time_total} %{size_download}"]
    if timeout_hdr is not None:
        cmd += ["-H", f"{HDR}: {timeout_hdr}"]
    if gz:
        cmd += ["-H", "Accept-Encoding: gzip"]
    t0 = time.monotonic()
    r = subprocess.run(cmd + [url], capture_output=True, text=True)
    t1 = time.monotonic()
    code, ttot, size = (r.stdout.split() + ["0", "0", "0"])[:3]
    with open(path, "rb") as f:
        body = f.read()
    with open(hpath, errors="replace") as f:
        hdrs = f.read()
    os.unlink(path)
    os.unlink(hpath)
    enc = None
    m = re.search(r"(?im)^content-encoding:\s*(\S+)", hdrs)
    if m:
        enc = m.group(1)
    extra = {}
    if gz:
        extra["bytes_wire"] = len(body)
        extra["content_encoding"] = enc
        if enc == "gzip":
            body = gzip.decompress(body)
    elif enc:
        extra["content_encoding"] = enc
    text = body.decode("utf-8", errors="replace")
    succ, dur, up, samples, proc, series, build = parse(text, want)
    rec = {"exporter": EX, "collect": collect or [], "header": timeout_hdr, "gzip": gz, "http": int(code),
           "time_total": float(ttot), "size_download": int(float(size)), "mono_start": round(t0, 4),
           "mono_end": round(t1, 4), "mono_elapsed": round(t1 - t0, 4), "mysql_up": up, "success": succ,
           "duration": dur, "samples": samples, "bytes": len(body), **extra, **proc, "cond": dict(STATE)}
    if want:
        rec["series"] = series
    rec["_build"] = build
    return rec


class Out:
    def __init__(self, name):
        os.makedirs(RES, exist_ok=True)
        self.f = open(os.path.join(RES, f"{name}.jsonl"), "w")
        self.name = name
        self.m0 = time.monotonic()
        self.lock = threading.Lock()
        self.put("meta", reps=REPS, out=OUTDIR)

    def put(self, kind, **kw):
        kw.pop("_build", None)
        rec = {"round": self.name, "kind": kind, "mono": round(time.monotonic(), 4), **kw}
        with self.lock:
            self.f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self.f.flush()
        return rec

    def scrape(self, phase, collect=None, gz=False, want=None, **extra):
        r = scrape(collect, 10, gz, want)
        r.pop("_build", None)
        return self.put("scrape", phase=phase, **r, **extra)

    def close(self):
        self.put("end", elapsed=round(time.monotonic() - self.m0, 2))
        self.f.close()
        print(f"== {self.name}：{time.monotonic() - self.m0:.1f} 秒（monotonic）", flush=True)


def solo(out, phase, collectors, want=None):
    """每個 collector 單獨抓 REPS 次，之後記 exporter log 裡它的錯誤。"""
    n = len(log_lines(EX))
    for c in collectors:
        for i in range(REPS):
            out.scrape(phase, [c], want=want, rep=i + 1)
        errs, n = errors_since(EX, n, c)
        out.put("log", phase=phase, exporter=EX, collector=c, errors=errs)


def together(out, phase, gz=False, want=None):
    n = len(log_lines(EX))
    for i in range(REPS):
        out.scrape(phase, None, gz=gz, want=want, rep=i + 1)
    out.put("log", phase=phase, exporter=EX, collector="*",
            errors=[re.sub(r"^time=\S+ ", "", l) for l in log_lines(EX)[n:] if "level=ERROR" in l][:80])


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
        st = subprocess.run(["docker", "inspect", "-f", "{{.State.Status}}", cname(DB["svc"])],
                            capture_output=True, text=True).stdout.strip()
        if st == "exited":
            raise RuntimeError("資料庫容器結束了：\n" + "\n".join(log_lines(DB["svc"])[-15:]))
        time.sleep(2)
    raise RuntimeError("資料庫沒有在時限內就緒")


def wait_http(timeout=60):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        r = subprocess.run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", f"http://127.0.0.1:{PORT}/"],
                           capture_output=True, text=True)
        if r.stdout == "200":
            return round(time.monotonic() - t0, 2)
        time.sleep(0.5)
    raise RuntimeError("exporter 沒有就緒")


def up(env):
    down()
    if env == "A":
        DB.update(svc="mdb-a", compose=COMPOSE3, env="A")
        dc(COMPOSE3, "--profile", "a", "up", "-d")
    elif env == "B":
        DB.update(svc="mdb-b", compose=COMPOSE3, env="B")
        dc(COMPOSE3, "--profile", "b", "up", "-d")
    else:
        DB.update(svc="mdb", compose=COMPOSE, env="C")
        dc(COMPOSE, "--profile", "mariadb", "up", "-d", "mdb", "ex-all")
    STATE.clear()
    STATE["env"] = env
    w = wait_ready()
    wait_http()
    print(f"環境 {env} 就緒：{w:.1f} 秒", flush=True)


def env_record(out):
    ver = sql("SELECT VERSION()")[0][0]
    v = variables(["max_connections", "log_bin", "table_open_cache", "table_definition_cache", "performance_schema",
                   "innodb_buffer_pool_size", "innodb_lock_wait_timeout", "innodb_flush_log_at_trx_commit",
                   "max_binlog_size", "userstat", "general_log"])
    build = scrape(["global_status"])["_build"]
    out.put("env", env=DB["env"], db_service=DB["svc"], compose=os.path.basename(DB["compose"]), version=ver,
            variables=v, build_info=build, grants=sql("SHOW GRANTS FOR 'exporter'@'%'"))


def run_stdin(stmts):
    t0 = time.monotonic()
    rows = sql(None, stdin="\n".join(stmts) + "\n")
    return rows, round(time.monotonic() - t0, 3)


# ---------- R13 表的樣子（A） ----------

SHAPES = [
    ("P1", "shp_plain", 100, "id INT AUTO_INCREMENT PRIMARY KEY, v INT, KEY k_v (v)", ""),
    ("P2", "shp_idx", 100, "id INT AUTO_INCREMENT PRIMARY KEY, v INT, a INT, b INT, c INT, d INT, "
                           "KEY k_v (v), KEY k_a (a), KEY k_b (b), KEY k_c (c), KEY k_d (d)", ""),
    ("P3", "shp_part", 50, "id INT AUTO_INCREMENT PRIMARY KEY, v INT, KEY k_v (v)", " PARTITION BY HASH(id) PARTITIONS 8"),
]


def measure8(out, phase):
    solo(out, phase, EIGHT)
    together(out, f"{phase}-all")


def r13():
    out = Out("r13")
    env_record(out)
    STATE.update(round="r13", phase="P0", tables=0)
    out.put("cond", phase="P0", cond=dict(STATE),
            tables_in_db=int(sql("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema LIKE 'shp%'")[0][0]))
    measure8(out, "P0")
    total = 0
    for phase, schema, n, ddl, part in SHAPES:
        stmts = [f"CREATE DATABASE {schema};"]
        stmts += [f"CREATE TABLE {schema}.t{i:03d} ({ddl}) ENGINE=InnoDB{part};" for i in range(1, n + 1)]
        _, create_s = run_stdin(stmts)
        _, count_s = run_stdin([f"USE {schema};"] + [f"SELECT COUNT(*) FROM t{i:03d};" for i in range(1, n + 1)])
        total += n
        STATE.update(phase=phase, tables=total)
        n_tables = int(sql("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema LIKE 'shp%'")[0][0])
        parts = int(sql("SELECT COUNT(*) FROM information_schema.partitions WHERE table_schema LIKE 'shp%' "
                        "AND partition_name IS NOT NULL")[0][0])
        idx = int(sql("SELECT COUNT(DISTINCT table_schema, table_name, index_name) FROM information_schema.statistics "
                      "WHERE table_schema LIKE 'shp%'")[0][0])
        out.put("cond", phase=phase, cond=dict(STATE), schema=schema, added=n, tables_in_db=n_tables,
                partitions_in_db=parts, indexes_in_db=idx, create_s=create_s, count_s=count_s)
        measure8(out, phase)
    out.close()


# ---------- R12 資料量（A，接在 R13 後面） ----------

def plain_state(out, phase, load=None):
    rows, count_s = run_stdin(["USE shp_plain;"] + [f"SELECT COUNT(*) FROM t{i:03d};" for i in range(1, 101)])
    per = [int(r[0]) for r in rows]
    sizes = sql("SELECT table_schema, COUNT(*), SUM(table_rows), SUM(data_length), SUM(index_length) "
                "FROM information_schema.tables WHERE table_schema LIKE 'shp%' GROUP BY table_schema ORDER BY table_schema")
    out.put("cond", phase=phase, cond=dict(STATE), plain_rows=sum(per), plain_rows_per_table=per,
            sizes={r[0]: {"tables": int(r[1]), "table_rows": int(r[2]), "data_length": int(r[3]),
                          "index_length": int(r[4])} for r in sizes},
            count_s=count_s, load=load, mem={DB["svc"]: cgroup_mem(DB["svc"])})


def fill(first, last, rows):
    names = [f"t{i:03d}" for i in range(first, last + 1)]
    _, insert_s = run_stdin(["USE shp_plain;"] + [f"INSERT INTO {t} (v) SELECT seq FROM seq_1_to_{rows};" for t in names])
    _, analyze_s = run_stdin(["USE shp_plain;"] + [f"ANALYZE TABLE {t};" for t in names])
    return {"tables": f"t{first:03d}-t{last:03d}", "rows_each": rows, "insert_s": insert_s, "analyze_s": analyze_s}


def r12():
    out = Out("r12")
    STATE.update(round="r12", phase="D0", tables=250)
    plain_state(out, "D0")
    measure8(out, "D0")
    load = fill(1, 10, 200_000)
    STATE.update(phase="D1")
    plain_state(out, "D1", load)
    measure8(out, "D1")
    load = fill(11, 100, 1000)
    STATE.update(phase="D2")
    plain_state(out, "D2", load)
    measure8(out, "D2")
    out.close()


# ---------- R11 交易與鎖（A，接在 R12 後面） ----------

def cli_bg(script):
    subprocess.run(["docker", "exec", "-d", cname("cli"), "bash", "-c", script], check=True)


def open_holders(a, b):
    """編號 a..b 各一條連線：BEGIN; UPDATE lk.t 自己那一列；然後閒著（交易開著）。"""
    cli_bg(f"for i in $(seq {a} {b}); do "
           "{ printf 'BEGIN; UPDATE lk.t SET v = v + 1 WHERE id = %d;\\n' $i; exec sleep 3600; } "
           "| mariadb -h mdb -uwork -pworkpass lk >/dev/null 2>&1 & done; wait")


def open_waiters(k):
    cli_bg(f"for i in $(seq {k}); do "
           "{ printf 'SET SESSION innodb_lock_wait_timeout = 3600; UPDATE lk.t SET v = v + 1 WHERE id = 1;\\n'; "
           "exec sleep 3600; } | mariadb -h mdb -uwork -pworkpass lk >/dev/null 2>&1 & done; wait")


def lock_state():
    trx = {r[0]: int(r[1]) for r in sql("SELECT trx_state, COUNT(*) FROM information_schema.innodb_trx GROUP BY trx_state")}
    st = status(["Threads_connected", "Innodb_row_lock_current_waits", "Innodb_row_lock_waits"])
    work = int(sql("SELECT COUNT(*) FROM information_schema.processlist WHERE user='work'")[0][0])
    return trx, st, work


def engine_status_len():
    r = subprocess.run(["docker", "exec", cname(DB["svc"]), "mariadb", "-uroot", "-prootpass", "-N", "-B", "-r", "-e",
                        "SHOW ENGINE INNODB STATUS"], capture_output=True)
    raw = r.stdout
    parts = raw.split(b"\t", 2)
    body = parts[2] if len(parts) == 3 else raw
    if body.endswith(b"\n"):
        body = body[:-1]
    m = re.search(rb"History list length (\d+)", body)
    return len(body), len(raw), int(m.group(1)) if m else None


def level(out, name, holders, waiters):
    t0 = time.monotonic()
    want_conns = holders + waiters
    while True:
        trx, st, work = lock_state()
        ok = (work == want_conns and trx.get("RUNNING", 0) == holders and trx.get("LOCK WAIT", 0) == waiters
              and st["Innodb_row_lock_current_waits"] == waiters)
        if ok or time.monotonic() - t0 > 180:
            break
        time.sleep(2)
    blen, rawlen, hist = engine_status_len()
    mem = {s: cgroup_mem(s) for s in (DB["svc"], "cli")}
    STATE.update(phase=name, holders=holders, waiters=waiters)
    rec = out.put("cond", phase=name, cond=dict(STATE), ok=ok, wait_s=round(time.monotonic() - t0, 2),
                  innodb_trx_by_state=trx, status=st, work_conns=work, engine_status_bytes=blen,
                  engine_status_raw_bytes=rawlen, history_list_length=hist, mem=mem, docker_stats=docker_stats([DB["svc"], "cli"]))
    print(f"  {name}：ok={ok} trx={trx} status={st} work={work} engine_status={blen}B "
          f"history={hist} mem cli={mem['cli']['memory.current']} db={mem[DB['svc']]['memory.current']}", flush=True)
    if not ok:
        raise RuntimeError(f"{name} 的狀態不是預期的：{rec}")
    if (mem["cli"]["memory.current"] or 0) > CLI_LIMIT or (mem[DB["svc"]]["memory.current"] or 0) > DB_LIMIT:
        raise RuntimeError(f"{name} 記憶體接近上限，停下來：{mem}")


def measure6(out, phase):
    solo(out, phase, SIX_LOCK, want=LOCK_SERIES)
    together(out, f"{phase}-all")


def spin_once(n):
    t0 = time.monotonic()
    r = subprocess.run(["docker", "exec", cname("cli"), "mariadb", "-h", "mdb", "-uwork", "-pworkpass", "lk", "-e",
                        f"CALL lk.spin({n})"], capture_output=True, text=True)
    t1 = time.monotonic()
    return t0, t1, r.returncode, r.stderr.strip()[:300]


SPIN_LO, SPIN_HI, SPIN_TARGET, SPIN_MAX_N = 2.0, 3.0, 2.5, 100_000


def calibrate(out):
    """先一次一次調 n，讓一次落在 2.0–3.0 秒（目標 2.5）；n 不超過 100,000（到了 100,000 還不到 2.0 秒就用 100,000，記 capped）。
    再用這個 n 跑三次，三次都在 2.0–3.0 秒（或 n 已是上限）才算校正好，否則用三次的中位再調（最多 4 回）。"""
    n, steps, tries, capped = 20000, [], [], False
    for _ in range(8):
        t0, t1, rc, err = spin_once(n)
        d = t1 - t0
        steps.append({"n": n, "s": round(d, 3), "rc": rc, "err": err})
        if rc != 0:
            raise RuntimeError(f"lk.spin 失敗：{err}")
        if SPIN_LO <= d <= SPIN_HI or (n == SPIN_MAX_N and d < SPIN_LO):
            break
        n = min(SPIN_MAX_N, int(n * SPIN_TARGET / max(d, 0.05)))
    for _ in range(4):
        runs = []
        for _ in range(3):
            t0, t1, rc, err = spin_once(n)
            runs.append(round(t1 - t0, 3))
        tries.append({"n": n, "runs": runs})
        if all(SPIN_LO <= x <= SPIN_HI for x in runs):
            break
        if n == SPIN_MAX_N and all(x < SPIN_LO for x in runs):
            capped = True
            break
        n = min(SPIN_MAX_N, int(n * SPIN_TARGET / sorted(runs)[1]))
    else:
        raise RuntimeError(f"lk.spin 校正不到 2.0–3.0 秒：{tries}")
    out.put("calibrate", n=n, capped=capped, steps=steps, tries=tries, runs=runs, cond=dict(STATE))
    print(f"  spin n={n} 三次 {runs}", flush=True)
    return n


def spin_round(out, lvl, method, rep, n):
    scr, stop = [], threading.Event()

    def worker():
        while not stop.is_set():
            r = scrape([method])
            scr.append({"s": r["mono_start"], "e": r["mono_end"], "http": r["http"],
                        "dur": r["duration"].get(f"collect.{method}"), "ok": r["success"].get(f"collect.{method}")})

    th = None
    if method != "alone":
        th = threading.Thread(target=worker)
        th.start()
        time.sleep(0.5)
    t0, t1, rc, err = spin_once(n)
    stop.set()
    if th:
        th.join()
    during = [x for x in scr if t0 <= x["e"] <= t1]
    # 迴圈之後（下一回開始前）讀資料庫容器的記憶體與 History list length：開著的交易擋住 purge 時，
    # 每一回的 UPDATE 都留下 undo，資料庫容器的記憶體（資料目錄在 tmpfs）會一直長
    mem = cgroup_mem(DB["svc"])
    hist = engine_status_len()[2]
    out.put("spin", level=lvl, method=method, rep=rep, n=n, loop_start=round(t0, 4), loop_end=round(t1, 4),
            loop_s=round(t1 - t0, 3), rc=rc, err=err, scrapes_during=len(during), scrapes=scr,
            after={"db_mem": mem, "history_list_length": hist}, cond=dict(STATE))
    print(f"  spin {lvl} {method} #{rep}: {t1 - t0:.2f}s scrapes={len(during)} "
          f"db={mem['memory.current']} history={hist}", flush=True)
    if (mem["memory.current"] or 0) > DB_LIMIT:
        raise RuntimeError(f"資料庫容器記憶體接近上限，停下來：{mem}")


def spin_all(out, lvl, n):
    for rep in range(1, REPS + 1):
        for m in SPIN_METHODS:
            spin_round(out, lvl, m, rep, n)


def r11():
    out = Out("r11")
    outb = Out("r11b")
    STATE.update(round="r11", tables=250, holders=0, waiters=0)
    level(out, "L0", 0, 0)
    measure6(out, "L0")
    n = calibrate(outb)
    STATE["spin_n"] = n
    spin_all(outb, "L0", n)
    open_holders(1, 100)
    level(out, "L100", 100, 0)
    measure6(out, "L100")
    open_holders(101, 500)
    level(out, "L500", 500, 0)
    measure6(out, "L500")
    open_waiters(50)
    level(out, "L500W50", 500, 50)
    measure6(out, "L500W50")
    spin_all(outb, "L500W50", n)
    level(out, "L500W50-end", 500, 50)
    outb.close()
    out.close()


# ---------- R14 binlog 檔數（B） ----------

def binlog_count():
    return len(sql("SHOW BINARY LOGS"))


def flush_to(k):
    now = binlog_count()
    if k > now:
        run_stdin(["FLUSH BINARY LOGS;"] * (k - now))
    return binlog_count()


def measure_binlog(out, phase):
    solo(out, phase, BINLOG3, want=BINLOG_SERIES)
    together(out, f"{phase}-all", want=BINLOG_SERIES)


def r14():
    up("B")
    try:
        out = Out("r14")
        env_record(out)
        STATE.update(round="r14")
        for name, target in (("start", None), ("F100", 100), ("F1000", 1000)):
            t0 = time.monotonic()
            files = flush_to(target) if target else binlog_count()
            STATE.update(phase=name, binlog_files=files)
            out.put("cond", phase=name, cond=dict(STATE), show_binary_logs_rows=files,
                    flush_s=round(time.monotonic() - t0, 3), log_bin=variables(["log_bin", "log_bin_basename"]))
            measure_binlog(out, name)
            if name == "start":
                bad = [r for r in open(os.path.join(RES, "r14.jsonl"))]
                recs = [json.loads(l) for l in bad]
                fail = [r for r in recs if r["kind"] == "scrape" and r["phase"] == "start"
                        and r["collect"] == ["binlog_size"] and r["success"].get("collect.binlog_size") != 1]
                if fail:
                    sql("GRANT BINLOG MONITOR ON *.* TO 'exporter'@'%'")
                    out.put("cond", phase="start-grant", grants=sql("SHOW GRANTS FOR 'exporter'@'%'"))
                    STATE["grant"] = "BINLOG MONITOR"
                    measure_binlog(out, "start-grant")
        out.close()
    finally:
        down()


# ---------- R15 回應大小與 exporter 的記憶體（C） ----------

def create_tables(n_from, n_to):
    stmts = [f"CREATE DATABASE IF NOT EXISTS lab{s};" for s in range(1, SCHEMAS + 1)]
    for i in range(n_from + 1, n_to + 1):
        s = (i % SCHEMAS) + 1
        stmts.append(f"CREATE TABLE lab{s}.t{i:04d} (id INT AUTO_INCREMENT PRIMARY KEY, v INT, KEY k_v (v)) ENGINE=InnoDB;")
    sql(None, stdin="\n".join(stmts) + "\n")


def count_new(n_from, n_to):
    """這一級新建的每張表各 SELECT COUNT(*) 一次；先 USE 那個 schema。"""
    stmts = []
    for s in range(1, SCHEMAS + 1):
        stmts.append(f"USE lab{s};")
        stmts += [f"SELECT COUNT(*) FROM t{i:04d};" for i in range(n_from + 1, n_to + 1) if (i % SCHEMAS) + 1 == s]
    sql(None, stdin="\n".join(stmts) + "\n")


def r15():
    up("C")
    try:
        out = Out("r15")
        env_record(out)
        STATE.update(round="r15")
        prev = 0
        for T in TABLE_LEVELS:
            t0 = time.monotonic()
            create_tables(prev, T)
            t1 = time.monotonic()
            count_new(prev, T)
            t2 = time.monotonic()
            prev = T
            STATE.update(phase=f"T{T}", T=T)
            subprocess.run(["docker", "restart", cname(EX)], capture_output=True, text=True, check=True)
            ready = wait_http()
            out.put("cond", phase=f"T{T}", cond=dict(STATE), create_s=round(t1 - t0, 2), count_s=round(t2 - t1, 2),
                    tables_in_db=int(sql("SELECT COUNT(*) FROM information_schema.tables "
                                         "WHERE table_schema LIKE 'lab%'")[0][0]),
                    exporter_ready_s=ready, mem_after_restart=cgroup_mem(EX))
            out.scrape(f"T{T}-start", ["global_variables"], rep=1)
            together(out, f"T{T}-all")
            together(out, f"T{T}-gzip", gz=True)
            solo(out, f"T{T}", EIGHT)
            out.put("mem", phase=f"T{T}", cond=dict(STATE), cgroup=cgroup_mem(EX), docker_stats=docker_stats([EX]))
        out.close()
    finally:
        down()


# ---------- 入口 ----------

def main():
    if MODE not in ("all", "up-a", "r13", "r12", "r11", "r14", "r15", "down"):
        sys.exit(__doc__)
    if MODE == "down":
        down()
        return
    if not RES:
        sys.exit("要給 --out <目錄>")
    print(f"輸出 {RES}，每個量 {REPS} 次", flush=True)
    if MODE == "up-a":
        up("A")
    elif MODE in ("r13", "r12", "r11"):
        STATE["env"] = "A"
        {"r13": r13, "r12": r12, "r11": r11}[MODE]()
    elif MODE == "r14":
        r14()
    elif MODE == "r15":
        r15()
    elif MODE == "all":
        try:
            up("A")
            r13()
            r12()
            r11()
        finally:
            down()
        r14()
        r15()
        down()


if __name__ == "__main__":
    main()
