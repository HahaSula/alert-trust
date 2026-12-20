"""VictoriaLogs single 的可用空間：平平地低於 20%、慢慢減少到切唯讀、再放回來。python3 run.py pilot｜free。

F0：先只起 vl 與 filler，filler 寫一個檔讓 vl 看到的可用空間約是總量的 15%，之後才起觀測的三個容器
    （觀測端的第一筆取樣就已經低於 20%）。T0 = 觀測的三個容器的 /health 都回 200。
F1：可用空間不動。pilot 固定 4 分鐘；free 一直維持到 max_over_time(vl_free_disk_space_bytes[5m] offset 1h)
    在 vm-obs 第一次有結果，再多 120 秒（上限 T0 後 70 分鐘，到了還沒有就記下來、繼續下一步）。
F2：filler 每隔一段時間多寫一個檔（pilot 每 20 秒 2MiB、上限 10 分鐘；free 每 90 秒 1MiB、上限 60 分鐘），
    直到 vl 的 vl_storage_is_read_only 是 1；唯讀後維持（pilot 90 秒、free 300 秒；不再寫檔，也不刪檔）。到上限還沒唯讀就記下來、繼續下一步。
F3：刪掉 filler 寫的所有檔，觀察（pilot 2 分鐘、free 5 分鐘）；最後停止寫入、等 10 秒，
    用 /select/logsql/query 讀回整輪寫進去的序號。

背景執行緒：寫入（每 1 秒 POST /insert/jsonline 一行 JSON，帶序號，每一筆記 HTTP 狀態碼，不重送）、
取樣（每 5 秒：vl 的 /metrics、filler 用 statvfs 看到的可用空間、vmalert-obs 的 /api/v1/alerts）、
對 vm-obs 的 instant 查詢（每 15 秒，從 T0 起：兩條新規則、對照組 LabVLReadOnlySoonNoHistory 與 LabVLReadOnlyRecent 的算式、
MetaVLReadOnly 的算式、可用空間比值、
predict_linear、歷史條件、官方 DiskRunsOutOfSpace 的算式與它大於號左邊的比值）。
F2 與 F3 的主迴圈另外每 1 秒讀一次 vl 的 vl_storage_is_read_only。vl 的 log 在最後讀一次。
vl 的 /metrics 全文在 T0、F2 開始、唯讀後維持結束時各存一份（記在 jsonl 的 f0-info、f2-begin、f2-end）。
這台機器的牆上時鐘會跳：每一筆紀錄同時記 mono（time.monotonic()）與 wall（time.time()），排程與所有「幾秒」都用 mono。
結果寫成 results/<模式>.jsonl；結束時（含中途失敗）docker compose down -v。只用標準函式庫。
正式跑（free）事先寫定的假設（id 與 claim；判定見 summarize.py 結尾的「假設的判定」表，記在 catalog/refs.d/vl-freespace.yaml）：
- g0-start-state：起始狀態：vl 是 v1.53.0、觀測的三個元件是 v1.155.0；vl 的 /metrics 有 flag{name="storage.minFreeDiskSpaceBytes", value="10000000", is_set="false"} 這一行、沒有 vl_max_disk_space_usage_bytes；vl_total_disk_space_bytes 是 209715200；T0 時可用空間除以總量在 0.14 到 0.16 之間；vmalert-obs 載入的 rule 裡 health 不是 ok 的有 0 條
- g1-low-warns：MetaVLDiskSpaceLow 在 T0 後 90 秒內 pending、420 秒內 firing，之後到刪檔之前的每一筆取樣都是 firing
- g2-flat-no-critical：F1（可用空間不由 filler 改變的那一段，至少 3600 秒）裡，MetaVLReadOnlySoon 沒有任何一筆取樣是 firing
- g2b-history-clause：T0 後 3600 秒內，MetaVLReadOnlySoon 的算式每一次查詢都沒有結果；對照組 LabVLReadOnlySoonNoHistory 在 T0 後 600 秒內至少有一筆取樣是 pending
- g3-critical-before-readonly：F2（filler 每 90 秒多寫 1MiB）裡，MetaVLReadOnlySoon 在第一次切唯讀之前 firing，而且至少早 120 秒
- g4-first-readonly-below-limit：第一次切唯讀的那一筆取樣，vl_free_disk_space_bytes 小於 10000000；它的前一筆取樣大於等於 10000000
- g5-official-blind：從 T0 到第一次切唯讀，官方 DiskRunsOutOfSpace 的算式每一次查詢都沒有結果，它大於號左邊的比值每一次都小於 0.05
- g6-readonly-429：整輪收到的 429 都落在第一次切唯讀之後、刪檔後 10 秒之前；唯讀後維持的 300 秒裡至少有 30 筆 429；429 的回應內容含有 read-only
- g7-flap-at-threshold：第一次切唯讀之後、刪檔之前，vl_storage_is_read_only 至少有一次從 1 變回 0，而且之後又變回 1（filler 這段期間沒有寫也沒有刪）
- g8-readonly-alert-fires：MetaVLReadOnly 在第一次切唯讀之後 240 秒內 firing
- g9-recent-variant-not-later：對照組 LabVLReadOnlyRecent 在第一次切唯讀之後 180 秒內 firing，而且不晚於 MetaVLReadOnly 第一次 firing
- g10-release-resolves：刪檔之後：10 秒內 vl_storage_is_read_only 變回 0、10 秒內寫入回到 2xx；MetaVLDiskSpaceLow、MetaVLReadOnlySoon、MetaVLReadOnly 都在刪檔後 150 秒內解除，之後到 F3 結束沒有再出現
- g11-no-acked-loss：整輪收到 2xx 的寫入，最後讀回時查不到的是 0 筆
"""
import json, os, re, subprocess, sys, threading, time, urllib.parse
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from lib import getjson, http, metrics, HOST

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "results")
COMPOSE = os.path.join(HERE, "compose.yml")
META = os.path.join(HERE, "..", "..", "..", "rules", "victoriametrics", "meta.yml")
PROJECT = "at-vl-freespace"
MODE = sys.argv[1] if len(sys.argv) > 1 else ""
assert MODE in ("pilot", "free"), "用法：python3 run.py pilot｜free"
VL, VMOBS, AGENTOBS, ALERT = 20160, 20161, 20162, 20163
VL_METRICS = ("vl_free_disk_space_bytes", "vl_total_disk_space_bytes", "vl_storage_is_read_only")
TARGET_RATIO = 0.15
MIB = 2 ** 20
P = {
    # F1 秒數（pilot 固定；free 是「歷史條件有結果後」再多幾秒）、F1 上限、F2 每步秒數、每步 MiB、F2 上限、唯讀後維持、F3 秒數
    "pilot": dict(f1=240, f1_cap=None, step=20, mib=2, f2_cap=600, hold=90, f3=120),
    "free": dict(f1=120, f1_cap=4200, step=90, mib=1, f2_cap=3600, hold=300, f3=300),
}[MODE]
HISTORY = "max_over_time(vl_free_disk_space_bytes[5m] offset 1h)"
FILL_DIR = "/vl/lab-fill"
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

def vl_metrics():
    ms = metrics(VL)
    if ms is None:
        return None
    out = {}
    for k in VL_METRICS:
        vals = [v for (n, l), v in ms.items() if n == k]
        out[k] = vals[0] if vals else None
    out["vl_data_size_bytes"] = {re.search(r'type="([^"]*)"', l).group(1) if 'type="' in l else l: v
                                 for (n, l), v in ms.items() if n == "vl_data_size_bytes"}
    return out


def vl_metric_lines():
    """vl 的 /metrics 原文：flag 那一行、有沒有 vl_max_disk_space_usage_bytes、名稱含 disk／space／read_only 的每一行。"""
    code, body = http(f"http://{HOST}:{VL}/metrics", timeout=3)
    lines = (body or "").splitlines()
    name = lambda l: l.split("{")[0].split(" ")[0]
    return {
        "code": code,
        "flag": [l for l in lines if l.startswith('flag{name="storage.minFreeDiskSpaceBytes"')],
        "has_max_disk_space_usage": any(name(l) == "vl_max_disk_space_usage_bytes" for l in lines if l and l[0] != "#"),
        "disk_space_readonly": [l for l in lines if l and l[0] != "#"
                                and any(s in name(l).lower() for s in ("disk", "space", "read_only"))],
        "data_size": [l for l in lines if name(l) == "vl_data_size_bytes"],
    }


def metrics_text():
    """vl 的 /metrics 全文。"""
    code, body = http(f"http://{HOST}:{VL}/metrics", timeout=5)
    return {"code": code, "text": body if code == 200 else (body or "")[:300]}


def statvfs():
    out = dc("exec", "-T", "filler", "python3", "-c",
             "import os;s=os.statvfs('/vl');print(s.f_bavail*s.f_frsize, s.f_blocks*s.f_frsize)", check=False)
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
    """從規則檔取出指定 alert 的 expr（單行或 block scalar：| 或 |-）。"""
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
        if first and first not in ("|", "|-"):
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
    q.update(rule_exprs(META, ("MetaVLDiskSpaceLow", "MetaVLReadOnlySoon")))
    q.update(rule_exprs(META, ("MetaVLReadOnly",)))
    q.update(rule_exprs(os.path.join(HERE, "rules-variants.yml"), ("LabVLReadOnlySoonNoHistory", "LabVLReadOnlyRecent")))
    q["比值 vl_free_disk_space_bytes / vl_total_disk_space_bytes"] = "vl_free_disk_space_bytes / vl_total_disk_space_bytes"
    q["predict_linear(vl_free_disk_space_bytes[6h], 4 * 3600)"] = "predict_linear(vl_free_disk_space_bytes[6h], 4 * 3600)"
    q[HISTORY] = HISTORY
    off = rule_exprs(os.path.join(HERE, "rules-official.yml"), ("DiskRunsOutOfSpace",))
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


def versions():
    out = {}
    for name, port in (("vl", VL), ("vm-obs", VMOBS), ("vmagent-obs", AGENTOBS), ("vmalert-obs", ALERT)):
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


def vl_logs():
    cid = dc("ps", "-a", "-q", "vl").strip()
    r = subprocess.run(["docker", "logs", cid], capture_output=True, text=True)
    text = (r.stdout or "") + (r.stderr or "")
    counts, ro_lines, other = {}, [], []
    n_ro = 0
    for line in text.splitlines():
        m = re.match(r"^(\S+)\t(\w+)\t", line)
        lvl = m.group(2) if m else "other"
        counts[lvl] = counts.get(lvl, 0) + 1
        low = line.lower()
        if "read-only" in low or "readonly" in low or "read only" in low:
            n_ro += 1
            if len(ro_lines) < 10:
                ro_lines.append(re.sub(r'remoteAddr: "[^"]*"; ', "", line)[:300])
        elif lvl != "info" and len(other) < 30:
            other.append(re.sub(r'remoteAddr: "[^"]*"; ', "", line)[:300])
    return {"counts": counts, "readonly_lines": n_ro, "readonly_first": ro_lines, "other_not_info": other}


def readback():
    """用 LogsQL 讀回整輪寫進去的序號（src=probe 的 stream）。"""
    q = "_stream:{src=probe} | fields seq"
    code, body = http(f"http://{HOST}:{VL}/select/logsql/query", data=urllib.parse.urlencode({"query": q}).encode(),
                      timeout=30)
    if code != 200:
        return code, None, (body or "")[:300]
    vals = []
    for line in (body or "").splitlines():
        if line.strip():
            try:
                vals.append(int(json.loads(line)["seq"]))
            except Exception:
                pass
    return code, sorted(vals), ""


def dd(name, mib):
    a = time.monotonic()
    out = dc("exec", "-T", "filler", "sh", "-c",
             f"mkdir -p {FILL_DIR} && dd if=/dev/zero of={FILL_DIR}/{name} bs=1M count={mib} 2>&1; sync", check=False)
    return a, time.monotonic(), out.strip()[-200:]


def rm_all():
    a = time.monotonic()
    out = dc("exec", "-T", "filler", "sh", "-c", f"rm -f {FILL_DIR}/fill-*; sync; ls -A {FILL_DIR}", check=False)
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
INSERT = "/insert/jsonline?_stream_fields=src&_msg_field=msg&_time_field=_time"


def write_one():
    SEQ[0] += 1
    s = SEQ[0]
    m, w = time.monotonic(), time.time()
    body = (json.dumps({"src": "probe", "msg": f"probe {s}", "seq": s}) + "\n").encode()
    code, resp = http(f"http://{HOST}:{VL}{INSERT}", data=body, headers={"Content-Type": "application/stream+json"},
                      timeout=2, method="POST")
    REC.put({"kind": "w", "seq": s, "mono": round(m, 3), "wall": round(w, 3), "code": code,
             "body": (resp or "")[:200] if not (code and 200 <= code < 300) else ""})


def sample():
    REC.put({**REC.base(), "kind": "s", "vl": vl_metrics(), "filler_free": statvfs()[0], "alerts": alerts()})


def rules_sample():
    REC.put({**REC.base(), "kind": "q", "q": {k: obs_query(v) for k, v in QUERIES.items()}})


def fast(phase):
    m = vl_metrics()
    REC.put({**REC.base(), "kind": "fast", "phase": phase, "ro": None if m is None else m["vl_storage_is_read_only"],
             "free": None if m is None else m["vl_free_disk_space_bytes"]})
    return m


def wait_health(ports, limit=120):
    end = time.monotonic() + limit
    for p in ports:
        while http(f"http://{HOST}:{p}/health", timeout=2)[0] != 200:
            if time.monotonic() > end:
                raise RuntimeError(f"timeout waiting for port {p}")
            time.sleep(0.5)


def until(m_end, every=None, phase=None):
    """等到 mono 到 m_end；every 有值時每 every 秒讀一次 vl 的唯讀狀態（記成 fast）。"""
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


def ratio(m):
    return (m["vl_free_disk_space_bytes"] / m["vl_total_disk_space_bytes"]) if m else None


# ---------- 一輪 ----------

def run():
    loops = []
    try:
        dc("up", "-d", "--quiet-pull", "vl", "filler")
        wait_health([VL])
        loops.append(Loop(1.0, write_one).start())
        loops.append(Loop(5.0, sample).start())
        REC.mark("f0-start", vl=vl_metrics(), lines=vl_metric_lines(), queries=QUERIES, params=P)
        free, total = statvfs()
        mib = max(0, round((free - TARGET_RATIO * total) / MIB))
        a, b, out = dd("fill-000", mib)
        time.sleep(2)
        m = vl_metrics()
        REC.mark("f0-filled", mono_dd_start=round(a, 3), mono_dd_end=round(b, 3), mib=mib, free_before=free, total=total,
                 filler_after=statvfs()[0], vl=m, ratio=ratio(m), out=out)
        dc("up", "-d", "--quiet-pull")
        wait_health([VMOBS, AGENTOBS, ALERT])
        t0 = REC.mark("t0")["mono"]
        loops.append(Loop(15.0, rules_sample).start())
        m = vl_metrics()
        REC.mark("f0-info", versions=versions(), vl=m, lines=vl_metric_lines(), metrics_text=metrics_text(), filler=statvfs(),
                 groups=obs_rules(), ratio=ratio(m))
        # F1
        REC.mark("f1-begin")
        if MODE == "pilot":
            until(t0 + P["f1"])
        else:
            hist = None
            while time.monotonic() < t0 + P["f1_cap"]:
                r = obs_query(HISTORY)
                if r["n"]:
                    hist = REC.mark("f1-history", result=r)["mono"]
                    break
                time.sleep(5)
            if hist is None:
                REC.mark("f1-cap")
                hist = time.monotonic() - P["f1"]
            until(hist + P["f1"])
        m = vl_metrics()
        REC.mark("f1-end", vl=m, groups=obs_rules())
        # F2
        f2 = REC.mark("f2-begin", vl=m, metrics_text=metrics_text())["mono"]
        step, ro_at, capped = 0, None, False
        while ro_at is None:
            if time.monotonic() - f2 >= P["f2_cap"]:
                capped = True
                REC.mark("f2-cap", vl=vl_metrics(), steps=step)
                break
            step += 1
            a, b, out = dd(f"fill-{step:03d}", P["mib"])
            m = vl_metrics()
            REC.mark("f2-step", step=step, mono_dd_start=round(a, 3), mono_dd_end=round(b, 3), vl=m, out=out)
            nxt = f2 + step * P["step"]
            while time.monotonic() < nxt:
                m = fast("f2")
                if m and m["vl_storage_is_read_only"] == 1:
                    ro_at = REC.mark("f2-readonly", step=step, vl=m)["mono"]
                    break
                time.sleep(1)
        hold_from = ro_at if ro_at is not None else time.monotonic()
        until(hold_from + P["hold"], every=1.0, phase="f2-hold")
        REC.mark("f2-end", vl=vl_metrics(), capped=capped, steps=step, metrics_text=metrics_text())
        # F3
        a, b, out = rm_all()
        REC.mark("f3-rm", mono_rm_start=round(a, 3), mono_rm_end=round(b, 3), out=out, filler=statvfs(), vl=vl_metrics())
        until(b + 60, every=1.0, phase="f3")
        until(b + P["f3"])
        REC.mark("f3-end", vl=vl_metrics())
        loops[0].join()
        REC.mark("writer-stopped", last_seq=SEQ[0])
        time.sleep(10)
        code, vals, err = readback()
        REC.mark("readback", code=code, values=vals, err=err, last_seq=SEQ[0], logs=vl_logs())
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
    except BaseException as e:
        REC.mark("error", error=f"{type(e).__name__}: {e}"[:1000])
        print(f"失敗：{e}", flush=True)
        rc = 1
    finally:
        REC.f.close()
        down()
    sys.exit(rc)


if __name__ == "__main__":
    main()
