#!/usr/bin/env python3
"""在同一條連線裡，讀語句前後的 status，印出差。

用法：delta.py --counters A,B,C --stmt "<SQL>" [--pre "<SQL>"] [--post "<SQL>"] [--user root --pw rootpw]
                [--show N] [--no-baseline] [--baseline "<SQL>"]

一條連線依序送：pre；SHOW SESSION STATUS 與 SHOW GLOBAL STATUS（只取 --counters）；stmt；
再讀一次兩種 status；post。stmt 的輸出只印前 N 行與總行數，錯誤印出原文。
接著另開一條連線，把 stmt 換成 DO 1（或 --baseline 給的 SQL）再做一次（對照：讀 status 本身與 pre／post 造成的差）。
每個計數印一行：
  <計數>: session +<差>（對照 +<差>，淨 +<差>）; global +<差>（對照 +<差>，淨 +<差>）
InnoDB 的計數沒有 session 值，SHOW SESSION STATUS 回的是全域值。
"""
import argparse
import subprocess
import sys


def run(sql, user, pw):
    p = subprocess.run(
        ["docker", "compose", "exec", "-T", "mdb", "mariadb", f"-u{user}", f"-p{pw}", "-N", "-B", "-f", "app"],
        input=sql, capture_output=True, text=True)
    return p.stdout.splitlines(), [l for l in p.stderr.splitlines() if "Using a password" not in l]


def once(args, stmt):
    names = ",".join("'" + c + "'" for c in args.counters)
    show = (f"SHOW SESSION STATUS WHERE Variable_name IN ({names});\nSELECT '@@G';\n"
            f"SHOW GLOBAL STATUS WHERE Variable_name IN ({names});\n")
    sql = (f"{args.pre}\nSELECT '@@B';\n{show}SELECT '@@S';\n{stmt}\nSELECT '@@E';\n"
           f"{show}SELECT '@@A';\n{args.post}\n")
    out, err = run(sql, args.user, args.pw)
    marks = {m: out.index(m) for m in ("@@B", "@@S", "@@E", "@@A") if m in out}
    if len(marks) < 4:
        return None, out, err

    def parse(lines):
        sess, glob, cur = {}, {}, None
        cur = sess
        for l in lines:
            if l == "@@G":
                cur = glob
                continue
            k, _, v = l.partition("\t")
            cur[k] = v
        return sess, glob

    bs, bg = parse(out[marks["@@B"] + 1:marks["@@S"]])
    as_, ag = parse(out[marks["@@E"] + 1:marks["@@A"]])
    body = out[marks["@@S"] + 1:marks["@@E"]]
    d = {}
    for c in args.counters:
        def diff(a, b):
            try:
                return int(a[c]) - int(b[c])
            except (KeyError, ValueError):
                return None
        d[c] = (diff(as_, bs), diff(ag, bg))
    return d, body, err


def fmt(v):
    return "（沒有這個計數）" if v is None else f"{v:+d}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--counters", required=True)
    ap.add_argument("--stmt", required=True)
    ap.add_argument("--pre", default="")
    ap.add_argument("--post", default="")
    ap.add_argument("--user", default="root")
    ap.add_argument("--pw", default="rootpw")
    ap.add_argument("--show", type=int, default=3)
    ap.add_argument("--no-baseline", action="store_true")
    ap.add_argument("--baseline", default="DO 1;")
    args = ap.parse_args()
    args.counters = args.counters.split(",")
    d, body, err = once(args, args.stmt)
    if d is None:
        print("讀不到前後的 status；stdout 前 10 行：")
        print("\n".join(body[:10]))
        print("\n".join(err[:5]))
        return 1
    print(f"語句的輸出 {len(body)} 行；前 {min(args.show, len(body))} 行：")
    for l in body[:args.show]:
        print("  " + l[:160])
    for l in err[:4]:
        print("  " + l[:200])
    b = None
    if not args.no_baseline:
        b, _, _ = once(args, args.baseline)
    for c in args.counters:
        s, g = d[c]
        if b is None:
            print(f"{c}: session {fmt(s)}; global {fmt(g)}")
        else:
            bs, bg = b[c]
            ns = None if s is None or bs is None else s - bs
            ng = None if g is None or bg is None else g - bg
            print(f"{c}: session {fmt(s)}（對照 {fmt(bs)}，淨 {fmt(ns)}）; global {fmt(g)}（對照 {fmt(bg)}，淨 {fmt(ng)}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
