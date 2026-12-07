"""vmalert／Alertmanager 停機：python3 run.py s1|s2。

s1：暖機 150 秒（S0）→ 停 vmalert-main 240 秒 → 啟動後觀察 180 秒。
s2：暖機 150 秒（S0）→ 停 Alertmanager 240 秒 → 啟動後觀察 180 秒。
每 5 秒取樣一次，寫成 results/stops-<mode>.jsonl。兩輪分開跑（每輪約 10 分鐘），結束時 docker compose down -v。
"""
import os, sys, time, urllib.parse
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from lib import Compose, Recorder, getjson, metrics, msum, wait_http, HOST

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "results")
MODE = sys.argv[1] if len(sys.argv) > 1 else "s1"
SVC = {"s1": "vmalert-main", "s2": "alertmanager"}[MODE]
S = float(os.environ.get("SCALE", "1"))  # 縮短時間用，正式跑 1
VM, AGENT, MAIN, OBS, AM = 20070, 20071, 20072, 20073, 20074


def vmalert_list(port):
    """[{name, state, job}]；連不上回 None。"""
    code, j = getjson(f"http://{HOST}:{port}/api/v1/alerts")
    if code != 200 or not j:
        return None
    return sorted(({"name": a["name"], "state": a["state"], "job": a.get("labels", {}).get("job", "")}
                   for a in j["data"]["alerts"]), key=lambda a: (a["name"], a["job"]))


def am_list():
    """Alertmanager active 清單：["alertname|job", ...]；連不上回 None。"""
    code, j = getjson(f"http://{HOST}:{AM}/api/v2/alerts?active=true&silenced=false&inhibited=false")
    if code != 200 or j is None:
        return None
    return sorted(f'{a["labels"].get("alertname")}|{a["labels"].get("job", "")}' for a in j)


def vmq(q):
    """對 VictoriaMetrics 即時查詢：{job: value}；失敗回 None。"""
    _, j = getjson(f"http://{HOST}:{VM}/api/v1/query?query=" + urllib.parse.quote(q))
    try:
        return {r["metric"].get("job", ""): float(r["value"][1]) for r in j["data"]["result"]}
    except Exception:
        return None


def snapshot():
    m = metrics(MAIN)
    o = metrics(OBS)
    return {
        "main_alerts": vmalert_list(MAIN),
        "obs_alerts": [a for a in (vmalert_list(OBS) or []) if a["name"].startswith("Meta")] if o is not None else None,
        "am": am_list(),
        "up": vmq("up"),
        "send_err_rate": vmq("sum by (job) (rate(vmalert_alerts_send_errors_total[2m]))"),
        "main_sent_total": msum(m, "vmalert_alerts_sent_total"),
        "main_send_errors_total": msum(m, "vmalert_alerts_send_errors_total"),
        "main_iteration_total": msum(m, "vmalert_iteration_total"),
        "main_alerts_firing": msum(m, "vmalert_alerts_firing"),
        "obs_send_errors_total": msum(o, "vmalert_alerts_send_errors_total"),
    }


def label_of(ms, name):
    if ms is None:
        return None
    for (n, l), _ in ms.items():
        if n == name:
            return l
    return None


def s0_info():
    """版本與 observer 載入的 rule。"""
    versions = {
        "victoriametrics": label_of(metrics(VM), "vm_app_version"),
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
    return {"versions": versions, "observer_groups": groups}


def main():
    c = Compose("at-vm-stops", os.path.join(HERE, "compose.yml"))
    c.down()
    rec = Recorder(os.path.join(RES, f"stops-{MODE}.jsonl"))
    run = lambda sec: rec.sample_for(sec * S, snapshot)
    try:
        c("up", "-d", "--quiet-pull")
        for p in (VM, AGENT, MAIN, OBS):
            wait_http(f"http://{HOST}:{p}/health")
        wait_http(f"http://{HOST}:{AM}/-/healthy")
        rec.mark("s0-warmup", mode=MODE)
        run(150)
        rec.mark("s0-info", **s0_info())
        t = time.time()
        c("stop", SVC)
        rec.mark(f"{SVC}-down", stop_cmd_s=round(time.time() - t, 1))  # 從 docker compose stop 回傳後算起
        run(240)
        t = time.time()
        c("start", SVC)
        rec.mark(f"{SVC}-up", start_cmd_s=round(time.time() - t, 1))
        run(180)
        rec.mark("end")
    finally:
        rec.f.close()
        if os.environ.get("KEEP") != "1":
            c.down()


if __name__ == "__main__":
    main()
