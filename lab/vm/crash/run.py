"""VictoriaMetrics single 寫入到查得到要多久、正常關閉與 kill -9 會丟多少：python3 run.py visible|crash。

visible：C0 暖機 90 秒 → C1 多久查得到（四組，10 分鐘以內）。
crash：C0 暖機 90 秒 → C2 正常關閉 2 回 → C3 kill -9 5 回 → C4 最後一次啟動後觀察 660 秒（30 分鐘以內）。
兩輪各自起一組容器。整輪另有一條背景執行緒每 5 秒取樣 vm 的 /metrics、vm-obs 的 up 與 vmalert-obs 的 /api/v1/alerts。
寫入一律用 POST /api/v1/import/prometheus（Content-Type: text/plain），每一次都記 HTTP 狀態碼。不呼叫 /internal/force_flush。
停掉再啟動用同一個容器（docker compose stop／docker kill 之後 docker compose start vm）。
結果寫成 results/crash-<mode>.jsonl；結束時（含中途失敗）docker compose down -v。
"""
import json, os, random, subprocess, sys, threading, time, urllib.parse, urllib.request
from email.utils import parsedate_to_datetime
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from lib import Compose, Recorder, getjson, http, metrics, wait_http, HOST

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "results")
MODE = sys.argv[1] if len(sys.argv) > 1 else "visible"
assert MODE in ("visible", "crash")
S = float(os.environ.get("SCALE", "1"))  # 縮短觀察時間用，正式跑 1
VM, VMOBS, AGENTOBS, ALERT = 20110, 20111, 20112, 20113
FLAGS = ("inmemoryDataFlushInterval", "search.latencyOffset", "retentionPeriod")
WRITE_S, EVERY = 40, 0.5
LOCK = threading.Lock()


def mark(rec, phase, **kw):
    with LOCK:
        rec.mark(phase, **kw)


def one(ms, name):
    if ms is None:
        return None
    vals = [v for (n, l), v in ms.items() if n == name]
    return vals[0] if vals else None


def label_of(ms, name):
    return next((l for (n, l) in (ms or {}) if n == name), None)


def obs_up():
    code, j = getjson(f"http://{HOST}:{VMOBS}/api/v1/query?query=" + urllib.parse.quote('up{job="victoriametrics"}'), timeout=3)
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


def snapshot():
    ms = metrics(VM)
    return {"vm_unclean": one(ms, "vm_app_prev_shutdown_unclean"),
            "vm_start_ts": one(ms, "vm_app_start_timestamp"),
            "vm_reachable": ms is not None,
            "obs_up": obs_up(), "alerts": meta_alerts()}


def sampler(rec, stop):
    while not stop.is_set():
        t = time.time()
        s = snapshot()
        with LOCK:
            rec.write(s)
        stop.wait(max(0, 5 - (time.time() - t)))


def imp(line, timeout=5):
    code, text = http(f"http://{HOST}:{VM}/api/v1/import/prometheus", data=(line + "\n").encode(),
                      headers={"Content-Type": "text/plain"}, timeout=timeout, method="POST")
    return code, (text or "")[:200]


def export(match, t_from, t_to):
    url = (f"http://{HOST}:{VM}/api/v1/export?match[]=" + urllib.parse.quote(match)
           + f"&start={t_from:.3f}&end={t_to:.3f}")
    code, body = http(url, timeout=10)
    if code != 200:
        return code, None
    out = []
    for line in body.splitlines():
        if line.strip():
            j = json.loads(line)
            out += list(zip(j["timestamps"], j["values"]))
    return code, sorted(out)


def instant(q, extra):
    url = f"http://{HOST}:{VM}/api/v1/query?" + urllib.parse.urlencode({"query": q, **extra})
    code, body = http(url, timeout=5)
    try:
        r = json.loads(body)["data"]["result"]
        return code, [float(x["value"][1]) for x in r]
    except Exception:
        return code, None


def tval(body):
    r = json.loads(body)["data"]["result"]
    if r and isinstance(r[0], dict):
        r = r[0]["value"]
    return float(r[1])


def clock():
    """容器與 host 的時間差：time() 查詢（帶 latency_offset=1ms 與不帶）與 HTTP Date 標頭（秒精度）。"""
    out = {}
    for k, extra in (("time_lo1ms_minus_host", "&latency_offset=1ms&nocache=1"), ("time_default_minus_host", "")):
        t0 = time.time()
        code, body = http(f"http://{HOST}:{VM}/api/v1/query?query=time(){extra}", timeout=5)
        t1 = time.time()
        try:
            out[k] = round(tval(body) - (t0 + t1) / 2, 2)
        except Exception:
            out[k] = f"error {code}: {(body or '')[:160]}"
    t0 = time.time()
    with urllib.request.urlopen(f"http://{HOST}:{VM}/health", timeout=5) as r:
        date = r.headers.get("Date")
    t1 = time.time()
    out["date_header_minus_host"] = round(parsedate_to_datetime(date).timestamp() - (t0 + t1) / 2, 2)
    return out


def c0(rec):
    th_t = time.time()
    ms = metrics(VM)
    fl = {f: l for (n, l) in (ms or {}) if n == "flag" for f in FLAGS if f'name="{f}"' in l}
    mark(rec, "c0-start", flags=fl, unclean=one(ms, "vm_app_prev_shutdown_unclean"),
         start_ts=one(ms, "vm_app_start_timestamp"), clock=clock())
    time.sleep(90)
    ms = metrics(VM)
    _, j = getjson(f"http://{HOST}:{ALERT}/api/v1/rules")
    groups = [{"name": g["name"], "rules": len(g["rules"]),
               "not_ok": [{"name": r.get("name"), "health": r.get("health"), "lastError": (r.get("lastError") or "")[:200]}
                          for r in g["rules"] if r.get("health") != "ok"]}
              for g in (j or {}).get("data", {}).get("groups", [])]
    versions = {"vm": label_of(ms, "vm_app_version"), "vm-obs": label_of(metrics(VMOBS), "vm_app_version"),
                "vmagent-obs": label_of(metrics(AGENTOBS), "vm_app_version"),
                "vmalert-obs": label_of(metrics(ALERT), "vm_app_version")}
    fl = {f: l for (n, l) in (ms or {}) if n == "flag" for f in FLAGS if f'name="{f}"' in l}
    mark(rec, "c0-info", versions=versions, flags=fl, unclean=one(ms, "vm_app_prev_shutdown_unclean"),
         start_ts=one(ms, "vm_app_start_timestamp"), clock=clock(), groups=groups)


# ---------- C1 ----------

def poll(check, every, limit):
    """每 every 秒呼叫 check() 直到回 True；回傳 (秒數或 None, 次數)。"""
    t0 = time.time()
    n = 0
    while time.time() - t0 < limit:
        n += 1
        if check():
            return round(time.time() - t0, 3), n
        time.sleep(every)
    return None, n


def c1(rec):
    seq = [0]

    def write(series):
        seq[0] += 1
        ts = int(time.time() * 1000)
        code, body = imp(f"{series} {seq[0]} {ts}")
        return seq[0], ts, code, body, time.time()

    # 先寫一筆讓 crash_vis{s="a"} 存在，等它在 export 看得到
    v, ts, code, body, _ = write('crash_vis{s="a"}')
    sec, n = poll(lambda: any(x[1] == v for x in (export('crash_vis{s="a"}', ts / 1000 - 5, ts / 1000 + 5)[1] or [])), 0.2, 30)
    mark(rec, "c1-seed", code=code, seen_after=sec)
    groups = [("a", 10, 0.2, 30), ("b", 10, 0.2, 30), ("c", 5, 0.2, 30), ("d", 3, 1.0, 90)]
    for g, rounds, every, limit in groups:
        mark(rec, f"c1{g}")
        for i in range(rounds):
            series = f'crash_vis_new{{r="{i}"}}' if g == "b" else 'crash_vis{s="a"}'
            v, ts, code, body, t_ack = write(series)
            if g in ("a", "b"):
                check = lambda: any(x[0] == ts and x[1] == v for x in (export(series, ts / 1000 - 5, ts / 1000 + 5)[1] or []))
            elif g == "c":
                check = lambda: v in (instant('crash_vis{s="a"}', {"latency_offset": "1ms"})[1] or [])
            else:
                check = lambda: v in (instant('crash_vis{s="a"}', {})[1] or [])
            sec, n = poll(check, every, limit)
            mark(rec, f"c1{g}-round", round=i, value=v, ts=ts, code=code, body=body, seen_after=sec, polls=n, limit=limit)
            time.sleep(1)


# ---------- C2／C3 ----------

def writer(label, out, stop):
    """每 0.5 秒寫一筆 crash_probe{round=label}；第一次連不上（狀態碼 None）時停止。"""
    seq = 0
    while not stop.is_set():
        seq += 1
        t = time.time()
        ts = int(t * 1000)
        code, body = imp(f'crash_probe{{round="{label}"}} {seq} {ts}', timeout=3)
        out.append({"seq": seq, "ts": ts, "code": code, "t_resp": round(time.time(), 3),
                    "body": body[:120] if code not in (200, 204) else ""})
        if code is None:
            return
        time.sleep(max(0, EVERY - (time.time() - t)))


def container_id(c):
    return c("ps", "-q", "vm").strip()


def inspect(cid):
    r = subprocess.run(["docker", "inspect", "-f", "{{json .State}}", cid], capture_output=True, text=True)
    try:
        st = json.loads(r.stdout)
        return {k: st.get(k) for k in ("Status", "ExitCode", "OOMKilled", "Error", "StartedAt", "FinishedAt")}
    except Exception:
        return {"error": r.stderr[:200]}


def wait_up(limit=120):
    t0 = time.time()
    while time.time() - t0 < limit:
        code, _ = http(f"http://{HOST}:{VM}/health", timeout=1)
        if code == 200:
            return round(time.time() - t0, 2)
        time.sleep(0.2)
    return None


def crash_round(rec, c, kind, label):
    cid = container_id(c)
    writes, stop = [], threading.Event()
    th = threading.Thread(target=writer, args=(label, writes, stop), daemon=True)
    mark(rec, f"{kind}-begin", round=label, cid=cid[:12])
    th.start()
    extra = random.uniform(0, 2) if kind == "c3" else 0.0
    time.sleep(WRITE_S + extra)
    t_issue = time.time()
    if kind == "c2":
        c("stop", "vm")
    else:
        subprocess.run(["docker", "kill", "-s", "KILL", cid], capture_output=True, text=True, check=True)
    t_done = time.time()
    th.join(timeout=15)
    stop.set()
    th.join(timeout=5)
    state = inspect(cid)
    t_start = time.time()
    c("start", "vm")
    t_start_done = time.time()
    up_s = wait_up()
    t_up = time.time()
    ms = metrics(VM)
    mark(rec, f"{kind}-restarted", round=label, extra_wait=round(extra, 2), t_issue=round(t_issue, 3),
         t_done=round(t_done, 3), stop_cmd_s=round(t_done - t_issue, 2), state=state,
         start_cmd_s=round(t_start_done - t_start, 2), up_after_start_cmd_s=up_s, t_up=round(t_up, 3),
         up_after_start_issue_s=round(t_up - t_start, 2),
         unclean=one(ms, "vm_app_prev_shutdown_unclean"), start_ts=one(ms, "vm_app_start_timestamp"))
    time.sleep(10)
    first_ts = writes[0]["ts"] / 1000 if writes else t_issue - 60
    code, kept = export(f'crash_probe{{round="{label}"}}', first_ts - 5, time.time() + 5)
    mark(rec, f"{kind}-result", round=label, writes=writes, export_code=code,
         kept=None if kept is None else [[t, v] for t, v in kept], t_issue=round(t_issue, 3))


def main():
    c = Compose("at-vm-crash", os.path.join(HERE, "compose.yml"))
    c.down()
    rec = Recorder(os.path.join(RES, f"crash-{MODE}.jsonl"))
    stop = threading.Event()
    th = None
    try:
        c("up", "-d", "--quiet-pull")
        for p in (VM, VMOBS, AGENTOBS, ALERT):
            wait_http(f"http://{HOST}:{p}/health")
        th = threading.Thread(target=sampler, args=(rec, stop), daemon=True)
        mark(rec, "c0-warmup", mode=MODE)
        th.start()
        c0(rec)
        if MODE == "visible":
            c1(rec)
        else:
            for i in (1, 2):
                crash_round(rec, c, "c2", f"g{i}")
                time.sleep(30)
            for i in range(1, 6):
                crash_round(rec, c, "c3", f"k{i}")
                if i < 5:
                    time.sleep(30)
            mark(rec, "c4-observe")
            time.sleep(660 * S)
            t = time.time()
            t0 = rec.t0 - 60
            obs = {}
            for q in ("vm_app_prev_shutdown_unclean", "vm_app_start_timestamp"):
                url = (f"http://{HOST}:{VMOBS}/api/v1/export?match[]=" + urllib.parse.quote(q + '{job="victoriametrics"}')
                       + f"&start={t0:.3f}&end={t + 5:.3f}")
                code, body = http(url, timeout=10)
                rows = []
                for line in (body or "").splitlines() if code == 200 else []:
                    if line.strip():
                        j = json.loads(line)
                        rows += list(zip(j["timestamps"], j["values"]))
                obs[q] = {"code": code, "samples": sorted(rows)}
            mark(rec, "c4-obs-export", **obs)
        mark(rec, "end")
    finally:
        stop.set()
        if th:
            th.join(timeout=10)
        rec.f.close()
        if os.environ.get("KEEP") != "1":
            c.down()


if __name__ == "__main__":
    main()
