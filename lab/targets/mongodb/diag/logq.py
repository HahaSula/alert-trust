#!/usr/bin/env python3
"""讀 mongod 的 JSON log（stdin），印出指定 comment 的 Slow query 行的欄位。

用法：logq.py slow <comment> [<comment> ...]   每個 comment 印一段：attr 的 key 與幾個欄位的值
      logq.py count <字串>                     印出含這個字串的行數
      logq.py wd <comment>                     那一行的 workingMillis 是否 < 100、durationMillis 是否 > 1000
"""
import json
import sys

FIELDS = ["ns", "planSummary", "keysExamined", "docsExamined", "nreturned", "ninserted",
          "writeConcern", "waitForWriteConcernDurationMillis", "waitForWriteConcernDuration",
          "storage", "flowControl", "locks", "errName", "errCode", "writeConcernError"]


def lines():
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw.startswith("{"):
            continue
        try:
            yield raw, json.loads(raw)
        except ValueError:
            continue


def comment_of(attr):
    cmd = attr.get("command") or {}
    return cmd.get("comment")


def main():
    mode = sys.argv[1]
    if mode == "count":
        print(sum(1 for raw, _ in lines() if sys.argv[2] in raw))
        return
    if mode == "wd":
        for _, d in lines():
            attr = d.get("attr", {})
            if d.get("msg") == "Slow query" and comment_of(attr) == sys.argv[2]:
                w, t = attr.get("workingMillis"), attr.get("durationMillis")
                print(f"workingMillis < 100：{'yes' if w < 100 else 'no'}；durationMillis > 1000：{'yes' if t > 1000 else 'no'}")
                return
        print("沒有這一行")
        return
    wanted = sys.argv[2:]
    found = {c: [] for c in wanted}
    for _, d in lines():
        if d.get("msg") != "Slow query":
            continue
        attr = d.get("attr", {})
        c = comment_of(attr)
        if c in found and attr.get("ns", "").startswith("app."):
            found[c].append(attr)
    for c in wanted:
        recs = found[c]
        print(f"[{c}] Slow query 行數 {len(recs)}")
        for attr in recs[:1]:
            print("  attr 的 key：" + ", ".join(attr.keys()))
            for f in FIELDS:
                if f in attr:
                    print(f"  {f}: {json.dumps(attr[f], separators=(',', ':'))}")
                else:
                    print(f"  {f}: （沒有這個 key）")


if __name__ == "__main__":
    main()
