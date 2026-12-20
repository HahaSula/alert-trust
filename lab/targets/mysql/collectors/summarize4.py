"""第四輪（R16）的摘要：python3 summarize4.py DIR > DIR/run-YYYYMMDD.md

只讀 DIR/r16.jsonl 與 DIR/pfs.jsonl（沒有就略過），所有數字都從原始紀錄算；同樣的輸入產生同樣的輸出。
分桶的上界從紀錄裡的 `hist.bounds` 讀；沒有這一欄的紀錄（改五處之前的試跑 results-4-pilot/）是 11 桶的舊分法。
results-4-pilot/run-20261220.md 是改五處之前的 summarize4.py 產生的，之後沒有重產。
"""
import json, os, statistics as st, sys

OLD_BOUNDS = [50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000, 500000]
LEVELS = ["L0", "L500W50"]
ORDER = ["alone", "http_only", "global_status", "engine_innodb_status", "info_schema.innodb_trx", "info_schema.innodb_cmp",
         "info_schema.userstats", "info_schema.tablestats", "gap.info_schema.innodb_trx", "gap.global_status",
         "gap.engine_innodb_status"]


def load(d, name):
    p = os.path.join(d, f"{name}.jsonl")
    if not os.path.exists(p):
        return None
    with open(p) as f:
        return [json.loads(l) for l in f if l.strip()]


def bounds_of(h):
    return h.get("bounds") or OLD_BOUNDS


def labels(b):
    return [f"<{b[0]}"] + [f"{b[i - 1]}–{b[i]}" for i in range(1, len(b))]


def ge_idx(b):
    return b.index(1000) + 1


def sub50(b):
    return [i for i, x in enumerate(b) if x <= 50]


def sfmt(xs):
    return "／".join(str(x) for x in xs)


def ms(v):
    return "—" if v is None else f"{v * 1000:.1f}"


def pct(a, b):
    return "—" if not b else f"{(a - b) / b * 100:+.1f}%"


def methods_in(sp, lv):
    seen = []
    for r in sp:
        if r["level"] == lv and r["method"] not in seen:
            seen.append(r["method"])
    return [m for m in ORDER if m in seen] + [m for m in seen if m not in ORDER]


def agg(rs):
    """同一個「級別 × 做法」各回的分桶相加。"""
    b = bounds_of(rs[0]["hist"])
    k = len(b)
    c, s = [0] * k, [0] * k
    mx, neg, over, top = 0, 0, 0, []
    for r in rs:
        h = r["hist"]
        c = [x + y for x, y in zip(c, h["counts"])]
        s = [x + y for x, y in zip(s, h["sums"])]
        mx = max(mx, h["max"])
        neg += h["neg"]
        over += h["over"]
        top += h["top20"]
    g = ge_idx(b)
    return {"b": b, "c": c, "s": s, "max": mx, "neg": neg, "over": over, "jumps": neg + over,
            "top": sorted(top, reverse=True), "ge_c": sum(c[g:]), "ge_s": sum(s[g:]), "all_c": sum(c), "all_s": sum(s)}


def median_bucket(c, b):
    tot = sum(c)
    if not tot:
        return "—"
    half, acc = tot / 2, 0
    for i, x in enumerate(c):
        acc += x
        if acc >= half:
            return labels(b)[i]
    return labels(b)[-1]


def during(r):
    return [x for x in r["scrapes"] if r["loop_start"] <= x["e"] <= r["loop_end"]]


def bad_scrapes(r):
    if r["method"] == "http_only":
        return sum(1 for x in r["scrapes"] if x["http"] != 200)
    return sum(1 for x in r["scrapes"] if x["http"] != 200 or x["ok"] != 1)


def ge_of(r):
    h = r["hist"]
    return sum(h["counts"][ge_idx(bounds_of(h)):])


def sec_env(R):
    env = next((r for r in R if r["kind"] == "env"), None)
    if not env:
        return
    v = env["variables"]
    print("## 環境\n")
    print(f"- 資料庫：{env['version']}（服務 `{env['db_service']}`，`{env['compose']}`）；`userstat` = {v.get('userstat')}、"
          f"`performance_schema` = {v.get('performance_schema')}、`log_bin` = {v.get('log_bin')}、"
          f"`max_connections` = {v.get('max_connections')}、`innodb_buffer_pool_size` = {v.get('innodb_buffer_pool_size')}")
    print(f"- exporter：`{env['build_info']}`")
    print(f"- `lk` 的程序：{', '.join(env['routines'])}")
    print(f"- runner 這台機器的 CPU 數（os.cpu_count）：{env.get('nproc')}\n")


def sec_http(R):
    h = next((r for r in R if r["kind"] == "http_check"), None)
    if not h:
        return
    print("## 首頁 / 的確認（http_only 的前提）\n")
    codes = sorted(set(h["codes"]))
    print(f"第一次抓 `/` 的 HTTP 狀態碼 {h['first_http']}；之後 20 次的狀態碼 {sfmt(codes)}。"
          f"前後各讀一次 `Connections`：{h['connections_before']} → {h['connections_after']}，"
          f"扣掉後面那一次讀計數自己的連線，增加 {h['increase_minus_reader']}。\n")


def sec_cal(R):
    cal = next((r for r in R if r["kind"] == "calibrate"), None)
    cmp_ = next((r for r in R if r["kind"] == "compare"), None)
    print("## 校正與 lk.spin 對 lk.spin2\n")
    if cal:
        print(f"校正（L0、沒有人抓）：n = {cal['n']}"
              f"{'（到了上限 100,000 還不到 2.0 秒）' if cal['capped'] else ''}；單次調整 "
              + "、".join(f"n={s['n']} {s['s']} 秒" for s in cal["steps"]) + "；三次一組 "
              + "；".join(f"n={t['n']} {sfmt(t['runs'])} 秒" for t in cal["tries"]) + "。\n")
    if cmp_:
        a, b = cmp_["runs"]["spin"], cmp_["runs"]["spin2"]
        print(f"同一個 n（{cmp_['n']}），沒有人抓、各跑一次：`lk.spin` {a['loop_s']} 秒、`lk.spin2` {b['loop_s']} 秒，"
              f"`lk.spin2` 多 {b['loop_s'] - a['loop_s']:.3f} 秒（{pct(b['loop_s'], a['loop_s'])}）。"
              f"兩次的 rc：{a['rc']}、{b['rc']}。\n")
        h = b["hist"]
        if h:
            bb = bounds_of(h)
            lab = labels(bb)
            print(f"這一次 `lk.spin2` 的分桶：中位數落在 {median_bucket(h['counts'], bb)} 微秒那一桶；50 微秒以下各桶 "
                  + "、".join(f"{lab[i]} {h['counts'][i]}" for i in sub50(bb))
                  + f"；1000 微秒以上 {sum(h['counts'][ge_idx(bb):])} 筆；最大 {h['max']} 微秒；時鐘跳動 {h['neg'] + h['over']} 筆。\n")


def sec_levels(R, title=None):
    cs = [r for r in R if r["kind"] == "cond" and not r.get("tag")]
    if not cs:
        return
    if title:
        print(title)
    print("| 級別 | 狀態對嗎 | innodb_trx（依 trx_state） | Threads_connected | Innodb_row_lock_current_waits | work 帳號連線 | "
          "SHOW ENGINE INNODB STATUS 長度（bytes） | History list length | cli memory.current（MiB） | 資料庫 memory.current（MiB） |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for c in cs:
        db = [k for k in c["mem"] if k != "cli"][0]
        trx = "、".join(f"{k} {v}" for k, v in sorted(c["innodb_trx_by_state"].items())) or "（沒有）"
        print(f"| {c['phase']} | {c['ok']} | {trx} | {c['status']['Threads_connected']} | "
              f"{c['status']['Innodb_row_lock_current_waits']} | {c['work_conns']} | {c['engine_status_bytes']} | "
              f"{c['history_list_length']} | {c['mem']['cli']['memory.current'] / 1048576:.1f} | "
              f"{c['mem'][db]['memory.current'] / 1048576:.1f} |")
    print()


def sec_methods(R):
    m = next((r for r in R if r["kind"] == "methods"), None)
    if not m:
        return
    print(f"這一次跑的做法：{'、'.join('`' + x + '`' for x in m['methods'])}。名稱以 `gap.` 開頭的是「隔開抓」：和連續抓相同，"
          f"但每次抓完等 {m['gap_s']} 秒（monotonic）再抓下一次；其他是一個做完馬上下一個。"
          f"L500W50 每次重建級別之後固定等 {m['settle_s']} 秒才開始迴圈。\n")


def sec_prep(R):
    sp = [r for r in R if r["kind"] == "spin"]
    if not sp or "prep" not in sp[0]:
        return
    tagged = [r for r in R if r["kind"] == "cond" and r.get("tag")]
    print("### 每個迴圈開始前的起始狀態\n")
    print(f"L500W50 每個迴圈開始前關掉全部撐鎖與等鎖的連線、等 History list length 降到 5000 以下（每秒看一次，最多 120 秒），"
          f"再重建並核對（重建時核對 {len(tagged)} 次，狀態對的 {sum(1 for c in tagged if c['ok'])} 次）；L0 只等 History list length。\n")
    for lv in LEVELS:
        rs = [r for r in sp if r["level"] == lv]
        if not rs:
            continue
        w = [r["prep"]["history_wait"] for r in rs]
        over = [r for r in rs if not r["prep"]["history_wait"]["ok"]]
        hb = [r["history_before"] for r in rs if r.get("history_before") is not None]
        line = (f"- {lv}：等 History list length 的秒數 {min(x['s'] for x in w)}–{max(x['s'] for x in w)}"
                f"（中位 {round(st.median([x["s"] for x in w]), 3)}），等完時的值 {min(x['value'] for x in w)}–{max(x['value'] for x in w)}；"
                f"超過 120 秒的 {len(over)} 次；迴圈開始時的值 {min(hb)}–{max(hb)}")
        cl = [r["prep"]["close"] for r in rs if "close" in r["prep"]]
        if cl:
            line += (f"；關連線 {min(x['s'] for x in cl)}–{max(x['s'] for x in cl)} 秒（沒關乾淨的 {sum(1 for x in cl if not x['ok'])} 次，"
                     f"從資料庫那邊 KILL 的連線合計 {sum(x['server_killed'] for x in cl)} 條）；"
                     f"重建 {min(r['prep']['rebuild_s'] for r in rs)}–{max(r['prep']['rebuild_s'] for r in rs)} 秒")
        st_ = [r["prep"]["settle"] for r in rs if "settle" in r["prep"]]
        if st_:
            line += f"；重建後等 {min(x['s'] for x in st_)}–{max(x['s'] for x in st_)} 秒"
        la = [float(r["loadavg_before"][0]) for r in rs if r.get("loadavg_before")]
        if la:
            line += f"；迴圈開始時的 loadavg（1 分鐘）{min(la):.2f}–{max(la):.2f}（中位 {st.median(la):.2f}）"
        print(line + "。")
    print()


def sec_main(R):
    sp = [r for r in R if r["kind"] == "spin"]
    if not sp:
        return {}
    A = {}
    b0 = bounds_of(sp[0]["hist"])
    lab = labels(b0)
    s50 = sub50(b0)
    print("### 每個「級別 × 做法」\n")
    print("迴圈總時間是 runner 用 monotonic 包住整個 `docker exec … CALL lk.spin2(n)`。抓取次數只算迴圈時間內完成的。"
          "每一次更新的微秒數是程序裡 `SYSDATE(6)` 相減；分桶、1000 微秒以上、最大值、平均都不含時鐘跳動的那幾筆"
          "（小於 0 或大於 500000 微秒），那幾筆另列。分桶與微秒總和是各回相加。`http_only` 抓的是 exporter 的首頁 `/`，沒有 collector duration。\n")
    print("| 級別 | 做法 | 迴圈總時間（秒，每回） | 中位 | 抓取次數（每回） | 抓取的 duration 中位（毫秒，每回） | 抓取失敗 | "
          "1000 微秒以上（筆，每回） | 1000 微秒以上（筆，合計） | 1000 微秒以上（微秒總和） | 量到的更新（筆） | 量到的更新（微秒總和） | 每筆平均（微秒） | 最大（微秒） | 時鐘跳動（筆：小於 0／大於 500000） |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for lv in LEVELS:
        for m in methods_in(sp, lv):
            rs = sorted([r for r in sp if r["level"] == lv and r["method"] == m], key=lambda r: r["rep"])
            a = agg(rs)
            loops = [r["loop_s"] for r in rs]
            a["loop_med"] = st.median(loops)
            A[(lv, m)] = a
            dm = []
            for r in rs:
                d = [x["dur"] for x in during(r) if x["dur"] is not None]
                dm.append(ms(st.median(d)) if d else "—")
            bad = sum(bad_scrapes(r) for r in rs)
            avg = a["all_s"] / a["all_c"] if a["all_c"] else 0
            print(f"| {lv} | {m} | {sfmt(loops)} | {a['loop_med']:.3f} | {sfmt([r['scrapes_during'] for r in rs])} | "
                  f"{sfmt(dm)} | {bad} | {sfmt([ge_of(r) for r in rs])} | {a['ge_c']} | {a['ge_s']} | {a['all_c']} | {a['all_s']} | "
                  f"{avg:.2f} | {a['max']} | {a['jumps']}（{a['neg']}／{a['over']}） |")
    print()
    print("### 50 微秒以下各桶的筆數（各回相加）\n")
    print("| 級別 | 做法 | " + " | ".join(lab[i] for i in s50) + " | 50 微秒以下合計 | 量到的更新（筆） | 中位數那一桶 |")
    print("|---|---|" + "---|" * (len(s50) + 3))
    for (lv, m), a in A.items():
        print(f"| {lv} | {m} | " + " | ".join(str(a["c"][i]) for i in s50) +
              f" | {sum(a['c'][i] for i in s50)} | {a['all_c']} | {median_bucket(a['c'], a['b'])} |")
    print()
    print("### 分桶的筆數（各回相加；微秒，區間含下界、不含上界，最後一桶含 500000）\n")
    print("| 級別 | 做法 | " + " | ".join(lab) + " |")
    print("|---|---|" + "---|" * len(lab))
    for (lv, m), a in A.items():
        print(f"| {lv} | {m} | " + " | ".join(str(x) for x in a["c"]) + " |")
    print()
    print("### 分桶的微秒總和（各回相加）\n")
    print("| 級別 | 做法 | " + " | ".join(lab) + " |")
    print("|---|---|" + "---|" * len(lab))
    for (lv, m), a in A.items():
        print(f"| {lv} | {m} | " + " | ".join(str(x) for x in a["s"]) + " |")
    print()
    print("### 最慢的 20 筆（每回各 20 筆，合在一起由大到小；微秒）\n")
    for (lv, m), a in A.items():
        print(f"- {lv} {m}：{', '.join(str(x) for x in a['top'])}")
    print()
    reps = {k: len([r for r in sp if (r["level"], r["method"]) == k]) for k in A}
    print("### 相對於 alone：更新的微秒總和與迴圈總時間並排\n")
    print("「更新的微秒總和」是各回相加再除以回數（每回平均）；「迴圈總時間」用中位數。兩者都是這種做法減 alone。\n")
    print("| 級別 | 做法 | 更新的微秒總和 − alone（每回平均，秒） | 迴圈總時間中位 − alone（秒） | 前者佔後者 | 相對 alone（迴圈） | "
          "1000 微秒以上筆數 − alone（合計） | 1000 微秒以上微秒總和 − alone（合計） |")
    print("|---|---|---|---|---|---|---|---|")
    for (lv, m), a in A.items():
        b = A.get((lv, "alone"))
        if not b or m == "alone":
            continue
        du = (a["all_s"] / reps[(lv, m)] - b["all_s"] / reps[(lv, "alone")]) / 1e6
        dl = a["loop_med"] - b["loop_med"]
        print(f"| {lv} | {m} | {du:+.3f} | {dl:+.3f} | {(du / dl * 100) if dl else 0:.0f}% | {pct(a['loop_med'], b['loop_med'])} | "
              f"{a['ge_c'] - b['ge_c']:+d} | {a['ge_s'] - b['ge_s']:+d} |")
    print()
    print("### 抓取的開銷有多少不在資料庫裡：http_only、info_schema.innodb_cmp、global_status 相對於 alone\n")
    print("| 級別 | 做法 | 抓取次數（每回） | 迴圈總時間中位 − alone（秒） | 相對 alone | 更新的微秒總和 − alone（每回平均，秒） | 每筆平均 − alone（微秒） |")
    print("|---|---|---|---|---|---|---|")
    for lv in LEVELS:
        b = A.get((lv, "alone"))
        if not b:
            continue
        for m in ("http_only", "info_schema.innodb_cmp", "global_status"):
            a = A.get((lv, m))
            if not a:
                continue
            rs = sorted([r for r in sp if r["level"] == lv and r["method"] == m], key=lambda r: r["rep"])
            du = (a["all_s"] / reps[(lv, m)] - b["all_s"] / reps[(lv, "alone")]) / 1e6
            print(f"| {lv} | {m} | {sfmt([r['scrapes_during'] for r in rs])} | {a['loop_med'] - b['loop_med']:+.3f} | "
                  f"{pct(a['loop_med'], b['loop_med'])} | {du:+.3f} | {a['all_s'] / a['all_c'] - b['all_s'] / b['all_c']:+.2f} |")
    print()
    print("### 和 global_status 比\n")
    print("| 級別 | 做法 | 迴圈中位 − global_status（秒） | 相對 global_status | 1000 微秒以上筆數 − global_status | 1000 微秒以上微秒總和 − global_status | 量到的更新微秒總和 − global_status |")
    print("|---|---|---|---|---|---|---|")
    for (lv, m), a in A.items():
        b = A.get((lv, "global_status"))
        if not b or m == "global_status":
            continue
        print(f"| {lv} | {m} | {a['loop_med'] - b['loop_med']:+.3f} | {pct(a['loop_med'], b['loop_med'])} | {a['ge_c'] - b['ge_c']:+d} | "
              f"{a['ge_s'] - b['ge_s']:+d} | {a['all_s'] - b['all_s']:+d} |")
    print()
    print("### 每一回\n")
    print("順序是那一回裡第幾個跑。「≥1ms ÷ 抓取」是 1000 微秒以上的筆數除以抓取次數。「更新佔迴圈」是量到的更新微秒總和除以迴圈總時間。"
          "History list length 與 loadavg（runner 這台機器 `/proc/loadavg` 的 1 分鐘值）是迴圈開始前／結束後；「等 History」是開始前等它降到 5000 以下花的秒數。\n")
    print("| 級別 | 回 | 順序 | 做法 | 迴圈總時間（秒） | 抓取次數 | 1000 微秒以上（筆） | ≥1ms ÷ 抓取 | 每筆平均（微秒） | 最大（微秒） | 時鐘跳動（筆） | 跳動的值（微秒） | "
          "更新佔迴圈 | 等 History（秒） | History list length | loadavg | 之後的資料庫 memory.current（MiB） |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    orders = {(r["level"], r["rep"]): r["order"] for r in R if r["kind"] == "order"}
    for r in sp:
        h = r["hist"]
        o = orders.get((r["level"], r["rep"]), [])
        pos = o.index(r["method"]) + 1 if r["method"] in o else "—"
        share = sum(h["sums"]) / 1e6 / r["loop_s"] if r["loop_s"] else 0
        la = f"{(r.get('loadavg_before') or ['—'])[0]}／{(r.get('loadavg_after') or ['—'])[0]}"
        ge = ge_of(r)
        ratio = f"{ge / r['scrapes_during']:.2f}" if r["scrapes_during"] else "—"
        avg = sum(h["sums"]) / sum(h["counts"]) if sum(h["counts"]) else 0
        hw = (r.get("prep") or {}).get("history_wait")
        hwt = f"{hw['s']}{'' if hw['ok'] else '（超過）'}" if hw else "—"
        hl = f"{r.get('history_before', '—')}／{r.get('history_after', r['after']['history_list_length'])}"
        print(f"| {r['level']} | {r['rep']} | {pos} | {r['method']} | {r['loop_s']} | {r['scrapes_during']} | {ge} | {ratio} | {avg:.2f} | "
              f"{h['max']} | {h['neg'] + h['over']} | {', '.join(str(x) for x in h['jumps']) or '—'} | {share * 100:.1f}% | {hwt} | {hl} | {la} | "
              f"{r['after']['db_mem']['memory.current'] / 1048576:.1f} |")
    print()
    return A


def sec_pfs(R16, P):
    env = next((r for r in R16 if r["kind"] == "env"), None)
    print("## performance_schema 的 InnoDB 同步 instrument\n")
    if env:
        ins = env["innodb_instruments"]
        print(f"A 環境啟動後 `performance_schema.setup_instruments` 裡名稱像 `wait/synch/%/innodb/%` 的有 {len(ins)} 個：\n")
        print("| NAME | ENABLED | TIMED |")
        print("|---|---|---|")
        for x in ins:
            print(f"| `{x['name']}` | {x['enabled']} | {x['timed']} |")
        print(f"\n判斷成 lock_sys 那把 latch 的 instrument：{('`' + env['lock_sys_instrument'] + '`') if env['lock_sys_instrument'] else '沒有'}"
              "（runner 依名稱最後一段找 `lock_latch`、`lock_sys`、`lock_mutex`）。\n")
    if not P:
        print("沒有 `pfs.jsonl`。\n")
        return
    sk = next((r for r in P if r["kind"] == "skip"), None)
    ins = next((r for r in P if r["kind"] == "instrument"), None)
    if ins:
        print(f"另起一次資料庫（`{ins['cmdline_flag']}`）：setup_instruments 那一列 {ins['row']}；"
              f"打開了嗎：{ins['opened']}；起來時 summary 那一列 {ins['summary_row']}。\n")
    if sk:
        print(f"沒有做：{sk['reason']}。\n")
        return
    sec_levels(P)
    sec_methods(P)
    sp = [r for r in P if r["kind"] == "spin"]
    sec_prep(P)
    new = all("truncate_ok" in r["pfs"] for r in sp)
    if new:
        nt = sum(1 for r in sp if not r["pfs"]["truncate_ok"])
        print("每個迴圈開始前 `TRUNCATE TABLE performance_schema.events_waits_summary_global_by_event_name`，迴圈結束後讀那一列，"
              f"所以每一回的值是那一回自己的（從 TRUNCATE 到讀取之間）。TRUNCATE 失敗的回數：{nt}（失敗的那幾回是前後相減，MAX 記結束時的值）。"
              "TIMER 的單位是皮秒。\n")
    else:
        print("每一回前後讀 `performance_schema.events_waits_summary_global_by_event_name` 那一列；差是後減前。"
              "`MAX_TIMER_WAIT` 是從啟動以來的最大值。TIMER 的單位是皮秒。\n")
    print("「− 同一回 alone」是 COUNT_STAR 減同一級別、同一回 alone 的 COUNT_STAR；「÷ 抓取」是那個差除以這一回迴圈時間內完成的抓取次數。\n")
    for lv in LEVELS:
        rs = [r for r in sp if r["level"] == lv]
        if not rs:
            continue
        if lv == "L0":
            print("### L0（沒有設假設，只記錄）\n")
        else:
            print(f"### {lv}\n")
        print("| 級別 | 回 | 做法 | 迴圈總時間（秒） | 抓取次數 | COUNT_STAR | COUNT_STAR − 同一回 alone | ÷ 抓取 | SUM_TIMER_WAIT（皮秒） | 每次平均（奈秒） | MAX_TIMER_WAIT（皮秒） | 1000 微秒以上（筆） | 時鐘跳動（筆） |")
        print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        alone = {r["rep"]: pfs_vals(r)[0] for r in rs if r["method"] == "alone"}
        for r in rs:
            cnt, sm, mx = pfs_vals(r)
            p = r["pfs"]
            mxt = f"{p['before']['max_timer_wait']}→{mx}" if p.get("before") else str(mx)
            h = r["hist"]
            da = cnt - alone[r["rep"]] if r["rep"] in alone else None
            dtxt = "—" if da is None or r["method"] == "alone" else f"{da:+d}"
            rtxt = f"{da / r['scrapes_during']:.2f}" if da is not None and r["scrapes_during"] else "—"
            print(f"| {r['level']} | {r['rep']} | {r['method']} | {r['loop_s']} | {r['scrapes_during']} | {cnt} | {dtxt} | {rtxt} | {sm} | "
                  f"{(sm / cnt / 1000) if cnt else 0:.1f} | {mxt} | {ge_of(r)} | {h['neg'] + h['over']} |")
        print()


def pfs_vals(r):
    """這一回 lock_latch 那一列的 COUNT_STAR、SUM_TIMER_WAIT、MAX_TIMER_WAIT（TRUNCATE 成功時就是讀到的值；失敗時是前後相減，MAX 是結束時的值）。"""
    p = r["pfs"]
    a, b = p["after"], p.get("before")
    if b:
        return a["count_star"] - b["count_star"], a["sum_timer_wait"] - b["sum_timer_wait"], a["max_timer_wait"]
    return a["count_star"], a["sum_timer_wait"], a["max_timer_wait"]


# ---------- 假設的判定 ----------

def slow_us(r):
    h = r["hist"]
    return sum(h["sums"][ge_idx(bounds_of(h)):])


def f2(x):
    return f"{x:.2f}"


def judge(R, P):
    """照 run4.py 開頭的假設逐條算；只讀這個目錄的 r16.jsonl 與 pfs.jsonl。回傳 [(id, ok, 實際的值)]。"""
    sp = [r for r in R if r["kind"] == "spin"]
    out = []

    def runs(lv, m):
        return sorted([r for r in sp if r["level"] == lv and r["method"] == m], key=lambda r: r["rep"])

    def ratio(rs, num):
        sc = sum(r["scrapes_during"] for r in rs)
        return (sum(num(r) for r in rs) / sc) if sc else None, sc

    def per_rep(rs, f):
        return "／".join(str(f(r)) for r in rs)

    E, T, G = "engine_innodb_status", "info_schema.innodb_trx", "global_status"
    eis = runs("L500W50", E)
    # w1
    ok = len(eis) > 0 and all(ge_of(r) >= 50 for r in eis)
    out.append(("w1-status-blocks-updates", ok, f"每一回慢的更新 {per_rep(eis, ge_of)} 筆" if eis else "沒有這種做法"))
    # w2
    v, sc = ratio(eis, ge_of)
    out.append(("w2-status-one-per-scrape", v is not None and 0.5 <= v <= 1.5,
                f"{sum(ge_of(r) for r in eis)} ÷ {sc} = {f2(v) if v is not None else '—'}"))
    # w3
    v, sc = ratio(eis, slow_us)
    out.append(("w3-status-blocked-time", v is not None and 700 <= v <= 3000,
                f"{sum(slow_us(r) for r in eis)} ÷ {sc} = {v:.1f} 微秒" if v is not None else "—"))
    # w4
    seven = ["alone", "http_only", G, T, "info_schema.innodb_cmp", "info_schema.userstats", "info_schema.tablestats"]
    ok, parts = len(eis) > 0, []
    for r in eis:
        others = {m: next((x for x in runs("L500W50", m) if x["rep"] == r["rep"]), None) for m in seven}
        if any(x is None for x in others.values()):
            ok = False
            parts.append(f"第 {r['rep']} 回缺做法")
            continue
        mx_m = max(seven, key=lambda m: ge_of(others[m]))
        mxv = ge_of(others[mx_m])
        if not mxv < ge_of(r) / 2:
            ok = False
        parts.append(f"第 {r['rep']} 回 engine_innodb_status {ge_of(r)}、其他最多 {mxv}（{mx_m}）")
    out.append(("w4-others-not-blocked", ok, "；".join(parts) or "沒有這種做法"))
    # w5
    rs = runs("L0", E)
    v, sc = ratio(rs, ge_of)
    out.append(("w5-status-no-trx", v is not None and v < 0.2, f"{sum(ge_of(r) for r in rs)} ÷ {sc} = {f2(v) if v is not None else '—'}"))
    # w6
    rs = runs("L500W50", T)
    v, sc = ratio(rs, ge_of)
    out.append(("w6-trx-continuous-not-blocked", v is not None and v < 0.2,
                f"{sum(ge_of(r) for r in rs)} ÷ {sc} = {f2(v) if v is not None else '—'}"))

    # w7–w9
    def spaced(lv, m):
        rs, ctl = runs(lv, "gap." + m), runs(lv, "gap." + G)
        a, c = sum(ge_of(r) for r in rs), sum(ge_of(r) for r in ctl)
        sc = sum(r["scrapes_during"] for r in rs)
        v = (a - c) / sc if sc else None
        return v, f"（{a} − {c}）÷ {sc} = {f2(v) if v is not None else '—'}"

    v, txt = spaced("L500W50", T)
    out.append(("w7-trx-spaced-blocks", v is not None and v >= 0.5, txt))
    v, txt = spaced("L500W50", E)
    out.append(("w8-status-spaced-blocks", v is not None and v >= 0.5, txt))
    v1, t1 = spaced("L0", T)
    v2, t2 = spaced("L0", E)
    out.append(("w9-spaced-no-trx", v1 is not None and v2 is not None and v1 < 0.4 and v2 < 0.4,
                f"info_schema.innodb_trx {t1}；engine_innodb_status {t2}"))
    # w10
    ok, parts = True, []
    for lv in LEVELS:
        h, a = runs(lv, "http_only"), runs(lv, "alone")
        if not h or not a:
            ok = False
            parts.append(f"{lv} 缺做法")
            continue
        mh, ma = st.median([r["loop_s"] for r in h]), st.median([r["loop_s"] for r in a])
        if not mh > ma:
            ok = False
        parts.append(f"{lv} http_only {mh:.3f} 秒、alone {ma:.3f} 秒")
    out.append(("w10-http-only-slower", ok, "；".join(parts)))
    # w11
    hc = next((r for r in R if r["kind"] == "http_check"), None)
    out.append(("w11-http-only-no-db", hc is not None and hc["increase_minus_reader"] <= 0,
                f"Connections {hc['connections_before']} → {hc['connections_after']}，扣掉讀計數的連線後增加 {hc['increase_minus_reader']}"
                if hc else "—"))

    # w12–w18（pfs，L500W50）
    ps = [r for r in (P or []) if r["kind"] == "spin" and r["level"] == "L500W50"]

    def pruns(m):
        return sorted([r for r in ps if r["method"] == m], key=lambda r: r["rep"])

    alone = {r["rep"]: pfs_vals(r) for r in pruns("alone")}

    def extra(r):
        return pfs_vals(r)[0] - alone[r["rep"]][0] if r["rep"] in alone else None

    def per_scrape_each(ms, lo, hi):
        ok, parts = True, []
        for m in ms:
            rs = pruns(m)
            if not rs:
                ok = False
            vals = []
            for r in rs:
                e = extra(r)
                v = e / r["scrapes_during"] if e is not None and r["scrapes_during"] else None
                if v is None or not lo <= v <= hi:
                    ok = False
                vals.append(f2(v) if v is not None else "—")
            parts.append(f"{m} {'／'.join(vals)}")
        return ok, "；".join(parts)

    def extra_each(ms, lim):
        ok, parts = True, []
        for m in ms:
            rs = pruns(m)
            if not rs:
                ok = False
            vals = [extra(r) for r in rs]
            if any(v is None or v > lim for v in vals):
                ok = False
            parts.append(f"{m} " + "／".join("—" if v is None else str(v) for v in vals))
        return ok, "；".join(parts)

    ok, txt = per_scrape_each(["gap." + T], 0.8, 2.0)
    out.append(("w12-latch-trx-spaced", ok, txt))
    ok, txt = extra_each([T], 5)
    out.append(("w13-latch-trx-continuous", ok, txt))
    ok, txt = per_scrape_each([E, "gap." + E], 0.8, 2.0)
    out.append(("w14-latch-status", ok, txt))
    ok, txt = extra_each([G, "gap." + G], 2)
    out.append(("w15-latch-global-status", ok, txt))
    three = [E, "gap." + E, "gap." + T]
    ok, parts = True, []
    for m in three:
        rs = pruns(m)
        num = sum(pfs_vals(r)[1] - alone[r["rep"]][1] for r in rs if r["rep"] in alone)
        sc = sum(r["scrapes_during"] for r in rs)
        v = num / sc / 1e9 if sc and len(rs) == len([r for r in rs if r["rep"] in alone]) and rs else None
        if v is None or not 0.5 <= v <= 3.0:
            ok = False
        parts.append(f"{m} {f2(v) if v is not None else '—'} 毫秒")
    out.append(("w16-latch-wait-per-scrape", ok, "；".join(parts)))
    ok, parts = True, []
    for m in three:
        rs = pruns(m)
        vals = [pfs_vals(r)[2] / 1e9 for r in rs]
        if not rs or any(v < 0.5 for v in vals):
            ok = False
        parts.append(f"{m} " + "／".join(f2(v) for v in vals) + " 毫秒")
    out.append(("w17-latch-max-wait", ok, "；".join(parts)))
    ok, parts = True, []
    for m in ["alone", G, "gap." + G, T]:
        rs = pruns(m)
        if not rs:
            ok = False
            parts.append(f"{m} —")
            continue
        md = st.median([pfs_vals(r)[2] for r in rs]) / 1e9
        if not md < 0.5:
            ok = False
        parts.append(f"{m} {md:.3f} 毫秒")
    out.append(("w18-latch-max-wait-others", ok, "；".join(parts)))
    return out


def sec_verdict(R, P):
    print("## 假設的判定\n")
    print("判定規則與 run4.py 開頭的假設相同，只用這個目錄的 r16.jsonl 與 pfs.jsonl。「慢的更新」是上界大於 1000 微秒的那幾桶（1000–2000 以上）的筆數，"
          "時鐘跳動的筆不算；「每一回」要 5 回都成立；「5 回合計」是分子、分母各自 5 回相加後再相除；「介於」含兩端；w12 之後只看 pfs 那一段的 L500W50。\n")
    print("| 假設 | 結果 | 數字 |")
    print("|---|---|---|")
    for hid, ok, val in judge(R, P):
        print(f"| {hid} | {'pass' if ok else 'fail'} | {val} |")
    print()


def main():
    d = sys.argv[1]
    R = load(d, "r16")
    P = load(d, "pfs")
    print("# mysqld_exporter 第四輪（R16）：連續抓一個 collector 時每一次更新的延遲\n")
    meta = next((r for r in R if r["kind"] == "meta"), {})
    end = next((r for r in R if r["kind"] == "end"), None)
    pend = next((r for r in P if r["kind"] == "end"), None) if P else None
    print(f"產生自 `{os.path.basename(os.path.normpath(d))}/r16.jsonl`" + ("、`pfs.jsonl`" if P else "") +
          f"；每個「級別 × 做法」{meta.get('reps')} 回；r16 共 {end['elapsed'] if end else '—'} 秒"
          + (f"、pfs 共 {pend['elapsed']} 秒" if pend else "") + "（monotonic）。\n")
    sec_env(R)
    sec_http(R)
    sec_cal(R)
    sec_levels(R, "## R16 級別\n")
    print("## R16 結果\n")
    sec_methods(R)
    sec_prep(R)
    sec_main(R)
    sec_pfs(R, P)
    for fn in sorted(os.listdir(d)):
        if fn.endswith(".jsonl") and "-aborted" in fn:
            ab = load(d, fn[:-6])
            n_ab = sum(1 for r in ab if r["kind"] == "spin")
            print(f"`{fn}` 是同一個目錄裡中斷的那一次（做完 {n_ab} 個迴圈），沒有用在這份摘要的任何表裡；中斷的原因與重跑見 README。\n")
    fails = [r for r in R + (P or []) if r["kind"] == "spin" and r["rc"] != 0]
    print(f"更新迴圈失敗的次數：{len(fails)}。\n")
    if P and any(r["kind"] == "methods" for r in P):
        sec_verdict(R, P)


if __name__ == "__main__":
    main()
