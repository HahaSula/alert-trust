"""VictoriaMetrics single 不報錯就丟掉的資料：python3 run.py（一輪，約 15 分鐘）。

D0 暖機 90 秒 → D1 時間戳 → D2 label → D3 series 上限 → D4 觀察 420 秒 → D5 重啟後的名額。
整輪另有一條背景執行緒每 5 秒取樣 vm 的 /metrics 與 vmalert-obs 的 /api/v1/alerts。
每個動作前後各讀一次 vm 的 /metrics 算差值；判斷有沒有存進去前等 10 秒，再用 /api/v1/export。
寫入一律用 POST /api/v1/import/prometheus（Content-Type: text/plain），每一次都記 HTTP 狀態碼。
結果寫成 results/drops.jsonl；結束時（含中途失敗）docker compose down -v。
"""
import json, os, sys, threading, time, urllib.parse
from email.utils import parsedate_to_datetime
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from lib import Compose, Recorder, getjson, http, metrics, wait_http, HOST

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "results")
S = float(os.environ.get("SCALE", "1"))  # 縮短等待用，正式跑 1
VM, VMOBS, AGENTOBS, ALERT = 20100, 20101, 20102, 20103
DAY = 86400
WAIT_EXPORT = 10
SETTLE = 3  # 計數約每秒批次更新一次，讀差值前等的秒數
FLAGS = ("retentionPeriod", "futureRetention", "maxLabelsPerTimeseries", "maxLabelNameLen",
         "maxLabelValueLen", "storage.maxHourlySeries", "search.latencyOffset")
KEYWORDS = ("rows", "series", "ignored", "invalid", "dropped", "protoparser", "insert", "import")

LOCK = threading.Lock()


def interesting(name, labels):
    """動作前後差值要記的計數：名稱含 KEYWORDS 之一，或 import 路徑的 HTTP 請求／錯誤。"""
    if name.startswith(("vm_http_requests_total", "vm_http_request_errors_total")):
        return "import" in labels
    if name.endswith(("_bucket", "_sum", "_count")) or "duration" in name or name == "flag":
        return False
    return any(k in name for k in KEYWORDS)


def key(n, l):
    return n + l


def diff(a, b):
    """b − a，只留 interesting 而且有變的；任一邊連不上回 None。"""
    if a is None or b is None:
        return None
    out = {}
    for (n, l) in set(a) | set(b):
        if not interesting(n, l):
            continue
        d = b.get((n, l), 0) - a.get((n, l), 0)
        if d:
            out[key(n, l)] = round(d, 3)
    return dict(sorted(out.items()))


def pick(ms, name):
    """{labels: value}"""
    if ms is None:
        return None
    return {l: v for (n, l), v in ms.items() if n == name}


def one(ms, name):
    if ms is None:
        return None
    vals = [v for (n, l), v in ms.items() if n == name]
    return vals[0] if vals else None


def vm_state(ms):
    return {
        "ignored": pick(ms, "vm_rows_ignored_total"),
        "cur": one(ms, "vm_hourly_series_limit_current_series"),
        "max": one(ms, "vm_hourly_series_limit_max_series"),
        "dropped": one(ms, "vm_hourly_series_limit_rows_dropped_total"),
        "inserted": pick(ms, "vm_rows_inserted_total"),
        "added": one(ms, "vm_rows_added_to_storage_total"),
    }


def alerts():
    code, j = getjson(f"http://{HOST}:{ALERT}/api/v1/alerts", timeout=3)
    if code != 200 or not j:
        return None
    return sorted(({"name": a["name"], "state": a["state"], "reason": a.get("labels", {}).get("reason", "")}
                   for a in j["data"]["alerts"]), key=lambda a: (a["name"], a["reason"]))


def snapshot():
    ms = metrics(VM)
    return {"vm": None if ms is None else vm_state(ms), "alerts": alerts()}


def sampler(rec, stop):
    while not stop.is_set():
        t = time.time()
        s = snapshot()
        with LOCK:
            rec.write(s)
        stop.wait(max(0, 5 - (time.time() - t)))


def mark(rec, phase, **kw):
    with LOCK:
        rec.mark(phase, **kw)


def imp(lines):
    body = ("\n".join(lines) + "\n").encode()
    code, text = http(f"http://{HOST}:{VM}/api/v1/import/prometheus", data=body,
                      headers={"Content-Type": "text/plain"}, timeout=10, method="POST")
    return code, (text or "")[:200]


def shape(metric):
    """export 的 metric：label 數（不含 __name__）、名稱與值的最大長度、短的 label（長的只記長度）。"""
    labels = {k: v for k, v in metric.items() if k != "__name__"}
    return {"n_labels": len(labels),
            "max_name_len": max((len(k) for k in labels), default=0),
            "max_value_len": max((len(v) for v in labels.values()), default=0),
            "short": {(k if len(k) <= 20 else f"<{len(k)} 字元>"): (v if len(v) <= 20 else f"<{len(v)} 字元>")
                      for k, v in labels.items() if len(labels) <= 3 or k in ("case", "i")}}


def export(match, t_from, t_to):
    url = (f"http://{HOST}:{VM}/api/v1/export?match[]=" + urllib.parse.quote(match)
           + f"&start={t_from:.3f}&end={t_to:.3f}")
    code, body = http(url, timeout=10)
    if code != 200:
        return {"match": match, "code": code, "error": (body or "")[:200], "series": None}
    series = []
    for line in body.splitlines():
        if line.strip():
            j = json.loads(line)
            series.append({**shape(j["metric"]), "values": j["values"], "timestamps": j["timestamps"]})
    return {"match": match, "code": code, "error": None, "series": series,
            "start": round(t_from, 3), "end": round(t_to, 3)}


def query(path, params):
    url = f"http://{HOST}:{VM}{path}?" + urllib.parse.urlencode(params)
    code, body = http(url, timeout=10)
    try:
        j = json.loads(body)
        n = len(j["data"]["result"]) if j.get("status") == "success" else None
        return {"path": path, "params": params, "code": code, "status": j.get("status"), "n": n,
                "error": (j.get("error") or "")[:200]}
    except Exception:
        return {"path": path, "params": params, "code": code, "status": None, "n": None, "error": (body or "")[:200]}


def tval(body):
    """time() 查詢的值：scalar 或 vector 都接受。"""
    r = json.loads(body)["data"]["result"]
    if r and isinstance(r[0], dict):
        r = r[0]["value"]
    return float(r[1])


def clock():
    """容器與 host 的時間差：HTTP Date 標頭（秒精度）與 time() 查詢（帶 latency_offset=1ms 與不帶）。"""
    out = {}
    t0 = time.time()
    code, body = http(f"http://{HOST}:{VM}/api/v1/query?query=time()&latency_offset=1ms&nocache=1", timeout=5)
    t1 = time.time()
    try:
        out["time_lo1ms_minus_host"] = round(tval(body) - (t0 + t1) / 2, 2)
    except Exception as e:
        out["time_lo1ms_minus_host"] = f"error {code}: {(body or '')[:160]}"
    t0 = time.time()
    code, body = http(f"http://{HOST}:{VM}/api/v1/query?query=time()", timeout=5)
    t1 = time.time()
    try:
        out["time_default_minus_host"] = round(tval(body) - (t0 + t1) / 2, 2)
    except Exception as e:
        out["time_default_minus_host"] = f"error {code}: {(body or '')[:160]}"
    import urllib.request
    t0 = time.time()
    with urllib.request.urlopen(f"http://{HOST}:{VM}/health", timeout=5) as r:
        date = r.headers.get("Date")
    t1 = time.time()
    out["date_header_minus_host"] = round(parsedate_to_datetime(date).timestamp() - (t0 + t1) / 2, 2)
    return out


def flags_and_version():
    ms = metrics(VM)
    fl = {}
    ver = None
    for (n, l), _ in (ms or {}).items():
        if n == "flag":
            for f in FLAGS:
                if f'name="{f}"' in l:
                    fl[f] = l
        if n == "vm_app_version":
            ver = l
    return ms, fl, ver


def act(rec, phase, label, lines, wait=SETTLE):
    """寫一次：記狀態碼與前後 /metrics 差值（寫完等 wait 秒再讀，計數是批次更新的）。回傳 (code, 寫入時間)。"""
    before = metrics(VM)
    t = time.time()
    code, body = imp(lines)
    time.sleep(wait)
    after = metrics(VM)
    mark(rec, phase, label=label, code=code, body=body, t_write=round(t, 3), n_lines=len(lines),
         diff=diff(before, after), state_after=None if after is None else vm_state(after))
    return code, t


def group(rec, phase, items, gap=0.2):
    """一步寫多條 series（各一個請求）：每個請求記狀態碼；整步前後各讀一次 /metrics，寫完等 SETTLE 秒再讀。"""
    before = metrics(VM)
    codes = []
    t0 = time.time()
    for label, line in items:
        t = time.time()
        code, body = imp([line])
        codes.append({"label": label, "code": code, "body": body, "t_write": round(t, 3)})
        time.sleep(gap)
    t1 = time.time()
    time.sleep(SETTLE)
    after = metrics(VM)
    mark(rec, phase, writes=codes, t_first=round(t0, 3), t_last=round(t1, 3), diff=diff(before, after),
         state_before=None if before is None else vm_state(before), state_after=None if after is None else vm_state(after))


def ms_(t):
    return int(t * 1000)


def d1(rec):
    now = time.time()
    cases = [("now", 0), ("minus12h", -DAY / 2), ("minus2d", -2 * DAY), ("plus1d", DAY), ("plus3d", 3 * DAY)]
    written = []
    for name, off in cases:
        ts = now + off
        code, t = act(rec, "d1-write", name, [f'drops_ts{{case="{name}"}} 1 {ms_(ts)}'])
        written.append((name, ts))
    time.sleep(WAIT_EXPORT)
    for name, ts in written:
        mark(rec, "d1-export", label=name, ts=round(ts, 3), **export(f'drops_ts{{case="{name}"}}', ts - 60, ts + 60))
    q_inst = query("/api/v1/query", {"query": "drops_ts", "time": f"{now - 2 * DAY:.3f}"})
    q_rng = query("/api/v1/query_range", {"query": "drops_ts", "start": f"{now - 3 * DAY:.3f}",
                                          "end": f"{now - 2 * DAY:.3f}", "step": "3600"})
    mark(rec, "d1-query", instant=q_inst, range=q_rng)


def d2(rec):
    now = time.time()
    cases = []
    for n in (39, 40, 41):
        labels = ",".join(f'l{i:02d}="x"' for i in range(n))
        cases.append((f"labels{n}", f"drops_lbl{{{labels}}} {n} {ms_(now)}", "drops_lbl", n))
    for n in (256, 257):
        cases.append((f"name{n}", f'drops_lname{{case="name{n}",{"a" * n}="x"}} {n} {ms_(now)}', f'drops_lname{{case="name{n}"}}', n))
    for n in (4096, 4097):
        cases.append((f"value{n}", f'drops_lval{{case="value{n}",v="{"a" * n}"}} {n} {ms_(now)}', f'drops_lval{{case="value{n}"}}', n))
    cases.append(("nan", f'drops_nan{{case="nan"}} NaN {ms_(now)}', 'drops_nan{case="nan"}', None))
    for name, line, _, _ in cases:
        act(rec, "d2-write", name, [line])
    time.sleep(WAIT_EXPORT)
    for name, _, match, val in cases:
        mark(rec, "d2-export", label=name, value=val, **export(match, now - 60, now + 60))


def d3(rec):
    st = vm_state(metrics(VM))
    mark(rec, "d3-start", state=st)
    cur, mx = int(st["cur"]), int(st["max"])
    need = mx - cur
    now = lambda: ms_(time.time())
    group(rec, "d3-lim", [(f"lim{i}", f'drops_lim{{i="{i}"}} 1 {now()}') for i in range(need)])
    group(rec, "d3-over", [(f"over{i}", f'drops_over{{i="{i}"}} 1 {now()}') for i in range(10)])
    group(rec, "d3-lim2", [(f"lim{i}", f'drops_lim{{i="{i}"}} 2 {now()}') for i in range(need)])
    group(rec, "d3-over2", [(f"over{i}", f'drops_over{{i="{i}"}} 2 {now()}') for i in range(10)])
    mark(rec, "d3-last-write")
    time.sleep(WAIT_EXPORT)
    t = time.time()
    mark(rec, "d3-export", lim=export("drops_lim", t - 600, t + 60), over=export("drops_over", t - 600, t + 60))
    return need


def d5(rec, need):
    c = rec.compose
    before = metrics(VM)
    t = time.time()
    c("restart", "vm")
    t_cmd = time.time() - t
    wait_http(f"http://{HOST}:{VM}/health", timeout=120)
    t_up = time.time() - t
    time.sleep(2)
    st = vm_state(metrics(VM))
    mark(rec, "d5-restarted", restart_cmd_s=round(t_cmd, 1), healthy_after_s=round(t_up, 1), state=st,
         prev_state=None if before is None else vm_state(before))
    now = lambda: ms_(time.time())
    group(rec, "d5-new", [(f"new{i}", f'drops_new{{i="{i}"}} 1 {now()}') for i in range(30)])
    group(rec, "d5-lim", [(f"lim{i}", f'drops_lim{{i="{i}"}} 3 {now()}') for i in range(need)])
    time.sleep(WAIT_EXPORT)
    t = time.time()
    mark(rec, "d5-export", new=export("drops_new", t - 600, t + 60), lim=export("drops_lim", t - 1800, t + 60))


def main():
    c = Compose("at-vm-drops", os.path.join(HERE, "compose.yml"))
    c.down()
    rec = Recorder(os.path.join(RES, "drops.jsonl"))
    rec.compose = c
    stop = threading.Event()
    th = None
    try:
        c("up", "-d", "--quiet-pull")
        for p in (VM, VMOBS, AGENTOBS, ALERT):
            wait_http(f"http://{HOST}:{p}/health")
        th = threading.Thread(target=sampler, args=(rec, stop), daemon=True)
        mark(rec, "d0-warmup")
        th.start()
        ms, fl, ver = flags_and_version()
        mark(rec, "d0-start", version=ver, flags=fl, state=vm_state(ms), clock=clock())
        time.sleep(90 * S)
        ms, fl, ver = flags_and_version()
        _, rules = getjson(f"http://{HOST}:{ALERT}/api/v1/rules")
        health = [{"name": r.get("name"), "health": r.get("health"), "lastError": (r.get("lastError") or "")[:200]}
                  for g in (rules or {}).get("data", {}).get("groups", []) for r in g["rules"]]
        _, ver_obs = getjson(f"http://{HOST}:{ALERT}/api/v1/status/buildinfo")
        mark(rec, "d0-info", version=ver, flags=fl, state=vm_state(ms), clock=clock(), rules=health,
             versions={"vmagent-obs": next((l for (n, l) in (metrics(AGENTOBS) or {}) if n == "vm_app_version"), None),
                       "vmalert-obs": next((l for (n, l) in (metrics(ALERT) or {}) if n == "vm_app_version"), None),
                       "vm-obs": next((l for (n, l) in (metrics(VMOBS) or {}) if n == "vm_app_version"), None)})
        mark(rec, "d1")
        d1(rec)
        mark(rec, "d2")
        d2(rec)
        need = d3(rec)
        mark(rec, "d4-observe")
        time.sleep(420 * S)
        mark(rec, "d5")
        d5(rec, need)
        time.sleep(15)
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
