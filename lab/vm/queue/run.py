"""vmagent 的磁碟 queue：什麼時候會少一段資料、看不看得到。python3 run.py kill|wipe|reject|nodisk|nodisk128|nodisk-rule。

kill：一組容器連做 7 回（S1、S2：SIGTERM；K1–K3：kill -9；遠端在停止前 60 秒回 503；H1、H2：kill -9，遠端一直正常）。
      每回：gate=ok 20 秒 → gate=503 60 秒（H 是 ok）→ 記檔案狀態與記憶體 → 停 vmagent → 5 秒後再記檔案狀態
      → start vmagent、gate=ok → 等 vmagent_remotewrite_pending_data_bytes 是 0 再 20 秒。7 回做完後 export 一次比對。
export 一律在最後：先停寫入、等 pending 回到 0、再等 15 秒才 export（剛寫進 vm 的資料約 3 秒後才查得到，
在寫入還在進行時 export 會把最後幾秒還查不到的寫入誤算成不見）。
wipe：W0–W3 各自一組容器：ok 20 秒 → 503 60 秒 → docker compose stop -t 30 → 檢查 metainfo.json 的
      WriterOffset − ReaderOffset > 0 → 動檔案（W0 不動、W1 刪 metainfo.json、W2 chunk 檔截成一半、
      W3 reader offset 位置的 8 byte 改成 0xFF）→ gate=ok、start（先切 ok 再啟動）→ 60 秒 → export 比對。
reject：R0 ok 60 秒 → R1 503 90 秒 → ok → 30 秒 → R2 400 90 秒 → ok → 30 秒 → R3 409 90 秒 → ok
      → R4 觀察到 R1 開始後滿 480 秒 → 等 pending 是 0 → export 比對。
nodisk（nodisk128 是同樣步驟、被測 vmagent 的 mem_limit 128m）：被測 vmagent 加 -remoteWrite.disableOnDiskQueue、
      自己 scrape 自己（5s）；ok 30 秒 → 503 300 秒 → ok 60 秒 → 等 pending 是 0 → export 比對。
nodisk-rule：和 nodisk 完全相同的步驟與秒數；在 MetaVMAgentDataDropped 加上 vmagent_remotewrite_samples_dropped_total 之後跑，
      結果另存成 results/nodisk-rule.jsonl 與 results/vmagent-nodisk-rule.log。

寫入：背景執行緒每 0.5 秒（monotonic 格子，錯過的格子跳過不補）POST /api/v1/import/prometheus 一筆
queue_probe（值是序號、時間戳是 host 的現在），每一筆記 HTTP 狀態碼（連不上記 null），不重送。
取樣：背景執行緒每 5 秒（monotonic 格子）讀被測 vmagent 的 /metrics、容器狀態、gate 的模式與 /stats、
vmalert-obs 的 /api/v1/alerts。每一筆紀錄同時記 mono（time.monotonic()）與 wall（time.time()）。
這台機器的牆上時鐘會跳，所以排程與所有「幾秒」都用 mono。
每一步開始前檢查前提；不成立就記一筆 precondition-failed、存 log、清掉容器，結束碼 2。
結果寫成 results/<輪>.jsonl 與 results/vmagent-<輪>.log；結束時（含中途失敗）docker compose down -v。只用標準函式庫。
"""
import json, os, re, subprocess, sys, threading, time, urllib.parse
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from lib import getjson, http, metrics, HOST

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "results")
COMPOSE = os.path.join(HERE, "compose.yml")
PROJECT = "at-vm-queue"
ROUND = sys.argv[1] if len(sys.argv) > 1 else ""
assert ROUND in ("kill", "wipe", "reject", "nodisk", "nodisk128", "nodisk-rule"), "用法：python3 run.py kill|wipe|reject|nodisk|nodisk128|nodisk-rule"
OUT = os.environ.get("OUT", ROUND)  # 試跑時改輸出檔名用
SCALE = float(os.environ.get("SCALE", "1"))  # 試跑時縮短步驟用，正式跑 1
SUBS = os.environ.get("SUBS", "").split(",") if os.environ.get("SUBS") else None  # 試跑時只做其中幾回（kill、wipe）
NODISK = ROUND.startswith("nodisk")
PROFILE = "nodisk" if NODISK else "main"
AGENT_SVC = "vmagent-nodisk" if NODISK else "vmagent"
ENV = dict(os.environ, AGENT_MEM="128m" if ROUND == "nodisk128" else "256m")
VM, GATE, AGENT, VMOBS, AGENTOBS, ALERT = 20140, 20141, 20142, 20143, 20144, 20145
EVERY, WRITE_EVERY = 5.0, 0.5
FLAGS = ("remoteWrite.queues", "remoteWrite.flushInterval", "remoteWrite.maxDiskUsagePerURL",
         "remoteWrite.disableOnDiskQueue", "remoteWrite.tmpDataPath", "remoteWrite.url")
GAUGES = ("vmagent_remotewrite_pending_data_bytes", "vmagent_remotewrite_pending_inmemory_blocks",
          "vm_persistentqueue_bytes_pending", "vm_persistentqueue_blocks_dropped_total",
          "vm_persistentqueue_bytes_dropped_total", "vmagent_remotewrite_packets_dropped_total",
          "vmagent_remotewrite_retries_count_total", "vmagent_remotewrite_samples_dropped_total",
          "vmagent_remotewrite_push_failures_total", "vmagent_remotewrite_queue_blocked",
          "vm_app_prev_shutdown_unclean")
LOG_WORDS = ("error|warn|fatal|panic|unclean|persistent|metainfo|chunk|corrupt|skipping|removing|rejected"
             "|re-packing|downgrading|snappy|zstd|protocol|unsupported")
LOG_RE = re.compile(LOG_WORDS, re.I)
COUNT_KEYS = ("re-sending", "rejected", "re-packing", "downgrading")  # 在所有新增的行裡數（不分大小寫），不是只在留下的樣本裡數
IP_RE = re.compile(r"\b\d{1,3}(\.\d{1,3}){3}\b")
LOCK = threading.Lock()


class PreconditionFailed(Exception):
    pass


# ---------- docker compose ----------

def dc(*args, check=True):
    cmd = ["docker", "compose", "-p", PROJECT, "-f", COMPOSE, "--profile", PROFILE, *args]
    r = subprocess.run(cmd, env=ENV, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)}\n{r.stderr}")
    return r.stdout


def down():
    subprocess.run(["docker", "compose", "-p", PROJECT, "-f", COMPOSE, "--profile", "main", "--profile", "nodisk",
                    "down", "-v", "--remove-orphans"], env=ENV, capture_output=True, text=True)


def timed(*args):
    a = time.monotonic()
    dc(*args)
    b = time.monotonic()
    return {"mono_call": round(a, 3), "mono_ret": round(b, 3), "cmd_s": round(b - a, 2)}


def agent_cid():
    return dc("ps", "-a", "-q", AGENT_SVC).strip()


def inspect():
    cid = agent_cid()
    if not cid:
        return None
    r = subprocess.run(["docker", "inspect", "-f", "{{json .State}}", cid], capture_output=True, text=True)
    try:
        st = json.loads(r.stdout)
        return {k: st.get(k) for k in ("Status", "ExitCode", "OOMKilled")}
    except Exception:
        return {"error": r.stderr[:200]}


def agent_log_lines():
    cid = agent_cid()
    r = subprocess.run(["docker", "logs", cid], capture_output=True, text=True)
    return ((r.stdout or "") + (r.stderr or "")).splitlines()


# ---------- 紀錄 ----------

class Rec:
    def __init__(self, path):
        self.f = open(path, "w")
        self.m0 = time.monotonic()

    def base(self):
        m, w = time.monotonic(), time.time()
        return {"mono": round(m, 3), "rel": round(m - self.m0, 2), "wall": round(w, 3)}

    def put(self, rec):
        with LOCK:
            self.f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self.f.flush()

    def mark(self, name, **kw):
        rec = {**self.base(), "mark": name, **kw}
        self.put(rec)
        short = {k: v for k, v in kw.items() if not isinstance(v, (dict, list))}
        print(f"[{rec['rel']:7.1f}s] == {name} {short if short else ''}", flush=True)
        return rec


REC = None


def wait(seconds):
    time.sleep(max(0.0, seconds * SCALE))


# ---------- 讀各元件 ----------

def agent_metrics():
    ms = metrics(AGENT)
    if ms is None:
        return None
    out = {}
    for g in GAUGES:
        vals = [v for (n, l), v in ms.items() if n == g]
        out[g] = sum(vals) if vals else None
    out["requests_total"] = {re.search(r'status_code="([^"]*)"', l).group(1): v for (n, l), v in ms.items()
                             if n == "vmagent_remotewrite_requests_total" and 'status_code="' in l}
    return out


def gate_stats():
    code, j = getjson(f"http://{HOST}:{GATE}/stats", timeout=3)
    return j if code == 200 else None


def set_mode(m):
    code, j = getjson(f"http://{HOST}:{GATE}/mode?set={m}", timeout=3)
    if code != 200 or not j or j.get("mode") != m:
        raise RuntimeError(f"gate mode {m} 失敗：{code} {j}")
    return REC.mark("gate", mode=m)


def obs_alerts():
    code, j = getjson(f"http://{HOST}:{ALERT}/api/v1/alerts", timeout=3)
    if code != 200 or not j:
        return None
    return sorted(({"name": a["name"], "state": a["state"], "job": a.get("labels", {}).get("job", ""),
                    "group": a.get("group", "")} for a in j["data"]["alerts"]), key=lambda a: (a["name"], a["job"]))


def snapshot():
    return {"vmagent": agent_metrics(), "state": inspect(), "gate": gate_stats(), "alerts": obs_alerts()}


HELPER_STATE = r'''
import glob, json, os
out = {"files": [], "metainfo": None}
for root, dirs, files in os.walk("/queue"):
    for f in sorted(files):
        p = os.path.join(root, f)
        out["files"].append([os.path.relpath(p, "/queue"), os.path.getsize(p)])
m = glob.glob("/queue/persistent-queue/*/metainfo.json")
if m:
    try:
        out["metainfo"] = json.load(open(m[0]))
    except Exception as e:
        out["metainfo"] = {"error": str(e)[:200]}
out["dirs"] = sorted(os.path.relpath(d, "/queue") for d in glob.glob("/queue/persistent-queue/*"))
print(json.dumps(out))
'''


def helper(script, *args):
    out = dc("exec", "-T", "helper", "python3", "-c", script, *args, check=False)
    try:
        return json.loads(out.strip().splitlines()[-1])
    except Exception:
        return {"error": out[-300:]}


def queue_state():
    return helper(HELPER_STATE)


HELPER_MUTATE = r'''
import glob, json, os, sys
act = sys.argv[1]
d = glob.glob("/queue/persistent-queue/*")[0]
mi = json.load(open(os.path.join(d, "metainfo.json")))
chunks = sorted(f for f in os.listdir(d) if len(f) == 16 and all(c in "0123456789ABCDEF" for c in f))
out = {"act": act, "dir": os.path.relpath(d, "/queue"), "metainfo": mi, "chunks_before": [[c, os.path.getsize(os.path.join(d, c))] for c in chunks]}
if act == "delete-metainfo":
    os.remove(os.path.join(d, "metainfo.json"))
elif act == "truncate-half":
    w = mi["WriterOffset"]
    c = [c for c in chunks if int(c, 16) <= w][-1]
    p = os.path.join(d, c)
    size = os.path.getsize(p)
    os.truncate(p, size // 2)
    out.update(chunk=c, chunk_start=int(c, 16), size_before=size, size_after=os.path.getsize(p),
               writer_local=w - int(c, 16), reader_local=mi["ReaderOffset"] - int(c, 16))
elif act == "corrupt-header":
    r = mi["ReaderOffset"]
    c = [c for c in chunks if int(c, 16) <= r][-1]
    p = os.path.join(d, c)
    pos = r - int(c, 16)
    with open(p, "r+b") as f:
        f.seek(pos)
        before = f.read(8)
        f.seek(pos)
        f.write(b"\xff" * 8)
        f.flush()
        os.fsync(f.fileno())
        f.seek(pos)
        after = f.read(8)
    out.update(chunk=c, chunk_start=int(c, 16), pos=pos, before=before.hex(), after=after.hex(),
               before_len=int.from_bytes(before, "big"), size=os.path.getsize(p))
print(json.dumps(out))
'''


def agent_info():
    ms = metrics(AGENT)
    fl = {}
    for (n, l), v in (ms or {}).items():
        if n == "flag":
            m = re.search(r'name="([^"]*)"', l)
            if m and m.group(1) in FLAGS:
                fl[m.group(1)] = {"value": (re.search(r'value="([^"]*)"', l) or [None, None])[1], "is_set": 'is_set="true"' in l}
    _, body = http(f"http://{HOST}:{AGENT}/flags", timeout=3)
    flag_lines = [x.strip() for x in (body or "").splitlines() if any(x.strip().startswith(f"-{f}=") for f in FLAGS)]
    vq = [v for (n, l), v in (ms or {}).items() if n == "vmagent_remotewrite_queues"]
    ver = {}
    for name, port in (("vm", VM), ("vmagent", AGENT), ("vm-obs", VMOBS), ("vmagent-obs", AGENTOBS), ("vmalert-obs", ALERT)):
        m2 = metrics(port)
        l = next((l for (n, l) in (m2 or {}) if n == "vm_app_version"), "")
        ver[name] = (re.search(r'short_version="([^"]+)"', l) or [None, None])[1]
    return {"flags": fl, "flag_lines": flag_lines, "remotewrite_queues_gauge": vq[0] if vq else None, "versions": ver}


def log_metrics():
    """被測 vmagent 的 vm_log_messages_total（level 是 error 或 warn 的每一條）。"""
    ms = metrics(AGENT)
    if ms is None:
        return None
    return {l: v for (n, l), v in ms.items() if n == "vm_log_messages_total" and re.search(r'level="(error|warn)"', l)}


def obs_rules():
    code, j = getjson(f"http://{HOST}:{ALERT}/api/v1/rules", timeout=5)
    if code != 200 or not j:
        return None
    return [{"name": g["name"], "file": g.get("file", ""), "rules": len(g["rules"]),
             "not_ok": [r.get("name") for r in g["rules"] if r.get("health") != "ok"]} for g in j["data"]["groups"]]


def official_exprs(path):
    """從照抄的官方規則檔取出每條 alert 的 expr（單行或 block scalar）。"""
    lines = open(path).read().splitlines()
    out, i = {}, 0
    while i < len(lines):
        m = re.match(r"\s*- alert: (\S+)", lines[i])
        if not m:
            i += 1
            continue
        name = m.group(1)
        i += 1
        while not lines[i].strip().startswith("expr:"):
            i += 1
        first = lines[i].split("expr:", 1)[1].strip()
        if first and first != "|":
            out[name] = first
            continue
        ind = len(lines[i]) - len(lines[i].lstrip())
        body = []
        i += 1
        while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > ind):
            body.append(lines[i].strip())
            i += 1
        out[name] = " ".join(b for b in body if b)
    return out


METRIC_RE = re.compile(r"\b((?:vm|vmagent|process|go)_[a-zA-Z0-9_]+|up)\b(?=\s*[{\[)]|\s|$)")


def obs_query(q):
    code, j = getjson(f"http://{HOST}:{VMOBS}/api/v1/query?query=" + urllib.parse.quote(q), timeout=5)
    if code != 200 or not j:
        return None
    return [{"labels": {k: v for k, v in r["metric"].items() if k in ("job", "instance", "url", "path", "level")},
             "value": r["value"][1]} for r in j["data"]["result"]]


def official_check():
    """官方 alerts-vmagent.yml 每條規則：算式本身有幾筆結果、用到的 metric 在 vm-obs 裡 job="vmagent" 有沒有 series。"""
    out = {}
    for name, expr in official_exprs(os.path.join(HERE, "rules-official-vmagent.yml")).items():
        names = sorted(set(m for m in METRIC_RE.findall(expr) if m not in ("by", "without")))
        present = {}
        for n in names:
            r = obs_query(f'count({{__name__="{n}",job="vmagent"}})')
            present[n] = bool(r)
        r = obs_query(expr)
        out[name] = {"metrics": present, "result_n": None if r is None else len(r), "result": (r or [])[:3]}
    return out


def export_probe():
    url = (f"http://{HOST}:{VM}/api/v1/export?match[]=" + urllib.parse.quote("queue_probe")
           + f"&start={time.time() - 6 * 3600:.0f}&end={time.time() + 3600:.0f}")
    code, body = http(url, timeout=20)
    if code != 200:
        return code, None
    vals = []
    for line in (body or "").splitlines():
        if line.strip():
            j = json.loads(line)
            vals += [int(v) for v in j["values"]]
    return code, vals


# ---------- 背景執行緒 ----------

class Threads:
    def __init__(self):
        self.stop = threading.Event()
        self.seq = [0]
        self.ths = []

    def start(self):
        self.stop.clear()
        self.ths = [threading.Thread(target=self.sampler, daemon=True), threading.Thread(target=self.writer, daemon=True)]
        for t in self.ths:
            t.start()

    def join(self):
        self.stop.set()
        for t in self.ths:
            t.join(timeout=15)

    def sampler(self):
        tick = time.monotonic()
        while not self.stop.is_set():
            REC.put({**REC.base(), **snapshot()})
            while tick <= time.monotonic():
                tick += EVERY
            self.stop.wait(max(0, tick - time.monotonic()))

    def writer(self):
        tick = time.monotonic()
        while not self.stop.is_set():
            self.seq[0] += 1
            s = self.seq[0]
            m, w = time.monotonic(), time.time()
            code, body = http(f"http://{HOST}:{AGENT}/api/v1/import/prometheus",
                              data=f"queue_probe {s} {int(w * 1000)}\n".encode(),
                              headers={"Content-Type": "text/plain"}, timeout=2, method="POST")
            REC.put({"kind": "w", "seq": s, "mono": round(m, 3), "wall": round(w, 3), "code": code,
                     "body": (body or "")[:160] if code not in (200, 204) else ""})
            while tick <= time.monotonic():
                tick += WRITE_EVERY
            self.stop.wait(max(0, tick - time.monotonic()))


TH = Threads()


# ---------- 共用步驟 ----------

def up():
    dc("up", "-d", "--quiet-pull")
    for p in (VM, GATE, AGENT, VMOBS, AGENTOBS, ALERT):
        path = "/stats" if p == GATE else "/health"
        end = time.monotonic() + 120
        while http(f"http://{HOST}:{p}{path}", timeout=2)[0] != 200:
            if time.monotonic() > end:
                raise RuntimeError(f"timeout waiting for port {p}")
            time.sleep(1)


def wait_agent(limit=120):
    a = time.monotonic()
    while time.monotonic() - a < limit:
        if http(f"http://{HOST}:{AGENT}/health", timeout=1)[0] == 200:
            return round(time.monotonic() - a, 2)
        time.sleep(0.2)
    return None


def wait_drained(limit=300):
    """等 vmagent_remotewrite_pending_data_bytes 是 0；回傳等了幾秒（mono），到上限回 None。"""
    a = time.monotonic()
    while time.monotonic() - a < limit:
        m = agent_metrics()
        if m and m["vmagent_remotewrite_pending_data_bytes"] == 0:
            return round(time.monotonic() - a, 1)
        time.sleep(1)
    return None


def require(cond, what, **kw):
    if not cond:
        REC.mark("precondition-failed", what=what, **kw)
        raise PreconditionFailed(what)


def new_log_lines(before):
    lines = agent_log_lines()
    new = lines[before:]
    counts, first = {}, {}
    for k in COUNT_KEYS:
        hit = [l for l in new if k in l.lower()]
        counts[k] = len(hit)
        first[k] = IP_RE.sub("<ip>", hit[0])[:400] if hit else None
    return {"new_total": len(new), "counts": counts, "first": first,
            "kept": [IP_RE.sub("<ip>", l)[:400] for l in new if LOG_RE.search(l)][:60],
            "queue_lines": [IP_RE.sub("<ip>", l)[:400] for l in new if re.search(r"persistent|metainfo|queue", l, re.I)][:40]}


SAVED_LOG = []


def save_log(section=None):
    lines = agent_log_lines()
    kept = [IP_RE.sub("<ip>", l) for l in lines if LOG_RE.search(l)]
    SAVED_LOG.append((section, len(lines), kept))


def write_log():
    total = sum(n for _, n, _ in SAVED_LOG)
    kept = sum(len(k) for _, _, k in SAVED_LOG)
    with open(os.path.join(RES, f"vmagent-{OUT}.log"), "w") as f:
        f.write(f"# 總行數 {total}，留下 {kept} 行（只留含 {LOG_WORDS} 的行，不分大小寫；IPv4 換成 <ip>）\n")
        for sec, n, k in SAVED_LOG:
            if sec:
                f.write(f"# == {sec}：總行數 {n}，留下 {len(k)} 行 ==\n")
            f.write("".join(l + "\n" for l in k))


def start_info(tag=""):
    info = agent_info()
    REC.mark("info" + tag, **info, rules=obs_rules())
    return info


def final_export(sub):
    """先停寫入與取樣，等 pending 回到 0，再等 15 秒（剛寫進 vm 的資料約 3 秒後才查得到），最後 export 一次。"""
    TH.join()
    REC.mark("writer-stopped", sub=sub, last_seq=TH.seq[0])
    dr = wait_drained(180)
    REC.mark("drained-final", sub=sub, waited_s=dr, vmagent=agent_metrics())
    time.sleep(15)
    c, vals = export_probe()
    REC.mark("export", sub=sub, code=c, values=vals, last_seq=TH.seq[0])


# ---------- 輪 kill ----------

def kill_sub(code, how, remote503):
    REC.mark("sub-begin", sub=code, how=how, remote503=remote503)
    set_mode("ok")
    wait(20)
    g0 = gate_stats()
    if remote503:
        set_mode("503")
    else:
        REC.mark("gate-stay-ok", sub=code)
    wait(60)
    g1 = gate_stats()
    if remote503:
        n503 = (g1["stats"].get("503", {}).get("requests", 0)) - (g0["stats"].get("503", {}).get("requests", 0))
        require(n503 > 0, f"{code}：503 期間 gate 沒有收到請求", gate=g1)
    else:
        require(g1["mode"] == "ok" and agent_metrics() is not None, f"{code}：gate 不是 ok 或 vmagent 讀不到", gate=g1)
    am = agent_metrics()
    pre = queue_state()
    REC.mark("pre-stop", sub=code, vmagent=am, queue=pre, gate=g1)
    if how == "sigterm":
        t = timed("stop", "-t", "30", AGENT_SVC)
    else:
        t = timed("kill", "-s", "SIGKILL", AGENT_SVC)
    st = inspect()
    REC.mark("stopped", sub=code, how=how, state=st, **t)
    require(st and st.get("Status") == "exited", f"{code}：停止後容器不是 exited", state=st)
    wait(5)
    post = queue_state()
    nlog = len(agent_log_lines())
    REC.mark("post-stop", sub=code, queue=post)
    t = timed("start", AGENT_SVC)
    set_mode("ok")
    ready = wait_agent()
    am = agent_metrics()
    REC.mark("restarted", sub=code, ready_s=ready, unclean=None if am is None else am["vm_app_prev_shutdown_unclean"],
             vmagent=am, **t)
    time.sleep(3)
    REC.mark("restart-log", sub=code, log=new_log_lines(nlog))
    dr = wait_drained()
    REC.mark("drained", sub=code, waited_s=dr, vmagent=agent_metrics())
    require(dr is not None, f"{code}：pending_data_bytes 300 秒內沒有回到 0")
    wait(20)
    REC.mark("sub-end", sub=code)


def round_kill():
    up()
    TH.start()
    start_info()
    REC.mark("queue-at-start", queue=queue_state())
    for code, how, r503 in (("S1", "sigterm", True), ("S2", "sigterm", True), ("K1", "sigkill", True),
                            ("K2", "sigkill", True), ("K3", "sigkill", True), ("H1", "sigkill", False),
                            ("H2", "sigkill", False)):
        if SUBS is None or code in SUBS:
            kill_sub(code, how, r503)
    REC.mark("final-alerts", alerts=obs_alerts())
    final_export("final")


# ---------- 輪 wipe ----------

def wipe_one(code, act):
    down()
    up()
    TH.start()
    try:
        REC.mark("sub-begin", sub=code, act=act)
        start_info(f"-{code}")
        set_mode("ok")
        wait(20)
        set_mode("503")
        wait(60)
        am = agent_metrics()
        REC.mark("pre-stop", sub=code, vmagent=am, queue=queue_state(), gate=gate_stats())
        t = timed("stop", "-t", "30", AGENT_SVC)
        st = inspect()
        REC.mark("stopped", sub=code, state=st, **t)
        require(st and st.get("Status") == "exited", f"{code}：停止後容器不是 exited", state=st)
        q = queue_state()
        mi = q.get("metainfo") or {}
        REC.mark("post-stop", sub=code, queue=q)
        require(isinstance(mi.get("WriterOffset"), int) and mi["WriterOffset"] - mi.get("ReaderOffset", 0) > 0,
                f"{code}：metainfo.json 的 WriterOffset − ReaderOffset 不大於 0", metainfo=mi)
        if act:
            res = helper(HELPER_MUTATE, act)
            REC.mark("mutated", sub=code, result=res, queue=queue_state())
            require("error" not in res, f"{code}：動檔案失敗", result=res)
            if act == "truncate-half":
                require(res["size_after"] < res["writer_local"], f"{code}：截短後沒有比 writer offset 小", result=res)
        else:
            REC.mark("mutated", sub=code, result={"act": None}, queue=q)
        nlog = len(agent_log_lines())
        set_mode("ok")  # 先切 ok 再啟動：避免啟動後第一批請求還碰到 503，讓啟動後的 log 只有和檔案有關的行
        t = timed("start", AGENT_SVC)
        ready = wait_agent()
        am = agent_metrics()
        REC.mark("restarted", sub=code, ready_s=ready, vmagent=am, **t)
        wait(60)
        REC.mark("after-60s", sub=code, vmagent=agent_metrics(), queue=queue_state(), log=new_log_lines(nlog),
                 log_metrics=log_metrics())
        final_export(code)
    finally:
        TH.join()
        save_log(code)


def round_wipe():
    for code, act in (("W0", None), ("W1", "delete-metainfo"), ("W2", "truncate-half"), ("W3", "corrupt-header")):
        if SUBS is None or code in SUBS:
            wipe_one(code, act)


# ---------- 輪 reject ----------

def round_reject():
    up()
    TH.start()
    REC.mark("sub-begin", sub="R0")
    set_mode("ok")
    wait(60)
    start_info()
    REC.mark("official-check", sub="R0", check=official_check())
    r1 = REC.mark("sub-begin", sub="R1", vmagent=agent_metrics(), gate=gate_stats())
    nlog = len(agent_log_lines())
    set_mode("503")
    wait(90)
    set_mode("ok")
    REC.mark("sub-end", sub="R1", vmagent=agent_metrics(), gate=gate_stats(), log=new_log_lines(nlog))
    require(gate_stats()["stats"].get("503", {}).get("requests", 0) > 0, "R1：503 期間 gate 沒有收到請求")
    wait(30)
    for code, mode in (("R2", "400"), ("R3", "409")):
        REC.mark("sub-begin", sub=code, vmagent=agent_metrics(), gate=gate_stats())
        nlog = len(agent_log_lines())
        set_mode(mode)
        wait(90)
        set_mode("ok")
        REC.mark("sub-end", sub=code, vmagent=agent_metrics(), gate=gate_stats(), log=new_log_lines(nlog))
        if code == "R2":
            wait(30)
    REC.mark("sub-begin", sub="R4")
    left = r1["mono"] + 480 * SCALE - time.monotonic()
    time.sleep(max(0, left))
    REC.mark("official-check", sub="R4", check=official_check())
    REC.mark("final-alerts", alerts=obs_alerts())
    final_export("R4")


# ---------- 輪 nodisk ----------

def round_nodisk():
    up()
    TH.start()
    info = start_info()
    require(info["flags"].get("remoteWrite.disableOnDiskQueue", {}).get("value") in ("true", "1"),
            "nodisk：-remoteWrite.disableOnDiskQueue 不是 true", flags=info["flags"])
    REC.mark("sub-begin", sub="N1")
    set_mode("ok")
    wait(30)
    set_mode("503")
    wait(300)
    set_mode("ok")
    wait(60)
    REC.mark("final-alerts", alerts=obs_alerts(), official_grep=official_grep())
    final_export("N1")


def official_grep():
    out = {}
    for f in ("rules-official-vmagent.yml", "rules-official-health.yml"):
        lines = open(os.path.join(HERE, f)).read().splitlines()
        out[f] = {w: sum(1 for l in lines if w in l) for w in ("samples_dropped", "push_failures", "queue_blocked")}
    return out


def main():
    global REC
    os.makedirs(RES, exist_ok=True)
    down()
    REC = Rec(os.path.join(RES, f"{OUT}.jsonl"))
    REC.mark("round-begin", round=ROUND, scale=SCALE, agent_mem=ENV["AGENT_MEM"])
    rc = 0
    try:
        {"kill": round_kill, "wipe": round_wipe, "reject": round_reject,
         "nodisk": round_nodisk, "nodisk128": round_nodisk, "nodisk-rule": round_nodisk}[ROUND]()
        REC.mark("end")
    except PreconditionFailed as e:
        print(f"前提不成立：{e}", flush=True)
        rc = 2
    except Exception as e:
        REC.mark("error", error=str(e)[:1000])
        print(f"失敗：{e}", flush=True)
        rc = 1
    finally:
        TH.join()
        if ROUND != "wipe":
            try:
                save_log()
            except Exception:
                pass
        write_log()
        REC.f.close()
        down()
    sys.exit(rc)


if __name__ == "__main__":
    main()
