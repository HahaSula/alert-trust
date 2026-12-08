"""VictoriaMetrics single 的磁碟快滿、滿了的時候：python3 run.py readonly|zero。

readonly：K0 暖機 120 秒 → K1 佔空間到門檻下約 10MB、維持 120 秒 → K2 刪檔、觀察 90 秒（12 分鐘以內）。
zero：K0 暖機 120 秒 → K3 先唯讀 30 秒再寫滿到 0、維持 120 秒、刪檔後觀察 60 秒
      → K4 在門檻以上一次寫滿到 0、維持 120 秒；容器結束時 (a) 空間仍是 0 時 start 一次、(b) 刪檔後再 start（18 分鐘以內）。
兩輪各自起一組容器。/storage 是 200MB 的 tmpfs named volume，vm 與 filler 共用；佔空間用 docker compose exec filler dd。
背景執行緒：寫入（每 1 秒一筆 disk_probe，每一筆記 HTTP 狀態碼，不重送）、取樣（每 5 秒）、
官方三條磁碟規則的算式（每 15 秒，對 vm-obs 做 instant 查詢）、佔空間與放空間前後的快速取樣（每 0.5 秒）。
時間一律用 time.time() 的截止時間控制（這台機器的 sleep 在牆上偏長，不累積誤差）。
結果寫成 results/disk-<mode>.jsonl；結束時（含中途失敗）docker compose down -v。
"""
import json, os, re, subprocess, sys, threading, time, urllib.parse, urllib.request
from email.utils import parsedate_to_datetime
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from lib import Compose, Recorder, getjson, http, metrics, wait_http, HOST

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "results")
MODE = sys.argv[1] if len(sys.argv) > 1 else "readonly"
assert MODE in ("readonly", "zero")
VM, VMOBS, AGENTOBS, ALERT = 20120, 20121, 20122, 20123
VM_METRICS = ("vm_free_disk_space_bytes", "vm_free_disk_space_limit_bytes", "vm_total_disk_space_bytes",
              "vm_storage_is_read_only", "vm_app_prev_shutdown_unclean")
BELOW = 10_000_000  # K1／K3：讓可用空間比門檻少約 10MB
LOCK = threading.Lock()
FAST_UNTIL = [0.0]
C = Compose("at-vm-disk", os.path.join(HERE, "compose.yml"))
CID = [""]


def mark(rec, phase, **kw):
    with LOCK:
        rec.mark(phase, **kw)


def put(rec, data):
    with LOCK:
        rec.write(data)


def until(t_end):
    while True:
        left = t_end - time.time()
        if left <= 0:
            return
        time.sleep(min(left, 0.5))


def one(ms, name):
    if ms is None:
        return None
    vals = [v for (n, l), v in ms.items() if n == name]
    return vals[0] if vals else None


def label_of(ms, name):
    return next((l for (n, l) in (ms or {}) if n == name), None)


# ---------- 官方規則的算式 ----------

def official_exprs():
    """從 rules-official.yml 取出三條規則的 expr（block scalar），並加上去掉最後比較的版本與分子。"""
    lines = open(os.path.join(HERE, "rules-official.yml")).read().splitlines()
    out, i = {}, 0
    while i < len(lines):
        m = re.match(r"\s*- alert: (\S+)", lines[i])
        if m:
            name = m.group(1)
            while not lines[i].strip().startswith("expr:"):
                i += 1
            ind = len(lines[i]) - len(lines[i].lstrip())
            body = []
            i += 1
            while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > ind):
                body.append(lines[i].strip())
                i += 1
            out[name] = " ".join(b for b in body if b)
            continue
        i += 1
    q = dict(out)
    q["DiskRunsOutOfSpaceIn3Days（去掉 < 3*24*3600 > 0）"] = re.sub(r"\s*<\s*3 \* 24 \* 3600 > 0$", "", out["DiskRunsOutOfSpaceIn3Days"])
    q["NodeBecomesReadonlyIn3Days（去掉 < 3*24*3600 > 0）"] = re.sub(r"\s*<\s*3 \* 24 \* 3600 > 0$", "", out["NodeBecomesReadonlyIn3Days"])
    q["NodeBecomesReadonlyIn3Days 的分子"] = "sum(vm_free_disk_space_bytes - vm_free_disk_space_limit_bytes) without(path)"
    q["DiskRunsOutOfSpace（去掉 > 0.8）"] = re.sub(r"\s*> 0\.8$", "", out["DiskRunsOutOfSpace"])
    return q


EXPRS = official_exprs()


def obs_query(q):
    code, j = getjson(f"http://{HOST}:{VMOBS}/api/v1/query?query=" + urllib.parse.quote(q), timeout=5)
    if code != 200 or not j:
        return {"code": code, "n": None, "values": None}
    r = j["data"]["result"]
    return {"code": code, "n": len(r), "values": [float(x["value"][1]) for x in r]}


def rules_loop(rec, stop):
    while not stop.is_set():
        t = time.time()
        put(rec, {"kind": "rules", "q": {k: obs_query(v) for k, v in EXPRS.items()}})
        stop.wait(max(0, 15 - (time.time() - t)))


# ---------- 取樣 ----------

def obs_vec(q):
    code, j = getjson(f"http://{HOST}:{VMOBS}/api/v1/query?query=" + urllib.parse.quote(q), timeout=3)
    if code != 200 or not j:
        return None
    r = j["data"]["result"]
    return float(r[0]["value"][1]) if r else "空"


def meta_alerts():
    code, j = getjson(f"http://{HOST}:{ALERT}/api/v1/alerts", timeout=3)
    if code != 200 or not j:
        return None
    return sorted(({"name": a["name"], "state": a["state"], "job": a.get("labels", {}).get("job", ""),
                    "activeAt": a.get("activeAt")} for a in j["data"]["alerts"]),
                  key=lambda a: (a["name"], a["job"]))


def inspect():
    r = subprocess.run(["docker", "inspect", "-f", "{{json .State}}", CID[0]], capture_output=True, text=True)
    try:
        st = json.loads(r.stdout)
        return {k: st.get(k) for k in ("Status", "ExitCode", "OOMKilled", "Error", "StartedAt", "FinishedAt")}
    except Exception:
        return {"error": r.stderr[:200]}


def statvfs():
    """filler 看到的 /storage 可用空間（bytes）。"""
    out = C("exec", "-T", "filler", "python3", "-c",
            "import os;s=os.statvfs('/storage');print(s.f_bavail*s.f_frsize, s.f_blocks*s.f_frsize)", check=False)
    try:
        a, b = out.split()
        return int(a), int(b)
    except Exception:
        return None, None


def vm_query():
    code, body = http(f"http://{HOST}:{VM}/api/v1/query?query=" + urllib.parse.quote("count(disk_probe)"), timeout=3)
    return {"code": code, "body": (body or "")[:160] if code != 200 else ""}


def snapshot():
    ms = metrics(VM)
    d = {"kind": "s", "vm": None if ms is None else {k: one(ms, k) for k in VM_METRICS}}
    d["state"] = inspect()
    d["filler_free"] = statvfs()[0]
    d["vm_query"] = vm_query()
    d["obs_up"] = obs_vec('up{job="victoriametrics"}')
    d["obs_ro"] = obs_vec('max(vm_storage_is_read_only{job="victoriametrics"})')
    d["alerts"] = meta_alerts()
    return d


def sampler(rec, stop):
    while not stop.is_set():
        t = time.time()
        s = snapshot()
        put(rec, s)
        stop.wait(max(0, 5 - (time.time() - t)))


def fast(rec, stop):
    while not stop.is_set():
        t = time.time()
        if t < FAST_UNTIL[0]:
            ms = metrics(VM)
            put(rec, {"kind": "fast", "ro": one(ms, "vm_storage_is_read_only"), "free": one(ms, "vm_free_disk_space_bytes")})
        stop.wait(max(0, 0.5 - (time.time() - t)))


def imp(line, timeout=2):
    code, text = http(f"http://{HOST}:{VM}/api/v1/import/prometheus", data=(line + "\n").encode(),
                      headers={"Content-Type": "text/plain"}, timeout=timeout, method="POST")
    return code, (text or "")[:200]


def writer(rec, stop):
    seq, nxt = 0, time.time()
    while not stop.is_set():
        seq += 1
        t = time.time()
        ts = int(t * 1000)
        code, body = imp(f"disk_probe {seq} {ts}")
        put(rec, {"kind": "w", "seq": seq, "ts": ts, "code": code, "t_resp": round(time.time(), 3),
                  "body": body if code not in (200, 204) else ""})
        nxt += 1
        while nxt < time.time():  # 回應超過 1 秒時跳過錯過的那一格，不補寫
            nxt += 1
        stop.wait(max(0, nxt - time.time()))


# ---------- 其他 ----------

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


LOG_RE = re.compile(r"^(\S+)\t(\w+)\t(.*)$")


def vm_logs(since):
    """since（epoch）之後 vm 的 log：各等級行數、非 info 的前 30 行、info 裡和唯讀／磁碟有關的行（各截短 300 字）。"""
    r = subprocess.run(["docker", "logs", "--since", f"{since:.3f}", CID[0]], capture_output=True, text=True)
    text = (r.stdout or "") + (r.stderr or "")
    counts, notinfo, ro = {}, [], []
    for line in text.splitlines():
        m = LOG_RE.match(line)
        lvl = m.group(2) if m else "other"
        counts[lvl] = counts.get(lvl, 0) + 1
        if lvl != "info" and len(notinfo) < 30:
            notinfo.append(line[:300])
        if lvl == "info" and re.search(r"read-only|readonly|free disk|disk space", line, re.I) and len(ro) < 20:
            ro.append(line[:300])
    tail = [l[:300] for l in text.splitlines()[-15:]]
    return {"counts": counts, "not_info": notinfo, "ro_info": ro, "tail": tail}


def dd(name, count_mib=None):
    """在 filler 裡寫檔；count_mib 是 None 時寫到沒有空間為止。回傳 (開始、結束時間、輸出)。"""
    cnt = f" count={count_mib}" if count_mib is not None else ""
    t0 = time.time()
    out = C("exec", "-T", "filler", "sh", "-c", f"dd if=/dev/zero of=/storage/{name} bs=1M{cnt} 2>&1; sync", check=False)
    return t0, time.time(), out.strip()[-300:]


def rm_all():
    t0 = time.time()
    out = C("exec", "-T", "filler", "sh", "-c", "rm -f /storage/fill-*; ls /storage", check=False)
    return t0, time.time(), out.strip()[-300:]


def free_now():
    ms = metrics(VM)
    return one(ms, "vm_free_disk_space_bytes"), one(ms, "vm_free_disk_space_limit_bytes")


def fill_below(rec, name):
    """可用空間佔到門檻下約 10MB（以 filler 的 statvfs 算要寫多少 MiB）。"""
    free, _ = statvfs()
    _, limit = free_now()
    target = limit - BELOW
    mib = max(0, round((free - target) / 2 ** 20))
    FAST_UNTIL[0] = time.time() + 40
    t0, t1, out = dd(name, mib)
    mark(rec, f"fill-{name}", t_dd_start=round(t0, 3), t_dd_end=round(t1, 3), mib=mib, free_before=free,
         limit=limit, free_after=statvfs()[0], out=out)
    return t1


def export(t_from, t_to):
    url = (f"http://{HOST}:{VM}/api/v1/export?match[]=" + urllib.parse.quote("disk_probe")
           + f"&start={t_from:.3f}&end={t_to:.3f}")
    code, body = http(url, timeout=15)
    if code != 200:
        return code, None
    out = []
    for line in body.splitlines():
        if line.strip():
            j = json.loads(line)
            out += [[t, v] for t, v in zip(j["timestamps"], j["values"])]
    return code, sorted(out)


def wait_up(limit=120):
    t0 = time.time()
    while time.time() - t0 < limit:
        code, _ = http(f"http://{HOST}:{VM}/health", timeout=1)
        if code == 200:
            return round(time.time() - t0, 2)
        time.sleep(0.2)
    return None


def k0(rec):
    ms = metrics(VM)
    mark(rec, "k0-start", clock=clock(), vm={k: one(ms, k) for k in VM_METRICS})
    # 兩個容器看到同一個檔案系統：filler 寫 10MiB，看 vm 的 vm_free_disk_space_bytes 少多少，再刪掉
    b0 = one(metrics(VM), "vm_free_disk_space_bytes")
    t0, t1, out = dd("fill-check", 10)
    time.sleep(2)
    b1 = one(metrics(VM), "vm_free_disk_space_bytes")
    C("exec", "-T", "filler", "rm", "-f", "/storage/fill-check")
    time.sleep(2)
    b2 = one(metrics(VM), "vm_free_disk_space_bytes")
    mark(rec, "k0-samefs", before=b0, after_write=b1, after_rm=b2, out=out)
    until(rec.t0 + 120)
    ms = metrics(VM)
    _, j = getjson(f"http://{HOST}:{ALERT}/api/v1/rules")
    groups = [{"name": g["name"], "rules": len(g["rules"]),
               "not_ok": [{"name": r.get("name"), "health": r.get("health"), "lastError": (r.get("lastError") or "")[:200]}
                          for r in g["rules"] if r.get("health") != "ok"]}
              for g in (j or {}).get("data", {}).get("groups", [])]
    versions = {"vm": label_of(ms, "vm_app_version"), "vm-obs": label_of(metrics(VMOBS), "vm_app_version"),
                "vmagent-obs": label_of(metrics(AGENTOBS), "vm_app_version"),
                "vmalert-obs": label_of(metrics(ALERT), "vm_app_version")}
    flag = next((l for (n, l) in (ms or {}) if n == "flag" and 'name="storage.minFreeDiskSpaceBytes"' in l), None)
    mark(rec, "k0-info", versions=versions, flag=flag, vm={k: one(ms, k) for k in VM_METRICS},
         filler=statvfs(), clock=clock(), groups=groups)


def readonly(rec):
    t = fill_below(rec, "fill-ro")
    mark(rec, "k1-readonly", t_filled=round(t, 3))
    until(t + 120)
    mark(rec, "k1-logs", logs=vm_logs(t - 5))
    FAST_UNTIL[0] = time.time() + 40
    t0, t1, out = rm_all()
    mark(rec, "k2-recover", t_rm_start=round(t0, 3), t_rm_end=round(t1, 3), out=out, free_after=statvfs()[0])
    until(t1 + 90)
    time.sleep(10)
    code, kept = export(rec.t0 - 10, time.time() + 5)
    mark(rec, "export", code=code, kept=kept, logs=vm_logs(t1))


def zero(rec):
    # K3：先唯讀，30 秒後寫滿
    t = fill_below(rec, "fill-k3a")
    mark(rec, "k3-readonly", t_filled=round(t, 3))
    until(t + 30)
    FAST_UNTIL[0] = time.time() + 40
    t0, t1, out = dd("fill-k3b")
    ms = metrics(VM)
    mark(rec, "k3-zero", t_dd_start=round(t0, 3), t_dd_end=round(t1, 3), out=out, filler=statvfs(),
         vm={k: one(ms, k) for k in VM_METRICS})
    until(t1 + 120)
    mark(rec, "k3-logs", state=inspect(), logs=vm_logs(t - 5))
    FAST_UNTIL[0] = time.time() + 40
    t0, t1, out = rm_all()
    mark(rec, "k3-release", t_rm_start=round(t0, 3), t_rm_end=round(t1, 3), out=out, free_after=statvfs()[0],
         state=inspect())
    until(t1 + 60)
    st = inspect()
    if st.get("Status") != "running":  # K3 裡結束了：放空間之後啟動，K4 才有東西可測
        ts = time.time()
        C("start", "vm", check=False)
        mark(rec, "k3-restart", state_before=st, up_after_s=wait_up(), t_start=round(ts, 3))
    # K4：在門檻以上、寫入正常時一次寫滿
    ms = metrics(VM)
    mark(rec, "k4-before", vm={k: one(ms, k) for k in VM_METRICS}, filler=statvfs())
    FAST_UNTIL[0] = time.time() + 60
    t0, t1, out = dd("fill-k4")
    ms = metrics(VM)
    mark(rec, "k4-zero", t_dd_start=round(t0, 3), t_dd_end=round(t1, 3), out=out, filler=statvfs(),
         vm=None if ms is None else {k: one(ms, k) for k in VM_METRICS})
    until(t1 + 120)
    st = inspect()
    mark(rec, "k4-end", state=st, logs=vm_logs(t0 - 5))
    t_fill = t1
    if st.get("Status") != "running":
        # (a) 空間還是 0：start 一次，等 30 秒
        ta = time.time()
        r = C("start", "vm", check=False)
        until(ta + 30)
        mark(rec, "k4a", t_start=round(ta, 3), start_out=r[-200:], state=inspect(), filler=statvfs(),
             health=http(f"http://{HOST}:{VM}/health", timeout=2)[0], logs=vm_logs(ta - 1))
        # (b) 刪檔，再 start
        t0, t1, out = rm_all()
        st = inspect()
        tb = time.time()
        if st.get("Status") != "running":
            C("start", "vm", check=False)
        up = wait_up()
        ms = metrics(VM)
        mark(rec, "k4b", t_rm_end=round(t1, 3), t_start=round(tb, 3), state_before=st, up_after_s=up,
             vm=None if ms is None else {k: one(ms, k) for k in VM_METRICS}, state=inspect())
        until(tb + 120)
        mark(rec, "k4b-logs", logs=vm_logs(tb - 1), state=inspect())
    else:
        t0, t1, out = rm_all()
        mark(rec, "k4-release", t_rm_end=round(t1, 3), state=inspect())
        until(t1 + 30)
    wait_up(30)
    time.sleep(10)
    code, kept = export(rec.t0 - 10, time.time() + 5)
    mark(rec, "export", code=code, kept=kept, t_fill=round(t_fill, 3))


def main():
    C.down()
    os.makedirs(RES, exist_ok=True)
    rec = Recorder(os.path.join(RES, f"disk-{MODE}.jsonl"))
    stop = threading.Event()
    ths = []
    try:
        C("up", "-d", "--quiet-pull")
        for p in (VM, VMOBS, AGENTOBS, ALERT):
            wait_http(f"http://{HOST}:{p}/health")
        CID[0] = C("ps", "-aq", "vm").strip()
        rec.t0 = time.time()
        mark(rec, "k0-warmup", mode=MODE, exprs=EXPRS)
        for f in (sampler, fast, writer, rules_loop):
            th = threading.Thread(target=f, args=(rec, stop), daemon=True)
            th.start()
            ths.append(th)
        k0(rec)
        readonly(rec) if MODE == "readonly" else zero(rec)
        mark(rec, "end")
    finally:
        stop.set()
        for th in ths:
            th.join(timeout=10)
        rec.f.close()
        C.down()


if __name__ == "__main__":
    main()
