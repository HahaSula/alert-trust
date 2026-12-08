"""把 results/crash-visible.jsonl 與 results/crash-crash.jsonl 整理成人讀的結果檔（Markdown），寫到 stdout。

C1 的秒數是「收到寫入的成功回應」到「第一次查到那個值」，輪詢間隔 0.2 秒（d 組 1 秒）。
C2／C3 的「不見了」是收到成功回應（HTTP 204）、但重啟後 export 裡沒有的那幾筆。
alert 的秒數來自每 5 秒一筆的取樣，是第一筆符合條件的取樣，誤差約 ±5 秒；牆上時間。

時鐘：這台 host 的牆上時鐘（run.py 用的 time.time()）大約每 30 秒跳一次，time.sleep() 不受影響。
run.py 的秒數都是 time.time() 相減，跨過一次跳動的短秒數會多出幾秒。所以短秒數改用
「次數 × 間隔」報：C1 用輪詢次數（第 n 次查到時中間睡了 n−1 次），C3 用不見的筆數 × 寫入間隔；
牆上秒數留在明細裡。跳動從原始資料找：每 5 秒一筆的取樣之間、每 0.5 秒一筆的寫入時間戳之間。
"""
import json, os, re, statistics, time

RES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
OK = (200, 204)
SAMPLE_EVERY = 5.0             # run.py 的 sampler：每 5 秒一筆（stop.wait，不受牆上時鐘跳動影響）
WRITE_EVERY = 0.5              # run.py 的 EVERY：C2／C3 每 0.5 秒寫一筆
WRITE_S = 40                   # run.py 的 WRITE_S：寫入 40 秒後才停機
POLL_EVERY = {"a": 0.2, "b": 0.2, "c": 0.2, "d": 1.0}   # run.py 的 c1() groups
# 相鄰兩筆寫入的時間戳差在這個範圍外就算一次跳動：名目 0.5 秒，HTTP 請求只要幾毫秒，
# 正常的差不會離 0.5 秒超過 0.2–0.3 秒；跳動是 −3.6 或 +3.8 秒以上
WRITE_GAP_OK = (0.3, 0.8)
CROSS = 1.0                    # 牆上秒數比換算值多這麼多以上，就算跨過時鐘跳動


def load(mode):
    with open(os.path.join(RES, f"crash-{mode}.jsonl")) as f:
        return [json.loads(l) for l in f if l.strip()]


def marks(recs, name):
    return [r for r in recs if r.get("mark") == name]


def mark(recs, name):
    return marks(recs, name)[0]


def samples(recs):
    return [r for r in recs if "mark" not in r]


def fmt(v, nd=1):
    if v is None:
        return "null"
    if isinstance(v, str):
        return v
    return str(int(v)) if float(v).is_integer() else str(round(v, nd))


def flagval(l):
    m = re.search(r'value="([^"]*)"', l or "")
    return m.group(1) if m else "null"


def ver(l):
    m = re.search(r'short_version="([^"]+)"', l or "")
    return m.group(1) if m else "null"


def state(r, name, job=None):
    if r["alerts"] is None:
        return "n/a"
    st = [a["state"] for a in r["alerts"] if a["name"] == name and (job is None or a["job"] == job)]
    return "firing" if "firing" in st else ("pending" if "pending" in st else None)


def stats(xs, f=None):
    f = f or (lambda v: fmt(v, 2))
    xs = [x for x in xs if x is not None]
    if not xs:
        return "—"
    return f"最小 {f(min(xs))}、中位數 {f(statistics.median(xs))}、最大 {f(max(xs))}"


def f1(v):
    return f"{v:.1f}"


def sample_jumps(recs):
    """每 5 秒一筆的取樣：相鄰兩筆的牆上間隔離 5 秒超過 1 秒，就是中間跳過時鐘；回傳 [(前一筆的 t, 多出的秒數)]。"""
    ts = [r["t"] for r in samples(recs)]
    return [(a, b - a - SAMPLE_EVERY) for a, b in zip(ts, ts[1:]) if abs(b - a - SAMPLE_EVERY) > 1]


def write_jumps(writes):
    """相鄰兩筆寫入的時間戳差不在 WRITE_GAP_OK 之間的：[(前一筆序號, 後一筆序號, 差)]。"""
    out = []
    for a, b in zip(writes, writes[1:]):
        d = (b["ts"] - a["ts"]) / 1000
        if not WRITE_GAP_OK[0] <= d <= WRITE_GAP_OK[1]:
            out.append((a["seq"], b["seq"], d))
    return out


def jtxt(js):
    return "、".join(f"序號 {a}→{b} {d:+.2f} 秒" for a, b, d in js)


def write_jump_kinds(writes):
    """把寫入時間戳的跳動分成「單純往前」與「先往回、緊接著往前」；數值扣掉名目的 0.5 秒。"""
    js = write_jumps(writes)
    fwd, pair, i = [], [], 0
    while i < len(js):
        a, b, d = js[i]
        if d < 0 and i + 1 < len(js) and js[i + 1][0] == b and js[i + 1][2] > 0:
            pair.append((d - WRITE_EVERY, js[i + 1][2] - WRITE_EVERY))
            i += 2
        else:
            fwd.append(d - WRITE_EVERY)
            i += 1
    return fwd, pair


def rng(xs, nd=2):
    xs = sorted(xs)
    return f"{xs[0]:+.{nd}f}" if round(xs[0], nd) == round(xs[-1], nd) else f"{xs[0]:+.{nd}f}～{xs[-1]:+.{nd}f}"


def clock_note(v, c):
    o = ["## 時鐘", "",
         "這台 host 的牆上時鐘（`run.py` 用的 `time.time()`、取樣與寫入的時間戳）會跳；`time.sleep()` 與元件內部的計時器不受影響。下面從原始取樣算：", ""]
    per = []
    for name, recs in (("visible", v), ("crash", c)):
        sj = sample_jumps(recs)
        S = samples(recs)
        span = S[-1]["t"] - S[0]["t"]
        gaps = [b[0] - a[0] for a, b in zip(sj, sj[1:])]
        per.append(sj)
        o.append(f"- 輪 {name}：{len(S)} 筆取樣（名目每 {fmt(SAMPLE_EVERY)} 秒一筆、牆上共約 {round(span)} 秒）裡，"
                 f"有 {len(sj)} 個間隔多出 {rng([x for _, x in sj], 1)} 秒"
                 + (f"；相鄰兩次相隔約 {fmt(statistics.median(gaps), 1)} 秒牆上時間（中位數）" if gaps else "") + "。")
    fwd, pair = [], []
    for k in ("c2", "c3"):
        for r in marks(c, f"{k}-result"):
            a, b = write_jump_kinds(r["writes"])
            fwd += a
            pair += b
    o.append(f"- 輪 crash 的 C2／C3 寫入（每 {fmt(WRITE_EVERY)} 秒一筆，7 回）的時間戳：單純往前跳 {len(fwd)} 次，每次約 {rng(fwd)} 秒；"
             f"先往回、緊接著往前 {len(pair)} 次，往回約 {rng([p[0] for p in pair])} 秒、往前約 {rng([p[1] for p in pair])} 秒，"
             f"淨 {rng([p[0] + p[1] for p in pair])} 秒（都已扣掉名目的 {fmt(WRITE_EVERY)} 秒）。")
    allj = [x for sj in per for _, x in sj]
    net = statistics.median(allj)
    wall_gap = statistics.median([b[0] - a[0] for sj in per for a, b in zip(sj, sj[1:])])
    o += ["",
          f"也就是大約每 {round(wall_gap - net)} 秒（牆上約 {fmt(wall_gap, 1)} 秒）淨往前跳約 {fmt(net, 1)} 秒。因此：",
          "",
          "- 短秒數用「次數 × 間隔」報：C1 用輪詢次數換算（第 n 次查到時中間睡了 n−1 次），C3 用不見的筆數 × 寫入間隔。牆上秒數放在旁邊或明細裡，"
          f"牆上秒數比換算值多 {fmt(CROSS)} 秒以上的標成「跨過時鐘跳動」。",
          "- C1 (d)（預設的 instant 查詢）保留牆上時間：它等的是 VM 的現在時間減去 `-search.latencyOffset` 30s 超過樣本的時間戳，兩邊都是牆上時鐘，跳動也算在等待裡。",
          f"- 長秒數（C4 的 alert 秒數、到下一次啟動的秒數）與「每輪時間」都是牆上時間，每 {round(wall_gap - net)} 秒左右多算約 {fmt(net, 1)} 秒"
          f"（約 {round(net / wall_gap * 100)}%），沒有改算，只代表量級。",
          ""]
    return o, net


def c0(recs, mode):
    st, info = mark(recs, "c0-start"), mark(recs, "c0-info")
    T = f"| C0 | 輪 {mode} |"
    o = [f"| C0 | 輪 {mode} | 項目 | 結果 |", "|---|---|---|---|"]
    o += [f"{T} 版本 {k} | {ver(v)} |" for k, v in info["versions"].items()]
    for f in ("inmemoryDataFlushInterval", "search.latencyOffset", "retentionPeriod"):
        l = info["flags"].get(f)
        o.append(f"{T} 旗標 `-{f}` | {flagval(l) if l else '沒有這個 flag'}{'（有設定）' if l and 'is_set=\"true\"' in l else '（預設）' if l else ''} |")
    o.append(f"{T} 第一次啟動的 `vm_app_prev_shutdown_unclean` | {fmt(st['unclean'])} |")
    for k, lab in (("date_header_minus_host", "HTTP `Date` 標頭 − host 時間（秒精度）"),
                   ("time_lo1ms_minus_host", "`time()`（`latency_offset=1ms`）− host 時間"),
                   ("time_default_minus_host", "`time()`（預設）− host 時間")):
        o.append(f"{T} {lab} | 開始時 {fmt(st['clock'][k], 2)} 秒；暖機結束時 {fmt(info['clock'][k], 2)} 秒 |")
    g = info["groups"]
    notok = [f"{x['name']}（{x['health']}）" for gg in g for x in gg["not_ok"]]
    o.append(f"{T} vmalert-obs 載入 {len(g)} 個 group、{sum(x['rules'] for x in g)} 條 rule"
             f"（{'、'.join(f'{x['name']} {x['rules']} 條' for x in g)}） | health 不是 ok 的 rule：{len(notok)} 條{'：' + '、'.join(notok) if notok else ''} |")
    w = [r for r in samples(recs) if st["t"] <= r["t"] <= info["t"]]
    ever = sorted({f"{a['name']}{{job=\"{a['job']}\"}}={a['state']}" if a["job"] else f"{a['name']}={a['state']}"
                   for r in w for a in (r["alerts"] or [])})
    o.append(f"{T} 暖機 90 秒內曾經 pending／firing 的 alert | {'、'.join(ever) or '沒有'}（{len(w)} 筆取樣） |")
    return o + [""]


C1_NAMES = {"a": "(a) 已存在的 series，export 每 0.2 秒", "b": "(b) 每回一條全新的 series，export 每 0.2 秒",
            "c": "(c) 已存在的 series，instant 查詢 `latency_offset=1ms`，每 0.2 秒",
            "d": "(d) 已存在的 series，預設的 instant 查詢，每 1 秒，最多 90 秒"}


def conv(r, g):
    """按輪詢次數換算：第 polls 次查到時，中間睡了 polls−1 次。"""
    return None if r["seen_after"] is None or r.get("polls") is None else (r["polls"] - 1) * POLL_EVERY[g]


def crossed(r, g):
    c = conv(r, g)
    return c is not None and r["seen_after"] - c >= CROSS


def c1(recs, net):
    seed = mark(recs, "c1-seed")
    st = ("無法換算：原始資料沒有記這一筆的輪詢次數" if seed.get("polls") is None
          else f"輪詢 {seed['polls']} 次，換算 {f1((seed['polls'] - 1) * 0.2)} 秒")
    o = ["| C1 | 項目 | 結果 |", "|---|---|---|",
         f"| C1 | 先寫一筆讓 `crash_vis{{s=\"a\"}}` 存在 | HTTP {seed['code']}；export 約 {fmt(seed['seen_after'], 2)} 秒後查到（牆上時間；{st}） |"]
    detail = []
    for g in "abcd":
        rs = marks(recs, f"c1{g}-round")
        secs = [r["seen_after"] for r in rs]
        cv = [conv(r, g) for r in rs]
        cx = [r for r in rs if crossed(r, g)]
        miss = sum(1 for s in secs if s is None)
        codes = sorted({r["code"] for r in rs}, key=str)
        tail = f"超過上限（{fmt(rs[0]['limit'])} 秒）還沒看到：{miss} 回；寫入 HTTP {','.join(map(str, codes))} |"
        pol = [r["polls"] for r in rs if r["seen_after"] is not None]
        if g == "d":
            ns = sorted({round((r["seen_after"] - conv(r, g)) / net) for r in cx})
            o.append(f"| C1 | {C1_NAMES[g]}，{len(rs)} 回 | 牆上時間：{stats(secs)} 秒（輪詢 {min(pol)}–{max(pol)} 次、每 {fmt(POLL_EVERY[g])} 秒，"
                     f"按次數換算 {stats(cv, f1)} 秒；{len(cx)} 回期間各跨過 {'／'.join(map(str, ns)) or 0} 次時鐘跳動）；{tail}")
        else:
            o.append(f"| C1 | {C1_NAMES[g]}，{len(rs)} 回 | 按輪詢次數換算：{stats(cv, f1)} 秒；"
                     f"牆上時間：{stats(secs)} 秒；跨過時鐘跳動：{len(cx)} 回；{tail}")
        for r, c in zip(rs, cv):
            if r["seen_after"] is None:
                detail.append(f"| C1 | ({g}) 第 {r['round']} 回 | 輪詢 {r['polls']} 次，到上限還沒看到 |")
                continue
            x = r["seen_after"] - c
            mk = f"；跨過時鐘跳動（牆上多 {fmt(x, 2)} 秒）" if x >= CROSS else ""
            detail.append(f"| C1 | ({g}) 第 {r['round']} 回 | 輪詢 {r['polls']} 次，換算 {f1(c)} 秒；牆上 {fmt(r['seen_after'], 2)} 秒{mk} |")
    o += ["", "逐回明細（換算＝(輪詢次數 − 1) × 輪詢間隔）：", "", "| C1 | 回 | 結果 |", "|---|---|---|"] + detail
    return o + [""]


def round_info(recs, kind, label):
    r = next(x for x in marks(recs, f"{kind}-restarted") if x["round"] == label)
    res = next(x for x in marks(recs, f"{kind}-result") if x["round"] == label)
    writes = res["writes"]
    acked = [w for w in writes if w["code"] in OK]
    kept = {int(v) for t, v in (res["kept"] or [])}
    kept_ts = {int(v): t for t, v in (res["kept"] or [])}
    lost = [w for w in acked if w["seq"] not in kept]
    last_ack = acked[-1] if acked else None
    last_kept = max(kept) if kept else None
    gaps = [w["seq"] for w in lost if last_kept is not None and w["seq"] < last_kept]
    other = {}
    for w in writes:
        if w["code"] not in OK:
            other[str(w["code"])] = other.get(str(w["code"]), 0) + 1
    return {"r": r, "res": res, "writes": writes, "acked": acked, "lost": lost, "last_ack": last_ack,
            "last_kept": last_kept, "last_kept_t": kept_ts[last_kept] / 1000 if last_kept else None,
            "gaps": gaps, "other": other, "kept_n": len(kept)}


def near_stop_jumps(writes, r):
    """stop／kill 指令（t_issue 到 t_done）前後 1 秒內，寫入時間戳的跳動。"""
    lo, hi = (r["t_issue"] - 1) * 1000, (r["t_done"] + 1) * 1000
    by = {w["seq"]: w for w in writes}
    return [(a, b, d) for a, b, d in write_jumps(writes) if by[b]["ts"] >= lo and by[a]["ts"] <= hi]


def expected_writes(extra):
    """run.py 的 writer 每 0.5 秒寫一筆（time.sleep）：t=0, 0.5, … 到停機前，加上停機後連不上的那一筆。"""
    return int((WRITE_S + extra) // WRITE_EVERY) + 1 + 1


def c2(recs):
    o = ["| C2 | 回 | 項目 | 結果 |", "|---|---|---|---|"]
    for r in marks(recs, "c2-restarted"):
        x = round_info(recs, "c2", r["round"])
        T = f"| C2 | {r['round']} |"
        nj = near_stop_jumps(x["writes"], r)
        o += [f"{T} 容器結束 | `docker inspect` 的 ExitCode {r['state'].get('ExitCode')}、OOMKilled {r['state'].get('OOMKilled')}；"
              f"`docker compose stop vm` 花了約 {fmt(r['stop_cmd_s'], 2)} 秒"
              + (f"（這段期間前後 1 秒內寫入時間戳有跳動：{jtxt(nj)}）" if nj else "") + " |",
              f"{T} 啟動 | `docker compose start vm` 約 {fmt(r['start_cmd_s'], 2)} 秒，指令回傳後約 {fmt(r['up_after_start_cmd_s'], 2)} 秒 `/health` 回 200"
              f"（從下指令算約 {fmt(r['up_after_start_issue_s'], 2)} 秒）；從下 stop 指令到 `/health` 回 200 約 {fmt(r['t_up'] - r['t_issue'], 2)} 秒 |",
              f"{T} 啟動後 `vm_app_prev_shutdown_unclean` | {fmt(r['unclean'])} |",
              f"{T} 寫入 | 共 {len(x['writes'])} 個請求：成功 {len(x['acked'])} 個；其他 "
              + ("、".join(f"{k}：{v} 個" for k, v in x["other"].items()) or "0 個") + " |",
              f"{T} 收到成功回應但 export 裡沒有 | {len(x['lost'])} 筆（export 留下 {x['kept_n']} 筆） |"]
    return o + [""]


def c3(recs):
    o = ["| C3 | 回 | 項目 | 結果 |", "|---|---|---|---|"]
    lost_n, lost_s, wall_s, up_s, nw, crossed_r = [], [], [], [], [], []
    for r in marks(recs, "c3-restarted"):
        x = round_info(recs, "c3", r["round"])
        T = f"| C3 | {r['round']} |"
        tk = r["t_issue"]
        la, lk = x["last_ack"], x["last_kept"]
        sec_lost = None if x["last_kept_t"] is None else tk - x["last_kept_t"]
        n_lost = len(x["lost"])
        lost_n.append(n_lost)
        lost_s.append(n_lost * WRITE_EVERY)
        wall_s.append(sec_lost)
        up_s.append(r["up_after_start_cmd_s"])
        nw.append(len(x["writes"]))
        # 留下的最後一筆到最後一個請求之間（不見的那一段，含 kill 的那一刻）的寫入時間戳跳動
        tailw = [w for w in x["writes"] if lk is None or w["seq"] >= lk]
        tj = write_jumps(tailw)
        if tj:
            crossed_r.append(r["round"])
        nj = near_stop_jumps(x["writes"], r)
        o += [f"{T} kill | 寫入 40 秒後再等 {fmt(r['extra_wait'], 2)} 秒；ExitCode {r['state'].get('ExitCode')}、OOMKilled {r['state'].get('OOMKilled')}"
              + (f"（kill 前後 1 秒內寫入時間戳有跳動：{jtxt(nj)}）" if nj else "") + " |",
              f"{T} 啟動 | `docker compose start vm` 回傳後約 {fmt(r['up_after_start_cmd_s'], 2)} 秒 `/health` 回 200（從下指令算約 {fmt(r['up_after_start_issue_s'], 2)} 秒）；從下 kill 指令到 `/health` 回 200 約 {fmt(r['t_up'] - r['t_issue'], 2)} 秒 |",
              f"{T} 啟動後 `vm_app_prev_shutdown_unclean` | {fmt(r['unclean'])} |",
              f"{T} 寫入 | 共 {len(x['writes'])} 個請求：成功 {len(x['acked'])} 個；其他 "
              + ("、".join(f"{k}：{v} 個" for k, v in x["other"].items()) or "0 個") + " |",
              f"{T} 收到成功回應的最後一筆 | 序號 {la['seq'] if la else '—'}，時間戳在 kill 前約 {fmt(tk - la['ts'] / 1000, 2) if la else '—'} 秒 |",
              f"{T} export 留下的最後一筆 | 序號 {lk if lk else '—'}，時間戳在 kill 前約 {fmt(sec_lost, 2)} 秒 |",
              f"{T} 收到成功回應但不見了 | **{n_lost} 筆，每 {fmt(WRITE_EVERY)} 秒一筆，換算 {f1(n_lost * WRITE_EVERY)} 秒**；"
              f"留下的最後一筆之前有缺的：{len(x['gaps'])} 筆 |",
              f"{T} 牆上時間換算（kill 的時間 − 留下的最後一筆的時間戳） | 約 {fmt(sec_lost, 1)} 秒；留下的最後一筆之後相鄰兩筆時間戳差不在 "
              f"{WRITE_GAP_OK[0]}–{WRITE_GAP_OK[1]} 秒的："
              + (f"{len(tj)} 次（{jtxt(tj)}），跨過時鐘跳動" if tj else "0 次") + " |",
              f"{T} 寫入間隔的佐證 | 共 {len(x['writes'])} 個請求；照每 {fmt(WRITE_EVERY)} 秒一筆、寫 {fmt(WRITE_S + r['extra_wait'], 2)} 秒算，"
              f"應該是 {expected_writes(r['extra_wait'])} 個（kill 前 {expected_writes(r['extra_wait']) - 1} 個，加上 kill 後連不上的 1 個） |"]
    o.append(f"| C3 | 5 回 | 收到成功回應但不見了的筆數 | {stats(lost_n)}（每回：{'、'.join(map(str, lost_n))}） |")
    o.append(f"| C3 | 5 回 | 換算的秒數（筆數 × {fmt(WRITE_EVERY)} 秒） | {stats(lost_s, f1)}（每回：{'、'.join(f1(s) for s in lost_s)}） |")
    o.append(f"| C3 | 5 回 | 牆上時間換算的秒數（參考） | {stats(wall_s)}（每回：{'、'.join(fmt(s, 1) for s in wall_s)}）；"
             f"跨過時鐘跳動的：{'、'.join(crossed_r) or '沒有'} |")
    o.append(f"| C3 | 5 回 | 每回的寫入請求數 | {'、'.join(map(str, nw))}（寫入 40 秒＋再等 0–2 秒，每 {fmt(WRITE_EVERY)} 秒一筆） |")
    o.append(f"| C3 | 5 回 | 啟動到 `/health` 回 200 的秒數 | {stats(up_s)} |")
    return o + [""]


def c4(recs):
    S = samples(recs)
    starts = [(r["round"], r["t_up"], k) for k in ("c2", "c3") for r in marks(recs, f"{k}-restarted")]
    starts.sort(key=lambda x: x[1])
    end_t = mark(recs, "end")["t"]
    o = ["| C4 | 項目 | 結果 |", "|---|---|---|"]
    for i, (lab, t, k) in enumerate(starts):
        nxt = starts[i + 1][1] if i + 1 < len(starts) else end_t
        at = [r for r in S if t - 5 <= r["t"] < t]
        before = state(at[-1], "MetaVMUncleanShutdown") if at else None
        f = next((r["t"] - t for r in S if t <= r["t"] < nxt and state(r, "MetaVMUncleanShutdown") == "firing"), None)
        kind = "kill -9" if k == "c3" else "正常關閉"
        prev_t = starts[i - 1][1] if i else t
        cont = before == "firing" and all(state(r, "MetaVMUncleanShutdown") == "firing" for r in S if prev_t + 60 <= r["t"] < t + 30)
        if f is None:
            txt = f"到下一次啟動（約 {round(nxt - t)} 秒）都沒有 firing"
        elif cont:
            txt = f"上一次啟動後已經 firing，這次停機與啟動前後（到啟動後 30 秒）每一筆取樣都是 firing（沒有中斷）；啟動後第一筆約 {round(f)} 秒"
        else:
            txt = f"啟動後約 {round(f)} 秒第一次是 firing"
        o.append(f"| C4 | MetaVMUncleanShutdown，第 {i + 1} 次啟動（{lab}，{kind}） | 啟動前最後一筆取樣：{before or '沒有'}；{txt} |")
    lab, t, _ = starts[-1]
    fir = [r for r in S if r["t"] >= t and state(r, "MetaVMUncleanShutdown") == "firing"]
    gone = next((r["t"] - t for r in S if fir and r["t"] > fir[-1]["t"] and state(r, "MetaVMUncleanShutdown") is None), None)
    o.append(f"| C4 | MetaVMUncleanShutdown 最後一次啟動後消失 | " +
             (f"約 {round(gone)} 秒" if gone is not None else f"沒有消失（觀察約 {round(end_t - t)} 秒）" if fir else "沒有 firing 過") + " |")
    tmr = next((r for r in S if state(r, "MetaVMTooManyRestarts") == "firing"), None)
    if tmr:
        prev = [(i, s) for i, s in enumerate(starts) if s[1] <= tmr["t"]]
        i, s = prev[-1] if prev else (None, None)
        txt = (f"第 {i + 1} 次啟動（{s[0]}）後約 {round(tmr['t'] - s[1])} 秒第一次 firing" if s else "第一次啟動之前就 firing")
        tmp = next((r for r in S if state(r, "MetaVMTooManyRestarts") in ("pending", "firing")), None)
    else:
        txt = "沒有 firing"
    last = S[-1]
    o.append(f"| C4 | MetaVMTooManyRestarts | {txt}；觀察結束時：{state(last, 'MetaVMTooManyRestarts') or '沒有'} |")
    td = sorted({state(r, "MetaTargetDown") for r in S if state(r, "MetaTargetDown") in ("pending", "firing")})
    tdn = sum(1 for r in S if state(r, "MetaTargetDown") in ("pending", "firing"))
    o.append(f"| C4 | MetaTargetDown 整輪 | {('、'.join(td) + f'，{tdn} 筆取樣') if td else '沒有 pending／firing'}（整輪 {len(S)} 筆取樣） |")
    zero = sum(1 for r in S if r["obs_up"] == 0)
    o.append(f"| C4 | vm-obs 的 `up{{job=\"victoriametrics\"}}` 是 0 的取樣 | {zero} 筆（整輪 {len(S)} 筆） |")
    ex = mark(recs, "c4-obs-export")
    for q in ("vm_app_prev_shutdown_unclean", "vm_app_start_timestamp"):
        sm = ex[q]["samples"]
        ch = sum(1 for a, b in zip(sm, sm[1:]) if a[1] != b[1])
        vals = []
        for _, v in sm:
            if not vals or vals[-1] != v:
                vals.append(v)
        vt = "→".join(fmt(v) for v in vals) if q.endswith("unclean") else f"{len(vals)} 個不同的值"
        o.append(f"| C4 | vm-obs 裡 `{q}` | {len(sm)} 筆樣本，值變化 {ch} 次（{vt}） |")
    return o + [""]


def changes(recs):
    out, prev = [], None
    t0 = recs[0]["t"]
    for r in recs:
        if "mark" in r:
            if r["mark"].endswith(("-begin", "-restarted")) or r["mark"] in ("c0-warmup", "c4-observe", "end"):
                out.append(f"+{round(r['t'] - t0):>5}s  == {r['mark']} {r.get('round', '')}")
            continue
        a = "n/a" if r["alerts"] is None else ",".join(
            f"{x['name']}{{{x['job']}}}={x['state']}" if x["job"] else f"{x['name']}={x['state']}" for x in r["alerts"]) or "空"
        line = f"vm unclean={fmt(r['vm_unclean'])} | obs up={fmt(r['obs_up'])} | {a}"
        if line != prev:
            out.append(f"+{round(r['t'] - t0):>5}s  {line}")
            prev = line
    return out


def main():
    v, c = load("visible"), load("crash")
    day = time.strftime("%Y-%m-%d", time.localtime(v[0]["t"]))
    dur = lambda recs: round((mark(recs, "end")["t"] - recs[0]["t"]) / 60, 1)
    note, net = clock_note(v, c)
    L = [f"# exp-vm-crash 結果（{day}）", "",
         "`python3 run.py visible`、`python3 run.py crash` 各跑一次，再 `python3 summarize.py > results/run-YYYYMMDD.md`。原始取樣：`crash-visible.jsonl`、`crash-crash.jsonl`。",
         "寫入一律 `POST /api/v1/import/prometheus`（`Content-Type: text/plain`），時間戳用 host 的現在、值用序號。沒有呼叫 `/internal/force_flush`。"
         "alert 的秒數來自每 5 秒一筆的取樣，誤差約 ±5 秒；牆上時間。",
         f"每輪時間（從開始取樣到結束，牆上時間）：visible 約 {dur(v)} 分、crash 約 {dur(c)} 分（另加啟動與 down 的時間）。", ""] + note + [
         "## C0 起始狀態（暖機 90 秒）", ""] + c0(v, "visible") + c0(c, "crash")
    L += ["## C1 寫入到查得到要多久（輪 visible）", "",
          "秒數是「收到寫入的成功回應」到「第一次查到那個值」（export 要時間戳與值都對上；instant 查詢要值對上）。"
          "(a)(b)(c) 的主要數字按輪詢次數換算（(輪詢次數 − 1) × 0.2 秒），牆上時間放在後面；(d) 保留牆上時間（見上面「時鐘」）。", ""] + c1(v, net)
    L += ["## C2 正常關閉（`docker compose stop vm`），2 回（輪 crash）", "",
          "每回對 `crash_probe{round=\"g…\"}` 每 0.5 秒寫一筆，40 秒後 `docker compose stop vm`；寫入在第一次連不上時停止；`docker compose start vm`，等 `/health` 回 200，再等 10 秒用 export 讀回。", ""] + c2(c)
    L += ["## C3 kill -9（`docker kill -s KILL`），5 回（輪 crash）", "",
          "和 C2 一樣寫入（`crash_probe{round=\"k…\"}`），40 秒後再隨機等 0–2 秒 kill；kill 的時間是下 `docker kill` 的時間。每回之間隔 30 秒。"
          "主要數字是不見的筆數，秒數用筆數 × 0.5 秒換算；牆上時間換算的秒數留在明細，並標出不見的那一段有沒有跨過時鐘跳動。", ""] + c3(c)
    L += ["## C4 最後一次啟動後觀察 660 秒：vmalert-obs 上的 alert（輪 crash）", "",
          "「第 n 次啟動」依序是 C2 的 g1、g2 與 C3 的 k1–k5；秒數從那一次 `/health` 回 200 算起。", ""] + c4(c)
    L += ["## 逐筆變化（輪 crash）", "", "只列和前一筆不同的取樣：vm 的 `vm_app_prev_shutdown_unclean`、vm-obs 的 `up{job=\"victoriametrics\"}`、vmalert-obs 的 alert（大括號裡是 job）。", "", "```"] + changes(c) + ["```", ""]
    print("\n".join(L))


if __name__ == "__main__":
    main()
