"""把 results/disk-readonly.jsonl 與 results/disk-zero.jsonl 整理成人讀的結果檔（Markdown），寫到 stdout。

秒數都是 host 的牆上時間，從那個動作（dd 開始、rm 結束、start 指令）算起。
「每 0.5 秒取樣」只在佔空間與放空間前後約 40–60 秒有；其餘是每 5 秒一筆的取樣，誤差約 ±5 秒；
官方算式每 15 秒查一次。vm log 的時間戳是容器內的牆上時間（和 host 同一個核心時鐘）。
這台機器的牆上時鐘每 30 秒左右跳一次（淨往前約 3.3 秒），有時看起來是單純往前跳，有時是先往回、緊接著往前；
跳動從相鄰兩筆寫入的時間戳找（見 jumps()），結果檔開頭列出兩種各幾次、各約多少；
30 秒以內的秒數，起點到終點之間有跳動就加註「這段期間時鐘跳動 n 次（共約 ±x 秒）」。
"""
import json, os, re, time
from datetime import datetime

RES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
OK = (200, 204)
ORDER = ["DiskRunsOutOfSpaceIn3Days", "NodeBecomesReadonlyIn3Days", "DiskRunsOutOfSpace",
         "DiskRunsOutOfSpaceIn3Days（去掉 < 3*24*3600 > 0）", "NodeBecomesReadonlyIn3Days（去掉 < 3*24*3600 > 0）",
         "NodeBecomesReadonlyIn3Days 的分子", "DiskRunsOutOfSpace（去掉 > 0.8）"]


def load(mode):
    p = os.path.join(RES, f"disk-{mode}.jsonl")
    if not os.path.exists(p):
        return None
    with open(p) as f:
        return [json.loads(l) for l in f if l.strip()]


def mark(recs, name):
    return next((r for r in recs if r.get("mark") == name), None)


def kind(recs, k):
    return [r for r in recs if r.get("kind") == k]


def fmt(v, nd=1):
    if v is None:
        return "null"
    if isinstance(v, str):
        return v
    v = float(v)
    return str(int(v)) if v.is_integer() else str(round(v, nd))


def sec(x):
    return "—" if x is None else f"約 {fmt(x, 1)} 秒"


def logt(line):
    m = re.match(r"^(\S+Z)\t", line or "")
    if not m:
        return None
    return datetime.fromisoformat(m.group(1).replace("Z", "+00:00")).timestamp()


def dockt(s):
    """docker inspect 的時間（奈秒精度、Z）轉 epoch。"""
    if not s or s.startswith("0001"):
        return None
    m = re.match(r"^(\S+?)(\.\d+)?Z$", s)
    frac = (m.group(2) or ".0")[:7]
    return datetime.fromisoformat(m.group(1) + frac + "+00:00").timestamp()


def codes(ws):
    c = {}
    for w in ws:
        k = "連不上（null）" if w["code"] is None else str(w["code"])
        c[k] = c.get(k, 0) + 1
    return "、".join(f"{k}：{v} 筆" for k, v in sorted(c.items())) or "沒有寫入"


def qcodes(ss):
    c = {}
    for s in ss:
        k = "連不上（null）" if s["vm_query"]["code"] is None else str(s["vm_query"]["code"])
        c[k] = c.get(k, 0) + 1
    return "、".join(f"{k}：{v} 筆" for k, v in sorted(c.items()))


def short(s, n=200):
    s = (s or "").strip().replace("\n", " ").replace("|", "\\|")
    s = re.sub(r'remoteAddr: "[^"]*"; ', "", s)
    return s[:n] + ("…" if len(s) > n else "")


def first(xs, cond):
    return next((x for x in xs if cond(x)), None)


def state(r, name, job=None):
    if r.get("alerts") is None:
        return "n/a"
    st = [a["state"] for a in r["alerts"] if a["name"] == name and (job is None or a["job"] == job)]
    return "firing" if "firing" in st else ("pending" if "pending" in st else None)


# run.py 的 writer：每 1 秒一筆，下一筆的時間是牆上時間的整秒格子（nxt += 1），等待用 stop.wait（不受跳動影響），
# 回應超過 1 秒時跳過錯過的格子。HTTP 請求只要幾毫秒，所以沒有跳動時相鄰兩筆的時間戳差都在 1 秒附近（實際 0.97–1.03）。
# 差小於 0.5 秒（含負的）或大於 1.8 秒，就是中間的牆上時鐘跳了：
# - 單純往前：差約 1 + 跳的秒數（例如 +4.33）；
# - 先往回、緊接著往前：先是 1 − 往回的秒數（例如 −3.2），下一個差是 1 + 往回的秒數（writer 照格子多等的）+ 往前的秒數（例如 +12.8）。
# 跳動之後 writer 會跳到下一個整秒格子，下一個差落在 0–0.5 秒（例如 0.4）；那是重新對齊格子，不是另一次跳動，不另外算。
W_EVERY = 1.0
W_GAP_OK = (0.5, 1.8)


def jumps(recs):
    """從相鄰兩筆寫入（kind "w"，照檔案順序）的時間戳差找跳動。
    回傳 [{"kind": "往前"／"往回再往前"／"往回", "lo", "hi"（牆上時間的區間）, "diffs", "back", "fwd", "net"}]。"""
    W = kind(recs, "w")
    d = [((b["ts"] - a["ts"]) / 1000, a, b) for a, b in zip(W, W[1:])]
    out, i = [], 0
    while i < len(d):
        x, a, b = d[i]
        if W_GAP_OK[0] <= x <= W_GAP_OK[1]:
            i += 1
            continue
        if x < 0 and i + 1 < len(d) and d[i + 1][0] > W_GAP_OK[1]:
            y, _, c = d[i + 1]
            back, fwd = W_EVERY - x, x + y - 2 * W_EVERY
            out.append({"kind": "往回再往前", "lo": min(a["ts"], b["ts"], c["ts"]) / 1000, "hi": max(a["ts"], b["ts"], c["ts"]) / 1000,
                        "diffs": (x, y), "back": back, "fwd": fwd, "net": fwd - back})
            i += 2
        elif x > W_GAP_OK[1]:
            out.append({"kind": "往前", "lo": a["ts"] / 1000, "hi": b["ts"] / 1000, "diffs": (x,), "back": 0.0,
                        "fwd": x - W_EVERY, "net": x - W_EVERY})
            i += 1
        elif x < 0:  # 往回之後就沒有下一筆（輪的最後）
            out.append({"kind": "往回", "lo": b["ts"] / 1000, "hi": a["ts"] / 1000, "diffs": (x,), "back": W_EVERY - x,
                        "fwd": 0.0, "net": x - W_EVERY})
            i += 1
        else:
            i += 1  # 0 ≤ 差 < 0.5：跳動後重新對齊格子
            continue
        if i < len(d) and 0 <= d[i][0] < W_GAP_OK[0]:
            i += 1
    return out


JUMPS = []


def jn(a, b):
    """[a, b] 之間有沒有時鐘跳動；有就加註次數與淨秒數。跳動的區間（前後兩筆寫入的時間戳）和 (a, b) 有重疊就算。"""
    if a is None or b is None:
        return ""
    lo, hi = min(a, b), max(a, b)
    js = [j for j in JUMPS if j["lo"] < hi and j["hi"] > lo]
    if not js:
        return ""
    return f"（這段期間時鐘跳動 {len(js)} 次，共約 {sum(j['net'] for j in js):+.1f} 秒）"


def rng(xs, nd=1):
    xs = sorted(xs)
    if not xs:
        return "—"
    a, b = f"{xs[0]:+.{nd}f}", f"{xs[-1]:+.{nd}f}"
    return a if a == b else f"{a}～{b}"


def jump_note(name, recs):
    js = jumps(recs)
    f = [j for j in js if j["kind"] == "往前"]
    p = [j for j in js if j["kind"] == "往回再往前"]
    b = [j for j in js if j["kind"] == "往回"]
    lows = sorted(j["lo"] for j in js)
    gap = sorted(y - x for x, y in zip(lows, lows[1:]))
    o = (f"- 輪 {name}：{len(js)} 次。單純往前 {len(f)} 次（相鄰兩筆時間戳差 {rng([j['diffs'][0] for j in f], 2)} 秒，扣掉名目 1 秒是往前約 {rng([j['fwd'] for j in f])} 秒）；"
         f"先往回、緊接著往前 {len(p)} 次（差 {rng([j['diffs'][0] for j in p])} 秒接 {rng([j['diffs'][1] for j in p])} 秒，"
         f"換算往回約 {rng([j['back'] for j in p]).replace('+', '')} 秒、往前約 {rng([j['fwd'] for j in p])} 秒，淨 {rng([j['net'] for j in p])} 秒）")
    if b:
        o += f"；只看到往回 {len(b)} 次（往回之後這一輪就結束了，差 {rng([j['diffs'][0] for j in b], 2)} 秒）"
    if gap:
        o += f"；相鄰兩次相隔約 {gap[len(gap) // 2]:.1f} 秒牆上時間（中位數）"
    return o + "。"


def ro_of(s):
    return None if s.get("vm") is None else s["vm"]["vm_storage_is_read_only"]


def describe(Q, name, t_ref, t_from, t_to):
    """一個算式在 [t_from, t_to) 的變化：依「有沒有結果、值的正負」分段，每段寫起點秒數、筆數、值的範圍。"""
    qs = [q for q in Q if t_from <= q["t"] < t_to]
    segs = []
    for q in qs:
        r = q["q"][name]
        if r["n"] is None:
            key = f"查詢失敗（HTTP {r['code']}）"
        elif r["n"] == 0:
            key = "沒有結果"
        else:
            v = r["values"][0]
            key = "有結果，值 " + ("< 0" if v < 0 else "> 0" if v > 0 else "= 0")
        if segs and segs[-1]["key"] == key:
            segs[-1]["n"] += 1
            if r["n"]:
                segs[-1]["vals"].append(r["values"][0])
        else:
            segs.append({"key": key, "t": q["t"] - t_ref, "n": 1, "vals": [r["values"][0]] if r["n"] else []})
    parts = []
    for s in segs:
        v = ""
        if s["vals"]:
            lo, hi = min(s["vals"]), max(s["vals"])
            v = f"（{gfmt(lo)}" + (f"～{gfmt(hi)}" if hi != lo else "") + "）"
        parts.append(f"約 {round(s['t'])} 秒起{s['key']}{v} {s['n']} 次")
    return "；".join(parts) + f"（共 {len(qs)} 次）" if parts else "沒有查詢"


def gfmt(v):
    a = abs(v)
    if a >= 1e5 or (a and a < 1e-3):
        return f"{v:.3g}"
    return fmt(v, 4)


def rules_rows(T, Q, t_ref, t_from, t_to, names=ORDER):
    return [f"{T} 官方算式 `{n}` | {describe(Q, n, t_ref, t_from, t_to)} |" for n in names]


def first_line(logs, pat):
    for l in (logs or {}).get("not_info", []) + (logs or {}).get("tail", []):
        if re.search(pat, l):
            return l
    return None


def levels(logs):
    c = (logs or {}).get("counts", {})
    return "、".join(f"{k}：{v} 行" for k, v in sorted(c.items())) or "沒有 log"


def k0(recs, mode):
    st, sf, info = mark(recs, "k0-start"), mark(recs, "k0-samefs"), mark(recs, "k0-info")
    T = f"| K0 | 輪 {mode} |"
    o = [f"| K0 | 輪 {mode} | 項目 | 結果 |", "|---|---|---|---|"]
    for k, v in info["versions"].items():
        m = re.search(r'short_version="([^"]+)"', v or "")
        o.append(f"{T} 版本 {k} | {m.group(1) if m else 'null'} |")
    fl = info["flag"] or ""
    val = re.search(r'value="([^"]*)"', fl)
    o.append(f"{T} `-storage.minFreeDiskSpaceBytes` | {val.group(1) if val else 'null'}"
             f"{'（有設定）' if 'is_set=\"true\"' in fl else '（預設）'} |")
    vm = info["vm"]
    o.append(f"{T} 暖機結束時 `vm_total_disk_space_bytes`／`vm_free_disk_space_bytes`／`vm_free_disk_space_limit_bytes` | "
             f"{fmt(vm['vm_total_disk_space_bytes'])}／{fmt(vm['vm_free_disk_space_bytes'])}／{fmt(vm['vm_free_disk_space_limit_bytes'])} bytes |")
    o.append(f"{T} 暖機結束時 `vm_storage_is_read_only` | {fmt(vm['vm_storage_is_read_only'])} |")
    o.append(f"{T} 兩個容器看到同一個檔案系統 | filler 寫 10MiB（10485760 bytes）後 vm 的 `vm_free_disk_space_bytes` 少 "
             f"{fmt(sf['before'] - sf['after_write'])} bytes；刪掉後比寫之前少 {fmt(sf['before'] - sf['after_rm'])} bytes |")
    for k, lab in (("date_header_minus_host", "HTTP `Date` 標頭 − host 時間（秒精度）"),
                   ("time_lo1ms_minus_host", "`time()`（`latency_offset=1ms`）− host 時間"),
                   ("time_default_minus_host", "`time()`（預設）− host 時間")):
        o.append(f"{T} {lab} | 開始時 {fmt(st['clock'][k], 2)} 秒；暖機結束時 {fmt(info['clock'][k], 2)} 秒 |")
    g = info["groups"]
    notok = [f"{x['name']}（{x['health']}）" for gg in g for x in gg["not_ok"]]
    o.append(f"{T} vmalert-obs 載入 {len(g)} 個 group、{sum(x['rules'] for x in g)} 條 rule"
             f"（{'、'.join(f'{x['name']} {x['rules']} 條' for x in g)}） | health 不是 ok 的 rule：{len(notok)} 條{'：' + '、'.join(notok) if notok else ''} |")
    S = [r for r in kind(recs, "s") if r["t"] <= info["t"]]
    ever = sorted({f"{a['name']}{{job=\"{a['job']}\"}}={a['state']}" if a["job"] else f"{a['name']}={a['state']}"
                   for r in S for a in (r["alerts"] or [])})
    o.append(f"{T} 暖機 120 秒內曾經 pending／firing 的 alert | {'、'.join(ever) or '沒有'}（{len(S)} 筆取樣） |")
    W = [w for w in kind(recs, "w") if w["t"] <= info["t"]]
    o.append(f"{T} 暖機期間寫入 | {codes(W)} |")
    Q = kind(recs, "rules")
    t0 = recs[0]["t"]
    o += [f"{T} 暖機期間官方算式 `{n}` | {describe(Q, n, t0, t0, info['t'] + 1)} |" for n in ORDER]
    return o + [""]


def fast_switch(F, t_from, t_to, val):
    """[t_from, t_to) 內每 0.5 秒取樣第一筆 ro == val，與它前一筆不是 val 的取樣。"""
    fs = [f for f in F if t_from - 10 <= f["t"] < t_to]
    hit = first([f for f in fs if f["t"] >= t_from], lambda f: f["ro"] == val)
    if not hit:
        return None, None
    prev = [f for f in fs if f["t"] < hit["t"] and f["ro"] != val]
    return hit, (prev[-1] if prev else None)


def fill_rows(T, recs, m, logs_line_t, verb="佔空間"):
    return f"{T} {verb} | filler `dd` 寫 {m['mib']} MiB（`{short(m['out'].splitlines()[-1], 80)}`）；寫之前可用 {fmt(m['free_before'])} bytes，寫之後 {fmt(m['free_after'])} bytes（門檻 {fmt(m['limit'])}） |"


def k1k2(recs):
    JUMPS[:] = jumps(recs)
    F, S, W, Q = kind(recs, "fast"), kind(recs, "s"), kind(recs, "w"), kind(recs, "rules")
    fm, k1l, k2, ex = mark(recs, "fill-fill-ro"), mark(recs, "k1-logs"), mark(recs, "k2-recover"), mark(recs, "export")
    td = fm["t_dd_start"]
    trm = k2["t_rm_end"]
    T = "| K1 |"
    o = ["| K1 | 項目 | 結果 |", "|---|---|---|", fill_rows(T, recs, fm, None)]
    hit, prev = fast_switch(F, td, trm, 1.0)
    ro_line = first_line(k1l["logs"], r"switching the storage .* to read-only")
    o.append(f"{T} `vm_storage_is_read_only` 變 1 | dd 開始後{sec(hit['t'] - td) if hit else '沒有發生'}"
             f"（每 0.5 秒取樣的第一筆 1；前一筆 0 在{sec(prev['t'] - td) if prev else '—'}）；"
             f"vm log 的切換時間在 dd 開始後{sec(logt(ro_line) - td) if ro_line else '—'}{jn(td, hit['t'] if hit else None)} |")
    o.append(f"{T} vm log 裡和唯讀有關的那一行（截短） | `{short(ro_line, 260)}` |")
    k1w = [w for w in W if td <= w["t"] < k2["t_rm_start"]]
    o.append(f"{T} dd 開始到刪檔之間的寫入 | {codes(k1w)}（共 {len(k1w)} 筆） |")
    bad = first(k1w, lambda w: w["code"] not in OK)
    o.append(f"{T} 第一個非成功回應 | dd 開始後{sec(bad['t'] - td) if bad else '沒有'}{jn(td, bad['t'] if bad else None)}，HTTP {bad['code'] if bad else '—'}："
             f"`{short(bad['body'] if bad else '', 200)}` |")
    lastok = [w for w in k1w if w["code"] in OK]
    o.append(f"{T} dd 開始後最後一筆成功的寫入 | {('序號 ' + str(lastok[-1]['seq']) + '，dd 開始後' + sec(lastok[-1]['t'] - td) + jn(td, lastok[-1]['t'])) if lastok else '沒有'} |")
    k1s = [s for s in S if td <= s["t"] < k2["t_rm_start"]]
    o.append(f"{T} 唯讀期間對 vm 的查詢 `count(disk_probe)` | {qcodes(k1s)}（每 5 秒一筆） |")
    o.append(f"{T} 唯讀期間 vm 的 `vm_free_disk_space_bytes` | {fmt(min(s['vm']['vm_free_disk_space_bytes'] for s in k1s if s['vm']))}～{fmt(max(s['vm']['vm_free_disk_space_bytes'] for s in k1s if s['vm']))} bytes |")
    o.append(f"{T} K1 期間 vm log 各等級行數 | {levels(k1l['logs'])} |")
    o1 = first(k1s, lambda s: s["obs_ro"] == 1)
    o.append(f"{T} vm-obs 的 `vm_storage_is_read_only` 第一次是 1 | dd 開始後{sec(o1['t'] - td) if o1 else '沒有發生'} |")
    p = first(k1s, lambda s: state(s, "MetaStorageReadOnly") in ("pending", "firing"))
    f = first(k1s, lambda s: state(s, "MetaStorageReadOnly") == "firing")
    o.append(f"{T} MetaStorageReadOnly pending／firing | dd 開始後{sec(p['t'] - td) if p else '沒有發生'}／{sec(f['t'] - td) if f else '沒有發生'}"
             f"（觀察約 {round(k2['t_rm_start'] - td)} 秒） |")
    o.append(f"{T} K1 期間 vm 容器 | " + "、".join(f"{k}：{v} 筆" for k, v in count(s["state"].get("Status") for s in k1s).items()) + " |")
    o += rules_rows(T, Q, td, td - 60, k2["t_rm_start"])
    o.append("")
    # K2
    T = "| K2 |"
    o += ["| K2 | 項目 | 結果 |", "|---|---|---|",
          f"{T} 刪檔 | `rm` 結束後 filler 的可用空間 {fmt(k2['free_after'])} bytes |"]
    hit, prev = fast_switch(F, trm, trm + 90, 0.0)
    rw_line = first_line(ex["logs"], r"switching the storage .* to read-write")
    o.append(f"{T} `vm_storage_is_read_only` 回到 0 | 刪檔後{sec(hit['t'] - trm) if hit else '沒有發生'}"
             f"（每 0.5 秒取樣的第一筆 0；前一筆 1 在{sec(prev['t'] - trm) if prev else '—（刪檔後沒有 1 的取樣）'}）；"
             f"vm log 的切換時間在刪檔後{sec(logt(rw_line) - trm) if rw_line else '—'}{jn(trm, hit['t'] if hit else None)} |")
    o.append(f"{T} vm log 裡和恢復有關的那一行（截短） | `{short(rw_line, 260)}` |")
    k2w = [w for w in W if w["t"] >= k2["t_rm_start"]]
    ok1 = first(k2w, lambda w: w["code"] in OK)
    o.append(f"{T} 刪檔後第一筆成功的寫入 | 刪檔後{sec(ok1['t'] - trm) if ok1 else '沒有'}{jn(trm, ok1['t'] if ok1 else None)}（序號 {ok1['seq'] if ok1 else '—'}） |")
    o.append(f"{T} 刪檔後的寫入 | {codes(k2w)}（共 {len(k2w)} 筆） |")
    k2s = [s for s in S if s["t"] >= trm]
    r0 = first(k2s, lambda s: state(s, "MetaStorageReadOnly") is None)
    o.append(f"{T} MetaStorageReadOnly 解除 | 刪檔後{sec(r0['t'] - trm) if r0 else '沒有發生'}（觀察約 {round(k2s[-1]['t'] - trm)} 秒） |")
    o0 = first(k2s, lambda s: s["obs_ro"] == 0)
    o.append(f"{T} vm-obs 的 `vm_storage_is_read_only` 回到 0 | 刪檔後{sec(o0['t'] - trm) if o0 else '沒有發生'} |")
    kept = {int(v) for _, v in (ex["kept"] or [])}
    rej = [w for w in k1w if w["code"] not in OK]
    acc = [w for w in k1w if w["code"] in OK]
    o.append(f"{T} K1（dd 開始到刪檔）送出的 sample 事後在 export | 被拒絕 {len(rej)} 筆：export 裡有 {sum(1 for w in rej if w['seq'] in kept)} 筆；"
             f"收到成功回應 {len(acc)} 筆：export 裡沒有 {sum(1 for w in acc if w['seq'] not in kept)} 筆 |")
    allacc = [w for w in W if w["code"] in OK and w["t"] < ex["t"] - 10]
    late = [w for w in W if w["code"] in OK and w["t"] >= ex["t"] - 10]
    o.append(f"{T} 整輪收到成功回應但 export 裡沒有（export 前 10 秒內的不計） | {sum(1 for w in allacc if w['seq'] not in kept)} 筆（成功 {len(allacc)} 筆，export {len(kept)} 筆，HTTP {ex['code']}；export 前 10 秒內成功的 {len(late)} 筆不計） |")
    o += rules_rows(T, Q, trm, trm, ex["t"])
    return o + [""]


def count(xs):
    c = {}
    for x in xs:
        c[str(x)] = c.get(str(x), 0) + 1
    return c


def k3(recs):
    JUMPS[:] = jumps(recs)
    F, S, W, Q = kind(recs, "fast"), kind(recs, "s"), kind(recs, "w"), kind(recs, "rules")
    fa, z, lg, rl = mark(recs, "fill-fill-k3a"), mark(recs, "k3-zero"), mark(recs, "k3-logs"), mark(recs, "k3-release")
    td, tz, trm = fa["t_dd_start"], z["t_dd_start"], rl["t_rm_end"]
    T = "| K3 |"
    o = ["| K3 | 項目 | 結果 |", "|---|---|---|", fill_rows(T, recs, fa, None, "先佔到門檻下")]
    hit, prev = fast_switch(F, td, tz, 1.0)
    ro_line = first_line(lg["logs"], r"switching the storage .* to read-only")
    o.append(f"{T} `vm_storage_is_read_only` 變 1 | dd 開始後{sec(hit['t'] - td) if hit else '沒有發生'}；vm log 的切換時間在 dd 開始後{sec(logt(ro_line) - td) if ro_line else '—'}{jn(td, hit['t'] if hit else None)} |")
    o.append(f"{T} 唯讀 30 秒（第一次 dd 開始到第二次 dd 開始） | 寫入 {codes([w for w in W if td <= w['t'] < tz])} |")
    o.append(f"{T} 寫滿 | 第一次 dd 開始後約 {round(tz - td)} 秒{jn(td, tz)}；`dd` 輸出：`{short(z['out'], 160)}`；之後 filler 的可用空間 {fmt(z['filler'][0])} bytes；"
             f"vm 的 `vm_free_disk_space_bytes` {fmt((z['vm'] or {}).get('vm_free_disk_space_bytes'))}、`vm_storage_is_read_only` {fmt((z['vm'] or {}).get('vm_storage_is_read_only'))} |")
    zs = [s for s in S if tz <= s["t"] < rl["t_rm_start"]]
    zero_free = count(s["filler_free"] for s in zs)
    o.append(f"{T} 可用空間 0 的期間 filler 的可用空間（每 5 秒） | " + "、".join(f"{k} bytes：{v} 筆" for k, v in zero_free.items()) + " |")
    st = count(s["state"].get("Status") for s in zs)
    ex1 = first(zs, lambda s: s["state"].get("Status") != "running")
    o.append(f"{T} 可用空間 0 的期間 vm 容器 | " + "、".join(f"{k}：{v} 筆" for k, v in st.items())
             + f"（觀察約 {round(rl['t_rm_start'] - tz)} 秒）；"
             + (f"第一次不是 running：寫滿後{sec(ex1['t'] - tz)}，ExitCode {ex1['state'].get('ExitCode')}" if ex1 else "一直是 running，沒有結束") + " |")
    o.append(f"{T} 第一次 dd 開始到放空間前 vm log 各等級行數 | {levels(lg['logs'])} |")
    fat = first_line(lg["logs"], r"\t(fatal|panic)\t|^panic:|FATAL")
    o.append(f"{T} 第一個 FATAL／panic 行（截短） | {('`' + short(fat, 260) + '`') if fat else '沒有'} |")
    errl = [l for l in lg["logs"]["not_info"] if "\terror\t" in l]
    o.append(f"{T} 第一個 error 行（截短） | {('`' + short(errl[0], 260) + '`') if errl else '沒有'} |")
    o.append(f"{T} 可用空間 0 的期間對 vm 的查詢 `count(disk_probe)` | {qcodes(zs)} |")
    o.append(f"{T} 可用空間 0 的期間寫入 | {codes([w for w in W if tz <= w['t'] < rl['t_rm_start']])} |")
    o.append(f"{T} 可用空間 0 的期間 MetaStorageReadOnly | " + "、".join(f"{k}：{v} 筆" for k, v in count(state(s, "MetaStorageReadOnly") or "沒有" for s in zs).items()) + " |")
    o.append(f"{T} 放空間 | `rm` 結束後 filler 的可用空間 {fmt(rl['free_after'])} bytes；vm 容器 {rl['state'].get('Status')} |")
    hit, prev = fast_switch(F, trm, trm + 60, 0.0)
    o.append(f"{T} 放空間後 `vm_storage_is_read_only` 回到 0 | 刪檔後{sec(hit['t'] - trm) if hit else '沒有發生'}{jn(trm, hit['t'] if hit else None)} |")
    k4b = mark(recs, "k4-before")
    aw = [w for w in W if trm <= w["t"] < k4b["t"]]
    ok1 = first(aw, lambda w: w["code"] in OK)
    o.append(f"{T} 放空間後第一筆成功的寫入 | 刪檔後{sec(ok1['t'] - trm) if ok1 else '沒有'}{jn(trm, ok1['t'] if ok1 else None)}；放空間後 60 秒的寫入 {codes(aw)} |")
    rs = mark(recs, "k3-restart")
    if rs:
        o.append(f"{T} K3 結束後重新啟動 | {rs['state_before']}；`/health` 回 200：{rs['up_after_s']} 秒{jn(rs['t_start'], rs['t_start'] + (rs['up_after_s'] or 0))} |")
    o += rules_rows(T, Q, td, td - 60, k4b["t"])
    return o + [""]


def k4(recs):
    JUMPS[:] = jumps(recs)
    F, S, W, Q = kind(recs, "fast"), kind(recs, "s"), kind(recs, "w"), kind(recs, "rules")
    b, z, e, ex = mark(recs, "k4-before"), mark(recs, "k4-zero"), mark(recs, "k4-end"), mark(recs, "export")
    tz = z["t_dd_start"]
    T = "| K4 |"
    vb = b["vm"]
    o = ["| K4 | 項目 | 結果 |", "|---|---|---|",
         f"{T} 寫滿前 | vm 的 `vm_free_disk_space_bytes` {fmt(vb['vm_free_disk_space_bytes'])}、`vm_storage_is_read_only` {fmt(vb['vm_storage_is_read_only'])}；"
         f"寫滿前 30 秒的寫入 {codes([w for w in W if tz - 30 <= w['t'] < tz])} |",
         f"{T} 寫滿 | `dd` 輸出：`{short(z['out'], 160)}`；之後 filler 的可用空間 {fmt(z['filler'][0])} bytes；"
         f"vm 的 `vm_free_disk_space_bytes` {fmt((z['vm'] or {}).get('vm_free_disk_space_bytes'))}、`vm_storage_is_read_only` {fmt((z['vm'] or {}).get('vm_storage_is_read_only'))} |"]
    a_mark, b_mark = mark(recs, "k4a"), mark(recs, "k4b")
    t_end = a_mark["t_start"] if a_mark else e["t"]
    zs = [s for s in S if tz <= s["t"] < t_end]
    ex1 = first(zs, lambda s: s["state"].get("Status") != "running")
    fin = dockt(e["state"].get("FinishedAt")) if e["state"].get("Status") != "running" else None
    if ex1:
        o.append(f"{T} vm 容器結束 | 寫滿後{sec(ex1['t'] - tz)}（每 5 秒取樣第一筆不是 running）；docker 的 `FinishedAt` 在 dd 開始後{sec(fin - tz if fin else None)}{jn(tz, ex1['t'])}；"
                 f"ExitCode {e['state'].get('ExitCode')}、OOMKilled {e['state'].get('OOMKilled')} |")
    else:
        o.append(f"{T} vm 容器結束 | 沒有結束（觀察約 {round(e['t'] - tz)} 秒） |")
    fat = first_line(e["logs"], r"\t(fatal|panic)\t|^panic:|FATAL")
    o.append(f"{T} 第一個 FATAL／panic 行（截短） | {('`' + short(fat, 300) + '`') if fat else '沒有'} |")
    if fat and logt(fat):
        o.append(f"{T} 那一行的時間 | dd 開始後{sec(logt(fat) - tz)}{jn(tz, logt(fat))} |")
    o.append(f"{T} dd 開始前 5 秒起到結束 vm log 各等級行數 | {levels(e['logs'])} |")
    hit, _ = fast_switch(F, tz, t_end, 1.0)
    ros = [ro_of(s) for s in zs]
    ro_line = first_line(e["logs"], r"switching the storage .* to read-only")
    o.append(f"{T} 結束前 `vm_storage_is_read_only` 有沒有先變 1 | 每 0.5 秒取樣：{('有，dd 開始後' + sec(hit['t'] - tz)) if hit else '沒有看到 1'}"
             f"（{sum(1 for f in F if tz <= f['t'] < t_end)} 筆，其中連不上 {sum(1 for f in F if tz <= f['t'] < t_end and f['ro'] is None)} 筆）；"
             f"vm log 的唯讀切換行：{('dd 開始後' + sec(logt(ro_line) - tz) + jn(tz, logt(ro_line))) if ro_line else '沒有'} |")
    w4 = [w for w in W if tz <= w["t"] < t_end]
    o.append(f"{T} 寫滿後的寫入 | {codes(w4)} |")
    bad = first(w4, lambda w: w["code"] not in OK)
    if bad:
        o.append(f"{T} 寫滿後第一個非成功回應 | dd 開始後{sec(bad['t'] - tz)}{jn(tz, bad['t'])}，HTTP {bad['code']}：`{short(bad['body'], 200)}` |")
    after = [s for s in S if s["t"] >= tz]
    u0 = first(after, lambda s: s["obs_up"] == 0)
    o.append(f"{T} vm-obs 的 `up{{job=\"victoriametrics\"}}` 第一次是 0 | 寫滿後{sec(u0['t'] - tz) if u0 else '沒有發生'}"
             f"（(a) 的 start 指令在寫滿後約 {round(t_end - tz)} 秒） |")
    p = first(after, lambda s: state(s, "MetaTargetDown", "victoriametrics") in ("pending", "firing"))
    f = first(after, lambda s: state(s, "MetaTargetDown", "victoriametrics") == "firing")
    r = first([s for s in after if f and s["t"] > f["t"]], lambda s: state(s, "MetaTargetDown", "victoriametrics") is None)
    o.append(f"{T} MetaTargetDown{{job=\"victoriametrics\"}} pending／firing／解除 | 寫滿後{sec(p['t'] - tz) if p else '沒有發生'}／"
             f"{sec(f['t'] - tz) if f else '沒有發生'}／{sec(r['t'] - tz) if r else '沒有發生'}"
             f"{'（firing 那一筆在 (a) 的 start 指令之後）' if f and f['t'] >= t_end else ''} |")
    o.append(f"{T} 寫滿後到 (a) 之前對 vm 的查詢 `count(disk_probe)` | {qcodes(zs)} |")
    if a_mark:
        ta = a_mark["t_start"]
        fa = first_line(a_mark["logs"], r"\t(fatal|panic)\t|^panic:|FATAL")
        o.append(f"{T} (a) 空間仍是 0 時 `docker compose start vm`，30 秒後 | 容器 {a_mark['state'].get('Status')}，ExitCode {a_mark['state'].get('ExitCode')}；"
                 f"`/health` {a_mark['health']}；filler 的可用空間 {fmt(a_mark['filler'][0])} bytes |")
        a1 = first([s for s in S if ta <= s["t"] < ta + 30], lambda s: s["vm"] is not None)
        if a1:
            o.append(f"{T} (a) 啟動後第一筆讀得到 `/metrics` 的取樣 | start 後{sec(a1['t'] - ta)}{jn(ta, a1['t'])}：`vm_storage_is_read_only` {fmt(ro_of(a1))}、"
                     f"`vm_free_disk_space_bytes` {fmt(a1['vm']['vm_free_disk_space_bytes'])}、`vm_app_prev_shutdown_unclean` {fmt(a1['vm']['vm_app_prev_shutdown_unclean'])} |")
        o.append(f"{T} (a) 30 秒內的寫入 | {codes([w for w in W if ta <= w['t'] < ta + 30])} |")
        o.append(f"{T} (a) 30 秒內對 vm 的查詢 `count(disk_probe)` | {qcodes([s for s in S if ta <= s['t'] < ta + 30])} |")
        o.append(f"{T} (a) 第一個 FATAL／panic 行（截短） | {('`' + short(fa, 300) + '`') if fa else '沒有'} |")
        uc = first_line(a_mark["logs"], r"Previous shutdown was unclean")
        o.append(f"{T} (a) vm log 各等級行數 | {levels(a_mark['logs'])}；非正常關閉的那一行：{('`' + short(uc, 220) + '`') if uc else '沒有'} |")
    if b_mark:
        tb = b_mark["t_rm_end"]
        vm = b_mark["vm"] or {}
        bl = mark(recs, "k4b-logs")
        rw = first_line(bl["logs"], r"switching the storage .* to read-write")
        if b_mark["state_before"].get("Status") == "running":
            o.append(f"{T} (b) 刪檔 | 刪檔時 vm 已經在執行（(a) 起來了），沒有再下 start；刪檔後讀到的 `vm_app_prev_shutdown_unclean` {fmt(vm.get('vm_app_prev_shutdown_unclean'))}、"
                     f"`vm_storage_is_read_only` {fmt(vm.get('vm_storage_is_read_only'))} |")
        else:
            o.append(f"{T} (b) 刪檔後 `docker compose start vm` | `/health` 回 200：start 後{sec(b_mark['up_after_s'])}{jn(b_mark['t_start'], b_mark['t_start'] + (b_mark['up_after_s'] or 0))}；"
                     f"`vm_app_prev_shutdown_unclean` {fmt(vm.get('vm_app_prev_shutdown_unclean'))}、`vm_storage_is_read_only` {fmt(vm.get('vm_storage_is_read_only'))} |")
        o.append(f"{T} (b) 刪檔後回到可寫 | vm log 的切換時間在刪檔後{sec(logt(rw) - tb) if rw else '—'}{jn(tb, logt(rw) if rw else None)}：`{short(rw, 200)}` |")
        okb = first([w for w in W if w["t"] >= tb], lambda w: w["code"] in OK)
        o.append(f"{T} (b) 刪檔後第一筆成功的寫入 | 刪檔後{sec(okb['t'] - tb) if okb else '沒有'}{jn(tb, okb['t'] if okb else None)}；刪檔後的寫入 {codes([w for w in W if w['t'] >= tb])} |")
        o.append(f"{T} (b) 刪檔後 vm log 各等級行數 | {levels(bl['logs'])} |")
        t_restart = a_mark["t_start"] if a_mark else tb
        bs = [s for s in S if s["t"] >= t_restart]
        uf = first(bs, lambda s: state(s, "MetaVMUncleanShutdown") == "firing")
        o.append(f"{T} MetaVMUncleanShutdown（從 vm 重新啟動的 start 指令算起） | {('約 ' + fmt(uf['t'] - t_restart, 1) + ' 秒 firing') if uf else '沒有 firing'}"
                 f"（觀察約 {round(bs[-1]['t'] - t_restart) if bs else 0} 秒） |")
        mp = first(bs, lambda s: state(s, "MetaStorageReadOnly") in ("pending", "firing"))
        mf = first(bs, lambda s: state(s, "MetaStorageReadOnly") == "firing")
        o.append(f"{T} MetaStorageReadOnly（從 vm 重新啟動的 start 指令算起） | pending {sec(mp['t'] - t_restart) if mp else '沒有發生'}／firing {sec(mf['t'] - t_restart) if mf else '沒有發生'}；"
                 f"寫滿到重新啟動之間：{'、'.join(f'{k}：{v} 筆' for k, v in count(state(s, 'MetaStorageReadOnly') or '沒有' for s in zs).items())} |")
    kept = {int(v) for _, v in (ex["kept"] or [])}
    acc = [w for w in W if w["code"] in OK and w["t"] < tz]
    lost = [w for w in acc if w["seq"] not in kept]
    last_kept = max((w for w in acc if w["seq"] in kept), key=lambda w: w["seq"], default=None)
    o.append(f"{T} dd 開始之前收到成功回應、export 裡沒有 | **{len(lost)} 筆**"
             + (f"（序號 {lost[0]['seq']}–{lost[-1]['seq']}）" if lost else "")
             + f"；export 留下的、dd 開始前的最後一筆是序號 {last_kept['seq'] if last_kept else '—'}（export HTTP {ex['code']}，整輪 {len(kept)} 筆） |")
    if lost:
        gaps = [w for w in lost if last_kept and w["seq"] < last_kept["seq"]]
        ls = {w["seq"] for w in lost}
        realign = [(b["ts"] - a["ts"]) / 1000 for a, b in zip(W, W[1:]) if a["seq"] in ls and b["seq"] in ls
                   and 0 <= (b["ts"] - a["ts"]) / 1000 < W_GAP_OK[0]]
        o.append(f"{T} 不見的那幾筆換算的秒數 | 用筆數算：{len(lost)} 筆、每 {fmt(W_EVERY)} 秒一筆，約 {fmt(len(lost) * W_EVERY)} 秒"
                 + (f"（其中 {len(realign)} 個間隔是時鐘跳動後 writer 重新對齊整秒格子，只隔 {'、'.join(fmt(x, 2) for x in realign)} 秒）" if realign else "") + "；"
                 f"牆上時間：第一筆不見的時間戳在 dd 開始前{sec(tz - lost[0]['ts'] / 1000)}{jn(lost[0]['ts'] / 1000, tz)}；"
                 f"留下的最後一筆之前有缺的：{len(gaps)} 筆 |")
    post = [w for w in W if w["code"] in OK and tz <= w["t"] < t_end]
    o.append(f"{T} dd 開始之後到結束前收到成功回應的 | {len(post)} 筆，export 裡有 {sum(1 for w in post if w['seq'] in kept)} 筆 |")
    o += rules_rows(T, Q, tz, tz - 30, t_end)
    return o + [""]


def changes(recs):
    out, prev = [], None
    t0 = recs[0]["t"]
    for r in recs:
        if "mark" in r:
            if r["mark"] not in ("k0-warmup",):
                out.append(f"+{round(r['t'] - t0):>5}s  == {r['mark']}")
            continue
        if r.get("kind") != "s":
            continue
        a = "n/a" if r["alerts"] is None else ",".join(
            f"{x['name']}{{{x['job']}}}={x['state']}" if x["job"] else f"{x['name']}={x['state']}" for x in r["alerts"]) or "空"
        vm = r["vm"]
        line = (f"vm {r['state'].get('Status')} ro={fmt(ro_of(r))} free={fmt(vm['vm_free_disk_space_bytes']) if vm else 'null'} "
                f"| filler free={fmt(r['filler_free'])} | query {r['vm_query']['code']} | obs up={fmt(r['obs_up'])} ro={fmt(r['obs_ro'])} | {a}")
        key = re.sub(r"free=\d+", "free=", line)
        if key != prev:
            out.append(f"+{round(r['t'] - t0):>5}s  {line}")
            prev = key
    return out


def main():
    ro, zr = load("readonly"), load("zero")
    day = time.strftime("%Y-%m-%d", time.localtime(ro[0]["t"]))
    dur = lambda recs: round((mark(recs, "end")["t"] - recs[0]["t"]) / 60, 1) if mark(recs, "end") else "?"
    L = [f"# exp-vm-disk 結果（{day}）", "",
         "`python3 run.py readonly`、`python3 run.py zero` 各跑一次，再 `python3 summarize.py > results/run-YYYYMMDD.md`。原始取樣：`disk-readonly.jsonl`、`disk-zero.jsonl`。",
         "寫入每 1 秒一筆 `POST /api/v1/import/prometheus`（`disk_probe`，時間戳用 host 的現在、值用序號），每一筆都記 HTTP 狀態碼，不重送。"
         "秒數是 host 的牆上時間，從 dd 開始（或刪檔結束、start 指令）算起；每 0.5 秒取樣只在佔空間、放空間前後約 40–60 秒，其他是每 5 秒（約 ±5 秒），官方算式每 15 秒。",
         f"每輪時間（從開始取樣到結束）：readonly 約 {dur(ro)} 分、zero 約 {dur(zr) if zr else '—'} 分（另加啟動與 down 的時間）。",
         "",
         "## 時鐘", "",
         "這台 host 的牆上時鐘（`run.py` 用的 `time.time()`、寫入與取樣的時間戳、vm log 與 docker 的時間）會跳。"
         f"相鄰兩筆寫入（名目每 {fmt(W_EVERY)} 秒一筆）的時間戳差小於 {W_GAP_OK[0]} 秒或大於 {W_GAP_OK[1]} 秒就算一次跳動：", "",
         jump_note("readonly", ro)] + ([jump_note("zero", zr)] if zr else []) + ["",
         "「單純往前」的那幾次，往回與往前可能都發生在同一個 1 秒的間隔裡，所以只看得到淨值。"
         "30 秒以內的秒數（切唯讀、第一個 503、恢復、panic、容器結束、第一筆成功寫入、不見的那幾筆…），起點到終點之間有任何一種跳動，"
         "就在後面加註「這段期間時鐘跳動 n 次（共約 ±x 秒）」，扣掉那個淨值才是實際經過的時間；沒有加註的表示期間沒有偵測到跳動。"
         "長秒數（alert 的 pending／firing、vm-obs 的變化…）是牆上時間，每 30 秒左右多算約 3 秒（約一成），沒有改算，只代表量級。", "",
         "官方算式照抄 `rules-official.yml`（v1.155.0 `deployment/docker/rules/alerts-single-node.yml` 第 12–67 行），對 vm-obs 做 instant 查詢、不看 `for`；"
         "另查去掉最後比較的版本與 `NodeBecomesReadonlyIn3Days` 的分子，看得出值的正負。vm-obs 的資料比 vm 晚：`scrape_interval` 15s，加上預設查詢的 `-search.latencyOffset` 30s。", "",
         "## K0 起始狀態（暖機 120 秒）", ""] + k0(ro, "readonly") + (k0(zr, "zero") if zr else [])
    L += ["## K1 切唯讀（輪 readonly）", "", "filler 寫一個檔，讓可用空間比門檻少約 10MB，維持約 120 秒。官方算式那幾列從 dd 開始前 60 秒算起。", ""]
    o = k1k2(ro)
    i = o.index("")
    L += o[:i + 1] + ["## K2 恢復（輪 readonly）", "", "刪掉那個檔，觀察約 90 秒；最後用 `/api/v1/export` 讀回整輪的 `disk_probe`。官方算式那幾列從刪檔起算。", ""] + o[i + 1:]
    if zr:
        L += ["## K3 先唯讀、再到 0（輪 zero）", "", "和 K1 一樣先切唯讀，約 30 秒後再用 `dd` 寫到沒有空間為止，維持約 120 秒，然後刪掉所有佔空間的檔，觀察約 60 秒。官方算式那幾列從第一次 dd 開始前 60 秒算起。", ""] + k3(zr)
        L += ["## K4 一下子到 0（輪 zero）", "", "可用空間在門檻以上、寫入正常時，`dd` 一次寫到沒有空間為止，維持約 120 秒。容器結束時：(a) 空間仍是 0 時 `docker compose start vm` 一次，等 30 秒；(b) 刪檔後再 `docker compose start vm`，觀察約 120 秒；最後用 export 讀回。官方算式那幾列從 dd 開始前 30 秒算起。", ""] + k4(zr)
    for name, recs in (("readonly", ro), ("zero", zr)):
        if recs:
            L += [f"## 逐筆變化（輪 {name}）", "", "只列和前一筆不同的 5 秒取樣（可用空間的數字變動不算）：vm 容器、`vm_storage_is_read_only`、可用空間、對 vm 的查詢、vm-obs 的 `up` 與唯讀、vmalert-obs 的 alert（大括號裡是 job）。", "", "```"] + changes(recs) + ["```", ""]
    print("\n".join(L))


if __name__ == "__main__":
    main()
