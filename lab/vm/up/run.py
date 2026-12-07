"""vmagent／VictoriaMetrics 自己停掉時 up 與資料新鮮度從哪裡看得到：python3 run.py u1|u2。

u1：暖機 150 秒（U0）→ 停 vmagent 300 秒 → 啟動後觀察 150 秒。
u2：暖機 150 秒（U0）→ 停 vm 240 秒 → 啟動後觀察 150 秒。
每 5 秒取樣一次，寫成 results/up-<mode>.jsonl；輪末用 /api/v1/export 讀 vm 裡 up{job="lab"} 的原始樣本時間戳。
兩輪分開跑（每輪 12 分鐘以內），結束時（含中途失敗）docker compose down -v。
"""
import json, os, sys, time, urllib.parse
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from lib import Compose, Recorder, getjson, http, metrics, msum, wait_http, HOST

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "results")
MODE = sys.argv[1] if len(sys.argv) > 1 else "u1"
assert MODE in ("u1", "u2")
SVC, DOWN_S = {"u1": ("vmagent", 300), "u2": ("vm", 240)}[MODE]
S = float(os.environ.get("SCALE", "1"))  # 縮短時間用，正式跑 1
VM, VMOBS, AGENT, AGENTOBS, SELF, OBS, AM = 20090, 20091, 20092, 20093, 20094, 20095, 20096
SELF_RULES = ("SelfFreshLab", "SelfFreshAgent", "SelfTargetDown")


def query(port, q):
    """即時查詢。回傳 (結果, 錯誤)：成功時結果是 [{metric, value}]（可能是空清單）、錯誤是 None；
    失敗時結果是 None、錯誤是一段文字（連不上、HTTP 狀態碼或回應不是預期格式）。"""
    code, body = http(f"http://{HOST}:{port}/api/v1/query?query=" + urllib.parse.quote(q), timeout=3)
    if code is None:
        return None, f"connect: {body[:160]}"
    if code != 200:
        return None, f"http {code}: {body[:160]}"
    try:
        return [{"metric": r["metric"], "value": float(r["value"][1])} for r in json.loads(body)["data"]["result"]], None
    except Exception as e:
        return None, f"parse: {e}"


def by_job(res):
    return None if res is None else {r["metric"].get("job", ""): r["value"] for r in res}


def scalar(res):
    """單一值的查詢：成功時 {"n": series 數, "v": 第一個值或 None}；失敗 None。"""
    if res is None:
        return None
    return {"n": len(res), "v": res[0]["value"] if res else None}


def vmalert_list(port, prefix):
    """[{name, state, job}]；連不上回 None。"""
    code, j = getjson(f"http://{HOST}:{port}/api/v1/alerts", timeout=3)
    if code != 200 or not j:
        return None
    return sorted(({"name": a["name"], "state": a["state"], "job": a.get("labels", {}).get("job", "")}
                   for a in j["data"]["alerts"] if a["name"].startswith(prefix)),
                  key=lambda a: (a["name"], a["job"]))


def self_rules():
    """vmalert-self 三條規則的 {name: {health, lastError}}；連不上回 None。"""
    code, j = getjson(f"http://{HOST}:{SELF}/api/v1/rules", timeout=3)
    if code != 200 or not j:
        return None
    out = {}
    for g in j["data"]["groups"]:
        for r in g["rules"]:
            if r.get("name") in SELF_RULES:
                out[r["name"]] = {"health": r.get("health"), "lastError": (r.get("lastError") or "")[:300]}
    return out


def am_list():
    """Alertmanager active 清單：["alertname|job", ...]；連不上回 None。"""
    code, j = getjson(f"http://{HOST}:{AM}/api/v2/alerts?active=true&silenced=false&inhibited=false", timeout=3)
    if code != 200 or j is None:
        return None
    return sorted(f'{a["labels"].get("alertname")}|{a["labels"].get("job", "")}' for a in j)


def snapshot():
    up, up_err = query(VM, "up")
    age_lab, e1 = query(VM, 'time() - max(timestamp(up{job="lab"}))')
    age_agent, e2 = query(VM, 'time() - max(timestamp(up{job="vmagent"}))')
    oup, oup_err = query(VMOBS, "up")
    am_ = metrics(AGENT)
    return {
        "vm_up": by_job(up), "vm_err": up_err or e1 or e2,
        "age_lab": scalar(age_lab), "age_agent": scalar(age_agent),
        "obs_up": by_job(oup), "obs_err": oup_err,
        "self_alerts": vmalert_list(SELF, "Self"),
        "self_rules": self_rules(),
        "obs_alerts": vmalert_list(OBS, "Meta"),
        "am": am_list(),
        "agent_pending_bytes": msum(am_, "vmagent_remotewrite_pending_data_bytes"),
    }


def label_of(ms, name):
    if ms is None:
        return None
    for (n, l), _ in ms.items():
        if n == name:
            return l
    return None


def u0_info():
    versions = {
        "vm": label_of(metrics(VM), "vm_app_version"),
        "vm-obs": label_of(metrics(VMOBS), "vm_app_version"),
        "vmagent": label_of(metrics(AGENT), "vm_app_version"),
        "vmagent-obs": label_of(metrics(AGENTOBS), "vm_app_version"),
        "vmalert-self": label_of(metrics(SELF), "vm_app_version"),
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


def export_ts(rec, q, t_from, t_to):
    """輪末用 /api/v1/export 讀 vm 在 [t_from, t_to] 的原始樣本時間戳（epoch 秒）。
    失敗時記 error（文字），成功但沒有樣本時記空清單。"""
    url = (f"http://{HOST}:{VM}/api/v1/export?match[]=" + urllib.parse.quote(q)
           + f"&start={int(t_from)}&end={int(t_to) + 1}")
    code, body = http(url, timeout=10)
    if code != 200:
        rec.mark("export", query=q, t_from=round(t_from, 1), t_to=round(t_to, 1), timestamps=None,
                 error=f"{code}: {(body or '')[:160]}")
        return
    ts = []
    for line in body.splitlines():
        if line.strip():
            ts += [t / 1000 for t in json.loads(line)["timestamps"]]
    rec.mark("export", query=q, t_from=round(t_from, 1), t_to=round(t_to, 1), timestamps=sorted(ts), error=None)


def timed(c, *args):
    """回傳 (下指令的時間, 指令本身的秒數)。"""
    t = time.time()
    c(*args)
    return round(t, 1), round(time.time() - t, 1)


def main():
    c = Compose("at-vm-up", os.path.join(HERE, "compose.yml"))
    c.down()
    rec = Recorder(os.path.join(RES, f"up-{MODE}.jsonl"))
    run = lambda sec: rec.sample_for(sec * S, snapshot)
    try:
        c("up", "-d", "--quiet-pull")
        for p in (VM, VMOBS, AGENT, AGENTOBS, SELF, OBS):
            wait_http(f"http://{HOST}:{p}/health")
        wait_http(f"http://{HOST}:{AM}/-/healthy")
        rec.mark("u0-warmup", mode=MODE)
        run(150)
        rec.mark("u0-info", **u0_info())
        issued, cmd_s = timed(c, "stop", SVC)
        rec.mark(f"{SVC}-stop", issued=issued, cmd_s=cmd_s)  # 停機秒數從這個 mark（stop 回傳後）算起
        run(DOWN_S)
        issued2, cmd_s2 = timed(c, "start", SVC)
        rec.mark(f"{SVC}-start", issued=issued2, cmd_s=cmd_s2)  # 啟動後秒數從這個 mark（start 回傳後）算起
        run(150)
        export_ts(rec, 'up{job="lab"}', issued - DOWN_S - 60, time.time())
        rec.mark("end")
    finally:
        rec.f.close()
        if os.environ.get("KEEP") != "1":
            c.down()


if __name__ == "__main__":
    main()
