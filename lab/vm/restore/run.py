"""vmalert 重啟後的還原：python3 run.py downtime|nodata|ha|ha-dedup。

downtime：D0 起始（lab_a=0、lab_b=0、lab_k=1）→ D1 T0 改值、T0+75 檢查 → D2 T0+90 停三台被測的 vmalert、
          T0+105 lab_b=0、T0+285 lab_b=1、T0+345 啟動 → D3 觀察 300 秒。
nodata：  N0 等 LabSteady firing 再 30 秒 → N1 停 vm-data、重啟 vmalert-main、60 秒後啟動 vm-data，觀察 300 秒。
ha／ha-dedup：H0 只有 vmalert-a，等 LabHA firing 再 15 秒 → H1 停 vm-state、第一次啟動 vmalert-b、等 b 出現 LabHA、
          啟動 vm-state、等 45 秒 → H2 重啟 vmalert-a（停 10 秒），觀察 240 秒。ha-dedup 的 vm-state 加 -dedup.minScrapeInterval=15s。

時間：這台機器的牆上時鐘會跳，所以排程一律用 time.monotonic()；每一筆紀錄同時記 mono（monotonic）與 wall（time.time()）。
每 5 秒取樣一次（monotonic 的 5 秒格子，錯過的格子跳過不補），寫成 results/<輪>.jsonl。
每一步開始前檢查前提；不成立就記一筆 precondition-failed、存 log、清掉容器，結束碼 2。
結束時（含中途失敗）docker compose -p at-vm-restore down -v。只用標準函式庫。
"""
import json, os, re, subprocess, sys, time, urllib.parse
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from lib import getjson, http, metrics, HOST

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "results")
COMPOSE = os.path.join(HERE, "compose.yml")
PROJECT = "at-vm-restore"
ROUND = sys.argv[1] if len(sys.argv) > 1 else ""
assert ROUND in ("downtime", "nodata", "ha", "ha-dedup"), "用法：python3 run.py downtime|nodata|ha|ha-dedup"
OUT = os.environ.get("OUT", ROUND)  # 試跑時改輸出檔名用

DATA, STATE, AGENT, TARGET, AM, RELAY_AGENT = 20130, 20131, 20132, 20133, 20134, 20138
VMALERTS = {
    "downtime": {"vmalert-main": 20135, "vmalert-short": 20136, "vmalert-relay": 20137, "vmalert-control": 20139},
    "nodata": {"vmalert-main": 20135},
    "ha": {"vmalert-a": 20135, "vmalert-b": 20136},
    "ha-dedup": {"vmalert-a": 20135, "vmalert-b": 20136},
}[ROUND]
PROFILE = {"downtime": "downtime", "nodata": "nodata", "ha": "ha", "ha-dedup": "ha"}[ROUND]
INIT = "lab_a=0,lab_b=0,lab_k=1" if ROUND == "downtime" else "lab_a=1,lab_b=1,lab_k=1"
ENV = dict(os.environ, LAB_INIT=INIT, STATE_DEDUP="15s" if ROUND == "ha-dedup" else "0s")
EVERY = 5
LOG_RE = re.compile(r"restor|error|warn|fail", re.I)
IP_RE = re.compile(r"\b\d{1,3}(\.\d{1,3}){3}\b")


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
    subprocess.run(["docker", "compose", "-p", PROJECT, "-f", COMPOSE, "--profile", "downtime", "--profile", "nodata",
                    "--profile", "ha", "down", "-v", "--remove-orphans"], env=ENV, capture_output=True, text=True)


# ---------- 紀錄 ----------

class Rec:
    def __init__(self, path):
        self.f = open(path, "w")
        self.m0 = time.monotonic()
        self.tick = self.m0
        self.phase = "start"

    def base(self):
        m, w = time.monotonic(), time.time()
        return {"mono": round(m, 3), "rel": round(m - self.m0, 2), "wall": round(w, 3)}

    def put(self, rec):
        self.f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self.f.flush()

    def mark(self, name, **kw):
        rec = {**self.base(), "mark": name, **kw}
        self.put(rec)
        short = {k: v for k, v in kw.items() if not isinstance(v, (dict, list))}
        print(f"[{rec['rel']:7.1f}s] == {name} {short if short else ''}", flush=True)
        return rec

    def sample(self):
        rec = {**self.base(), "phase": self.phase}
        rec.update(snapshot())
        self.put(rec)
        return rec


REC = None


def sample_until(deadline, stop=None):
    """在 monotonic 的 5 秒格子上取樣，直到 deadline。stop(rec) 為真時回傳那一筆；到 deadline 回 None。"""
    while True:
        now = time.monotonic()
        if now >= deadline:
            return None
        if REC.tick > now:
            if REC.tick >= deadline:
                time.sleep(deadline - now)
                return None
            time.sleep(REC.tick - now)
        r = REC.sample()
        while REC.tick <= time.monotonic():
            REC.tick += EVERY
        if stop and stop(r):
            return r


def timed(*args):
    """跑一個 docker compose 指令，回傳 (呼叫時的 mono, 回傳時的 mono, 秒數)。"""
    a = time.monotonic()
    dc(*args)
    b = time.monotonic()
    return {"mono_call": round(a, 3), "mono_ret": round(b, 3), "cmd_s": round(b - a, 2)}


# ---------- 讀各元件 ----------

def vmalert_alerts(port):
    code, j = getjson(f"http://{HOST}:{port}/api/v1/alerts", timeout=3)
    if code != 200 or not j:
        return None
    out = []
    for a in j["data"]["alerts"]:
        out.append({"name": a["name"], "state": a["state"], "activeAt": a.get("activeAt"),
                    "restored": a["restored"] if "restored" in a else "（沒有這個欄位）"})
    return sorted(out, key=lambda a: a["name"])


def am_alerts():
    code, j = getjson(f"http://{HOST}:{AM}/api/v2/alerts?active=true&silenced=false&inhibited=false", timeout=3)
    if code != 200 or j is None:
        return None
    return sorted(({"name": a["labels"].get("alertname"), "startsAt": a.get("startsAt"), "endsAt": a.get("endsAt")}
                   for a in j), key=lambda a: a["name"] or "")


def query(port, q, extra=None):
    url = f"http://{HOST}:{port}/api/v1/query?query=" + urllib.parse.quote(q)
    for k, v in (extra or {}).items():
        url += f"&{k}=" + urllib.parse.quote(str(v))
    code, j = getjson(url, timeout=3)
    try:
        return [{"labels": r["metric"], "value": float(r["value"][1])} for r in j["data"]["result"]]
    except Exception:
        return None


def target_values():
    code, j = getjson(f"http://{HOST}:{TARGET}/values", timeout=3)
    return j if code == 200 else None


def set_value(name, value):
    code, j = getjson(f"http://{HOST}:{TARGET}/set?name={name}&value={value}", timeout=3)
    if code != 200 or j is None or j.get(name) != float(value):
        raise RuntimeError(f"set {name}={value} 失敗：{code} {j}")
    return j


def rules_health(port):
    code, j = getjson(f"http://{HOST}:{port}/api/v1/rules", timeout=3)
    if code != 200 or not j:
        return None
    return {r.get("name"): {"health": r.get("health"), "lastError": (r.get("lastError") or "")[:300]}
            for g in j["data"]["groups"] for r in g["rules"]}


def error_metrics(port):
    ms = metrics(port)
    if ms is None:
        return None
    return {f"{n}{l}": v for (n, l), v in sorted(ms.items()) if n.startswith("vmalert_") and "error" in n
            and not n.endswith("_bucket")}


def snapshot():
    d = {"vmalert": {name: vmalert_alerts(port) for name, port in VMALERTS.items()},
         "am": am_alerts(),
         "state_fs": query(STATE, "ALERTS_FOR_STATE"),
         "state_fs_last1h": query(STATE, "last_over_time(ALERTS_FOR_STATE[1h])"),
         "target": target_values()}
    if ROUND == "nodata":
        d["main_rules"] = rules_health(VMALERTS["vmalert-main"])
        d["main_error_metrics"] = error_metrics(VMALERTS["vmalert-main"])
    return d


def label_of(ms, name):
    return next((l for (n, l) in (ms or {}) if n == name), None)


def vmalert_info(name, port):
    _, body = http(f"http://{HOST}:{port}/flags", timeout=3)
    flags = [l.strip() for l in (body or "").splitlines()
             if re.match(r"-(remoteRead|remoteWrite|rule\.|notifier)", l.strip())]
    ms = metrics(port)
    rules = rules_health(port)
    return {"version": label_of(ms, "vm_app_version"), "flags": flags,
            "rules_loaded": None if rules is None else len(rules),
            "restor_metrics": None if ms is None else sorted({n for (n, l) in ms if "restor" in n.lower()})}


def info(names=None):
    v = {"vm-data": label_of(metrics(DATA), "vm_app_version"),
         "vm-state": label_of(metrics(STATE), "vm_app_version"),
         "vmagent": label_of(metrics(AGENT), "vm_app_version"),
         "alertmanager": label_of(metrics(AM), "alertmanager_build_info")}
    if ROUND == "downtime":
        v["vmagent-relay"] = label_of(metrics(RELAY_AGENT), "vm_app_version")
    _, sflags = http(f"http://{HOST}:{STATE}/flags", timeout=3)
    return {"versions": v,
            "vm_state_flags": [l.strip() for l in (sflags or "").splitlines() if l.strip().startswith("-")],
            "vmalerts": {n: vmalert_info(n, p) for n, p in VMALERTS.items() if names is None or n in names}}


def wait_ready(names, timeout=120):
    ports = {"vm-data": (DATA, "/health"), "vm-state": (STATE, "/health"), "vmagent": (AGENT, "/health"),
             "target": (TARGET, "/values"), "alertmanager": (AM, "/-/healthy"), "vmagent-relay": (RELAY_AGENT, "/health")}
    ports.update({n: (p, "/health") for n, p in VMALERTS.items()})
    end = time.monotonic() + timeout
    for n in names:
        port, path = ports[n]
        while True:
            code, _ = http(f"http://{HOST}:{port}{path}", timeout=2)
            if code == 200:
                break
            if time.monotonic() > end:
                raise RuntimeError(f"timeout waiting for {n}")
            time.sleep(1)


# ---------- 判斷 ----------

def alert(r, vm, name):
    """vm 上名為 name 的 alert（dict）；連不上 'n/a'；沒有 None。"""
    lst = r["vmalert"].get(vm)
    if lst is None:
        return "n/a"
    return next((a for a in lst if a["name"] == name), None)


def state(r, vm, name):
    a = alert(r, vm, name)
    return a if a in ("n/a", None) else a["state"]


def am_has(r, name):
    return r["am"] is not None and any(a["name"] == name for a in r["am"])


def check(step, conds):
    """conds: [(說明, 是否成立)]。全部成立才回傳；否則丟 PreconditionFailed。"""
    bad = [d for d, ok in conds if not ok]
    REC.mark(f"check-{step}", ok=not bad, conds=[{"desc": d, "ok": bool(ok)} for d, ok in conds])
    if bad:
        raise PreconditionFailed(f"{step}：{'；'.join(bad)}")


# ---------- 輪末 ----------

def export_fs(name, match="ALERTS_FOR_STATE", w_from=None):
    """用 /api/v1/export 讀 vm-state 的原始樣本（每行一條 series 的 JSON，原樣存下；stale marker 在值裡是 NaN）。"""
    w_from = w_from if w_from is not None else REC_WALL0 - 300
    url = (f"http://{HOST}:{STATE}/api/v1/export?match[]=" + urllib.parse.quote(match)
           + f"&start={int(w_from)}&end={int(time.time()) + 120}")
    code, body = http(url, timeout=10)
    REC.mark(name, code=code, match=match, lines=[l for l in (body or "").splitlines() if l.strip()] if code == 200 else None,
             body=None if code == 200 else (body or "")[:300])


def save_logs():
    for n in VMALERTS:
        raw = dc("logs", "--no-color", "--no-log-prefix", n, check=False)
        lines = raw.splitlines()
        keep = [IP_RE.sub("<ip>", l) for l in lines if LOG_RE.search(l)]
        restored = sum("restored to state at" in l for l in lines)
        restor = sum(bool(re.search("restor", l, re.I)) and "flag.go" not in l for l in lines)
        with open(os.path.join(RES, f"{n}-{OUT}.log"), "w") as f:
            f.write(f"# {n} 的 log，輪 {OUT}：共 {len(lines)} 行，只留含 restor|error|warn|fail（不分大小寫）的 {len(keep)} 行；"
                    f"IPv4 位址換成 <ip>。含 restored to state at 的行：{restored}；含 restor 的行（不含啟動時列印旗標的行）：{restor}\n")
            f.write("\n".join(keep) + ("\n" if keep else ""))
        REC.mark("log", container=n, total=len(lines), kept=len(keep), restored_lines=restored, restor_lines=restor)
    # vm-state：只留還原查詢（URI 帶 max_lookback 的那幾行；driver 自己的查詢不帶這個參數）
    raw = dc("logs", "--no-color", "--no-log-prefix", "vm-state", check=False)
    lines = raw.splitlines()
    keep = [IP_RE.sub("<ip>", l) for l in lines if "max_lookback" in l]
    with open(os.path.join(RES, f"vm-state-{OUT}.log"), "w") as f:
        f.write(f"# vm-state 的 log，輪 {OUT}：共 {len(lines)} 行，只留 requestURI 含 max_lookback 的 {len(keep)} 行"
                f"（-search.logSlowQueryDuration=1us 讓每個查詢都寫一行）；IPv4 位址換成 <ip>。\n")
        f.write("\n".join(keep) + ("\n" if keep else ""))
    REC.mark("log", container="vm-state", total=len(lines), kept=len(keep))


# ---------- 各輪 ----------

def run_downtime():
    m, s, rl, c = "vmalert-main", "vmalert-short", "vmalert-relay", "vmalert-control"
    REC.phase = "D0"
    r = sample_until(time.monotonic() + 300,
                     stop=lambda r: state(r, m, "LabKeep") == "firing" and state(r, c, "LabKeep") == "firing")
    check("D0", [("300 秒內 LabKeep 在 main 與 control 都 firing", r is not None)])
    sample_until(time.monotonic() + 30)
    REC.mark("D0-end", **info(), state_fs=query(STATE, "ALERTS_FOR_STATE"))

    REC.phase = "D1"
    vals = [set_value("lab_a", 1), set_value("lab_b", 1), set_value("lab_k", 0)][-1]
    T0 = time.monotonic()
    REC.mark("T0", target=vals)
    sample_until(T0 + 75)
    r = REC.sample()
    check("D1", [
        ("main LabSteady pending", state(r, m, "LabSteady") == "pending"),
        ("main LabGap pending", state(r, m, "LabGap") == "pending"),
        ("short LabShort pending", state(r, s, "LabShort") == "pending"),
        ("relay LabRelay pending", state(r, rl, "LabRelay") == "pending"),
        ("main LabKeep firing", state(r, m, "LabKeep") == "firing"),
        ("control LabKeep firing", state(r, c, "LabKeep") == "firing"),
        ("Alertmanager 有 LabKeep", am_has(r, "LabKeep")),
    ])
    REC.mark("D1-activeAt", alerts=r["vmalert"], state_fs=r["state_fs"])

    sample_until(T0 + 90)
    r = REC.sample()
    check("D2-stop", [
        ("停機前 main LabSteady 是 pending（不是 firing）", state(r, m, "LabSteady") == "pending"),
        ("停機前 main LabGap 是 pending（不是 firing）", state(r, m, "LabGap") == "pending"),
        ("停機前 short LabShort 是 pending", state(r, s, "LabShort") == "pending"),
        ("停機前 relay LabRelay 是 pending", state(r, rl, "LabRelay") == "pending"),
    ])
    REC.phase = "D2"
    REC.mark("D2-stop", **timed("stop", m, s, rl))
    sample_until(T0 + 105)
    REC.mark("lab_b=0", target=set_value("lab_b", 0))
    sample_until(T0 + 285)
    REC.mark("lab_b=1", target=set_value("lab_b", 1))
    sample_until(T0 + 345)
    r = REC.sample()
    check("D3-start", [(f"{n} 停著（/api/v1/alerts 連不上）", r["vmalert"][n] is None) for n in (m, s, rl)])
    REC.phase = "D3"
    st = timed("start", m, s, rl)
    REC.mark("D3-start", **st)
    sample_until(st["mono_ret"] + 300)


def run_nodata():
    m = "vmalert-main"
    REC.phase = "N0"
    r = sample_until(time.monotonic() + 420, stop=lambda r: state(r, m, "LabSteady") == "firing")
    check("N0", [("420 秒內 LabSteady 在 main firing", r is not None)])
    sample_until(time.monotonic() + 30)
    r = REC.sample()
    check("N1", [("main LabSteady firing", state(r, m, "LabSteady") == "firing"),
                 ("Alertmanager 有 LabSteady", am_has(r, "LabSteady"))])
    REC.mark("N0-end", alerts=r["vmalert"], error_metrics=error_metrics(VMALERTS[m]))
    REC.phase = "N1"
    REC.mark("vm-data-stop", **timed("stop", "vm-data"))
    REC.mark("main-stop", **timed("stop", m))
    sample_until(time.monotonic() + 10)
    st = timed("start", m)
    REC.mark("main-start", **st)
    sample_until(st["mono_ret"] + 60)
    r = REC.sample()
    check("N1-data-start", [("vm-data 仍停著", query(DATA, "up") is None)])
    REC.mark("N1-before-data", rules=rules_health(VMALERTS[m]))
    REC.phase = "N1-up"
    st = timed("start", "vm-data")
    REC.mark("vm-data-start", **st)
    sample_until(st["mono_ret"] + 300)
    REC.mark("N1-end", error_metrics=error_metrics(VMALERTS[m]))


def run_ha():
    a, b = "vmalert-a", "vmalert-b"
    REC.phase = "H0"
    r = sample_until(time.monotonic() + 420, stop=lambda r: state(r, a, "LabHA") == "firing")
    check("H0", [("420 秒內 LabHA 在 a firing", r is not None)])
    sample_until(time.monotonic() + 15)
    r = REC.sample()
    ta = alert(r, a, "LabHA")
    check("H1", [("a 的 LabHA firing", isinstance(ta, dict) and ta["state"] == "firing")])
    REC.mark("H0-end", TA=ta["activeAt"])
    REC.phase = "H1"
    REC.mark("vm-state-stop", **timed("stop", "vm-state"))
    st = timed("up", "-d", "--no-deps", b)
    REC.mark("b-start", **st)
    r = sample_until(st["mono_ret"] + 90, stop=lambda r: isinstance(alert(r, b, "LabHA"), dict))
    tb = alert(r, b, "LabHA") if r else None
    REC.mark("H1-b", alert=tb, b_info=info([b])["vmalerts"][b])
    check("H1-b", [("90 秒內 b 出現 LabHA", isinstance(tb, dict)),
                   ("b 的 activeAt 不等於 TA", isinstance(tb, dict) and tb["activeAt"] != ta["activeAt"])])
    st = timed("start", "vm-state")
    REC.mark("vm-state-start", **st)
    sample_until(st["mono_ret"] + 45)
    export_fs("H1-export", 'ALERTS_FOR_STATE{alertname="LabHA"}', w_from=time.time() - 600)
    plain, like = [], []
    for _ in range(5):
        plain.append(query(STATE, 'ALERTS_FOR_STATE{alertname="LabHA"}'))
        # 和 vmalert 還原查詢同樣的參數形式：time 是對齊 15 秒、往前 30 秒的評估時間，lookback 1h
        ts = (int(time.time()) - 30) // 15 * 15
        like.append(query(STATE, 'ALERTS_FOR_STATE{alertgroup="lab",alertname="LabHA"}',
                          {"time": ts, "max_lookback": "3600s", "lookback_delta": "3600s", "step": "3600s"}))
        time.sleep(1)
    REC.mark("H1-instant", plain=plain, like_restore=like)
    REC.phase = "H2"
    REC.mark("a-stop", **timed("stop", a))
    sample_until(time.monotonic() + 10)
    st = timed("start", a)
    REC.mark("a-start", **st)
    sample_until(st["mono_ret"] + 240)


def main():
    global REC, REC_WALL0
    down()
    for n in os.listdir(RES):
        if n.endswith(f"-{OUT}.log"):
            os.remove(os.path.join(RES, n))
    REC = Rec(os.path.join(RES, f"{OUT}.jsonl"))
    REC_WALL0 = time.time()
    code = 0
    try:
        if ROUND.startswith("ha"):
            dc("up", "-d", "--quiet-pull", "vm-data", "vm-state", "vmagent", "target", "alertmanager", "vmalert-a")
            wait_ready(["vm-data", "vm-state", "vmagent", "target", "alertmanager", "vmalert-a"])
        else:
            dc("up", "-d", "--quiet-pull")
            base = ["vm-data", "vm-state", "vmagent", "target", "alertmanager"] + list(VMALERTS)
            wait_ready(base + (["vmagent-relay"] if ROUND == "downtime" else []))
        REC.mark("ready", round=ROUND, init=INIT, state_dedup=ENV["STATE_DEDUP"], target=target_values(),
                 **(info(["vmalert-a"]) if ROUND.startswith("ha") else info()))
        {"downtime": run_downtime, "nodata": run_nodata, "ha": run_ha, "ha-dedup": run_ha}[ROUND]()
        export_fs("export")
        REC.mark("end")
    except PreconditionFailed as e:
        REC.mark("precondition-failed", reason=str(e))
        code = 2
    except Exception as e:
        REC.mark("error", reason=f"{type(e).__name__}: {e}"[:500])
        code = 1
    finally:
        try:
            save_logs()
        except Exception as e:
            print("save_logs failed:", e)
        REC.f.close()
        down()
    sys.exit(code)


if __name__ == "__main__":
    main()
