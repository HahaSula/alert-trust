"""只讀 <DIR>/*.jsonl，把結果寫成 Markdown 到 stdout：
  第一輪：python3 summarize.py results   > results/run-YYYYMMDD.md
  第二輪：python3 summarize.py results-2 > results-2/run-YYYYMMDD.md
不帶參數等於 results（第一輪）。兩輪的假設不同，判定各自一份（第一輪的輸出和第一輪交出時相同）。

規則：每個數字都由 jsonl 重算。duration 用 exporter 回報的 mysql_exporter_collector_duration_seconds（毫秒，四捨五入到 0.1），
「中位」是 statistics.median；同一個量寫最小／中位／最大與次數。時間差一律是 monotonic 或 curl 的 time_total。
假設的判定也在這裡算，判定規則寫在每一節的說明裡（與 run.py 開頭的假設相同）。
"""
import json, os, statistics as st
from collections import defaultdict

import sys
OUTDIR = sys.argv[1] if len(sys.argv) > 1 else "results"
RES = os.path.join(os.path.dirname(os.path.abspath(__file__)), OUTDIR)
SIX = ["heartbeat", "global_status", "global_variables", "info_schema.innodb_metrics",
       "info_schema.innodb_trx", "info_schema.processlist"]
OTHERS = SIX[1:]
TABLE3 = ["info_schema.tables", "info_schema.schema_size", "auto_increment.columns"]
COUNTERS = ["Opened_tables", "Opened_table_definitions", "Open_tables", "Table_open_cache_misses",
            "Table_open_cache_overflows", "Handler_read_rnd_next", "Created_tmp_tables", "Created_tmp_disk_tables"]
VERDICT = []


def load(name):
    p = os.path.join(RES, f"{name}.jsonl")
    if not os.path.exists(p):
        return None
    with open(p) as f:
        return [json.loads(l) for l in f if l.strip()]


def ms(v):
    return f"{v * 1000:.1f}"


def mmm(vals, f=ms):
    if not vals:
        return "—"
    return f"{f(min(vals))}／{f(st.median(vals))}／{f(max(vals))}（{len(vals)} 次）"


def sec(v):
    return f"{v:.3f}"


def solo_groups(R, phase=None):
    """phase 下每個 collector 單獨抓的紀錄（保持 collector 的順序）。"""
    g = {}
    for r in R:
        if r["kind"] == "scrape" and len(r["collect"]) == 1 and (phase is None or r["phase"] == phase):
            g.setdefault(r["collect"][0], []).append(r)
    return g


def durs(rs, c):
    return [r["duration"][f"collect.{c}"] for r in rs if f"collect.{c}" in r["duration"]]


def samples(rs):
    return sorted(set(r["samples"] for r in rs))


def sfmt(xs):
    return "／".join(str(x) for x in xs) if xs else "—"


def verdict(hid, ok, note):
    VERDICT.append((hid, "pass" if ok else "fail", note))


def ends(R):
    return next((r["elapsed"] for r in R if r["kind"] == "end"), None)


# ---------- 各輪 ----------

def sec_env(r0, r80):
    print("## 環境\n")
    print("| 項目 | MariaDB（R0–R7） | MySQL（R8） |")
    print("|---|---|---|")
    e1 = next(r for r in r0 if r["kind"] == "env")
    e2 = next((r for r in r80 if r["kind"] == "env"), None) if r80 else None
    print(f"| `SELECT VERSION()` | {e1['version']} | {e2['version'] if e2 else '—'} |")
    keys = sorted(set(e1["variables"]) | set(e2["variables"] if e2 else []))
    for k in keys:
        print(f"| `{k}` | {e1['variables'].get(k, '（沒有這個變數）')} | "
              f"{(e2['variables'].get(k, '（沒有這個變數）') if e2 else '—')} |")
    for ex, b in e1["build_info"].items():
        print(f"| `mysqld_exporter_build_info`（{ex}） | `{b}` | |")
    if e2:
        for ex, b in e2["build_info"].items():
            print(f"| `mysqld_exporter_build_info`（{ex}） | | `{b}` |")
    print()


def sec_lengths(names):
    print("## 每一輪的長度（monotonic）\n")
    print("| 輪次 | 秒 |")
    print("|---|---|")
    for n in names:
        R = load(n)
        if R:
            print(f"| {n} | {ends(R):.1f} |")
    print()


def sec_clock(names):
    print("## 時鐘\n")
    print("這台機器的牆上時鐘會跳。每一次 scrape 同時記 curl 的 `time_total` 與 runner 用 monotonic 量的經過時間（包住整個 curl 行程，"
          "多了起行程的時間）。下表是兩者差超過 0.05 秒的次數；差很多的那幾次，以 monotonic 為準。"
          "heartbeat 的 `SLEEP(秒數)` 本身也有幾次比設定的秒數短（exporter 回報的 heartbeat duration 比 SLEEP 少），見 R4、R5 的表。\n")
    print("| 輪次 | scrape 次數 | time_total − monotonic 的範圍（秒） | 差超過 0.05 秒的次數 |")
    print("|---|---|---|---|")
    for n in names:
        R = load(n)
        if not R:
            continue
        d = [r["time_total"] - r["mono_elapsed"] for r in R if r["kind"] == "scrape"]
        d += [s["time_total"] - s["mono_elapsed"] for r in R if r["kind"] == "concurrent" for s in r["scrapes"]]
        print(f"| {n} | {len(d)} | {min(d):.3f}～{max(d):.3f} | {sum(1 for x in d if abs(x) > 0.05)} |")
    print()


def sec_r0(R, title, db):
    print(f"## {title}\n")
    alls = [r for r in R if r["kind"] == "scrape" and r["phase"] == "all"]
    fails = sorted({k for r in alls for k, v in r["success"].items() if v == 0})
    print(f"不帶 `collect[]` 抓 {len(alls)} 次：HTTP {sfmt(sorted({r['http'] for r in alls}))}；"
          f"`mysql_up` {sfmt(sorted({int(r['mysql_up']) for r in alls if r['mysql_up'] is not None}))}；"
          f"`collector_success` 的 collector 數 {sfmt(sorted({len(r['success']) for r in alls}))}；"
          f"time_total {mmm([r['time_total'] for r in alls], sec)} 秒；sample 數 {sfmt(samples(alls))}；"
          f"`collector_success` 是 0 的：{', '.join(f'`{f}`' for f in fails) or '沒有'}。\n")
    g = solo_groups(R, "solo")
    logs = {r["collector"]: r["errors"] for r in R if r["kind"] == "log" and r["phase"] == "solo"}
    print("每個 collector 單獨抓（`collect[]=<名稱>`）各 5 次。duration 是毫秒，最小／中位／最大。\n")
    print(f"| {db} | collector | `collector_success`（5 次） | sample 數 | duration（ms） | exporter log 的錯誤（第一行） |")
    print("|---|---|---|---|---|---|")
    for c, rs in g.items():
        sc = [r["success"].get(f"collect.{c}") for r in rs]
        sc_s = "／".join("—" if v is None else str(int(v)) for v in sc)
        err = (logs.get(c) or [""])[0]
        err = err.replace("|", "\\|")
        print(f"| {db} | `{c}` | {sc_s} | {sfmt(samples(rs))} | {mmm(durs(rs, c))} | {('`' + err + '`') if err else ''} |")
    print()
    return g, logs, alls


def level_table(R, db):
    g = {T: solo_groups(R, f"T{T}") for T in (50, 500, 2000)}
    cols = list(g[50].keys())
    print("每個 collector 單獨抓 5 次的 duration（ms，最小／中位／最大）與 sample 數。"
          "「增加」= T=2000 的中位數 ≥ T=50 的 3 倍，而且多出 20ms 以上。\n")
    print(f"| {db} | collector | T=50 | T=500 | T=2000 | 中位數 T2000÷T50 | sample 數 T=50／500／2000 | 增加 |")
    print("|---|---|---|---|---|---|---|---|")
    grow, sgrow, med = [], [], {}
    for c in cols:
        m = {T: st.median(durs(g[T][c], c)) if durs(g[T][c], c) else None for T in g}
        med[c] = m
        s = {T: sfmt(samples(g[T][c])) for T in g}
        ratio = (m[2000] / m[50]) if m[50] else None
        inc = m[50] is not None and m[2000] is not None and m[2000] >= 3 * m[50] and m[2000] - m[50] >= 0.020
        if inc:
            grow.append(c)
        s50, s2000 = samples(g[50][c]), samples(g[2000][c])
        if s50 and s2000 and min(s2000) > max(s50):
            sgrow.append(c)
        print(f"| {db} | `{c}` | {mmm(durs(g[50][c], c))} | {mmm(durs(g[500][c], c))} | {mmm(durs(g[2000][c], c))} | "
              f"{ratio:.1f} | {s[50]}／{s[500]}／{s[2000]} | {'是' if inc else '否'} |" if ratio is not None else
              f"| {db} | `{c}` | {mmm(durs(g[50][c], c))} | {mmm(durs(g[500][c], c))} | {mmm(durs(g[2000][c], c))} | — | "
              f"{s[50]}／{s[500]}／{s[2000]} | 否 |")
    print()
    print(f"- {db}：duration 符合「增加」的 collector（{len(grow)} 個）：{', '.join(f'`{c}`' for c in grow) or '沒有'}")
    print(f"- {db}：sample 數 T=2000 比 T=50 多的 collector（{len(sgrow)} 個）：{', '.join(f'`{c}`' for c in sgrow) or '沒有'}\n")
    return g, grow, sgrow, med


def counters_table(R, g, db):
    ctl = defaultdict(list)
    for r in R:
        if r["kind"] == "control":
            ctl[r["phase"]].append(r["counters_delta"])
    print("單獨抓的第 1 次前後各讀一次計數（`docker exec` 的用戶端，不經過 exporter），表中是差值減去「只讀計數本身」的對照"
          "（每一級連讀兩次 × 3 次，取對照差值的中位數）。只列至少一個計數不是 0 的 collector。\n")
    print("| 級 | 只讀計數本身的差值（3 次的中位數） |")
    print("|---|---|")
    base = {}
    for T in (50, 500, 2000):
        rows = ctl[f"T{T}"]
        base[T] = {k: st.median([x[k] for x in rows if x[k] is not None]) if any(x[k] is not None for x in rows) else None
                   for k in COUNTERS}
        print(f"| T={T} | " + "、".join(f"{k} {fmtn(base[T][k])}" for k in COUNTERS) + " |")
    print()
    print(f"| {db} | collector | T | " + " | ".join(f"`{k}`" for k in COUNTERS) + " |")
    print("|---|---|---|" + "---|" * len(COUNTERS))
    net = {}
    for c in g[50]:
        for T in (50, 500, 2000):
            r = next(x for x in g[T][c] if x.get("rep") == 1 and "counters_delta" in x)
            d = {k: (r["counters_delta"][k] - base[T][k]) if r["counters_delta"][k] is not None and base[T][k] is not None
                 else None for k in COUNTERS}
            net[(c, T)] = d
        if any(v for T in (50, 500, 2000) for v in net[(c, T)].values()):
            for T in (50, 500, 2000):
                print(f"| {db} | `{c}` | {T} | " + " | ".join(fmtn(net[(c, T)][k]) for k in COUNTERS) + " |")
    print()
    return net


def fmtn(v):
    if v is None:
        return "—"
    return str(int(v)) if float(v).is_integer() else f"{v:.1f}"


def all_table(R, db):
    print("全部一起抓（不帶 `collect[]`）各 5 次：\n")
    print(f"| {db} | T | HTTP | time_total（秒） | sample 數 | `collector_success` 是 0 的數目 |")
    print("|---|---|---|---|---|---|")
    for T in (50, 500, 2000):
        rs = [r for r in R if r["kind"] == "scrape" and r["phase"] == f"T{T}-all"]
        print(f"| {db} | {T} | {sfmt(sorted({r['http'] for r in rs}))} | {mmm([r['time_total'] for r in rs], sec)} | "
              f"{sfmt(samples(rs))} | {sfmt(sorted({sum(1 for v in r['success'].values() if v == 0) for r in rs}))} |")
    print()


def sec_r1(R, title, db):
    print(f"## {title}\n")
    for r in R:
        if r["kind"] == "cond" and "tables_in_db" in r:
            print(f"- {r['phase']}：資料庫裡 `lab%` 的表 {r['tables_in_db']} 張；建表 {r['create_s']} 秒、"
                  f"每張表各 `SELECT COUNT(*)` 一次 {r['count_s']} 秒（monotonic）。")
    print()
    g, grow, sgrow, med = level_table(R, db)
    net = counters_table(R, g, db)
    all_table(R, db)
    return g, grow, sgrow, med, net


def compare_phase(R, p0, p1, db, label0, label1, mult, add_s):
    g0, g1 = solo_groups(R, p0), solo_groups(R, p1)
    print(f"| {db} | collector | {label0} duration（ms） | {label1} duration（ms） | 中位數比 | sample 數 {label0}→{label1} | 增加 |")
    print("|---|---|---|---|---|---|---|")
    grow, sgrow = [], []
    for c in g0:
        a, b = durs(g0[c], c), durs(g1[c], c)
        ma, mb = (st.median(a) if a else None), (st.median(b) if b else None)
        inc = ma is not None and mb is not None and mb >= mult * ma and mb - ma >= add_s
        if inc:
            grow.append(c)
        s0, s1 = samples(g0[c]), samples(g1[c])
        if s0 and s1 and min(s1) > max(s0):
            sgrow.append((c, max(s0), min(s1)))
        ratio = f"{mb / ma:.1f}" if ma and mb is not None else "—"
        print(f"| {db} | `{c}` | {mmm(a)} | {mmm(b)} | {ratio} | {sfmt(s0)}→{sfmt(s1)} | {'是' if inc else '否'} |")
    print()
    return grow, sgrow


def sec_r2(R):
    print("## R2 連線數（MariaDB，T=2000）\n")
    for r in R:
        if r["kind"] == "cond":
            extra = {k: r[k] for k in ("threads_connected", "load_conns", "open_s", "release_s") if k in r}
            print(f"- {r['phase']}：`{r['status']}` {extra if extra else ''}")
    print("\n「增加」= 約 200 條連線時的中位數 ≥ 開連線前的 2 倍，而且多出 5ms 以上。\n")
    grow, sgrow = compare_phase(R, "base", "load", "R2", "開連線前", "約 200 條連線", 2, 0.005)
    print(f"- R2：duration 符合「增加」的 collector：{', '.join(f'`{c}`' for c in grow) or '沒有'}")
    print(f"- R2：sample 數增加的 collector：{', '.join(f'`{c}`（{a}→{b}）' for c, a, b in sgrow) or '沒有'}\n")
    return grow


def sec_r3(R):
    print("## R3 帳號數（MariaDB，T=2000）\n")
    for r in R:
        if r["kind"] == "cond":
            print(f"- {r['phase']}：`mysql.user` 有 {r['mysql_user_rows']} 列")
    print("\n「增加」= 建 500 個帳號後的中位數 ≥ 建帳號前的 2 倍，而且多出 5ms 以上。\n")
    grow, sgrow = compare_phase(R, "base", "users", "R3", "建帳號前", "500 個帳號", 2, 0.005)
    print(f"- R3：duration 符合「增加」的 collector：{', '.join(f'`{c}`' for c in grow) or '沒有'}")
    print(f"- R3：sample 數增加的 collector：{', '.join(f'`{c}`（{a}→{b}）' for c, a, b in sgrow) or '沒有'}\n")
    return grow, sgrow


def sec_r4(R):
    print("## R4 兩條連線怎麼疊（MariaDB，六個 collector，每種 10 次）\n")
    print("「其他五個」是 heartbeat 以外的五個。「最慢」是這次回應裡 `collect.*` duration 的最大值，「相加」是六個 `collect.*` duration 的總和"
          "（都不含 `connection`）。秒數都是 3 位小數。\n")
    print("| R4 | SLEEP | 連線池 | 其他五個的 duration（秒，50 個值） | 其他五個至少一個 ≥ 2.5 秒的次數 | heartbeat duration（秒） | "
          "time_total（秒） | monotonic（秒） | time_total − 最慢（秒） | time_total − 相加（秒） | `connection`（秒） |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    res = {}
    for secs in (0, 3):
        for ex in ("ex-pool1", "ex-all", "ex-pool4"):
            rs = [r for r in R if r["kind"] == "scrape" and r["phase"] == f"sleep{secs}" and r["exporter"] == ex]
            oth = [r["duration"][f"collect.{c}"] for r in rs for c in OTHERS]
            hit = sum(1 for r in rs if any(r["duration"][f"collect.{c}"] >= 2.5 for c in OTHERS))
            hb = [r["duration"]["collect.heartbeat"] for r in rs]
            tt = [r["time_total"] for r in rs]
            dmax = [r["time_total"] - max(v for k, v in r["duration"].items() if k != "connection") for r in rs]
            dsum = [r["time_total"] - sum(v for k, v in r["duration"].items() if k != "connection") for r in rs]
            conn = [r["duration"]["connection"] for r in rs]
            pool = rs[0]["pool"]
            res[(secs, pool)] = dict(oth=oth, hit=hit, n=len(rs), dmax=dmax, conn=conn)
            print(f"| R4 | {secs} | {pool} | {mmm(oth, sec)} | {hit}／{len(rs)} | {mmm(hb, sec)} | {mmm(tt, sec)} | {mmm([r['mono_elapsed'] for r in rs], sec)} | "
                  f"{mmm(dmax, sec)} | {mmm(dsum, sec)} | {mmm(conn, sec)} |")
    print()
    # 連線池 1、SLEEP 3：每一次的其他五個
    print("連線池 1 條、SLEEP 3 秒時每一次的六個 duration（秒）：\n")
    print("| 次 | " + " | ".join(f"`{c}`" for c in SIX) + " | time_total |")
    print("|---|" + "---|" * (len(SIX) + 1))
    for r in [r for r in R if r["kind"] == "scrape" and r["phase"] == "sleep3" and r["exporter"] == "ex-pool1"]:
        print(f"| {r['rep']} | " + " | ".join(sec(r["duration"][f"collect.{c}"]) for c in SIX) + f" | {sec(r['time_total'])} |")
    print()
    return res


def sec_r5(R):
    print("## R5 期限（MariaDB，ex-all，heartbeat SLEEP 8 秒，六個 collector）\n")
    out = {}
    for ph, label in (("a", "(a) 標頭 3"), ("b", "(b) 不帶標頭"), ("c", "(c) 標頭 3、`--timeout-offset=3`")):
        rs = [r for r in R if r["kind"] == "scrape" and r["phase"] == ph]
        out[ph] = rs
        print(f"### {label}\n")
        print("| R5 | 次 | HTTP | time_total（秒） | monotonic（秒） | `mysql_up` | heartbeat success／duration（秒） | 其他五個 success | 其他五個 duration 最大（秒） | 其他五個的 metric 都在 |")
        print("|---|---|---|---|---|---|---|---|---|---|")
        for r in rs:
            fam = set(r.get("families", []))
            present = all(any(f.startswith(p) for f in fam) for p in
                          ("mysql_global_status_", "mysql_global_variables_", "mysql_info_schema_innodb_metrics_"))
            hb_s = r["success"].get("collect.heartbeat")
            hb_d = r["duration"].get("collect.heartbeat")
            os_ = "／".join(str(int(r["success"][f"collect.{c}"])) for c in OTHERS if f"collect.{c}" in r["success"])
            om = max(r["duration"][f"collect.{c}"] for c in OTHERS if f"collect.{c}" in r["duration"])
            print(f"| R5{ph} | {r['rep']} | {r['http']} | {sec(r['time_total'])} | {sec(r['mono_elapsed'])} | {fmtn(r['mysql_up'])} | "
                  f"{fmtn(hb_s)}／{sec(hb_d) if hb_d is not None else '—'} | {os_} | {sec(om)} | {'是' if present else '否'} |")
        print()
        if ph == "a":
            print("回應之後每次用 `docker exec` 讀 `information_schema.processlist`（exporter 帳號），"
                  "「還在跑」是 info 含 heartbeat 的列數；時間從請求開始算（monotonic）。\n")
            print("| R5a | 次 | 回應後第一次讀到（秒） | 那時 heartbeat 查詢還在跑 | 那時的 command／time／state | 最後一次還在跑（秒） | 第一次讀不到（秒） |")
            print("|---|---|---|---|---|---|---|")
            for r in rs:
                s = r["processlist_after"]
                first = s[0]
                hbrow = [x for x in first["exporter_rows"] if "heartbeat" in x[4]]
                last_run = max((x["t"] for x in s if x["hb_running"]), default=None)
                gone = next((x["t"] for x in s if not x["hb_running"]), None)
                desc = "；".join(f"{x[1]}／{x[2]}／{x[3]}" for x in hbrow) or "—"
                print(f"| R5a | {r['rep']} | {sec(first['t'])} | {'是' if first['hb_running'] else '否'} | {desc} | "
                      f"{sec(last_run) if last_run is not None else '—'} | {sec(gone) if gone is not None else '—'} |")
            print()
            logs = sorted({l for r in rs for l in r.get("log", [])})
            print("這 5 次 exporter log 裡不是 INFO 的行（去重）：\n")
            for l in logs:
                print(f"- `{l}`")
            if not logs:
                print("- 沒有")
            print()
        if ph == "c":
            logs = sorted({l for r in rs for l in r.get("log", [])})
            print("這 5 次 exporter log 的行（去重、去掉 time=）：\n")
            for l in logs:
                print(f"- `{l}`")
            if not logs:
                print("- 沒有")
            print()
    return out


def sec_r6(R):
    print("## R6 `collect[]` 怎麼篩（MariaDB，各 5 次）\n")
    print("| R6 | 情況 | exporter | `collect[]` | `collector_success` 的 collector label（5 次相同時只列一次） |")
    print("|---|---|---|---|---|")
    sets = {}
    for ph in ("none-all", "a", "b", "none-default", "c", "d"):
        rs = [r for r in R if r["kind"] == "scrape" and r["phase"] == ph]
        ss = {tuple(sorted(r["success"])) for r in rs}
        sets[ph] = ss
        if len(ss) == 1:
            s = list(ss)[0]
            txt = f"{len(s)} 個：" + ", ".join(f"`{x}`" for x in s) if len(s) <= 6 else f"{len(s)} 個（名單同 R0 的 38 個）"
        else:
            txt = f"5 次不一樣：{[len(x) for x in ss]}"
        print(f"| R6 | {ph} | {rs[0]['exporter']} | {', '.join(rs[0]['collect']) or '（不帶）'} | {txt} |")
    print()
    eq = lambda a, b: sets[a] == sets[b]
    print(f"- R6 (b) 與不帶參數的 label 集合相同：{'是' if eq('b', 'none-all') else '否'}")
    print(f"- R6 (c) 與 ex-default 不帶參數的 label 集合相同：{'是' if eq('c', 'none-default') else '否'}\n")
    return sets


def sec_r7(R):
    print("## R7 同時抓兩次（MariaDB，heartbeat SLEEP 5 秒，六個 collector）\n")
    print("每 0.5 秒（monotonic 排程，太晚的格子跳過）用 `docker exec` 數 `information_schema.processlist` 裡 exporter 帳號的連線。\n")
    print("| R7 | exporter（連線池） | 次 | 兩個請求開始的間隔（秒） | 讀了幾次 | 連線數最大值 | 兩個請求的 time_total（秒） |")
    print("|---|---|---|---|---|---|---|")
    res = defaultdict(list)
    for r in R:
        if r["kind"] == "concurrent":
            res[r["exporter"]].append(r["max_conns"])
            print(f"| R7 | {r['exporter']}（{r['scrapes'][0]['pool']}） | {r['rep']} | {sec(r['start_gap'])} | {len(r['ticks'])} | "
                  f"{r['max_conns']} | {'、'.join(sec(s['time_total']) for s in r['scrapes'])} |")
    print()
    for ex, v in res.items():
        print(f"- R7：{ex} 的連線數最大值 {sfmt(v)}（{len(v)} 次）")
    print()
    return res


def main1():
    r0, r1, r2, r3, r4, r5, r6, r7 = (load(n) for n in ("r0", "r1", "r2", "r3", "r4", "r5", "r6", "r7"))
    r80, r81 = load("r8-r0"), load("r8-r1")
    print("# exp-mysql-collectors 結果\n")
    print("`python3 run.py all` 之後 `python3 summarize.py > results/run-YYYYMMDD.md`。原始取樣：`results/*.jsonl`（一次 scrape 一行）。"
          "duration 是 exporter 回報的 `mysql_exporter_collector_duration_seconds`；time_total 是 curl 的 `%{time_total}`；"
          "其他秒數是 monotonic 相減。sample 數扣掉 `mysql_exporter_*`、`mysql_up`、`go_*`、`process_*`、`promhttp_*`、`mysqld_exporter_*`。"
          "沒有另外說時，請求都帶 `X-Prometheus-Scrape-Timeout-Seconds: 10`。\n")
    sec_env(r0, r80)
    sec_lengths(["r0", "r1", "r2", "r3", "r4", "r5", "r6", "r7", "r8-r0", "r8-r1"])
    sec_clock(["r0", "r1", "r2", "r3", "r4", "r5", "r6", "r7", "r8-r0", "r8-r1"])
    g0, logs0, alls0 = sec_r0(r0, "R0 起始狀態（MariaDB 11.4）", "R0")
    _, grow1, sgrow1, med1, net1 = sec_r1(r1, "R1 表的數量（MariaDB 11.4）", "R1")
    grow2 = sec_r2(r2)
    grow3, sgrow3 = sec_r3(r3)
    res4 = sec_r4(r4)
    res5 = sec_r5(r5)
    sets6 = sec_r6(r6)
    res7 = sec_r7(r7)
    grow8 = med8 = None
    if r80:
        sec_r0(r80, "R8 起始狀態（MySQL 8.4.7）", "R8-R0")
    if r81:
        _, grow8, sgrow8, med8, _ = sec_r1(r81, "R8 表的數量（MySQL 8.4.7）", "R8-R1")

    # ---------- 假設 ----------
    two = ["info_schema.innodb_tablespaces", "perf_schema.replication_applier_status_by_worker"]
    ok0 = (all(r["http"] == 200 and r["mysql_up"] == 1 for r in alls0) and
           all(all(r["success"].get(f"collect.{c}") == 0 for r in g0[c]) for c in two) and
           all(any("Unknown column" in e for e in logs0.get(c, [])) for c in two))
    st0 = "；".join(f"{c} success {sfmt(sorted({int(r['success'][f'collect.{c}']) for r in g0[c]}))}" for c in two)
    verdict("H0 r0-mariadb", ok0, f"全部抓 HTTP {sfmt(sorted({r['http'] for r in alls0}))}、mysql_up "
            f"{sfmt(sorted({int(r['mysql_up']) for r in alls0}))}；{st0}")
    verdict("H1 r1-duration-tables", sorted(grow1) == sorted(TABLE3),
            f"符合增加定義的：{', '.join(grow1) or '沒有'}")
    exp2 = {"info_schema.tables", "auto_increment.columns", "perf_schema.tableiowaits", "perf_schema.indexiowaits",
            "perf_schema.tablelocks", "perf_schema.file_instances", "info_schema.tablestats", "perf_schema.eventsstatements"}
    verdict("H2 r1-samples-tables", set(sgrow1) == exp2, f"sample 數增加的：{', '.join(sgrow1) or '沒有'}")
    if med8:
        ok3 = set(TABLE3) <= set(grow8) and all(med8[c][2000] < med1[c][2000] for c in TABLE3)
        verdict("H3 r8-mysql", ok3, "MySQL 符合增加定義的：" + (", ".join(grow8) or "沒有") + "；T=2000 中位數 MySQL／MariaDB（ms）："
                + "、".join(f"{c} {ms(med8[c][2000])}／{ms(med1[c][2000])}" for c in TABLE3))
    verdict("H4 r2-connections", sorted(grow2) == sorted(["info_schema.processlist", "sys.user_summary"]),
            f"符合增加定義的：{', '.join(grow2) or '沒有'}")
    ok5 = [c for c, a, b in sgrow3] == ["mysql.user"] and sgrow3[0][2] - sgrow3[0][1] >= 2000 and not grow3
    verdict("H5 r3-accounts", ok5, f"sample 數增加的：{', '.join(f'{c}（{a}→{b}）' for c, a, b in sgrow3) or '沒有'}；"
            f"duration 符合增加定義的：{', '.join(grow3) or '沒有'}")
    p1s3, p1s0 = res4[(3, 1)], res4[(0, 1)]
    verdict("H6 r4-wait-included", p1s3["hit"] >= 5 and max(p1s0["oth"]) < 0.5,
            f"連線池 1、SLEEP 3：其他五個至少一個 ≥ 2.5 秒 {p1s3['hit']}／{p1s3['n']} 次；SLEEP 0：其他五個最大 {sec(max(p1s0['oth']))} 秒")
    ok7 = (max(res4[(3, 2)]["oth"]) < 0.5 and max(res4[(3, 4)]["oth"]) < 0.5 and
           all(0 <= d <= 0.3 for v in res4.values() for d in v["dmax"]) and all(c < 0.1 for v in res4.values() for c in v["conn"]))
    verdict("H7 r4-pool2", ok7, f"SLEEP 3 其他五個最大：連線池 2 {sec(max(res4[(3, 2)]['oth']))} 秒、連線池 4 {sec(max(res4[(3, 4)]['oth']))} 秒；"
            f"time_total − 最慢 {sec(min(d for v in res4.values() for d in v['dmax']))}～{sec(max(d for v in res4.values() for d in v['dmax']))} 秒；"
            f"connection 最大 {sec(max(c for v in res4.values() for c in v['conn']))} 秒")
    a = res5["a"]
    ok8 = all(2.7 <= r["time_total"] <= 3.5 and r["http"] == 200 and r["mysql_up"] == 1 and
              r["success"].get("collect.heartbeat") == 0 and all(r["success"].get(f"collect.{c}") == 1 for c in OTHERS) and
              r["processlist_after"][0]["hb_running"] > 0 and
              (next((x["t"] for x in r["processlist_after"] if not x["hb_running"]), 0) or 0) >= 7.5 for r in a)
    gone = [next((x["t"] for x in r["processlist_after"] if not x["hb_running"]), None) for r in a]
    verdict("H8 r5a-deadline", ok8, f"time_total {mmm([r['time_total'] for r in a], sec)} 秒；HTTP {sfmt(sorted({r['http'] for r in a}))}；"
            f"heartbeat success {sfmt(sorted({fmtn(r['success'].get('collect.heartbeat')) for r in a}))}；"
            f"回應後第一次讀到時查詢還在跑 {sum(1 for r in a if r['processlist_after'][0]['hb_running'])}／{len(a)} 次；"
            f"第一次讀不到（從請求開始）{'、'.join(sec(g) if g is not None else '—' for g in gone)} 秒")
    b, c = res5["b"], res5["c"]
    logc = " ".join(l for r in c for l in r.get("log", []))
    ok9 = (all(r["time_total"] >= 7.9 and r["success"].get("collect.heartbeat") == 1 for r in b) and
           all(r["time_total"] >= 7.9 for r in c) and "offset" in logc.lower() and "level=ERROR" in logc)
    verdict("H9 r5bc-no-deadline", ok9, f"不帶標頭 time_total {mmm([r['time_total'] for r in b], sec)} 秒；"
            f"offset 3 time_total {mmm([r['time_total'] for r in c], sec)} 秒")
    bc = b + c
    gap = [r["mono_elapsed"] - r["duration"]["collect.heartbeat"] for r in bc]
    verdict("H9b r5bc-waits-for-query", all(r["success"].get("collect.heartbeat") == 1 for r in bc) and max(gap) < 0.1,
            f"10 次的 heartbeat success {sfmt(sorted({fmtn(r['success'].get('collect.heartbeat')) for r in bc}))}；"
            f"monotonic − heartbeat duration {sec(min(gap))}～{sec(max(gap))} 秒；heartbeat duration {mmm([r['duration']['collect.heartbeat'] for r in bc], sec)} 秒")
    one = lambda ph: list(sets6[ph])[0] if len(sets6[ph]) == 1 else None
    ok10 = (one("a") == ("collect.global_status",) and sets6["b"] == sets6["none-all"] and
            sets6["c"] == sets6["none-default"] and one("d") == ("collect.global_status",))
    verdict("H10 r6-collect", ok10, f"(a) {len(one('a') or ())} 個、(b) {len(one('b') or ())} 個（不帶 {len(one('none-all') or ())} 個）、"
            f"(c) {len(one('c') or ())} 個（ex-default 不帶 {len(one('none-default') or ())} 個）、(d) {len(one('d') or ())} 個")
    ok11 = all(v == 4 for v in res7["ex-all"]) and all(v == 8 for v in res7["ex-pool4"])
    verdict("H11 r7-concurrency", ok11, f"ex-all 最大值 {sfmt(res7['ex-all'])}、ex-pool4 最大值 {sfmt(res7['ex-pool4'])}")
    def op(c, T):
        d = net1[(c, T)]
        return max(d["Opened_tables"] or 0, d["Opened_table_definitions"] or 0)
    ps = [c for c in g0 if c.startswith("perf_schema.")]
    ok12 = (all(op(c, 2000) >= 1000 for c in TABLE3) and all(op(c, 50) < 100 for c in TABLE3) and
            all(op(c, 2000) < 10 for c in ps))
    verdict("H12 r1-opened-tables", ok12, "Opened_tables 與 Opened_table_definitions 較大者（扣掉對照）："
            + "、".join(f"{c} T=50 {fmtn(op(c, 50))}／T=2000 {fmtn(op(c, 2000))}" for c in TABLE3)
            + f"；perf_schema.* 在 T=2000 最大 {fmtn(max(op(c, 2000) for c in ps))}")

    print("## 假設的判定\n")
    print("| 假設 | 結果 | 數字 |")
    print("|---|---|---|")
    for h, v, n in VERDICT:
        print(f"| {h} | {v} | {n} |")
    print()


# ====================== 第二輪 ======================

def ctl_base(R):
    """每一級「只讀計數本身」的對照：每個計數取 3 次的中位數。"""
    ctl = defaultdict(list)
    for r in R:
        if r["kind"] == "control":
            ctl[r["phase"]].append(r["counters_delta"])
    return {ph: {k: st.median([x[k] for x in rows if x[k] is not None]) if any(x[k] is not None for x in rows) else None
                 for k in COUNTERS} for ph, rows in ctl.items()}


def net_deltas(R, phase, c, base):
    """phase 下 collector c 每一次單獨抓的計數差值減去對照，依 rep 排。"""
    out = []
    for r in R:
        if r["kind"] == "scrape" and r["phase"] == phase and r["collect"] == [c] and "counters_delta" in r:
            d = {k: (r["counters_delta"][k] - base[phase][k]) if r["counters_delta"][k] is not None and base[phase][k] is not None
                 else None for k in COUNTERS}
            out.append((r["rep"], d))
    return [d for _, d in sorted(out, key=lambda x: x[0])]


def med_d(g, c):
    v = durs(g[c], c)
    return st.median(v) if v else None


def med_s(rs):
    return st.median([r["samples"] for r in rs])


def per_rep_table(R, db, phases, cols, keys):
    base = ctl_base(R)
    print(f"每一次單獨抓前後讀計數的差值，減去同一級「只讀計數本身」的對照（中位數）。依第 1～5 次排列。\n")
    print(f"| {db} | collector | 級 | " + " | ".join(f"`{k}`（第 1～5 次）" for k in keys) + " |")
    print("|---|---|---|" + "---|" * len(keys))
    for c in cols:
        for ph in phases:
            ds = net_deltas(R, ph, c, base)
            if not ds:
                continue
            print(f"| {db} | `{c}` | {ph} | " + " | ".join("／".join(fmtn(d[k]) for d in ds) for k in keys) + " |")
    print()
    return base


def all_mono(R, db, levels=(50, 500, 2000)):
    print("全部一起抓的經過時間（monotonic，秒）：\n")
    print(f"| {db} | T | 經過時間（秒） | sample 數（5 次） |")
    print("|---|---|---|---|")
    out = {}
    for T in levels:
        rs = [r for r in R if r["kind"] == "scrape" and r["phase"] == f"T{T}-all"]
        out[T] = rs
        print(f"| {db} | {T} | {mmm([r['mono_elapsed'] for r in rs], sec)} | {'／'.join(str(r['samples']) for r in rs)} |")
    print()
    return out


def sec_r1c(R):
    print("### R1c 調大 table cache 之後（T=2000）\n")
    for r in R:
        if r["kind"] == "cond" and r["phase"].startswith("T2000c"):
            print(f"- {r['phase']}：" + "；".join(f"{k} `{r[k]}`" for k in ("variables_before", "variables_set", "variables", "warm_s") if k in r))
    print()
    g = solo_groups(R, "T2000c")
    print("| R1c | collector | duration（ms） | sample 數 |")
    print("|---|---|---|---|")
    for c, rs in g.items():
        print(f"| R1c | `{c}` | {mmm(durs(rs, c))} | {sfmt(samples(rs))} |")
    print()
    per_rep_table(R, "R1c", ["T2000c"], list(g), ["Opened_tables", "Opened_table_definitions", "Table_open_cache_overflows"])
    return g


def compare2(R, p0, p1, db, l0, l1):
    g0, g1 = solo_groups(R, p0), solo_groups(R, p1)
    print(f"| {db} | collector | {l0} duration（ms） | {l1} duration（ms） | 中位數比 | 中位數差（ms） | sample 數 {l0}→{l1} |")
    print("|---|---|---|---|---|---|---|")
    for c in g0:
        a, b = durs(g0[c], c), durs(g1[c], c)
        ma, mb = (st.median(a) if a else None), (st.median(b) if b else None)
        ratio = f"{mb / ma:.1f}" if ma and mb is not None else "—"
        diff = ms(mb - ma) if ma is not None and mb is not None else "—"
        print(f"| {db} | `{c}` | {mmm(a)} | {mmm(b)} | {ratio} | {diff} | {sfmt(samples(g0[c]))}→{sfmt(samples(g1[c]))} |")
    print()
    return g0, g1


def sec_r4t(R):
    print("### R4t 兩個慢的（heartbeat SLEEP 3 與 auto_increment.columns，T=2000，每種 10 次）\n")
    four = TWO[2:]
    print("「其餘四個」是 heartbeat 與 auto_increment.columns 以外的四個。秒數 3 位小數。\n")
    print("| R4t | 連線池 | 其餘四個的 duration（秒，40 個值） | 其餘四個至少一個 ≥ 0.3 秒的次數 | heartbeat（秒） | auto_increment.columns（秒） | 經過時間（秒） | `connection`（秒） |")
    print("|---|---|---|---|---|---|---|---|")
    res = {}
    for ex in ("ex-all", "ex-pool4"):
        rs = [r for r in R if r["kind"] == "scrape" and r["phase"] == "two-slow" and r["exporter"] == ex]
        oth = [r["duration"][f"collect.{c}"] for r in rs for c in four]
        hit = sum(1 for r in rs if any(r["duration"][f"collect.{c}"] >= 0.3 for c in four))
        res[ex] = dict(rs=rs, oth=oth, hit=hit)
        print(f"| R4t | {rs[0]['pool']} | {mmm(oth, sec)} | {hit}／{len(rs)} | {mmm([r['duration']['collect.heartbeat'] for r in rs], sec)} | "
              f"{mmm([r['duration']['collect.auto_increment.columns'] for r in rs], sec)} | {mmm([r['mono_elapsed'] for r in rs], sec)} | "
              f"{mmm([r['duration']['connection'] for r in rs], sec)} |")
    print()
    print("連線池 2 條時每一次的六個 duration（秒）：\n")
    print("| 次 | " + " | ".join(f"`{c}`" for c in TWO) + " |")
    print("|---|" + "---|" * len(TWO))
    for r in res["ex-all"]["rs"]:
        print(f"| {r['rep']} | " + " | ".join(sec(r["duration"][f"collect.{c}"]) for c in TWO) + " |")
    print()
    return res


TWO = ["heartbeat", "auto_increment.columns", "global_status", "global_variables",
       "info_schema.innodb_metrics", "info_schema.innodb_trx"]
PREFIX = {"global_status": "mysql_global_status_", "global_variables": "mysql_global_variables_",
          "info_schema.innodb_metrics": "mysql_info_schema_innodb_metrics_",
          "info_schema.innodb_trx": "mysql_info_schema_innodb_trx_",
          "info_schema.processlist": "mysql_info_schema_processlist_"}


def present_five(r):
    fam = r.get("families", [])
    return {c: any(f.startswith(PREFIX[c]) for f in fam) for c in OTHERS}


def gone_t(r):
    return next((x["t"] for x in r["processlist_after"] if not x["hb_running"]), None)


def last_t(r):
    return max((x["t"] for x in r["processlist_after"] if x["hb_running"]), default=None)


def sec_r5_extra(rs_a):
    print("### (a) 其他五個 collector 的 metric 在不在（看 metric 名稱的前綴）\n")
    print("| R5a | 次 | " + " | ".join(f"`{c}`" for c in OTHERS) + " |")
    print("|---|---|" + "---|" * len(OTHERS))
    for r in rs_a:
        p = present_five(r)
        print(f"| R5a | {r['rep']} | " + " | ".join("在" if p[c] else "不在" for c in OTHERS) + " |")
    print()


def sec_r5d(R):
    print("## R5d 被丟下的查詢在算東西（MariaDB，ex-all，heartbeat 用 BENCHMARK，標頭 3）\n")
    cal = next(r for r in R if r["kind"] == "calibrate")
    d = next(r for r in R if r["kind"] == "direct")
    D = st.median(d["runs"])
    print("校正（用戶端直接跑 view 一次，monotonic，含 docker exec）：" + "；".join(f"n={x['n']} {x['s']} 秒" for x in cal["steps"]) + "\n")
    print(f"- R5d：BENCHMARK 次數 {d['n']}；直接跑 3 次 {'、'.join(sec(x) for x in d['runs'])} 秒，中位數 D = {sec(D)} 秒\n")
    rs = [r for r in R if r["kind"] == "scrape" and r["phase"] == "d"]
    print("| R5d | 次 | HTTP | 經過時間（秒） | `mysql_up` | heartbeat success／duration（秒） | 其他五個 success | 回應後第一次讀到時還在 | 最後一次還在（秒） | 第一次讀不到（秒） | 最後一次還在 ÷ D |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rs:
        os_ = "／".join(str(int(r["success"][f"collect.{c}"])) for c in OTHERS)
        lt, gt = last_t(r), gone_t(r)
        print(f"| R5d | {r['rep']} | {r['http']} | {sec(r['mono_elapsed'])} | {fmtn(r['mysql_up'])} | "
              f"{fmtn(r['success'].get('collect.heartbeat'))}／{sec(r['duration']['collect.heartbeat'])} | {os_} | "
              f"{'是' if r['processlist_after'][0]['hb_running'] else '否'} | {sec(lt) if lt is not None else '—'} | "
              f"{sec(gt) if gt is not None else '—'} | {(lt / D):.2f} |" if lt is not None else
              f"| R5d | {r['rep']} | {r['http']} | {sec(r['mono_elapsed'])} | {fmtn(r['mysql_up'])} | "
              f"{fmtn(r['success'].get('collect.heartbeat'))}／{sec(r['duration']['collect.heartbeat'])} | {os_} | 否 | — | "
              f"{sec(gt) if gt is not None else '—'} | — |")
    print()
    logs = sorted({l for r in rs for l in r.get("log", [])})
    print("這 5 次 exporter log 裡不是 INFO 的行（去重）：\n")
    for l in logs:
        print(f"- `{l}`")
    print()
    return D, rs


def sec_r9(R):
    print("## R9 等鎖（MariaDB，另一條連線 LOCK TABLES heartbeat.ctl WRITE，heartbeat 單獨抓，標頭 10）\n")
    for r in R:
        if r["kind"] == "cond":
            print(f"- {r.get('phase', 'start')}：" + "；".join(f"{k} `{r[k]}`" for k in ("holder_id", "variables") if k in r))
    print()
    rs = [r for r in R if r["kind"] == "scrape" and r["phase"] == "lock"]
    print("| R9 | 次 | HTTP | 經過時間（秒） | `mysql_up` | heartbeat success | heartbeat duration（秒） | 這一次開了 general_log |")
    print("|---|---|---|---|---|---|---|---|")
    for r in rs:
        print(f"| R9 | {r['rep']} | {r['http']} | {sec(r['mono_elapsed'])} | {fmtn(r['mysql_up'])} | "
              f"{fmtn(r['success'].get('collect.heartbeat'))} | {sec(r['duration']['collect.heartbeat'])} | "
              f"{'是' if 'general_log_exporter' in r else '否'} |")
    print()
    logs = next((r["errors"] for r in R if r["kind"] == "log" and r["phase"] == "lock"), [])
    print("exporter log 裡 heartbeat 的錯誤（去重）：\n")
    for l in logs:
        print(f"- `{l}`")
    print()
    gl = next((r["general_log_exporter"] for r in rs if "general_log_exporter" in r), [])
    print("general_log 裡 exporter 帳號的連線送的語句（thread_id、command_type、argument）：\n")
    print("| R9 | thread_id | command_type | argument |")
    print("|---|---|---|---|")
    for row in gl:
        print("| R9 | " + " | ".join("`" + x.replace("|", "\\|") + "`" if i == 2 else x for i, x in enumerate(row)) + " |")
    print()
    return rs, logs, gl


def sec_r10(R):
    print("## R10 帳號的連線上限（MariaDB，MAX_USER_CONNECTIONS 3，SLEEP 5，六個 collector）\n")
    for r in R:
        if r["kind"] == "cond":
            print(f"- {r.get('phase', 'start')}：`{r.get('user')}`")
    print()
    print("| R10 | 情況 | exporter（連線池） | 同時請求數 | 次 | 各回應 HTTP | 各回應 `mysql_up` | 各回應 success 是 0 的 collector | 各回應經過時間（秒） | 連線數最大值 |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    res = defaultdict(list)
    for r in R:
        if r["kind"] != "concurrent":
            continue
        res[r["phase"]].append(r)
        z = ["、".join(k.replace("collect.", "") for k, v in sorted(s["success"].items()) if v == 0) or "—" for s in r["scrapes"]]
        print(f"| R10 | {r['phase']} | {r['exporter']}（{r['scrapes'][0]['pool']}） | {r['n_req']} | {r['rep']} | "
              f"{'／'.join(str(s['http']) for s in r['scrapes'])} | {'／'.join(fmtn(s['mysql_up']) for s in r['scrapes'])} | "
              f"{'／'.join(z)} | {'／'.join(sec(s['mono_elapsed']) for s in r['scrapes'])} | {r['max_conns']} |")
    print()
    for ph, rs in res.items():
        lines = []
        for r in rs:
            for l in r.get("log", []):
                if l not in lines:
                    lines.append(l)
        print(f"情況 {ph} 的 exporter log（不是 INFO 的行，5 次去重）：\n")
        for l in lines:
            print(f"- `{l}`")
        if not lines:
            print("- 沒有")
        print()
    return res


def sec_r6b(R):
    print("## R6 `collect[]` 怎麼篩（MariaDB，各 5 次）\n")
    print("| R6 | 情況 | exporter | `collect[]` | `collector_success` 的 collector label（5 次） |")
    print("|---|---|---|---|---|")
    sets = {}
    for ph in ("none-all", "a", "b", "e", "none-default", "c", "d"):
        rs = [r for r in R if r["kind"] == "scrape" and r["phase"] == ph]
        ss = [tuple(sorted(r["success"])) for r in rs]
        sets[ph] = ss
        u = sorted(set(ss))
        txt = "／".join(str(len(x)) for x in ss) + " 個"
        if len(u) == 1 and len(u[0]) <= 6:
            txt += "：" + ", ".join(f"`{x}`" for x in u[0])
        print(f"| R6 | {ph} | {rs[0]['exporter']} | {', '.join(rs[0]['collect']) or '（不帶）'} | {txt} |")
    print()
    print(f"- R6 (b) 5 次的 label 集合都和不帶參數的第 1 次相同：{'是' if all(x == sets['none-all'][0] for x in sets['b']) else '否'}")
    print(f"- R6 (c) 5 次的 label 集合都和 ex-default 不帶參數的第 1 次相同：{'是' if all(x == sets['none-default'][0] for x in sets['c']) else '否'}\n")
    return sets


def main2():
    names = ["r0", "r1", "r2", "r3", "r4", "r5", "r5d", "r6", "r7", "r9", "r10", "r8-r0", "r8-r1"]
    r0, r1, r2, r3, r4, r5, r5d, r6, r7, r9, r10, r80, r81 = (load(n) for n in names)
    print("# exp-mysql-collectors-2 結果（第二輪）\n")
    print("`python3 run.py --out results-2 all` 之後 `python3 summarize.py results-2 > results-2/run-YYYYMMDD.md`。原始取樣：`results-2/*.jsonl`（一次 scrape 一行）。"
          "duration 是 exporter 回報的 `mysql_exporter_collector_duration_seconds`；「經過時間」是 runner 用 monotonic 量的（包住整個 curl 行程）；"
          "time_total 是 curl 的 `%{time_total}`。sample 數扣掉 `mysql_exporter_*`、`mysql_up`、`go_*`、`process_*`、`promhttp_*`、`mysqld_exporter_*`。"
          "沒有另外說時，請求都帶 `X-Prometheus-Scrape-Timeout-Seconds: 10`。計數的差值都減去同一級「只讀計數本身」的對照（3 次的中位數）。\n")
    sec_env(r0, r80)
    sec_lengths(names)
    sec_clock(names)
    g0, logs0, alls0 = sec_r0(r0, "R0 起始狀態（MariaDB 11.4）", "R0")
    gsh = [r for r in r0 if r["kind"] == "scrape" and r["phase"] == "slave_hosts-grant"]
    print("給 exporter 帳號 `REPLICATION MASTER ADMIN` 之後 `slave_hosts` 單獨抓 5 次（之後收回）：\n")
    for r in r0:
        if r["kind"] == "cond" and r.get("phase", "").startswith("slave_hosts"):
            print(f"- {r['phase']}：`{r['grants']}`")
    print(f"- R0 給權限後 `slave_hosts`：collector_success {'／'.join(fmtn(r['success'].get('collect.slave_hosts')) for r in gsh)}；"
          f"sample 數 {sfmt(samples(gsh))}；duration {mmm(durs(gsh, 'slave_hosts'))}\n")
    _, grow1, sgrow1, med1, net1 = sec_r1(r1, "R1 表的數量（MariaDB 11.4）", "R1")
    g1 = {T: solo_groups(r1, f"T{T}") for T in (50, 500, 2000)}
    base1 = per_rep_table(r1, "R1", ["T500", "T2000"], R1C3 + ["info_schema.innodb_tablespaces"],
                          ["Opened_tables", "Opened_table_definitions", "Table_open_cache_overflows"])
    all1 = all_mono(r1, "R1")
    g1c = sec_r1c(r1)
    print("## R2 連線數（MariaDB，T=2000）\n")
    for r in r2:
        if r["kind"] == "cond":
            extra = {k: r[k] for k in ("threads_connected", "load_conns", "open_s", "release_s") if k in r}
            print(f"- {r['phase']}：`{r['status']}` {extra if extra else ''}")
    print()
    g2a, g2b = compare2(r2, "base", "load", "R2", "開連線前", "約 200 條連線")
    tc2 = next(r["threads_connected"] for r in r2 if r["kind"] == "cond" and r["phase"] == "load")
    print("## R3 帳號數（MariaDB，T=2000）\n")
    for r in r3:
        if r["kind"] == "cond":
            print(f"- {r['phase']}：`mysql.user` 有 {r['mysql_user_rows']} 列")
    print()
    g3a, g3b = compare2(r3, "base", "users", "R3", "建帳號前", "500 個帳號")
    res4 = sec_r4(r4)
    res4t = sec_r4t(r4)
    res5 = sec_r5(r5)
    sec_r5_extra(res5["a"])
    D, rs5d = sec_r5d(r5d)
    sets6 = sec_r6b(r6)
    res7 = sec_r7(r7)
    rs9, logs9, gl9 = sec_r9(r9)
    res10 = sec_r10(r10)
    sec_r0(r80, "R8 起始狀態（MySQL 8.4.7）", "R8-R0")
    _, grow8, sgrow8, med8, net8 = sec_r1(r81, "R8 表的數量（MySQL 8.4.7）", "R8-R1")
    base8 = per_rep_table(r81, "R8-R1", ["T2000"], R1C3, ["Opened_tables", "Opened_table_definitions", "Table_open_cache_overflows"])
    all_mono(r81, "R8-R1")

    V = []
    def v(i, ok, note):
        V.append((i, "pass" if ok else "fail", note))
    # ---- a ----
    six = {"collect.engine_tokudb_status", "collect.info_schema.rocksdb_perf_context",
           "collect.perf_schema.replication_applier_status_by_worker", "collect.perf_schema.replication_group_member_stats",
           "collect.perf_schema.replication_group_members", "collect.slave_hosts"}
    zs = [{k for k, x in r["success"].items() if x == 0} for r in alls0]
    v("a1-up-with-failed-collectors", all(r["http"] == 200 and r["mysql_up"] == 1 for r in alls0) and all(z == six for z in zs),
      f"HTTP {sfmt(sorted({r['http'] for r in alls0}))}、mysql_up {sfmt(sorted({fmtn(r['mysql_up']) for r in alls0}))}；"
      f"success 0 的數目 {'／'.join(str(len(z)) for z in zs)}，和那 6 個相同 {sum(1 for z in zs if z == six)}／{len(zs)} 次")
    c = "perf_schema.replication_applier_status_by_worker"
    sc = [r["success"].get(f"collect.{c}") for r in g0[c]]
    v("a2-applier-by-worker-fails", all(x == 0 for x in sc) and any("Unknown column 'WORKER_ID'" in e for e in logs0.get(c, [])),
      f"success {'／'.join(fmtn(x) for x in sc)}；log 含 Unknown column 'WORKER_ID'：{'是' if any(chr(39) + 'WORKER_ID' + chr(39) in e for e in logs0.get(c, [])) else '否'}")
    c = "info_schema.innodb_tablespaces"
    v("a3-innodb-tablespaces-ok", all(r["success"].get(f"collect.{c}") == 1 and r["samples"] > 0 for r in g0[c]),
      f"success {'／'.join(fmtn(r['success'].get(f'collect.{c}')) for r in g0[c])}；sample 數 {sfmt(samples(g0[c]))}")
    c = "slave_hosts"
    e = logs0.get(c, [])
    ok = (all(r["success"].get("collect.slave_hosts") == 0 for r in g0[c]) and any("1227" in x and "REPLICATION MASTER ADMIN" in x for x in e)
          and len(gsh) == 5 and all(r["success"].get("collect.slave_hosts") == 1 for r in gsh))
    v("a4-slave-hosts-needs-grant", ok, f"原本的權限 success {'／'.join(fmtn(r['success'].get('collect.slave_hosts')) for r in g0[c])}（log 含 1227 與 REPLICATION MASTER ADMIN："
      f"{'是' if any('1227' in x and 'REPLICATION MASTER ADMIN' in x for x in e) else '否'}）；給權限後 {'／'.join(fmtn(r['success'].get('collect.slave_hosts')) for r in gsh)}")
    ok, note = True, []
    for c in ("info_schema.query_response_time", "info_schema.replica_host"):
        ok &= all(r["success"].get(f"collect.{c}") == 1 and r["samples"] == 0 for r in g0[c])
        note.append(f"{c} success {'／'.join(fmtn(r['success'].get(f'collect.{c}')) for r in g0[c])}、sample 數 {sfmt(samples(g0[c]))}")
    v("a5-success-without-data", ok, "；".join(note))
    # ---- b ----
    def m(T, c):
        return med_d(g1[T], c)
    ok, note = True, []
    for c in R1C3:
        a, b = m(50, c), m(2000, c)
        ok &= b >= 3 * a and b - a >= 0.020
        note.append(f"{c} {ms(a)}→{ms(b)}ms（{b / a:.1f} 倍）")
    v("b1-info-schema-three-grow", ok, "；".join(note))
    ok, note = True, []
    for c in ("perf_schema.tableiowaits", "perf_schema.indexiowaits", "perf_schema.tablelocks", "perf_schema.file_instances",
              "info_schema.innodb_tablespaces"):
        a, b = m(50, c), m(2000, c)
        ok &= b >= 3 * a and b - a >= 0.010
        note.append(f"{c} {ms(a)}→{ms(b)}ms（{b / a:.1f} 倍）")
    v("b2-per-table-five-grow", ok, "；".join(note))
    ok, note = True, []
    for c in ("global_status", "global_variables", "slave_status", "binlog_size", "info_schema.processlist",
              "info_schema.innodb_metrics", "info_schema.innodb_trx", "engine_innodb_status"):
        dd = m(2000, c) - m(50, c)
        ok &= dd < 0.010
        note.append(f"{c} {ms(dd)}")
    v("b3-status-like-flat", ok, "T=2000 − T=50 的中位數差（ms）：" + "、".join(note))
    top = max(g1[2000], key=lambda c: med_d(g1[2000], c) or 0)
    v("b4-auto-increment-largest", top == "auto_increment.columns" and m(2000, top) >= 0.3,
      f"最大的是 {top}，{ms(m(2000, top))}ms")
    a, b = st.median([r["mono_elapsed"] for r in all1[50]]), st.median([r["mono_elapsed"] for r in all1[2000]])
    v("b5-all-together-time", b >= 5 * a and b >= 1.0, f"經過時間中位數 T=50 {sec(a)} 秒、T=2000 {sec(b)} 秒（{b / a:.1f} 倍）")
    want = {"info_schema.tables": 9750, "info_schema.innodb_tablespaces": 5850, "auto_increment.columns": 3900,
            "perf_schema.tableiowaits": 15600, "perf_schema.indexiowaits": 23400, "perf_schema.tablelocks": 39000}
    got = {c: med_s(g1[2000][c]) - med_s(g1[50][c]) for c in want}
    v("b6-samples-per-table", all(got[c] == want[c] for c in want), "差（sample 數中位數）：" + "、".join(f"{c} {fmtn(got[c])}" for c in want))
    c = "perf_schema.file_instances"
    dd = med_s(g1[2000][c]) - med_s(g1[50][c])
    v("b6f-file-instances-samples", dd >= 15000, f"{c} {fmtn(med_s(g1[50][c]))}→{fmtn(med_s(g1[2000][c]))}，多 {fmtn(dd)}")
    v("b7-all-together-samples", all(r["samples"] < 10000 for r in all1[50]) and all(r["samples"] > 100000 for r in all1[2000]),
      f"T=50 {'／'.join(str(r['samples']) for r in all1[50])}；T=2000 {'／'.join(str(r['samples']) for r in all1[2000])}")
    ot = lambda R, ph, c, base, k: [d[k] for d in net_deltas(R, ph, c, base)]
    x = {(c, T): ot(r1, f"T{T}", c, base1, "Opened_tables") for c in ("info_schema.schema_size", "auto_increment.columns") for T in (500, 2000)}
    v("b8-first-scrape-opens-tables", all(x[(c, 2000)][0] >= 1000 and x[(c, 500)][0] < 100 for c in ("info_schema.schema_size", "auto_increment.columns")),
      "第 1 次的 Opened_tables 差值：" + "、".join(f"{c} T=500 {fmtn(x[(c, 500)][0])}／T=2000 {fmtn(x[(c, 2000)][0])}" for c in ("info_schema.schema_size", "auto_increment.columns")))
    ov = ot(r1, "T2000", "info_schema.schema_size", base1, "Table_open_cache_overflows")
    v("b9-overflows-every-scrape", sum(1 for y in ov if y >= 1000) >= 4, f"schema_size 5 次的 Table_open_cache_overflows 差值 {'／'.join(fmtn(y) for y in ov)}")
    op = ot(r1, "T2000", "info_schema.tables", base1, "Opened_tables")
    v("b9t-tables-reopens-too", sum(1 for y in op if y >= 1000) >= 3, f"info_schema.tables 5 次的 Opened_tables 差值 {'／'.join(fmtn(y) for y in op)}")
    basec = ctl_base(r1)
    ovc = ot(r1, "T2000c", "info_schema.schema_size", basec, "Table_open_cache_overflows")
    v("b10-bigger-cache-no-overflow", len(ovc) == 5 and all(y < 50 for y in ovc), f"R1c schema_size 5 次的 Table_open_cache_overflows 差值 {'／'.join(fmtn(y) for y in ovc)}")
    c = "perf_schema.eventsstatementssum"
    v("b11-statements-sum-grows", m(2000, c) >= 3 * m(50, c), f"{ms(m(50, c))}→{ms(m(2000, c))}ms（{m(2000, c) / m(50, c):.1f} 倍）")
    c = "perf_schema.eventsstatements"
    s500, s2000 = med_s(g1[500][c]), med_s(g1[2000][c])
    v("b12-eventsstatements-capped", s500 == s2000 and s500 > 0, f"sample 數 T=50 {sfmt(samples(g1[50][c]))}、T=500 {sfmt(samples(g1[500][c]))}、T=2000 {sfmt(samples(g1[2000][c]))}")
    # ---- c, d ----
    ma, mb = med_d(g2a, "global_status"), med_d(g2b, "global_status")
    v("c1-global-status-flat-at-200", tc2 >= 200 and mb - ma < 0.005, f"Threads_connected {tc2}；global_status {ms(ma)}→{ms(mb)}ms")
    ma, mb = med_d(g2a, "info_schema.processlist"), med_d(g2b, "info_schema.processlist")
    v("c2-processlist-doubles", mb >= 2 * ma, f"{ms(ma)}→{ms(mb)}ms（{mb / ma:.1f} 倍）")
    ma, mb = med_d(g2a, "sys.user_summary"), med_d(g2b, "sys.user_summary")
    v("c3-user-summary-grows", mb >= 1.5 * ma, f"{ms(ma)}→{ms(mb)}ms（{mb / ma:.1f} 倍）")
    dd = med_s(g3b["mysql.user"]) - med_s(g3a["mysql.user"])
    v("d1-mysql-user-samples", dd == 2000, f"{fmtn(med_s(g3a['mysql.user']))}→{fmtn(med_s(g3b['mysql.user']))}，多 {fmtn(dd)}")
    ma, mb = med_d(g3a, "mysql.user"), med_d(g3b, "mysql.user")
    v("d2-mysql-user-duration", mb >= 3 * ma, f"{ms(ma)}→{ms(mb)}ms（{mb / ma:.1f} 倍）")
    # ---- e ----
    p1s3, p1s0 = res4[(3, 1)], res4[(0, 1)]
    v("e1-pool1-duration-includes-wait", p1s3["hit"] >= 5 and max(p1s0["oth"]) < 0.5,
      f"SLEEP 3：{p1s3['hit']}／{p1s3['n']} 次；SLEEP 0 其他五個最大 {sec(max(p1s0['oth']))} 秒")
    v("e2-pool2-one-slow-no-wait", max(res4[(3, 2)]["oth"]) < 0.5 and max(res4[(3, 4)]["oth"]) < 0.5,
      f"其他五個最大：連線池 2 {sec(max(res4[(3, 2)]['oth']))} 秒、連線池 4 {sec(max(res4[(3, 4)]['oth']))} 秒")
    v("e3-pool2-two-slow-wait", res4t["ex-all"]["hit"] >= 5,
      f"連線池 2：其餘四個至少一個 ≥ 0.3 秒 {res4t['ex-all']['hit']}／10 次；其餘四個最大 {sec(max(res4t['ex-all']['oth']))} 秒")
    v("e4-pool4-two-slow-no-wait", max(res4t["ex-pool4"]["oth"]) < 0.3,
      f"連線池 4：其餘四個最大 {sec(max(res4t['ex-pool4']['oth']))} 秒")
    conns = [r["duration"]["connection"] for r in r4 if r["kind"] == "scrape"]
    v("e5-connection-duration-small", all(x < 0.1 for x in conns), f"{len(conns)} 次的 connection 最大 {sec(max(conns))} 秒")
    # ---- f ----
    a = res5["a"]
    ok = all(2.6 <= r["mono_elapsed"] <= 3.2 and r["http"] == 200 and r["mysql_up"] == 1 and r["success"].get("collect.heartbeat") == 0
             and all(r["success"].get(f"collect.{c}") == 1 for c in OTHERS) for r in a)
    v("f1-deadline-response", ok, f"經過時間 {mmm([r['mono_elapsed'] for r in a], sec)} 秒；HTTP {sfmt(sorted({r['http'] for r in a}))}；"
      f"heartbeat success {sfmt(sorted({fmtn(r['success'].get('collect.heartbeat')) for r in a}))}")
    pres = [present_five(r) for r in a]
    miss = sorted({c for p in pres for c, ok_ in p.items() if not ok_})
    v("f2-deadline-others-present", not miss, f"不在的：{', '.join(miss) or '沒有'}（5 次裡不在的次數：" +
      "、".join(f"{c} {sum(1 for p in pres if not p[c])}" for c in miss) + "）" if miss else "5 次五個都在")
    f3 = [any("scraper=heartbeat" in l and "context deadline exceeded" in l for l in r.get("log", [])) for r in a]
    v("f3-deadline-log", all(f3), f"5 次裡有那一行的次數 {sum(f3)}／5")
    v("f4-sleep-query-still-running", all(r["processlist_after"][0]["hb_running"] > 0 for r in a),
      f"回應後第一次讀到時還在 {sum(1 for r in a if r['processlist_after'][0]['hb_running'])}／5 次")
    gs = [gone_t(r) for r in a]
    v("f5-sleep-query-gone-before-8s", all(g is not None and 4.0 <= g <= 6.5 for g in gs), f"第一次讀不到 {'、'.join(sec(g) if g is not None else '—' for g in gs)} 秒")
    lts = [last_t(r) for r in rs5d]
    ok = D >= 6 and all(r["mono_elapsed"] < 3.2 for r in rs5d) and all(t is not None and t >= 0.8 * D for t in lts)
    v("f6-compute-query-runs-to-end", ok, f"D {sec(D)} 秒；經過時間 {mmm([r['mono_elapsed'] for r in rs5d], sec)} 秒；"
      f"最後一次還在 {'、'.join(sec(t) if t is not None else '—' for t in lts)} 秒（0.8×D = {sec(0.8 * D)}）")
    b = res5["b"]
    gap = [r["mono_elapsed"] - r["duration"]["collect.heartbeat"] for r in b]
    v("f7-no-header-waits", all(r["success"].get("collect.heartbeat") == 1 and r["mono_elapsed"] >= 6 for r in b) and max(gap) < 0.1,
      f"success {'／'.join(fmtn(r['success'].get('collect.heartbeat')) for r in b)}；經過時間 {mmm([r['mono_elapsed'] for r in b], sec)} 秒；"
      f"經過時間 − heartbeat duration {sec(min(gap))}～{sec(max(gap))} 秒")
    cc = res5["c"]
    logc = [l for r in cc for l in r.get("log", [])]
    v("f8-offset-ge-header-waits", all(r["success"].get("collect.heartbeat") == 1 and r["mono_elapsed"] >= 6 for r in cc)
      and any("timeout offset" in l and "level=ERROR" in l for l in logc),
      f"success {'／'.join(fmtn(r['success'].get('collect.heartbeat')) for r in cc)}；經過時間 {mmm([r['mono_elapsed'] for r in cc], sec)} 秒")
    v("f9-lock-wait-two-seconds", len(rs9) == 5 and all(r["success"].get("collect.heartbeat") == 0 and 1.5 <= r["duration"]["collect.heartbeat"] <= 3.5 for r in rs9)
      and any("Lock wait timeout exceeded" in l for l in logs9),
      f"success {'／'.join(fmtn(r['success'].get('collect.heartbeat')) for r in rs9)}；duration {mmm([r['duration']['collect.heartbeat'] for r in rs9], sec)} 秒")
    import re as _re
    hit = [row for row in gl9 if len(row) > 2 and _re.search(r"lock_wait_timeout\s*=\s*'?2'?(\D|$)", row[2])]
    v("f10-lock-wait-set-by-exporter", bool(hit), f"符合的語句 {len(hit)} 條" + (f"，例如 `{hit[0][2]}`" if hit else ""))
    # ---- g ----
    one = ("collect.global_status",)
    v("g1-collect-narrows", all(x == one for x in sets6["a"]), f"{'／'.join(str(len(x)) for x in sets6['a'])} 個")
    v("g2-unknown-name-runs-all", all(x == sets6["none-all"][0] and len(x) == 38 for x in sets6["b"]), f"{'／'.join(str(len(x)) for x in sets6['b'])} 個")
    v("g3-disabled-name-runs-default", all(x == sets6["none-default"][0] and len(x) == 6 for x in sets6["c"]), f"{'／'.join(str(len(x)) for x in sets6['c'])} 個")
    v("g4-mixed-keeps-enabled-only", all(x == one for x in sets6["d"]), f"{'／'.join(str(len(x)) for x in sets6['d'])} 個")
    v("g5-known-plus-unknown", all(x == one for x in sets6["e"]), f"{'／'.join(str(len(x)) for x in sets6['e'])} 個")
    # ---- h ----
    v("h1-two-requests-four-connections", all(x == 4 for x in res7["ex-all"]), f"最大值 {sfmt(res7['ex-all'])}")
    def all_ok(r):
        return all(s["success"].get(f"collect.{c}") == 1 for s in r["scrapes"] for c in SIX)
    def any_zero(r):
        return any(x == 0 for s in r["scrapes"] for x in s["success"].values())
    A, B, C, Dd = res10["a"], res10["b"], res10["c"], res10["d"]
    v("h2-limit3-single-ok", all(all_ok(r) for r in A), f"六個都是 1 的次數 {sum(1 for r in A if all_ok(r))}／{len(A)}")
    v("h3-limit3-two-requests-fail", all(any_zero(r) for r in B), f"有 collector 是 0 的次數 {sum(1 for r in B if any_zero(r))}／{len(B)}")
    v("h4-limit3-two-requests-still-200", all(s["http"] == 200 for r in B for s in r["scrapes"]),
      f"HTTP {sfmt(sorted({s['http'] for r in B for s in r['scrapes']}))}")
    lb = [l for r in B for l in r.get("log", [])]
    v("h5-limit3-log", any("max_user_connections" in l for l in lb), f"含 max_user_connections 的行 {sum(1 for l in set(lb) if 'max_user_connections' in l)} 種")
    h6 = [any_zero(r) or any(s["mysql_up"] == 0 for s in r["scrapes"]) for r in C]
    v("h6-limit3-three-requests-fail", all(h6), f"符合的次數 {sum(h6)}／{len(C)}")
    v("h7-limit3-pool1-two-ok", all(all_ok(r) for r in Dd), f"兩個回應六個都是 1 的次數 {sum(1 for r in Dd if all_ok(r))}／{len(Dd)}")
    # ---- i ----
    alls8 = [r for r in r80 if r["kind"] == "scrape" and r["phase"] == "all"]
    three = {"collect.engine_tokudb_status", "collect.info_schema.rocksdb_perf_context", "collect.slave_hosts"}
    zs8 = [{k for k, x in r["success"].items() if x == 0} for r in alls8]
    v("i1-mysql-up-with-failed-collectors", all(r["http"] == 200 and r["mysql_up"] == 1 for r in alls8) and all(z == three for z in zs8),
      f"success 0 的數目 {'／'.join(str(len(z)) for z in zs8)}，和那 3 個相同 {sum(1 for z in zs8 if z == three)}／{len(zs8)} 次")
    g8 = {T: solo_groups(r81, f"T{T}") for T in (50, 2000)}
    ok, note = True, []
    for c in ("info_schema.tables", "auto_increment.columns"):
        a, b = med_d(g8[50], c), med_d(g8[2000], c)
        ok &= b >= 3 * a and b - a >= 0.020
        note.append(f"{c} {ms(a)}→{ms(b)}ms（{b / a:.1f} 倍）")
    v("i2-mysql-two-grow", ok, "；".join(note))
    a, b = med_d(g8[2000], "auto_increment.columns"), m(2000, "auto_increment.columns")
    v("i3-mysql-auto-increment-slower", a > b, f"MySQL {ms(a)}ms、MariaDB {ms(b)}ms")
    a = med_d(g8[2000], "info_schema.schema_size")
    v("i4-mysql-schema-size-small", a < 0.05, f"{ms(a)}ms")
    o8 = {c: ot(r81, "T2000", c, base8, "Opened_tables")[0] for c in R1C3}
    v("i5-mysql-no-table-opens", all(y < 100 for y in o8.values()), "第 1 次的 Opened_tables 差值：" + "、".join(f"{c} {fmtn(y)}" for c, y in o8.items()))

    print("## 假設的判定\n")
    print("| 假設 | 結果 | 數字 |")
    print("|---|---|---|")
    for h, r, n in V:
        print(f"| {h} | {r} | {n} |")
    print()


R1C3 = ["info_schema.tables", "info_schema.schema_size", "auto_increment.columns"]


if __name__ == "__main__":
    if os.path.basename(OUTDIR.rstrip("/")) == "results":
        main1()
    else:
        main2()
