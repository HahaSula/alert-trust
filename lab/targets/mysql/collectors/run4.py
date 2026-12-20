"""mysqld_exporter v0.21.0 第四輪（R16）：連續抓一個 collector 時，更新迴圈裡每一次 UPDATE 的延遲分布。

用法：python3 run4.py --out DIR [--reps N] [--methods a,b,...] all    （先檢查沒有別的 lab 容器、沒有在跑的全套測試；A：r16；down -v；P：pfs；down -v）
      python3 run4.py --out DIR [--reps N] r16 | pfs   （各自先 down -v、起自己的環境、結束時 down -v；pfs 要先有 r16 的結果）
      python3 run4.py down
--methods 只跑 R16 的這幾種做法（逗號分隔，名稱同下面的 METHODS；pfs 那一段不受影響）。
DIR 不能是 results、results-2、results-3、results-3-pilot、results-4-pilot、results-4-pilot2（已經有的結果）。REPS 是每個「級別 × 做法」的回數（試跑 2、正式跑 5）。
寫 <DIR>/r16.jsonl 與 <DIR>/pfs.jsonl（重跑會覆蓋）。只用標準函式庫，外加 docker 與 curl。
這台機器的牆上時鐘會跳：用戶端的經過時間一律用 time.monotonic()；資料庫裡每一次更新的微秒數是 SYSDATE(6) 相減，
時鐘跳動的那幾筆（小於 0 或大於 500000 微秒）另外算、不進分桶。
所有 mariadb 用戶端連線（runner 讀狀態用的、cli 容器裡撐鎖、等鎖、校正與更新迴圈的）都加 --skip-ssl：資料庫啟動時自己產生的
TLS 憑證在牆上時鐘往回跳之後會變成「還沒生效」，用戶端驗證憑證就連不上。每一筆更新的微秒數是程序在伺服器裡用 SYSDATE(6) 相減，
lock_latch 的計數也在伺服器裡，連線有沒有 TLS 只影響建立連線那一下。

中斷的規則：某一段（R16 或 pfs）因為 runner 或環境出錯而中斷（連不上、級別核對不過、容器不見、記憶體守衛），runner 把那一段已經寫出的
紀錄改名成 <段>-aborted.jsonl（已經有就加 -2、-3…）留著、不用在表裡，然後結束；之後用全新的容器把那一段整段重跑
（python3 run4.py --out DIR --reps N r16 或 pfs）。假設不成立不是重跑的理由。
--out 可以是絕對路徑。

環境（compose-4.yml，project at-mycollectors4，127.0.0.1:22711）：
  A：profile a（同第三輪 A 環境：MariaDB 11.4、max_connections 1200、沒有 binlog、資料目錄在 tmpfs；ex-all；cli）
     加上 init-4.sql 的程序 lk.spin2(n) → R16
  P：profile p（同 A，啟動時用 --performance-schema-instrument 多打開 lock_sys 那把 latch 的 instrument）→ pfs
     只有在 A 的 performance_schema.setup_instruments 裡找得到那個 instrument 時才做

R16：
  1. L0（沒有額外連線）校正 n：沒有人抓時 CALL lk.spin2(n) 一次 2.0–3.0 秒（上限 100,000），整輪都用這個 n；
     再用同一個 n 各跑一次 lk.spin(n) 與 lk.spin2(n)。
  2. 級別 L0、L500W50（500 條連線各 BEGIN 後 UPDATE lk.t 自己那一列、閒著；再加 50 條等編號 1 那一列的連線），做法與核對照第三輪。
  3. 做法：alone；http_only（一個執行緒用和抓 collector 相同的 curl 寫法連續抓 exporter 的首頁 /，不查資料庫）；
     以及一個執行緒連續單獨抓下面其中一個 collector（一個做完馬上下一個）：
     global_status、engine_innodb_status、info_schema.innodb_trx、info_schema.innodb_cmp、info_schema.userstats、info_schema.tablestats。
     抓的執行緒在迴圈開始前 0.5 秒起、迴圈結束就停。開始前先確認 / 回 200，並在抓 20 次 / 的前後讀資料庫的 Connections。
     另有三個「隔開抓」的做法 gap.info_schema.innodb_trx、gap.global_status、gap.engine_innodb_status：和連續抓相同，
     但每次抓完等 GAP（0.15 秒，monotonic）再抓下一次（information_schema.INNODB_TRX 的快取在距上次讀取超過 0.1 秒時才重抓）。
  4. 每個級別 REPS 回；每一回裡每種做法各一次（正式跑十一種），順序每一回輪替一格（第 r 回從第 r 種開始）。
  5. 每一個迴圈開始前把起始狀態弄成一樣：L500W50 先關掉全部撐鎖與等鎖的連線、等 History list length 降到 5000 以下
     （每秒看一次，最多 120 秒；超過就照實記、照跑），再重建級別並核對，之後固定等 SETTLE（5 秒，monotonic）才開始迴圈；L0 只等 History list length。
  6. 每一次迴圈記：monotonic 的開始與結束、lk.spin2 回傳的分桶、每一次抓取的開始與結束、HTTP 狀態碼、exporter 回報的 duration 與 success、
     迴圈前後的 /proc/loadavg 與 History list length；之後記資料庫的 memory.current（超過 2.7G 就停）。

第四輪的假設（id 與 claim 逐字照任務的清單，跑正式跑之前寫定，之後不改；三個試跑 results-4-pilot*/ 都不被引用。
「慢的更新」是那一個迴圈裡上界大於 1000 微秒的那幾桶（1000–2000 以上）的筆數相加，時鐘跳動的筆不算；「慢的更新的微秒總和」是同樣那幾桶的微秒總和；
「抓取次數」是迴圈時間內完成的抓取數；「每一回」是 5 回都要成立；「5 回合計」是分子、分母各把 5 回相加之後再相除；「中位數」是 5 回的中位數；
「迴圈總時間」是用戶端用 monotonic 量的那一個更新迴圈的經過時間；pfs 那一段看 lock_latch 那一列，「多拿的次數」是那一回那種做法的
COUNT_STAR 減同一回 alone 的 COUNT_STAR，毫秒是皮秒除以 1000000000；w12 之後都是 L500W50）：
  w1-status-blocks-updates：L500W50 連續抓 engine_innodb_status 的每一回，慢的更新（超過 1000 微秒）都至少 50 筆
  w2-status-one-per-scrape：L500W50 連續抓 engine_innodb_status，5 回合計的「慢的更新筆數 ÷ 抓取次數」介於 0.5 與 1.5
  w3-status-blocked-time：L500W50 連續抓 engine_innodb_status，5 回合計的「慢的更新的微秒總和 ÷ 抓取次數」介於 700 與 3000 微秒
  w4-others-not-blocked：L500W50 的每一回，alone、http_only、連續抓 global_status、info_schema.innodb_trx、info_schema.innodb_cmp、info_schema.userstats、info_schema.tablestats 這七種做法的慢的更新筆數，都不到同一回連續抓 engine_innodb_status 的一半
  w5-status-no-trx：L0 連續抓 engine_innodb_status，5 回合計的「慢的更新筆數 ÷ 抓取次數」小於 0.2
  w6-trx-continuous-not-blocked：L500W50 連續抓 info_schema.innodb_trx，5 回合計的「慢的更新筆數 ÷ 抓取次數」小於 0.2
  w7-trx-spaced-blocks：L500W50 隔開抓 info_schema.innodb_trx（每次抓完等 0.15 秒），5 回合計的「（慢的更新筆數 − 同一級別隔開抓 global_status 的慢的更新筆數）÷ 隔開抓 info_schema.innodb_trx 的抓取次數」至少 0.5
  w8-status-spaced-blocks：L500W50 隔開抓 engine_innodb_status（每次抓完等 0.15 秒），5 回合計的「（慢的更新筆數 − 同一級別隔開抓 global_status 的慢的更新筆數）÷ 隔開抓 engine_innodb_status 的抓取次數」至少 0.5
  w9-spaced-no-trx：L0 隔開抓 info_schema.innodb_trx 與隔開抓 engine_innodb_status，各自 5 回合計的「（慢的更新筆數 − 同一級別隔開抓 global_status 的慢的更新筆數）÷ 那種做法的抓取次數」都小於 0.4
  w10-http-only-slower：L0 與 L500W50 兩個級別，http_only 的迴圈總時間中位數都比同一級別 alone 的中位數長
  w11-http-only-no-db：連續抓 exporter 首頁 20 次的前後，資料庫的 Connections 計數扣掉讀計數自己的連線之後沒有增加
  w12-latch-trx-spaced：隔開抓 info_schema.innodb_trx 的每一回，lock_latch 多拿的次數 ÷ 抓取次數都介於 0.8 與 2.0
  w13-latch-trx-continuous：連續抓 info_schema.innodb_trx 的每一回，lock_latch 多拿的次數都不超過 5
  w14-latch-status：連續抓 engine_innodb_status 與隔開抓 engine_innodb_status 的每一回，lock_latch 多拿的次數 ÷ 抓取次數都介於 0.8 與 2.0
  w15-latch-global-status：連續抓 global_status 與隔開抓 global_status 的每一回，lock_latch 多拿的次數都不超過 2
  w16-latch-wait-per-scrape：連續抓 engine_innodb_status、隔開抓 engine_innodb_status、隔開抓 info_schema.innodb_trx 三種做法，各自 5 回合計的「（SUM_TIMER_WAIT − 同一回 alone 的 SUM_TIMER_WAIT）÷ 抓取次數」都介於 0.5 與 3.0 毫秒
  w17-latch-max-wait：連續抓 engine_innodb_status、隔開抓 engine_innodb_status、隔開抓 info_schema.innodb_trx 三種做法的每一回，MAX_TIMER_WAIT 都至少 0.5 毫秒
  w18-latch-max-wait-others：alone、連續抓 global_status、隔開抓 global_status、連續抓 info_schema.innodb_trx 四種做法，各自 5 回 MAX_TIMER_WAIT 的中位數都小於 0.5 毫秒

pfs：先在 L0 做 alone、gap.info_schema.innodb_trx、gap.engine_innodb_status 各 REPS 回（這一塊沒有假設，只記錄）；
     再在 L500W50 做 alone、global_status、engine_innodb_status、info_schema.innodb_trx 與三個隔開抓的做法各 REPS 回，起始狀態同第 5 點；
     每一回開始前 TRUNCATE performance_schema.events_waits_summary_global_by_event_name，結束後讀那一列的
     COUNT_STAR、SUM_TIMER_WAIT、MAX_TIMER_WAIT（TRUNCATE 失敗就改成前後各讀一次、相減，並記下來）。
"""
import json, os, re, subprocess, sys, tempfile, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
OUTDIR = None
REPS = 5
ONLY = None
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
    elif _argv[_i] == "--methods":
        ONLY = _argv[_i + 1].split(",")
        _i += 2
    else:
        _rest.append(_argv[_i])
        _i += 1
MODE = _rest[0] if _rest else ""
RES = os.path.realpath(os.path.join(HERE, OUTDIR)) if OUTDIR else None
for _old in ("results", "results-2", "results-3", "results-3-pilot", "results-4-pilot", "results-4-pilot2"):
    if RES and RES == os.path.realpath(os.path.join(HERE, _old)):
        sys.exit(f"{_old}/ 是已經有的結果，不要寫進去")

COMPOSE4 = os.path.join(HERE, "compose-4.yml")
PROJECT = "at-mycollectors4"
HDR = "X-Prometheus-Scrape-Timeout-Seconds"
EX = "ex-all"
PORT = 22711
METHODS = ["alone", "http_only", "global_status", "engine_innodb_status", "info_schema.innodb_trx",
           "info_schema.innodb_cmp", "info_schema.userstats", "info_schema.tablestats"]
GAP_METHODS = ["gap.info_schema.innodb_trx", "gap.global_status", "gap.engine_innodb_status"]
METHODS += GAP_METHODS
PFS_METHODS = ["alone", "global_status", "engine_innodb_status", "info_schema.innodb_trx"] + GAP_METHODS
GAP = 0.15     # 隔開抓：每次抓完等幾秒再抓下一次
SETTLE = 5.0   # L500W50 重建級別之後等幾秒才開始迴圈
PFS_L0_METHODS = ["alone", "gap.info_schema.innodb_trx", "gap.engine_innodb_status"]   # pfs 的 L0 那一塊（沒有假設，只記錄）
BOUNDS = [10, 20, 30, 40, 50, 75, 100, 150, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000, 500000]
HIST_MAX, HIST_WAIT = 5000, 120   # 每個迴圈開始前等 History list length 降到這個以下，最多等幾秒
CLI_LIMIT = 2_600_000_000
DB_LIMIT = 2_700_000_000
SPIN_LO, SPIN_HI, SPIN_TARGET, SPIN_MAX_N = 2.0, 3.0, 2.5, 100_000
LOCK_NAMES = ("lock_latch", "lock_sys", "lock_mutex")   # lock_sys 那把 latch 可能的 instrument 名稱（最後一段）

DB = {"svc": "mdb-a", "profile": "a", "env": "A"}
STATE = {"env": None}


# ---------- docker ----------

def cname(svc):
    return f"{PROJECT}-{svc}-1"


def down():
    subprocess.run(["docker", "compose", "-p", PROJECT, "-f", COMPOSE4, "--profile", "a", "--profile", "p",
                    "down", "-v", "--remove-orphans"], capture_output=True, text=True)


def dc(*args, env=None):
    cmd = ["docker", "compose", "-p", PROJECT, "-f", COMPOSE4, *args]
    r = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)}\n{r.stderr}")
    return r.stdout


def sql(q, user="root", pw="rootpass", tcp=False, check=True, stdin=None, svc=None):
    cmd = ["docker", "exec", "-i", cname(svc or DB["svc"]), "mariadb", "--skip-ssl", f"-u{user}", f"-p{pw}", "-N", "-B"]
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


def cgroup_mem(svc):
    out = {}
    for k in ("memory.current", "memory.peak"):
        r = subprocess.run(["docker", "exec", cname(svc), "cat", f"/sys/fs/cgroup/{k}"], capture_output=True, text=True)
        out[k] = int(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip().isdigit() else None
    return out


def loadavg():
    try:
        with open("/proc/loadavg") as f:
            return f.read().split()[:4]
    except OSError:
        return None


# ---------- scrape ----------

def parse(text):
    succ, dur, up, build = {}, {}, None, None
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
    return succ, dur, up, build


def scrape(collect, root=False):
    """collect[] 只帶這幾個抓 /metrics；root=True 時抓首頁 /（不查資料庫），curl 指令、暫存檔與解析都和抓 collector 一樣。"""
    q = "&".join(f"collect[]={c}" for c in collect)
    url = f"http://127.0.0.1:{PORT}/" if root else f"http://127.0.0.1:{PORT}/metrics?{q}"
    fd, path = tempfile.mkstemp()
    os.close(fd)
    cmd = ["curl", "-s", "-m", "60", "-o", path, "-w", "%{http_code}", "-H", f"{HDR}: 10", url]
    t0 = time.monotonic()
    r = subprocess.run(cmd, capture_output=True, text=True)
    t1 = time.monotonic()
    with open(path, "rb") as f:
        body = f.read()
    os.unlink(path)
    succ, dur, up, build = parse(body.decode("utf-8", errors="replace"))
    return {"s": round(t0, 4), "e": round(t1, 4), "http": int(r.stdout or 0), "succ": succ, "dur": dur, "up": up,
            "build": build}


class Out:
    def __init__(self, name):
        os.makedirs(RES, exist_ok=True)
        self.f = open(os.path.join(RES, f"{name}.jsonl"), "w")
        self.name = name
        self.m0 = time.monotonic()
        self.put("meta", reps=REPS, out=OUTDIR)

    def put(self, kind, **kw):
        rec = {"round": self.name, "kind": kind, "mono": round(time.monotonic(), 4), **kw}
        self.f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self.f.flush()
        return rec

    def close(self):
        self.put("end", elapsed=round(time.monotonic() - self.m0, 2))
        self.f.close()
        print(f"== {self.name}：{time.monotonic() - self.m0:.1f} 秒（monotonic）", flush=True)


# ---------- 起停 ----------

def preflight():
    """別的 lab 容器在跑、或全套測試在跑，就不開始。"""
    r = subprocess.run(["docker", "ps", "--format", "{{.Names}}"], capture_output=True, text=True, check=True)
    others = [n for n in r.stdout.split() if n and not n.startswith(PROJECT + "-") and n != "alert-trust-docs"]
    if others:
        sys.exit(f"有別的容器在跑，不開始：{others}")
    p = subprocess.run(["pgrep", "-f", "unittest discover"], capture_output=True, text=True)
    if p.stdout.strip():
        sys.exit("全套測試在跑，不開始")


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


def up(env, instr=None):
    down()
    if env == "A":
        DB.update(svc="mdb-a", profile="a", env="A")
        dc("--profile", "a", "up", "-d")
    else:
        DB.update(svc="mdb-p", profile="p", env="P")
        e = dict(os.environ, AT4_INSTR=instr)
        dc("--profile", "p", "up", "-d", env=e)
    STATE.clear()
    STATE["env"] = env
    w = wait_ready()
    wait_http()
    print(f"環境 {env} 就緒：{w:.1f} 秒", flush=True)


def innodb_instruments():
    rows = sql("SELECT NAME, ENABLED, TIMED FROM performance_schema.setup_instruments "
               "WHERE NAME LIKE 'wait/synch/%/innodb/%' ORDER BY NAME")
    return [{"name": r[0], "enabled": r[1], "timed": r[2]} for r in rows]


def lock_sys_instrument(instr):
    for key in LOCK_NAMES:
        for x in instr:
            if x["name"].rsplit("/", 1)[-1] == key:
                return x["name"]
    return None


def env_record(out):
    ver = sql("SELECT VERSION()")[0][0]
    v = variables(["max_connections", "log_bin", "performance_schema", "innodb_buffer_pool_size",
                   "innodb_lock_wait_timeout", "innodb_flush_log_at_trx_commit", "userstat", "general_log",
                   "time_zone", "system_time_zone"])
    build = scrape(["global_status"])["build"]
    procs = sql("SELECT ROUTINE_NAME FROM information_schema.routines WHERE ROUTINE_SCHEMA='lk' ORDER BY 1")
    instr = innodb_instruments()
    cand = lock_sys_instrument(instr)
    rec = out.put("env", env=DB["env"], db_service=DB["svc"], compose=os.path.basename(COMPOSE4), version=ver,
                  variables=v, build_info=build, grants=sql("SHOW GRANTS FOR 'exporter'@'%'"),
                  routines=[r[0] for r in procs], innodb_instruments=instr, lock_sys_instrument=cand,
                  nproc=os.cpu_count())
    print(f"  {ver} userstat={v.get('userstat')} innodb instruments={len(instr)} lock_sys={cand}", flush=True)
    return rec


# ---------- 撐鎖（照第三輪） ----------

def cli_bg(script):
    subprocess.run(["docker", "exec", "-d", cname("cli"), "bash", "-c", script], check=True)


def open_holders(a, b):
    cli_bg(f"for i in $(seq {a} {b}); do "
           "{ printf 'BEGIN; UPDATE lk.t SET v = v + 1 WHERE id = %d;\\n' $i; exec sleep 3600; } "
           "| mariadb -h mdb -uwork -pworkpass --skip-ssl lk >/dev/null 2>&1 & done; wait")


def open_waiters(k):
    cli_bg(f"for i in $(seq {k}); do "
           "{ printf 'SET SESSION innodb_lock_wait_timeout = 3600; UPDATE lk.t SET v = v + 1 WHERE id = 1;\\n'; "
           "exec sleep 3600; } | mariadb -h mdb -uwork -pworkpass --skip-ssl lk >/dev/null 2>&1 & done; wait")


def lock_state():
    trx = {r[0]: int(r[1]) for r in sql("SELECT trx_state, COUNT(*) FROM information_schema.innodb_trx GROUP BY trx_state")}
    st = status(["Threads_connected", "Innodb_row_lock_current_waits", "Innodb_row_lock_waits"])
    work = int(sql("SELECT COUNT(*) FROM information_schema.processlist WHERE user='work'")[0][0])
    return trx, st, work


def engine_status_len():
    r = subprocess.run(["docker", "exec", cname(DB["svc"]), "mariadb", "--skip-ssl", "-uroot", "-prootpass", "-N", "-B", "-r", "-e",
                        "SHOW ENGINE INNODB STATUS"], capture_output=True)
    raw = r.stdout
    parts = raw.split(b"\t", 2)
    body = parts[2] if len(parts) == 3 else raw
    if body.endswith(b"\n"):
        body = body[:-1]
    m = re.search(rb"History list length (\d+)", body)
    return len(body), len(raw), int(m.group(1)) if m else None


def cli_scan(action):
    """cli 容器裡逐一看 /proc 的行程：action=kill 結束撐鎖與等鎖用的 `sleep 3600`；action=count 數還在的 work 用戶端。"""
    if action == "kill":
        body = "'sleep 3600 ') kill ${d#/proc/} 2>/dev/null;;"
    else:
        body = "'mariadb -h mdb -uwork '*) n=$((n+1));;"
    script = ("n=0; for d in /proc/[0-9]*; do c=$(tr '\\0' ' ' < $d/cmdline 2>/dev/null); "
              f"case \"$c\" in {body} esac; done; echo $n")
    r = subprocess.run(["docker", "exec", cname("cli"), "bash", "-c", script], capture_output=True, text=True)
    return int(r.stdout.strip() or -1)


def close_level():
    """關掉全部撐鎖與等鎖的連線：先結束 cli 裡的 sleep（mariadb 用戶端讀到 EOF 就結束，交易回滾）；
    10 秒後還有 work 連線就從資料庫那邊 KILL；等到 work 連線、開著的交易、cli 裡的 work 用戶端都是 0（最多 120 秒）。"""
    t0 = time.monotonic()
    cli_scan("kill")
    killed = 0
    while True:
        work = int(sql("SELECT COUNT(*) FROM information_schema.processlist WHERE user='work'")[0][0])
        trx = int(sql("SELECT COUNT(*) FROM information_schema.innodb_trx")[0][0])
        procs = cli_scan("count")
        if work == 0 and trx == 0 and procs == 0:
            ok = True
            break
        if time.monotonic() - t0 > 120:
            ok = False
            break
        if work and time.monotonic() - t0 > 10:
            ids = [r[0] for r in sql("SELECT id FROM information_schema.processlist WHERE user='work'")]
            sql(None, stdin="".join(f"KILL {i};\n" for i in ids), check=False)
            killed += len(ids)
        time.sleep(1)
    return {"ok": ok, "s": round(time.monotonic() - t0, 2), "server_killed": killed, "work": work, "trx": trx,
            "cli_procs": procs}


def wait_history():
    """每秒讀一次 History list length，降到 HIST_MAX 以下就回來；最多等 HIST_WAIT 秒，超過照實記。"""
    t0 = time.monotonic()
    reads = 0
    while True:
        h = engine_status_len()[2]
        reads += 1
        if h is not None and h < HIST_MAX:
            return {"ok": True, "s": round(time.monotonic() - t0, 2), "value": h, "reads": reads}
        if time.monotonic() - t0 > HIST_WAIT:
            return {"ok": False, "s": round(time.monotonic() - t0, 2), "value": h, "reads": reads}
        time.sleep(1)


def level(out, name, holders, waiters, tag=None, quiet=False):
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
                  history_list_length=hist, mem=mem, tag=tag)
    if not quiet or not ok:
        print(f"  {name}：ok={ok} trx={trx} status={st} work={work} engine_status={blen}B history={hist} "
              f"mem cli={mem['cli']['memory.current']} db={mem[DB['svc']]['memory.current']}", flush=True)
    if not ok:
        raise RuntimeError(f"{name} 的狀態不是預期的：{rec}")
    if (mem["cli"]["memory.current"] or 0) > CLI_LIMIT or (mem[DB["svc"]]["memory.current"] or 0) > DB_LIMIT:
        raise RuntimeError(f"{name} 記憶體接近上限，停下來：{mem}")
    return rec


# ---------- 更新迴圈 ----------

K = len(BOUNDS)
GE1MS = BOUNDS.index(1000) + 1   # 從這一桶（1000–2000）起是 1000 微秒以上
SPIN2_COLS = (["n"] + [f"c{i}" for i in range(1, K + 1)] + [f"s{i}" for i in range(1, K + 1)] +
              ["neg", "over", "max", "top20", "jumps"])


def parse_spin2(stdout):
    rows = [l.split("\t") for l in stdout.splitlines() if l.strip()]
    if len(rows) != 1 or len(rows[0]) != len(SPIN2_COLS):
        return None
    d = dict(zip(SPIN2_COLS, rows[0]))
    h = {"n": int(d["n"]), "bounds": BOUNDS, "counts": [int(d[f"c{i}"]) for i in range(1, K + 1)],
         "sums": [int(d[f"s{i}"]) for i in range(1, K + 1)], "neg": int(d["neg"]), "over": int(d["over"]),
         "max": int(d["max"]),
         "top20": [int(x) for x in d["top20"].split(",")] if d["top20"] not in ("NULL", "") else [],
         "jumps": [int(x) for x in d["jumps"].split(",")] if d["jumps"] not in ("NULL", "") else []}
    return h


def spin_once(proc, n):
    t0 = time.monotonic()
    r = subprocess.run(["docker", "exec", cname("cli"), "mariadb", "-h", "mdb", "-uwork", "-pworkpass", "--skip-ssl", "lk", "-N", "-B",
                        "-e", f"CALL lk.{proc}({n})"], capture_output=True, text=True)
    t1 = time.monotonic()
    hist = parse_spin2(r.stdout) if proc == "spin2" else None
    return t0, t1, r.returncode, r.stderr.strip()[:300], hist


def calibrate(out):
    """照第三輪：一次一次調 n 到 2.0–3.0 秒（目標 2.5，上限 100,000），再用這個 n 跑三次，三次都在範圍內才算好（最多 4 組）。"""
    n, steps, tries, capped = 20000, [], [], False
    for _ in range(8):
        t0, t1, rc, err, _h = spin_once("spin2", n)
        d = t1 - t0
        steps.append({"n": n, "s": round(d, 3), "rc": rc, "err": err})
        if rc != 0:
            raise RuntimeError(f"lk.spin2 失敗：{err}")
        if SPIN_LO <= d <= SPIN_HI or (n == SPIN_MAX_N and d < SPIN_LO):
            break
        n = min(SPIN_MAX_N, int(n * SPIN_TARGET / max(d, 0.05)))
    runs = []
    for _ in range(4):
        runs = []
        for _ in range(3):
            t0, t1, rc, err, _h = spin_once("spin2", n)
            runs.append(round(t1 - t0, 3))
        tries.append({"n": n, "runs": runs})
        if all(SPIN_LO <= x <= SPIN_HI for x in runs):
            break
        if n == SPIN_MAX_N and all(x < SPIN_LO for x in runs):
            capped = True
            break
        n = min(SPIN_MAX_N, int(n * SPIN_TARGET / sorted(runs)[1]))
    else:
        raise RuntimeError(f"lk.spin2 校正不到 2.0–3.0 秒：{tries}")
    out.put("calibrate", n=n, capped=capped, steps=steps, tries=tries, runs=runs, cond=dict(STATE))
    print(f"  spin2 n={n} 三次 {runs}", flush=True)
    return n


def compare_spin(out, n):
    """同一個 n：lk.spin 一次、lk.spin2 一次（都沒有人抓）。"""
    res = {}
    for proc in ("spin", "spin2"):
        t0, t1, rc, err, h = spin_once(proc, n)
        res[proc] = {"loop_start": round(t0, 4), "loop_end": round(t1, 4), "loop_s": round(t1 - t0, 3), "rc": rc,
                     "err": err, "hist": h}
    out.put("compare", n=n, runs=res, cond=dict(STATE))
    print(f"  同一個 n：spin {res['spin']['loop_s']}s、spin2 {res['spin2']['loop_s']}s", flush=True)


def pfs_row(name):
    rows = sql("SELECT COUNT_STAR, SUM_TIMER_WAIT, MAX_TIMER_WAIT FROM performance_schema.events_waits_summary_global_by_event_name "
               f"WHERE EVENT_NAME = '{name}'")
    if not rows:
        return None
    return {"count_star": int(rows[0][0]), "sum_timer_wait": int(rows[0][1]), "max_timer_wait": int(rows[0][2])}


def pfs_truncate():
    r = subprocess.run(["docker", "exec", cname(DB["svc"]), "mariadb", "--skip-ssl", "-uroot", "-prootpass", "-N", "-B", "-e",
                        "TRUNCATE TABLE performance_schema.events_waits_summary_global_by_event_name"],
                       capture_output=True, text=True)
    return r.returncode == 0, r.stderr.strip()[:300]


def wait_holders(holders, timeout=60):
    """撐鎖的連線都開好（RUNNING 的交易數到了）才開等鎖的連線，免得等鎖的先拿到那一列。"""
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        trx, _st, _w = lock_state()
        if trx.get("RUNNING", 0) == holders:
            break
        time.sleep(0.5)
    return round(time.monotonic() - t0, 2)


def build_level(out, lvl, tag):
    """每個迴圈開始前的起始狀態：L500W50 先關掉全部撐鎖與等鎖的連線；兩個級別都等 History list length 降到 HIST_MAX 以下；
    L500W50 再重建並核對。"""
    prep = {}
    if lvl == "L500W50":
        prep["close"] = close_level()
    prep["history_wait"] = wait_history()
    if lvl == "L500W50":
        t0 = time.monotonic()
        open_holders(1, 500)
        prep["holders_s"] = wait_holders(500)
        open_waiters(50)
        rec = level(out, "L500W50", 500, 50, tag=tag, quiet=True)
        prep["rebuild_s"] = round(time.monotonic() - t0, 2)
        la = loadavg()
        t1 = time.monotonic()
        while time.monotonic() - t1 < SETTLE:
            time.sleep(max(0.0, SETTLE - (time.monotonic() - t1)))
        prep["settle"] = {"s": round(time.monotonic() - t1, 3), "loadavg_start": la, "loadavg_end": loadavg()}
        prep["level_ok"] = rec["ok"]
    return prep


def spin_round(out, lvl, method, rep, n, pfs_name=None):
    scr, stop = [], threading.Event()
    root = method == "http_only"

    gap = method.startswith("gap.")
    coll = method[4:] if gap else method

    def worker():
        while not stop.is_set():
            r = scrape([] if root else [coll], root=root)
            scr.append({"s": r["s"], "e": r["e"], "http": r["http"],
                        "dur": None if root else r["dur"].get(f"collect.{coll}"),
                        "ok": None if root else r["succ"].get(f"collect.{coll}")})
            if gap:
                stop.wait(max(0.0, GAP - (time.monotonic() - r["e"])))

    prep = build_level(out, lvl, {"method": method, "rep": rep})
    pfs = None
    if pfs_name:
        ok, err = pfs_truncate()
        pfs = {"name": pfs_name, "truncate_ok": ok, "truncate_err": err, "before": None if ok else pfs_row(pfs_name)}
    hl0 = engine_status_len()[2]
    la0 = loadavg()
    th = None
    if method != "alone":
        th = threading.Thread(target=worker)
        th.start()
        time.sleep(0.5)
    t0, t1, rc, err, hist = spin_once("spin2", n)
    stop.set()
    if th:
        th.join()
    la1 = loadavg()
    if pfs is not None:
        pfs["after"] = pfs_row(pfs_name)
    hl1 = engine_status_len()[2]
    during = [x for x in scr if t0 <= x["e"] <= t1]
    mem = cgroup_mem(DB["svc"])
    extra = {"pfs": pfs} if pfs is not None else {}
    out.put("spin", level=lvl, method=method, rep=rep, n=n, prep=prep, loop_start=round(t0, 4), loop_end=round(t1, 4),
            loop_s=round(t1 - t0, 3), rc=rc, err=err, hist=hist, scrapes_during=len(during), scrapes=scr,
            loadavg_before=la0, loadavg_after=la1, history_before=hl0, history_after=hl1,
            after={"db_mem": mem, "history_list_length": hl1}, cond=dict(STATE), **extra)
    ge = sum(hist["counts"][GE1MS:]) if hist else None
    hw = prep["history_wait"]
    pf = f" pfs={pfs['after']}" if pfs else ""
    print(f"  {lvl} #{rep} {method}: {t1 - t0:.3f}s scrapes={len(during)} >=1ms={ge} "
          f"max={hist and hist['max']} jumps={hist and hist['neg'] + hist['over']} "
          f"history wait={hw['s']}s {hw['value']} -> {hl0}/{hl1} db={mem['memory.current']}{pf}", flush=True)
    if rc != 0 or hist is None:
        raise RuntimeError(f"lk.spin2 失敗：rc={rc} {err}")
    if (mem["memory.current"] or 0) > DB_LIMIT:
        raise RuntimeError(f"資料庫容器記憶體接近上限，停下來：{mem}")


def rounds(out, lvl, n, methods, pfs_name=None):
    k = len(methods)
    for rep in range(1, REPS + 1):
        order = [methods[(j + rep - 1) % k] for j in range(k)]
        out.put("order", level=lvl, rep=rep, order=order)
        for m in order:
            spin_round(out, lvl, m, rep, n, pfs_name)


def http_check(out):
    """首頁 / 回不回 200；抓 20 次 / 的前後讀 Connections（讀計數本身各是一條連線，後面那一次會算進去，所以扣 1）。"""
    first = scrape([], root=True)
    c0 = status(["Connections"])["Connections"]
    codes = [scrape([], root=True)["http"] for _ in range(20)]
    c1 = status(["Connections"])["Connections"]
    rec = out.put("http_check", first_http=first["http"], codes=codes, connections_before=c0, connections_after=c1,
                  increase_minus_reader=c1 - c0 - 1)
    print(f"  / 的 HTTP {first['http']}；Connections {c0} -> {c1}（扣掉讀計數的那一條：{c1 - c0 - 1}）", flush=True)
    return rec


# ---------- R16 ----------

def r16():
    up("A")
    try:
        out = Out("r16")
        env_record(out)
        STATE.update(round="r16", holders=0, waiters=0)
        level(out, "L0", 0, 0)
        http_check(out)
        n = calibrate(out)
        STATE["spin_n"] = n
        compare_spin(out, n)
        ms_ = [m for m in METHODS if not ONLY or m in ONLY]
        out.put("methods", methods=ms_, gap_s=GAP, settle_s=SETTLE)
        rounds(out, "L0", n, ms_)
        rounds(out, "L500W50", n, ms_)
        level(out, "L500W50-end", 500, 50)
        out.close()
    finally:
        down()


# ---------- 第 6 點：lock_sys 那把 latch 的 instrument ----------

def pfs():
    src = os.path.join(RES, "r16.jsonl")
    recs = [json.loads(l) for l in open(src)]
    envr = next(r for r in recs if r["kind"] == "env")
    cal = next(r for r in recs if r["kind"] == "calibrate")
    name, n = envr.get("lock_sys_instrument"), cal["n"]
    out = Out("pfs")
    if not name:
        out.put("skip", reason="setup_instruments 裡沒有 lock_sys 那把 latch 的 instrument",
                candidates=[x["name"] for x in envr["innodb_instruments"]])
        out.close()
        print("  沒有 lock_sys 的 instrument，不做", flush=True)
        return
    up("P", instr=name)
    try:
        env_record(out)
        row = next((x for x in innodb_instruments() if x["name"] == name), None)
        opened = bool(row and row["enabled"] == "YES" and row["timed"] == "YES")
        out.put("instrument", name=name, row=row, opened=opened, summary_row=pfs_row(name),
                cmdline_flag=f"--performance-schema-instrument={name}=ON")
        print(f"  instrument {name}：{row} opened={opened}", flush=True)
        if not opened:
            out.put("skip", reason="instrument 打不開")
            out.close()
            return
        STATE.update(round="pfs", holders=0, waiters=0, spin_n=n)
        level(out, "L0", 0, 0)
        out.put("methods", methods=PFS_METHODS, l0_methods=PFS_L0_METHODS, gap_s=GAP, settle_s=SETTLE)
        rounds(out, "L0", n, PFS_L0_METHODS, pfs_name=name)
        rounds(out, "L500W50", n, PFS_METHODS, pfs_name=name)
        level(out, "L500W50-end", 500, 50)
        out.close()
    finally:
        down()


# ---------- 入口 ----------

def main():
    if MODE not in ("all", "r16", "pfs", "down"):
        sys.exit(__doc__)
    if ONLY and [m for m in ONLY if m not in METHODS]:
        sys.exit(f"不認得的做法：{[m for m in ONLY if m not in METHODS]}")
    if MODE == "down":
        down()
        return
    if not RES:
        sys.exit("要給 --out <目錄>")
    preflight()
    print(f"輸出 {RES}，每個「級別 × 做法」{REPS} 回", flush=True)
    try:
        for sec, fn in (("r16", r16), ("pfs", pfs)):
            if MODE not in ("all", sec):
                continue
            try:
                fn()
            except BaseException as e:
                aborted(sec)
                down()
                sys.exit(f"{sec} 中斷（{type(e).__name__}: {e}）；紀錄已改名成 -aborted，要用全新的容器把 {sec} 整段重跑")
    finally:
        down()


def aborted(sec):
    """中斷的那一段：<段>.jsonl 改名成 <段>-aborted.jsonl（已經有就加 -2、-3…），不用在表裡。"""
    src = os.path.join(RES, f"{sec}.jsonl")
    if not os.path.exists(src):
        return
    k, dst = 1, os.path.join(RES, f"{sec}-aborted.jsonl")
    while os.path.exists(dst):
        k += 1
        dst = os.path.join(RES, f"{sec}-aborted-{k}.jsonl")
    os.rename(src, dst)
    print(f"  {src} → {dst}", flush=True)


if __name__ == "__main__":
    main()
