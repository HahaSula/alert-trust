"""把 results/up-u1.jsonl 與 results/up-u2.jsonl 整理成人讀的結果檔（Markdown），寫到 stdout。

秒數從各個 mark（docker compose stop／start 回傳後）算起，是第一筆符合條件的取樣（每 5 秒一筆），誤差約 ±5 秒；牆上時間。
「查不到」是查詢成功、結果裡沒有那個 job（空）；「查詢失敗」是連不上或回應錯誤（null）。兩者分開計。
"""
import json, os, re, time

RES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
SCRAPE = 15
JOBS = ("vmagent", "lab", "victoriametrics")
SELF = ("SelfFreshLab", "SelfFreshAgent", "SelfTargetDown")


def load(mode):
    with open(os.path.join(RES, f"up-{mode}.jsonl")) as f:
        return [json.loads(l) for l in f if l.strip()]


def mark(recs, name):
    return next(r for r in recs if r.get("mark") == name)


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


def span(samples):
    return round(samples[-1][0]) if samples else 0


def fmt(v):
    if v is None:
        return "null"
    if isinstance(v, str):
        return v
    return str(int(v)) if float(v).is_integer() else str(round(v, 1))


def last_until(recs, t, f, inclusive=False):
    """t 之前（inclusive 時含 t）最後一筆取樣的 f 值（略過 None）。"""
    vals = [f(r) for r in recs if "mark" not in r and (r["t"] <= t if inclusive else r["t"] < t) and f(r) is not None]
    return vals[-1] if vals else None


def vm_job(r, job, key="vm_up"):
    """'失敗'（查詢失敗）、'空'（查詢成功但沒有這個 job）或值。"""
    if r[key] is None:
        return "失敗"
    return r[key].get(job, "空")


def self_state(r, name):
    if r["self_alerts"] is None:
        return "n/a"
    st = [a["state"] for a in r["self_alerts"] if a["name"] == name]
    return "firing" if "firing" in st else ("pending" if "pending" in st else None)


def obs_state(r, name, job=None):
    if r["obs_alerts"] is None:
        return "n/a"
    st = [a["state"] for a in r["obs_alerts"] if a["name"] == name and (job is None or a["job"] == job)]
    return "firing" if "firing" in st else ("pending" if "pending" in st else None)


def am_has(r, name, job=None):
    """True／False；Alertmanager 連不上回 None。"""
    if r["am"] is None:
        return None
    return any(k.split("|")[0] == name and (job is None or k.split("|")[1] == job) for k in r["am"])


def age(r, key):
    """'失敗'、'空'（0 個 series）或秒數。"""
    a = r[key]
    if a is None:
        return "失敗"
    return "空" if a["n"] == 0 else a["v"]


def recover(down, up, pred):
    """恢復的時間：停機最後一筆（啟動 mark 之前）已經符合時，回「啟動前已符合（停機後約 X 秒起）」，
    不算成啟動後；否則回啟動後第一筆符合的秒數。"""
    if down and pred(down[-1][1]):
        i = len(down) - 1
        while i > 0 and pred(down[i - 1][1]):
            i -= 1
        return f"啟動 mark 之前已符合（停機後約 {round(down[i][0])} 秒起連續符合）"
    s = first(up, pred)
    return f"啟動後{sec(s)}" if s is not None else f"沒有發生（啟動後觀察約 {span(up)} 秒）"


def clear_txt(down, up, pred_active):
    """一條 alert 的解除：整段沒有 pending／firing 過時照寫。"""
    if not any(pred_active(r) for _, r in down + up):
        return "沒有 pending／firing 過"
    return recover(down, up, lambda r: not pred_active(r))


def meta_ever(samples):
    return sorted({f'{a["name"]}{{job="{a["job"]}"}}' if a["job"] else a["name"]
                   for _, r in samples for a in (r["obs_alerts"] or [])})


def tally(samples, f):
    """依 f 的值分類計數：'1：n 筆、空：m 筆…'。"""
    cnt = {}
    for _, r in samples:
        v = f(r)
        k = fmt(v) if isinstance(v, (int, float)) else str(v)
        cnt[k] = cnt.get(k, 0) + 1
    return "、".join(f"{k}：{n} 筆" for k, n in sorted(cnt.items())) + f"（共 {len(samples)} 筆）"


def ver(v):
    m = re.search(r'short_version="([^"]+)"', v or "") or re.search(r'[{,]version="([^"]+)"', v or "")
    return m.group(1) if m else "null"


def u0(recs, mode):
    info = mark(recs, "u0-info")
    w = window(recs, "u0-warmup", "u0-info")
    last = w[-1][1]
    out = [f"### 輪 {mode}", "",
           "| 元件 | 版本（`/metrics` 的 `vm_app_version` 的 `short_version`；Alertmanager 是 `alertmanager_build_info` 的 `version`） |",
           "|---|---|"] + [f"| {k} | {ver(v)} |" for k, v in info["versions"].items()] + [""]
    groups = info["observer_groups"]
    notok = [f'{x["name"]}（{x["health"]}：{x["lastError"]}）' for g in groups for x in g["not_ok"]]
    T = f"| U0 | 輪 {mode} |"
    out += [f"| U0 | 輪 {mode} | 項目 | 結果 |", "|---|---|---|---|"]
    for n in ("SelfFreshLab", "SelfFreshAgent"):
        out.append(f"{T} {n} 第一次 firing | 開始後{sec(first(w, lambda r: self_state(r, n) == 'firing'))}；暖機結束時 {self_state(last, n) or '沒有'} |")
    stp = first(w, lambda r: self_state(r, "SelfTargetDown") in ("pending", "firing"))
    out += [
        f"{T} SelfTargetDown 暖機期間 pending／firing | " + (f"開始後{sec(stp)}" if stp is not None else f"沒有發生（觀察約 {span(w)} 秒）") + " |",
        f"{T} 暖機結束時 vmalert-self 三條規則的 health | " + "、".join(f'{k}={v["health"]}' for k, v in sorted((last["self_rules"] or {}).items())) + " |",
        f"{T} 暖機結束時 vm 的 `up` | {'、'.join(f'{k}={fmt(v)}' for k, v in sorted((last['vm_up'] or {}).items())) or '空'} |",
        f"{T} 暖機結束時 vm-obs 的 `up` | {'、'.join(f'{k}={fmt(v)}' for k, v in sorted((last['obs_up'] or {}).items())) or '空'} |",
        f"{T} 暖機結束時 vm 的 time() - max(timestamp(up{{job=\"lab\"}}))／up{{job=\"vmagent\"}} | 約 {fmt(age(last, 'age_lab'))}／約 {fmt(age(last, 'age_agent'))} 秒 |",
        f"{T} observer 載入 {len(groups)} 個 group、{sum(g['rules'] for g in groups)} 條 rule"
        f"（{'、'.join(f'{g['name']} {g['rules']} 條' for g in groups)}） | health 不是 ok 的 rule：{len(notok)} 條 |",
        f"{T} 暖機 150 秒內曾經 pending／firing 的 Meta… | {'、'.join(meta_ever(w)) or '沒有'} |",
        f"{T} 暖機結束時 Alertmanager active | {'、'.join(last['am']) if last['am'] else ('null' if last['am'] is None else '空')} |",
    ]
    if notok:
        out += ["", "health 不是 ok 的 rule：" + "；".join(notok)]
    return out + [""]


def export_rows(tag, recs, t_stop, t_start):
    ex = mark(recs, "export")
    o = []
    if ex["timestamps"] is None:
        return [f"| {tag} | 輪末 export vm 的 up{{job=\"lab\"}} 原始樣本 | 查詢失敗（{ex['error']}） |"]
    ts = ex["timestamps"]
    w = t_start - t_stop
    n_down = sum(1 for t in ts if t_stop <= t < t_start)
    n_before = sum(1 for t in ts if t_stop - w <= t < t_stop and t >= ex["t_from"])
    gaps = [(b - a, a, b) for a, b in zip(ts, ts[1:])]
    g = max(gaps) if gaps else None
    gtxt = "—" if g is None else f"約 {round(g[0])} 秒（停機後 {round(g[1] - t_stop)} 秒到 {round(g[2] - t_stop)} 秒之間沒有樣本）"
    o.append(f"| {tag} | 輪末 export vm 的 up{{job=\"lab\"}} 原始樣本，時間戳在停機那 {round(w)} 秒內 | {n_down} 筆"
             f"（`scrape_interval` 15s 的預期約 {round(w / SCRAPE)} 筆）；停機前同長度（資料從暖機開始才有）：{n_before} 筆；export 共 {len(ts)} 筆 |")
    o.append(f"| {tag} | 同上，最長間隔 | {gtxt} |")
    return o


def u1(recs):
    stop, start = mark(recs, "vmagent-stop"), mark(recs, "vmagent-start")
    down = window(recs, "vmagent-stop", "vmagent-start")
    up = window(recs, "vmagent-start", "end")
    T = "| U1 |"
    o = [f"| U1 | 項目 | 結果 |", "|---|---|---|",
         f"{T} stop／start 指令本身 | {stop['cmd_s']} 秒／{start['cmd_s']} 秒；停機取樣 {len(down)} 筆（約 {span(down)} 秒）、啟動後 {len(up)} 筆（約 {span(up)} 秒） |"]
    for j in JOBS:
        z = first(down, lambda r: vm_job(r, j) == 0)
        miss = first(down, lambda r: vm_job(r, j) == "空")
        o.append(f'{T} (a) 停機期間 vm 的 up{{job="{j}"}} | {tally(down, lambda r: vm_job(r, j))}；'
                 f"第一次是 0：{'停機後' + sec(z) if z is not None else '沒有發生'}；"
                 f"第一次查不到：{'停機後' + sec(miss) if miss is not None else f'沒有發生（觀察約 {span(down)} 秒）'} |")
    for k, j in (("age_lab", "lab"), ("age_agent", "vmagent")):
        e = first(down, lambda r: age(r, k) == "空")
        mx = max([age(r, k) for _, r in down if isinstance(age(r, k), float)] or [None], key=lambda v: -1 if v is None else v)
        o.append(f'{T} (a) 停機期間 vm 的 time() - max(timestamp(up{{job="{j}"}})) | 第一次空結果：停機後{sec(e)}；'
                 f"停機期間的最大值約 {fmt(mx)} 秒；{tally(down, lambda r: '數值' if isinstance(age(r, k), float) else age(r, k))} |")
    stp = first(down + [(s + start["t"] - stop["t"], r) for s, r in up], lambda r: self_state(r, "SelfTargetDown") in ("pending", "firing"))
    o.append(f"{T} (b) SelfTargetDown pending／firing | " +
             (f"停機後{sec(stp)}" if stp is not None else f"沒有發生（停機約 {span(down)} 秒＋啟動後約 {span(up)} 秒）") + " |")
    for n in ("SelfFreshLab", "SelfFreshAgent"):
        nf = first(down, lambda r: self_state(r, n) != "firing")
        st = self_state(dict(down)[nf], n) if nf is not None else None
        gone = first(down, lambda r: am_has(r, n) is False)
        o.append(f"{T} (c) {n} 不再 firing | " + (f"停機後{sec(nf)}（那一筆的 state：{st or '沒有'}）" if nf is not None
                                                else f"沒有發生（觀察約 {span(down)} 秒）") + " |")
        o.append(f"{T} (c) Alertmanager 上的 {n} 消失 | " + (f"停機後{sec(gone)}" if gone is not None
                                                          else f"沒有消失（觀察約 {span(down)} 秒）") + " |")
    oz = first(down, lambda r: vm_job(r, "vmagent", "obs_up") == 0)
    o.append(f'{T} (d) vm-obs 的 up{{job="vmagent"}} 第一次是 0 | 停機後{sec(oz)}；停機期間 {tally(down, lambda r: vm_job(r, "vmagent", "obs_up"))} |')
    p = first(down, lambda r: obs_state(r, "MetaTargetDown", "vmagent") in ("pending", "firing"))
    f = first(down, lambda r: obs_state(r, "MetaTargetDown", "vmagent") == "firing")
    amf = first(down, lambda r: am_has(r, "MetaTargetDown", "vmagent") is True)
    o += [f'{T} (e) MetaTargetDown{{job="vmagent"}} pending／firing | 停機後{sec(p)}／{sec(f)}；Alertmanager 上第一次出現：停機後{sec(amf)} |',
          f"{T} 停機期間 observer 曾經 pending／firing 的 Meta… | {'、'.join(meta_ever(down)) or '沒有'} |"]
    # 啟動後
    for j in JOBS:
        if all(vm_job(r, j) == 1 for _, r in down):
            m1 = first(up, lambda r: vm_job(r, j) != 1)
            b1 = first([(x, r) for x, r in up if m1 is not None and x > m1], lambda r: vm_job(r, j) == 1)
            txt = (f"停機期間每一筆都是 1；啟動後第一次不是 1：" +
                   (f"約 {round(m1)} 秒（{vm_job(dict(up)[m1], j)}），之後回到 1：啟動後{sec(b1)}" if m1 is not None
                    else f"沒有發生（觀察約 {span(up)} 秒）"))
        else:
            txt = recover(down, up, lambda r: vm_job(r, j) == 1)
        o.append(f'{T} (f) 啟動後 vm 的 up{{job="{j}"}} | {txt} |')
    for n in ("SelfFreshLab", "SelfFreshAgent"):
        p1 = first(up, lambda r: self_state(r, n) in ("pending", "firing"))
        f1 = first(up, lambda r: self_state(r, n) == "firing")
        a1 = first(up, lambda r: am_has(r, n) is True)
        o.append(f"{T} (f) 啟動後 {n} 第一次出現（state {self_state(dict(up)[p1], n) if p1 is not None else '—'}）／firing／回到 Alertmanager | "
                 f"啟動後{sec(p1)}／{sec(f1)}／{sec(a1)} |")
    o += [f'{T} (f) 啟動後 vm-obs 的 up{{job="vmagent"}} 回到 1 | {recover(down, up, lambda r: vm_job(r, "vmagent", "obs_up") == 1)} |',
          f'{T} (f) 啟動後 MetaTargetDown{{job="vmagent"}} 解除 | '
          f'{clear_txt(down, up, lambda r: obs_state(r, "MetaTargetDown", "vmagent") in ("pending", "firing"))} |']
    o += export_rows("U1", recs, stop["issued"], start["issued"])
    return o + [""], down, up


def u2(recs):
    stop, start = mark(recs, "vm-stop"), mark(recs, "vm-start")
    down = window(recs, "vm-stop", "vm-start")
    up = window(recs, "vm-start", "end")
    T = "| U2 |"
    errs = [r["vm_err"] for _, r in down if r["vm_err"]]
    o = [f"| U2 | 項目 | 結果 |", "|---|---|---|",
         f"{T} stop／start 指令本身 | {stop['cmd_s']} 秒／{start['cmd_s']} 秒；停機取樣 {len(down)} 筆（約 {span(down)} 秒）、啟動後 {len(up)} 筆（約 {span(up)} 秒） |",
         f"{T} (a) 停機期間對 vm 查 `up` | {tally(down, lambda r: '查詢失敗' if r['vm_up'] is None else '有結果')}；"
         f"第一次失敗：停機後{sec(first(down, lambda r: r['vm_up'] is None))} |",
         f"{T} (a) 第一筆失敗的錯誤（截短） | {(errs[0][:120] if errs else '—').replace('|', '/')} |"]
    for n in SELF:
        bad = first(down, lambda r: (r["self_rules"] or {}).get(n, {}).get("health") not in (None, "ok"))
        le = next((r["self_rules"][n]["lastError"] for _, r in down
                   if (r["self_rules"] or {}).get(n, {}).get("health") not in (None, "ok")), "")
        o.append(f"{T} (a) 停機期間 vmalert-self 的 {n} health | {tally(down, lambda r: 'null' if r['self_rules'] is None else r['self_rules'].get(n, {}).get('health'))}；"
                 f"第一次不是 ok：停機後{sec(bad)} |")
        o.append(f"{T} (a) {n} 第一個 lastError（截短） | {(le[:160] or '—').replace('|', '/')} |")
        o.append(f"{T} (a) 停機期間 vmalert-self 的 {n} state | {tally(down, lambda r: self_state(r, n) or '沒有')} |")
    for n in ("SelfFreshLab", "SelfFreshAgent"):
        gone = first(down, lambda r: am_has(r, n) is False)
        o.append(f"{T} (a) Alertmanager 上的 {n} 消失 | " + (f"停機後{sec(gone)}" if gone is not None
                                                          else f"沒有消失（觀察約 {span(down)} 秒）") + " |")
    oz = first(down, lambda r: vm_job(r, "victoriametrics", "obs_up") == 0)
    p = first(down, lambda r: obs_state(r, "MetaTargetDown", "victoriametrics") in ("pending", "firing"))
    f = first(down, lambda r: obs_state(r, "MetaTargetDown", "victoriametrics") == "firing")
    amf = first(down, lambda r: am_has(r, "MetaTargetDown", "victoriametrics") is True)
    pb0 = last_until(recs, stop["t"], lambda r: r["agent_pending_bytes"])
    pb1 = last_until(recs, start["t"], lambda r: r["agent_pending_bytes"], inclusive=True)
    incl = [r for r in recs if "mark" not in r and stop["t"] <= r["t"] <= start["t"]]  # 含啟動 mark 那一筆
    pbm = max([r["agent_pending_bytes"] for r in incl if r["agent_pending_bytes"] is not None] or [None], key=lambda v: -1 if v is None else v)
    pb_first = first(down, lambda r: (r["agent_pending_bytes"] or 0) > 0)
    pb_zero = first([(x, r) for x, r in up if r["t"] > start["t"]], lambda r: r["agent_pending_bytes"] == 0)
    o += [f'{T} (b) vm-obs 的 up{{job="victoriametrics"}} 第一次是 0 | 停機後{sec(oz)}；停機期間 {tally(down, lambda r: vm_job(r, "victoriametrics", "obs_up"))} |',
          f'{T} (c) MetaTargetDown{{job="victoriametrics"}} pending／firing | 停機後{sec(p)}／{sec(f)}；Alertmanager 上第一次出現：停機後{sec(amf)} |',
          f"{T} 停機期間 observer 曾經 pending／firing 的 Meta… | {'、'.join(meta_ever(down)) or '沒有'} |",
          f"{T} vmagent 的 vmagent_remotewrite_pending_data_bytes | 停機 mark 前最後一筆 {fmt(pb0)} → 啟動 mark 那一筆（含）之前最後一筆 {fmt(pb1)}；"
          f"停機期間（含啟動 mark 那一筆）最大 {fmt(pbm)}；第一次大於 0：停機後{sec(pb_first)}；啟動 mark 之後第一次回到 0：啟動後{sec(pb_zero)} |"]
    o += [f"{T} (d) 啟動後對 vm 的查詢第一次成功 | {recover(down, up, lambda r: r['vm_up'] is not None)} |",
          f'{T} (d) 啟動後 vm 的 up{{job="lab"}} 是 1 | {recover(down, up, lambda r: vm_job(r, "lab") == 1)} |',
          f"{T} (d) 啟動後 vmalert-self 三條規則 health 都是 ok | "
          f"{recover(down, up, lambda r: r['self_rules'] is not None and all(r['self_rules'].get(n, {}).get('health') == 'ok' for n in SELF))} |"]
    z = first(up, lambda r: vm_job(r, "victoriametrics") == 0)
    nz = sum(1 for _, r in up if vm_job(r, "victoriametrics") == 0)
    zb = first([(x, r) for x, r in up if z is not None and x > z], lambda r: vm_job(r, "victoriametrics") == 1)
    o.append(f'{T} (d) 啟動後 vm 自己的 up{{job="victoriametrics"}} 是 0 | ' +
             (f"啟動後約 {round(z)} 秒第一次是 0，之後回到 1：啟動後{sec(zb)}；啟動後是 0 的取樣 {nz} 筆" if z is not None
              else f"沒有發生（觀察約 {span(up)} 秒）") + " |")
    tp = first(up, lambda r: self_state(r, "SelfTargetDown") in ("pending", "firing"))
    tf = first(up, lambda r: self_state(r, "SelfTargetDown") == "firing")
    tam = first(up, lambda r: am_has(r, "SelfTargetDown", "victoriametrics") is True)
    tc = first([(x, r) for x, r in up if tp is not None and x > tp], lambda r: self_state(r, "SelfTargetDown") is None)
    o.append(f"{T} (d) 啟動後 SelfTargetDown pending／firing／解除 | 啟動後{sec(tp)}／{sec(tf)}／{sec(tc)}；"
             f'Alertmanager 上 SelfTargetDown{{job="victoriametrics"}} 第一次出現：啟動後{sec(tam)} |')
    for n in ("SelfFreshLab", "SelfFreshAgent"):
        nf = first(up, lambda r: self_state(r, n) != "firing")
        refire = first([(s, r) for s, r in up if nf is not None and s > nf], lambda r: self_state(r, n) == "firing")
        a_back = first(up, lambda r: am_has(r, n) is True)
        txt = (f"不是 firing：啟動後{sec(nf)}（state {self_state(dict(up)[nf], n) or '沒有'}）；之後恢復 firing：" +
               (f"啟動後{sec(refire)}" if refire is not None else f"沒有（觀察約 {span(up)} 秒）")) if nf is not None \
            else f"啟動後每一筆都是 firing（{len(up)} 筆）"
        o.append(f"{T} (d) 啟動後 {n} | {txt}；Alertmanager 上有它：啟動後{sec(a_back)} |")
    o += [f'{T} (d) 啟動後 vm-obs 的 up{{job="victoriametrics"}} 回到 1 | {recover(down, up, lambda r: vm_job(r, "victoriametrics", "obs_up") == 1)} |',
          f'{T} (d) 啟動後 MetaTargetDown{{job="victoriametrics"}} 解除 | '
          f'{clear_txt(down, up, lambda r: obs_state(r, "MetaTargetDown", "victoriametrics") in ("pending", "firing"))} |']
    o += export_rows("U2", recs, stop["issued"], start["issued"])
    return o + [""], down, up


def changes(samples, label):
    out, prev = [], None
    for s, r in samples:
        vu = "失敗" if r["vm_up"] is None else ",".join(f"{k}={fmt(v)}" for k, v in sorted(r["vm_up"].items())) or "空"
        ou = "失敗" if r["obs_up"] is None else ",".join(f"{k}={fmt(v)}" for k, v in sorted(r["obs_up"].items())) or "空"
        se = "n/a" if r["self_alerts"] is None else ",".join(f'{a["name"]}={a["state"]}' for a in r["self_alerts"]) or "空"
        ob = "n/a" if r["obs_alerts"] is None else ",".join(f'{a["name"]}{{{a["job"]}}}={a["state"]}' if a["job"] else f'{a["name"]}={a["state"]}'
                                                          for a in r["obs_alerts"]) or "空"
        am = "null" if r["am"] is None else ",".join(r["am"]) or "空"
        a = age(r, "age_lab")
        cur = f"vm up: {vu} | lab age: {'數值' if isinstance(a, float) else a} | self: {se} | AM: {am} | obs up: {ou} | observer: {ob}"
        if cur != prev:
            out.append(f"{label}+{round(s):>4}s  {cur}")
            prev = cur
    return out


def main():
    r1, r2 = load("u1"), load("u2")
    day = time.strftime("%Y-%m-%d", time.localtime(r1[0]["t"]))
    dur = lambda recs: round((mark(recs, "end")["t"] - recs[0]["t"]) / 60, 1)
    L = [f"# exp-vm-up 結果（{day}）", "",
         "`python3 run.py u1`、`python3 run.py u2` 各跑一次，再 `python3 summarize.py > results/run-YYYYMMDD.md`。原始取樣：`up-u1.jsonl`、`up-u2.jsonl`。",
         "秒數從 `docker compose stop`／`start` 回傳後算起，是第一筆符合條件的取樣，每 5 秒一筆，誤差約 ±5 秒；牆上時間。",
         "「查不到」／「空」是查詢成功但結果沒有那個 job；「失敗」是連不上或回應錯誤。停機期間的計數差用停機 mark 前最後一筆與啟動 mark 之前（含）最後一筆。"
         "export 的停機區間是 `docker compose stop` 下指令到 `docker compose start` 下指令之間。",
         f"每輪時間（從開始取樣到結束）：u1 約 {dur(r1)} 分、u2 約 {dur(r2)} 分（另加啟動與 down 的時間）。", "",
         "## U0 起始狀態", ""]
    L += u0(r1, "u1") + u0(r2, "u2")
    o1, d1, a1 = u1(r1)
    L += ["## U1 停 vmagent（被測的採集）300 秒，啟動後觀察 150 秒（輪 u1）", ""] + o1
    o2, d2, a2 = u2(r2)
    L += ["## U2 停 vm（被測的儲存）240 秒，啟動後觀察 150 秒（輪 u2）", ""] + o2
    L += ["## 逐筆變化", "",
          "只列和前一筆不同的取樣。`vm up`／`obs up` 是對 vm／vm-obs 查 `up` 的各 job 值（失敗＝查詢失敗，空＝沒有結果）；"
          "`lab age` 是 vm 的 `time() - max(timestamp(up{job=\"lab\"}))`（只標數值／空／失敗）；`self` 是 vmalert-self 的 alert，"
          "`AM` 是 Alertmanager active 清單（alertname|job），`observer` 是 Meta… alert（job 在大括號裡）。", "",
          "### U1", "", "```"] + changes(d1, "停機") + changes(a1, "啟動") + ["```", "",
          "### U2", "", "```"] + changes(d2, "停機") + changes(a2, "啟動") + ["```", ""]
    print("\n".join(L))


if __name__ == "__main__":
    main()
