"""把 results/state-a.jsonl、state-b.jsonl、state-c.jsonl 與 vmalert-main-*.log 整理成人讀的結果檔（Markdown），寫到 stdout。

秒數從各個 mark（docker compose stop／start 回傳後）算起，是第一筆符合條件的取樣（每 5 秒一筆），誤差約 ±5 秒；牆上時間。
"""
import json, os, re, time
from datetime import datetime, timezone

RES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
ALERT = "LabAlways"
FS = f'ALERTS_FOR_STATE{{alertname="{ALERT}"}}'
AL = f'ALERTS{{alertname="{ALERT}"}}'


def load(mode):
    with open(os.path.join(RES, f"state-{mode}.jsonl")) as f:
        return [json.loads(l) for l in f if l.strip()]


def load_log(mode):
    """[(epoch, 原始行)]；第一行是說明。"""
    out = []
    with open(os.path.join(RES, f"vmalert-main-{mode}.log")) as f:
        for l in f:
            l = l.rstrip("\n")
            m = re.match(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?Z", l)
            if m:
                t = datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
                out.append((t + float(m.group(2) or 0), l))
    return out


def mark(recs, name):
    return next(r for r in recs if r.get("mark") == name)


def has(recs, name):
    return any(r.get("mark") == name for r in recs)


def window(recs, start, end):
    t0, t1 = mark(recs, start)["t"], mark(recs, end)["t"]
    return [(r["t"] - t0, r) for r in recs if "mark" not in r and t0 <= r["t"] < t1]


def first(samples, pred):
    for s, r in samples:
        if pred(r):
            return s
    return None


def sec(s):
    return "沒有發生" if s is None else f"約 {round(s)} 秒"


def epoch(ts):
    """RFC3339（可能帶奈秒）轉 epoch 秒；None 或零值回 None。"""
    if not ts or ts.startswith("0001-"):
        return None
    m = re.match(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?(Z|[+-]\d\d:\d\d)$", ts)
    if not m:
        return None
    t = datetime.fromisoformat(m.group(1) + ("+00:00" if m.group(3) == "Z" else m.group(3))).timestamp()
    return t + float(m.group(2) or 0)


def mstate(r):
    """vmalert-main 上 LabAlways 的 state；連不上 'n/a'，沒有這條 None。"""
    if r["main_alerts"] is None:
        return "n/a"
    return r["main_alerts"][0]["state"] if r["main_alerts"] else None


def active_at(r):
    return r["main_alerts"][0]["activeAt"] if r.get("main_alerts") else None


def obs_state(r, name):
    if r["obs_alerts"] is None:
        return "n/a"
    st = [a["state"] for a in r["obs_alerts"] if a["name"] == name]
    return "firing" if "firing" in st else ("pending" if "pending" in st else None)


def am_alert(r):
    """Alertmanager 上的 LabAlways：dict／None（沒有）／'n/a'（連不上）。"""
    if r["am"] is None:
        return "n/a"
    return next((a for a in r["am"] if a["key"].split("|")[0] == ALERT), None)


def fs_values(r):
    """vm-state 的 ALERTS_FOR_STATE：值的清單；連不上 None。"""
    if r["state_for_state"] is None:
        return None
    return [x["value"] for x in r["state_for_state"]]


def rw(r, name):
    return None if r.get("main_rw") is None else r["main_rw"].get(name)


def fmt(v):
    if v is None:
        return "null"
    return str(int(v)) if float(v).is_integer() else str(round(v, 4))


def last_before(recs, t, f):
    vals = [f(r) for r in recs if "mark" not in r and r["t"] < t and f(r) is not None]
    return vals[-1] if vals else None


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%H:%M:%S")


def meta_ever(samples):
    return sorted({f'{a["name"]}{{job="{a["job"]}"}}' if a["job"] else a["name"]
                   for _, r in samples for a in (r["obs_alerts"] or [])})


def rw_names(recs):
    return sorted({k for r in recs if "mark" not in r for k in (r.get("main_rw") or {})})


COUNTERS = ["vmalert_remotewrite_errors_total", "vmalert_remotewrite_dropped_rows_total",
            "vmalert_remotewrite_sent_rows_total", "vmalert_remotewrite_total"]


def r0(recs, mode):
    info = mark(recs, "r0-info")
    w = window(recs, "r0-warmup", "r0-info")
    last = w[-1][1]
    out = [f"### 輪 {mode}", "",
           "| 元件 | 版本（`/metrics` 的 `vm_app_version` 的 `short_version`；Alertmanager 是 `alertmanager_build_info` 的 `version`） |",
           "|---|---|"]
    for k, v in info["versions"].items():
        m = re.search(r'short_version="([^"]+)"', v or "") or re.search(r'[{,]version="([^"]+)"', v or "")
        out.append(f"| {k} | {m.group(1) if m else 'null'} |")
    out.append("")
    pend = first(w, lambda r: mstate(r) in ("pending", "firing"))
    fire = first(w, lambda r: mstate(r) == "firing")
    fs1 = first(w, lambda r: bool(fs_values(r)))
    al1 = first(w, lambda r: bool(r["state_alerts"]))
    t0 = mark(recs, "r0-warmup")["t"]
    aa = active_at(last)
    aa_rel = None if epoch(aa) is None else epoch(aa) - t0
    fsv = fs_values(last) or []
    fs_eq = "沒有資料" if not fsv else ("是" if epoch(aa) is not None and all(abs(v - epoch(aa)) < 1 for v in fsv)
                                       else f"否（值 {', '.join(fmt(v) for v in fsv)}、activeAt {fmt(epoch(aa))}）")
    alerts_states = sorted({x["metric"].get("alertstate", "") for x in (last["state_alerts"] or [])})
    groups = info["observer_groups"]
    notok = sum(len(g["not_ok"]) for g in groups)
    restore = sorted({k for _, r in w for k in (r.get("main_restore_metrics") or {})})
    out += [
        f"| R0 | 輪 {mode} | 項目 | 結果 |", "|---|---|---|---|",
        f"| R0 | 輪 {mode} | {ALERT} 第一次出現（pending） | 開始後{sec(pend)} |",
        f"| R0 | 輪 {mode} | {ALERT} firing | 開始後{sec(fire)} |",
        f"| R0 | 輪 {mode} | {ALERT} 的 activeAt | 開始後約 {round(aa_rel) if aa_rel is not None else 'null'} 秒（firing 比 activeAt 晚約 {round(fire - aa_rel) if fire is not None and aa_rel is not None else 'null'} 秒） |",
        f"| R0 | 輪 {mode} | vm-state 的 ALERTS_FOR_STATE 第一次查得到 | 開始後{sec(fs1)}（ALERTS 第一次查得到：開始後{sec(al1)}） |",
        f"| R0 | 輪 {mode} | 暖機結束時 ALERTS_FOR_STATE 的 series 數與值 | {len(fsv)} 條；值等於 activeAt 的 epoch 秒：{fs_eq} |",
        f"| R0 | 輪 {mode} | 暖機結束時 vm-state 的 ALERTS 的 alertstate | {'、'.join(alerts_states) if alerts_states else '沒有資料'} |",
    ]
    for c in COUNTERS:
        out.append(f"| R0 | 輪 {mode} | 暖機結束時 {c} | {fmt(rw(last, c))} |")
    out += [
        f"| R0 | 輪 {mode} | 暖機期間曾經 pending／firing 的 Meta… | {'、'.join(meta_ever(w)) or '沒有'} |",
        f"| R0 | 輪 {mode} | observer 載入 {len(groups)} 個 group、{sum(g['rules'] for g in groups)} 條 rule | health 不是 ok 的 rule：{notok} 條 |",
        f"| R0 | 輪 {mode} | vmalert-main 名稱含 restore 的 metric | {'、'.join(restore) if restore else '沒有'} |",
        f"| R0 | 輪 {mode} | vmalert-main `/flags` 裡 remoteWrite／remoteRead／rule. 開頭的非預設旗標 | {'、'.join('`' + f + '`' for f in info['main_flags'])} |",
        "",
    ]
    return out


def log_lines(log, t_from, t_to, pat):
    return [l for t, l in log if t_from <= t < t_to and re.search(pat, l, re.I)]


def quote(lines, limit=3):
    return ["```"] + lines[:limit] + ["```"] if lines else ["（沒有符合的行）"]


def r1(recs, log):
    stop, start = mark(recs, "main-stop"), mark(recs, "main-start")
    down = window(recs, "main-stop", "main-start")
    up = window(recs, "main-start", "end")
    aa0 = last_before(recs, stop["t"], active_at)
    am0 = last_before(recs, stop["t"], lambda r: (am_alert(r) or {}).get("startsAt") if isinstance(am_alert(r), dict) else None)
    mp = first(up, lambda r: mstate(r) in ("pending", "firing"))
    st1 = mstate(dict(up)[mp]) if mp is not None else "—"
    aa1 = active_at(dict(up)[mp]) if mp is not None else None
    mf = first(up, lambda r: mstate(r) == "firing")
    resp = first(up, lambda r: r["main_alerts"] is not None)
    all_aa = sorted({active_at(r) for _, r in up if active_at(r)})
    gone = first(down + up, lambda r: am_alert(r) is None)
    am_after = [am_alert(r) for _, r in up if isinstance(am_alert(r), dict)]
    am1 = am_after[-1]["startsAt"] if am_after else None
    fs_after = [fs_values(r) for _, r in up if fs_values(r)]
    o = [
        "| R1 | 項目 | 結果 |", "|---|---|---|",
        f"| R1 | stop／start 指令本身 | {stop['cmd_s']} 秒／{start['cmd_s']} 秒 |",
        f"| R1 | 重啟前 {ALERT} 的 activeAt | {aa0} |",
        f"| R1 | 啟動後 /api/v1/alerts 第一次有回應 | 啟動後{sec(resp)} |",
        f"| R1 | 啟動後 {ALERT} 第一次出現（state {st1}） | 啟動後{sec(mp)} |",
        f"| R1 | 啟動後 {ALERT} firing | 啟動後{sec(mf)} |",
        f"| R1 | 啟動後 {ALERT} 的 activeAt | {aa1}（和重啟前相同：{'是' if aa1 == aa0 else '否'}；觀察期間出現過的 activeAt：{len(all_aa)} 個） |",
        f"| R1 | Alertmanager 的 {ALERT} 在重啟前後消失過 | " + (f"有（停機後{sec(gone)}）" if gone is not None else "沒有") + " |",
        f"| R1 | Alertmanager 上 {ALERT} 的 startsAt | 重啟前 {am0} → 輪末 {am1}（相同：{'是' if am0 == am1 else '否'}） |",
        f"| R1 | 啟動後 vm-state 的 ALERTS_FOR_STATE 值 | {'、'.join(sorted({fmt(v) for vs in fs_after for v in vs})) or '沒有資料'}（重啟前 activeAt 的 epoch 秒：{fmt(epoch(aa0))}） |",
        "",
        f"啟動後（{iso(start['t'])} UTC 起）vmalert-main log 裡含 restor 的行（逐字）：", "",
    ] + quote(log_lines(log, start["t"] - 2, mark(recs, "end")["t"], r"restor")) + [""]
    return o, down, up


WRITE_FAIL = ["vmalert_remotewrite_errors_total", "vmalert_remotewrite_dropped_rows_total"]


def counter_rows(tag, recs, t_down, t_up, d):
    o = []
    for c in COUNTERS:
        if c in WRITE_FAIL:
            o.append(fail_row(tag, recs, t_down, t_up, d, c))
            continue
        v0, v1 = last_before(recs, t_down, lambda r: rw(r, c)), last_before(recs, t_up, lambda r: rw(r, c))
        v2 = last_before(recs, mark(recs, "end")["t"], lambda r: rw(r, c))
        inc = first(d, lambda r: rw(r, c) is not None and v0 is not None and rw(r, c) > v0)
        o.append(f"| {tag} | {c} | 停機前 {fmt(v0)} → vm-state 啟動前 {fmt(v1)}（停機期間 +{fmt(v1 - v0) if None not in (v0, v1) else 'null'}，"
                 f"停機後{sec(inc)}第一次增加）；輪末 {fmt(v2)} |")
    return o


def fail_row(tag, recs, t_down, t_up, d, c):
    """Three samples: last before the stop mark, last before the start mark, first after the start mark; then whether it grew later."""
    f = lambda r: rw(r, c)
    v0, v1 = last_before(recs, t_down, f), last_before(recs, t_up, f)
    inc = first(d, lambda r: f(r) is not None and v0 is not None and f(r) > v0)
    after = [(r["t"] - t_up, f(r)) for r in recs if "mark" not in r and r["t"] >= t_up and f(r) is not None]
    if after:
        s2, v2 = after[0]
        later = any(v > v2 for _, v in after[1:])
        a = f"vm-state 啟動標記後第一筆 {fmt(v2)}（啟動後{sec(s2)}）；之後" + ("有再增加" if later else "沒有再增加")
    else:
        a = "vm-state 啟動標記後沒有取樣"
    return (f"| {tag} | {c} | 停機前最後一筆 {fmt(v0)} → vm-state 啟動標記前最後一筆 {fmt(v1)}"
            f"（停機期間 +{fmt(v1 - v0) if None not in (v0, v1) else 'null'}，停機後{sec(inc)}第一次增加）→ {a} |")


def ts_rows(tag, recs, t_down, t_up):
    """輪末 export 的原始時間戳：停機那段的樣本數、同長度對照段的樣本數、最長間隔落在哪裡（相對 vm-state 停機）。"""
    ex = mark(recs, "export")
    w = t_up - t_down
    o = []
    for q, ts in ex["timestamps"].items():
        if ts is None:
            o.append(f"| {tag} | vm-state 的 {q} 原始樣本 | export 失敗 |")
            continue
        n_down = sum(1 for t in ts if t_down <= t < t_up)
        n_before = sum(1 for t in ts if t_down - w <= t < t_down)
        gaps = [(b - a, a, b) for a, b in zip(ts, ts[1:])]
        g = max(gaps) if gaps else None
        gtxt = "—" if g is None else f"約 {round(g[0])} 秒（停機後 {round(g[1] - t_down)} 秒到 {round(g[2] - t_down)} 秒之間沒有樣本）"
        o.append(f"| {tag} | vm-state 的 {q} 原始樣本（時間戳在停機那 {round(w)} 秒內／停機前同長度） | {n_down} 筆／{n_before} 筆；最長間隔 {gtxt} |")
    lag = [ex["t"] - ts[-1] for ts in ex["timestamps"].values() if ts]
    if lag:
        o.append(f"| {tag} | 輪末 export 時，最新一筆樣本的時間戳比牆上時間早 | 約 {round(min(lag))} 秒 |")
    return o


def r2(recs, log):
    stop, start = mark(recs, "state-stop"), mark(recs, "state-start")
    down = window(recs, "state-stop", "state-start")
    up = window(recs, "state-start", "end")
    states = [mstate(r) for _, r in down]
    i0, i1 = last_before(recs, stop["t"], lambda r: r["main_iteration_total"]), last_before(recs, start["t"], lambda r: r["main_iteration_total"])
    p = first(down + up, lambda r: obs_state(r, "MetaNoRuleWrites") in ("pending", "firing"))
    f = first(down + up, lambda r: obs_state(r, "MetaNoRuleWrites") == "firing")
    clear = first(up, lambda r: obs_state(r, "MetaNoRuleWrites") is None) if f is not None or p is not None else None
    rates = {}
    for _, r in down + up:
        for k, v in (r["rw_err_rate"] or {}).items():
            rates[k] = max(rates.get(k, 0), v)
    aas = sorted({active_at(r) for _, r in down + up if active_at(r)})
    am_gone = first(down + up, lambda r: am_alert(r) is None)
    o = ["| R2 | 項目 | 結果 |", "|---|---|---|",
         f"| R2 | stop／start 指令本身 | {stop['cmd_s']} 秒／{start['cmd_s']} 秒 |"]
    o += counter_rows("R2", recs, stop["t"], start["t"], down)
    o += [
        f"| R2 | 停機期間 vmalert-main 的 {ALERT} 是 firing 的取樣 | {sum(1 for s in states if s == 'firing')}／{len(states)} 筆 |",
        f"| R2 | 停機期間 vmalert_iteration_total | 停機前 {fmt(i0)} → vm-state 啟動前 {fmt(i1)}（+{fmt(i1 - i0) if None not in (i0, i1) else 'null'}） |",
        f"| R2 | 整輪 {ALERT} 的 activeAt 個數 | {len(aas)} 個 |",
        f"| R2 | Alertmanager 的 {ALERT} 消失過 | " + (f"有（停機後{sec(am_gone)}）" if am_gone is not None else "沒有") + " |",
        f"| R2 | MetaNoRuleWrites pending | 停機後{sec(p)} |",
        f"| R2 | MetaNoRuleWrites firing | 停機後{sec(f)} |",
        f"| R2 | rate(vmalert_remotewrite_errors_total[2m]) 各 job 的最大值 | {'、'.join(f'{k}={round(v, 4)}' for k, v in sorted(rates.items())) or 'null'} |",
        f"| R2 | 停機期間曾經 pending／firing 的 Meta… | {'、'.join(meta_ever(down)) or '沒有'} |",
        f"| R2 | MetaNoRuleWrites 解除 | " + (f"啟動後{sec(clear)}" if clear is not None else
                                         ("沒有 pending／firing 過" if p is None else f"沒有解除（啟動後觀察約 {round(up[-1][0])} 秒）")) + " |",
    ]
    o += ts_rows("R2", recs, stop["t"], start["t"]) + [""]
    wl = log_lines(log, stop["t"], start["t"], r"remotewrite|remote write")
    o += [f"停機期間（{iso(stop['t'])}–{iso(start['t'])} UTC）vmalert-main log 裡含 remotewrite／remote write 的行：{len(wl)} 行，其中含 drop 的 "
          f"{sum(1 for l in wl if re.search('drop', l, re.I))} 行。第一行與第一個含 drop 的行（逐字）：", ""]
    o += quote(wl[:1] + [l for l in wl if re.search("drop", l, re.I)][:1]) + [""]
    return o, down, up


def r3(recs, log):
    sstop, mstop, mstart, sstart = (mark(recs, n) for n in ("state-stop", "main-stop", "main-start", "state-start"))
    end = mark(recs, "end")
    pre = window(recs, "state-stop", "main-stop")
    gap = window(recs, "main-stop", "main-start")
    mid = window(recs, "main-start", "state-start")
    after = window(recs, "state-start", "end")
    aa0 = last_before(recs, sstop["t"], active_at)
    from_start = mid + [(s + (sstart["t"] - mstart["t"]), r) for s, r in after]
    resp = first(from_start, lambda r: r["main_alerts"] is not None)
    mp = first(from_start, lambda r: mstate(r) in ("pending", "firing"))
    st1 = mstate(dict(from_start)[mp]) if mp is not None else "—"
    aa1 = active_at(dict(from_start)[mp]) if mp is not None else None
    mf = first(from_start, lambda r: mstate(r) == "firing")
    aa_end = active_at(after[-1][1]) if after else None
    aa_after = sorted({active_at(r) for _, r in after if active_at(r)})
    all_s = pre + [(s + (mstop["t"] - sstop["t"]), r) for s, r in gap] + \
        [(s + (mstart["t"] - sstop["t"]), r) for s, r in mid] + [(s + (sstart["t"] - sstop["t"]), r) for s, r in after]
    gone = first(all_s, lambda r: am_alert(r) is None)
    back = first([(s, r) for s, r in all_s if gone is not None and s > gone], lambda r: isinstance(am_alert(r), dict))
    e_pre0 = last_before(recs, sstop["t"], lambda r: rw(r, "vmalert_remotewrite_errors_total"))
    e_pre = first(pre, lambda r: rw(r, "vmalert_remotewrite_errors_total") is not None and rw(r, "vmalert_remotewrite_errors_total") > e_pre0)
    p = first(all_s, lambda r: obs_state(r, "MetaNoRuleWrites") in ("pending", "firing"))
    f = first(all_s, lambda r: obs_state(r, "MetaNoRuleWrites") == "firing")
    o = ["| R3 | 項目 | 結果 |", "|---|---|---|",
         f"| R3 | vm-state 停機後幾秒 stop vmalert-main、幾秒 start、幾秒 start vm-state | 約 {round(mstop['t'] - sstop['t'])}／{round(mstart['t'] - sstop['t'])}／{round(sstart['t'] - sstop['t'])} 秒 |",
         f"| R3 | vmalert-main 的 docker compose start 指令本身 | {mstart['cmd_s']} 秒 |",
         f"| R3 | 重啟前 {ALERT} 的 activeAt | {aa0} |",
         f"| R3 | vmalert-main 停機前的 vmalert_remotewrite_errors_total 第一次增加 | vm-state 停機後{sec(e_pre)} |",
         f"| R3 | 啟動後 /api/v1/alerts 第一次有回應 | vmalert-main 啟動後{sec(resp)} |",
         f"| R3 | 啟動後 {ALERT} 第一次出現（state {st1}） | vmalert-main 啟動後{sec(mp)} |",
         f"| R3 | 啟動後 {ALERT} firing | vmalert-main 啟動後{sec(mf)} |",
         f"| R3 | 啟動後 {ALERT} 的 activeAt | {aa1}（和重啟前相同：{'是' if aa1 == aa0 else '否'}） |",
         f"| R3 | vm-state 回來之後 {ALERT} 的 activeAt | 出現過 {len(aa_after)} 個；輪末 {aa_end}（變回重啟前的值：{'是' if aa_end == aa0 else '否'}） |",
         f"| R3 | Alertmanager 的 {ALERT} 消失 | " + (f"vm-state 停機後{sec(gone)}" if gone is not None else "沒有消失") + " |",
         f"| R3 | Alertmanager 的 {ALERT} 回來 | " + (f"vm-state 停機後{sec(back)}（消失約 {round(back - gone)} 秒）" if back is not None else
                                                   ("—" if gone is None else "觀察期間沒有回來")) + " |",
         f"| R3 | MetaNoRuleWrites pending／firing | vm-state 停機後{sec(p)}／{sec(f)} |",
         f"| R3 | 整輪曾經 pending／firing 的 Meta… | {'、'.join(meta_ever(all_s)) or '沒有'} |",
         ]
    o += ts_rows("R3", recs, sstop["t"], sstart["t"]) + [""]
    o += [f"vmalert-main 啟動後（{iso(mstart['t'])} UTC 起）log 裡含 restor 的行（逐字）：", ""]
    o += quote(log_lines(log, mstart["t"] - 2, end["t"], r"restor")) + [""]
    return o, all_s, mstart, sstart, sstop


def changes(samples, label):
    out, prev = [], None
    for s, r in samples:
        am = am_alert(r)
        fs = fs_values(r)
        cur = (f"main={mstate(r) or '無'} activeAt={active_at(r) or '-'} | "
               f"AM={'n/a' if am == 'n/a' else ('有' if am else '無')} | "
               f"FOR_STATE={'null' if fs is None else len(fs)} | "
               f"rw_err={fmt(rw(r, 'vmalert_remotewrite_errors_total'))} dropped={fmt(rw(r, 'vmalert_remotewrite_dropped_rows_total'))} | "
               f"NoRuleWrites={obs_state(r, 'MetaNoRuleWrites') or '無'}")
        key = re.sub(r"rw_err=\S+ dropped=\S+", "", cur)
        if key != prev:
            out.append(f"{label}+{round(s):>4}s  {cur}")
            prev = key
    return out


def main():
    ra, rb, rc = load("a"), load("b"), load("c")
    la, lb, lc = load_log("a"), load_log("b"), load_log("c")
    day = time.strftime("%Y-%m-%d", time.localtime(ra[0]["t"]))
    dur = lambda recs: round((mark(recs, "end")["t"] - recs[0]["t"]) / 60, 1)
    L = [f"# exp-vm-state 結果（{day}）", "",
         "`python3 run.py a`、`b`、`c` 各跑一次，再 `python3 summarize.py > results/run-YYYYMMDD.md`。"
         "原始取樣：`state-a.jsonl`、`state-b.jsonl`、`state-c.jsonl`；vmalert-main 的 log（篩過）：`vmalert-main-a.log`、`-b.log`、`-c.log`。",
         "秒數從 `docker compose stop`／`start` 回傳後算起，是第一筆符合條件的取樣，每 5 秒一筆，誤差約 ±5 秒；牆上時間。log 的時間是 UTC。",
         f"每輪時間（從開始取樣到結束）：a 約 {dur(ra)} 分、b 約 {dur(rb)} 分、c 約 {dur(rc)} 分（另加啟動與 down 的時間）。", "",
         "vmalert-main 的 `/metrics` 裡 `vmalert_remotewrite_` 開頭的名稱（不含 `_bucket`）：" + "、".join(f"`{n}`" for n in rw_names(ra)), "",
         "## R0 起始狀態", ""]
    L += r0(ra, "a") + r0(rb, "b") + r0(rc, "c")
    o1, d1, u1 = r1(ra, la)
    L += ["## R1 vm-state 正常時重啟 vmalert-main（輪 a）", ""] + o1
    o2, d2, u2 = r2(rb, lb)
    L += ["## R2 停 vm-state 150 秒，不重啟 vmalert（輪 b）", ""] + o2
    o3, s3, mstart, sstart, sstop = r3(rc, lc)
    L += ["## R3 vm-state 停著的時候重啟 vmalert-main（輪 c）", ""] + o3
    L += ["## 逐筆變化", "",
          "只列和前一筆不同的取樣（rw_err、dropped 只變數字時不另列）。`main` 是 vmalert-main 上 LabAlways 的 state（n/a＝連不上）與 activeAt，"
          "`AM` 是 Alertmanager 上有沒有 LabAlways，`FOR_STATE` 是 vm-state 查到的 ALERTS_FOR_STATE series 數（null＝連不上），"
          "`NoRuleWrites` 是 observer 上 MetaNoRuleWrites 的 state。", "",
          "### R1", "", "```"] + changes(d1, "停機") + changes(u1, "啟動") + ["```", "",
          "### R2", "", "```"] + changes(d2, "停機") + changes(u2, "啟動") + ["```", "",
          "### R3（秒數從 vm-state 停機算起）", "", "```"] + changes(s3, "vm-state 停機") + ["```", ""]
    print("\n".join(L))


if __name__ == "__main__":
    main()
