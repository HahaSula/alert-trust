"""把 results/stops-s1.jsonl 與 results/stops-s2.jsonl 整理成人讀的結果檔（Markdown），寫到 stdout。

秒數都從 docker compose stop／start 回傳後算起，是第一筆符合條件的取樣（每 5 秒一筆），誤差約 ±5 秒。
"""
import json, os, re, time

RES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
MAIN_ALERT = "LabAlways"


def load(mode):
    with open(os.path.join(RES, f"stops-{mode}.jsonl")) as f:
        return [json.loads(l) for l in f if l.strip()]


def mark(recs, name):
    return next(r for r in recs if r.get("mark") == name)


def window(recs, start, end):
    """start、end 是 mark 名稱；回傳 [(相對 start 的秒數, 取樣)]。"""
    t0 = mark(recs, start)["t"]
    t1 = mark(recs, end)["t"]
    return [(r["t"] - t0, r) for r in recs if "mark" not in r and t0 <= r["t"] < t1]


def first(samples, pred):
    for s, r in samples:
        if pred(r):
            return s
    return None


def sec(s):
    return "沒有發生" if s is None else f"約 {round(s)} 秒"


def obs_state(r, name, job=None):
    """observer 上某條 Meta alert 的狀態：firing／pending／None（沒有）；observer 連不上回 'n/a'。"""
    if r["obs_alerts"] is None:
        return "n/a"
    st = [a["state"] for a in r["obs_alerts"] if a["name"] == name and (job is None or a["job"] == job)]
    return "firing" if "firing" in st else ("pending" if "pending" in st else None)


def main_state(r):
    if r["main_alerts"] is None:
        return "n/a"
    st = [a["state"] for a in r["main_alerts"] if a["name"] == MAIN_ALERT]
    return st[0] if st else None


def am_has(r):
    if r["am"] is None:
        return None
    return any(k.split("|")[0] == MAIN_ALERT for k in r["am"])


def last_before(recs, name, field):
    t = mark(recs, name)["t"]
    vals = [r[field] for r in recs if "mark" not in r and r["t"] < t and r.get(field) is not None]
    return vals[-1] if vals else None


def fmt(v):
    return "null" if v is None else (str(int(v)) if float(v).is_integer() else str(v))


def s0(recs, mode):
    info = mark(recs, "s0-info")
    last = [r for r in recs if "mark" not in r and r["t"] < info["t"]][-1]
    out = [f"### 輪 {mode}", ""]
    out.append("| 元件 | 版本（`/metrics` 的 `vm_app_version` 的 `short_version`；Alertmanager 是 `alertmanager_build_info` 的 `version`） |")
    out.append("|---|---|")
    for k, v in info["versions"].items():
        m = re.search(r'short_version="([^"]+)"', v or "") or re.search(r'[{,]version="([^"]+)"', v or "")
        out.append(f"| {k} | {m.group(1) if m else 'null'} |")
    out.append("")
    groups = info["observer_groups"]
    nrules = sum(g["rules"] for g in groups)
    notok = [f'{x["name"]}（{x["health"]}：{x["lastError"]}）' for g in groups for x in g["not_ok"]]
    active = [f'{a["name"]}{{job="{a["job"]}"}} {a["state"]}' if a["job"] else f'{a["name"]} {a["state"]}'
              for a in (last["obs_alerts"] or [])]
    out.append(f"| S0 | 輪 {mode} | 暖機結束時 vmalert-main 的 {MAIN_ALERT}：{main_state(last)} | "
               f"Alertmanager active 有 {MAIN_ALERT}：{'有' if am_has(last) else '沒有'} |")
    out.append(f"| S0 | 輪 {mode} | observer 載入 {len(groups)} 個 group、{nrules} 條 rule"
               f"（{'、'.join(f'{g['name']} {g['rules']} 條' for g in groups)}） | health 不是 ok 的 rule：{len(notok)} 條 |")
    out.append(f"| S0 | 輪 {mode} | 暖機結束時 observer 的 Meta… pending／firing：{'、'.join(active) if active else '沒有'} |")
    ever = sorted({f'{a["name"]}{{job="{a["job"]}"}}' if a["job"] else a["name"]
                   for r in recs if "mark" not in r and r["t"] < info["t"] for a in (r["obs_alerts"] or [])})
    out.append(f"| S0 | 輪 {mode} | 暖機 150 秒內曾經 pending／firing 的 Meta…：{'、'.join(ever) if ever else '沒有'} |")
    up = last["up"] or {}
    out.append(f"| S0 | 輪 {mode} | 暖機結束時 `up`：{'、'.join(f'{k}={fmt(v)}' for k, v in sorted(up.items()))} |")
    if notok:
        out += ["", "health 不是 ok 的 rule：" + "；".join(notok)]
    return out


def s1(recs):
    down = window(recs, "vmalert-main-down", "vmalert-main-up")
    up = window(recs, "vmalert-main-up", "end")
    up0 = first(down, lambda r: (r["up"] or {}).get("vmalert") == 0)
    pend = first(down, lambda r: obs_state(r, "MetaTargetDown", "vmalert") in ("pending", "firing"))
    fire = first(down, lambda r: obs_state(r, "MetaTargetDown", "vmalert") == "firing")
    gone = first(down, lambda r: am_has(r) is False)
    obs_main = sorted({f'{a["name"]}{{job="{a["job"]}"}}' if a["job"] else a["name"]
                       for _, r in down for a in (r["obs_alerts"] or [])})
    o = [
        "| S1 | 項目 | 結果 |",
        "|---|---|---|",
        f'| S1 | (a) up{{job="vmalert"}} 第一次是 0 | 停機後{sec(up0)} |',
        f'| S1 | (b) MetaTargetDown{{job="vmalert"}} pending | 停機後{sec(pend)} |',
        f'| S1 | (b) MetaTargetDown{{job="vmalert"}} firing | 停機後{sec(fire)} |',
        f"| S1 | (c) Alertmanager 的 {MAIN_ALERT} 從 active 清單消失 | "
        + (f"停機後{sec(gone)} |" if gone is not None else f"沒有消失（觀察約 {round(down[-1][0])} 秒） |"),
        f"| S1 | 停機期間 observer 曾經 pending／firing 的 Meta… | {'、'.join(obs_main) if obs_main else '沒有'} |",
    ]
    back = first(up, lambda r: (r["up"] or {}).get("vmalert") == 1)
    clear = first(up, lambda r: obs_state(r, "MetaTargetDown", "vmalert") is None)
    mp = first(up, lambda r: main_state(r) in ("pending", "firing"))
    mf = first(up, lambda r: main_state(r) == "firing")
    am_back = first(up, lambda r: am_has(r) is True)
    o += [
        f'| S1 | (d) 重新啟動後 up{{job="vmalert"}} 回到 1 | 啟動後{sec(back)} |',
        f'| S1 | (d) 重新啟動後 MetaTargetDown{{job="vmalert"}} 解除 | 啟動後{sec(clear)} |',
        f"| S1 | (d) 重新啟動後 {MAIN_ALERT} 第一次出現在 vmalert-main（state {main_state(dict(up)[mp]) if mp is not None else '—'}） | 啟動後{sec(mp)} |",
        f"| S1 | (d) 重新啟動後 {MAIN_ALERT} firing | 啟動後{sec(mf)} |",
        f"| S1 | (d) 重新啟動後 Alertmanager 又有 {MAIN_ALERT} | 啟動後{sec(am_back)} |",
    ]
    return o, down, up


def s2(recs):
    down = window(recs, "alertmanager-down", "alertmanager-up")
    up = window(recs, "alertmanager-up", "end")
    f = lambda k: (last_before(recs, "alertmanager-down", k), last_before(recs, "alertmanager-up", k),
                   [r for r in recs if "mark" not in r and r.get(k) is not None][-1][k])
    e0, e1, e2 = f("main_send_errors_total")
    s0_, s1_, s2_ = f("main_sent_total")
    i0, i1, i2 = f("main_iteration_total")
    o0, o1, o2 = f("obs_send_errors_total")
    states = [main_state(r) for _, r in down]
    nf = sum(1 for s in states if s == "firing")
    pend = first(down, lambda r: obs_state(r, "MetaNotifierErrors") in ("pending", "firing"))
    fire = first(down, lambda r: obs_state(r, "MetaNotifierErrors") == "firing")
    rates = {}
    for _, r in down:
        for k, v in (r["send_err_rate"] or {}).items():
            rates[k] = max(rates.get(k, 0), v)
    at_fire = dict(down)[fire]["send_err_rate"] if fire is not None else None
    amup0 = first(down, lambda r: (r["up"] or {}).get("alertmanager") == 0)
    tdp = first(down, lambda r: obs_state(r, "MetaTargetDown", "alertmanager") in ("pending", "firing"))
    tdf = first(down, lambda r: obs_state(r, "MetaTargetDown", "alertmanager") == "firing")
    am_back = first(up, lambda r: am_has(r) is True)
    clear = first(up, lambda r: obs_state(r, "MetaNotifierErrors") is None)
    tdclear = first(up, lambda r: obs_state(r, "MetaTargetDown", "alertmanager") is None)
    rz = first(up, lambda r: r["send_err_rate"] is not None and all(v == 0 for v in r["send_err_rate"].values()))
    me = first(down, lambda r: (r["main_send_errors_total"] or 0) > e0)
    oe = first(down, lambda r: (r["obs_send_errors_total"] or 0) > o0)
    oa = first(down, lambda r: any(a["state"] == "firing" for a in (r["obs_alerts"] or [])))
    rfmt = lambda d: "、".join(f"{k}={round(v, 4)}" for k, v in sorted(d.items())) if d else "null"
    o = [
        "| S2 | 項目 | 結果 |",
        "|---|---|---|",
        f"| S2 | (a) vmalert-main 的 vmalert_alerts_send_errors_total | 停機前 {fmt(e0)} → 啟動前 {fmt(e1)}（停機期間 +{fmt(e1 - e0)}）；輪末 {fmt(e2)} |",
        f"| S2 | (a) vmalert-main 的 vmalert_alerts_sent_total | 停機前 {fmt(s0_)} → 啟動前 {fmt(s1_)}（停機期間 +{fmt(s1_ - s0_)}）；輪末 {fmt(s2_)} |",
        f"| S2 | (a) observer 自己的 vmalert_alerts_send_errors_total | 停機前 {fmt(o0)} → 啟動前 {fmt(o1)}（停機期間 +{fmt(o1 - o0)}） |",
        f"| S2 | (a) vmalert-main 的 vmalert_alerts_send_errors_total 第一次增加 | 停機後{sec(me)} |",
        f"| S2 | (a) observer 的 vmalert_alerts_send_errors_total 第一次增加 | 停機後{sec(oe)}（observer 第一次有 firing 的 Meta…：停機後{sec(oa)}） |",
        f"| S2 | (b) 停機期間 vmalert-main 的 {MAIN_ALERT} 是 firing 的取樣 | {nf}／{len(states)} 筆 |",
        f"| S2 | (b) vmalert-main 的 vmalert_iteration_total | 停機前 {fmt(i0)} → 啟動前 {fmt(i1)}（停機期間 +{fmt(i1 - i0)}） |",
        f'| S2 | up{{job="alertmanager"}} 第一次是 0 | 停機後{sec(amup0)} |',
        f"| S2 | (c) MetaNotifierErrors pending | 停機後{sec(pend)} |",
        f"| S2 | (c) MetaNotifierErrors firing | 停機後{sec(fire)} |",
        f"| S2 | (c) firing 那一筆 rate(vmalert_alerts_send_errors_total[2m]) 各 job | {rfmt(at_fire)} |",
        f"| S2 | (c) 停機期間 rate(vmalert_alerts_send_errors_total[2m]) 各 job 的最大值 | {rfmt(rates)} |",
        f'| S2 | (e) MetaTargetDown{{job="alertmanager"}} pending | 停機後{sec(tdp)} |',
        f'| S2 | (e) MetaTargetDown{{job="alertmanager"}} firing | 停機後{sec(tdf)} |',
        f"| S2 | (d) Alertmanager 重新啟動後 active 清單又有 {MAIN_ALERT} | 啟動後{sec(am_back)} |",
        f"| S2 | (d) MetaNotifierErrors 解除 | "
        + (f"啟動後{sec(clear)} |" if clear is not None else f"沒有解除（啟動後觀察約 {round(up[-1][0])} 秒） |"),
        f"| S2 | (d) 重新啟動後 rate(vmalert_alerts_send_errors_total[2m]) 各 job 都回到 0 | 啟動後{sec(rz)} |",
        f'| S2 | (d) MetaTargetDown{{job="alertmanager"}} 解除 | 啟動後{sec(tdclear)} |',
    ]
    return o, down, up


def changes(samples, label):
    """逐筆列出狀態有改變的取樣。"""
    out, prev = [], None
    for s, r in samples:
        obs = "、".join(f'{a["name"]}{{{a["job"]}}}={a["state"]}' if a["job"] else f'{a["name"]}={a["state"]}'
                        for a in (r["obs_alerts"] or [])) if r["obs_alerts"] is not None else "null"
        up = r["up"] or {}
        cur = (f"main={main_state(r) or '無'} | AM={'null' if r['am'] is None else ','.join(r['am']) or '空'} | "
               f"up vmalert={fmt(up.get('vmalert'))} alertmanager={fmt(up.get('alertmanager'))} | observer={obs or '空'}")
        if cur != prev:
            out.append(f"{label}+{round(s):>4}s  {cur}")
            prev = cur
    return out


def main():
    r1, r2 = load("s1"), load("s2")
    day = time.strftime("%Y-%m-%d", time.localtime(r1[0]["t"]))
    dur = lambda recs: round((mark(recs, "end")["t"] - recs[0]["t"]) / 60, 1)
    L = [f"# exp-vm-stops 結果（{day}）", "",
         "`python3 run.py s1`、`python3 run.py s2` 各跑一次，再 `python3 summarize.py > results/run-YYYYMMDD.md`。"
         "原始取樣：`stops-s1.jsonl`、`stops-s2.jsonl`。",
         f"秒數從 `docker compose stop`／`start` 回傳後算起（stop 指令本身：s1 {mark(r1, 'vmalert-main-down')['stop_cmd_s']} 秒、"
         f"s2 {mark(r2, 'alertmanager-down')['stop_cmd_s']} 秒），是第一筆符合條件的取樣，每 5 秒一筆，誤差約 ±5 秒；牆上時間。",
         f"每輪時間（從開始取樣到結束）：s1 約 {dur(r1)} 分、s2 約 {dur(r2)} 分（另加啟動與 down 的時間）。", "",
         "## S0 起始狀態", ""]
    L += s0(r1, "s1") + [""] + s0(r2, "s2") + [""]
    o1, d1, u1 = s1(r1)
    L += ["## S1 停 vmalert-main 240 秒，啟動後觀察 180 秒", ""] + o1 + [""]
    o2, d2, u2 = s2(r2)
    L += ["## S2 停 Alertmanager 240 秒，啟動後觀察 180 秒", ""] + o2 + [""]
    L += ["## 逐筆變化", "", "只列和前一筆不同的取樣。`main` 是 vmalert-main 上 LabAlways 的 state（n/a＝連不上），"
          "`AM` 是 Alertmanager active 清單（alertname|job；null＝連不上），observer 是 Meta… alert（job 寫在大括號裡）。", "",
          "### S1", "", "```"] + changes(d1, "停機") + changes(u1, "啟動") + ["```", "", "### S2", "", "```"] \
        + changes(d2, "停機") + changes(u2, "啟動") + ["```", ""]
    print("\n".join(L))


if __name__ == "__main__":
    main()
