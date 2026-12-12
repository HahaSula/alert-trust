"""把 results/free.jsonl 整理成人讀的結果檔（Markdown），寫到 stdout。

「幾秒後」一律是 mono（time.monotonic()）相減；alert 的狀態來自每 5 秒一筆的取樣（誤差約 ±5 秒），
vm 的唯讀狀態在 F2、F3 另有每 1 秒一筆的讀取；對 vm-obs 的查詢每 15 秒一次。
時鐘跳動：所有紀錄依 mono 排序，相鄰兩筆的（wall 差 − mono 差）絕對值超過 1 秒算一次（和 lab/vm/queue/summarize.py 相同）。
「收到 204 卻查不到」是收到成功回應、但最後 export 裡沒有的序號（用值比）。
"""
import json, os, time

RES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
OK = (200, 204)
NEW = ("MetaVMDiskSpaceLow", "MetaVMReadOnlySoon", "LabReadOnlySoonNoHistory")
RULES = ("MetaVMDiskSpaceLow", "MetaVMReadOnlySoon", "LabReadOnlySoonNoHistory", "MetaStorageReadOnly")
VAR = "LabReadOnlySoonNoHistory"
HISTORY = "max_over_time(vm_free_disk_space_bytes[5m] offset 1h)"
OFFICIAL = ("DiskRunsOutOfSpaceIn3Days", "NodeBecomesReadonlyIn3Days", "DiskRunsOutOfSpace")
RATIO = "比值 vm_free_disk_space_bytes / vm_total_disk_space_bytes"
PRED = "predict_linear(vm_free_disk_space_bytes[6h], 4 * 3600)"
DROS = "DiskRunsOutOfSpace 的比值（去掉 > 0.8）"
LIMIT = "vm_free_disk_space_limit_bytes"


def load(name):
    p = os.path.join(RES, f"{name}.jsonl")
    with open(p) as f:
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
    v = float(v)
    return str(int(v)) if v.is_integer() else str(round(v, nd))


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


def main():
    R = load("free")
    S, W, Q, F = kind(R, "s"), kind(R, "w"), kind(R, "q"), kind(R, "fast")
    st, fl, t0m, info = mark(R, "f0-start"), mark(R, "f0-filled"), mark(R, "t0"), mark(R, "f0-info")
    f1e, f2b, ro, cap, f2e = mark(R, "f1-end"), mark(R, "f2-begin"), mark(R, "f2-readonly"), mark(R, "f2-cap"), mark(R, "f2-end")
    rm, f3e, ex = mark(R, "f3-rm"), mark(R, "f3-end"), mark(R, "export")
    t0, f2, trm = t0m["mono"], f2b["mono"], rm["mono_rm_end"]
    tro = ro["mono"] if ro else None
    day = time.strftime("%Y-%m-%d", time.localtime(R[0]["wall"]))
    b, f = jumps(R)
    L = [f"# exp-vm-freespace 結果（{day}）", "",
         "`python3 run.py free` 跑一次，再 `python3 summarize.py > results/run-YYYYMMDD.md`。原始取樣：`results/free.jsonl`。",
         "寫入：每 1 秒（monotonic）`POST /api/v1/import/prometheus` 一筆 `free_probe`（值是序號、時間戳是 host 的現在），每一筆記 HTTP 狀態碼，不重送；"
         "比對用 `vm` 的 `/api/v1/export` 取回的值。「幾秒」都是 mono 相減；alert 來自每 5 秒一筆的取樣（誤差約 ±5 秒），"
         "對 vm-obs 的查詢每 15 秒一次，F2、F3 另外每 1 秒讀一次 vm 的 `vm_storage_is_read_only`。"
         "vm-obs 的資料比 vm 晚：`scrape_interval` 15s，加上預設查詢的 `-search.latencyOffset` 30s。", "",
         "## 時鐘與這一輪的長度", "",
         "所有紀錄依 mono 排序，相鄰兩筆的（wall 差 − mono 差）絕對值超過 1 秒算一次時鐘跳動。秒數都用 mono，不受影響。", "",
         f"- 輪 free：約 {(R[-1]['mono'] - R[0]['mono']) / 60:.1f} 分（mono，從開始到結束）；T0 到 export 約 {(ex['mono'] - t0) / 60:.1f} 分；"
         f"跨到的時鐘跳動：往回 {len(b)} 次（{rng(b)} 秒）、往前 {len(f)} 次（{rng(f)} 秒）。", ""]
    if any(r.get("mark") == "error" for r in R):
        L += [f"- error：{mark(R, 'error')['error']}", ""]

    # ---------- F0 ----------
    T = "| F0 |"
    o = ["## F0 起始狀態", "",
         "先只起 `vm` 與 `filler`；`filler` 寫一個檔讓可用空間約是總量的 15%，之後才起觀測的三個容器。T0 是觀測的三個容器的 `/health` 都回 200 的時間。", "",
         "| F0 | 項目 | 結果 |", "|---|---|---|"]
    for k, v in info["versions"].items():
        o.append(f"{T} 版本 {k} | {v} |")
    flag = next((l for l in info["lines"] if l.startswith("flag{")), "沒有")
    o.append(f"{T} `/metrics` 的 flag 那一行 | `{flag}` |")
    vm0 = st["vm"]
    o.append(f"{T} 佔空間前 `vm_total_disk_space_bytes`／`vm_free_disk_space_bytes`／`vm_free_disk_space_limit_bytes` | "
             f"{fmt(vm0['vm_total_disk_space_bytes'])}／{fmt(vm0['vm_free_disk_space_bytes'])}／{fmt(vm0['vm_free_disk_space_limit_bytes'])} bytes |")
    o.append(f"{T} 佔空間 | filler `dd` 寫 {fl['mib']} MiB（目標：可用空間 = 總量 × 0.15）；寫之前 filler 看到的可用 {fmt(fl['free_before'])} bytes、總量 {fmt(fl['total'])} bytes，"
             f"寫之後 {fmt(fl['filler_after'])} bytes |")
    vi = info["vm"]
    o.append(f"{T} T0 時 `vm_total_disk_space_bytes`／`vm_free_disk_space_bytes`／`vm_free_disk_space_limit_bytes` | "
             f"{fmt(vi['vm_total_disk_space_bytes'])}／{fmt(vi['vm_free_disk_space_bytes'])}／{fmt(vi['vm_free_disk_space_limit_bytes'])} bytes |")
    o.append(f"{T} T0 時可用空間的比值（free ÷ total） | {info['ratio']:.4f} |")
    o.append(f"{T} T0 時 `vm_storage_is_read_only` | {fmt(vi['vm_storage_is_read_only'])} |")
    o.append(f"{T} T0 時 `/metrics` 的四行 | " + "；".join(f"`{l}`" for l in info["lines"] if not l.startswith("flag{")) + " |")
    for k, lab in (("date_header_minus_host", "HTTP `Date` 標頭 − host 時間（秒精度）"),
                   ("time_lo1ms_minus_host", "`time()`（`latency_offset=1ms`）− host 時間"),
                   ("time_default_minus_host", "`time()`（預設）− host 時間")):
        o.append(f"{T} {lab} | 開始時 {fmt(st['clock'][k], 2)} 秒；T0 時 {fmt(info['clock'][k], 2)} 秒 |")
    g = info["groups"] or []
    notok = [f"{x['name']}（{x['health']}）" for gg in g for x in gg["not_ok"]]
    o.append(f"{T} vmalert-obs 載入 {len(g)} 個 group、{sum(x['rules'] for x in g)} 條 rule"
             f"（{'、'.join(str(x['name']) + ' ' + str(x['rules']) + ' 條' for x in g)}） | health 不是 ok 的 rule：{len(notok)} 條{'：' + '、'.join(notok) if notok else ''} |")
    g1 = f1e.get("groups") or []
    notok1 = [f"{x['name']}（{x['health']}：{x['lastError']}）" for gg in g1 for x in gg["not_ok"]]
    o.append(f"{T} F1 結束時 health 不是 ok 的 rule | {len(notok1)} 條{'：' + '、'.join(notok1) if notok1 else ''} |")
    W0 = [w for w in W if w["mono"] < t0]
    o.append(f"{T} T0 之前的寫入 | {codes(W0)} |")
    q0 = first(Q, lambda q: q["mono"] >= t0)
    if q0:
        o.append(f"{T} T0 後第一次對 vm-obs 查詢（T0 後{sec(q0['mono'] - t0)}） | 比值 {describe([q0], RATIO, t0, 0, 1e18)}；"
                 f"`vm_free_disk_space_limit_bytes` {describe([q0], LIMIT, t0, 0, 1e18)} |")
    qr = first(Q, lambda q: q["q"][RATIO]["n"])
    if qr:
        o.append(f"{T} vm-obs 第一次查得到比值 | T0 後{sec(qr['mono'] - t0)}，值 {gfmt(qr['q'][RATIO]['values'][0])}（從第一筆起就低於 0.2：{'是' if qr['q'][RATIO]['values'][0] < 0.2 else '否'}） |")
    L += o + [""]

    # ---------- F1 ----------
    T = "| F1 |"
    t1 = f2
    S1 = [s for s in S if t0 <= s["mono"] < t1]
    hm, fc = mark(R, "f1-history"), mark(R, "f1-cap")
    o = ["## F1 可用空間不動（到歷史條件有結果再 120 秒）", "",
         f"從 T0 起算。一直維持到 `{HISTORY}` 在 vm-obs 第一次有結果，再多 120 秒。", "", "| F1 | 項目 | 結果 |", "|---|---|---|"]
    o.append(f"{T} F1 的長度 | 約 {fmt(t1 - t0, 1)} 秒（約 {fmt((t1 - t0) / 60, 1)} 分） |")
    o.append(f"{T} `{HISTORY}` 第一次有結果（主迴圈每 5 秒查一次） | " + (f"T0 後{sec(hm['mono'] - t0)}（同一段牆上時間經過約 {fmt(hm['wall'] - t0m['wall'], 1)} 秒）" if hm else "到 70 分鐘上限都沒有") + " |")
    qh = first([q for q in Q if q["mono"] >= t0], lambda q: q["q"][HISTORY]["n"])
    o.append(f"{T} `{HISTORY}`（每 15 秒的查詢） | {describe(Q, HISTORY, t0, t0, t1)}" + (f"；第一次有結果在 T0 後{sec(qh['mono'] - t0)}" if qh else "") + " |")
    p, fi, ps, fs = pf(S, "MetaVMDiskSpaceLow", t0, t0, t1)
    o.append(f"{T} MetaVMDiskSpaceLow pending／firing | T0 後{sec(ps) if p else '沒有發生'}／{sec(fs) if fi else '沒有發生'}（F1 約 {round(t1 - t0)} 秒） |")
    if fi:
        act = next((a["activeAt"] for a in fi["alerts"] if a["name"] == "MetaVMDiskSpaceLow"), None)
        o.append(f"{T} MetaVMDiskSpaceLow 的 `activeAt`（牆上時間） | {act} |")
    for n in ("MetaVMReadOnlySoon", VAR):
        o.append(f"{T} {n} 的狀態（{len(S1)} 筆取樣） | {states_txt(S1, n)} |")
        o.append(f"{T} {n} 出現的時段（從 T0 算） | {active_segs(S, n, t0, t0, t1)} |")
        o.append(f"{T} 算式 `{n}` | {describe(Q, n, t0, t0, t1)} |")
    S1b = [s for s in S1 if s["mono"] >= t0 + 600]
    o.append(f"{T} T0 後 600 秒起到 F1 結束（{len(S1b)} 筆取樣）{VAR} | {states_txt(S1b, VAR)} |")
    o.append(f"{T} 算式 `MetaVMDiskSpaceLow` | {describe(Q, 'MetaVMDiskSpaceLow', t0, t0, t1)} |")
    o.append(f"{T} `predict_linear(vm_free_disk_space_bytes[6h], 4 * 3600)` | {describe(Q, PRED, t0, t0, t1)} |")
    o.append(f"{T} 比值 free ÷ total（vm-obs） | {describe(Q, RATIO, t0, t0, t1)} |")
    fv = [s["vm"]["vm_free_disk_space_bytes"] for s in S1 if s.get("vm")]
    o.append(f"{T} vm 的 `vm_free_disk_space_bytes`（每 5 秒） | {fmt(min(fv))}～{fmt(max(fv))} bytes（差 {fmt(max(fv) - min(fv))}） |")
    o.append(f"{T} vm 的 `vm_storage_is_read_only`（每 5 秒） | " + "、".join(f"{k}：{v} 筆" for k, v in count(s["vm"]["vm_storage_is_read_only"] if s.get("vm") else None for s in S1).items()) + " |")
    o.append(f"{T} 寫入 | {codes([w for w in W if t0 <= w['mono'] < t1])} |")
    for n in OFFICIAL:
        o.append(f"{T} 官方算式 `{n}` | {describe(Q, n, t0, t0, t1)} |")
    o.append(f"{T} `DiskRunsOutOfSpace` 的比值（`> 0.8` 左邊） | {describe(Q, DROS, t0, t0, t1)} |")
    L += o + [""]

    # ---------- F2 ----------
    T = "| F2 |"
    steps = [r for r in R if r.get("mark") == "f2-step"]
    o = ["## F2 每 90 秒多寫 1MiB，直到唯讀；唯讀後 90 秒", "", "從 F2 開始（第一次寫 1MiB 之前）起算，另註明從切唯讀起算的秒數。", "",
         "| F2 | 項目 | 結果 |", "|---|---|---|"]
    o.append(f"{T} 寫了幾次 1MiB | {len(steps)} 次" + ("；到 15 分鐘上限還沒唯讀" if cap else "") + " |")
    if steps:
        o.append(f"{T} 第一次寫完後 vm 的 `vm_free_disk_space_bytes` | {fmt(steps[0]['vm']['vm_free_disk_space_bytes'])} bytes；最後一次寫完後 {fmt(steps[-1]['vm']['vm_free_disk_space_bytes'])} bytes |")
    if ro:
        hit = first([x for x in F if x["mono"] >= f2], lambda x: x["ro"] == 1)
        o.append(f"{T} `vm_storage_is_read_only` 變 1 | F2 開始後{sec(tro - f2)}（每 1 秒讀一次的第一筆 1；第 {ro['step']} 次寫完之後） |")
        o.append(f"{T} 切唯讀時 vm 的 `vm_free_disk_space_bytes` | {fmt(ro['vm']['vm_free_disk_space_bytes'])} bytes（門檻 {fmt(ro['vm']['vm_free_disk_space_limit_bytes'])}，"
                 f"比值 {ro['vm']['vm_free_disk_space_bytes'] / ro['vm']['vm_total_disk_space_bytes']:.4f}） |")
        prev0 = [x for x in F if x["mono"] < tro and x["ro"] == 0]
        if prev0:
            o.append(f"{T} 唯讀前最後一筆 0 時的可用空間 | {fmt(prev0[-1]['free'])} bytes（切唯讀前{sec(tro - prev0[-1]['mono'])}） |")
    else:
        o.append(f"{T} `vm_storage_is_read_only` 變 1 | 沒有發生 |")
    end2 = rm["mono_rm_start"]
    for n in NEW:
        p, fi, ps, fs = pf(S, n, f2, f2, end2)
        at = state(first([s for s in S if s["mono"] >= f2], lambda s: True), n)
        if at == "firing":
            o.append(f"{T} {n}（狀態在 F2 開始時：firing） | F2 開始前（F1）就已經 firing，F2 到刪檔前一直是 "
                     f"{'、'.join(sorted({state(s, n) or '沒有' for s in S if f2 <= s['mono'] < end2}))} |")
            continue
        txt = f"F2 開始後{sec(ps) if p else '沒有發生'}／{sec(fs) if fi else '沒有發生'}"
        if ro and fi:
            d = tro - fi["mono"]
            txt += f"；firing 比切唯讀{'早' if d > 0 else '晚'} {sec(abs(d))[2:]}"
        elif ro and not fi:
            txt += "；切唯讀前沒有 firing"
        if ro and p:
            d = tro - p["mono"]
            txt += f"；pending 比切唯讀{'早' if d > 0 else '晚'} {sec(abs(d))[2:]}"
        o.append(f"{T} {n} pending／firing（狀態在 F2 開始時：{state(first([s for s in S if s['mono'] >= f2], lambda s: True), n) or '沒有'}） | {txt} |")
    if ro:
        pa, fa, _, _ = pf(S, "MetaVMReadOnlySoon", f2, f2, end2)
        pb, fb, _, _ = pf(S, VAR, f2, f2, end2)
        if pa and pb:
            o.append(f"{T} MetaVMReadOnlySoon 與 {VAR} 比一比 | pending 差 {fmt(pa['mono'] - pb['mono'], 1)} 秒、"
                     + (f"firing 差 {fmt(fa['mono'] - fb['mono'], 1)} 秒" if fa and fb else "firing 有一條沒有發生") + "（正的表示 MetaVMReadOnlySoon 比較晚） |")
    for n in ("MetaVMReadOnlySoon", VAR):
        q1 = first([q for q in Q if q["mono"] >= f2], lambda q: q["q"][n]["n"])
        o.append(f"{T} 算式 `{n}` 第一次有結果（vm-obs） | " + (f"F2 開始後{sec(q1['mono'] - f2)}" if q1 else "沒有") + " |")
        o.append(f"{T} 算式 `{n}` | {describe(Q, n, f2, f2, end2)} |")
    o.append(f"{T} `predict_linear(vm_free_disk_space_bytes[6h], 4 * 3600)` | {describe(Q, PRED, f2, f2, end2)} |")
    qp = first([q for q in Q if q["mono"] >= f2], lambda q: q["q"][PRED]["n"] and q["q"][LIMIT]["n"] and q["q"][PRED]["values"][0] < q["q"][LIMIT]["values"][0])
    o.append(f"{T} `predict_linear(...)` 第一次低於 `vm_free_disk_space_limit_bytes`（vm-obs） | " + (f"F2 開始後{sec(qp['mono'] - f2)}，值 {gfmt(qp['q'][PRED]['values'][0])}" if qp else "沒有") + " |")
    o.append(f"{T} 比值 free ÷ total（vm-obs） | {describe(Q, RATIO, f2, f2, end2)} |")
    if ro:
        p, fi, ps, fs = pf(S, "MetaStorageReadOnly", tro, f2, end2)
        o.append(f"{T} MetaStorageReadOnly pending／firing（從切唯讀起算） | {sec(ps) if p else '沒有發生'}／{sec(fs) if fi else '沒有發生'} |")
        Sro = [s for s in S if tro <= s["mono"] < end2]
        for n in NEW:
            o.append(f"{T} 唯讀期間（約 {round(end2 - tro)} 秒，{len(Sro)} 筆取樣）{n} | {states_txt(Sro, n)} |")
        o.append(f"{T} 唯讀前的寫入（F2 開始到切唯讀） | {codes([w for w in W if f2 <= w['mono'] < tro])} |")
        wr = [w for w in W if tro <= w["mono"] < end2]
        o.append(f"{T} 唯讀後的寫入（切唯讀到刪檔） | {codes(wr)} |")
        bad = first([w for w in W if w["mono"] >= f2], lambda w: w["code"] not in OK)
        if bad:
            d = bad["mono"] - tro
            o.append(f"{T} 第一個非成功回應 | 每 1 秒讀到 `vm_storage_is_read_only` 1 的{'前' if d < 0 else '後'}{sec(abs(d))}（序號 {bad['seq']}），HTTP {bad['code']}：`{bad['body'][:180].strip()}` |")
        for n in OFFICIAL:
            o.append(f"{T} 官方算式 `{n}`（F2 開始到切唯讀） | {describe(Q, n, f2, f2, tro)} |")
            o.append(f"{T} 官方算式 `{n}`（唯讀期間，從切唯讀起算） | {describe(Q, n, tro, tro, end2)} |")
        o.append(f"{T} `DiskRunsOutOfSpace` 的比值（F2 開始到刪檔） | {describe(Q, DROS, f2, f2, end2)} |")
    else:
        o.append(f"{T} 寫入 | {codes([w for w in W if f2 <= w['mono'] < end2])} |")
        for n in OFFICIAL:
            o.append(f"{T} 官方算式 `{n}` | {describe(Q, n, f2, f2, end2)} |")
    L += o + [""]

    # ---------- F3 ----------
    T = "| F3 |"
    o = ["## F3 刪掉所有佔空間的檔，觀察 4 分鐘", "", "從 `rm` 結束起算。", "", "| F3 | 項目 | 結果 |", "|---|---|---|"]
    o.append(f"{T} 刪檔 | `rm` 結束後 filler 看到的可用空間 {fmt(rm['filler'][0])} bytes |")
    back = first([x for x in F if x["mono"] >= trm], lambda x: x["ro"] == 0)
    o.append(f"{T} `vm_storage_is_read_only` 回到 0 | 刪檔後{sec(back['mono'] - trm) if back else '沒有發生'}（每 1 秒讀一次的第一筆 0） |")
    ok1 = first([w for w in W if w["mono"] >= rm["mono_rm_start"]], lambda w: w["code"] in OK)
    o.append(f"{T} 刪檔後第一筆成功的寫入 | 刪檔後{sec(ok1['mono'] - trm) if ok1 else '沒有'} |")
    o.append(f"{T} 刪檔後的寫入 | {codes([w for w in W if w['mono'] >= rm['mono_rm_start']])} |")
    S3 = [s for s in S if s["mono"] >= trm]
    resolved = {}
    for n in RULES:
        before = [s for s in S if s["mono"] < rm["mono_rm_start"]]
        was = state(before[-1], n) if before else None
        r0 = first(S3, lambda s: state(s, n) is None)
        resolved[n] = r0
        again = first([s for s in S3 if r0 and s["mono"] > r0["mono"]], lambda s: state(s, n) in ("pending", "firing"))
        o.append(f"{T} {n} 解除（刪檔前最後一筆：{was or '沒有'}） | 刪檔後{sec(r0['mono'] - trm) if r0 else '沒有解除'}"
                 f"（看了約 {round(S3[-1]['mono'] - trm)} 秒）；解除後再出現：{('刪檔後' + sec(again['mono'] - trm) + ' ' + state(again, n)) if again else '沒有'} |")
    o.append(f"{T} 算式 `MetaVMReadOnlySoon` | {describe(Q, 'MetaVMReadOnlySoon', trm, trm, ex['mono'])} |")
    o.append(f"{T} `predict_linear(vm_free_disk_space_bytes[6h], 4 * 3600)` | {describe(Q, PRED, trm, trm, ex['mono'])} |")
    o.append(f"{T} 比值 free ÷ total（vm-obs） | {describe(Q, RATIO, trm, trm, ex['mono'])} |")
    for n in OFFICIAL:
        o.append(f"{T} 官方算式 `{n}` | {describe(Q, n, trm, trm, ex['mono'])} |")
    have = set(ex["values"] or [])
    acc = [w for w in W if w["code"] in OK]
    rej = [w for w in W if w["code"] not in OK]
    lost = [w for w in acc if w["seq"] not in have]
    o.append(f"{T} 整輪收到成功回應但 export 裡沒有 | **{len(lost)} 筆**（成功 {len(acc)} 筆；export {len(have)} 個值，HTTP {ex['code']}；寫入停止後 10 秒才 export） |")
    o.append(f"{T} 沒有成功的寫入在 export 裡 | {sum(1 for w in rej if w['seq'] in have)} 筆（沒有成功 {len(rej)} 筆） |")
    lg = ex["logs"]
    o.append(f"{T} vm log 各等級行數（整輪） | " + "、".join(f"{k}：{v} 行" for k, v in sorted(lg["counts"].items())) + " |")
    o.append(f"{T} vm log 唯讀期間拒絕寫入的 warn（`…the storage is in read-only mode…`） | {lg['readonly_rejects']} 行 |")
    for l in lg["readonly_reject_first"][:1]:
        o.append(f"{T} 那種 warn 的第一行（截短） | `{l.split(chr(9), 1)[-1][:240]}` |")
    for l in lg["switch_lines"]:
        o.append(f"{T} vm log 的切換行（截短） | `{l.split(chr(9), 1)[-1][:240]}` |")
    if not lg["switch_lines"]:
        o.append(f"{T} vm log 的切換行 | 沒有 |")
    o.append(f"{T} vm log 其他非 info 的行 | {len(lg['other_not_info'])} 行 |")
    L += o + [""]

    # ---------- 小結 ----------
    pre_ro = tro if tro else end2
    o = ["## 官方三條（F1、F2 唯讀之前）", "", "| 官方 | 算式 | T0 到切唯讀之間有結果的次數 |", "|---|---|---|"]
    for n in OFFICIAL:
        qs = [q for q in Q if t0 <= q["mono"] < pre_ro]
        o.append(f"| 官方 | `{n}` | {sum(1 for q in qs if q['q'][n]['n'])} 次／{len(qs)} 次 |")
    dv = vals(Q, DROS, t0, pre_ro)
    o.append(f"| 官方 | `DiskRunsOutOfSpace` 的比值 | {gfmt(min(dv)) if dv else '—'}～{gfmt(max(dv)) if dv else '—'}（門檻 0.8） |")
    L += o + [""]

    # ---------- 逐筆變化 ----------
    out, prev = [], None
    for r in R:
        if r.get("kind") == "w" or r.get("kind") == "fast" or r.get("kind") == "q":
            continue
        if "mark" in r:
            if r["mark"] not in ("f2-step",):
                out.append(f"+{round(r['mono'] - t0):>5}s  == {r['mark']}")
            continue
        vm = r.get("vm") or {}
        al = "n/a" if r.get("alerts") is None else ",".join(f"{x['name']}={x['state']}" for x in r["alerts"]) or "空"
        line = f"ro={fmt(vm.get('vm_storage_is_read_only'))} | {al}"
        if line != prev:
            out.append(f"+{round(r['mono'] - t0):>5}s  free={fmt(vm.get('vm_free_disk_space_bytes'))} {line}")
            prev = line
    L += ["## 逐筆變化", "", "只列和前一筆不同的 5 秒取樣（可用空間的數字變動不算）：`vm_storage_is_read_only`、vmalert-obs 的 alert；秒數是從 T0 起的 mono（負的是 T0 之前）。", "", "```"] + out + ["```", ""]
    print("\n".join(L))


if __name__ == "__main__":
    main()
