"""把 results/<模式>.jsonl 整理成人讀的結果檔（Markdown），寫到 stdout。python3 summarize.py pilot｜free。

「幾秒後」一律是 mono（time.monotonic()）相減；alert 的狀態來自每 5 秒一筆的取樣（誤差約 ±5 秒），
vl 的唯讀狀態在 F2、F3 另有每 1 秒一筆的讀取；對 vm-obs 的查詢每 15 秒一次。
時鐘跳動：所有紀錄依 mono 排序，相鄰兩筆的（wall 差 − mono 差）絕對值超過 1 秒算一次（和 lab/vm/freespace/summarize.py 相同）。
「收到 2xx 卻查不到」是收到 2xx、但最後 LogsQL 讀回來的序號裡沒有的筆數。
輸出只由 jsonl 決定（同一個 jsonl 跑兩次輸出相同）。
"""
import json, os, sys, time

RES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
NEW = ("MetaVLDiskSpaceLow", "MetaVLReadOnlySoon", "LabVLReadOnlySoonNoHistory")
RULES = ("MetaVLDiskSpaceLow", "MetaVLReadOnlySoon", "LabVLReadOnlySoonNoHistory", "MetaVLReadOnly", "LabVLReadOnlyRecent")
RECENT = "LabVLReadOnlyRecent"
MSUB = ("error", "drop", "reject", "discard", "read_only", "insert", "ingest")
VAR = "LabVLReadOnlySoonNoHistory"
HISTORY = "max_over_time(vl_free_disk_space_bytes[5m] offset 1h)"
OFF = "DiskRunsOutOfSpace"
RATIO = "比值 vl_free_disk_space_bytes / vl_total_disk_space_bytes"
PRED = "predict_linear(vl_free_disk_space_bytes[6h], 4 * 3600)"
DROS = "DiskRunsOutOfSpace 的比值（去掉 > 0.8）"
LIMIT = 10000000


def ok(code):
    return code is not None and 200 <= code < 300


def load(name):
    with open(os.path.join(RES, f"{name}.jsonl")) as f:
        return [json.loads(l) for l in f if l.strip()]


def mark(R, name):
    return next((r for r in R if r.get("mark") == name), None)


def kind(R, k):
    return [r for r in R if r.get("kind") == k]


def fmt(v, nd=1):
    if v is None:
        return "null"
    if isinstance(v, str):
        return v
    v = round(float(v), nd) + 0.0
    return str(int(v)) if v.is_integer() else str(v)


def gfmt(v):
    a = abs(v)
    if a >= 1e5 or (a and a < 1e-3):
        return f"{v:.4g}"
    return fmt(v, 4)


def sec(x):
    return "—" if x is None else f"約 {fmt(x, 1)} 秒"


def jumps(R):
    rs = sorted((r for r in R if "mono" in r and "wall" in r), key=lambda r: r["mono"])
    back, fwd = [], []
    for a, b in zip(rs, rs[1:]):
        d = (b["wall"] - a["wall"]) - (b["mono"] - a["mono"])
        if d > 1:
            fwd.append(d)
        elif d < -1:
            back.append(d)
    return back, fwd


def rng(xs):
    return "—" if not xs else (f"{min(xs):+.1f}" if round(min(xs), 1) == round(max(xs), 1) else f"{min(xs):+.1f}～{max(xs):+.1f}")


def state(s, name):
    if s.get("alerts") is None:
        return "n/a"
    st = [a["state"] for a in s["alerts"] if a["name"] == name]
    return "firing" if "firing" in st else ("pending" if "pending" in st else None)


def first(xs, cond):
    return next((x for x in xs if cond(x)), None)


def codes(ws):
    c = {}
    for w in ws:
        k = "連不上（null）" if w["code"] is None else str(w["code"])
        c[k] = c.get(k, 0) + 1
    return "、".join(f"{k}：{v} 筆" for k, v in sorted(c.items())) or "沒有寫入"


def count(xs):
    c = {}
    for x in xs:
        c[str(x)] = c.get(str(x), 0) + 1
    return c


def states_txt(S, name):
    return "、".join(f"{k}：{v} 筆" for k, v in count(state(s, name) or "沒有" for s in S).items()) or "沒有取樣"


def pf(S, name, t_ref, t_from, t_to):
    """[t_from, t_to) 內第一次 pending（或直接 firing）與第一次 firing，從 t_ref 算的秒數。"""
    xs = [s for s in S if t_from <= s["mono"] < t_to]
    p = first(xs, lambda s: state(s, name) in ("pending", "firing"))
    f = first(xs, lambda s: state(s, name) == "firing")
    return p, f, (None if p is None else p["mono"] - t_ref), (None if f is None else f["mono"] - t_ref)


def describe(Q, name, t_ref, t_from, t_to):
    """一個查詢在 [t_from, t_to) 的變化：依「有沒有結果」分段，每段寫起點秒數、次數、值的範圍。"""
    qs = [q for q in Q if t_from <= q["mono"] < t_to]
    segs = []
    for q in qs:
        r = q["q"][name]
        if r["n"] is None:
            key = f"查詢失敗（HTTP {r['code']}）"
        elif r["n"] == 0:
            key = "沒有結果"
        else:
            key = "有結果"
        if segs and segs[-1]["key"] == key:
            segs[-1]["n"] += 1
            if r["n"]:
                segs[-1]["vals"] += r["values"]
        else:
            segs.append({"key": key, "t": q["mono"] - t_ref, "n": 1, "vals": list(r["values"] or []) if r["n"] else []})
    parts = []
    for s in segs:
        v = ""
        if s["vals"]:
            lo, hi = min(s["vals"]), max(s["vals"])
            v = f"（{gfmt(lo)}" + (f"～{gfmt(hi)}" if hi != lo else "") + "）"
        parts.append(f"約 {round(s['t'])} 秒起{s['key']}{v} {s['n']} 次")
    return "；".join(parts) + f"（共 {len(qs)} 次）" if parts else "沒有查詢"


def active_segs(S, name, t_ref, t_from, t_to):
    """[t_from, t_to) 內這條 alert 不是「沒有」的各段：從第幾秒到第幾秒（取樣的時間，從 t_ref 算）、到過的狀態。"""
    out, cur = [], None
    for s in [s for s in S if t_from <= s["mono"] < t_to]:
        st = state(s, name)
        if st in ("pending", "firing"):
            if cur is None:
                cur = {"a": s["mono"], "b": s["mono"], "st": {st}, "n": 1}
            else:
                cur["b"] = s["mono"]
                cur["st"].add(st)
                cur["n"] += 1
        elif cur is not None:
            out.append(cur)
            cur = None
    if cur is not None:
        out.append(cur)
    return "、".join(f"約 {fmt(c['a'] - t_ref, 1)}～{fmt(c['b'] - t_ref, 1)} 秒 {'／'.join(sorted(c['st'], reverse=True))}（{c['n']} 筆）"
                     for c in out) or "沒有"


def vals(Q, name, t_from, t_to):
    return [v for q in Q if t_from <= q["mono"] < t_to and q["q"][name]["n"] for v in q["q"][name]["values"]]


def ro_series(S, F, t_from):
    """(mono, ro, free)：5 秒的取樣與 1 秒的讀取合在一起，依 mono 排序。"""
    xs = [(s["mono"], s["vl"]["vl_storage_is_read_only"], s["vl"]["vl_free_disk_space_bytes"]) for s in S if s.get("vl")]
    xs += [(x["mono"], x["ro"], x["free"]) for x in F if x["ro"] is not None]
    return sorted(x for x in xs if x[0] >= t_from)


def runs(xs):
    """依序的各段：[(值, 筆數)]。"""
    out = []
    for x in xs:
        if out and out[-1][0] == x:
            out[-1][1] += 1
        else:
            out.append([x, 1])
    return out


def parse_metrics(text):
    out = {}
    for line in (text or "").splitlines():
        if not line or line[0] == "#":
            continue
        k, _, v = line.rpartition(" ")
        name = k.split("{")[0]
        if any(x in name.lower() for x in MSUB):
            out[k] = v
    return out


def resolve(S3, n, trm):
    """刪檔後第一筆「沒有」的取樣（從 trm 算的秒數）與之後再出現的第一筆。"""
    r0 = first(S3, lambda s: state(s, n) is None)
    again = first([s for s in S3 if r0 and s["mono"] > r0["mono"]], lambda s: state(s, n) in ("pending", "firing"))
    return r0, again


def vfree(s):
    return (s.get("vl") or {}).get("vl_free_disk_space_bytes")


def judge(R, S, W, Q, F, RO, first_ro, prev_ro, info, t0, f2, tro, rm, ex, f3e, f2e, ro_mark):
    """寫定的 13 條假設，逐條從原始紀錄判定。「刪檔」用 rm 開始的時刻。"""
    tdel, tf3 = rm["mono_rm_start"], f3e["mono"]
    rows = []

    def add(i, okv, txt):
        rows.append(f"| {i} | {'pass' if okv else 'fail'} | {txt} |")

    # g0
    v = info["versions"]
    flag = 'flag{name="storage.minFreeDiskSpaceBytes", value="10000000", is_set="false"}'
    li, vi = info["lines"], info["vl"]
    notok = sum(len(g["not_ok"]) for g in info["groups"] or [])
    c = [v.get("vl") == "v1.53.0", all(v.get(k) == "v1.155.0" for k in ("vm-obs", "vmagent-obs", "vmalert-obs")),
         any(l.startswith(flag) for l in li["flag"]), not li["has_max_disk_space_usage"],
         vi["vl_total_disk_space_bytes"] == 209715200, 0.14 <= info["ratio"] <= 0.16, info["groups"] is not None and notok == 0]
    add("g0-start-state", all(c), f"vl {v.get('vl')}、vm-obs {v.get('vm-obs')}、vmagent-obs {v.get('vmagent-obs')}、vmalert-obs {v.get('vmalert-obs')}；"
        f"flag 那一行{'有' if c[2] else '沒有'}、vl_max_disk_space_usage_bytes {'沒有' if c[3] else '有'}；總量 {fmt(vi['vl_total_disk_space_bytes'])}；"
        f"T0 比值 {info['ratio']:.4f}；health 不是 ok 的 rule {notok} 條")
    # g1
    n = "MetaVLDiskSpaceLow"
    p, fi, ps, fs = pf(S, n, t0, t0, tdel)
    after = [s for s in S if fi and fi["mono"] <= s["mono"] < tdel]
    notf = [s for s in after if state(s, n) != "firing"]
    add("g1-low-warns", bool(p and fi and ps <= 90 and fs <= 420 and not notf),
        f"T0 後{sec(ps) if p else '沒有'} pending、{sec(fs) if fi else '沒有'} firing；firing 之後到刪檔前 {len(after)} 筆取樣裡不是 firing 的 {len(notf)} 筆")
    # g2
    n = "MetaVLReadOnlySoon"
    S1 = [s for s in S if t0 <= s["mono"] < f2]
    nf = sum(1 for s in S1 if state(s, n) == "firing")
    add("g2-flat-no-critical", f2 - t0 >= 3600 and nf == 0,
        f"F1 約 {fmt(f2 - t0, 1)} 秒（{len(S1)} 筆取樣），MetaVLReadOnlySoon firing {nf} 筆")
    # g2b
    q1 = [q for q in Q if t0 <= q["mono"] < t0 + 3600]
    has = sum(1 for q in q1 if q["q"][n]["n"])
    fail_q = sum(1 for q in q1 if q["q"][n]["n"] is None)
    vp = [s for s in S if t0 <= s["mono"] < t0 + 600 and state(s, VAR) == "pending"]
    add("g2b-history-clause", has == 0 and fail_q == 0 and len(vp) > 0,
        f"T0 後 3600 秒內 {len(q1)} 次查詢：有結果 {has} 次、查詢失敗 {fail_q} 次；{VAR} 在 T0 後 600 秒內 pending {len(vp)} 筆"
        + (f"（第一筆在約 {fmt(vp[0]['mono'] - t0, 1)} 秒）" if vp else ""))
    # g3
    p, fi, ps, fs = pf(S, n, f2, f2, tro if tro else tdel)
    add("g3-critical-before-readonly", bool(tro and fi and tro - fi["mono"] >= 120),
        f"F2 開始後{sec(fs) if fi else '沒有'} firing；第一次切唯讀在 F2 開始後{sec(tro - f2) if tro else '沒有'}"
        + (f"，早約 {fmt(tro - fi['mono'], 1)} 秒" if tro and fi else ""))
    # g4
    add("g4-first-readonly-below-limit", bool(first_ro and prev_ro and first_ro[2] < 10000000 and prev_ro[2] >= 10000000),
        f"第一次讀到 1 的那一筆可用 {fmt(first_ro[2]) if first_ro else '—'} bytes，前一筆 {fmt(prev_ro[2]) if prev_ro else '—'} bytes")
    # g5
    q5 = [q for q in Q if t0 <= q["mono"] < (tro if tro else tdel)]
    h5 = sum(1 for q in q5 if q["q"][OFF]["n"] != 0)
    dv = [v2 for q in q5 if q["q"][DROS]["n"] for v2 in q["q"][DROS]["values"]]
    nd = sum(1 for q in q5 if not q["q"][DROS]["n"])
    add("g5-official-blind", bool(tro) and h5 == 0 and dv and max(dv) < 0.05,
        f"T0 到第一次切唯讀 {len(q5)} 次查詢：算式有結果（或查詢失敗）{h5} 次；比值 {gfmt(min(dv)) if dv else '—'}～{gfmt(max(dv)) if dv else '—'}"
        f"（比值沒有結果 {nd} 次，觀測端還沒有資料）")
    # g6
    w429 = [w for w in W if w["code"] == 429]
    outside = [w for w in w429 if not (tro and tro < w["mono"] < tdel + 10)]
    hold = [w for w in w429 if ro_mark and ro_mark["mono"] <= w["mono"] < f2e["mono"]]
    nob = [w for w in w429 if "read-only" not in (w["body"] or "")]
    add("g6-readonly-429", bool(w429) and not outside and len(hold) >= 30 and not nob,
        f"429 共 {len(w429)} 筆，落在範圍外 {len(outside)} 筆；唯讀後維持的約 {fmt(f2e['mono'] - ro_mark['mono'], 1) if ro_mark else '—'} 秒裡 {len(hold)} 筆；"
        f"回應內容沒有 read-only 的 {len(nob)} 筆")
    # g7
    seg = [x for x in RO if tro and tro <= x[0] < tdel]
    sw = [(a2[1], b2[1]) for a2, b2 in zip(seg, seg[1:]) if a2[1] != b2[1]]
    back = next((i for i, x in enumerate(sw) if x == (1, 0)), None)
    again = back is not None and any(x == (0, 1) for x in sw[back + 1:])
    steps_after = [r for r in R if r.get("mark") == "f2-step" and tro and r["mono"] >= tro]
    add("g7-flap-at-threshold", again and not steps_after,
        f"第一次切唯讀到刪檔之間切換 {len(sw)} 次（1→0 {sum(1 for x in sw if x == (1, 0))} 次、0→1 {sum(1 for x in sw if x == (0, 1))} 次）；這段期間 filler 寫檔 {len(steps_after)} 次")
    # g8
    p8, f8, ps8, fs8 = pf(S, "MetaVLReadOnly", tro or 0, tro or 1e18, 1e18)
    add("g8-readonly-alert-fires", bool(f8 and fs8 <= 240),
        f"MetaVLReadOnly 在第一次切唯讀後{sec(fs8) if f8 else '整輪都沒有'} firing" + (("（刪檔前）" if f8['mono'] < tdel else "（刪檔後）") if f8 else ""))
    # g9
    p9, f9, ps9, fs9 = pf(S, RECENT, tro or 0, tro or 1e18, 1e18)
    add("g9-recent-variant-not-later", bool(f9 and fs9 <= 180 and (f8 is None or f9["mono"] <= f8["mono"])),
        f"{RECENT} 在第一次切唯讀後{sec(fs9) if f9 else '整輪都沒有'} firing；MetaVLReadOnly 第一次 firing 在第一次切唯讀後{sec(fs8) if f8 else '整輪都沒有'}")
    # g10
    b0 = first([x for x in F if x["mono"] >= tdel], lambda x: x["ro"] == 0)
    w0 = first([w for w in W if w["mono"] >= tdel], lambda w: ok(w["code"]))
    S3 = [s for s in S if tdel <= s["mono"] < tf3]
    parts, good = [], bool(b0 and b0["mono"] - tdel <= 10 and w0 and w0["mono"] - tdel <= 10)
    for n2 in ("MetaVLDiskSpaceLow", "MetaVLReadOnlySoon", "MetaVLReadOnly"):
        r0, ag = resolve(S3, n2, tdel)
        good = good and bool(r0 and r0["mono"] - tdel <= 150 and not ag)
        parts.append(f"{n2} {('約 ' + fmt(r0['mono'] - tdel, 1) + ' 秒') if r0 else '沒有'}" + (f"（之後約 {fmt(ag['mono'] - tdel, 1)} 秒又 {state(ag, n2)}）" if ag else ""))
    add("g10-release-resolves", good,
        f"刪檔後{sec(b0['mono'] - tdel) if b0 else '沒有'} ro 變回 0、{sec(w0['mono'] - tdel) if w0 else '沒有'} 寫入回到 2xx；第一筆沒有出現的取樣："
        + "、".join(parts))
    # g11
    have = set(ex["values"] or [])
    acc = [w for w in W if ok(w["code"])]
    lost = [w for w in acc if w["seq"] not in have]
    add("g11-no-acked-loss", ex["code"] == 200 and not lost, f"2xx {len(acc)} 筆，讀回查不到 {len(lost)} 筆（讀回 HTTP {ex['code']}）")
    return ["## 假設的判定", "",
            "13 條假設在正式跑之前寫定（`catalog/refs.d/vl-freespace.yaml`），這裡逐條從原始紀錄判定。"
            "「第一次切唯讀」是 F2 開始後 vl 的 `/metrics` 第一次讀到 `vl_storage_is_read_only` 是 1 的那一筆（5 秒的取樣與 1 秒的讀取合起來）；"
            "「刪檔」用 `rm` 開始的時刻。", "", "| id | 判定 | 數字 |", "|---|---|---|"] + rows


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "free"
    assert mode in ("pilot", "free"), "用法：python3 summarize.py pilot｜free"
    R = load(mode)
    S, W, Q, F = kind(R, "s"), kind(R, "w"), kind(R, "q"), kind(R, "fast")
    st, fl, t0m, info = mark(R, "f0-start"), mark(R, "f0-filled"), mark(R, "t0"), mark(R, "f0-info")
    f1e, f2b, ro, cap = mark(R, "f1-end"), mark(R, "f2-begin"), mark(R, "f2-readonly"), mark(R, "f2-cap")
    rm, ex = mark(R, "f3-rm"), mark(R, "readback")
    P = st["params"]
    t0, f2, trm = t0m["mono"], f2b["mono"], rm["mono_rm_end"]
    # 「第一次切唯讀」：F2 開始後，vl 的 /metrics 第一次讀到 vl_storage_is_read_only 是 1 的那一筆（5 秒的取樣與 1 秒的讀取合在一起看）
    RO = ro_series(S, F, f2)
    first_ro = first(RO, lambda x: x[1] == 1)
    prev_ro = ([x for x in RO if first_ro and x[0] < first_ro[0]] or [None])[-1]
    tro = first_ro[0] if first_ro else None
    end2 = rm["mono_rm_start"]
    day = time.strftime("%Y-%m-%d", time.gmtime(R[0]["wall"]))
    b, f = jumps(R)
    cmd = "pilot" if mode == "pilot" else "free"
    L = [f"# exp-vl-freespace 結果（{cmd}，{day} UTC）", "",
         f"`python3 run.py {cmd}` 跑一次，再 `python3 summarize.py {cmd} > results/<檔名>.md`。原始取樣：`results/{mode}.jsonl`。",
         "寫入：每 1 秒（monotonic）`POST /insert/jsonline` 一行 JSON（`src=probe`，帶序號），每一筆記 HTTP 狀態碼，不重送；"
         "最後用 `/select/logsql/query` 讀回整輪的序號。「幾秒」都是 mono 相減；alert 來自每 5 秒一筆的取樣（誤差約 ±5 秒），"
         "對 vm-obs 的查詢每 15 秒一次，F2、F3 另外每 1 秒讀一次 vl 的 `vl_storage_is_read_only`。"
         "vm-obs 的資料比 vl 晚：`scrape_interval` 15s，加上預設查詢的 `-search.latencyOffset` 30s。", "",
         f"參數：F1 {P['f1']} 秒" + ("" if mode == "pilot" else "（歷史條件有結果之後）")
         + f"；F2 每 {P['step']} 秒寫 {P['mib']} MiB（上限 {P['f2_cap']} 秒），唯讀後維持 {P['hold']} 秒；F3 {P['f3']} 秒。", "",
         "## 時鐘與這一輪的長度", "",
         "所有紀錄依 mono 排序，相鄰兩筆的（wall 差 − mono 差）絕對值超過 1 秒算一次時鐘跳動。秒數都用 mono，不受影響。", "",
         f"- 輪 {cmd}：約 {(R[-1]['mono'] - R[0]['mono']) / 60:.1f} 分（mono，從開始到結束）；T0 到讀回約 {(ex['mono'] - t0) / 60:.1f} 分；"
         f"跨到的時鐘跳動：往回 {len(b)} 次（{rng(b)} 秒）、往前 {len(f)} 次（{rng(f)} 秒）。", ""]
    if any(r.get("mark") == "error" for r in R):
        L += [f"- error：{mark(R, 'error')['error']}", ""]

    # ---------- F0 ----------
    T = "| F0 |"
    o = ["## F0 起始狀態", "",
         "先只起 `vl` 與 `filler`；`filler` 寫一個檔讓可用空間約是總量的 15%，之後才起觀測的三個容器。T0 是觀測的三個容器的 `/health` 都回 200 的時間。", "",
         "| F0 | 項目 | 結果 |", "|---|---|---|"]
    for k, v in info["versions"].items():
        o.append(f"{T} 版本 {k} | {v} |")
    li = info["lines"]
    o.append(f"{T} `/metrics` 的 flag 那一行 | " + ("；".join(f"`{l}`" for l in li["flag"]) or "沒有") + " |")
    o.append(f"{T} `/metrics` 有沒有 `vl_max_disk_space_usage_bytes` | {'有' if li['has_max_disk_space_usage'] else '沒有'} |")
    o.append(f"{T} 名稱含 disk／space／read_only 的行（T0 時） | " + "；".join(f"`{l}`" for l in li["disk_space_readonly"]) + " |")
    o.append(f"{T} `vl_data_size_bytes` 的行（T0 時） | " + "；".join(f"`{l}`" for l in li["data_size"]) + " |")
    v0 = st["vl"]
    o.append(f"{T} 佔空間前 `vl_total_disk_space_bytes`／`vl_free_disk_space_bytes` | "
             f"{fmt(v0['vl_total_disk_space_bytes'])}／{fmt(v0['vl_free_disk_space_bytes'])} bytes |")
    o.append(f"{T} 佔空間 | filler `dd` 寫 {fl['mib']} MiB（目標：可用空間 = 總量 × 0.15）；寫之前 filler 看到的可用 {fmt(fl['free_before'])} bytes、總量 {fmt(fl['total'])} bytes，"
             f"寫之後 {fmt(fl['filler_after'])} bytes |")
    vi = info["vl"]
    o.append(f"{T} T0 時 `vl_total_disk_space_bytes`／`vl_free_disk_space_bytes` | "
             f"{fmt(vi['vl_total_disk_space_bytes'])}／{fmt(vi['vl_free_disk_space_bytes'])} bytes |")
    o.append(f"{T} T0 時可用空間的比值（free ÷ total） | {info['ratio']:.4f} |")
    o.append(f"{T} T0 時 `vl_storage_is_read_only` | {fmt(vi['vl_storage_is_read_only'])} |")
    g = info["groups"] or []
    notok = [f"{x['name']}（{x['health']}）" for gg in g for x in gg["not_ok"]]
    o.append(f"{T} vmalert-obs 載入 {len(g)} 個 group、{sum(x['rules'] for x in g)} 條 rule"
             f"（{'、'.join(str(x['name']) + ' ' + str(x['rules']) + ' 條' for x in g)}） | health 不是 ok 的 rule：{len(notok)} 條{'：' + '、'.join(notok) if notok else ''} |")
    g1 = f1e.get("groups") or []
    notok1 = [f"{x['name']}（{x['health']}：{x['lastError']}）" for gg in g1 for x in gg["not_ok"]]
    o.append(f"{T} F1 結束時 health 不是 ok 的 rule | {len(notok1)} 條{'：' + '、'.join(notok1) if notok1 else ''} |")
    o.append(f"{T} T0 之前的寫入 | {codes([w for w in W if w['mono'] < t0])} |")
    qr = first(Q, lambda q: q["q"][RATIO]["n"])
    if qr:
        o.append(f"{T} vm-obs 第一次查得到比值 | T0 後{sec(qr['mono'] - t0)}，值 {gfmt(qr['q'][RATIO]['values'][0])}（低於 0.2：{'是' if qr['q'][RATIO]['values'][0] < 0.2 else '否'}） |")
    L += o + [""]

    # ---------- F1 ----------
    T = "| F1 |"
    t1 = f2
    S1 = [s for s in S if t0 <= s["mono"] < t1]
    o = ["## F1 可用空間不動", "", "從 T0 起算。", "", "| F1 | 項目 | 結果 |", "|---|---|---|"]
    o.append(f"{T} F1 的長度（T0 到 F2 開始） | 約 {fmt(t1 - t0, 1)} 秒 |")
    hm = mark(R, "f1-history")
    if mode == "free":
        o.append(f"{T} `{HISTORY}` 第一次有結果（主迴圈每 5 秒查一次） | " + (f"T0 後{sec(hm['mono'] - t0)}（同一段牆上時間經過約 {fmt(hm['wall'] - t0m['wall'], 1)} 秒）" if hm else "到上限都沒有") + " |")
    o.append(f"{T} `{HISTORY}`（每 15 秒的查詢） | {describe(Q, HISTORY, t0, t0, t1)} |")
    p, fi, ps, fs = pf(S, "MetaVLDiskSpaceLow", t0, t0, t1)
    o.append(f"{T} MetaVLDiskSpaceLow pending／firing | T0 後{sec(ps) if p else '沒有發生'}／{sec(fs) if fi else '沒有發生'} |")
    if fi:
        act = next((a["activeAt"] for a in fi["alerts"] if a["name"] == "MetaVLDiskSpaceLow"), None)
        o.append(f"{T} MetaVLDiskSpaceLow 的 `activeAt`（牆上時間） | {act} |")
    o.append(f"{T} 算式 `MetaVLDiskSpaceLow` | {describe(Q, 'MetaVLDiskSpaceLow', t0, t0, t1)} |")
    for n in ("MetaVLReadOnlySoon", VAR):
        o.append(f"{T} {n} 的狀態（{len(S1)} 筆取樣） | {states_txt(S1, n)} |")
        o.append(f"{T} {n} 出現的時段（從 T0 算） | {active_segs(S, n, t0, t0, t1)} |")
        o.append(f"{T} 算式 `{n}` | {describe(Q, n, t0, t0, t1)} |")
    o.append(f"{T} `{PRED}` | {describe(Q, PRED, t0, t0, t1)} |")
    o.append(f"{T} 比值 free ÷ total（vm-obs） | {describe(Q, RATIO, t0, t0, t1)} |")
    fv = [vfree(s) for s in S1 if vfree(s) is not None]
    if fv:
        fa, fb = vfree(first(S1, lambda s: vfree(s) is not None)), vfree([s for s in S1 if vfree(s) is not None][-1])
        o.append(f"{T} vl 的 `vl_free_disk_space_bytes`（每 5 秒） | {fmt(min(fv))}～{fmt(max(fv))} bytes（最大 − 最小 {fmt(max(fv) - min(fv))}；"
                 f"F1 第一筆 − 最後一筆 {fmt(fa - fb)}） |")
    ds = [s for s in S1 if s.get("vl")]
    if ds:
        o.append(f"{T} vl 的 `vl_data_size_bytes`（F1 第一筆 → 最後一筆） | "
                 + "、".join(f"{k} {fmt(ds[0]['vl']['vl_data_size_bytes'].get(k))} → {fmt(ds[-1]['vl']['vl_data_size_bytes'].get(k))}"
                             for k in sorted(set(ds[0]['vl']['vl_data_size_bytes']) | set(ds[-1]['vl']['vl_data_size_bytes']))) + " bytes |")
    o.append(f"{T} vl 的 `vl_storage_is_read_only`（每 5 秒） | " + "、".join(f"{k}：{v} 筆" for k, v in count((s.get('vl') or {}).get('vl_storage_is_read_only') for s in S1).items()) + " |")
    o.append(f"{T} 寫入 | {codes([w for w in W if t0 <= w['mono'] < t1])} |")
    o.append(f"{T} 官方算式 `{OFF}` | {describe(Q, OFF, t0, t0, t1)} |")
    o.append(f"{T} `{OFF}` 的比值（`> 0.8` 左邊） | {describe(Q, DROS, t0, t0, t1)} |")
    L += o + [""]

    # ---------- F2 ----------
    T = "| F2 |"
    steps = [r for r in R if r.get("mark") == "f2-step"]
    o = [f"## F2 每 {P['step']} 秒多寫 {P['mib']} MiB，直到唯讀；唯讀後 {P['hold']} 秒", "",
         "從 F2 開始（第一次寫檔之前）起算，另註明從切唯讀起算的秒數。", "", "| F2 | 項目 | 結果 |", "|---|---|---|"]
    o.append(f"{T} 寫了幾次 | {len(steps)} 次" + (f"；到 {P['f2_cap']} 秒上限還沒唯讀" if cap else "") + " |")
    if steps:
        o.append(f"{T} 第一次寫完後 vl 的 `vl_free_disk_space_bytes` | {fmt(vfree(steps[0]))} bytes；最後一次寫完後 {fmt(vfree(steps[-1]))} bytes |")
        bad_dd = [s for s in steps if "copied" not in (s.get("out") or "")]
        o.append(f"{T} `dd` 沒有寫完的次數 | {len(bad_dd)} 次" + ("：" + "；".join(f"第 {s['step']} 次 `{s['out'][-120:]}`" for s in bad_dd[:3]) if bad_dd else "") + " |")
    if ro:
        o.append(f"{T} `vl_storage_is_read_only` 變 1 | F2 開始後{sec(tro - f2)}（每 1 秒讀一次的第一筆 1；第 {ro['step']} 次寫完之後） |")
        o.append(f"{T} 切唯讀時 vl 的 `vl_free_disk_space_bytes` | {fmt(vfree(ro))} bytes（比值 {vfree(ro) / ro['vl']['vl_total_disk_space_bytes']:.4f}） |")
        prev0 = [x for x in F if x["mono"] < tro and x["ro"] == 0]
        if prev0:
            o.append(f"{T} 唯讀前最後一筆 0 時的可用空間 | {fmt(prev0[-1]['free'])} bytes（切唯讀前{sec(tro - prev0[-1]['mono'])}） |")
        segs, cur = [], None
        for x in [x for x in F if x["mono"] >= f2 and x["ro"] is not None]:
            if x["ro"] == 1 and cur is None:
                cur = [x["mono"], x["mono"], x["free"]]
            elif x["ro"] == 1:
                cur[1] = x["mono"]
            elif cur is not None:
                segs.append(cur + [x["mono"], x["free"]])
                cur = None
        if cur is not None:
            segs.append(cur + [None, None])
        o.append(f"{T} 每 1 秒的讀取裡 `vl_storage_is_read_only` 是 1 的各段（從切唯讀起算） | {len(segs)} 段："
                 + "、".join(f"約 {fmt(a - tro, 1)}～{fmt(b - tro, 1)} 秒（開始時可用 {fmt(fa)} bytes"
                             + (f"；回到 0 在約 {fmt(c - tro, 1)} 秒，可用 {fmt(fc)} bytes）" if c is not None else "；到讀取結束都是 1）")
                             for a, b, fa, c, fc in segs) + " |")
    else:
        o.append(f"{T} `vl_storage_is_read_only` 變 1 | 沒有發生 |")
    for n in NEW + ("MetaVLReadOnly", RECENT):
        o.append(f"{T} {n} 出現的時段（F2 開始到刪檔，從 F2 開始算） | {active_segs(S, n, f2, f2, end2)} |")
    if tro is not None:
        seg = [x for x in RO if tro <= x[0] < end2]
        sw = [(b2, a2) for a2, b2 in zip(seg, seg[1:]) if a2[1] != b2[1]]
        o.append(f"{T} 第一次切唯讀（5 秒的取樣與 1 秒的讀取合起來的第一筆 1） | F2 開始後{sec(tro - f2)}，可用 {fmt(first_ro[2])} bytes；"
                 f"前一筆 {fmt(prev_ro[2]) if prev_ro else '沒有'} bytes（ro={fmt(prev_ro[1]) if prev_ro else '—'}） |")
        o.append(f"{T} 第一次切唯讀到刪檔之間 `vl_storage_is_read_only` 的切換 | {len(sw)} 次"
                 + ("：" + "、".join(f"約 {fmt(b2[0] - tro, 1)} 秒 {fmt(a2[1])}→{fmt(b2[1])}（可用 {fmt(b2[2])} bytes）" for b2, a2 in sw) if sw else "") + " |")
        t_ro = sum(b2[0] - a2[0] for a2, b2 in zip(seg, seg[1:]) if a2[1] == 1)
        t_rw = sum(b2[0] - a2[0] for a2, b2 in zip(seg, seg[1:]) if a2[1] == 0)
        o.append(f"{T} 第一次切唯讀到刪檔之間，唯讀／可寫合計（相鄰兩筆讀取之間算前一筆的狀態） | 唯讀約 {fmt(t_ro, 1)} 秒、可寫約 {fmt(t_rw, 1)} 秒（共 {len(seg)} 筆讀取） |")
        o.append(f"{T} 第一次切唯讀到刪檔之間，寫入狀態碼依序的各段 | "
                 + "、".join(f"{'null' if c is None else c}×{k}" for c, k in runs([w["code"] for w in W if tro <= w["mono"] < end2])) + " |")
        for n in ("MetaVLReadOnly", RECENT):
            p, fi, ps, fs = pf(S, n, tro, tro, end2)
            o.append(f"{T} {n} pending／firing（從第一次切唯讀起算，到刪檔前） | {sec(ps) if p else '沒有'}／{sec(fs) if fi else '沒有'} |")
    S2b = first([s for s in S if s["mono"] >= f2], lambda s: True)
    for n in NEW:
        at = state(S2b, n) if S2b else None
        if at == "firing":
            o.append(f"{T} {n}（狀態在 F2 開始時：firing） | F2 開始前就已經 firing，F2 到刪檔前是 "
                     f"{'、'.join(sorted({state(s, n) or '沒有' for s in S if f2 <= s['mono'] < end2}))} |")
            continue
        p, fi, ps, fs = pf(S, n, f2, f2, end2)
        txt = f"F2 開始後{sec(ps) if p else '沒有發生'}／{sec(fs) if fi else '沒有發生'}"
        if ro and p:
            d = tro - p["mono"]
            txt += f"；pending 比切唯讀{'早' if d > 0 else '晚'} {sec(abs(d))[2:]}"
        if ro and fi:
            d = tro - fi["mono"]
            txt += f"；firing 比切唯讀{'早' if d > 0 else '晚'} {sec(abs(d))[2:]}"
        elif ro and not fi:
            txt += "；切唯讀前沒有 firing"
        o.append(f"{T} {n} pending／firing（狀態在 F2 開始時：{at or '沒有'}） | {txt} |")
    for n in ("MetaVLReadOnlySoon", VAR):
        q1 = first([q for q in Q if q["mono"] >= f2], lambda q: q["q"][n]["n"])
        o.append(f"{T} 算式 `{n}` 第一次有結果（vm-obs） | " + (f"F2 開始後{sec(q1['mono'] - f2)}" if q1 else "沒有") + " |")
        o.append(f"{T} 算式 `{n}` | {describe(Q, n, f2, f2, end2)} |")
    o.append(f"{T} `{PRED}` | {describe(Q, PRED, f2, f2, end2)} |")
    qp = first([q for q in Q if q["mono"] >= f2], lambda q: q["q"][PRED]["n"] and q["q"][PRED]["values"][0] < LIMIT)
    o.append(f"{T} `predict_linear(...)` 第一次低於 10000000（vm-obs） | " + (f"F2 開始後{sec(qp['mono'] - f2)}，值 {gfmt(qp['q'][PRED]['values'][0])}" if qp else "沒有") + " |")
    o.append(f"{T} 比值 free ÷ total（vm-obs） | {describe(Q, RATIO, f2, f2, end2)} |")
    if ro:
        p, fi, ps, fs = pf(S, "MetaVLReadOnly", tro, f2, end2)
        o.append(f"{T} MetaVLReadOnly pending／firing（從切唯讀起算） | {sec(ps) if p else '沒有發生'}／{sec(fs) if fi else '沒有發生'} |")
        Sro = [s for s in S if tro <= s["mono"] < end2]
        for n in NEW:
            o.append(f"{T} 唯讀期間（約 {round(end2 - tro)} 秒，{len(Sro)} 筆取樣）{n} | {states_txt(Sro, n)} |")
        o.append(f"{T} 唯讀前的寫入（F2 開始到切唯讀） | {codes([w for w in W if f2 <= w['mono'] < tro])} |")
        o.append(f"{T} 唯讀後的寫入（切唯讀到刪檔） | {codes([w for w in W if tro <= w['mono'] < end2])} |")
        bad = first([w for w in W if w["mono"] >= f2], lambda w: not ok(w["code"]))
        if bad:
            d = bad["mono"] - tro
            o.append(f"{T} 第一個非 2xx 回應 | 每 1 秒讀到 `vl_storage_is_read_only` 1 的{'前' if d < 0 else '後'}{sec(abs(d))}（序號 {bad['seq']}），HTTP {bad['code']}：`{bad['body'][:180].strip()}` |")
        o.append(f"{T} 官方算式 `{OFF}`（F2 開始到切唯讀） | {describe(Q, OFF, f2, f2, tro)} |")
        o.append(f"{T} 官方算式 `{OFF}`（唯讀期間，從切唯讀起算） | {describe(Q, OFF, tro, tro, end2)} |")
    else:
        o.append(f"{T} 寫入 | {codes([w for w in W if f2 <= w['mono'] < end2])} |")
        o.append(f"{T} 官方算式 `{OFF}` | {describe(Q, OFF, f2, f2, end2)} |")
    o.append(f"{T} `{OFF}` 的比值（F2 開始到刪檔） | {describe(Q, DROS, f2, f2, end2)} |")
    L += o + [""]

    # ---------- F3 ----------
    T = "| F3 |"
    o = [f"## F3 刪掉所有佔空間的檔，觀察 {P['f3']} 秒", "", "從 `rm` 結束起算。", "", "| F3 | 項目 | 結果 |", "|---|---|---|"]
    o.append(f"{T} 刪檔 | `rm` 結束後 filler 看到的可用空間 {fmt(rm['filler'][0])} bytes；vl 的 `vl_free_disk_space_bytes` {fmt(vfree(rm))} bytes |")
    back = first([x for x in F if x["mono"] >= trm], lambda x: x["ro"] == 0)
    o.append(f"{T} `vl_storage_is_read_only` 回到 0 | 刪檔後{sec(back['mono'] - trm) if back else '沒有發生'}（每 1 秒讀一次的第一筆 0） |")
    ok1 = first([w for w in W if w["mono"] >= rm["mono_rm_start"]], lambda w: ok(w["code"]))
    o.append(f"{T} 刪檔後第一筆 2xx 的寫入 | 刪檔後{sec(ok1['mono'] - trm) if ok1 else '沒有'} |")
    o.append(f"{T} 刪檔後的寫入 | {codes([w for w in W if w['mono'] >= rm['mono_rm_start']])} |")
    S3 = [s for s in S if s["mono"] >= trm]
    for n in RULES:
        before = [s for s in S if s["mono"] < rm["mono_rm_start"]]
        was = state(before[-1], n) if before else None
        r0 = first(S3, lambda s: state(s, n) is None)
        if was is None and not any(state(s, n) in ("pending", "firing") for s in S3):
            o.append(f"{T} {n}（刪檔前最後一筆：沒有） | 刪檔前後都沒有出現（看了約 {round(S3[-1]['mono'] - trm)} 秒） |")
            continue
        again = first([s for s in S3 if r0 and s["mono"] > r0["mono"]], lambda s: state(s, n) in ("pending", "firing"))
        o.append(f"{T} {n} 解除（刪檔前最後一筆：{was or '沒有'}） | 刪檔後{sec(r0['mono'] - trm) if r0 else '沒有解除'}"
                 f"（看了約 {round(S3[-1]['mono'] - trm)} 秒）；解除後再出現：{('刪檔後' + sec(again['mono'] - trm) + ' ' + state(again, n)) if again else '沒有'} |")
    f3e = mark(R, "f3-end")
    for n in RULES:
        o.append(f"{T} {n} 出現的時段（刪檔到 F3 結束，從刪檔算） | {active_segs(S, n, trm, trm, f3e['mono'])} |")
    o.append(f"{T} 比值 free ÷ total（vm-obs） | {describe(Q, RATIO, trm, trm, ex['mono'])} |")
    o.append(f"{T} 官方算式 `{OFF}` | {describe(Q, OFF, trm, trm, ex['mono'])} |")
    have = set(ex["values"] or [])
    acc = [w for w in W if ok(w["code"])]
    rej = [w for w in W if not ok(w["code"])]
    lost = [w for w in acc if w["seq"] not in have]
    o.append(f"{T} 整輪收到 2xx 但讀回來沒有 | **{len(lost)} 筆**（2xx {len(acc)} 筆；讀回 {len(have)} 個序號，HTTP {ex['code']}；寫入停止後 10 秒才讀）"
             + (f"；序號 {', '.join(str(w['seq']) for w in lost[:10])}" if lost else "") + " |")
    o.append(f"{T} 沒有 2xx 的寫入卻讀得到 | {sum(1 for w in rej if w['seq'] in have)} 筆（非 2xx {len(rej)} 筆） |")
    lg = ex["logs"]
    o.append(f"{T} vl log 各等級行數（整輪） | " + "、".join(f"{k}：{v} 行" for k, v in sorted(lg["counts"].items())) + " |")
    o.append(f"{T} vl log 含 read-only／readonly 的行 | {lg['readonly_lines']} 行 |")
    for l in lg["readonly_first"][:4]:
        o.append(f"{T} 那種行（前幾行，截短） | `{l.split(chr(9), 1)[-1][:240]}` |")
    o.append(f"{T} vl log 其他非 info 的行 | {len(lg['other_not_info'])} 行 |")
    L += o + [""]

    # ---------- 官方 ----------
    pre_ro = tro if tro else end2
    qs = [q for q in Q if t0 <= q["mono"] < pre_ro]
    qa = [q for q in Q if t0 <= q["mono"] < ex["mono"]]
    dv, dva = vals(Q, DROS, t0, pre_ro), vals(Q, DROS, t0, ex["mono"])
    o = ["## 官方 DiskRunsOutOfSpace", "", "| 官方 | 項目 | 結果 |", "|---|---|---|",
         f"| 官方 | 算式有結果的次數（T0 到切唯讀） | {sum(1 for q in qs if q['q'][OFF]['n'])} 次／{len(qs)} 次 |",
         f"| 官方 | 算式有結果的次數（T0 到讀回，整輪） | {sum(1 for q in qa if q['q'][OFF]['n'])} 次／{len(qa)} 次 |",
         f"| 官方 | 比值（T0 到切唯讀） | {gfmt(min(dv)) if dv else '—'}～{gfmt(max(dv)) if dv else '—'}（門檻 0.8） |",
         f"| 官方 | 比值（整輪） | {gfmt(min(dva)) if dva else '—'}～{gfmt(max(dva)) if dva else '—'} |"]
    L += o + [""]

    # ---------- 三個時間點的 /metrics ----------
    snaps = [(lab, (mark(R, m) or {}).get("metrics_text")) for lab, m in (("T0", "f0-info"), ("F2 開始", "f2-begin"), ("維持結束", "f2-end"))]
    if all(x for _, x in snaps):
        ps = [parse_metrics(x["text"]) for _, x in snaps]
        keys = sorted(set().union(*ps))
        diff = [k for k in keys if len({p.get(k) for p in ps}) > 1]
        o = ["## 三個時間點的 vl /metrics", "",
             f"T0、F2 開始、唯讀後維持結束時各存一份 vl 的 `/metrics` 全文（HTTP {'／'.join(str(x['code']) for _, x in snaps)}）。"
             f"名稱含 {'、'.join('`' + x + '`' for x in MSUB)} 的 series 共 {len(keys)} 個，下表只列三個值不全相同的 {len(diff)} 個；只記錄，不下結論。", "",
             "| series | T0 | F2 開始 | 維持結束 |", "|---|---|---|---|"]
        o += [f"| `{k}` | " + " | ".join(p.get(k, "沒有") for p in ps) + " |" for k in diff]
        L += o + [""]

    # ---------- 假設的判定 ----------
    if mode == "free":
        L += judge(R, S, W, Q, F, RO, first_ro, prev_ro, info, t0, f2, tro, rm, ex, mark(R, "f3-end"), mark(R, "f2-end"), ro) + [""]

    # ---------- 逐筆變化 ----------
    out, prev = [], None
    for r in R:
        if r.get("kind") in ("w", "fast", "q"):
            continue
        if "mark" in r:
            if r["mark"] != "f2-step":
                out.append(f"+{round(r['mono'] - t0):>5}s  == {r['mark']}")
            continue
        vl = r.get("vl") or {}
        al = "n/a" if r.get("alerts") is None else ",".join(f"{x['name']}={x['state']}" for x in r["alerts"]) or "空"
        line = f"ro={fmt(vl.get('vl_storage_is_read_only'))} | {al}"
        if line != prev:
            out.append(f"+{round(r['mono'] - t0):>5}s  free={fmt(vl.get('vl_free_disk_space_bytes'))} {line}")
            prev = line
    L += ["## 逐筆變化", "", "只列和前一筆不同的 5 秒取樣（可用空間的數字變動不算）：`vl_storage_is_read_only`、vmalert-obs 的 alert；秒數是從 T0 起的 mono（負的是 T0 之前）。", "", "```"] + out + ["```", ""]
    print("\n".join(L))


if __name__ == "__main__":
    main()
