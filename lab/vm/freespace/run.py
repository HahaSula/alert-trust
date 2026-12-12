"""VictoriaMetrics single 的可用空間：平平地低於 20%、慢慢減少到切唯讀、再放回來。python3 run.py free。

F0：先只起 vm 與 filler，filler 寫一個檔讓 vm 看到的可用空間約是總量的 15%，之後才起觀測的三個容器
    （觀測端的第一筆取樣就已經低於 20%）。T0 = 觀測的三個容器的 /health 都回 200。
F1：可用空間不動，一直維持到 max_over_time(vm_free_disk_space_bytes[5m] offset 1h) 在 vm-obs 第一次有結果，再多 120 秒
    （預期 T0 後 61–63 分鐘；上限 T0 後 70 分鐘，到了還沒有就記下來、繼續下一步）。
F2：filler 每 90 秒多寫 1MiB，直到 vm 的 vm_storage_is_read_only 是 1（上限 40 分鐘，到了還沒唯讀就記下來、繼續下一步）；
    唯讀後維持 90 秒（不再寫檔）。整輪約 100 分鐘。
F3：刪掉 filler 寫的所有檔，觀察 4 分鐘；最後停止寫入、等 10 秒，用 /api/v1/export 讀回整輪的 free_probe。

背景執行緒：寫入（每 1 秒一筆 free_probe，值是序號，每一筆記 HTTP 狀態碼，不重送）、
取樣（每 5 秒：vm 的 /metrics 四個 metric、filler 看到的可用空間、vmalert-obs 的 /api/v1/alerts）、
對 vm-obs 的 instant 查詢（每 15 秒，從 T0 起：兩條新規則與對照組 LabReadOnlySoonNoHistory 的算式、可用空間比值、predict_linear、
歷史條件 max_over_time(vm_free_disk_space_bytes[5m] offset 1h)、官方三條的算式、DiskRunsOutOfSpace 大於號左邊的比值）。
vm 的 log 在最後讀一次：各等級行數，切唯讀與切回可寫的行全部留下，唯讀期間每筆寫入一行的 503 warn 只留前 3 行與總數。F2 與 F3 的主迴圈另外每 1 秒讀一次 vm 的 vm_storage_is_read_only。
這台機器的牆上時鐘會跳：每一筆紀錄同時記 mono（time.monotonic()）與 wall（time.time()），排程與所有「幾秒」都用 mono。
結果寫成 results/free.jsonl；結束時（含中途失敗）docker compose down -v。只用標準函式庫。
"""
import json, os, re, subprocess, sys, threading, time, urllib.parse, urllib.request
from email.utils import parsedate_to_datetime
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from lib import getjson, http, metrics, HOST

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "results")
COMPOSE = os.path.join(HERE, "compose.yml")
META = os.path.join(HERE, "..", "..", "..", "rules", "victoriametrics", "meta.yml")
PROJECT = "at-vm-freespace"
MODE = sys.argv[1] if len(sys.argv) > 1 else ""
assert MODE == "free", "用法：python3 run.py free"
VM, VMOBS, AGENTOBS, ALERT = 20150, 20151, 20152, 20153
VM_METRICS = ("vm_free_disk_space_bytes", "vm_free_disk_space_limit_bytes", "vm_total_disk_space_bytes",
              "vm_storage_is_read_only")
TARGET_RATIO = 0.15
F1_AFTER_S, F1_CAP_S, F2_STEP_S, F2_CAP_S, F2_HOLD_S, F3_S = 120, 4200, 90, 2400, 90, 240
HISTORY = "max_over_time(vm_free_disk_space_bytes[5m] offset 1h)"
MIB = 2 ** 20
LOCK = threading.Lock()


# ---------- docker compose ----------

def dc(*args, check=True):
    cmd = ["docker", "compose", "-p", PROJECT, "-f", COMPOSE, *args]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)}\n{r.stderr}")
    return r.stdout


def down():
    subprocess.run(["docker", "compose", "-p", PROJECT, "-f", COMPOSE, "down", "-v", "--remove-orphans"],
                   capture_output=True, text=True)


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


# ---------- 讀各元件 ----------

def vm_metrics():
    ms = metrics(VM)
    if ms is None:
        return None
    out = {}
    for k in VM_METRICS:
        vals = [v for (n, l), v in ms.items() if n == k]
        out[k] = vals[0] if vals else None
    return out


def vm_metric_lines():
    """四個 metric 與 flag 在 /metrics 裡的原始行（看 label）。"""
    code, body = http(f"http://{HOST}:{VM}/metrics", timeout=3)
    return [l for l in (body or "").splitlines()
            if l.split("{")[0].split(" ")[0] in VM_METRICS or l.startswith('flag{name="storage.minFreeDiskSpaceBytes"')]


def statvfs():
    out = dc("exec", "-T", "filler", "python3", "-c",
             "import os;s=os.statvfs('/storage');print(s.f_bavail*s.f_frsize, s.f_blocks*s.f_frsize)", check=False)
    try:
        a, b = out.split()
        return int(a), int(b)
    except Exception:
        return None, None


def alerts():
    code, j = getjson(f"http://{HOST}:{ALERT}/api/v1/alerts", timeout=3)
    if code != 200 or not j:
        return None
    return sorted(({"name": a["name"], "state": a["state"], "job": a.get("labels", {}).get("job", ""),
                    "activeAt": a.get("activeAt")} for a in j["data"]["alerts"]), key=lambda a: (a["name"], a["job"]))


def rule_exprs(path, names):
    """從規則檔取出指定 alert 的 expr（單行或 block scalar）。"""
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
            expr = first
            i += 1
        else:
            ind = len(lines[i]) - len(lines[i].lstrip())
            body = []
            i += 1
            while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > ind):
                body.append(lines[i].strip())
                i += 1
            expr = " ".join(b for b in body if b)
        if names is None or name in names:
            out[name] = expr
    return out


def queries():
    q = {}
    q.update(rule_exprs(META, ("MetaVMDiskSpaceLow", "MetaVMReadOnlySoon")))
    q["比值 vm_free_disk_space_bytes / vm_total_disk_space_bytes"] = "vm_free_disk_space_bytes / vm_total_disk_space_bytes"
    q["predict_linear(vm_free_disk_space_bytes[6h], 4 * 3600)"] = "predict_linear(vm_free_disk_space_bytes[6h], 4 * 3600)"
    q["vm_free_disk_space_limit_bytes"] = "vm_free_disk_space_limit_bytes"
    q[HISTORY] = HISTORY
    q.update(rule_exprs(os.path.join(HERE, "rules-variants.yml"), ("LabReadOnlySoonNoHistory",)))
    off = rule_exprs(os.path.join(HERE, "rules-official.yml"), None)
    q.update(off)
    q["DiskRunsOutOfSpace 的比值（去掉 > 0.8）"] = re.sub(r"\s*> 0\.8$", "", off["DiskRunsOutOfSpace"])
    return q


QUERIES = queries()


def obs_query(q):
    code, j = getjson(f"http://{HOST}:{VMOBS}/api/v1/query?query=" + urllib.parse.quote(q), timeout=5)
    if code != 200 or not j:
        return {"code": code, "n": None, "values": None}
    r = j["data"]["result"]
    return {"code": code, "n": len(r), "values": [float(x["value"][1]) for x in r],
            "labels": [{k: v for k, v in x["metric"].items() if k in ("job", "instance", "path")} for x in r][:3]}


def clock():
    out = {}
    for k, extra in (("time_lo1ms_minus_host", "&latency_offset=1ms&nocache=1"), ("time_default_minus_host", "")):
        t0 = time.time()
        code, body = http(f"http://{HOST}:{VM}/api/v1/query?query=time(){extra}", timeout=5)
        t1 = time.time()
        try:
            r = json.loads(body)["data"]["result"]
            r = r[0]["value"] if r and isinstance(r[0], dict) else r
            out[k] = round(float(r[1]) - (t0 + t1) / 2, 2)
        except Exception:
            out[k] = f"error {code}: {(body or '')[:160]}"
    try:
        t0 = time.time()
        with urllib.request.urlopen(f"http://{HOST}:{VM}/health", timeout=5) as r:
            date = r.headers.get("Date")
        t1 = time.time()
        out["date_header_minus_host"] = round(parsedate_to_datetime(date).timestamp() - (t0 + t1) / 2, 2)
    except Exception as e:
        out["date_header_minus_host"] = f"error {e}"[:160]
    return out


def versions():
    out = {}
    for name, port in (("vm", VM), ("vm-obs", VMOBS), ("vmagent-obs", AGENTOBS), ("vmalert-obs", ALERT)):
        ms = metrics(port)
        l = next((l for (n, l) in (ms or {}) if n == "vm_app_version"), "")
        out[name] = (re.search(r'short_version="([^"]+)"', l) or [None, None])[1]
    return out


def obs_rules():
    code, j = getjson(f"http://{HOST}:{ALERT}/api/v1/rules", timeout=5)
    if code != 200 or not j:
        return None
    return [{"name": g["name"], "rules": len(g["rules"]),
             "not_ok": [{"name": r.get("name"), "health": r.get("health"), "lastError": (r.get("lastError") or "")[:200]}
                        for r in g["rules"] if r.get("health") != "ok"]} for g in j["data"]["groups"]]


def vm_logs():
    cid = dc("ps", "-a", "-q", "vm").strip()
    r = subprocess.run(["docker", "logs", cid], capture_output=True, text=True)
    text = (r.stdout or "") + (r.stderr or "")
    counts, switch, rejected, other = {}, [], [], []
    n_rejected = 0
    for line in text.splitlines():
        m = re.match(r"^(\S+)\t(\w+)\t", line)
        lvl = m.group(2) if m else "other"
        counts[lvl] = counts.get(lvl, 0) + 1
        if "switching the storage" in line:  # 切唯讀、切回可寫：全部留下
            switch.append(line[:300])
        elif "the storage is in read-only mode" in line:  # 唯讀期間每筆寫入一行的 503 warn：只留前 3 行與總數
            n_rejected += 1
            if len(rejected) < 3:
                rejected.append(re.sub(r'remoteAddr: "[^"]*"; ', "", line)[:300])
        elif lvl != "info" and len(other) < 30:
            other.append(re.sub(r'remoteAddr: "[^"]*"; ', "", line)[:300])
    return {"counts": counts, "switch_lines": switch, "readonly_rejects": n_rejected, "readonly_reject_first": rejected,
            "other_not_info": other}


def export_probe():
    url = (f"http://{HOST}:{VM}/api/v1/export?match[]=" + urllib.parse.quote("free_probe")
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


def dd(name, mib):
    a = time.monotonic()
    out = dc("exec", "-T", "filler", "sh", "-c", f"dd if=/dev/zero of=/storage/{name} bs=1M count={mib} 2>&1; sync", check=False)
    return a, time.monotonic(), out.strip()[-200:]


def rm_all():
    a = time.monotonic()
    out = dc("exec", "-T", "filler", "sh", "-c", "rm -f /storage/fill-*; ls /storage", check=False)
    return a, time.monotonic(), out.strip()[-200:]


# ---------- 背景執行緒 ----------

class Loop:
    def __init__(self, every, fn):
        self.every, self.fn = every, fn
        self.stop = threading.Event()
        self.th = threading.Thread(target=self.run, daemon=True)

    def run(self):
        tick = time.monotonic()
        while not self.stop.is_set():
            self.fn()
            while tick <= time.monotonic():
                tick += self.every
            self.stop.wait(max(0, tick - time.monotonic()))

    def start(self):
        self.th.start()
        return self

    def join(self):
        self.stop.set()
        self.th.join(timeout=15)


SEQ = [0]


def write_one():
    SEQ[0] += 1
    s = SEQ[0]
    m, w = time.monotonic(), time.time()
    code, body = http(f"http://{HOST}:{VM}/api/v1/import/prometheus", data=f"free_probe {s} {int(w * 1000)}\n".encode(),
                      headers={"Content-Type": "text/plain"}, timeout=2, method="POST")
    REC.put({"kind": "w", "seq": s, "mono": round(m, 3), "wall": round(w, 3), "code": code,
             "body": (body or "")[:200] if code not in (200, 204) else ""})


def sample():
    REC.put({**REC.base(), "kind": "s", "vm": vm_metrics(), "filler_free": statvfs()[0], "alerts": alerts()})


def rules_sample():
    REC.put({**REC.base(), "kind": "q", "q": {k: obs_query(v) for k, v in QUERIES.items()}})


def fast(phase):
    m = vm_metrics()
    REC.put({**REC.base(), "kind": "fast", "phase": phase, "ro": None if m is None else m["vm_storage_is_read_only"],
             "free": None if m is None else m["vm_free_disk_space_bytes"]})
    return m


def wait_health(ports, limit=120):
    end = time.monotonic() + limit
    for p in ports:
        while http(f"http://{HOST}:{p}/health", timeout=2)[0] != 200:
            if time.monotonic() > end:
                raise RuntimeError(f"timeout waiting for port {p}")
            time.sleep(0.5)


def until(m_end, every=None, phase=None):
    """等到 mono 到 m_end；every 有值時每 every 秒讀一次 vm 的唯讀狀態（記成 fast）。回傳最後一次讀到的 metrics。"""
    last = None
    while True:
        left = m_end - time.monotonic()
        if left <= 0:
            return last
        if every:
            last = fast(phase)
            time.sleep(min(max(0, m_end - time.monotonic()), every))
        else:
            time.sleep(min(left, 0.5))


# ---------- 一輪 ----------

def run():
    loops = []
    try:
        dc("up", "-d", "--quiet-pull", "vm", "filler")
        wait_health([VM])
        loops.append(Loop(1.0, write_one).start())
        loops.append(Loop(5.0, sample).start())
        REC.mark("f0-start", vm=vm_metrics(), lines=vm_metric_lines(), clock=clock(), queries=QUERIES)
        free, total = statvfs()
        mib = max(0, round((free - TARGET_RATIO * total) / MIB))
        a, b, out = dd("fill-000", mib)
        time.sleep(2)
        m = vm_metrics()
        REC.mark("f0-filled", mono_dd_start=round(a, 3), mono_dd_end=round(b, 3), mib=mib, free_before=free, total=total,
                 filler_after=statvfs()[0], vm=m, ratio=(m["vm_free_disk_space_bytes"] / m["vm_total_disk_space_bytes"]) if m else None,
                 out=out)
        dc("up", "-d", "--quiet-pull")
        wait_health([VMOBS, AGENTOBS, ALERT])
        t0 = REC.mark("t0")["mono"]
        loops.append(Loop(15.0, rules_sample).start())
        m = vm_metrics()
        REC.mark("f0-info", versions=versions(), vm=m, lines=vm_metric_lines(), filler=statvfs(), clock=clock(),
                 groups=obs_rules(), ratio=(m["vm_free_disk_space_bytes"] / m["vm_total_disk_space_bytes"]) if m else None)
        # F1：等歷史條件的查詢第一次有結果，再 120 秒
        REC.mark("f1-begin")
        hist = None
        while time.monotonic() < t0 + F1_CAP_S:
            r = obs_query(HISTORY)
            if r["n"]:
                hist = REC.mark("f1-history", result=r)["mono"]
                break
            time.sleep(5)
        if hist is None:
            REC.mark("f1-cap")
            hist = time.monotonic() - F1_AFTER_S
        until(hist + F1_AFTER_S)
        m = vm_metrics()
        REC.mark("f1-end", vm=m, groups=obs_rules())
        # F2
        f2 = REC.mark("f2-begin", vm=m)["mono"]
        step, ro_at, capped = 0, None, False
        while ro_at is None:
            if time.monotonic() - f2 >= F2_CAP_S:
                capped = True
                REC.mark("f2-cap", vm=vm_metrics(), steps=step)
                break
            step += 1
            a, b, out = dd(f"fill-{step:03d}", 1)
            m = vm_metrics()
            REC.mark("f2-step", step=step, mono_dd_start=round(a, 3), mono_dd_end=round(b, 3), vm=m, out=out)
            nxt = f2 + step * F2_STEP_S
            while time.monotonic() < nxt:
                m = fast("f2")
                if m and m["vm_storage_is_read_only"] == 1:
                    ro_at = REC.mark("f2-readonly", step=step, vm=m)["mono"]
                    break
                time.sleep(1)
        hold_from = ro_at if ro_at is not None else time.monotonic()
        until(hold_from + F2_HOLD_S, every=1.0, phase="f2-hold")
        REC.mark("f2-end", vm=vm_metrics(), capped=capped, steps=step)
        # F3
        a, b, out = rm_all()
        REC.mark("f3-rm", mono_rm_start=round(a, 3), mono_rm_end=round(b, 3), out=out, filler=statvfs(), vm=vm_metrics())
        until(b + 60, every=1.0, phase="f3")
        until(b + F3_S)
        REC.mark("f3-end", vm=vm_metrics())
        loops[0].join()
        REC.mark("writer-stopped", last_seq=SEQ[0])
        time.sleep(10)
        code, vals = export_probe()
        REC.mark("export", code=code, values=vals, last_seq=SEQ[0], logs=vm_logs())
    finally:
        for l in loops:
            l.join()


def main():
    global REC
    os.makedirs(RES, exist_ok=True)
    down()
    REC = Rec(os.path.join(RES, f"{MODE}.jsonl"))
    REC.mark("round-begin", mode=MODE)
    rc = 0
    try:
        run()
        REC.mark("end")
    except Exception as e:
        REC.mark("error", error=str(e)[:1000])
        print(f"失敗：{e}", flush=True)
        rc = 1
    finally:
        REC.f.close()
        down()
    sys.exit(rc)


if __name__ == "__main__":
    main()
