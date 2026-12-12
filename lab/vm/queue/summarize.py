"""把 results/<輪>.jsonl 與 results/vmagent-<輪>.log 整理成人讀的結果檔（Markdown），寫到 stdout。

「不見」是收到成功回應（HTTP 204）、但 export 裡沒有的序號（用值比，不用時間）。
位置是「從 503 開始算的第幾筆」：gate 切到 503 之後的第一個寫入請求是第 1 筆，之前的是 0、−1…（H 回沒有 503，
從同一個時間點，也就是 ok 20 秒之後算）。不見的秒數一律寫成「筆數 × 0.5 秒」。
「幾秒後」都是 mono（time.monotonic()）相減；alert 來自每 5 秒一筆的取樣，誤差約 ±5 秒。
時鐘跳動：所有紀錄依 mono 排序，相鄰兩筆的（wall 差 − mono 差）絕對值超過 1 秒算一次。
"""
import json, os, re, statistics, sys, time

RES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
WRITE_EVERY = 0.5
OK = (200, 204)


def load(name):
    p = os.path.join(RES, f"{name}.jsonl")
    if not os.path.exists(p):
        return None
    with open(p) as f:
        return [json.loads(l) for l in f if l.strip()]


def marks(R, name, sub=None):
    return [r for r in R if r.get("mark") == name and (sub is None or r.get("sub") == sub)]


def mark(R, name, sub=None):
    m = marks(R, name, sub)
    return m[0] if m else None


def samples(R):
    return [r for r in R if "mark" not in r and r.get("kind") != "w"]


def writes(R):
    return [r for r in R if r.get("kind") == "w"]


def fmt(v, nd=1):
    if v is None:
        return "null"
    if isinstance(v, str):
        return v
    v = float(v)
    return str(int(v)) if v.is_integer() else str(round(v, nd))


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


def dur(R):
    return (R[-1]["mono"] - R[0]["mono"]) / 60


def logmsg(line, n=220):
    """去掉 log 開頭的時間：'<time>\t<level>\t<location>\t<msg>' → '<level> <location>: <msg>'（截短）。"""
    p = line.split("\t")
    s = f"{p[1]} {p[2]}: {p[3]}" if len(p) >= 4 else line
    return (s[:n] + "…") if len(s) > n else s


def segs(xs):
    out = []
    for x in sorted(xs):
        if out and x == out[-1][1] + 1:
            out[-1][1] = x
        else:
            out.append([x, x])
    return out


def segtxt(ss):
    return "、".join(f"第 {a} 筆" if a == b else f"第 {a} 到 {b} 筆（{b - a + 1} 筆）" for a, b in ss) or "沒有"


def alert_state(s, name, job=None):
    if s.get("alerts") is None:
        return "n/a"
    st = [a["state"] for a in s["alerts"] if a["name"] == name and (job is None or a["job"] == job)]
    return "firing" if "firing" in st else ("pending" if "pending" in st else None)


def first_state(S, name, t0, t1, states=("pending", "firing")):
    for s in S:
        if t0 <= s["mono"] < t1 and alert_state(s, name) in states:
            return s
    return None


def states_seen(S, name, t0, t1):
    return sorted({alert_state(s, name) for s in S if t0 <= s["mono"] < t1} - {None, "n/a"})


def agent_of(r):
    return (r or {}).get("vmagent") or {}


def flagtxt(info, f):
    d = info["flags"].get(f)
    if d is None:
        return "沒有這個 flag"
    v = d["value"]
    if f == "remoteWrite.url":
        v = "（/metrics 顯示 secret）" if v == "secret" else v
    return f"{v if v != '' else '空字串'}（{'有設定' if d['is_set'] else '預設'}）"


def info_rows(R, T, info):
    o = [f"{T} 版本 {k} | {v} |" for k, v in info["versions"].items()]
    for f in ("remoteWrite.queues", "remoteWrite.flushInterval", "remoteWrite.maxDiskUsagePerURL", "remoteWrite.disableOnDiskQueue"):
        o.append(f"{T} `/metrics` 的 flag `-{f}` | {flagtxt(info, f)} |")
    o.append(f"{T} `vmagent_remotewrite_queues`（實際的 queue 數） | {fmt(info['remotewrite_queues_gauge'])} |")
    o.append(f"{T} `/flags` 列出的有設定的旗標 | {'；'.join('`' + x + '`' for x in info['flag_lines'])} |")
    g = info.get("rules") or []
    notok = [n for x in g for n in x["not_ok"]]
    o.append(f"{T} vmalert-obs 載入 {len(g)} 個 group、{sum(x['rules'] for x in g)} 條 rule"
             f"（{'、'.join(f'{x['name']} {x['rules']} 條' for x in g)}） | health 不是 ok 的 rule：{len(notok)} 條 |")
    return o


def header_rows(R, name):
    b, f = jumps(R)
    return [f"- 輪 {name}：約 {dur(R):.1f} 分（mono，從開始到結束）；跨到的時鐘跳動：往回 {len(b)} 次（{rng(b)} 秒）、往前 {len(f)} 次（{rng(f)} 秒）。"]


def queue_txt(q):
    if not q or "files" not in q:
        return f"讀不到（{(q or {}).get('error', '')[:80]}）"
    mi = q.get("metainfo")
    chunks = [(p.split("/")[-1], s) for p, s in q["files"] if re.fullmatch(r"[0-9A-F]{16}", p.split("/")[-1])]
    others = [p.split("/")[-1] for p, s in q["files"] if not re.fullmatch(r"[0-9A-F]{16}", p.split("/")[-1])]
    mtxt = ("沒有 metainfo.json" if mi is None else
            f"metainfo.json：ReaderOffset {mi.get('ReaderOffset')}、WriterOffset {mi.get('WriterOffset')}"
            f"（差 {mi.get('WriterOffset', 0) - mi.get('ReaderOffset', 0)} bytes）")
    return (f"{mtxt}；chunk 檔 {len(chunks)} 個（" + "、".join(f"{n} {s} bytes" for n, s in chunks) + "）"
            f"；其他檔：{'、'.join(others) or '沒有'}")


# ---------- 輪 kill ----------

def kill_sub(R, S, W, code, ex):
    beg, pre, stp, post, rs, lg, dr, se = (mark(R, n, code) for n in
                                           ("sub-begin", "pre-stop", "stopped", "post-stop", "restarted", "restart-log", "drained", "sub-end"))
    g503 = next((r for r in R if r.get("mark") in ("gate", "gate-stay-ok") and r["mono"] > beg["mono"]
                 and (r.get("mode") == "503" or r.get("mark") == "gate-stay-ok")), None)
    ws = [w for w in W if beg["mono"] <= w["mono"] < se["mono"]]
    first = next(w["seq"] for w in ws if w["mono"] >= g503["mono"])
    acked = [w for w in ws if w["code"] in OK]
    before_stop = [w for w in acked if w["mono"] < stp["mono_call"]]
    last_idx = before_stop[-1]["seq"] - first + 1
    vals = ex["values"] or []
    have = set(vals)
    lost = [w["seq"] for w in acked if w["seq"] not in have]
    idx = [s - first + 1 for s in lost]
    ss = segs(idx)
    kinds = []
    for a, b in ss:
        k = "結尾" if a <= last_idx + 1 and b >= last_idx else ("開頭" if a <= 2 else "中間")
        kinds.append(k)
    mine = [v for v in vals if ws[0]["seq"] <= v <= ws[-1]["seq"]]
    cnt = {}
    for v in mine:
        cnt[v] = cnt.get(v, 0) + 1
    dupv = sorted(v for v, n in cnt.items() if n > 1)
    dups = len(dupv)
    dtimes = {}
    for v in dupv:
        dtimes[cnt[v]] = dtimes.get(cnt[v], 0) + 1
    other = {}
    for w in ws:
        if w["code"] not in OK:
            other[str(w["code"])] = other.get(str(w["code"]), 0) + 1
    T = f"| kill | {code} |"
    how = "SIGTERM（`docker compose stop -t 30`）" if stp["how"] == "sigterm" else "kill -9（`docker compose kill -s SIGKILL`）"
    remote = "停止前 60 秒 gate 是 503" if beg["remote503"] else "gate 一直是 ok"
    am = agent_of(pre)
    warn = [l for l in lg["log"]["kept"] if "Previous shutdown was unclean" in l]
    pqw = [l for l in lg["log"]["kept"] if "persistentqueue" in l and ("\twarn\t" in l or "\terror\t" in l)]
    S_after = [s for s in S if s["mono"] >= rs["mono_ret"]]
    nxt = next((r["mono"] for r in R if r.get("mark") == "sub-begin" and r["mono"] > beg["mono"]), R[-1]["mono"])
    end_obs = next((r["mono_call"] for r in R if r.get("mark") == "stopped" and r["mono"] > rs["mono"]), R[-1]["mono"])
    al = []
    for name in ("UncleanShutdown", "MetaVMUncleanShutdown"):
        before = [s for s in S if s["mono"] < stp["mono_call"] and s["mono"] >= beg["mono"]]
        pre_st = alert_state(before[-1], name) if before else None
        f = first_state(S, name, rs["mono_ret"], end_obs)
        obs = end_obs - rs["mono_ret"]
        if f is None:
            al.append(f"{name}：沒有 pending／firing（看了約 {round(obs)} 秒，到下一次停止或輪結束）")
        else:
            fs = first_state(S, name, rs["mono_ret"], end_obs, ("firing",))
            al.append(f"{name}：停止前最後一筆取樣 {pre_st or '沒有'}；重啟後約 {round(f['mono'] - rs['mono_ret'])} 秒第一次是 {alert_state(f, name)}"
                      + (f"，約 {round(fs['mono'] - rs['mono_ret'])} 秒 firing" if fs and fs is not f else ""))
    o = [f"{T} 停法 | {how}；{remote}；指令約 {fmt(stp['cmd_s'], 2)} 秒；ExitCode {stp['state'].get('ExitCode')} |",
         f"{T} 停止前的記憶體與檔案 queue | `pending_inmemory_blocks` {fmt(am.get('vmagent_remotewrite_pending_inmemory_blocks'))}、"
         f"`vm_persistentqueue_bytes_pending` {fmt(am.get('vm_persistentqueue_bytes_pending'))}、"
         f"`pending_data_bytes` {fmt(am.get('vmagent_remotewrite_pending_data_bytes'))}；{queue_txt(pre['queue'])} |",
         f"{T} 停止後 5 秒的檔案 queue | {queue_txt(post['queue'])} |",
         f"{T} 寫入 | 這一回 {len(ws)} 個請求：成功 {len(acked)} 個；其他 " + ("、".join(f"{k}：{v} 個" for k, v in other.items()) or "0 個")
         + f"；停止前最後一個成功的是從 503 開始算第 {last_idx} 筆 |",
         f"{T} 收到成功回應但 export 裡沒有 | **{len(lost)} 筆，換算 {len(lost) * WRITE_EVERY:.1f} 秒（筆數 × 0.5 秒）** |",
         f"{T} 不見的位置（從 503 開始算） | {segtxt(ss)}" + (f"；依序是 {'、'.join(kinds)}" if kinds else "") + " |",
         f"{T} export 裡重複的序號 | {dups} 個" + (f"（{'、'.join(f'出現 {k} 次的 {n} 個' for k, n in sorted(dtimes.items()))}；位置（從 503 開始算）{segtxt(segs([v - first + 1 for v in dupv]))}）" if dups else "") + " |",
         f"{T} 重啟後 `vm_app_prev_shutdown_unclean` | {fmt(rs['unclean'])} |",
         f"{T} 重啟後 log 的 unclean 那一行 | {('`' + logmsg(warn[0]) + '`') if warn else '沒有'} |",
         f"{T} 重啟後 log 裡 persistentqueue 的 warn／error | {len(pqw)} 行" + (f"：`{logmsg(pqw[0], 260)}`" if pqw else "") + " |",
         f"{T} 重啟後 pending 回到 0 | 約 {fmt(dr['waited_s'])} 秒（再等 20 秒進下一回） |",
         f"{T} vmalert-obs | {'；'.join(al)} |"]
    seg_n = [b - a + 1 for a, b in ss]
    summary = {"code": code, "lost": len(lost), "segs": ss, "kinds": kinds, "seg_n": seg_n, "unclean": rs["unclean"],
               "blocks": am.get("vmagent_remotewrite_pending_inmemory_blocks"), "qbytes": am.get("vm_persistentqueue_bytes_pending"),
               "dups": dups}
    return o, summary


def round_kill(R):
    S, W = samples(R), writes(R)
    info = mark(R, "info")
    o = ["## 輪 kill：SIGTERM 與 kill -9", "",
         "同一組容器連做 7 回：S1、S2（SIGTERM，停止前 60 秒 gate 是 503）、K1–K3（kill -9，停止前 60 秒 gate 是 503）、"
         "H1、H2（kill -9，gate 一直是 ok）。每回：ok 20 秒 → 503（或 ok）60 秒 → 記檔案與記憶體 → 停 → 5 秒後記檔案 → "
         "`docker compose start vmagent`、gate=ok → 等 `vmagent_remotewrite_pending_data_bytes` 是 0 再 20 秒 → export 比對。", "",
         "| kill | 項目 | 結果 |", "|---|---|---|"] + info_rows(R, "| kill | 起始 |", info) + [""]
    sums = []
    o += ["| kill | 回 | 項目 | 結果 |", "|---|---|---|---|"]
    ex = mark(R, "export", "final")
    for code in ("S1", "S2", "K1", "K2", "K3", "H1", "H2"):
        if ex is None or mark(R, "sub-end", code) is None:
            o.append(f"| kill | {code} | 沒有做完 | 見逐筆紀錄的 precondition-failed／error |")
            continue
        rows, sm = kill_sub(R, S, W, code, ex)
        o += rows
        sums.append(sm)
    o += ["", "小結：", "", "| kill | 回 | 不見的筆數 | 位置（從 503 開始算） | 停止前 `pending_inmemory_blocks` | 停止前 `bytes_pending` | 重啟後 unclean | 重複 |",
          "|---|---|---|---|---|---|---|---|"]
    for s in sums:
        o.append(f"| kill | {s['code']} 小結 | {s['lost']} 筆（{s['lost'] * WRITE_EVERY:.1f} 秒） | "
                 + ("；".join(f"{k} {n} 筆" for k, n in zip(s["kinds"], s["seg_n"])) or "沒有")
                 + f" | {fmt(s['blocks'])} | {fmt(s['qbytes'])} | {fmt(s['unclean'])} | {s['dups']} |")
    q = info["remotewrite_queues_gauge"]
    heads = [(s["code"], s["seg_n"][s["kinds"].index("開頭")]) for s in sums if "開頭" in s["kinds"]]
    o += ["", f"- `vmagent_remotewrite_queues` 是 {fmt(q)}；開頭那一段不見的回：" +
          ("、".join(f"{c} {n} 筆" for c, n in heads) if heads else "沒有") + "。"]
    if ex:
        wsd = mark(R, "drained-final", "final")
        o.append(f"- export 在 7 回做完、停止寫入、pending 回到 0（約 {fmt(wsd['waited_s'])} 秒）再等 15 秒之後做一次，取回 {len(ex['values'] or [])} 個值。")
    return o + [""]


# ---------- 輪 wipe ----------

ACT = {"W0": "不動（對照）", "W1": "刪掉 `metainfo.json`", "W2": "chunk 檔截短成原來的一半",
       "W3": "reader offset 位置的 8 byte 改成 `0xFF`×8"}


def wipe_sub(R, S, W, code):
    beg, pre, stp, post, mu, rs, af, ex = (mark(R, n, code) for n in
                                           ("sub-begin", "pre-stop", "stopped", "post-stop", "mutated", "restarted", "after-60s", "export"))
    g503 = next(r for r in R if r.get("mark") == "gate" and r.get("mode") == "503" and r["mono"] > beg["mono"])
    ws = [w for w in W if beg["mono"] <= w["mono"] < ex["mono"]]
    have = set(ex["values"] or [])
    in503 = [w for w in ws if g503["mono"] <= w["mono"] < stp["mono_call"] and w["code"] in OK]
    lost503 = [w for w in in503 if w["seq"] not in have]
    acked = [w for w in ws if w["code"] in OK]
    lost = [w for w in acked if w["seq"] not in have]
    first = next(w["seq"] for w in ws if w["mono"] >= g503["mono"])
    T = f"| wipe | {code} |"
    res = mu["result"]
    o = [f"{T} 動什麼 | {ACT[code]} |",
         f"{T} 停止後（動檔案前）的檔案 queue | {queue_txt(post['queue'])} |"]
    if code == "W2":
        o.append(f"{T} 截短 | chunk {res['chunk']}（檔名代表的起點 offset {res['chunk_start']}）從 {res['size_before']} bytes 截成 {res['size_after']} bytes；"
                 f"writer offset 在這個 chunk 裡的位置 {res['writer_local']}、reader offset 的位置 {res['reader_local']} |")
    if code == "W3":
        o.append(f"{T} 改長度頭 | chunk {res['chunk']}（檔名代表的起點 offset {res['chunk_start']}）檔內位置 {res['pos']}（ReaderOffset − 起點）的 8 byte："
                 f"原本 `{res['before']}`（讀成 big-endian 是 {res['before_len']}）→ `{res['after']}` |")
    o.append(f"{T} 動檔案後、啟動前的檔案 queue | {queue_txt(mu['queue'])} |")
    o.append(f"{T} 503 那 60 秒裡收到成功回應的筆數 | {len(in503)} 筆 |")
    o.append(f"{T} 其中 export 裡沒有的筆數 | **{len(lost503)} 筆**（換算 {len(lost503) * WRITE_EVERY:.1f} 秒）；這一回所有成功的寫入裡不見的 {len(lost)} 筆，"
             f"位置（從 503 開始算）{segtxt(segs([w['seq'] - first + 1 for w in lost]))} |")
    lg = af["log"]
    o.append(f"{T} 啟動後 log | 新增 {lg['new_total']} 行，其中含 persistent、metainfo 或 queue 的 {len(lg['queue_lines'])} 行 |")
    for l in lg["queue_lines"]:
        if "flag.go" in l:
            continue
        o.append(f"{T} 啟動後 log 原句 | `{logmsg(l, 260)}` |")
    errs = [l for l in lg["kept"] if "\terror\t" in l]
    o.append(f"{T} 啟動後 log 裡 error 等級的行數 | {len(errs)} 行 |")
    win = [s for s in S if rs["mono_ret"] <= s["mono"] <= af["mono"]]
    for g in ("vm_persistentqueue_bytes_dropped_total", "vm_persistentqueue_blocks_dropped_total"):
        vs = [agent_of(s).get(g) for s in win if agent_of(s).get(g) is not None] + [agent_of(af).get(g)]
        vs = [v for v in vs if v is not None]
        o.append(f"{T} 啟動後約 60 秒內 `{g}` 的最大值 | {fmt(max(vs)) if vs else 'null'}（{len(win)} 筆取樣加上 60 秒時的一筆） |")
    o.append(f"{T} 啟動後 `vm_app_prev_shutdown_unclean` | {fmt(agent_of(rs).get('vm_app_prev_shutdown_unclean'))} |")
    lm = af.get("log_metrics") or {}
    pq = {re.search(r'location="([^"]*)"', l).group(1): v for l, v in lm.items() if "persistentqueue" in l}
    o.append(f"{T} 啟動後約 60 秒 `vm_log_messages_total`（level error／warn）裡 location 含 persistentqueue 的 | "
             + ("、".join(f"`{k}` {fmt(v)}" for k, v in sorted(pq.items())) or "沒有") + f"（level error／warn 的共 {len(lm)} 條） |")
    o.append(f"{T} 啟動後約 60 秒的 queue 目錄 | {queue_txt(af['queue'])} |")
    al = sorted({f"{a['name']}={a['state']}" for s in win for a in (s.get("alerts") or []) if a["job"] == "vmagent"})
    allal = sorted({f"{a['name']}={a['state']}" for s in win for a in (s.get("alerts") or [])})
    o.append(f"{T} vmalert-obs 上 job=\"vmagent\" 的 alert（啟動後約 {round(af['mono'] - rs['mono_ret'])} 秒，{len(win)} 筆取樣） | "
             f"{'、'.join(al) or '沒有 pending／firing'}；不分 job：{'、'.join(allal) or '沒有'} |")
    return o, {"code": code, "in503": len(in503), "lost503": len(lost503), "errs": len(errs)}


def round_wipe(R):
    S, W = samples(R), writes(R)
    o = ["## 輪 wipe：queue 的檔案不對時", "",
         "每個情境一組新的容器：ok 20 秒 → 503 60 秒 → `docker compose stop -t 30 vmagent` → 確認 `metainfo.json` 的 "
         "WriterOffset − ReaderOffset 大於 0 → 動檔案（`helper` 容器，被測 vmagent 停著）→ gate=ok、start（先切 ok 再啟動）→ 60 秒 → export 比對。"
         "vmalert-obs 的 alert 包含前面 503 那 60 秒的影響（重試、error log）。"
         "W1–W3 的檔案狀態是手動做出來的。", ""]
    info = mark(R, "info-W0")
    if info:
        o += ["| wipe | 項目 | 結果 |", "|---|---|---|"] + info_rows(R, "| wipe | W0 起始 |", info) + [""]
    o += ["| wipe | 情境 | 項目 | 結果 |", "|---|---|---|---|"]
    sums = []
    for code in ("W0", "W1", "W2", "W3"):
        if mark(R, "export", code) is None:
            o.append(f"| wipe | {code} | 沒有做完 | 見逐筆紀錄的 precondition-failed／error |")
            continue
        rows, sm = wipe_sub(R, S, W, code)
        o += rows
        sums.append(sm)
    o += ["", "| wipe | 情境 | 503 期間成功 | 其中不見 | 啟動後 error 行數 |", "|---|---|---|---|---|"]
    o += [f"| wipe | {s['code']} 小結 | {s['in503']} 筆 | {s['lost503']} 筆 | {s['errs']} 行 |" for s in sums]
    return o + [""]


# ---------- 輪 reject ----------

def delta(a, b, key, code=None):
    a, b = agent_of(a), agent_of(b)
    if code is not None:
        x, y = (a.get("requests_total") or {}).get(code, 0), (b.get("requests_total") or {}).get(code, 0)
    else:
        x, y = a.get(key), b.get(key)
    if x is None or y is None:
        return "null"
    return fmt(y - x)


def round_reject(R):
    S, W = samples(R), writes(R)
    info = mark(R, "info")
    ex = mark(R, "export", "R4")
    have = set(ex["values"] or [])
    o = ["## 輪 reject：遠端回 503、400、409", "",
         "一組容器依序：R0 ok 60 秒 → R1 503 90 秒 → ok → 30 秒 → R2 400 90 秒 → ok → 30 秒 → R3 409 90 秒 → ok → "
         "R4 觀察到 R1 開始後滿 480 秒 → 等 pending 是 0 → export 比對。", "",
         "| reject | 項目 | 結果 |", "|---|---|---|"] + info_rows(R, "| reject | R0 |", info)
    for sub in ("R0", "R4"):
        oc = mark(R, "official-check", sub)
        if not oc:
            continue
        ch = oc["check"]
        allp = [n for n, v in ch.items() if v["metrics"] and all(v["metrics"].values())]
        res = [n for n, v in ch.items() if v["result_n"]]
        o.append(f"| reject | {sub} 官方 `alerts-vmagent.yml` | {len(ch)} 條規則；用到的 metric 在 vm-obs 裡（job=\"vmagent\"）都有 series 的 {len(allp)} 條"
                 f"（{'、'.join(allp) or '沒有'}）；算式本身查得到結果的 {len(res)} 條（{'、'.join(res) or '沒有'}） |")
        miss = [f"{n}（{'、'.join(m for m, p in v['metrics'].items() if not p)}）" for n, v in ch.items() if not all(v["metrics"].values())]
        o.append(f"| reject | {sub} 官方規則裡缺 metric 的 | {'、'.join(miss) or '沒有'} |")
    o += ["", "| reject | 階段 | 項目 | 結果 |", "|---|---|---|---|"]
    r1b = mark(R, "sub-begin", "R1")
    for sub, mode in (("R1", "503"), ("R2", "400"), ("R3", "409")):
        b, e = mark(R, "sub-begin", sub), mark(R, "sub-end", sub)
        gm = next(r for r in R if r.get("mark") == "gate" and r.get("mode") == mode and r["mono"] > b["mono"])
        gok = next(r for r in R if r.get("mark") == "gate" and r.get("mode") == "ok" and r["mono"] > gm["mono"])
        ws = [w for w in W if gm["mono"] <= w["mono"] < gok["mono"]]
        acked = [w for w in ws if w["code"] in OK]
        lost = [w for w in acked if w["seq"] not in have]
        T = f"| reject | {sub}（{mode}） |"
        gb, ge = (b.get("gate") or {}).get("stats", {}), (e.get("gate") or {}).get("stats", {})
        gn = ge.get(mode, {}).get("requests", 0) - gb.get(mode, {}).get("requests", 0)
        enc = ge.get(mode, {}).get("by_encoding", {})
        lg = e["log"]
        o.append(f"{T} gate 收到的請求 | {mode} 模式 {gn} 個（依 Content-Encoding：{'、'.join(f'{k} {v}' for k, v in enc.items())}）；"
                 f"這段約 {round(gok['mono'] - gm['mono'])} 秒 |")
        o.append(f"{T} counter 增加 | `retries_count_total` +{delta(b, e, 'vmagent_remotewrite_retries_count_total')}、"
                 f"`requests_total{{status_code=\"{mode}\"}}` +{delta(b, e, None, mode)}、"
                 f"`packets_dropped_total` +{delta(b, e, 'vmagent_remotewrite_packets_dropped_total')}、"
                 f"`vm_persistentqueue_bytes_dropped_total` +{delta(b, e, 'vm_persistentqueue_bytes_dropped_total')} |")
        key = "re-sending" if mode == "503" else "rejected"
        cnt, first = lg["counts"], lg["first"]
        o.append(f"{T} log（這段新增 {lg['new_total']} 行，含 `{key}` 的 {cnt[key]} 行）第一行 | {('`' + logmsg(first[key], 260) + '`') if first[key] else '沒有'} |")
        if mode != "503":
            for k, word in (("re-packing", "Re-packing"), ("downgrading", "Downgrading")):
                o.append(f"{T} log 裡含 `{word}` 的行 | {cnt[k]} 行" + (f"；第一行 `{logmsg(first[k], 260)}`" if first[k] else "") + " |")
        o.append(f"{T} 這段收到成功回應的筆數、export 裡沒有的筆數 | 成功 {len(acked)} 筆；export 裡沒有 **{len(lost)} 筆**"
                 f"（換算 {len(lost) * WRITE_EVERY:.1f} 秒） |")
        nb = mark(R, "sub-begin", {"R1": "R2", "R2": "R3"}.get(sub, ""))
        if nb:
            okn = ((nb.get("gate") or {}).get("stats", {}).get("ok", {}).get("requests", 0)
                   - ge.get("ok", {}).get("requests", 0))
            o.append(f"{T} 切回 ok 之後、下一段開始前（約 {round(nb['mono'] - gok['mono'])} 秒） | gate 在 ok 模式收到 {okn} 個請求；"
                     f"`pending_data_bytes` 從 {fmt(agent_of(e).get('vmagent_remotewrite_pending_data_bytes'))} 變成 "
                     f"{fmt(agent_of(nb).get('vmagent_remotewrite_pending_data_bytes'))}；"
                     f"`retries_count_total` +{delta(e, nb, 'vmagent_remotewrite_retries_count_total')} |")
    # 恢復後 gate 用的編碼
    last = mark(R, "export", "R4")
    lastg = [s["gate"] for s in S if s.get("gate")][-1]
    o.append(f"| reject | 整輪 | gate 收到的請求（輪結束時） | " + "；".join(
        f"{m}：{v['requests']} 個（{'、'.join(f'{k} {n}' for k, n in v['by_encoding'].items())}）" for m, v in lastg["stats"].items()) + " |")
    acked = [w for w in W if w["code"] in OK]
    lost = [w for w in acked if w["seq"] not in have]
    o.append(f"| reject | 整輪 | 收到成功回應但 export 裡沒有 | {len(lost)} 筆（全輪成功 {len(acked)} 筆） |")
    # alerts
    o += ["", "| reject | alert | 結果 |", "|---|---|---|"]
    r2b = next(r for r in R if r.get("mark") == "gate" and r.get("mode") == "400")
    r3 = mark(R, "sub-end", "R3")
    r3ok = next(r for r in R if r.get("mark") == "gate" and r.get("mode") == "ok" and r["mono"] > mark(R, "sub-begin", "R3")["mono"])
    t1 = last["mono"]
    r1m = next(r for r in R if r.get("mark") == "gate" and r.get("mode") == "503")
    obs = round(t1 - r1m["mono"])
    f = first_state(S, "MetaVMAgentDataDropped", r2b["mono"], t1, ("firing",))
    if f:
        gone = next((s for s in S if s["mono"] > r3ok["mono"] and alert_state(s, "MetaVMAgentDataDropped") is None), None)
        o.append(f"| reject | MetaVMAgentDataDropped | R2 開始（gate=400）後約 {round(f['mono'] - r2b['mono'])} 秒 firing；"
                 + (f"R3 結束（gate=ok）後約 {round(gone['mono'] - r3ok['mono'])} 秒解除" if gone else
                    f"R3 結束後約 {round(t1 - r3ok['mono'])} 秒（到輪結束）都還在") + " |")
    else:
        o.append(f"| reject | MetaVMAgentDataDropped | 沒有 firing（從 R2 開始看了約 {round(t1 - r2b['mono'])} 秒） |")
    for name in ("MetaVMAgentRemoteWriteRetries", "RejectedRemoteWriteDataBlocksAreDropped", "TooManyRemoteWriteErrors"):
        st = states_seen(S, name, r1m["mono"], t1)
        p = first_state(S, name, r1m["mono"], t1)
        fi = first_state(S, name, r1m["mono"], t1, ("firing",))
        txt = ("沒有 pending／firing" if not st else
               f"到過的狀態：{'、'.join(st)}；R1 開始後約 {round(p['mono'] - r1m['mono'])} 秒第一次 {alert_state(p, name)}"
               + (f"、約 {round(fi['mono'] - r1m['mono'])} 秒 firing" if fi else "、沒有到 firing"))
        o.append(f"| reject | {name} | {txt}（從 R1 開始看了約 {obs} 秒） |")
    others = sorted({f"{a['name']}={a['state']}" for s in S for a in (s.get("alerts") or [])})
    o.append(f"| reject | 整輪出現過的 alert（名稱=狀態） | {'、'.join(others) or '沒有'} |")
    return o + [""]


# ---------- 輪 nodisk ----------

def round_nodisk(R, name):
    S, W = samples(R), writes(R)
    info = mark(R, "info")
    T = f"| {name} |"
    o = [f"## 輪 {name}：`-remoteWrite.disableOnDiskQueue`" + ("（被測 vmagent `mem_limit` 128m）" if name == "nodisk128" else "")
         + ("（`MetaVMAgentDataDropped` 加上 `samples_dropped_total` 之後）" if name == "nodisk-rule" else ""), "",
         "被測 vmagent 加 `-remoteWrite.disableOnDiskQueue`、自己 scrape 自己的 `/metrics`（`scrape_interval` 5s）；"
         "ok 30 秒 → 503 300 秒 → ok 60 秒 → 等 pending 是 0 → export 比對。"
         + ("和輪 nodisk 相同的步驟與秒數；vmalert-obs 載入的是 `MetaVMAgentDataDropped` 加了第三行 "
            "`or sum by (job, instance, url) (increase(vmagent_remotewrite_samples_dropped_total[5m])) > 0` 之後的 `meta.yml`。" if name == "nodisk-rule" else ""), "",
         f"| {name} | 項目 | 結果 |", "|---|---|---|"] + info_rows(R, f"{T} 起始 |", info)
    ex = mark(R, "export", "N1")
    if ex is None:
        return o + [f"{T} 沒有做完 | 見逐筆紀錄 |", ""]
    g503 = next(r for r in R if r.get("mark") == "gate" and r.get("mode") == "503")
    gok = next(r for r in R if r.get("mark") == "gate" and r.get("mode") == "ok" and r["mono"] > g503["mono"])
    win = [s for s in S if g503["mono"] <= s["mono"] <= gok["mono"]]
    qb = next((s for s in win if agent_of(s).get("vmagent_remotewrite_queue_blocked") == 1), None)
    o.append(f"{T} `vmagent_remotewrite_queue_blocked` 變 1 | " + (f"503 開始後約 {round(qb['mono'] - g503['mono'])} 秒" if qb else
             f"沒有（503 的約 {round(gok['mono'] - g503['mono'])} 秒裡 {len(win)} 筆取樣都不是 1）") + " |")
    ws = [w for w in W if w["mono"] >= g503["mono"]]
    first = ws[0]["seq"]
    bad = next((w for w in ws if w["code"] not in OK and w["mono"] < gok["mono"]), None)
    codes = {}
    for w in [w for w in ws if w["mono"] < gok["mono"]]:
        codes[str(w["code"])] = codes.get(str(w["code"]), 0) + 1
    o.append(f"{T} 寫入第一次收到非 204 | " + (f"從 503 開始算第 {bad['seq'] - first + 1} 筆（約 {round(bad['mono'] - g503['mono'])} 秒），HTTP {bad['code']}" if bad else "沒有") +
             f"；503 期間的狀態碼：{'、'.join(f'{k}：{v} 筆' for k, v in codes.items())} |")
    if bad and bad["body"]:
        o.append(f"{T} 非 204 的回應內容（截短） | `{bad['body'][:200].strip()}` |")
    base = [s for s in S if s["mono"] < g503["mono"] and agent_of(s)]
    after = [s for s in S if s["mono"] >= g503["mono"] and agent_of(s)]
    for g in ("vmagent_remotewrite_samples_dropped_total", "vmagent_remotewrite_push_failures_total"):
        b0 = agent_of(base[-1]).get(g) if base else None
        mx = max((agent_of(s).get(g) or 0) for s in after) if after else None
        o.append(f"{T} `{g}` 增加 | {fmt(None if b0 is None or mx is None else mx - b0)}（503 前 {fmt(b0)}、之後最大 {fmt(mx)}） |")
    mx = max((agent_of(s).get("vmagent_remotewrite_pending_inmemory_blocks") or 0) for s in S if agent_of(s))
    o.append(f"{T} `pending_inmemory_blocks` 的最大值 | {fmt(mx)} |")
    have = set(ex["values"] or [])
    allw = [w for w in W if w["mono"] < ex["mono"]]
    miss = [w for w in allw if w["seq"] not in have]
    by = {}
    for w in miss:
        by[str(w["code"])] = by.get(str(w["code"]), 0) + 1
    o.append(f"{T} 恢復後 export 裡沒有的序號 | {len(miss)} 筆（依寫入時收到的狀態碼：{'、'.join(f'{k}：{v} 筆' for k, v in by.items()) or '—'}）；"
             f"收到 204 卻不見的 {by.get('204', 0)} 筆 |")
    al = sorted({f"{a['name']}={a['state']}" for s in S for a in (s.get("alerts") or [])})
    o.append(f"{T} vmalert-obs 整輪出現過的 alert（名稱=狀態） | {'、'.join(al) or '沒有'}（{len(S)} 筆取樣、約 {round(S[-1]['mono'] - S[0]['mono'])} 秒） |")
    for f, d in mark(R, "final-alerts")["official_grep"].items():
        o.append(f"{T} 官方 `{f}` 裡含 samples_dropped／push_failures／queue_blocked 的行數 | "
                 f"{d['samples_dropped']}／{d['push_failures']}／{d['queue_blocked']} |")
    if name == "nodisk-rule":
        o += dropped_rule_rows(R, S, T, g503, gok, base)
    return o + [""]


DROPS = ("vm_persistentqueue_bytes_dropped_total", "vmagent_remotewrite_packets_dropped_total",
         "vmagent_remotewrite_samples_dropped_total")


def dropped_rule_rows(R, S, T, g503, gok, base):
    """MetaVMAgentDataDropped（加上 samples_dropped 那一行之後）：samples_dropped_total 第一次增加後幾秒 pending／firing、
    當時三個丟棄數各自的增量、遠端恢復後多久解除。秒數是 mono 相減，取樣每 5 秒一筆。"""
    name = "MetaVMAgentDataDropped"
    o = []
    b0 = agent_of(base[-1]) if base else {}
    sd = "vmagent_remotewrite_samples_dropped_total"
    inc = next((s for s in S if s["mono"] >= g503["mono"] and agent_of(s).get(sd) is not None and b0.get(sd) is not None
                and agent_of(s)[sd] > b0[sd]), None)
    before = sorted({alert_state(s, name) or "沒有" for s in S if s["mono"] < (inc or g503)["mono"]})
    o.append(f"{T} {name} 在 `samples_dropped_total` 第一次增加之前 | 狀態：{'、'.join(before)} |")
    if inc is None:
        o.append(f"{T} `samples_dropped_total` 第一次增加 | 沒有 |")
        return o
    o.append(f"{T} `samples_dropped_total` 第一次增加 | 503 開始後約 {round(inc['mono'] - g503['mono'])} 秒（那一筆取樣比 503 前多 {fmt(agent_of(inc)[sd] - b0[sd])}） |")
    p = first_state(S, name, inc["mono"], 1e18)
    f = first_state(S, name, inc["mono"], 1e18, ("firing",))
    o.append(f"{T} {name} pending／firing（從 `samples_dropped_total` 第一次增加算起） | "
             + (f"約 {round(p['mono'] - inc['mono'])} 秒第一次是 {alert_state(p, name)}" if p else "沒有 pending／firing")
             + (f"；約 {round(f['mono'] - inc['mono'])} 秒 firing" if f else "；沒有 firing")
             + ("（第一次出現就是 firing，沒有看到 pending）" if p and f and p is f else "") + " |")
    if f:
        a = agent_of(f)
        o.append(f"{T} firing 那一筆取樣時三個丟棄數比 503 前增加 | "
                 + "、".join(f"`{g}` +{fmt(None if a.get(g) is None or b0.get(g) is None else a[g] - b0[g])}" for g in DROPS) + " |")
        win = [s for s in S if f["mono"] - 300 <= s["mono"] <= f["mono"] and agent_of(s)]
        if win:
            a0 = agent_of(win[0])
            o.append(f"{T} firing 前 5 分鐘內（被測 vmagent 的 `/metrics`，{len(win)} 筆取樣）三個丟棄數的增量 | "
                     + "、".join(f"`{g}` +{fmt(None if a.get(g) is None or a0.get(g) is None else a[g] - a0[g])}" for g in DROPS) + " |")
    last = S[-1]["mono"]
    gone = next((s for s in S if s["mono"] > gok["mono"] and f and s["mono"] > f["mono"] and alert_state(s, name) is None), None)
    o.append(f"{T} {name} 在遠端恢復（gate=ok）之後 | "
             + (f"約 {round(gone['mono'] - gok['mono'])} 秒解除" if gone else
                f"到最後一筆取樣（恢復後約 {round(last - gok['mono'])} 秒）都還是 {alert_state(S[-1], name) or '沒有'}，沒有看到解除") + " |")
    lastinc = None
    for a_, b_ in zip(S, S[1:]):
        x, y = agent_of(a_).get(sd), agent_of(b_).get(sd)
        if x is not None and y is not None and y > x:
            lastinc = b_
    if lastinc:
        o.append(f"{T} `samples_dropped_total` 最後一次增加 | 503 開始後約 {round(lastinc['mono'] - g503['mono'])} 秒"
                 f"（遠端恢復{'前' if lastinc['mono'] < gok['mono'] else '後'}約 {abs(round(gok['mono'] - lastinc['mono']))} 秒） |")
    return o


def changes(R, name):
    out, prev = [], None
    t0 = R[0]["mono"]
    for r in R:
        if r.get("kind") == "w":
            continue
        if "mark" in r:
            if r["mark"] in ("sub-begin", "gate", "stopped", "restarted", "precondition-failed", "error", "end"):
                extra = r.get("sub") or r.get("mode") or r.get("what") or ""
                out.append(f"+{round(r['mono'] - t0):>5}s  == {r['mark']} {extra}")
            continue
        a = agent_of(r)
        al = "n/a" if r.get("alerts") is None else ",".join(f"{x['name']}={x['state']}" for x in r["alerts"]) or "空"
        line = (f"inmem={fmt(a.get('vmagent_remotewrite_pending_inmemory_blocks'))} qbytes={fmt(a.get('vm_persistentqueue_bytes_pending'))} "
                f"dropped={fmt(a.get('vmagent_remotewrite_packets_dropped_total'))} blocked={fmt(a.get('vmagent_remotewrite_queue_blocked'))} "
                f"unclean={fmt(a.get('vm_app_prev_shutdown_unclean'))} state={(r.get('state') or {}).get('Status')} | {al}")
        if line != prev:
            out.append(f"+{round(r['mono'] - t0):>5}s  {line}")
            prev = line
    return [f"### 逐筆變化（輪 {name}）", "",
            "只列和前一筆不同的取樣：`pending_inmemory_blocks`、`vm_persistentqueue_bytes_pending`、`packets_dropped_total`、"
            "`queue_blocked`、`vm_app_prev_shutdown_unclean`、容器狀態、vmalert-obs 的 alert；秒數是 mono。", "", "```"] + out + ["```", ""]


def main():
    rounds = {n: load(n) for n in ("kill", "wipe", "reject", "nodisk", "nodisk128", "nodisk-rule")}
    have = {n: R for n, R in rounds.items() if R}
    first = min(R[0]["wall"] for R in have.values())
    day = time.strftime("%Y-%m-%d", time.localtime(first))
    L = [f"# exp-vm-queue 結果（{day}）", "",
         "`python3 run.py <輪>` 各跑一次，再 `python3 summarize.py > results/run-YYYYMMDD.md`。原始取樣：`results/<輪>.jsonl`；"
         "被測 vmagent 的 log（過濾後）：`results/vmagent-<輪>.log`。",
         "寫入：每 0.5 秒（monotonic）`POST /api/v1/import/prometheus` 一筆 `queue_probe`（值是序號、時間戳是 host 的現在），"
         "每一筆記 HTTP 狀態碼，不重送；比對用 `vm` 的 `/api/v1/export` 取回的值。「不見」是收到 204 但 export 裡沒有的序號，秒數寫成筆數 × 0.5 秒。"
         "「幾秒後」是 mono 相減；alert 來自每 5 秒一筆的取樣，誤差約 ±5 秒。", "",
         "## 時鐘與每輪時間", "",
         "所有紀錄依 mono 排序，相鄰兩筆的（wall 差 − mono 差）絕對值超過 1 秒算一次時鐘跳動。秒數都用 mono 或筆數換算，不受影響。", ""]
    for n, R in have.items():
        L += header_rows(R, n)
    L.append("")
    for n, R in have.items():
        fails = [r for r in R if r.get("mark") in ("precondition-failed", "error")]
        for r in fails:
            L.append(f"- 輪 {n}：{r['mark']}：{r.get('what') or r.get('error')}")
    if any(r.get("mark") in ("precondition-failed", "error") for R in have.values() for r in R):
        L.append("")
    if "kill" in have:
        L += round_kill(have["kill"])
    if "wipe" in have:
        L += round_wipe(have["wipe"])
    if "reject" in have:
        L += round_reject(have["reject"])
    for n in ("nodisk", "nodisk128", "nodisk-rule"):
        if n in have:
            L += round_nodisk(have[n], n)
    L += ["## 逐筆變化", ""]
    for n, R in have.items():
        L += changes(R, n)
    print("\n".join(L))


if __name__ == "__main__":
    main()
