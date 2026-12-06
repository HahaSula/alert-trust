#!/usr/bin/env python3
"""比較兩次讀數（"k=v k=v ..."）。

用法：diff.py <前> <後> [<對照前> <對照後>]
      diff.py --delta <前> <後>：只印「k +d」，以「、」分隔
印一行「k a → b (+d)」以「；」分隔；給了對照時再印一行「淨差：k +n」（淨＝差－對照的差）。
值不是數字時印 ?。
"""
import sys


def kv(s):
    out = {}
    for tok in s.split():
        if "=" in tok:
            k, v = tok.split("=", 1)
            out[k] = v
    return out


def num(v):
    try:
        f = float(v)
        return int(f) if f == int(f) else f
    except (TypeError, ValueError):
        return None


def d(b, a):
    nb, na = num(b), num(a)
    return None if nb is None or na is None else na - nb


def sign(x):
    return "?" if x is None else f"{x:+d}" if isinstance(x, int) else f"{x:+g}"


if sys.argv[1] == "--delta":
    b, a = kv(sys.argv[2]), kv(sys.argv[3])
    print("、".join(f"{k} {sign(d(b.get(k), a.get(k)))}" for k in b))
    sys.exit(0)
b, a = kv(sys.argv[1]), kv(sys.argv[2])
print("；".join(f"{k} {b.get(k, '?')} → {a.get(k, '?')} ({sign(d(b.get(k), a.get(k)))})" for k in b))
if len(sys.argv) == 5:
    cb, ca = kv(sys.argv[3]), kv(sys.argv[4])
    parts = []
    for k in b:
        x, c = d(b.get(k), a.get(k)), d(cb.get(k), ca.get(k))
        parts.append(f"{k} {sign(None if x is None or c is None else x - c)}")
    print("淨差：" + "、".join(parts))
