"""把 results/<輪>.jsonl（downtime、nodata、ha、ha-dedup）與 results/*-<輪>.log 整理成人讀的結果檔（Markdown），寫到 stdout。

秒數：一律用 monotonic 相減（取樣與 mark 都記了 time.monotonic()），從某個 mark（docker compose 指令回傳、改值）算到
第一筆符合條件的取樣，每 5 秒一筆，誤差約 ±5 秒。牆上時間（activeAt、樣本時間戳、log 的時間）只比一不一樣、誰早誰晚；
寫兩個牆上時間差多少時註明「牆上時間」。
時鐘跳動：相鄰兩筆取樣的「wall 差 − mono 差」絕對值超過 1 秒算一次（往回、往前分開數）。
"""
import json, os, re, urllib.parse
from datetime import datetime, timezone

RES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
ROUNDS = ["downtime", "nodata", "ha", "ha-dedup"]
SHORT = {"vmalert-main": "main", "vmalert-short": "short", "vmalert-relay": "relay", "vmalert-control": "control",
         "vmalert-a": "a", "vmalert-b": "b"}


# ---------- 讀檔與共用 ----------

def load(rnd):
    p = os.path.join(RES, f"{rnd}.jsonl")
    if not os.path.exists(p):
        return None
    with open(p) as f:
        return [json.loads(l) for l in f if l.strip()]


def log_lines(name):
    p = os.path.join(RES, name)
    if not os.path.exists(p):
        return None, []
    with open(p) as f:
        lines = f.read().splitlines()
    return lines[0], lines[1:]


def mk(recs, name):
    return next((r for r in recs if r.get("mark") == name), None)


def mks(recs, name):
    return [r for r in recs if r.get("mark") == name]


def t_of(m):
    """mark 的時間點：docker compose 指令的話用回傳的 mono，否則用 mark 的 mono。"""
    return m.get("mono_ret", m["mono"])


def samples(recs):
    return [r for r in recs if "mark" not in r]


def after(recs, t_from, t_to=None):
    return [(r["mono"] - t_from, r) for r in samples(recs) if r["mono"] >= t_from and (t_to is None or r["mono"] < t_to)]


def first(sm, pred):
    for dt, r in sm:
        if pred(r):
            return dt, r
    return None, None


def sec(dt):
    return "沒有發生" if dt is None else f"約 {round(dt)} 秒"


def epoch(ts):
    if not ts or ts.startswith("0001-"):
        return None
    m = re.match(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?(Z|[+-]\d\d:\d\d)$", ts)
    if not m:
        return None
    t = datetime.fromisoformat(m.group(1) + ("+00:00" if m.group(3) == "Z" else m.group(3))).timestamp()
    return t + float(m.group(2) or 0)


def hms(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%H:%M:%S") if t is not None else "null"


def alert(r, vm, name):
    lst = r["vmalert"].get(vm)
    if lst is None:
        return "n/a"
    return next((a for a in lst if a["name"] == name), None)


def st(r, vm, name):
    a = alert(r, vm, name)
    return a if a in ("n/a", None) else a["state"]


def am_names(r):
    return None if r["am"] is None else sorted({a["name"] for a in r["am"]})


def am_has(r, name):
    return r["am"] is not None and name in am_names(r)


def last_before(recs, t, f):
    vals = [f(r) for r in samples(recs) if r["mono"] < t and f(r) not in (None, "n/a")]
    return vals[-1] if vals else None


def yn(b):
    return "是" if b else "否"


def short_version(v):
    m = re.search(r'short_version="([^"]+)"', v or "") or re.search(r'[{,]version="([^"]+)"', v or "")
    return m.group(1) if m else "null"


def lab(labels, drop=("__name__",)):
    return "{" + ",".join(f'{k}="{v}"' for k, v in sorted(labels.items()) if k not in drop) + "}"


def jumps(recs):
    sm = samples(recs)
    back, fwd = [], []
    for a, b in zip(sm, sm[1:]):
        d = (b["wall"] - a["wall"]) - (b["mono"] - a["mono"])
        if d < -1:
            back.append(d)
        elif d > 1:
            fwd.append(d)
    return len(sm) - 1, back, fwd


def header(recs, rnd):
    n, back, fwd = jumps(recs)
    dur = recs[-1]["mono"] - recs[0]["mono"]
    return [f"- 這一輪從開始取樣到最後一筆紀錄約 {round(dur / 60, 1)} 分（monotonic；另加啟動與 down 的時間），取樣 {n + 1} 筆。",
            f"- 時鐘跳動（相鄰兩筆取樣的牆上差減 monotonic 差，絕對值超過 1 秒）：往回 {len(back)} 次"
            + (f"（合計約 {sum(back):+.1f} 秒）" if back else "") + f"、往前 {len(fwd)} 次"
            + (f"（合計約 {sum(fwd):+.1f} 秒）" if fwd else "") + f"，共 {n} 個相鄰取樣間隔。", ""]


def failed(recs):
    m = mk(recs, "precondition-failed") or mk(recs, "error")
    if not m:
        return []
    return [f"**這一輪中途停下**（{m['mark']}）：{m['reason']}", ""]


def versions_table(ready, extra=None):
    out = ["| 元件 | 版本（`/metrics` 的 `vm_app_version` 的 `short_version`；Alertmanager 是 `alertmanager_build_info` 的 `version`） |",
           "|---|---|"]
    for k, v in ready["versions"].items():
        out.append(f"| {k} | {short_version(v)} |")
    vms = dict(ready["vmalerts"])
    vms.update(extra or {})
    for k, v in vms.items():
        out.append(f"| {k} | {short_version(v['version'])} |")
    return out + [""]


def flags_rows(code, vms):
    out = []
    for k, v in vms.items():
        out.append(f"| {code} | {k} 的 `/flags`（remoteRead／remoteWrite／rule.／notifier 開頭，只列有設的） | "
                   + "、".join(f"`{f}`" for f in v["flags"]) + " |")
    return out


def log_summary(code, container, rnd, pick=None, limit=200):
    head, lines = log_lines(f"{container}-{rnd}.log")
    if head is None:
        return [f"| {code} | {container} 的 log | 沒有檔案 |"], []
    m = re.search(r"共 (\d+) 行.*的 (\d+) 行.*含 restored to state at 的行：(\d+)；含 restor 的行（不含啟動時列印旗標的行）：(\d+)", head)
    rows = [f"| {code} | {container} 的 log：含 `restored to state at` 的行 | {m.group(3)} |",
            f"| {code} | {container} 的 log：含 restor 的行（不分大小寫，不含啟動時列印旗標的行） | {m.group(4)} |"]
    quote = []
    if pick:
        hit = [l for l in lines if re.search(pick, l)]
        if hit:
            quote = [f"{container}（第一行含 `{pick}`，截短到 {limit} 字）：", "", "```", hit[0][:limit], "```", ""]
        else:
            quote = [f"{container}：沒有含 `{pick}` 的行。", ""]
    return rows, quote


def export_rows(code, m, match_re=None):
    """export 的 mark：每條 series 一列（筆數、stale marker、不同的值、最長間隔）。"""
    if not m or m.get("lines") is None:
        return [f"| {code} | export | 失敗（{(m or {}).get('code')}） |"]
    out = []
    for l in m["lines"]:
        j = json.loads(l)
        name = j["metric"].get("alertname", "")
        if match_re and not re.search(match_re, name):
            continue
        ts = [t / 1000 for t in j["timestamps"]]
        vals = j["values"]
        nulls = sum(v is None for v in vals)
        distinct = sorted({v for v in vals if v is not None})
        gaps = [b - a for a, b in zip(ts, ts[1:])]
        out.append(f"| {code} | export {lab(j['metric'])} | {len(vals)} 筆；stale marker（值是 null）{nulls} 筆；"
                   f"不是 null 的不同值 {len(distinct)} 個；相鄰時間戳最長間隔約 {round(max(gaps)) if gaps else 0} 秒（牆上時間） |")
    return sorted(out)


def restore_queries(rnd):
    """vm-state log 裡的還原查詢：[(group, alertname, params)]。"""
    _, lines = log_lines(f"vm-state-{rnd}.log")
    out = []
    for l in lines:
        m = re.search(r'requestURI: "([^"]+)"', l)
        if not m:
            continue
        u = urllib.parse.urlparse(m.group(1))
        q = urllib.parse.parse_qs(u.query)
        expr = q.get("query", [""])[0]
        g = re.search(r'alertgroup="([^"]+)"', expr)
        n = re.search(r'alertname="([^"]+)"', expr)
        out.append({"group": g.group(1) if g else "", "alert": n.group(1) if n else "", "expr": expr,
                    "params": {k: v[0] for k, v in sorted(q.items()) if k != "query"}})
    return out


# ---------- downtime ----------

def r_gone_wall(sm, dt):
    return next(r["wall"] for d, r in sm if d == dt)


def first_seen(sm, vm, name, pre_aa):
    """回傳 (第一次出現的秒數, 說明字串)。"""
    dt, r = first(sm, lambda r: isinstance(alert(r, vm, name), dict))
    if dt is None:
        return None, f"沒有出現（觀察約 {round(sm[-1][0]) if sm else 0} 秒、{len(sm)} 筆）"
    a = alert(r, vm, name)
    same = epoch(a["activeAt"]) is not None and pre_aa is not None and abs(epoch(a["activeAt"]) - epoch(pre_aa)) < 1
    return dt, (f"啟動後{sec(dt)}；state {a['state']}；restored {str(a['restored']).lower()}；"
                f"activeAt 和停機前相同：{yn(same)}")


def downtime(recs):
    rnd = "downtime"
    out = ["## 輪 downtime（預期 1–5）", ""] + header(recs, rnd) + failed(recs)
    ready = mk(recs, "ready")
    d0 = mk(recs, "D0-end")
    out += versions_table(d0 or ready)
    M, S, R, C = "vmalert-main", "vmalert-short", "vmalert-relay", "vmalert-control"
    rows = ["| 代號 | 項目 | 結果 |", "|---|---|---|"]
    # D0
    info = d0 or ready
    rows.append("| D0 | 各台 vmalert 載入的 rule 數（`/api/v1/rules`） | "
                + "、".join(f"{SHORT[k]} {v['rules_loaded']}" for k, v in info["vmalerts"].items()) + " |")
    rows.append("| D0 | 各台 vmalert `/metrics` 名稱含 restor 的 metric | "
                + "、".join(f"{SHORT[k]} {'、'.join(v['restor_metrics']) or '沒有'}" for k, v in info["vmalerts"].items()) + " |")
    rows += flags_rows("D0", info["vmalerts"])
    rows.append(f"| D0 | vm-state 的旗標（`/flags`） | {'、'.join('`' + f + '`' for f in ready['vm_state_flags'])} |")
    dt, _ = first(after(recs, recs[0]["mono"]), lambda r: st(r, M, "LabKeep") == "firing" and st(r, C, "LabKeep") == "firing")
    rows.append(f"| D0 | LabKeep 在 main 與 control 都 firing | 開始取樣後{sec(dt)} |")
    if d0:
        fs = sorted(lab(x["labels"]) for x in (d0["state_fs"] or []))
        rows.append(f"| D0 | D0 結束時 vm-state 的 ALERTS_FOR_STATE | {len(fs)} 條：{'、'.join('`' + f + '`' for f in fs)} |")
    T0m = mk(recs, "T0")
    if not T0m:
        return out + rows + [""]
    T0 = T0m["mono"]
    chk = mk(recs, "check-D1")
    if chk:
        rows.append(f"| D1 | T0+75 的前提（{len(chk['conds'])} 項） | "
                    + "、".join(f"{c['desc']}：{yn(c['ok'])}" for c in chk["conds"]) + " |")
    act = mk(recs, "D1-activeAt")
    stop = mk(recs, "D2-stop")
    pre = {}
    if act:
        for vm, lst in act["alerts"].items():
            for a in lst or []:
                pre[(vm, a["name"])] = a["activeAt"]
        rows.append("| D1 | T0+75 各 alert 的 state／restored／activeAt（停機前的值；牆上時間） | "
                    + "；".join(f"{SHORT[vm]} {a['name']} {a['state']} {str(a['restored']).lower()} {hms(epoch(a['activeAt']))}"
                               for vm, lst in act["alerts"].items() for a in (lst or [])) + " |")
        relay = [x for x in (act["state_fs"] or []) if x["labels"].get("alertname") == "LabRelay"]
        rows.append(f"| D1 | vm-state 裡 LabRelay 的 ALERTS_FOR_STATE 的 label | "
                    + ("、".join(f"`{lab(x['labels'])}`" for x in relay) or "沒有這條")
                    + f"；有 site=\"lab\"：{yn(any(x['labels'].get('site') == 'lab' for x in relay))} |")
        am75 = last_before(recs, act["mono"] + 0.01, am_names)
        rows.append(f"| D1 | T0+75 Alertmanager 的 active alert | {'、'.join(am75 or []) or '沒有'} |")
    if not stop:
        return out + rows + [""]
    # D2
    start = mk(recs, "D3-start")
    b0, b1 = mk(recs, "lab_b=0"), mk(recs, "lab_b=1")
    rows.append(f"| D2 | stop 三台（指令本身） | 約 {round(stop['cmd_s'], 1)} 秒；stop 回傳在 T0 後約 {round(t_of(stop) - T0)} 秒 |")
    if start:
        rows.append(f"| D2 | 三台停機的秒數（stop 回傳到 start 回傳，monotonic） | 約 {round(t_of(start) - t_of(stop))} 秒 |")
    if b0:
        sm = after(recs, b0["mono"], b1["mono"] if b1 else None)
        dt, _ = first(sm, lambda r: alert(r, C, "LabGap") is None)
        rows.append(f"| D2 | control 的 LabGap 在 lab_b=0 之後消失 | lab_b=0 後{sec(dt)} |")
    if b1:
        sm = after(recs, b1["mono"])
        dt, r = first(sm, lambda r: isinstance(alert(r, C, "LabGap"), dict))
        if dt is not None:
            a = alert(r, C, "LabGap")
            new = epoch(a["activeAt"]) != epoch(pre.get((C, "LabGap")))
            rows.append(f"| D2 | control 的 LabGap 在 lab_b=1 之後再出現 | lab_b=1 後{sec(dt)}；state {a['state']}；activeAt 和停機前不同：{yn(new)} |")
        else:
            rows.append(f"| D2 | control 的 LabGap 在 lab_b=1 之後再出現 | 沒有發生 |")
    sm = after(recs, t_of(stop))
    dt, _ = first(sm, lambda r: r["am"] is not None and not am_has(r, "LabKeep"))
    rows.append(f"| D2 | Alertmanager 的 LabKeep 從 active 清單消失 | stop 回傳後{sec(dt)} |")
    gone_dt = dt
    if dt is not None:
        prev = [r for d, r in sm if d < dt and am_has(r, "LabKeep")]
        if prev:
            k = next(a for a in prev[-1]["am"] if a["name"] == "LabKeep")
            ends = epoch(k["endsAt"])
            rows.append(f"| D2 | Alertmanager 的 LabKeep 消失前最後一筆的 endsAt | 比那一筆取樣的牆上時間晚約 {round(ends - prev[-1]['wall'])} 秒；"
                        f"比 stop 回傳的牆上時間晚約 {round(ends - stop['wall'])} 秒；"
                        f"消失後第一筆取樣的牆上時間晚於這個 endsAt：{yn(r_gone_wall(sm, dt) > ends)} |")
    if not start:
        return out + rows + [""]
    # D3
    up = after(recs, t_of(start))
    obs = f"觀察約 {round(up[-1][0]) if up else 0} 秒、{len(up)} 筆"
    fire_mono = {}
    for vm, name in ((M, "LabSteady"), (M, "LabGap"), (S, "LabShort"), (R, "LabRelay")):
        who = f"{SHORT[vm]} 的 {name}"
        _, desc = first_seen(up, vm, name, pre.get((vm, name)))
        rows.append(f"| D3 | {who} 第一次出現 | {desc} |")
        npend = sum(st(r, vm, name) == "pending" for _, r in up)
        rows.append(f"| D3 | {who} 是 pending 的取樣 | {npend}／{len(up)} 筆（{obs}） |")
        dt, r = first(up, lambda r: st(r, vm, name) == "firing")
        if dt is not None:
            fire_mono[(vm, name)] = r["mono"]
        rows.append(f"| D3 | {who} firing | " + (f"啟動後{sec(dt)}" if dt is not None else f"沒有發生（{obs}）") + " |")
        aas = sorted({a["activeAt"] for _, r in up for a in [alert(r, vm, name)] if isinstance(a, dict)})
        rows.append(f"| D3 | {who} 觀察期間出現過的 activeAt | {len(aas)} 個 |")
    nk = sum(isinstance(alert(r, M, "LabKeep"), dict) for _, r in up)
    rows.append(f"| D3 | main 的 LabKeep 出現過的取樣 | {nk}／{len(up)} 筆（{obs}） |")
    fromT0 = after(recs, T0)
    for name in ("LabSteady", "LabGap"):
        dt, r = first(fromT0, lambda r: st(r, C, name) == "firing")
        if dt is not None:
            fire_mono[(C, name)] = r["mono"]
            rows.append(f"| D3 | control 的 {name} firing | T0 後{sec(dt)} |")
        else:
            last = fromT0[-1]
            rows.append(f"| D3 | control 的 {name} firing | 沒有發生：觀察到 T0 後約 {round(last[0])} 秒仍是 {st(last[1], C, name)} |")
    nkf = sum(st(r, C, "LabKeep") == "firing" for _, r in fromT0)
    rows.append(f"| D3 | control 的 LabKeep 是 firing 的取樣（T0 到輪末） | {nkf}／{len(fromT0)} 筆 |")
    if (M, "LabGap") in fire_mono and (C, "LabGap") in fire_mono:
        rows.append(f"| D3 | main 的 LabGap 比 control 的 LabGap 早 firing | 約 {round(fire_mono[(C, 'LabGap')] - fire_mono[(M, 'LabGap')])} 秒（monotonic） |")
    elif (M, "LabGap") in fire_mono:
        rows.append(f"| D3 | main 的 LabGap 比 control 的 LabGap 早 firing | control 觀察到 T0 後約 {round(fromT0[-1][0])} 秒仍沒有 firing；"
                    f"main 在 T0 後約 {round(fire_mono[(M, 'LabGap')] - T0)} 秒 firing |")
    for name in ("LabSteady", "LabGap", "LabShort", "LabRelay"):
        before = any(am_has(r, name) for _, r in after(recs, T0, t_of(start)))
        dt, _ = first(up, lambda r: am_has(r, name))
        rows.append(f"| D3 | Alertmanager 的 {name} 出現 | 啟動後{sec(dt)}（停機前出現過：{yn(before)}） |")
    back = None
    if gone_dt is not None:
        back, _ = first(after(recs, t_of(stop) + gone_dt), lambda r: am_has(r, "LabKeep"))
    rows.append(f"| D3 | Alertmanager 的 LabKeep 消失後回來 | "
                + (f"stop 回傳後{sec(back)}" if back is not None else f"沒有（{obs}）") + " |")
    quotes = []
    for vm in (M, S, R, C):
        r_, q_ = log_summary("D3", vm, rnd, pick="restored to state at" if vm in (M, R, S) else None)
        rows += r_
        quotes += q_
    rq = restore_queries(rnd)
    for g in ("lab", "lab-short", "lab-relay"):
        qs = [q for q in rq if q["group"] == g]
        if qs:
            ps = sorted({"、".join(f"{k}={v}" for k, v in q["params"].items() if k != "time") for q in qs})
            rows.append(f"| D3 | vm-state 收到的還原查詢（alertgroup=\"{g}\"） | {len(qs)} 個；"
                        f"{'、'.join(sorted({q['alert'] for q in qs}))}；參數（time 以外）：{'；'.join(ps)} |")
        else:
            rows.append(f"| D3 | vm-state 收到的還原查詢（alertgroup=\"{g}\"） | 沒有 |")
    rows += export_rows("輪末", mk(recs, "export"))
    return out + rows + ["", "log 原句：", ""] + quotes


# ---------- nodata ----------

def nodata(recs):
    rnd = "nodata"
    out = ["## 輪 nodata（預期 6）", ""] + header(recs, rnd) + failed(recs)
    ready = mk(recs, "ready")
    out += versions_table(ready)
    M = "vmalert-main"
    rows = ["| 代號 | 項目 | 結果 |", "|---|---|---|"]
    rows += flags_rows("N0", ready["vmalerts"])
    dt, _ = first(after(recs, recs[0]["mono"]), lambda r: st(r, M, "LabSteady") == "firing")
    rows.append(f"| N0 | main 的 LabSteady firing | 開始取樣後{sec(dt)} |")
    n0 = mk(recs, "N0-end")
    if not n0:
        return out + rows + [""]
    aa0 = next(a["activeAt"] for a in n0["alerts"][M] if a["name"] == "LabSteady")
    rows.append(f"| N0 | N0 結束時 main 的 LabSteady 的 activeAt（牆上時間） | {hms(epoch(aa0))} |")
    rows.append(f"| N0 | N0 結束時 Alertmanager 有 LabSteady | {yn(am_has(samples([r for r in recs if r['mono'] <= n0['mono']])[-1], 'LabSteady'))} |")
    ds, ms_, ma, dd = mk(recs, "vm-data-stop"), mk(recs, "main-stop"), mk(recs, "main-start"), mk(recs, "vm-data-start")
    rows.append(f"| N1 | 順序與秒數（monotonic） | stop vm-data 回傳 → stop vmalert-main 回傳約 {round(t_of(ms_) - t_of(ds))} 秒 → "
                f"start vmalert-main 回傳約 {round(t_of(ma) - t_of(ds))} 秒"
                + (f" → start vm-data 回傳約 {round(t_of(dd) - t_of(ds))} 秒" if dd else "") + " |")
    win = after(recs, t_of(ma), t_of(dd) if dd else None)
    nal = sum(bool(r["vmalert"][M]) for _, r in win)
    nresp = sum(r["vmalert"][M] is not None for _, r in win)
    rows.append(f"| N1 | main 重啟後、vm-data 啟動前（約 {round(win[-1][0]) if win else 0} 秒）/api/v1/alerts 有 alert 的取樣 | "
                f"{nal}／{len(win)} 筆（有回應的 {nresp} 筆） |")
    bd = mk(recs, "N1-before-data")
    if bd:
        h = (bd["rules"] or {}).get("LabSteady") or {}
        rows.append(f"| N1 | 那段時間 `/api/v1/rules` 的 LabSteady | health {h.get('health')}；lastError：`{(h.get('lastError') or '')[:160]}` |")
    stored = [r for _, r in win if any(x["labels"].get("alertname") == "LabSteady" for x in (r["state_fs_last1h"] or []))]
    eq = all(abs(x["value"] - epoch(aa0)) < 1 for r in stored for x in r["state_fs_last1h"] if x["labels"].get("alertname") == "LabSteady")
    rows.append(f"| N1 | 那段時間 vm-state 查得到重啟前的 ALERTS_FOR_STATE（`last_over_time(ALERTS_FOR_STATE[1h])`，LabSteady） | "
                f"{len(stored)}／{len(win)} 筆查得到；值等於重啟前的 activeAt：{yn(stored and eq)} |")
    if dd:
        up = after(recs, t_of(dd))
        obs = f"觀察約 {round(up[-1][0]) if up else 0} 秒、{len(up)} 筆"
        dt, r = first(up, lambda r: isinstance(alert(r, M, "LabSteady"), dict))
        if dt is not None:
            a = alert(r, M, "LabSteady")
            same = abs(epoch(a["activeAt"]) - epoch(aa0)) < 1
            rows.append(f"| N1 | vm-data 啟動後 main 的 LabSteady 第一次出現 | start vm-data 回傳後{sec(dt)}；state {a['state']}；"
                        f"restored {str(a['restored']).lower()}；activeAt 和重啟前相同：{yn(same)} |")
        else:
            rows.append(f"| N1 | vm-data 啟動後 main 的 LabSteady 第一次出現 | 沒有發生（{obs}） |")
        dt, _ = first(up, lambda r: st(r, M, "LabSteady") == "firing")
        rows.append(f"| N1 | vm-data 啟動後 main 的 LabSteady firing | " + (f"start vm-data 回傳後{sec(dt)}" if dt is not None else f"沒有發生（{obs}）") + " |")
        aas = sorted({a["activeAt"] for _, r in up for a in [alert(r, M, "LabSteady")] if isinstance(a, dict)})
        rows.append(f"| N1 | vm-data 啟動後 LabSteady 出現過的 activeAt | {len(aas)} 個；其中等於重啟前的：{sum(abs(epoch(x) - epoch(aa0)) < 1 for x in aas)} 個 |")
    allN1 = after(recs, t_of(ds))
    miss = [(dt, r) for dt, r in allN1 if r["am"] is not None and not am_has(r, "LabSteady")]
    if miss:
        rows.append(f"| N1 | Alertmanager 的 LabSteady 不在 active 清單的取樣 | {len(miss)}／{len(allN1)} 筆；"
                    f"stop vm-data 回傳後約 {round(miss[0][0])} 秒到約 {round(miss[-1][0])} 秒 |")
    else:
        rows.append(f"| N1 | Alertmanager 的 LabSteady 不在 active 清單的取樣 | 0／{len(allN1)} 筆 |")
    r_, q_ = log_summary("N1", M, rnd, pick="failed to execute query", limit=240)
    rows += r_
    _, lines = log_lines(f"{M}-{rnd}.log")
    rows.append(f"| N1 | {M} 的 log：含 `error while restoring` 的行 | {sum('error while restoring' in l for l in lines)} |")
    rq = restore_queries(rnd)
    rows.append(f"| N1 | vm-state 收到的還原查詢（整輪） | {len(rq)} 個 |")
    e0, e1 = n0.get("error_metrics") or {}, (mk(recs, "N1-end") or {}).get("error_metrics") or {}
    names = sorted(set(e0) | set(e1))
    rows.append("| N1 | 名稱含 error 的 `vmalert_` metric：重啟前（N0 結束）→ 輪末 | "
                + "；".join(f"`{n}` {fmtv(e0.get(n))} → {fmtv(e1.get(n))}" for n in names) + " |")
    rows += export_rows("輪末", mk(recs, "export"), r"^LabSteady$")
    return out + rows + ["", "log 原句：", ""] + q_


def fmtv(v):
    if v is None:
        return "null"
    return str(int(v)) if float(v).is_integer() else str(round(v, 4))


# ---------- ha ----------

def ha(recs, rnd):
    out = [f"## 輪 {rnd}（預期 7）", ""] + header(recs, rnd) + failed(recs)
    ready = mk(recs, "ready")
    hb = mk(recs, "H1-b")
    out += versions_table(ready, {"vmalert-b": hb["b_info"]} if hb else None)
    A, B = "vmalert-a", "vmalert-b"
    rows = ["| 代號 | 項目 | 結果 |", "|---|---|---|"]
    rows.append(f"| H0 | vm-state 的旗標（`/flags`） | {'、'.join('`' + f + '`' for f in ready['vm_state_flags'])} |")
    rows += flags_rows("H0", ready["vmalerts"])
    if hb:
        rows += flags_rows("H1", {B: hb["b_info"]})
    dt, _ = first(after(recs, recs[0]["mono"]), lambda r: st(r, A, "LabHA") == "firing")
    rows.append(f"| H0 | a 的 LabHA firing | 開始取樣後{sec(dt)} |")
    h0 = mk(recs, "H0-end")
    if not h0:
        return out + rows + [""]
    TA = epoch(h0["TA"])
    rows.append(f"| H0 | TA（a 的 activeAt，牆上時間） | {hms(TA)} |")
    bs = mk(recs, "b-start")
    if hb and hb["alert"]:
        a = hb["alert"]
        TB = epoch(a["activeAt"])
        dt = hb["mono"] - t_of(bs)
        rows.append(f"| H1 | b 第一次啟動後出現 LabHA | b 啟動後{sec(dt)}；state {a['state']}；restored {str(a['restored']).lower()} |")
        rows.append(f"| H1 | TB（b 的 activeAt，牆上時間） | {hms(TB)}；TB 比 TA 晚約 {round(TB - TA)} 秒（牆上時間）；TB 等於 TA：{yn(abs(TB - TA) < 1)} |")
    else:
        TB = None
    _, blines = log_lines(f"{B}-{rnd}.log")
    hit = [l for l in blines if "error while restoring" in l]
    rows.append(f"| H1 | b 的 log：含 `error while restoring` 的行 | {len(hit)} |")
    quotes = ([f"{B}（第一行含 `error while restoring`，截短到 240 字）：", "", "```", hit[0][:240], "```", ""] if hit else [])

    def who(v):
        if v is None:
            return "null"
        if TA is not None and abs(v - TA) < 1:
            return "TA"
        if TB is not None and abs(v - TB) < 1:
            return "TB"
        return "其他"

    ex = mk(recs, "H1-export")
    if ex and ex.get("lines") is not None:
        per = {}
        for l in ex["lines"]:
            j = json.loads(l)
            for t, v in zip(j["timestamps"], j["values"]):
                per.setdefault(t, []).append(v)
        last = sorted(per)[-8:]
        pat = {}
        for t in last:
            k = "、".join(sorted(who(v) for v in per[t]))
            pat[k] = pat.get(k, 0) + 1
        rows.append(f"| H1 | vm-state 啟動後約 45 秒 export 的 series 數 | {len(ex['lines'])} 條 |")
        rows.append(f"| H1 | export 最近 {len(last)} 個時間戳，每個時間戳的值 | "
                    + "；".join(f"{k}：{n} 個時間戳" for k, n in sorted(pat.items())) + " |")
        dup = sum(len(per[t]) > 1 for t in per)
        both = sum({who(v) for v in per[t]} >= {"TA", "TB"} for t in per)
        rows.append(f"| H1 | export 全部 {len(per)} 個時間戳裡，同一個時間戳有 2 個以上的值 | {dup} 個（其中 TA、TB 都在的 {both} 個） |")
    ins = mk(recs, "H1-instant")
    if ins:
        for key, desc in (("plain", "即時查 `ALERTS_FOR_STATE{alertname=\"LabHA\"}`（不帶 time）"),
                          ("like_restore", "用還原查詢的參數形式查（time 是對齊 15 秒、往前 30 秒，lookback 1h）")):
            res = ["、".join(who(x["value"]) for x in r) if r else ("空" if r == [] else "失敗") for r in ins[key]]
            cnt = {}
            for x in res:
                cnt[x] = cnt.get(x, 0) + 1
            rows.append(f"| H1 | {desc} 連續 5 次 | " + "；".join(f"{k}：{n} 次" for k, n in sorted(cnt.items())) + " |")
    ast, ass = mk(recs, "a-stop"), mk(recs, "a-start")
    if ass:
        up = after(recs, t_of(ass))
        obs = f"觀察約 {round(up[-1][0]) if up else 0} 秒、{len(up)} 筆"
        dt, r = first(up, lambda r: isinstance(alert(r, A, "LabHA"), dict))
        if dt is not None:
            a = alert(r, A, "LabHA")
            rows.append(f"| H2 | a 重啟後 LabHA 第一次出現 | a 啟動後{sec(dt)}；state {a['state']}；restored {str(a['restored']).lower()}；"
                        f"activeAt 是 {who(epoch(a['activeAt']))} |")
        else:
            rows.append(f"| H2 | a 重啟後 LabHA 第一次出現 | 沒有發生（{obs}） |")
        for vm in (A, B):
            pre_state = last_before(recs, t_of(ast), lambda r: st(r, vm, "LabHA"))
            dt, _ = first(up, lambda r: st(r, vm, "LabHA") == "firing")
            rows.append(f"| H2 | {SHORT[vm]} 的 LabHA firing | " + (f"a 啟動後{sec(dt)}" if dt is not None else f"沒有發生（{obs}）")
                        + f"（a 停機前 {SHORT[vm]} 是 {pre_state}） |")
        bsa = sorted({who(epoch(x["activeAt"])) for _, r in up for x in [alert(r, B, "LabHA")] if isinstance(x, dict)})
        rows.append(f"| H2 | b 的 LabHA 在這段時間的 activeAt | {'、'.join(bsa) or '沒有'} |")
        allH2 = after(recs, t_of(ast))
        miss = [(dt, r) for dt, r in allH2 if r["am"] is not None and not am_has(r, "LabHA")]
        base = t_of(ass) - t_of(ast)
        if miss:
            rows.append(f"| H2 | Alertmanager 的 active 清單沒有 LabHA 的取樣（a stop 回傳到輪末） | {len(miss)}／{len(allH2)} 筆；"
                        f"a 啟動後約 {round(miss[0][0] - base)} 秒到約 {round(miss[-1][0] - base)} 秒 |")
        else:
            rows.append(f"| H2 | Alertmanager 的 active 清單沒有 LabHA 的取樣（a stop 回傳到輪末） | 0／{len(allH2)} 筆 |")
        r_, q_ = log_summary("H2", A, rnd, pick="restored to state at", limit=240)
        rows += r_
        quotes += q_
        r_, _ = log_summary("H2", B, rnd)
        rows += r_
        # vmalert 送的還原查詢 time 是 RFC3339；driver 在 H1 用同樣參數形式查的那 5 次 time 是 epoch 秒
        vq = [q for q in restore_queries(rnd) if "T" in q["params"].get("time", "")]
        rows.append(f"| H2 | vm-state 收到 vmalert 送的還原查詢（整輪，time 是 RFC3339 的） | {len(vq)} 個 |")
    rows += export_rows("輪末", mk(recs, "export"))
    # ha 與 ha-dedup 的表格式相同，代號後面加輪名，讓每一列只對得到一輪
    rows = [re.sub(r"^\| (H\d|輪末) \|", lambda m: f"| {m.group(1)}（{rnd}） |", r) for r in rows]
    return out + rows + ["", "log 原句：", ""] + quotes


def main():
    date = None
    body = []
    for rnd in ROUNDS:
        recs = load(rnd)
        if recs is None:
            body += [f"## 輪 {rnd}", "", "沒有取樣檔（這一輪沒有跑）。", ""]
            continue
        date = date or datetime.fromtimestamp(recs[0]["wall"], timezone.utc).strftime("%Y-%m-%d")
        body += {"downtime": downtime, "nodata": nodata}.get(rnd, lambda r: ha(r, rnd))(recs)
    head = [f"# exp-vm-restore 結果（{date}）", "",
            "`python3 run.py downtime`、`nodata`、`ha`、`ha-dedup` 各跑一次，再 `python3 summarize.py > results/run-YYYYMMDD.md`。"
            "原始取樣：`results/<輪>.jsonl`；vmalert 的 log（篩過）：`results/<容器>-<輪>.log`；vm-state 收到的還原查詢：`results/vm-state-<輪>.log`。",
            "秒數一律是 monotonic 相減，從表中寫明的起點（docker compose 指令回傳、改值）到第一筆符合條件的取樣，每 5 秒一筆，誤差約 ±5 秒。"
            "activeAt、樣本時間戳、log 的時間是牆上時間（UTC），只比一不一樣、誰早誰晚。"
            "export 的值是 null 的是 stale marker。", ""]
    print("\n".join(head + body))


if __name__ == "__main__":
    main()
