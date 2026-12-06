#!/usr/bin/env python3
"""把 SHOW GLOBAL VARIABLES／STATUS 與一次 /metrics 對起來，印成 markdown 表。

用法：table.py var|status <metrics 檔> <show 檔> <名稱,名稱,...> [<名稱>=<字串>,<字串>;...]
  show 檔：mariadb -N 的輸出（每行「名稱<TAB>值」）。
  metric 名稱：mysql_global_variables_<小寫名稱> 或 mysql_global_status_<小寫名稱>，
  只認完全相同的名稱（後面接空白或 {）。
每個名稱印一行：| 名稱 | SHOW 的值 | /metrics 符合的行 | 比較 |
比較：兩邊都是數字時以浮點數比（字串不同但數值相同時註明）；ON/OFF 以 1/0 比；有一邊沒有時寫「沒有」。
沒有完全相同名稱的 metric 時，再用 grep -i 找名稱本身（與第五個參數指定的其他字串），印找的字串、符合行數與符合的行。
"""
import re
import sys

mode, mfile, sfile, names = sys.argv[1:5]
extra = {}
if len(sys.argv) > 5 and sys.argv[5]:
    for part in sys.argv[5].split(";"):
        k, v = part.split("=", 1)
        extra[k] = v.split(",")
prefix = "mysql_global_variables_" if mode == "var" else "mysql_global_status_"
lines = [l.rstrip("\n") for l in open(mfile) if not l.startswith("#") and l.strip()]
show = {}
for l in open(sfile):
    if "\t" in l:
        k, v = l.rstrip("\n").split("\t", 1)
        show[k.lower()] = (k, v)


def num(s):
    t = s.strip().upper()
    if t in ("ON", "YES", "TRUE"):
        return 1.0
    if t in ("OFF", "NO", "FALSE"):
        return 0.0
    try:
        return float(s)
    except ValueError:
        return None


print(f"| 名稱 | SHOW GLOBAL {'VARIABLES' if mode == 'var' else 'STATUS'} | /metrics 的 {prefix}<小寫名稱> | 比較 |")
print("|---|---|---|---|")
missing = []
for n in names.split(","):
    sv = show.get(n.lower())
    shown = "沒有" if sv is None else (sv[1] if sv[1] != "" else "（空字串）")
    pat = re.compile("^" + re.escape(prefix + n.lower()) + r"[ {]")
    hit = [l for l in lines if pat.match(l)]
    mshown = "沒有" if not hit else "<br>".join(hit)
    if sv is None and not hit:
        cmp_ = "兩邊都沒有"
    elif sv is None:
        cmp_ = "SHOW 沒有"
    elif not hit:
        cmp_ = "exporter 沒有輸出"
    else:
        a, b = num(sv[1]), num(hit[0].rsplit(" ", 1)[1])
        if a is None:
            cmp_ = "SHOW 的值不是數字"
        elif a == b:
            raw = sv[1].strip().upper()
            if raw in ("ON", "OFF", "YES", "NO"):
                cmp_ = f"相同（{sv[1]}→{hit[0].rsplit(' ', 1)[1]}）"
            elif sv[1] != hit[0].rsplit(" ", 1)[1]:
                cmp_ = "相同（字串寫法不同，數值相同）"
            else:
                cmp_ = "相同"
        else:
            cmp_ = "不同"
    print(f"| {n} | {shown} | {mshown} | {cmp_} |")
    if not hit:
        missing.append(n)

if missing:
    print()
    print("沒有完全相同名稱的 metric 的，用 grep -i 在 /metrics（不含 # HELP／# TYPE 行）找：")
    print("```")
    for n in missing:
        for s in [n.lower()] + extra.get(n, []):
            got = [l for l in lines if s.lower() in l.lower()]
            print(f"{n}：grep -i '{s}' 符合 {len(got)} 行")
            for l in got:
                print(f"  {l}")
    print("```")
