"""vmalert 的狀態寫回與重啟還原：python3 run.py a|b|c。

每輪先做 R0：暖機到 vmalert-main 的 LabAlways firing 之後再取樣 30 秒（最多 360 秒）。
a：R0 → R1：vm-state 正常時重啟 vmalert-main（stop，等 20 秒，start），之後觀察 150 秒。
b：R0 → R2：停 vm-state 150 秒（不重啟 vmalert），啟動後觀察 150 秒。
c：R0 → R3：停 vm-state，30 秒後 vmalert-main stop、等 20 秒、start；vm-state 一共停 240 秒才啟動，之後觀察 120 秒。
每 5 秒取樣一次，寫成 results/state-<輪>.jsonl；b、c 輪末另用 /api/v1/export 讀 vm-state 的原始樣本時間戳；輪末把 vmalert-main 的 log 篩過後存成 results/vmalert-main-<輪>.log。
三輪分開跑（每輪 12 分鐘以內），結束時（含中途失敗）docker compose down -v。
"""
import json, os, re, sys, time, urllib.parse
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from lib import Compose, Recorder, getjson, http, metrics, msum, wait_http, HOST

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "results")
MODE = sys.argv[1] if len(sys.argv) > 1 else "a"
assert MODE in ("a", "b", "c")
S = float(os.environ.get("SCALE", "1"))  # 縮短時間用，正式跑 1
DATA, STATE, AGENT, MAIN, OBS, AM = 20080, 20081, 20082, 20083, 20084, 20085
ALERT = "LabAlways"
LOG_RE = re.compile(r"restor|remote|error|warn|fail", re.I)


def main_alerts():
    """vmalert-main 上 LabAlways 的 [{state, activeAt}]；連不上回 None。"""
    code, j = getjson(f"http://{HOST}:{MAIN}/api/v1/alerts", timeout=3)
    if code != 200 or not j:
        return None
    return [{"state": a["state"], "activeAt": a.get("activeAt")} for a in j["data"]["alerts"] if a["name"] == ALERT]


def obs_alerts():
    code, j = getjson(f"http://{HOST}:{OBS}/api/v1/alerts", timeout=3)
    if code != 200 or not j:
        return None
    return sorted(({"name": a["name"], "state": a["state"], "job": a.get("labels", {}).get("job", "")}
                   for a in j["data"]["alerts"] if a["name"].startswith("Meta")),
                  key=lambda a: (a["name"], a["job"]))


def am_list():
    """Alertmanager active 清單：[{key: "alertname|job", startsAt}]；連不上回 None。"""
    code, j = getjson(f"http://{HOST}:{AM}/api/v2/alerts?active=true&silenced=false&inhibited=false", timeout=3)
    if code != 200 or j is None:
        return None
    return sorted(({"key": f'{a["labels"].get("alertname")}|{a["labels"].get("job", "")}',
                    "startsAt": a.get("startsAt")} for a in j), key=lambda a: a["key"])


def query(port, q, t=None):
    """即時查詢：[{metric, value}]；連不上或失敗回 None。"""
    url = f"http://{HOST}:{port}/api/v1/query?query=" + urllib.parse.quote(q)
    if t is not None:
        url += f"&time={t}"
    code, j = getjson(url, timeout=3)
    try:
        return [{"metric": r["metric"], "value": float(r["value"][1])} for r in j["data"]["result"]]
    except Exception:
        return None


def snapshot():
    m = metrics(MAIN)
    rw = None if m is None else {f"{n}{l}": v for (n, l), v in sorted(m.items()) if n.startswith("vmalert_remotewrite_") and not n.endswith("_bucket")}
    restore = None if m is None else {f"{n}{l}": v for (n, l), v in sorted(m.items()) if "restore" in n}
    err_rate = query(DATA, "sum by (job) (rate(vmalert_remotewrite_errors_total[2m]))")
    return {
        "main_alerts": main_alerts(),
        "main_rw": rw,
        "main_restore_metrics": restore,
        "main_iteration_total": msum(m, "vmalert_iteration_total"),
        "main_alerts_firing": msum(m, "vmalert_alerts_firing"),
        "main_alerts_pending": msum(m, "vmalert_alerts_pending"),
        "obs_alerts": obs_alerts(),
        "rw_err_rate": None if err_rate is None else {r["metric"].get("job", ""): r["value"] for r in err_rate},
        "am": am_list(),
        "state_for_state": query(STATE, f'ALERTS_FOR_STATE{{alertname="{ALERT}"}}'),
        "state_alerts": query(STATE, f'ALERTS{{alertname="{ALERT}"}}'),
    }


def label_of(ms, name):
    if ms is None:
        return None
    for (n, l), _ in ms.items():
        if n == name:
            return l
    return None


def r0_info():
    versions = {
        "vm-data": label_of(metrics(DATA), "vm_app_version"),
        "vm-state": label_of(metrics(STATE), "vm_app_version"),
        "vmagent": label_of(metrics(AGENT), "vm_app_version"),
        "vmalert-main": label_of(metrics(MAIN), "vm_app_version"),
        "vmalert-observer": label_of(metrics(OBS), "vm_app_version"),
        "alertmanager": label_of(metrics(AM), "alertmanager_build_info"),
    }
    _, j = getjson(f"http://{HOST}:{OBS}/api/v1/rules")
    groups = []
    for g in (j or {}).get("data", {}).get("groups", []):
        groups.append({"name": g["name"], "rules": len(g["rules"]),
                       "not_ok": [{"name": r.get("name"), "health": r.get("health"),
                                   "lastError": (r.get("lastError") or "")[:200]}
                                  for r in g["rules"] if r.get("health") != "ok"]})
    # vmalert-main 的 remoteWrite／remoteRead／rule 相關旗標（/flags 是 -flag=value 一行一個）
    _, body = http(f"http://{HOST}:{MAIN}/flags")
    flags = [l.strip() for l in (body or "").splitlines()
             if re.match(r"-(remoteWrite|remoteRead|rule\.)", l.strip())]
    return {"versions": versions, "observer_groups": groups, "main_flags": flags}


def r0(rec):
    """暖機到 LabAlways firing 之後再 30 秒；最多 360 秒。"""
    rec.mark("r0-warmup", mode=MODE)
    end = time.time() + 360 * S
    fired = None
    while time.time() < end:
        t = time.time()
        r = rec.write(snapshot())
        if fired is None and any(a["state"] == "firing" for a in (r["main_alerts"] or [])):
            fired = time.time()
            end = min(end, fired + 30 * S)
        time.sleep(max(0, 5 - (time.time() - t)))
    rec.mark("r0-info", fired=fired is not None, **r0_info())


def export_ts(rec, name, t_from, t_to):
    """輪末用 /api/v1/export 讀 vm-state 在 [t_from, t_to] 的原始樣本時間戳（epoch 秒），記成一個 mark。
    樣本的時間戳是 vmalert 的評估時間，不是寫進去的時間。"""
    out = {}
    for q in (f'ALERTS_FOR_STATE{{alertname="{ALERT}"}}', f'ALERTS{{alertname="{ALERT}"}}', "lab:m:copy"):
        url = (f"http://{HOST}:{STATE}/api/v1/export?match[]=" + urllib.parse.quote(q)
               + f"&start={int(t_from)}&end={int(t_to) + 1}")
        code, body = http(url, timeout=10)
        if code != 200:
            out[q] = None
            continue
        ts = []
        for line in body.splitlines():
            if line.strip():
                ts += [t / 1000 for t in json.loads(line)["timestamps"]]
        out[q] = sorted(ts)
    rec.mark(name, t_from=round(t_from, 1), t_to=round(t_to, 1), timestamps=out)


def save_log(c):
    """vmalert-main 的 log（同一個容器 stop／start 前後都在）：只留含 restor|remote|error|warn|fail 的行，IPv4 換成 <ip>。"""
    raw = c("logs", "--no-color", "--no-log-prefix", "vmalert-main", check=False)
    lines = raw.splitlines()
    keep = [re.sub(r"\b\d{1,3}(\.\d{1,3}){3}\b", "<ip>", l) for l in lines if LOG_RE.search(l)]
    with open(os.path.join(RES, f"vmalert-main-{MODE}.log"), "w") as f:
        f.write(f"# vmalert-main 的 log，輪 {MODE}：共 {len(lines)} 行，只留含 restor|remote|error|warn|fail（不分大小寫）的 {len(keep)} 行；IPv4 位址換成 <ip>。\n")
        f.write("\n".join(keep) + "\n")


def timed(c, *args):
    t = time.time()
    c(*args)
    return round(time.time() - t, 1)


def main():
    c = Compose("at-vm-state", os.path.join(HERE, "compose.yml"))
    c.down()
    rec = Recorder(os.path.join(RES, f"state-{MODE}.jsonl"))
    run = lambda sec: rec.sample_for(sec * S, snapshot)
    try:
        c("up", "-d", "--quiet-pull")
        for p in (DATA, STATE, AGENT, MAIN, OBS):
            wait_http(f"http://{HOST}:{p}/health")
        wait_http(f"http://{HOST}:{AM}/-/healthy")
        r0(rec)
        if MODE == "a":
            rec.mark("main-stop", cmd_s=timed(c, "stop", "vmalert-main"))
            run(20)
            rec.mark("main-start", cmd_s=timed(c, "start", "vmalert-main"))
            run(150)
        elif MODE == "b":
            rec.mark("state-stop", cmd_s=timed(c, "stop", "vm-state"))
            t_down = time.time()
            run(150)
            rec.mark("state-start", cmd_s=timed(c, "start", "vm-state"))
            t_up = time.time()
            run(150)
            export_ts(rec, "export", t_down - 240, time.time())
        else:
            rec.mark("state-stop", cmd_s=timed(c, "stop", "vm-state"))
            t_down = time.time()
            run(30)
            rec.mark("main-stop", cmd_s=timed(c, "stop", "vmalert-main"))
            run(20)
            rec.mark("main-start", cmd_s=timed(c, "start", "vmalert-main"))
            run(max(0, 240 * S - (time.time() - t_down)) / S)
            rec.mark("state-start", cmd_s=timed(c, "start", "vm-state"))
            t_up = time.time()
            run(120)
            export_ts(rec, "export", t_down - 240, time.time())
        rec.mark("end")
        save_log(c)
    finally:
        rec.f.close()
        if os.environ.get("KEEP") != "1":
            c.down()


if __name__ == "__main__":
    main()
