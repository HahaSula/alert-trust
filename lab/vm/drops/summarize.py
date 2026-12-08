"""把 results/drops.jsonl 整理成人讀的結果檔（Markdown），寫到 stdout。

計數差值是每個動作（或每一步）寫入前與寫完 3 秒後各讀一次 vm 的 /metrics 相減。
alert 的秒數來自每 5 秒一筆的取樣，是第一筆符合條件的取樣，誤差約 ±5 秒；牆上時間。
這台 host 的牆上時鐘約每 30 秒跳一次；跳動從每 5 秒一筆的取樣之間的間隔找（clock_note()），列在結果檔開頭。
"""
import json, os, re, statistics, time

RES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
REASONS = ("small_timestamp", "big_timestamp", "too_many_labels", "too_long_label_name",
           "too_long_label_value", "hourly_limit_exceeded")
STD = ("vm_rows_ignored_total", "vm_rows_inserted_total", "vm_rows_added_to_storage_total",
       "vm_hourly_series_limit_current_series", "vm_hourly_series_limit_rows_dropped_total",
       "vm_new_timeseries_created_total")


SAMPLE_EVERY = 5.0  # run.py 的 sampler：每 5 秒一筆（stop.wait，不受牆上時鐘跳動影響）


def clock_note(recs):
    """相鄰兩筆取樣的牆上間隔離 5 秒超過 1 秒，就算中間跳過時鐘。"""
    ts = [r["t"] for r in recs if "mark" not in r]
    js = [(a, b - a - SAMPLE_EVERY) for a, b in zip(ts, ts[1:]) if abs(b - a - SAMPLE_EVERY) > 1]
    o = ["## 時鐘", ""]
    net = wall = None
    if not js:
        o.append(f"這一輪 {len(ts)} 筆取樣（名目每 {SAMPLE_EVERY:g} 秒一筆）的間隔看不出時鐘跳動；取樣間隔太疏的跳動（同一個間隔裡往回又往前）看不出來。")
    else:
        xs = sorted(x for _, x in js)
        gaps = [b[0] - a[0] for a, b in zip(js, js[1:])]
        net = statistics.median(xs)
        wall = statistics.median(gaps) if gaps else None
        o.append(f"這台 host 的牆上時鐘（`run.py` 用的 `time.time()`、取樣的時間）會跳，`time.sleep()` 與元件內部的計時器不受影響。"
                 f"這一輪 {len(ts)} 筆取樣（名目每 {SAMPLE_EVERY:g} 秒一筆、牆上共約 {round(ts[-1] - ts[0])} 秒）裡，有 {len(js)} 個間隔多出 "
                 f"{xs[0]:+.1f}" + (f"～{xs[-1]:+.1f}" if f"{xs[0]:.1f}" != f"{xs[-1]:.1f}" else "") + " 秒"
                 + (f"，相鄰兩次相隔約 {wall:.1f} 秒牆上時間（中位數），也就是大約每 {round(wall - net)} 秒淨往前跳約 {net:.1f} 秒" if wall else "")
                 + "。每 5 秒一筆的取樣只看得到淨值，同一個間隔裡先往回再往前的細節看不出來。")
    more = (f"（每 {round(wall - net)} 秒左右約 {net:.1f} 秒，約 {round(net / wall * 100)}%）" if js and wall else "")
    o += ["", "這個結果檔裡的秒數（alert 的 pending／firing／消失、整輪時間、D5 的重啟秒數）都是牆上時間，"
          f"跨過跳動的會多算{more}，沒有改算，只代表量級；計數與筆數不受影響。", ""]
    return o


def load():
    with open(os.path.join(RES, "drops.jsonl")) as f:
        return [json.loads(l) for l in f if l.strip()]


def marks(recs, name):
    return [r for r in recs if r.get("mark") == name]


def mark(recs, name):
    return marks(recs, name)[0]


def fmt(v):
    if v is None:
        return "null"
    return str(int(v)) if float(v).is_integer() else str(round(v, 2))


def flagval(l):
    m = re.search(r'value="([^"]*)"', l or "")
    return m.group(1) if m else "null"


def ver(l):
    m = re.search(r'short_version="([^"]+)"', l or "")
    return m.group(1) if m else "null"


def dget(d, name, contains=""):
    return sum(v for k, v in (d or {}).items() if k.split("{")[0] == name and contains in k)


def diff_txt(d):
    """固定列出寫入相關的計數；被丟的 reason 只列有變的。"""
    if d is None:
        return "差值：/metrics 讀取失敗"
    parts = [f'vm_rows_ignored_total{{reason="{r}"}} +{fmt(dget(d, "vm_rows_ignored_total", f"reason=\"{r}\""))}'
             for r in REASONS if dget(d, "vm_rows_ignored_total", f'reason="{r}"')]
    other_ign = [k for k in d if k.startswith("vm_rows_ignored_total") and not any(f'"{r}"' in k for r in REASONS)]
    parts += [f"{k} +{fmt(d[k])}" for k in other_ign]
    if not parts:
        parts.append("vm_rows_ignored_total 各 reason +0")
    parts += [f'vm_rows_inserted_total{{type="prometheus"}} +{fmt(dget(d, "vm_rows_inserted_total", "prometheus"))}',
              f"vm_rows_added_to_storage_total +{fmt(dget(d, 'vm_rows_added_to_storage_total'))}",
              f"vm_new_timeseries_created_total +{fmt(dget(d, 'vm_new_timeseries_created_total'))}",
              f"vm_hourly_series_limit_current_series {'+' if dget(d, 'vm_hourly_series_limit_current_series') >= 0 else ''}{fmt(dget(d, 'vm_hourly_series_limit_current_series'))}",
              f"vm_hourly_series_limit_rows_dropped_total +{fmt(dget(d, 'vm_hourly_series_limit_rows_dropped_total'))}"]
    return "；".join(parts)


def other_txt(d):
    keys = [k for k in (d or {}) if k.split("{")[0] not in STD]
    return "、".join(f"{k} {'+' if d[k] >= 0 else ''}{fmt(d[k])}" for k in keys) or "沒有"


def export_txt(e, value=None):
    if e.get("series") is None:
        return f"export HTTP {e.get('code')}（{e.get('error')}）"
    ss = e["series"]
    if not ss:
        return "export 0 條 series（查不到）"
    out = []
    for s in ss:
        vals = ",".join(fmt(v) if isinstance(v, (int, float)) else str(v) for v in s["values"])
        out.append(f"{s['n_labels']} 個 label（不含 `__name__`，最長名稱 {s['max_name_len']}、最長值 {s['max_value_len']} 字元），值 {vals}")
    return f"export {len(ss)} 條 series：" + "；".join(out)


def sample_rows(recs):
    return [r for r in recs if "mark" not in r]


def alert_present(r, name, reason=None, states=("firing",)):
    if r["alerts"] is None:
        return None
    return any(a["name"] == name and a["state"] in states and (reason is None or a["reason"] == reason) for a in r["alerts"])


def first_after(samples, t0, pred, t_end=None):
    for r in samples:
        if r["t"] >= t0 and (t_end is None or r["t"] < t_end) and pred(r):
            return r["t"] - t0
    return None


def sec(s):
    return "沒有發生" if s is None else f"約 {round(s)} 秒"


def d0(recs):
    st, info = mark(recs, "d0-start"), mark(recs, "d0-info")
    T = "| D0 |"
    vers = {"vm": info["version"], **info["versions"]}
    o = ["| D0 | 項目 | 結果 |", "|---|---|---|"]
    o += [f"{T} 版本 {k}（`vm_app_version` 的 `short_version`） | {ver(v)} |" for k, v in vers.items()]
    for f in ("retentionPeriod", "futureRetention", "maxLabelsPerTimeseries", "maxLabelNameLen", "maxLabelValueLen",
              "storage.maxHourlySeries", "search.latencyOffset"):
        l = info["flags"].get(f)
        o.append(f"{T} 旗標 `-{f}` | {flagval(l) if l else '沒有這個 flag'}{'（有設定）' if l and 'is_set=\"true\"' in l else '（預設）' if l else ''} |")
    ign = st["state"]["ignored"] or {}
    o.append(f"{T} 開始時 `vm_rows_ignored_total` 的 reason | "
             + "、".join(f"{re.search(r'reason=\"([^\"]+)\"', k).group(1)}={fmt(v)}" for k, v in sorted(ign.items())) + " |")
    o.append(f"{T} 開始時 series 名額 current／max | {fmt(st['state']['cur'])}／{fmt(st['state']['max'])} |")
    o.append(f"{T} 暖機結束時 series 名額 current／max | {fmt(info['state']['cur'])}／{fmt(info['state']['max'])} |")
    for k, lab in (("date_header_minus_host", "HTTP `Date` 標頭 − host 時間（秒精度）"),
                   ("time_lo1ms_minus_host", "`time()`（`latency_offset=1ms`）− host 時間"),
                   ("time_default_minus_host", "`time()`（預設）− host 時間")):
        o.append(f"{T} {lab} | 開始時 {fmt(st['clock'][k]) if isinstance(st['clock'][k], (int, float)) else st['clock'][k]} 秒；"
                 f"暖機結束時 {fmt(info['clock'][k]) if isinstance(info['clock'][k], (int, float)) else info['clock'][k]} 秒 |")
    o.append(f"{T} vmalert-obs 規則 health | " + "、".join(f"{r['name']}={r['health']}" for r in info["rules"]) + " |")
    w = [r for r in sample_rows(recs) if st["t"] <= r["t"] < mark(recs, "d1")["t"]]
    act = sorted({f"{a['name']}={a['state']}" for r in w for a in (r["alerts"] or [])})
    o.append(f"{T} 暖機期間 vmalert-obs 的 alert | {'、'.join(act) or '沒有'}（{len(w)} 筆取樣） |")
    return o + [""]


D1_NAMES = {"now": "現在", "minus12h": "現在−12 小時", "minus2d": "現在−2 天", "plus1d": "現在＋1 天", "plus3d": "現在＋3 天"}


def d1(recs):
    o = ["| D1 | 項目 | 結果 |", "|---|---|---|"]
    ex = {r["label"]: r for r in marks(recs, "d1-export")}
    for w in marks(recs, "d1-write"):
        o.append(f"| D1 | 時間戳 {D1_NAMES[w['label']]}（`drops_ts{{case=\"{w['label']}\"}}`） | HTTP {w['code']}；{diff_txt(w['diff'])}；"
                 f"{export_txt(ex[w['label']])} |")
    q = mark(recs, "d1-query")
    for k, lab in (("instant", "instant 查詢 `drops_ts`，`time=現在−2 天`"), ("range", "`query_range` `drops_ts`，現在−3 天到現在−2 天，step 3600")):
        x = q[k]
        o.append(f"| D1 | {lab} | HTTP {x['code']}，status {x['status']}，結果 {fmt(x['n']) if x['n'] is not None else 'null'} 條"
                 f"{'，error ' + x['error'] if x['error'] else ''} |")
    return o + [""]


D2_NAMES = {"labels39": "39 個 label", "labels40": "40 個 label", "labels41": "41 個 label",
            "name256": "label 名稱 256 字元", "name257": "label 名稱 257 字元",
            "value4096": "label 值 4096 字元", "value4097": "label 值 4097 字元", "nan": "值是 NaN"}


def d2(recs):
    o = ["| D2 | 項目 | 結果 |", "|---|---|---|"]
    ex = {r["label"]: r for r in marks(recs, "d2-export")}
    for w in marks(recs, "d2-write"):
        lab = w["label"]
        e = ex[lab]
        if lab.startswith("labels"):
            n = int(lab[6:])
            mine = [s for s in (e["series"] or []) if n in s["values"]]
            et = (f"export 裡值 {n} 的 series：{len(mine)} 條" +
                  (f"（{mine[0]['n_labels']} 個 label，不含 `__name__`）" if mine else "（查不到）"))
        else:
            et = export_txt(e)
        o.append(f"| D2 | {D2_NAMES[lab]} | HTTP {w['code']}；{diff_txt(w['diff'])}；{et} |")
    nan = next(w for w in marks(recs, "d2-write") if w["label"] == "nan")
    o.append(f"| D2 | 值是 NaN：其他有變的計數（名稱含 rows、series、ignored、invalid、dropped、protoparser、insert、import 的，與 import 路徑的 HTTP 計數） | {other_txt(nan['diff'])} |")
    return o + [""]


def codes_txt(writes):
    cnt = {}
    for w in writes:
        cnt[w["code"]] = cnt.get(w["code"], 0) + 1
    return "、".join(f"HTTP {k}：{v} 個" for k, v in sorted(cnt.items(), key=lambda x: str(x[0])))


def step_row(tag, label, g):
    sb, sa = g["state_before"] or {}, g["state_after"] or {}
    return (f"| {tag} | {label} | {len(g['writes'])} 個請求，{codes_txt(g['writes'])}；current／max "
            f"{fmt(sb.get('cur'))}／{fmt(sb.get('max'))} → {fmt(sa.get('cur'))}／{fmt(sa.get('max'))}；{diff_txt(g['diff'])} |")


def series_counts(e):
    if e.get("series") is None:
        return None
    return sorted(len(s["values"]) for s in e["series"])


def d3(recs):
    o = ["| D3 | 項目 | 結果 |", "|---|---|---|"]
    st = mark(recs, "d3-start")["state"]
    o.append(f"| D3 | 開始時 current／max（D1、D2 留下的 series） | {fmt(st['cur'])}／{fmt(st['max'])} |")
    for ph, lab in (("d3-lim", "寫新的 `drops_lim` 補到 30（各一筆）"), ("d3-over", "再寫 10 條新的 `drops_over`"),
                    ("d3-lim2", "名額內的 `drops_lim` 每條寫第二筆"), ("d3-over2", "`drops_over` 再寫一次")):
        o.append(step_row("D3", lab, mark(recs, ph)))
    ex = mark(recs, "d3-export")
    lim, over = series_counts(ex["lim"]), series_counts(ex["over"])
    o.append(f"| D3 | export `drops_over` | {len(over) if over is not None else 'null'} 條 series 查得到 |")
    o.append(f"| D3 | export `drops_lim` | {len(lim) if lim is not None else 'null'} 條 series；每條的筆數："
             + ("、".join(f"{n} 筆 {lim.count(n)} 條" for n in sorted(set(lim))) if lim else "—") + " |")
    return o + [""]


def last_drop_times(recs):
    """每個 reason 最後一次（與第一次）被丟的時間：D1、D2 用該次寫入時間，D3 用那一步最後一個請求的時間；只算 D5 之前。"""
    t_d5 = mark(recs, "d5")["t"]
    first, last = {}, {}
    for r in recs:
        if "mark" not in r or "diff" not in r or r["t"] >= t_d5:
            continue
        for reason in REASONS:
            if dget(r["diff"], "vm_rows_ignored_total", f'reason="{reason}"') > 0:
                t = r.get("t_write") or r.get("t_last")
                tf = r.get("t_write") or r.get("t_first")
                last[reason] = t
                first.setdefault(reason, tf)
    return first, last


def d4(recs):
    S = sample_rows(recs)
    t_d4, t_d5 = mark(recs, "d4-observe")["t"], mark(recs, "d5")["t"]
    first, last = last_drop_times(recs)
    o = ["| D4 | 項目 | 結果 |", "|---|---|---|",
         f"| D4 | 觀察時間 | D3 最後一次寫入後約 {round(t_d5 - mark(recs, 'd3-last-write')['t'])} 秒（D4 本身約 {round(t_d5 - t_d4)} 秒），取樣 {sum(1 for r in S if t_d4 <= r['t'] < t_d5)} 筆 |"]
    for reason in REASONS:
        if reason not in last:
            continue
        t0 = last[reason]
        lf = first_after(S, first[reason], lambda r: alert_present(r, "LabRowsIgnored", reason), t_d5)
        lf_rel = None if lf is None else lf + first[reason] - t0
        firing_after = [r for r in S if t0 <= r["t"] < t_d5 and alert_present(r, "LabRowsIgnored", reason)]
        gone = None
        if firing_after:
            gone = first_after(S, firing_after[-1]["t"], lambda r: alert_present(r, "LabRowsIgnored", reason) is False, t_d5)
            gone = None if gone is None else gone + firing_after[-1]["t"] - t0
        span_end = round(t_d5 - t0)
        lf_txt = "沒有發生" if lf_rel is None else f"最後一次被丟後約 {round(lf_rel)} 秒" if lf_rel >= 0 else f"最後一次被丟前約 {round(-lf_rel)} 秒（第一次被丟後約 {round(lf)} 秒）"
        o.append(f'| D4 | LabRowsIgnored{{reason="{reason}"}} firing／消失 | firing：{lf_txt}；消失：'
                 + (f"最後一次被丟後約 {round(gone)} 秒" if gone is not None else f"到 D5 開始（最後一次被丟後約 {span_end} 秒）還在" if firing_after else "—")
                 + " |")
        rp = first_after(S, first[reason], lambda r: alert_present(r, "RowsRejectedOnIngestion", reason, ("pending", "firing")), t_d5)
        rp_rel = None if rp is None else rp + first[reason] - t0
        rf = any(alert_present(r, "RowsRejectedOnIngestion", reason) for r in S)
        act = [r for r in S if t0 <= r["t"] < t_d5 and alert_present(r, "RowsRejectedOnIngestion", reason, ("pending", "firing"))]
        rgone = None
        if act:
            rgone = first_after(S, act[-1]["t"], lambda r: alert_present(r, "RowsRejectedOnIngestion", reason, ("pending", "firing")) is False, t_d5)
            rgone = None if rgone is None else rgone + act[-1]["t"] - t0
        rp_txt = "沒有發生" if rp_rel is None else f"最後一次被丟後約 {round(rp_rel)} 秒" if rp_rel >= 0 else f"最後一次被丟前約 {round(-rp_rel)} 秒（第一次被丟後約 {round(rp)} 秒）"
        o.append(f'| D4 | RowsRejectedOnIngestion{{reason="{reason}"}} pending／firing／消失 | pending：{rp_txt}；firing：{"有" if rf else "沒有"}；消失：'
                 + (f"最後一次被丟後約 {round(rgone)} 秒" if rgone is not None else f"到 D5 開始（最後一次被丟後約 {span_end} 秒）還在" if act else "—")
                 + " |")
    tf = mark(recs, "d3-lim")
    sl = first_after(S, tf["t_first"], lambda r: alert_present(r, "LabSeriesLimitNear"))
    o.append(f"| D4 | LabSeriesLimitNear firing | 開始補名額（D3 第一個 `drops_lim` 請求）後{sec(sl)}；"
             f"那一步寫完時 current／max {fmt(tf['state_after']['cur'])}／{fmt(tf['state_after']['max'])} |")
    anyf = sum(1 for r in S if alert_present(r, "RowsRejectedOnIngestion"))
    span = round(S[-1]["t"] - S[0]["t"])
    o.append(f"| D4 | 整輪 RowsRejectedOnIngestion 是 firing 的取樣 | {anyf} 筆（整輪 {len(S)} 筆取樣，約 {span} 秒） |")
    return o + [""]


def d5(recs):
    r = mark(recs, "d5-restarted")
    o = ["| D5 | 項目 | 結果 |", "|---|---|---|",
         f"| D5 | `docker compose restart vm` | 指令約 {r['restart_cmd_s']} 秒；下指令後約 {r['healthy_after_s']} 秒 `/health` 回 200 |",
         f"| D5 | 重啟前／重啟後 current／max | {fmt(r['prev_state']['cur'])}／{fmt(r['prev_state']['max'])} → {fmt(r['state']['cur'])}／{fmt(r['state']['max'])} |"]
    o.append(step_row("D5", "寫 30 條全新的 `drops_new`（各一筆）", mark(recs, "d5-new")))
    o.append(step_row("D5", "原本名額內的 `drops_lim` 每條寫一筆新的", mark(recs, "d5-lim")))
    ex = mark(recs, "d5-export")
    new = series_counts(ex["new"])
    o.append(f"| D5 | export `drops_new` | {len(new) if new is not None else 'null'} 條 series 查得到 |")
    t_lim = mark(recs, "d5-lim")["t_first"]
    lim = ex["lim"]["series"] or []
    adv = sum(1 for s in lim if max(s["timestamps"]) / 1000 >= t_lim - 1)
    vals = sorted({v for s in lim for v in s["values"]})
    o.append(f"| D5 | export `drops_lim` | {len(lim)} 條 series；最新一筆的時間在 D5 寫入之後的：{adv} 條；出現過的值：{','.join(fmt(v) for v in vals)}（D3 寫 1、2，D5 寫 3） |")
    return o + [""]


def changes(recs):
    out, prev = [], None
    t0 = recs[0]["t"]
    phase = None
    for r in recs:
        if "mark" in r:
            if r["mark"] in ("d0-warmup", "d1", "d2", "d3-start", "d3-last-write", "d4-observe", "d5", "d5-restarted", "end"):
                out.append(f"+{round(r['t'] - t0):>4}s  == {r['mark']}")
            continue
        a = "n/a" if r["alerts"] is None else ",".join(
            f"{x['name']}{{{x['reason']}}}={x['state']}" if x["reason"] else f"{x['name']}={x['state']}" for x in r["alerts"]) or "空"
        v = r["vm"]
        cur = "vm 連不上" if v is None else f"cur {fmt(v['cur'])}/{fmt(v['max'])}"
        line = f"{cur} | {a}"
        if line != prev:
            out.append(f"+{round(r['t'] - t0):>4}s  {line}")
            prev = line
    return out


def main():
    recs = load()
    day = time.strftime("%Y-%m-%d", time.localtime(recs[0]["t"]))
    dur = round((mark(recs, "end")["t"] - recs[0]["t"]) / 60, 1)
    L = [f"# exp-vm-drops 結果（{day}）", "",
         "`python3 run.py` 跑一輪，再 `python3 summarize.py > results/run-YYYYMMDD.md`。原始取樣：`drops.jsonl`。",
         "寫入一律 `POST /api/v1/import/prometheus`（`Content-Type: text/plain`），每個請求一行。計數差值是寫入前與寫完 3 秒後各讀一次 vm 的 `/metrics` 相減；"
         "「查得到」是寫完 10 秒後用 `/api/v1/export`（`start`、`end` 包住那筆的時間戳）。alert 的秒數來自每 5 秒一筆的取樣，誤差約 ±5 秒；牆上時間。",
         f"整輪時間（從開始取樣到結束）：約 {dur} 分（另加啟動與 down 的時間）。", ""] + clock_note(recs) + [
         "## D0 起始狀態（暖機 90 秒）", ""] + d0(recs)
    L += ["## D1 時間戳（`-retentionPeriod=1d`）", ""] + d1(recs)
    L += ["## D2 label 數、label 名稱與值的長度、NaN", "",
          "39／40／41 個 label 的 series 名稱都是 `drops_lbl`，label 是 `l00`、`l01`…（不含 `__name__`），值分別寫 39、40、41，用值分辨。", ""] + d2(recs)
    L += ["## D3 每小時 series 上限（`-storage.maxHourlySeries=30`）", "",
          "每一步的請求間隔 0.2 秒；current／max 是那一步寫入前與寫完 3 秒後的 `vm_hourly_series_limit_current_series`／`vm_hourly_series_limit_max_series`。", ""] + d3(recs)
    L += ["## D4 D3 最後一次寫入後觀察 420 秒：vmalert-obs 上的 alert", "",
          "秒數以該 reason 最後一次被丟的請求時間為 0（D1、D2 是那一次寫入；D3 的 `hourly_limit_exceeded` 是 `drops_over` 第二次寫入那一步的最後一個請求）。"
          "「消失」是最後一筆 firing（或 pending）之後第一筆沒有的取樣。只看 D5 開始之前。", ""] + d4(recs)
    L += ["## D5 重啟後的名額（`docker compose restart vm`）", ""] + d5(recs)
    L += ["## 逐筆變化", "", "只列和前一筆不同的取樣：vm 的 series 名額 current/max，與 vmalert-obs 的 alert（大括號裡是 `reason`）。", "", "```"] + changes(recs) + ["```", ""]
    print("\n".join(L))


if __name__ == "__main__":
    main()
