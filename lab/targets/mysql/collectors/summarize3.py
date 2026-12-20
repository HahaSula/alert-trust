"""第三輪：只讀 <DIR>/*.jsonl，把結果寫成 Markdown 到 stdout：
  python3 summarize3.py results-3 > results-3/run-YYYYMMDD.md
同一份輸入每次產生相同的輸出。目錄名稱以 -pilot 結尾時，開頭註明這是試跑。

規則：每個數字都由 jsonl 重算。duration 用 exporter 回報的 mysql_exporter_collector_duration_seconds（毫秒，四捨五入到 0.1），
「中位」是 statistics.median；同一個量寫最小／中位／最大與次數。時間差一律是 monotonic 或 curl 的 time_total。
bytes 是回應本文的位元組數（gzip 的那一組另有收到的位元組數）。sample 數扣掉的名稱同第二輪。
"""
import json, os, sys, statistics as st

OUTDIR = sys.argv[1] if len(sys.argv) > 1 else "results-3"
RES = os.path.join(os.path.dirname(os.path.abspath(__file__)), OUTDIR)
EIGHT = ["info_schema.tables", "info_schema.schema_size", "auto_increment.columns", "info_schema.innodb_tablespaces",
         "perf_schema.tableiowaits", "perf_schema.indexiowaits", "perf_schema.tablelocks", "perf_schema.file_instances"]
SIX_LOCK = ["info_schema.innodb_trx", "engine_innodb_status", "global_status", "info_schema.processlist",
            "sys.user_summary", "info_schema.innodb_metrics"]
BINLOG3 = ["binlog_size", "global_status", "slave_status", "perf_schema.file_instances"]
SPIN_METHODS = ["alone", "engine_innodb_status", "info_schema.innodb_trx", "global_status"]
MiB = 1024 * 1024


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


def mib(v):
    return "—" if v is None else f"{v / MiB:.1f}"


def sfmt(xs):
    return "／".join(str(x) for x in xs) if xs else "—"


def scrapes(R, phase, collect=None):
    return [r for r in R if r["kind"] == "scrape" and r["phase"] == phase and (collect is None or r["collect"] == collect)]


def durs(rs, c):
    return [r["duration"][f"collect.{c}"] for r in rs if f"collect.{c}" in r["duration"]]


def succs(rs, c):
    return sorted(set(r["success"].get(f"collect.{c}") for r in rs), key=str)


def uniq(rs, k):
    return sorted(set(r.get(k) for r in rs), key=str)


def med(xs):
    xs = [x for x in xs if x is not None]
    return st.median(xs) if xs else None


def conds(R):
    return {r["phase"]: r for r in R if r["kind"] == "cond" and "phase" in r}


# ---------- 共通 ----------

def sec_env(rounds):
    print("## 環境\n")
    envs = []
    for name in ("r13", "r14", "r15"):
        R = rounds.get(name)
        e = next((r for r in R if r["kind"] == "env"), None) if R else None
        if e:
            envs.append(e)
    if not envs:
        print("（沒有資料）\n")
        return
    print("| 項目 | " + " | ".join(f"{e['env']}（{e['db_service']}，{e['compose']}）" for e in envs) + " |")
    print("|---|" + "---|" * len(envs))
    print("| `SELECT VERSION()` | " + " | ".join(e["version"] for e in envs) + " |")
    keys = sorted(set(k for e in envs for k in e["variables"]))
    for k in keys:
        print(f"| `{k}` | " + " | ".join(str(e["variables"].get(k, "（沒有）")) for e in envs) + " |")
    print("| exporter 帳號的權限 | " + " | ".join("<br>".join(f"`{g[0]}`" for g in e["grants"]) for e in envs) + " |")
    print("| `mysqld_exporter_build_info` | " + " | ".join(f"`{e['build_info']}`" for e in envs) + " |")
    print()


def sec_len(rounds):
    print("## 每一輪的長度（monotonic）\n")
    print("| 輪次 | 秒 | 每個量的次數 |")
    print("|---|---|---|")
    for name, R in rounds.items():
        end = next((r["elapsed"] for r in R if r["kind"] == "end"), None)
        reps = next((r["reps"] for r in R if r["kind"] == "meta"), None)
        print(f"| {name} | {end if end is not None else '（沒有跑完）'} | {reps} |")
    print()


def sec_clock(rounds):
    print("## 時鐘\n")
    print("每一次 scrape 同時記 curl 的 `time_total` 與 runner 用 monotonic 量的經過時間（包住整個 curl 行程）。"
          "差很多的那幾次，以 monotonic 為準。\n")
    print("| 輪次 | scrape 次數 | time_total − monotonic 的範圍（秒） | 差超過 0.05 秒的次數 |")
    print("|---|---|---|---|")
    for name, R in rounds.items():
        rs = [r for r in R if r["kind"] == "scrape"]
        if not rs:
            continue
        d = [r["time_total"] - r["mono_elapsed"] for r in rs]
        print(f"| {name} | {len(rs)} | {min(d):.3f}～{max(d):.3f} | {sum(1 for x in d if abs(x) > 0.05)} |")
    print()


def solo_table(R, phases, collectors):
    """collector × 階段：duration 最小／中位／最大、sample 數、bytes 中位、collector_success。"""
    print("| collector | " + " | ".join(phases) + " |")
    print("|---|" + "---|" * len(phases))
    for c in collectors:
        cells = []
        for p in phases:
            rs = scrapes(R, p, [c])
            if not rs:
                cells.append("—")
                continue
            cells.append(f"{mmm(durs(rs, c))}<br>sample {sfmt(uniq(rs, 'samples'))}<br>"
                         f"bytes {med([r['bytes'] for r in rs]):.0f}<br>success {sfmt(succs(rs, c))}")
        print(f"| `{c}` | " + " | ".join(cells) + " |")
    print()


def together_table(R, phases, label="all"):
    print("| 階段 | 經過時間（秒，最小／中位／最大） | HTTP | mysql_up | sample 數 | bytes | collector_success 是 0 的 |")
    print("|---|---|---|---|---|---|---|")
    for p in phases:
        rs = scrapes(R, f"{p}-{label}")
        if not rs:
            continue
        zero = sorted(set(k.replace("collect.", "") for r in rs for k, v in r["success"].items() if v == 0))
        print(f"| {p} | {mmm([r['mono_elapsed'] for r in rs], lambda v: f'{v:.3f}')} | {sfmt(uniq(rs, 'http'))} | "
              f"{sfmt(uniq(rs, 'mysql_up'))} | {sfmt(uniq(rs, 'samples'))} | {sfmt(uniq(rs, 'bytes'))} | "
              f"{', '.join(zero) or '（沒有）'} |")
    print()


def sec_logs(rounds):
    print("## exporter log 的錯誤（同一行錯誤只列一次，後面是出現在哪些輪次與階段）\n")
    seen = {}
    for name, R in rounds.items():
        for r in R:
            if r["kind"] == "log":
                for e in r["errors"]:
                    where = f"{name} {r['phase']}"
                    seen.setdefault(e, [])
                    if where not in seen[e]:
                        seen[e].append(where)
    if not seen:
        print("（沒有）\n")
        return
    for e, where in seen.items():
        print(f"- `{e[:400]}`")
        print(f"  - {'、'.join(where)}")
    print()


# ---------- R13 ----------

def sec_r13(R):
    print("## R13 表的樣子（A）\n")
    print("四個階段累加：P0 還沒建表 → P1 加 100 張 `shp_plain`（1 個主鍵＋1 個索引）→ P2 加 100 張 `shp_idx`"
          "（1 個主鍵＋5 個索引）→ P3 加 50 張 `shp_part`（同 plain，`PARTITION BY HASH(id) PARTITIONS 8`）。"
          "每建完一批，USE 那個 schema 後每張表 SELECT COUNT(*) 一次。\n")
    C = conds(R)
    phases = ["P0", "P1", "P2", "P3"]
    print("| 階段 | shp 表數 | 分區數 | 索引數 | 建表（秒） | COUNT（秒） |")
    print("|---|---|---|---|---|---|")
    for p in phases:
        c = C.get(p, {})
        print(f"| {p} | {c.get('tables_in_db', '—')} | {c.get('partitions_in_db', '—')} | {c.get('indexes_in_db', '—')} | "
              f"{c.get('create_s', '—')} | {c.get('count_s', '—')} |")
    print()
    print("### 單獨抓（duration 毫秒 最小／中位／最大；sample 數；bytes 中位；collector_success）\n")
    solo_table(R, phases, EIGHT)
    print("### 每多一張表，多幾個 sample（相鄰兩階段 sample 數中位的差 ÷ 張數）\n")
    print("| collector | plain（P1−P0)/100 | idx（P2−P1)/100 | part（P3−P2)/50 |")
    print("|---|---|---|---|")
    for c in EIGHT:
        s = [med([r["samples"] for r in scrapes(R, p, [c])]) for p in phases]
        if None in s:
            print(f"| `{c}` | — | — | — |")
            continue
        print(f"| `{c}` | {(s[1] - s[0]) / 100:g} | {(s[2] - s[1]) / 100:g} | {(s[3] - s[2]) / 50:g} |")
    print()
    print("### 全部一起（不帶 collect[]）\n")
    together_table(R, phases)


# ---------- R12 ----------

def sec_r12(R):
    print("## R12 資料量（A，接在 R13 後面）\n")
    print("D0 是 R13 結束時（250 張，全空）；D1 是 `shp_plain` 前 10 張各灌 200,000 列；D2 再把其餘 90 張各灌 1,000 列。"
          "灌資料只用一條連線、一張接一張，之後每張 ANALYZE TABLE、SELECT COUNT(*) 各一次。\n")
    C = conds(R)
    phases = ["D0", "D1", "D2"]
    print("| 狀態 | shp_plain 總列數 | shp_plain DATA_LENGTH | shp_plain INDEX_LENGTH | 全部 shp_* DATA＋INDEX | 灌資料（秒） | ANALYZE（秒） | COUNT（秒） | 資料庫容器 memory.current（MiB） |")
    print("|---|---|---|---|---|---|---|---|---|")
    for p in phases:
        c = C.get(p)
        if not c:
            continue
        sz = c["sizes"]
        pl = sz.get("shp_plain", {})
        tot = sum(v["data_length"] + v["index_length"] for v in sz.values())
        ld = c.get("load") or {}
        mem = list(c["mem"].values())[0]["memory.current"]
        print(f"| {p} | {c['plain_rows']} | {pl.get('data_length')} | {pl.get('index_length')} | {tot} | "
              f"{ld.get('insert_s', '—')} | {ld.get('analyze_s', '—')} | {c['count_s']} | {mib(mem)} |")
    print()
    print("### 單獨抓\n")
    solo_table(R, phases, EIGHT)
    print("### 全部一起\n")
    together_table(R, phases)


# ---------- R11 ----------

def sec_r11(R, B):
    print("## R11 交易與鎖（A，接在 R12 後面）\n")
    print("L0 沒有額外的連線；L100、L500 是各自 BEGIN 後 UPDATE `lk.t` 自己那一列、然後閒著的連線；"
          "L500W50 再加 50 條等編號 1 那一列的連線（`innodb_lock_wait_timeout` 3600）。用戶端都在 `cli` 容器裡，用 TCP 連資料庫。\n")
    C = conds(R)
    levels = ["L0", "L100", "L500", "L500W50", "L500W50-end"]
    print("| 級別 | 狀態對嗎 | innodb_trx（依 trx_state） | Threads_connected | Innodb_row_lock_current_waits | work 帳號連線 | 用戶端 SHOW ENGINE INNODB STATUS 的長度（bytes） | 其中的 History list length | cli memory.current（MiB） | 資料庫 memory.current（MiB） |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for lv in levels:
        c = C.get(lv)
        if not c:
            continue
        db = [k for k in c["mem"] if k != "cli"][0]
        trx = "、".join(f"{k} {v}" for k, v in sorted(c["innodb_trx_by_state"].items())) or "（沒有）"
        print(f"| {lv} | {c['ok']} | {trx} | {c['status']['Threads_connected']} | "
              f"{c['status']['Innodb_row_lock_current_waits']} | {c['work_conns']} | {c['engine_status_bytes']} | {c.get('history_list_length', '—')} | "
              f"{mib(c['mem']['cli']['memory.current'])} | {mib(c['mem'][db]['memory.current'])} |")
    print()
    phases = levels[:4]
    print("### 單獨抓\n")
    solo_table(R, phases, SIX_LOCK)
    print("### 全部一起\n")
    together_table(R, phases)
    print("### 單獨抓的回應裡記下的 series（第 1 次）\n")
    print("每格是 series 的條數；條數 ≤ 12 的列出名稱、label 與值。\n")
    groups = [("info_schema.innodb_trx", "mysql_info_schema_innodb_trx_"), ("engine_innodb_status", "mysql_engine_innodb_"),
              ("info_schema.processlist", "mysql_info_schema_processlist_"), ("global_status", "mysql_global_status_")]
    for lv in phases:
        print(f"**{lv}**\n")
        for c, pre in groups:
            rs = [r for r in scrapes(R, lv, [c]) if r.get("rep") == 1]
            if not rs:
                continue
            ser = [s for s in rs[0].get("series", []) if s[0].startswith(pre)]
            print(f"- `{c}`：{len(ser)} 條")
            if len(ser) <= 12:
                for n, lab, v in ser:
                    print(f"  - `{n}{lab}` = {v:g}")
            elif c == "info_schema.processlist":
                tot = {}
                for n, lab, v in ser:
                    tot[n] = tot.get(n, 0) + v
                for n in sorted(tot):
                    print(f"  - `{n}` 加總 = {tot[n]:g}")
        print()
    if not B:
        return
    print("## R11b 連續抓會不會拖慢更新迴圈\n")
    print("更新迴圈是 `cli` 裡 `CALL lk.spin(n)`（n 次 autocommit 的 UPDATE `lk.w`），經過時間是 runner 用 monotonic 包住整個 "
          "`docker exec` 的時間。alone 以外的三種，是迴圈開始前 0.5 秒起一個執行緒連續單獨抓那個 collector（一個做完才下一個），"
          "迴圈結束就停；「抓取次數」只算在迴圈的時間內完成的。\n")
    cal = next((r for r in B if r["kind"] == "calibrate"), None)
    if cal:
        tries = "；".join(f"n={t['n']} 三次 {sfmt(t['runs'])} 秒" for t in cal.get("tries", []))
        print(f"校正：n = {cal['n']}；單次調整 " + "、".join(f"n={s['n']} {s['s']} 秒" for s in cal["steps"]) +
              f"；三次一組 {tries}；用的 n 的三次 {sfmt(cal['runs'])} 秒"
              f"{'（n 到了上限 100,000 還不到 2.0 秒）' if cal.get('capped') else ''}。\n")
    sp = [r for r in B if r["kind"] == "spin"]
    print("| 級別 | 做法 | 迴圈經過時間（秒，每回） | 中位 | 迴圈內完成的抓取（每回） | 這些抓取的 duration 中位（毫秒，每回） | 最大（毫秒，每回） |")
    print("|---|---|---|---|---|---|---|")
    for lv in ("L0", "L500W50"):
        for m in SPIN_METHODS:
            rs = [r for r in sp if r["level"] == lv and r["method"] == m]
            if not rs:
                continue
            dm, dx = [], []
            for r in rs:
                d = [x["dur"] for x in r["scrapes"] if r["loop_start"] <= x["e"] <= r["loop_end"] and x["dur"] is not None]
                dm.append(ms(st.median(d)) if d else "—")
                dx.append(ms(max(d)) if d else "—")
            print(f"| {lv} | {m} | {sfmt([r['loop_s'] for r in rs])} | {st.median([r['loop_s'] for r in rs]):.3f} | "
                  f"{sfmt([r['scrapes_during'] for r in rs])} | {sfmt(dm)} | {sfmt(dx)} |")
    bad = [r for r in sp if r["rc"] != 0]
    print(f"\n更新迴圈失敗的次數：{len(bad)}。\n")
    if any("after" in r for r in sp):
        print("每一回之後（下一回開始前）讀的資料庫容器 memory.current 與 History list length：\n")
        print("| 級別 | 回 | 做法 | 資料庫 memory.current（MiB） | History list length |")
        print("|---|---|---|---|---|")
        for r in sp:
            a = r.get("after") or {}
            print(f"| {r['level']} | {r['rep']} | {r['method']} | {mib((a.get('db_mem') or {}).get('memory.current'))} | "
                  f"{a.get('history_list_length', '—')} |")
        print()


# ---------- R14 ----------

def sec_r14(R):
    print("## R14 binlog 檔數（B）\n")
    C = conds(R)
    phases = [p for p in ("start", "start-grant", "F100", "F1000") if p in C or scrapes(R, p)]
    print("| 級別 | SHOW BINARY LOGS 的列數 | FLUSH 花的時間（秒） |")
    print("|---|---|---|")
    for p in phases:
        c = C.get(p, {})
        print(f"| {p} | {c.get('show_binary_logs_rows', '—')} | {c.get('flush_s', '—')} |")
    print()
    print("### 回應裡的 binlog 值（binlog_size 單獨抓與全部一起，每次）\n")
    print("| 級別 | 抓法 | mysql_binlog_files | mysql_binlog_size_bytes | mysql_binlog_file_number |")
    print("|---|---|---|---|---|")
    for p in phases:
        for label, rs in (("binlog_size 單獨", scrapes(R, p, ["binlog_size"])), ("全部一起", scrapes(R, f"{p}-all"))):
            vals = {}
            for r in rs:
                for n, lab, v in r.get("series", []):
                    vals.setdefault(n, []).append(f"{v:g}")
            if rs:
                print(f"| {p} | {label} | {sfmt(vals.get('mysql_binlog_files', []))} | "
                      f"{sfmt(vals.get('mysql_binlog_size_bytes', []))} | {sfmt(vals.get('mysql_binlog_file_number', []))} |")
    print()
    print("### 單獨抓\n")
    solo_table(R, phases, BINLOG3)
    print("### 全部一起\n")
    together_table(R, phases)


# ---------- R15 ----------

def sec_r15(R):
    print("## R15 回應大小與 exporter 的記憶體（C）\n")
    print("表照 R1（50、500、2000 張，累加）。每一級先重啟 ex-all，單獨抓一次 global_variables 當起點，"
          "再全部一起抓（不壓縮），再全部一起抓（帶 `Accept-Encoding: gzip`），再八個各單獨抓。\n")
    C = conds(R)
    levels = [p for p in ("T50", "T500", "T2000") if p in C]
    print("### 全部一起的大小\n")
    print("| 級別 | 表數 | sample 數 | bytes（不壓縮） | 每個 sample 平均 bytes | gzip 收到的 bytes | gzip 解開後的 bytes | gzip 的 sample 數 | Content-Encoding |")
    print("|---|---|---|---|---|---|---|---|---|")
    for p in levels:
        a = scrapes(R, f"{p}-all")
        g = scrapes(R, f"{p}-gzip")
        sm = med([r["samples"] for r in a])
        by = med([r["bytes"] for r in a])
        print(f"| {p} | {C[p]['tables_in_db']} | {sfmt(uniq(a, 'samples'))} | {sfmt(uniq(a, 'bytes'))} | "
              f"{by / sm:.1f} | {sfmt(uniq(g, 'bytes_wire'))} | {sfmt(uniq(g, 'bytes'))} | {sfmt(uniq(g, 'samples'))} | "
              f"{sfmt(uniq(g, 'content_encoding'))} |")
    print()
    print("### 每一次之後的 RSS、heap，與相鄰兩次回應的差\n")
    print("差是這一次回應裡的值減上一次回應裡的值（同一級、依順序）：`process_cpu_seconds_total` 的差是兩次回應之間用的 CPU 秒，"
          "`go_memstats_alloc_bytes_total` 的差是兩次回應之間配置的位元組。這幾個值是在組這一次回應時讀的，"
          "所以「全部一起 #1 減起點」主要是起點那一次（只抓 global_variables）的量，"
          "從「全部一起 #2」起，差主要是前一次全部一起的量。RSS 與 heap 也是組回應時讀的值。\n")
    print("| 級別 | 這一次 | 經過時間（秒） | RSS（MiB） | heap_inuse（MiB） | CPU 秒的差 | alloc 的差（MiB） |")
    print("|---|---|---|---|---|---|---|")
    for p in levels:
        seq = [r for r in R if r["kind"] == "scrape" and r["phase"] in (f"{p}-start", f"{p}-all", f"{p}-gzip")]
        prev = None
        for r in seq:
            tag = f"{r['phase'].split('-', 1)[1]} #{r.get('rep', 1)}"
            dc = da = "—"
            if prev is not None and r["process_cpu_seconds_total"] is not None and prev["process_cpu_seconds_total"] is not None:
                dc = f"{r['process_cpu_seconds_total'] - prev['process_cpu_seconds_total']:.2f}"
            if prev is not None and r["go_memstats_alloc_bytes_total"] is not None and prev["go_memstats_alloc_bytes_total"] is not None:
                da = mib(r["go_memstats_alloc_bytes_total"] - prev["go_memstats_alloc_bytes_total"])
            print(f"| {p} | {tag} | {r['mono_elapsed']:.3f} | {mib(r['process_resident_memory_bytes'])} | "
                  f"{mib(r['go_memstats_heap_inuse_bytes'])} | {dc} | {da} |")
            prev = r
    print()
    print("### 八個各單獨抓的 bytes（中位）與 sample 數\n")
    print("| collector | " + " | ".join(levels) + " |")
    print("|---|" + "---|" * len(levels))
    for c in EIGHT:
        cells = []
        for p in levels:
            rs = scrapes(R, p, [c])
            cells.append(f"{med([r['bytes'] for r in rs]):.0f}（sample {sfmt(uniq(rs, 'samples'))}）" if rs else "—")
        print(f"| `{c}` | " + " | ".join(cells) + " |")
    print()
    print("### 容器的記憶體\n")
    print("| 級別 | 重啟後 memory.current（MiB） | 重啟後 memory.peak（MiB） | 這一級結束 memory.current（MiB） | 這一級結束 memory.peak（MiB） | docker stats |")
    print("|---|---|---|---|---|---|")
    M = {r["phase"]: r for r in R if r["kind"] == "mem"}
    for p in levels:
        a = C[p].get("mem_after_restart", {})
        m = M.get(p, {})
        ds = "；".join(f"{v['mem_usage']}" for v in m.get("docker_stats", {}).values())
        print(f"| {p} | {mib(a.get('memory.current'))} | {mib(a.get('memory.peak'))} | "
              f"{mib(m.get('cgroup', {}).get('memory.current'))} | {mib(m.get('cgroup', {}).get('memory.peak'))} | {ds} |")
    print()


# ---------- 假設的判定（規則與 run3.py 開頭的假設相同） ----------

VERDICT = []


def verdict(hid, ok, note):
    VERDICT.append((hid, "pass" if ok else "fail", note))


def bysrep(rs):
    return sorted(rs, key=lambda r: r.get("rep", 0))


def svals(R, phase, c):
    """單獨抓 c 在 phase 的 sample 數（依 rep）。"""
    return [r["samples"] for r in bysrep(scrapes(R, phase, [c]))]


def one(xs):
    """5 次全部一樣時回傳那個值，否則 None。"""
    return xs[0] if xs and len(set(xs)) == 1 else None


def mdur(R, phase, c):
    d = durs(scrapes(R, phase, [c]), c)
    return st.median(d) * 1000 if d else None


def f1(v):
    return "—" if v is None else f"{v:.1f}"


def per_table(R, pa, pb, c, n):
    """(pb 的 sample 數 − pa 的 sample 數) ÷ n；任一階段 5 次不全同時回傳 None 與說明。"""
    a, b = svals(R, pa, c), svals(R, pb, c)
    if one(a) is None or one(b) is None:
        return None, f"{c} {pa} {sfmt(a)}、{pb} {sfmt(b)}（5 次不全同）"
    d = (one(b) - one(a)) / n
    return d, f"{c} {d:g}"


def exact_per_table(hid, R, pa, pb, n, exp):
    ok, notes = True, []
    for c, e in exp:
        d, note = per_table(R, pa, pb, c, n)
        notes.append(note)
        ok = ok and d is not None and d == e
    verdict(hid, ok, "、".join(notes))


def judge_r13(R):
    exact_per_table("s1-plain-per-table", R, "P0", "P1", 100,
                    [("info_schema.tables", 5), ("info_schema.innodb_tablespaces", 3), ("auto_increment.columns", 2),
                     ("perf_schema.tableiowaits", 8), ("perf_schema.indexiowaits", 12), ("perf_schema.tablelocks", 20)])
    exact_per_table("s2-index-count", R, "P1", "P2", 100, [("perf_schema.indexiowaits", 36)])
    exact_per_table("s3-index-others-same", R, "P1", "P2", 100,
                    [("info_schema.tables", 5), ("info_schema.innodb_tablespaces", 3), ("auto_increment.columns", 2),
                     ("perf_schema.tableiowaits", 8), ("perf_schema.tablelocks", 20)])
    exact_per_table("s4-partition-tablespaces", R, "P2", "P3", 50, [("info_schema.innodb_tablespaces", 24)])
    d, note = per_table(R, "P2", "P3", "perf_schema.file_instances", 50)
    verdict("s5-partition-file-instances", d is not None and d >= 36, note)
    exact_per_table("s6-partition-others-same", R, "P2", "P3", 50,
                    [("info_schema.tables", 5), ("auto_increment.columns", 2), ("perf_schema.tableiowaits", 8),
                     ("perf_schema.indexiowaits", 12), ("perf_schema.tablelocks", 20)])
    d, note = per_table(R, "P0", "P1", "perf_schema.file_instances", 100)
    verdict("s7-plain-file-instances", d is not None and 8 <= d <= 9, note)
    ok, notes = True, []
    for pa, pb in (("P0", "P1"), ("P1", "P2"), ("P2", "P3")):
        d, note = per_table(R, pa, pb, "info_schema.schema_size", 1)
        ok = ok and d == 1
        notes.append(f"{pa}→{pb} " + (f"{d:+g}" if d is not None else note))
    verdict("s8-schema-size-per-schema", ok, "info_schema.schema_size " + "、".join(notes))


def judge_r12(R):
    C = conds(R)
    r1, r2 = C["D1"]["plain_rows"], C["D2"]["plain_rows"]
    verdict("d1-rows-loaded", r1 == 2000000 and r2 == 2090000, f"D1 {r1}、D2 {r2}")
    seven = ["info_schema.tables", "info_schema.schema_size", "info_schema.innodb_tablespaces", "perf_schema.tableiowaits",
             "perf_schema.indexiowaits", "perf_schema.tablelocks", "perf_schema.file_instances"]
    ok, notes = True, []
    for c in seven:
        m = [mdur(R, p, c) for p in ("D0", "D1", "D2")]
        ok = ok and m[1] - m[0] < 5 and m[2] - m[0] < 5
        notes.append(f"{c} {f1(m[0])}／{f1(m[1])}／{f1(m[2])}ms")
    verdict("d2-seven-flat", ok, "D0／D1／D2：" + "、".join(notes))
    m = [mdur(R, p, "auto_increment.columns") for p in ("D0", "D1", "D2")]
    verdict("d3-auto-increment-flat", m[1] - m[0] < 15 and m[2] - m[0] < 15,
            f"auto_increment.columns D0／D1／D2 {f1(m[0])}／{f1(m[1])}／{f1(m[2])}ms")
    e = [st.median([r["mono_elapsed"] for r in scrapes(R, f"{p}-all")]) for p in ("D0", "D1", "D2")]
    verdict("d4-all-together-flat", e[1] - e[0] < 0.05 and e[2] - e[0] < 0.05,
            f"經過時間中位數 D0／D1／D2 {e[0]:.3f}／{e[1]:.3f}／{e[2]:.3f} 秒")
    ok, notes = True, []
    for c in ["info_schema.tables", "info_schema.schema_size", "auto_increment.columns", "info_schema.innodb_tablespaces"]:
        allv = [x for p in ("D0", "D1", "D2") for x in svals(R, p, c)]
        ok = ok and len(allv) == 15 and len(set(allv)) == 1
        notes.append(f"{c} {sfmt(sorted(set(allv)))}")
    verdict("d5-samples-same", ok, "、".join(notes))
    a, b, c = (one(svals(R, p, "perf_schema.indexiowaits")) for p in ("D0", "D1", "D2"))
    if None in (a, b, c):
        verdict("d6-index-none-row", False, "perf_schema.indexiowaits 有階段 5 次不全同："
                + "；".join(f"{p} {sfmt(svals(R, p, 'perf_schema.indexiowaits'))}" for p in ("D0", "D1", "D2")))
    else:
        verdict("d6-index-none-row", 80 <= b - a <= 95 and 720 <= c - b <= 735,
                f"perf_schema.indexiowaits D0 {a}、D1 {b}（+{b - a}）、D2 {c}（+{c - b}）")


def series_vals(R, phase, c, name, lab=None):
    out = []
    for r in bysrep(scrapes(R, phase, [c])):
        v = [s[2] for s in r.get("series", []) if s[0] == name and (lab is None or s[1] == lab)]
        out.append(v[0] if v else None)
    return out


def g(v):
    return "—" if v is None else f"{v:g}"


def judge_r11(R, B):
    C = conds(R)
    L = ["L0", "L100", "L500", "L500W50"]
    T = "info_schema.innodb_trx"
    sv = {lv: svals(R, lv, T) for lv in L}
    exp = {"L0": 0, "L100": 2, "L500": 2, "L500W50": 4}
    verdict("t1-trx-samples", all(len(sv[lv]) == 5 and set(sv[lv]) == {exp[lv]} for lv in L),
            "、".join(f"{lv} {sfmt(sv[lv])}" for lv in L))
    nm = "mysql_info_schema_innodb_trx_transactions"
    run = {lv: series_vals(R, lv, T, nm, '{state="RUNNING"}') for lv in ("L100", "L500", "L500W50")}
    lw = series_vals(R, "L500W50", T, nm, '{state="LOCK WAIT"}')
    ok = (run["L100"] == [100] * 5 and run["L500"] == [500] * 5 and run["L500W50"] == [500] * 5 and lw == [50] * 5)
    verdict("t2-trx-counts", ok, "RUNNING " + "、".join(f"{lv} {sfmt([g(x) for x in run[lv]])}" for lv in run)
            + f"；LOCK WAIT L500W50 {sfmt([g(x) for x in lw])}")
    m = {lv: mdur(R, lv, T) for lv in L}
    verdict("t3-trx-duration-small", all(m[lv] < 10 for lv in L), "、".join(f"{lv} {f1(m[lv])}ms" for lv in L))
    verdict("t4-trx-duration-grows", m["L500W50"] >= 2 * m["L0"],
            f"L0 {f1(m['L0'])}ms、L500W50 {f1(m['L500W50'])}ms（{m['L500W50'] / m['L0']:.1f} 倍）")
    E = "engine_innodb_status"
    m = {lv: mdur(R, lv, E) for lv in L}
    verdict("t5-status-grows", m["L500"] >= 10 * m["L0"] and m["L500"] - m["L0"] >= 3,
            f"L0 {f1(m['L0'])}ms、L500 {f1(m['L500'])}ms（{m['L500'] / m['L0']:.1f} 倍，多 {m['L500'] - m['L0']:.1f}ms）")
    verdict("t6-status-per-trx", m["L500"] >= 2 * m["L100"],
            f"L100 {f1(m['L100'])}ms、L500 {f1(m['L500'])}ms（{m['L500'] / m['L100']:.1f} 倍）")
    es = {lv: svals(R, lv, E) for lv in L}
    verdict("t7-status-one-sample", all(len(es[lv]) == 5 and set(es[lv]) == {1} for lv in L),
            "、".join(f"{lv} {sfmt(es[lv])}" for lv in L))
    d = [x * 1000 for x in durs(bysrep(scrapes(R, "L500W50", [E])), E)]
    verdict("t8-status-under-50ms", len(d) == 5 and max(d) < 50, "L500W50 " + "／".join(f"{x:.1f}" for x in d) + "ms")
    b0, b5 = C["L0"]["engine_status_bytes"], C["L500"]["engine_status_bytes"]
    verdict("t9-status-text-grows", b0 < 5000 and b5 >= 80000, f"L0 {b0} 位元組、L500 {b5} 位元組")
    P = "info_schema.processlist"
    m = {lv: mdur(R, lv, P) for lv in L}
    verdict("t10-processlist-grows", m["L500"] >= 3 * m["L0"] and m["L500"] - m["L0"] >= 2,
            f"L0 {f1(m['L0'])}ms、L500 {f1(m['L500'])}ms（{m['L500'] / m['L0']:.1f} 倍，多 {m['L500'] - m['L0']:.1f}ms）")
    a, b = svals(R, "L100", P), svals(R, "L500", P)
    verdict("t11-processlist-samples", len(a) == 5 and len(b) == 5 and len(set(a + b)) == 1,
            f"L100 {sfmt(a)}、L500 {sfmt(b)}")
    U = "sys.user_summary"
    m = {lv: mdur(R, lv, U) for lv in L}
    verdict("t12-user-summary-grows", m["L500"] >= 3 * m["L0"] and m["L500"] - m["L0"] >= 5,
            f"L0 {f1(m['L0'])}ms、L500 {f1(m['L500'])}ms（{m['L500'] / m['L0']:.1f} 倍，多 {m['L500'] - m['L0']:.1f}ms）")
    G = "global_status"
    m = {lv: mdur(R, lv, G) for lv in L}
    verdict("t13-global-status-small", m["L500W50"] - m["L0"] < 10,
            f"L0 {f1(m['L0'])}ms、L500W50 {f1(m['L500W50'])}ms（多 {m['L500W50'] - m['L0']:.1f}ms）")
    I = "info_schema.innodb_metrics"
    m = {lv: mdur(R, lv, I) for lv in L}
    verdict("t14-innodb-metrics-flat", max(m.values()) - min(m.values()) < 2,
            "、".join(f"{lv} {f1(m[lv])}ms" for lv in L) + f"（差 {max(m.values()) - min(m.values()):.1f}ms）")
    w5 = series_vals(R, "L500", G, "mysql_global_status_innodb_row_lock_current_waits")
    w50 = series_vals(R, "L500W50", G, "mysql_global_status_innodb_row_lock_current_waits")
    verdict("t15-row-lock-waits-visible", w5 == [0] * 5 and w50 == [50] * 5,
            f"L500 {sfmt([g(x) for x in w5])}、L500W50 {sfmt([g(x) for x in w50])}")
    e0 = st.median([r["mono_elapsed"] for r in scrapes(R, "L0-all")])
    e5 = st.median([r["mono_elapsed"] for r in scrapes(R, "L500W50-all")])
    verdict("t16-all-together", e5 - e0 < 0.15, f"L0 {e0:.3f} 秒、L500W50 {e5:.3f} 秒（多 {(e5 - e0) * 1000:.0f}ms）")
    if not B:
        return
    sp = [r for r in B if r["kind"] == "spin"]
    cal = next(r for r in B if r["kind"] == "calibrate")
    n = cal["n"]

    def med_loop(lv, mth):
        return st.median([r["loop_s"] for r in sp if r["level"] == lv and r["method"] == mth])

    al = med_loop("L0", "alone")
    others = {mth: med_loop("L0", mth) for mth in SPIN_METHODS[1:]}
    verdict("u1-scraping-costs-without-trx", all(v >= 1.08 * al for v in others.values()),
            f"L0 alone {al:.3f} 秒；" + "、".join(f"{k} {v:.3f} 秒（+{(v / al - 1) * 100:.1f}%）" for k, v in others.items()))
    e, gs = others["engine_innodb_status"], others["global_status"]
    verdict("u2-status-like-control-at-l0", abs(e - gs) / gs < 0.08,
            f"L0 engine_innodb_status {e:.3f} 秒、global_status {gs:.3f} 秒（差 {(e / gs - 1) * 100:+.1f}%）")
    e, t, gs = (med_loop("L500W50", k) for k in ("engine_innodb_status", "info_schema.innodb_trx", "global_status"))
    verdict("u3-status-slower-with-trx", e >= 1.05 * gs,
            f"L500W50 engine_innodb_status {e:.3f} 秒、global_status {gs:.3f} 秒（{(e / gs - 1) * 100:+.1f}%）")
    verdict("u4-trx-like-control-with-trx", t < 1.05 * gs,
            f"L500W50 info_schema.innodb_trx {t:.3f} 秒、global_status {gs:.3f} 秒（{(t / gs - 1) * 100:+.1f}%）")
    cnt = st.median([r["scrapes_during"] for r in sp if r["level"] == "L500W50" and r["method"] == "engine_innodb_status"])
    per = (e - gs) / cnt * 1000
    verdict("u5-stall-per-scrape", per < 10, f"({e:.3f} − {gs:.3f}) 秒 ÷ {cnt:g} 次 = {per:.2f}ms")
    dd = [x["dur"] * 1000 for r in sp if r["level"] == "L500W50" and r["method"] == "engine_innodb_status"
          for x in r["scrapes"] if x["dur"] is not None]
    nodur = sum(1 for r in sp if r["level"] == "L500W50" and r["method"] == "engine_innodb_status"
                for x in r["scrapes"] if x["dur"] is None)
    verdict("u6-status-duration-under-loop", bool(dd) and max(dd) < 100 and nodur == 0,
            f"{len(dd)} 次抓取，最大 {max(dd):.1f}ms" + (f"，另有 {nodur} 次沒有 duration" if nodur else ""))
    k5 = sum(1 for r in sp if r["level"] == "L500W50")
    h0, h1 = C["L500W50"]["history_list_length"], C["L500W50-end"]["history_list_length"]
    verdict("u7-history-not-purged", h1 - h0 >= 0.99 * k5 * n,
            f"History list length {h0}→{h1}（+{h1 - h0}）；更新次數 {k5}×{n} = {k5 * n}（{(h1 - h0) / (k5 * n) * 100:.2f}%）")
    k0 = sum(1 for r in sp if r["level"] == "L0")
    h = C["L100"]["history_list_length"]
    verdict("u8-history-purged-without-trx", h < 0.10 * k0 * n,
            f"L100 的 History list length {h}；L0 的更新次數 {k0}×{n} = {k0 * n}（{h / (k0 * n) * 100:.2f}%）")


def judge_r14(R):
    B = "binlog_size"
    ph = ["start", "F100", "F1000"]
    sv = {p: svals(R, p, B) for p in ph}
    verdict("l1-binlog-samples-fixed", all(len(sv[p]) == 5 and set(sv[p]) == {3} for p in ph),
            "、".join(f"{p} {sfmt(sv[p])}" for p in ph))
    f1_, f2_ = series_vals(R, "F100", B, "mysql_binlog_files"), series_vals(R, "F1000", B, "mysql_binlog_files")
    verdict("l2-binlog-files-value", f1_ == [100] * 5 and f2_ == [1000] * 5,
            f"F100 {sfmt([g(x) for x in f1_])}、F1000 {sfmt([g(x) for x in f2_])}")
    m = {p: mdur(R, p, B) for p in ph}
    verdict("l3-binlog-duration-grows", m["F1000"] >= 3 * m["start"],
            f"起始 {f1(m['start'])}ms、F1000 {f1(m['F1000'])}ms（{m['F1000'] / m['start']:.1f} 倍）")
    verdict("l4-binlog-duration-small", m["F1000"] < 20, f"F1000 {f1(m['F1000'])}ms")
    a, b = svals(R, "F100", "perf_schema.file_instances"), svals(R, "F1000", "perf_schema.file_instances")
    if one(a) is None or one(b) is None:
        note = f"F100 {sfmt(a)}、F1000 {sfmt(b)}（5 次不全同）"
        verdict("l5-file-instances-per-binlog", False, note)
        verdict("l6-file-instances-eight", False, note)
    else:
        d = one(b) - one(a)
        verdict("l5-file-instances-per-binlog", d >= 3600, f"F100 {one(a)}、F1000 {one(b)}（+{d}）")
        verdict("l6-file-instances-eight", 7200 <= d <= 7300, f"F100 {one(a)}、F1000 {one(b)}（+{d}）")
    s1 = st.median([r["samples"] for r in scrapes(R, "F100-all")])
    s2 = st.median([r["samples"] for r in scrapes(R, "F1000-all")])
    verdict("l7-all-together-samples", s2 - s1 >= 6000, f"sample 數中位數 F100 {s1:g}、F1000 {s2:g}（+{s2 - s1:g}）")
    m = {p: mdur(R, p, "global_status") for p in ph}
    verdict("l8-global-status-flat", m["F1000"] - m["start"] < 5,
            f"起始 {f1(m['start'])}ms、F1000 {f1(m['F1000'])}ms（多 {m['F1000'] - m['start']:.1f}ms）")


def judge_r15(R):
    a2 = bysrep(scrapes(R, "T2000-all"))
    a50 = bysrep(scrapes(R, "T50-all"))
    by = [r["bytes"] for r in a2]
    verdict("z1-body-2000", len(by) == 5 and min(by) > 12000000, "T2000 " + "／".join(str(x) for x in by))
    gz = [r.get("bytes_wire") for r in bysrep(scrapes(R, "T2000-gzip"))]
    verdict("z2-gzip-2000", len(gz) == 5 and None not in gz and max(gz) < 800000, "T2000 gzip " + "／".join(str(x) for x in gz))
    ok, notes = True, []
    for p in ("T50", "T500", "T2000"):
        v = [r["bytes"] / r["samples"] for r in bysrep(scrapes(R, f"{p}-all"))]
        ok = ok and len(v) == 5 and all(100 <= x <= 135 for x in v)
        notes.append(f"{p} {min(v):.1f}～{max(v):.1f}")
    verdict("z3-bytes-per-sample", ok, "、".join(notes))
    sm = [r["samples"] for r in a2]
    verdict("z4-samples-2000", len(sm) == 5 and min(sm) > 120000, "T2000 " + "／".join(str(x) for x in sm))
    rss = [r["process_resident_memory_bytes"] for r in a2]
    verdict("z5-rss-2000", len(rss) == 5 and all(x is not None and x > 64 * MiB for x in rss[1:]),
            "T2000 第 1–5 次 " + "／".join(mib(x) for x in rss) + " MiB")
    rss = [r["process_resident_memory_bytes"] for r in a50]
    verdict("z6-rss-50", len(rss) == 5 and all(x is not None and x < 48 * MiB for x in rss),
            "T50 " + "／".join(mib(x) for x in rss) + " MiB")
    M = {r["phase"]: r for r in R if r["kind"] == "mem"}
    pk = M["T2000"]["cgroup"]["memory.peak"]
    lvl = [r for r in R if r["kind"] == "scrape" and r["phase"] in ("T2000-start", "T2000-all", "T2000-gzip", "T2000")]
    codes = sorted(set(r["http"] for r in lvl))
    verdict("z7-peak-under-limit", pk is not None and 96 * MiB < pk < 256 * MiB and codes == [200],
            f"memory.peak {mib(pk)} MiB；這一級 {len(lvl)} 次抓取的 HTTP {sfmt(codes)}")

    def diffs(rs, k):
        return [rs[i][k] - rs[i - 1][k] for i in range(1, len(rs))]

    c2, c50 = diffs(a2, "process_cpu_seconds_total"), diffs(a50, "process_cpu_seconds_total")
    verdict("z8-cpu-2000", len(c2) == 4 and min(c2) >= 0.4, "T2000 " + "／".join(f"{x:.2f}" for x in c2) + " 秒")
    verdict("z9-cpu-50", len(c50) == 4 and max(c50) < 0.2, "T50 " + "／".join(f"{x:.2f}" for x in c50) + " 秒")
    al = diffs(a2, "go_memstats_alloc_bytes_total")
    verdict("z10-alloc-2000", len(al) == 4 and min(al) >= 80 * MiB, "T2000 " + "／".join(mib(x) for x in al) + " MiB")
    meds = {c: med([r["bytes"] for r in scrapes(R, "T2000", [c])]) for c in EIGHT}
    top = max(meds, key=meds.get)
    verdict("z11-tablelocks-largest", top == "perf_schema.tablelocks" and meds[top] >= 3500000,
            f"最大的是 {top}，{meds[top]:.0f} 位元組")
    four = ["perf_schema.tablelocks", "perf_schema.indexiowaits", "perf_schema.file_instances", "perf_schema.tableiowaits"]
    s4 = sum(meds[c] for c in four)
    allb = st.median(by)
    verdict("z12-four-pfs-share", s4 > 0.7 * allb, f"四個加起來 {s4:.0f}、全部一起 {allb:.0f}（{s4 / allb * 100:.1f}%）")


def sec_verdict(rounds):
    if "r13" in rounds:
        judge_r13(rounds["r13"])
    if "r12" in rounds:
        judge_r12(rounds["r12"])
    if "r11" in rounds:
        judge_r11(rounds["r11"], rounds.get("r11b"))
    if "r14" in rounds:
        judge_r14(rounds["r14"])
    if "r15" in rounds:
        judge_r15(rounds["r15"])
    print("## 假設的判定\n")
    print("判定規則與 run3.py 開頭的假設相同。sample 數說「正好」「都是」「相同」時要 5 次全部一樣；算差值時兩個階段都要 5 次相同，"
          "不然就是 fail。R11b 的「相差不到 8%」以 global_status 那種做法的中位數為分母；R11b 的更新次數是那個級別做過的回數乘 n。\n")
    print("| 假設 | 結果 | 數字 |")
    print("|---|---|---|")
    for h, v, n in VERDICT:
        print(f"| {h} | {v} | {n} |")
    print()


def main():
    rounds = {}
    for n in ("r13", "r12", "r11", "r11b", "r14", "r15"):
        R = load(n)
        if R is not None:
            rounds[n] = R
    reps = sorted(set(r["reps"] for R in rounds.values() for r in R if r["kind"] == "meta"))
    print("# 第三輪結果" + ("（試跑）" if OUTDIR.rstrip("/").endswith("-pilot") else "") + "\n")
    if OUTDIR.rstrip("/").endswith("-pilot"):
        print(f"**這是試跑**：每個量 {sfmt(reps)} 次，只用來決定假設的門檻，不被引用。\n")
    print(f"`python3 run3.py --out {OUTDIR} --reps {sfmt(reps)} all` 之後 `python3 summarize3.py {OUTDIR}`。"
          f"原始取樣：`{OUTDIR}/*.jsonl`（一次 scrape 一行）。duration 是 exporter 回報的 "
          "`mysql_exporter_collector_duration_seconds`；「經過時間」是 runner 用 monotonic 量的（包住整個 curl 行程）。"
          "sample 數扣掉 `mysql_exporter_*`、`mysql_up`、`go_*`、`process_*`、`promhttp_*`、`mysqld_exporter_*`。"
          "請求都帶 `X-Prometheus-Scrape-Timeout-Seconds: 10`，exporter 是 38 個全開、連線池預設的 ex-all。\n")
    sec_env(rounds)
    sec_len(rounds)
    sec_clock(rounds)
    if "r13" in rounds:
        sec_r13(rounds["r13"])
    if "r12" in rounds:
        sec_r12(rounds["r12"])
    if "r11" in rounds:
        sec_r11(rounds["r11"], rounds.get("r11b"))
    if "r14" in rounds:
        sec_r14(rounds["r14"])
    if "r15" in rounds:
        sec_r15(rounds["r15"])
    sec_logs(rounds)
    if not OUTDIR.rstrip("/").endswith("-pilot"):
        sec_verdict(rounds)


if __name__ == "__main__":
    main()
