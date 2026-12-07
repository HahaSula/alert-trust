"""條件消失後，Alertmanager 晚多久才把 alert 拿掉：python3 resend_lag.py [faults-*.jsonl ...]

只讀既有的取樣檔（預設 results/faults-rf1.jsonl、faults-rf1b.jsonl、faults-rf2.jsonl），不改任何檔案，輸出 Markdown 到 stdout。
兩台 vmalert 分開算：vmalert_default（預設 -rule.resendDelay，Alertmanager 上的 label vmalert=default）與
vmalert_resend（-rule.resendDelay=3m，label vmalert=resend3m）。

定義：
- 一次事件＝某台 vmalert 的某條 alert（不含 Watchdog）在它自己的 /api/v1/alerts 由 firing 變成不是 firing 的那一筆取樣：
  前一筆有效取樣的 firing 數 > 0，這一筆是 0 或沒有這條 alert。那台 vmalert 連不上（null）的取樣跳過，不當成狀態改變。
  同一條 alert 有多條 series（ItemUp 30 條）時只看整條 alert 的 firing 數，部分 series 消失不算事件。
- lag＝從事件那一筆起（含），Alertmanager 的 active 清單裡第一次沒有 "<alertname>|<vmalert label>" 的取樣時間，
  減掉事件那一筆的時間；同一筆取樣就不見算 0。Alertmanager 連不上（null）的取樣不算不見。
  到檔案結束都沒有不見的另外列出，不算進範圍。
- 「lag 大於一個取樣間隔」＝lag 大於事件那一筆到下一筆取樣的時間差（取樣每 5 秒一次，實際間隔約 5–8 秒）。
- 階段是事件那一筆的 phase（run.py 的 mark）；warmup 是暖機。小計分「全部」與「不含暖機」。
"""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_FILES = [os.path.join(HERE, "results", f"faults-{m}.jsonl") for m in ("rf1", "rf1b", "rf2")]
INSTANCES = [("vmalert_default", "default"), ("vmalert_resend", "resend3m")]
SKIP = {"Watchdog"}
WARMUP = "warmup"


def load(path):
    with open(path) as f:
        return [json.loads(l) for l in f if l.strip()]


def firing(alerts, name):
    return (alerts.get(name) or {}).get("firing", 0)


def events(path):
    """Yield one dict per event in a jsonl file."""
    recs = [r for r in load(path) if "mark" not in r]
    t0 = next((r["t"] for r in load(path) if r.get("mark") == WARMUP), recs[0]["t"])
    for field, label in INSTANCES:
        prev = None
        for i, r in enumerate(recs):
            cur = r.get(field)
            if cur is None:
                continue
            if prev is not None:
                for name in sorted(prev):
                    if name in SKIP or firing(prev, name) <= 0 or firing(cur, name) > 0:
                        continue
                    key = f"{name}|{label}"
                    gone = next((s for s in recs[i:] if s.get("am") is not None and key not in s["am"]), None)
                    nxt = recs[i + 1]["t"] - r["t"] if i + 1 < len(recs) else None
                    yield {"file": os.path.basename(path), "phase": r.get("phase"), "alert": name, "inst": label,
                           "t_event": r["t"] - t0, "t_gone": None if gone is None else gone["t"] - t0,
                           "lag": None if gone is None else gone["t"] - r["t"], "step": nxt}
            prev = cur


def fmt(v):
    return "—" if v is None else f"{v:.1f}"


def summary(evs, label, title):
    mine = [e for e in evs if e["inst"] == label]
    done = [e for e in mine if e["lag"] is not None]
    late = [e for e in done if e["step"] is not None and e["lag"] > e["step"]]
    rng = f"{min(e['lag'] for e in late):.1f}–{max(e['lag'] for e in late):.1f} 秒" if late else "—"
    return f"| {label} | {title} | {len(mine)} | {len(mine) - len(done)} | {len(late)} | {rng} |"


def main():
    files = sys.argv[1:] or DEFAULT_FILES
    evs = [e for p in files for e in events(p)]
    out = ["# 條件消失後 Alertmanager 拿掉 alert 的延遲（`resend_lag.py`）", "",
           "由 `python3 lab/vm/faults/resend_lag.py` 從 `results/faults-*.jsonl` 產生。定義見腳本檔頭："
           "事件＝vmalert 自己的 `/api/v1/alerts` 裡某條 alert（不含 Watchdog）由 firing 變成不是 firing 的那一筆取樣；"
           "lag＝Alertmanager active 清單第一次沒有這條 alert 的取樣時間減掉事件那一筆的時間（同一筆就不見算 0）。"
           "時間是牆上時間、每 5 秒一筆，誤差約 ±5 秒；檔案內時間從 warmup 開始算。", "",
           "## 每個事件", "",
           "| 檔案 | 階段 | alert | vmalert | 事件取樣（秒） | Alertmanager 不見的取樣（秒） | lag（秒） | 到下一筆取樣（秒） |",
           "|---|---|---|---|---|---|---|---|"]
    for e in evs:
        out.append(f"| {e['file']} | {e['phase']} | {e['alert']} | {e['inst']} | {fmt(e['t_event'])} | "
                   f"{fmt(e['t_gone'])} | {fmt(e['lag'])} | {fmt(e['step'])} |")
    out += ["", "## 小計", "",
            "lag 大於一個取樣間隔＝lag 大於事件那一筆到下一筆取樣的時間差；範圍只算這些事件。",
            "", "| vmalert | 範圍 | 事件數 | 到檔案結束都沒有不見 | lag 大於一個取樣間隔 | 這些 lag 的最小–最大 |",
            "|---|---|---|---|---|---|"]
    nowarm = [e for e in evs if e["phase"] != WARMUP]
    for _, label in INSTANCES:
        out.append(summary(evs, label, "全部"))
        out.append(summary(nowarm, label, "不含暖機"))
    print("\n".join(out))


if __name__ == "__main__":
    main()
