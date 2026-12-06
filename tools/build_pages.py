#!/usr/bin/env python3
"""Generate site pages from the catalog.

  python3 tools/build_pages.py        # writes docs/components/*.md, docs/reference/*.md, docs/targets/index.md,
                                      # docs/usage/*.md, catalog/map.yaml

Generated files are not committed (see .gitignore); CI runs this before `mkdocs build`.
Component pages follow the five sections (架構 #architecture, 正確使用 #usage, 正確觀測 #observe,
不正確使用時的觀測 #misuse, 目前無法觀測的痕跡 #blind). Each signal becomes a heading whose anchor is the
signal id, so rule runbook_url links stay stable. catalog/map.yaml is committed (skills read it).
"""
from __future__ import annotations

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_map as M  # noqa: E402
import catalog as C  # noqa: E402
import component_map as CM  # noqa: E402

TIER_TITLE = {1: "第 1 級：基本 monitor of monitor", 2: "第 2 級：接近極限的預警", 3: "第 3 級：根因與容量"}
USAGE_CHIP = {"tested": "實測", "code": "讀碼", "doc": "文件"}
GENERATED = "<!-- 由 tools/build_pages.py 產生，請改 catalog/ 下的 YAML -->\n"


def chip(text: str, cls: str) -> str:
    return f'<span class="at-chip at-{cls}">{text}</span>'


def ev(e: str) -> str:
    return chip(C.EVIDENCE[e], f"ev-{e}")


def up(s: str) -> str:
    return chip(C.UPSTREAM[s], f"up-{s}")


def src(key: str, sources: dict) -> str:
    s = sources[key]
    if s.get("visibility") == "public" and s.get("url"):
        return f"[{s['title']}]({s['url']})"
    return f"{s['title']}（未公開）"


def marks(item: dict) -> str:
    """Footnote markers; hooks/refs.py appends the citations."""
    return "".join(f"[^{k}]" for k in item.get("refs", []) or [])


_RULES = None


def ver_chip(versions: dict | None) -> str:
    """「版本：≥ 3.6」 next to a version-bound signal (catalog `versions`)."""
    return f" {chip('版本：' + C.version_range_text(versions), 'ver')}" if versions else ""


def rule_link(ref: str) -> str:
    global _RULES
    if _RULES is None:
        _RULES = C.load_rules()
    path, alert = ref.split("#", 1)
    mv = ((_RULES.get(ref) or {}).get("annotations") or {}).get(C.RULE_MIN_VERSION)
    return f"[`{alert}`]({C.REPO_URL}/blob/main/{path})" + (f" {chip('版本：≥ ' + str(mv), 'ver')}" if mv else "")


_NAME = None


def codeify(text: str, extra=()) -> str:
    """Put backticks around metric names and glossary tokens so the hook can link them."""
    global _NAME
    if _NAME is None:
        names = {tok for t in C.load_terms().values() for tok in t.get("tokens", [])}
        names |= {m for c in C.load_components() for s in c.get("signals", []) for m in s.get("metrics", [])}
        names = {n for n in names if re.fullmatch(r"[a-zA-Z_:][a-zA-Z0-9_:.-]*", n) and ("_" in n or n.startswith("-"))}
        _NAME = re.compile(r"(?<![`\w.-])(" + "|".join(sorted(map(re.escape, names), key=len, reverse=True)) + r")(?![`\w])")
    parts = re.split(r"(`[^`]*`)", str(text))
    return "".join(p if p.startswith("`") else _NAME.sub(r"`\1`", p) for p in parts)


def esc(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def one_line(text) -> str:
    """A free-text card field inside a table cell: one line, names in backticks, | escaped."""
    return esc(codeify(" ".join(str(text).split())))


def signal_detail(s: dict, sources: dict, contracts: dict, level: str = "####") -> list[str]:
    """One signal: a heading whose anchor is the signal id (runbook_url targets it) and a detail table."""
    out = [f"{level} {s['question']} {{#{s['id']}}}\n"]
    rows = [("級別", chip(str(s["tier"]), "t" + str(s["tier"])) + " " + TIER_TITLE[s["tier"]].split("：")[1]),
            ("訊號", esc(codeify(s["signal"])))]
    if s.get("metrics"):
        rows.append(("Metric", "、".join(f"`{m}`" for m in s["metrics"])))
    if s.get("key_metrics") or s.get("metrics_any"):
        need = [f"`{m}`" for m in s.get("key_metrics") or []] + \
            ["（" + " 或 ".join(f"`{m}`" for m in g) + "）" for g in s.get("metrics_any") or []]
        rows.append(("完整涵蓋要有", "、".join(need)))
    where = C.EVALUATE_ON[s["evaluate_on"]]
    if s.get("judged_by") == "external":
        where += "；由外部判斷「沒收到」"
    rows.append(("在哪裡評估", where))
    if s.get("applies_when"):
        rows.append(("適用條件", esc(s["applies_when"])))
    if s.get("versions"):
        v = s["versions"]
        rows.append(("版本", ver_chip(v).strip() + (f" {esc(codeify(v['note']))}" if v.get("note") else "")
                     + "".join(f"[^{k}]" for k in v.get("refs") or [])))
    if s.get("silent_failure"):
        rows.append(("為什麼需要", esc(codeify(s["silent_failure"]))))
    rows.append(("證據", f"{ev(s['evidence'])} {src(s['source'], sources)}{marks(s)}"))
    note = s["upstream"].get("note")
    rows.append(("上游規則", up(s["upstream"]["status"]) + (f" {esc(note)}" if note else "")))
    if s.get("contract"):
        c = contracts[s["contract"]]
        rows.append(("契約", f"[`{c['expr']}`](../contracts.md#{s['contract']})"))
    rows.append(("規則範本", "、".join(rule_link(r) for r in s["rules"]) if s.get("rules") else "尚無"))
    out.append("| | |\n|---|---|")
    out += [f"| {k} | {v} |" for k, v in rows]
    out.append("")
    return out


def signal_section(sec: str, signals: list[dict], use_aspect: bool, sources: dict, contracts: dict) -> list[str]:
    """Overview table plus details, grouped by aspect (target cards) or tier (monitoring cards)."""
    if not signals:
        return ["這張卡還沒有這一段的訊號。\n"]
    out = ["| 級 |" + (" 面向 |" if use_aspect else "") + " 要回答的問題 | 在哪裡評估 | 上游 | 規則 |",
           "|---|" + ("---|" if use_aspect else "") + "---|---|---|---|"]
    if use_aspect:
        groups = [(a, C.ASPECTS[a], sorted([s for s in signals if s.get("aspect") == a], key=lambda s: s["tier"]))
                  for a in C.ASPECTS]
        groups.append(("other", "其他", [s for s in signals if s.get("aspect") not in C.ASPECTS]))
    else:
        groups = [(f"tier-{t}", TIER_TITLE[t], [s for s in signals if s["tier"] == t]) for t in (1, 2, 3)]
    for _, _, group in groups:
        for s in group:
            n = len(s.get("rules", []))
            asp = f" {C.ASPECTS.get(s.get('aspect'), '—').split('：')[0]} |" if use_aspect else ""
            out.append(f"| {chip(str(s['tier']), 't' + str(s['tier']))} |{asp} [{esc(s['question'])}](#{s['id']})"
                       f"{ver_chip(s.get('versions'))} | {C.EVALUATE_ON[s['evaluate_on']]} | {up(s['upstream']['status'])} | "
                       f"{n if n else '—'} |")
    out.append("")
    for key, title, group in groups:
        if not group:
            continue
        out.append(f"### {title} {{#{sec}-{key}}}\n")
        for s in group:
            out += signal_detail(s, sources, contracts)
    return out


def component_page(card: dict, sources: dict, contracts: dict) -> str:
    """Five sections in order: 架構, 正確使用, 正確觀測, 不正確使用時的觀測, 目前無法觀測的痕跡."""
    title = {s["id"]: s["title"] for s in M.SECTIONS}
    out = [GENERATED, f"# {card['name']}\n"]
    meta = [chip("草稿" if card["status"] == "draft" else "穩定", f"st-{card['status']}"), C.FAMILIES[card["family"]]]
    if card.get("versions_checked"):
        meta.append("驗證版本：" + "、".join(f"`{v}`" for v in card["versions_checked"]))
    plugin = M.plugin_of(card["id"])
    if plugin:
        meta.append(f"plugin：`{plugin}`")
    out.append(" · ".join(meta) + "\n")

    signals = card.get("signals", [])
    by_sec = M.split_signals(card)
    nav = [(title["architecture"], "architecture", None), (title["usage"], "usage", len(card.get("usage") or [])),
           (title["observe"], "observe", len(by_sec["observe"])), (title["misuse"], "misuse", len(by_sec["misuse"])),
           (title["blind"], "blind", len(card.get("blind_spots") or []))]
    out.append("本頁依五段排列（[範圍與結構](../map.md)）：" + " → ".join(
        f"[{i + 1} {t}](#{a})" + (f"（{n}）" if n is not None else "") for i, (t, a, n) in enumerate(nav)) + "\n")
    # 依任務跳轉：只連到這一頁真的有的錨點（「會安靜壞掉的方式」只在卡片有 silent_failures 時產生）
    debug = (["[會安靜壞掉的方式](#silent-failures)"] if card.get("silent_failures") else []) + \
        [f"[{title['misuse']}](#misuse)"]
    usage_link = f"｜怎麼用與診斷 → [資料庫使用](../usage/{DB_PAGES[card['id']][1]})" if card["id"] in DB_PAGES else ""
    inner = (f"、[內部元件地圖](../{CM.map_page(card)})" if CM.has_map(card) and card["map"].get("page") else "")
    out.append(f"依任務跳轉：了解它怎麼運作 → [架構](#architecture){inner}｜要設定或升級 → [正確使用](#usage)｜"
               "該裝哪些告警 → [正確觀測](#observe)｜出事了在查 → " + "、".join(debug) +
               "｜查不到 → [目前無法觀測的痕跡](#blind)" + usage_link + "\n")

    # 1 架構
    out.append(f"## 1 {title['architecture']} {{#architecture}}\n")
    role = " ".join(card["role"].split())
    if card.get("architecture"):
        out.append(f"[{card['name']} 架構](../{card['architecture']})：{role}\n")
    else:
        out.append(f"還沒有架構頁。{role}\n")
    na_asp = card.get("not_applicable_aspects") or {}
    if na_asp:
        out.append("### 不適用的面向 {#not-applicable}\n")
        for asp, r in na_asp.items():
            out.append(f"- **{C.ASPECTS.get(asp, asp)}**：{codeify(r.get('why', ''))}{marks(r)}")
        out.append("")

    # 2 正確使用
    out.append(f"## 2 {title['usage']} {{#usage}}\n")
    usage = card.get("usage") or []
    if usage:
        out.append("只寫原始碼推理、本機小實驗或標明的官方文件。\n")
        if_not = any(u.get("if_not") for u in usage)   # the column only when some item has if_not
        out.append("| 項目 | 說明 |" + (" 沒做到會怎樣 |" if if_not else "") + " 證據 |\n|---|---|" + ("---|" if if_not else "") + "---|")
        for u in usage:
            out.append(f"| <span id=\"usage-{u['id']}\"></span>`{u['id']}` | {esc(codeify(' '.join(str(u['text']).split())))} | "
                       + (f"{one_line(u['if_not']) if u.get('if_not') else '—'} | " if if_not else "")
                       + f"{chip(USAGE_CHIP[u['evidence']], 'ev-' + u['evidence'])}"
                       f"{marks(u)} |")
        out.append("")
    else:
        out.append("還沒有整理出有依據的設定。\n")
    if card.get("contracts"):
        out.append("### 信任契約 {#contracts}\n")
        for cid in card["contracts"]:
            c = contracts[cid]
            out.append(f"- [`{c['expr']}`](../contracts.md#{cid})。違反時：{c['violation']}{marks(c)}")
        out.append("")

    use_aspect = any(s.get("aspect") for s in signals)
    # 3 正確觀測
    out.append(f"## 3 {title['observe']} {{#observe}}\n")
    out.append("看到的數字是不是真的：存活、collector／endpoint 是否完整、metric 是否存在、量測語意、資料新鮮度。\n")
    if card.get("silent_failures"):
        out.append("### 會安靜壞掉的方式 {#silent-failures}\n")
        for sf in card["silent_failures"]:
            out.append(f"- {codeify(sf['text'].strip())} {ev(sf['evidence'])}{marks(sf)}")
        out.append("")
    out += signal_section("observe", by_sec["observe"], use_aspect, sources, contracts)

    # 4 不正確使用時的觀測
    out.append(f"## 4 {title['misuse']} {{#misuse}}\n")
    out.append("誤用或狀態異常時看得到什麼：飽和、容量、延遲過大、誤設定的後果。\n")
    out += signal_section("misuse", by_sec["misuse"], use_aspect, sources, contracts)
    if by_sec[None]:
        out.append("### 尚未分段的訊號 {#unsectioned}\n")
        for s in by_sec[None]:
            out += signal_detail(s, sources, contracts)
    out.append("### 寫得不好的查詢 {#bad-query-table}\n")
    bq = card.get("bad_queries") or []
    if bq:
        out.append("| 寫法 | 看得到的訊號 | 看得到什麼 | exporter 看不到 |\n|---|---|---|---|")
        for q in bq:
            sig = "、".join(f"[`{sid}`](#{sid})" for sid in q.get("signals") or [])
            out.append(f"| {query_case(card, q, 'components/' + card['id'] + '.md')}{marks(q)} | {sig} | {esc(codeify(' '.join(str(q.get('visible', '')).split())))} | "
                       f"{esc(codeify(' '.join(str(q.get('not_visible', '')).split())))} |")
        out.append("")
    else:
        out.append("還沒有整理（卡片的 `bad_queries`）。\n")

    # 5 目前無法觀測的痕跡
    out.append(f"## 5 {title['blind']} {{#blind}}\n")
    if card.get("blind_spots"):
        out.append("有痕跡但 exporter／endpoint 沒輸出。方案只是建議，點到為止。\n")
        out.append("| 範圍 | 類型 | 為什麼 | 方案 | 已補上 |\n|---|---|---|---|---|")
        for b in card["blind_spots"]:
            link = f"[{esc(b['what'])}](../{b['section']})" if b.get("section") else esc(b["what"])
            cov = b.get("covered_by")
            done = (f"{esc(cov['tool'])}：" + "、".join(f"`{m}`" for m in cov["metrics"]) + marks(cov)) if cov else "—"
            out.append(f"| {link} | {C.BLIND_CATEGORIES[b['category']]} | {esc(b.get('why', ''))} | "
                       f"{esc(b.get('options') or b.get('workaround', ''))} | {done} |")
        out.append("")
    else:
        out.append("還沒有列出。\n")
    out.append(f"\n<small>來源檔：[`{card['_path']}`]({C.REPO_URL}/blob/main/{card['_path']})</small>\n")
    return "\n".join(out)


def section_counts(card: dict) -> dict[str, int]:
    """How many items each of sections 2–5 has (bad_queries counted separately)."""
    sec = [s.get("section") for s in card.get("signals", [])]
    return {"usage": len(card.get("usage") or []), "observe": sec.count("observe"), "misuse": sec.count("misuse"),
            "bad_queries": len(card.get("bad_queries") or []), "blind": len(card.get("blind_spots") or [])}


def index_page(cards: list[dict]) -> str:
    out = [GENERATED, "# 元件卡\n",
           "每張卡回答同一個問題：這個元件壞掉時，誰會知道？第 1 級訊號是基本 monitor of monitor。"
           "每張卡都依[五段](../map.md)排列；右邊四欄是各段的項目數。\n"]
    for fam, title in C.FAMILIES.items():
        group = [c for c in cards if c.get("family") == fam]
        if not group:
            continue
        out.append(f"## {title}\n")
        out.append("| 卡片 | 狀態 | 第 1 級 | 第 2 級 | 第 3 級 | 上游沒有的第 1 級 | 正確使用 | 正確觀測 | 不正確使用 | 無法觀測 |")
        out.append("|---|---|---|---|---|---|---|---|---|---|")
        for c in group:
            sig = c.get("signals", [])
            cnt = [sum(1 for s in sig if s["tier"] == t) for t in (1, 2, 3)]
            gap = sum(1 for s in sig if s["tier"] == 1 and s["upstream"]["status"] == "no")
            status = chip("草稿" if c["status"] == "draft" else "穩定", f"st-{c['status']}")
            n = section_counts(c)
            sec = " | ".join(f"[{n[k]}]({c['id']}.md#{k})" for k in ("usage", "observe", "misuse", "blind"))
            out.append(f"| [{c['name']}]({c['id']}.md) | {status} | {cnt[0]} | {cnt[1]} | {cnt[2]} | {gap} | {sec} |")
        out.append("")
    pattern_path = os.path.join(C.ROOT, "catalog", "target-pattern.yaml")
    if os.path.exists(pattern_path):
        pattern = C._load(pattern_path)
        out.append("## 每張 target 卡都要回答的問題\n")
        out.append("`tools/validate.py` 會檢查每張 target 卡都有這些訊號，或寫明不適用的理由。卡片的 `model` 決定用哪一組。\n")
        for key, title in (("required_signals", "透過 exporter（`model: exporter`）"),
                           ("required_signals_native", "資料庫自己提供 /metrics（`model: native`）")):
            if not pattern.get(key):
                continue
            out.append(f"### {title}\n")
            out.append("| 訊號 | 問題 | 至少 | 為什麼 |\n|---|---|---|---|")
            for r in pattern[key]:
                out.append(f"| `{r['id']}` | {esc(r['question'])} | {chip(str(r['min_tier']), 't' + str(r['min_tier']))} | {esc(r['why'])} |")
            out.append("")
    return "\n".join(out)


def sources_page(sources: dict) -> str:
    kinds = {"experiment": "自己的實驗", "upstream-doc": "上游文件", "upstream-rules": "上游規則",
             "upstream-code": "上游原始碼", "community-rules": "社群規則", "community-doc": "社群文件", "tool": "工具"}
    out = [GENERATED, "# 來源\n", "目錄裡每個訊號、契約與失效方式都標了來源。標「未公開」的是還沒整理成公開報告的實驗。\n"]
    for kind, title in kinds.items():
        group = {k: v for k, v in sources.items() if v.get("kind") == kind}
        if not group:
            continue
        out.append(f"## {title}\n")
        out.append("| Key | 來源 | 確認時間 | 備註 |\n|---|---|---|---|")
        for k, v in group.items():
            out.append(f"| `{k}` | {src(k, sources)} | {esc(v.get('checked', ''))} | {esc(v.get('note', ''))} |")
        out.append("")
    return "\n".join(out)


def terms_page(terms: dict) -> str:
    kinds = {"config": "設定", "metric": "Metric"}
    out = [GENERATED, "# 名詞：設定與 metric\n",
           "文件裡的 interval、耗時、offset 各自指哪個設定、從哪個 metric 看實際值。"
           "其他頁面用反引號寫出這些名稱時，會自動連到這裡。\n",
           "| 名詞 | 符號 | 類型 | 適用 | 預設 |", "|---|---|---|---|---|"]
    for key, t in terms.items():
        out.append(f"| [{t['title']}](#{C.term_anchor(key)}) | {t.get('symbol', '')} | {kinds[t['kind']]} | "
                   f"{'、'.join(t.get('systems', []))} | {esc(t.get('default', ''))} |")
    out.append("")
    for kind, title in (("config", "設定"), ("metric", "Metric")):
        out.append(f"## {title}\n")
        for key, t in terms.items():
            if t["kind"] != kind:
                continue
            out.append(f"### {t['title']} {{#{C.term_anchor(key)}}}\n")
            rows = []
            if t.get("symbol"):
                rows.append(("符號", f"`{t['symbol']}`，見[信任契約](../contracts.md)"))
            rows.append(("名稱", "、".join(f"`{x}`" for x in t.get("tokens", [key]))))
            rows.append(("在哪裡" if kind == "config" else "來源", esc(t.get("where", ""))))
            if t.get("default"):
                rows.append(("預設", esc(t["default"])))
            for i, o in enumerate(t.get("observe", []) or []):
                rows.append(("怎麼看" if i == 0 else "", esc(o)))
            if t.get("note"):
                rows.append(("注意", esc(t["note"])))
            rows.append(("依據", "".join(f"[^{r}]" for r in t.get("refs", []))))
            out.append("| | |\n|---|---|")
            out += [f"| {k} | {v} |" for k, v in rows]
            out.append("")
    return "\n".join(out)


DB_PAGES = {"mysql": ("MySQL", "mysql.md"), "mariadb": ("MariaDB", "mariadb.md"), "postgres_exporter": ("PostgreSQL", "postgres.md"),
            "redis_exporter": ("Valkey／Redis", "valkey.md"), "etcd": ("etcd", "etcd.md"), "tidb": ("TiDB", "tidb.md"),
            "yugabytedb": ("YugabyteDB", "yugabytedb.md"), "clickhouse": ("ClickHouse", "clickhouse.md"),
            "mongodb_exporter": ("MongoDB", "mongodb.md")}


# Cards that were split or renamed: the old id still gets a short page so old runbook_url links land somewhere.
# Every signal id of the new cards keeps its anchor on the old page and links to the same anchor on each new card.
MOVED = {"mysqld_exporter": {"title": "mysqld_exporter（已拆成 MySQL 與 MariaDB）", "to": ["mysql", "mariadb"],
                             "why": "MySQL 與 MariaDB 的原始碼與 metric 名稱不同，2026-11-10 起各自一張卡；規則也分成 "
                                    "`rules/targets/mysql.yml` 與 `rules/targets/mariadb.yml`。"}}


def moved_page(old_id: str, info: dict, cards: dict) -> str:
    new = [cards[c] for c in info["to"] if c in cards]
    out = [GENERATED, f"# {info['title']}\n", f"這張卡已拆成 " + "、".join(f"[{c['name']}]({c['id']}.md)" for c in new)
           + f"。{info['why']}\n", "舊的 runbook 連結（`components/" + old_id + "/#訊號`）會落在下面同名的段落，再點到新卡。\n"]
    seen: dict[str, list[dict]] = {}
    for c in new:
        for s in c.get("signals", []):
            seen.setdefault(s["id"], []).append(c)
    out.append("## 訊號在哪一張卡\n")
    for sid, cs in seen.items():
        q = next(s["question"] for s in cs[0]["signals"] if s["id"] == sid)
        out.append(f"### {esc(q)} {{#{sid}}}\n")
        out.append("、".join(f"[{c['name']}]({c['id']}.md#{sid})" for c in cs) + "\n")
    return "\n".join(out) + "\n"


def targets_overview(cards: list[dict]) -> str:
    targets = [c for c in cards if c["kind"] == "target"]
    name = lambda c: DB_PAGES.get(c["id"], (c["name"], None))[0]  # noqa: E731
    out = [GENERATED, "# 資料庫總覽\n",
           "每個資料庫 target 都用同一組面向檢查，從大到小：叢集 → 複寫 → 實例 → 資源 → 工作量 → 單一查詢，"
           "再加上維護、保護與容量。每個 target 也都列出**目前無法監控的範圍**。\n",
           "## 五段的項目數 {#sections}\n",
           "每張卡依[五段框架](../map.md)排列，數字連到元件卡的那一段。第 1 段（架構）是一個連結，不計數。\n",
           "| 資料庫 | 2 正確使用 | 3 正確觀測 | 4 不正確使用時的觀測 | 其中寫得不好的查詢 | 5 目前無法觀測的痕跡 |",
           "|---|---|---|---|---|---|",
           *[f"| {name(c)} | " + " | ".join(
               f"[{section_counts(c)[k]}](../components/{c['id']}.md#{a})"
               for k, a in (("usage", "usage"), ("observe", "observe"), ("misuse", "misuse"),
                            ("bad_queries", "bad-query-table"), ("blind", "blind"))) + " |" for c in targets],
           "",
           "## 面向覆蓋\n",
           "數字是該面向的訊號數；「不適用」附理由，見各自的元件卡。\n",
           "| 面向 | " + " | ".join(name(c) for c in targets) + " |",
           "|---|" + "---|" * len(targets)]
    for asp, title in C.ASPECTS.items():
        row = []
        for c in targets:
            n = sum(1 for s in c["signals"] if s.get("aspect") == asp)
            na = (c.get("not_applicable_aspects") or {}).get(asp)
            row.append(f"{n}" + ("（另有不適用說明）" if na else "") if n else ("不適用" if na else "—"))
        out.append(f"| {title.split('：')[0]} | " + " | ".join(row) + " |")
    out.append("")
    out.append("## 目前無法監控的範圍\n")
    out.append("分成三類：資料庫有但 exporter 沒輸出（補一個自訂查詢就看得到）、資料庫本身沒提供（只能靠 log 或外部工具）、要靠其他元件（node_exporter、備份工具、HA 管理工具）。\n")
    for c in targets:
        out.append(f"### {name(c)}\n")
        for cat, ctitle in C.BLIND_CATEGORIES.items():
            items = [b for b in c.get("blind_spots", []) if b["category"] == cat]
            if not items:
                continue
            out.append(f"**{ctitle}**\n")
            for b in items:
                link = f"[{b['what']}](../{b['section']})" if b.get("section") else b["what"]
                cov = b.get("covered_by")
                done = f" **已用 {cov['tool']} 補上**：" + "、".join(f"`{m}`" for m in cov["metrics"]) if cov else ""
                out.append(f"- {link}：{b.get('why', '')}。補法：{b['workaround']}{done}")
            out.append("")
    out.append("## 每個資料庫的頁面\n")
    for c in targets:
        title, page = DB_PAGES.get(c["id"], (c["name"], None))
        links = [f"[怎麼監控]({page})"] if page else []
        links.append(f"[監控訊號（元件卡）](../components/{c['id']}.md)")
        out.append(f"- **{title}**：" + "、".join(links))
    return "\n".join(out) + "\n"


# 資料庫使用 (docs/usage/): one page per database card in DB_PAGES, grouped by mechanism, plus an overview.
# Every fact comes from card fields (usage, mechanisms, failure_modes, bad_queries, blind_spots); the only
# fixed text is the framing of each section. usage[].mechanism / usage[].kind and mechanisms[].theme decide the
# grouping; with none of them set every usage item lands in #other.
DISTINGUISH_TEXT = {True: "是", False: "否", "partial": "部分"}
FM_LEVELS = ("tested", "code", "upstream", "inferred")
MODELS_ANCHOR = {"mariadb.md": "mysql"}   # targets/models.md section per page file (default: the file's stem)
UNTHEMED = "未分類"
DIAG_REASON_TEXT = {"blind": "有一塊 exporter 看不到", "accepted_only": "沒有訊號"}   # not_distinguished: see diag_why
BRIDGE_CHIP = "res-na"   # neutral chip (docs/assets/extra.css) for the bridge title
BRIDGE_MEANING = {
    "collector": "exporter 有 collector 讀這份資料",
    "custom-query": "沒有 collector，但資料是數值或可計數",
    "sampler": "資料只有當下，要定期取樣才留得住",
    "log": "資料寫在 log 裡（error log、slow log、plugin 的 log）",
    "runbook": "文字或每個 session 一列，不適合做成 metric",
    "triggered-capture": "出事那一刻把現場存下來的工具",
}
DIAG_METHODS_NOTE = "這些方法的依據是原始碼或官方文件，標「實測」的才在本機跑過。沒有寫代價的，是依據沒有提到，不代表沒有代價。"
DIAG_DETAIL = (("needs", "要先有"), ("keeps", "保留"), ("cost", "代價"), ("limits", "沒有顯示"),
               ("bridge_note", "接回監控"))   # the labelled list under answers (涵蓋 comes last)
PERF_BOUNDARY = ("「怎麼優化」寫的是哪種用法會碰到哪個機制的極限、原始碼或本機小實驗怎麼證明；"
                 "不寫「快幾成」這類數字，也不做跨資料庫的效能比較。從 issue 來的說法一律是推論。")


# 怎麼優化: usage[].side / failure_modes[].side split each mechanism's tuning into two small tables.
SIDE_DB_TITLE = "調資料庫"
SIDE_OPS_LABEL = "操作與版本"   # side: ops rows sit in the 調資料庫 table with this chip
SIDE_CHIP = BRIDGE_CHIP
# per card: (title of the sql-side table, title of #bad-queries); cards not listed use SIDE_SQL_DEFAULT
SIDE_SQL = {cid: ("調 SQL 與應用", "SQL 與應用：從訊號找到語句")
            for cid in ("mariadb", "mysql", "postgres_exporter", "tidb", "yugabytedb", "clickhouse")}
SIDE_SQL.update({"mongodb_exporter": ("調查詢與應用", "查詢與應用：從訊號找到查詢"),
                 "redis_exporter": ("調指令與應用", "指令與應用：從訊號找到指令")})
SIDE_SQL_DEFAULT = ("調查詢與應用", "查詢與應用：從訊號找到查詢")
SIDE_UNSET_TITLE = "還沒有標是哪一側"
NOT_TUNED = "還沒有寫怎麼調"
TUNE_COLS = "| 做法 | 沒做到會怎樣 | 做了之後看哪個訊號 | 證據 |\n|---|---|---|---|"
TUNE_NOTE = "<small>「做了之後看哪個訊號」由這筆做法避免的失效模式（`prevents`）帶出來：做完之後回頭看那些失效模式的訊號。</small>"
# cards whose usage has bounds or reduces: the cell labels each kind and the note names all three
TUNE_NOTE_SCOPED = ("<small>「做了之後看哪個訊號」由這筆做法避免（`prevents`）、限縮（`bounds`）或降低機會（`reduces`）的"
                    "失效模式帶出來：做完之後回頭看那些失效模式的訊號。</small>")
CONSEQUENCE_LABELS = (("prevents", "避免："), ("bounds", "限縮："), ("reduces", "降低機會："), ("related", "相關："))
# usage fields printed in a detail block after the table (usage_details)
USAGE_DETAIL = (("why", "為什麼有效"), ("limit", "上限"), ("then", "做了之後"), ("cost", "代價"))
# usage[].after: the detail block's 調完看什麼, one sub-list per kind (titles in catalog.USAGE_AFTER_KINDS)
AFTER_TITLE = "調完看什麼"
AFTER_NONE = "沒有訊號"
AFTER_TRIPS = "上限被觸發時："
# added to the note above the small tables when some usage of the card has `after`
TUNE_NOTE_AFTER = ("每個做法的細節另有逐項寫明的「調完看什麼」，分三種：設定有沒有生效、上限有沒有在被觸發、"
                   "既有的訊號會怎麼變。")
QUERIES_TITLE = "對各種查詢"


def scoped(card: dict) -> bool:
    """True when some usage of the card bounds or reduces a failure mode (not only prevents it)."""
    return any(u.get("bounds") or u.get("reduces") for u in card.get("usage") or [])


def has_details(u: dict) -> bool:
    return any(u.get(k) for k, _ in USAGE_DETAIL) or any(bool(u.get(k)) for k in ("also", "versions", "after", "queries"))


def usage_cell_id(card: dict, u: dict) -> str:
    """The id in a usage table: to the detail block on this page when there is one, else to the card's usage."""
    if has_details(u):
        return f"[`{u['id']}`](#u-{u['id']})"
    return f"[`{u['id']}`](../components/{card['id']}.md#usage-{u['id']})"


def usage_details(card: dict, items: list[dict], indent: str = "") -> list[str]:
    """One block per usage with why / limit / then / cost / also / versions: a title line (anchor, id, evidence,
    link to the card) and a labelled list, `---` between blocks."""
    out = []
    for u in [u for u in items if has_details(u)]:
        if out:
            out += [indent + "---", ""]
        out.append(indent + f"<span id=\"u-{u['id']}\"></span>**`{u['id']}`** "
                   f"{chip(USAGE_CHIP[u['evidence']], 'ev-' + u['evidence'])}{marks(u)}"
                   f"（[元件卡](../components/{card['id']}.md#usage-{u['id']})）")
        out.append("")
        lines = [f"- **{label}：**{diag_text(u[k])}" for k, label in USAGE_DETAIL if u.get(k)]
        lines += after_lines(card, u)
        if u.get("queries"):
            out += [indent + x for x in lines] + [""]
            lines = []
            out += [indent + x for x in query_effects(card, u)] + [""]
        for a in u.get("also") or []:
            lines.append(f"- **另外：**{entry_text(a)}")
        if u.get("versions"):
            v = u["versions"]
            lines.append("- **版本：**" + ver_chip(v).strip() + (f" {diag_text(v['note'])}" if v.get("note") else "")
                         + "".join(f"[^{k}]" for k in v.get("refs") or []))
        out += [indent + x for x in lines] + [""]
    return out


def entry_text(a: dict) -> str:
    """One also / after / queries sentence: text, 缺： for inferred, the evidence chip and footnotes."""
    miss = f" 缺：{diag_text(a['missing'])}" if a.get("evidence") == "inferred" and a.get("missing") else ""
    return f"{diag_text(a['text'])}{miss} {ev(a['evidence'])}{marks(a)}"


def none_text(a: dict) -> str:
    """「沒有訊號」 with the counters of the entry: 沒有訊號（`Aborted_clients`）."""
    return AFTER_NONE + (f"（{'、'.join(f'`{c}`' for c in a['counters'])}）" if a.get("counters") else "")


def after_target(card: dict, a: dict) -> str:
    """What an after entry points at: the signal (linked to the card), 沒有訊號, or the metrics."""
    if a.get("signal"):
        return sig_links(card["id"], [a["signal"]])
    if a.get("none"):
        return none_text(a)
    return "、".join(f"`{m}`" for m in a.get("metrics") or [])


def after_lines(card: dict, u: dict) -> list[str]:
    """調完看什麼: one sub-list per kind (setting, trips, effect), one line per entry."""
    entries = [a for a in u.get("after") or [] if isinstance(a, dict)]
    if not entries:
        return []
    out = [f"- **{AFTER_TITLE}：**"]
    for kind, title in C.USAGE_AFTER_KINDS.items():
        xs = [a for a in entries if a.get("kind") == kind]
        if not xs:
            continue
        out.append(f"    - *{title}*")
        out += [f"        - {after_target(card, a)}：{entry_text(a)}" for a in xs]
    return out


def query_effects(card: dict, u: dict) -> list[str]:
    """對各種查詢: 查詢｜作用｜說明 for usage[].queries."""
    qs = {q.get("id"): q for q in card.get("bad_queries") or [] if q.get("id")}
    page = "usage/" + usage_slug(card) + ".md"
    out = [f"**{QUERIES_TITLE}**", "", "| 查詢 | 作用 | 說明 |", "|---|---|---|"]
    for x in u.get("queries") or []:
        q = qs.get(x.get("query"), {"case": x.get("query")})
        out.append(f"| {query_case(card, q, page)} | {esc(x['effect'])} | {esc(entry_text(x))} |")
    return out


def trips_cell(card: dict, u: dict) -> str:
    """上限被觸發時：the signals of the trips entries, deduplicated; '' without trips. Several `none` entries print
    沒有訊號 once (where the first one is), with the counters of all of them, deduplicated. When any trips entry has
    a signal, only the signals are listed (the `none` entries still print in the detail block)."""
    trips = [a for a in u.get("after") or [] if isinstance(a, dict) and a.get("kind") == "trips"]
    if any(a.get("signal") for a in trips):
        trips = [a for a in trips if a.get("signal")]
    nones = [a for a in trips if not a.get("signal") and a.get("none")]
    merged = {"none": True, "counters": list(dict.fromkeys(c for a in nones for c in a.get("counters") or []))}
    bits = list(dict.fromkeys(none_text(merged) if a in nones else after_target(card, a) for a in trips))
    return ("<br>" + AFTER_TRIPS + "、".join(bits)) if bits else ""


def query_case(card: dict, q: dict, page_uri: str) -> str:
    """The case of a bad query, linked to its section on the queries page when it has steps and the card a map."""
    if q.get("steps") and q.get("id") and CM.has_map(card):
        return f"[{esc(q['case'])}]({CM.rel(page_uri, CM.queries_page(card))}#query-{q['id']})"
    if q.get("steps") and q.get("id") and card.get("id") in DB_PAGES:
        # without a map the steps are printed on the usage page
        return f"[{esc(q['case'])}]({CM.page_link(page_uri, 'usage/' + usage_slug(card) + '.md')}#query-{q['id']})"
    return esc(q.get("case", ""))


def side_title(card: dict, side: str | None) -> str:
    if side in ("db", "ops"):
        return SIDE_DB_TITLE if side == "db" else SIDE_OPS_LABEL
    if side == "sql":
        return SIDE_SQL.get(card["id"], SIDE_SQL_DEFAULT)[0]
    return SIDE_UNSET_TITLE


def fm_links(ids) -> str:
    return "、".join(f"[`{x}`](#f-{x})" for x in ids)


def prevented_ids(card: dict) -> set[str]:
    """Failure modes some usage prevents, bounds or reduces (the same judgement as check_trace.py G10)."""
    return {x for u in card.get("usage") or [] for k in ("prevents", "bounds", "reduces") for x in u.get(k) or []}


def consequence_cell(u: dict, labelled: bool = False) -> str:
    """沒做到會怎樣: if_not, then the failure modes it prevents (linked), then 相關：related; — when none.
    labelled (a card with bounds / reduces): 避免：prevents, 限縮：bounds, 降低機會：reduces, 相關：related."""
    parts = []
    if u.get("if_not"):
        parts.append(one_line(u["if_not"]))
    if labelled:
        parts += [label + fm_links(u[k]) for k, label in CONSEQUENCE_LABELS if u.get(k)]
        return "<br>".join(parts) or "—"
    if u.get("prevents"):
        parts.append(fm_links(u["prevents"]))
    if u.get("related"):
        parts.append("相關：" + fm_links(u["related"]))
    return "<br>".join(parts) or "—"


def after_signals(card: dict, u: dict) -> str:
    """做了之後看哪個訊號: detected_by.signals of the failure modes it prevents, bounds or reduces, deduplicated;
    — when none."""
    modes = {f.get("id"): f for f in card.get("failure_modes") or []}
    ids = [x for k in ("prevents", "bounds", "reduces") for x in u.get(k) or []]
    sigs = list(dict.fromkeys(s for x in ids for s in ((modes.get(x) or {}).get("detected_by") or {}).get("signals") or []))
    return sig_links(card["id"], sigs) or "—"


def tune_tables(card: dict, items: list[dict], fms: list[dict]) -> list[str]:
    """怎麼優化、優化後看什麼 for one mechanism: 調資料庫 (db + ops), 調 SQL 與應用 (sql), 還沒有標是哪一側 (usage
    without side); a 還沒有寫怎麼調 row per table for failure modes no usage prevents, bounds or reduces; those without side in one line."""
    cid = card["id"]
    done = prevented_ids(card)
    groups = [("db", [u for u in items if u.get("side") in ("db", "ops")], [f for f in fms if f.get("side") in ("db", "ops")]),
              ("sql", [u for u in items if u.get("side") == "sql"], [f for f in fms if f.get("side") == "sql"]),
              (None, [u for u in items if u.get("side") not in C.SIDES], [])]
    tables = []
    for side, us, fs in groups:
        todo = [f["id"] for f in fs if f.get("id") not in done]
        if not us and not todo:
            continue
        rows = [f"*{side_title(card, side)}*\n", TUNE_COLS]
        for u in us:
            ops = chip(SIDE_OPS_LABEL, SIDE_CHIP) + " " if u.get("side") == "ops" else ""
            rows.append(f"| {ops}{usage_cell_id(card, u)}：{one_line(u['text'])} | "
                        f"{consequence_cell(u, scoped(card))} | {after_signals(card, u)}{trips_cell(card, u)} | "
                        f"{chip(USAGE_CHIP[u['evidence']], 'ev-' + u['evidence'])}{marks(u)} |")
        if todo:
            rows.append(f"| {NOT_TUNED} | {fm_links(todo)} | — | — |")
        tables += rows + [""] + usage_details(card, us)
    unset = [f["id"] for f in fms if f.get("side") not in C.SIDES and f.get("id") not in done]
    if not tables and not unset:
        return []
    out = ["**怎麼優化、優化後看什麼**\n"]
    if tables:
        note = TUNE_NOTE_SCOPED if scoped(card) else TUNE_NOTE
        if any(u.get("after") for u in card.get("usage") or []):
            note = note.replace("</small>", TUNE_NOTE_AFTER + "</small>")
        out += [note + "\n"] + tables
    if unset:
        out.append(f"成因在哪一側還沒有標、也還沒有寫怎麼調：{fm_links(unset)}\n")
    return out


def usage_slug(card: dict) -> str:
    return DB_PAGES[card["id"]][1][:-3]


def usage_groups(card: dict) -> tuple[dict[str, list[dict]], list[dict], list[dict]]:
    """(usage by mechanism id, kind: monitoring, the rest). A dangling mechanism id falls into the rest."""
    mech_ids = {m["id"] for m in card.get("mechanisms") or []}
    by_mech: dict[str, list[dict]] = {m: [] for m in mech_ids}
    monitoring, other = [], []
    for u in card.get("usage") or []:
        if u.get("kind") == "monitoring":
            monitoring.append(u)
        elif u.get("mechanism") in mech_ids:
            by_mech[u["mechanism"]].append(u)
        else:
            other.append(u)
    return by_mech, monitoring, other


def fm_counts(modes: list[dict]) -> str:
    """「3（實測 1／讀碼 1／推論 1）」; 上游 only when present."""
    n = {lv: sum(1 for f in modes if f.get("evidence") == lv) for lv in FM_LEVELS}
    parts = [f"{C.EVIDENCE[lv]} {n[lv]}" for lv in FM_LEVELS if lv != "upstream" or n[lv]]
    return f"{len(modes)}（" + "／".join(parts) + "）"


def not_distinguished(f: dict) -> bool:
    return "not_distinguished" in C.diagnosis_reasons(f)


def diag_why(f: dict) -> list[str]:
    """catalog.diagnosis_reasons as page text (the same judgement as check_trace.py G8)."""
    return [f"訊號分不出成因（{DISTINGUISH_TEXT[f['distinguishes']]}）" if r == "not_distinguished" else DIAG_REASON_TEXT[r]
            for r in C.diagnosis_reasons(f)]


def diag_links(card: dict, f: dict) -> str:
    """「用什麼確認」: the diagnostics covering this failure mode, one per line, linked to #d-<id> with the tool as
    plain text (no code style) and <wbr> after every . and _ so long table names can wrap; 還沒有 when none."""
    return "<br>".join(diag_link(x) for x in C.diagnostics_covering(card, f)) or "還沒有"


def diag_link(x: dict) -> str:
    """One diagnostics entry as a link to #d-<id>: the tool as plain text with <wbr> after every . and _."""
    tool = re.sub(r"([._])", r"\1<wbr>", esc(str(x["tool"]).replace("`", "")))
    return f"[{tool}](#d-{x['id']})"


def diag_text(text) -> str:
    """Free text of a diagnostics field (not in a table): one line, names in backticks, and every * outside
    backticks escaped as \\* so Markdown does not read it as emphasis. esc() is left alone (other pages use it)."""
    parts = re.split(r"(`[^`]*`)", codeify(" ".join(str(text).split())))
    return "".join(p if p.startswith("`") else p.replace("*", "\\*") for p in parts)


def diag_methods(card: dict) -> list[str]:
    """### 診斷方法 {#diagnose-methods}: per kind (fixed order of catalog.DIAG_KINDS) one block per method, no table:
    a title line (anchor, tool, evidence, footnotes, versions, bridge), answers, a labelled list, `---` between."""
    cid = card["id"]
    modes = {f["id"] for f in card.get("failure_modes") or [] if f.get("id")}
    blind = {b["id"] for b in card.get("blind_spots") or [] if b.get("id")}
    diags = [x for x in card.get("diagnostics") or [] if isinstance(x, dict)]
    out = ["### 診斷方法 {#diagnose-methods}\n", DIAG_METHODS_NOTE + "\n"]
    for kind, title in C.DIAG_KINDS.items():
        out.append(f"#### {title} {{#dk-{kind}}}\n")
        items = [x for x in diags if x.get("kind") == kind]
        if not items:
            out.append("卡片沒有列這一類。\n")
            continue
        for i, x in enumerate(items):
            if i:
                out.append("---\n")
            out.append(f"<span id=\"d-{x['id']}\"></span>**{x['tool']}** {ev(x['evidence'])}{marks(x)}"
                       f"{ver_chip(x.get('versions'))} {chip(C.DIAG_BRIDGES[x['bridge']], BRIDGE_CHIP)}\n")
            out.append(diag_text(x["answers"]) + "\n")
            lines = [f"- **{label}：**{diag_text(x[k])}" for k, label in DIAG_DETAIL if x.get(k)]
            covers = []
            for c in x.get("covers") or []:
                if c in modes:
                    covers.append(f"[`{c}`](#f-{c})")
                elif c in blind:
                    covers.append(f"[`{c}`](../components/{cid}.md#blind)")
                else:
                    covers.append(f"`{c}`")
            if covers:
                lines.append("- **涵蓋：**" + "、".join(covers))
            if lines:
                out += lines + [""]
    return out


def sig_links(cid: str, ids) -> str:
    return "、".join(f"[`{s}`](../components/{cid}.md#{s})" for s in ids)


def usage_table(card: dict, items: list[dict], indent: str = "") -> list[str]:
    """#other / #monitoring-setup: 做法｜證據, plus 沒做到會怎樣 when some item has if_not, prevents, bounds, reduces
    or related; the detail blocks (usage_details) after the table."""
    cons = any(u.get(k) for u in items for k in ("if_not", "prevents", "bounds", "reduces", "related"))
    out = [indent + "| 做法 |" + (" 沒做到會怎樣 |" if cons else "") + " 證據 |", indent + "|---|" + ("---|" if cons else "") + "---|"]
    for u in items:
        out.append(indent + f"| {usage_cell_id(card, u)}："
                   f"{esc(codeify(' '.join(str(u['text']).split())))} | "
                   + (f"{consequence_cell(u, scoped(card))} | " if cons else "")
                   + f"{chip(USAGE_CHIP[u['evidence']], 'ev-' + u['evidence'])}{marks(u)} |")
    return out + [""] + usage_details(card, items, indent)


def fm_detect(card: dict, f: dict, blind: dict) -> str:
    d = f.get("detected_by") or {}
    cid = card["id"]
    parts = []
    if d.get("signals"):
        parts.append(sig_links(cid, d["signals"]))
    for bid in d.get("blind_spots") or []:
        parts.append(f"看不到：[{esc(blind[bid]['what'])}](../components/{cid}.md#blind)" if bid in blind else f"看不到：`{bid}`")
    if d.get("accepted"):
        parts.append("不偵測：" + esc(codeify(" ".join(str(d["accepted"]).split()))))
    return "；".join(parts)


def fm_evidence(f: dict) -> str:
    out = ev(f["evidence"]) + marks(f) + ver_chip(f.get("versions"))
    if f.get("sources"):
        out += "<br>issue " + "、".join(esc(s) for s in f["sources"]) + "（issue，不算證據）"
    return out


def usage_page(card: dict) -> str:
    """One database: overview, by mechanism, bad queries, diagnosis, other usage, monitoring setup (collapsed)."""
    cid, name = card["id"], DB_PAGES[card["id"]][0]
    comp = f"../components/{cid}.md"
    mechs = card.get("mechanisms") or []
    modes = card.get("failure_modes") or []
    blind = {b["id"]: b for b in card.get("blind_spots") or [] if b.get("id")}
    by_mech, monitoring, other = usage_groups(card)
    modes_of = {m["id"]: [f for f in modes if f.get("mechanism") == m["id"]] for m in mechs}
    mech_name = {m["id"]: m["name"] for m in mechs}
    sql_title, bq_title = SIDE_SQL.get(cid, SIDE_SQL_DEFAULT)
    done = prevented_ids(card)

    out = [GENERATED, f"# {name}：怎麼用、怎麼監控、怎麼診斷\n", '<div class="at-brief" markdown>\n']
    if card.get("versions_checked"):
        out.append("- **驗證版本**：" + "、".join(f"`{v}`" for v in card["versions_checked"]))
    out += [f"- **資料來自**：[{card['name']}]({comp}) 這張元件卡的欄位（`usage`、`mechanisms`、`failure_modes`、"
            "`bad_queries`、`blind_spots`），這頁不加新的說法。",
            "- **證據等級**：實測是本機實驗量到；讀碼是讀原始碼；文件是官方文件；上游是上游規則；推論是沒有單獨驗證。"
            "註腳是依據；issue 編號只是線索，不算證據。",
            f"- **「效能」的邊界**：{PERF_BOUNDARY}",
            "\n</div>\n",
            '<div class="at-route" markdown>\n',
            "1. [依資源看](#by-resource)", f"1. [{bq_title}](#bad-queries)", "1. [出事當下怎麼診斷](#diagnose)",
            "1. [監控要先設定的](#monitoring-setup)", "\n</div>\n"]

    # 一覽
    out.append("## 一覽 {#overview}\n")
    if mechs:
        out.append("每一列是一個機制和它用到的資源。數字是筆數。\n")
        out.append("| 資源 | 會怎麼壞（實測／讀碼／推論） | 看哪些訊號 | 訊號分不出成因的 | 怎麼優化 |\n|---|---|---|---|---|")
        for m in mechs:
            fms = modes_of[m["id"]]
            sigs = list(dict.fromkeys(s for f in fms for s in (f.get("detected_by") or {}).get("signals") or []))
            nu = len(by_mech[m["id"]])
            todo = sum(1 for f in fms if f.get("id") not in done)
            tune = "；".join(([str(nu)] if nu else []) + ([f"{NOT_TUNED} {todo} 個"] if todo else [])) or "—"
            out.append(f"| [{esc(m['name'])}](#m-{m['id']})：{esc(codeify(m['resource']))} | "
                       f"{fm_counts(fms) if fms else '—'} | {sig_links(cid, sigs) or '—'} | "
                       f"{sum(1 for f in fms if not_distinguished(f))} | {tune} |")
        out.append("")
    else:
        out.append("這個資料庫的機制與失效模式還沒整理。\n")
    out.append(f"另有 {len(other)} 筆[其他設定與限制](#other)、{len(monitoring)} 筆[監控要先設定的](#monitoring-setup)。\n")

    # 依資源
    out.append("## 依資源 {#by-resource}\n")
    if not mechs:
        out.append("這個資料庫的機制與失效模式還沒整理。\n")
    else:
        out.append("每一段依序是：機制怎麼運作 → 會怎麼壞、怎麼觀察 → 怎麼優化、優化後看什麼"
                   f"（依誰動手分成「{SIDE_DB_TITLE}」「{sql_title}」兩個小表，有歸到這個機制的用法才列）。"
                   "「分得出成因嗎」是卡片的 `distinguishes`：同一個訊號上，能不能和別的成因分開；"
                   "要靠診斷、而且有診斷方法涵蓋的，同一格接著連到那些診斷方法。\n")
    for m in mechs:
        out.append(f"### {m['name']}：{m['resource']} {{#m-{m['id']}}}\n")
        out.append(f"{codeify(' '.join(str(m['text']).split()))} {ev(m['evidence'])}{marks(m)}\n")
        fms = modes_of[m["id"]]
        if fms:
            out.append("**會怎麼壞、怎麼觀察**\n")
            out.append("| 用法或設定 | 內部結果 | 怎麼知道 | 分得出成因嗎 | 證據 |\n|---|---|---|---|---|")
            for f in fms:
                dist = DISTINGUISH_TEXT[f["distinguishes"]] if "distinguishes" in f else "沒有標"
                if C.diagnosis_reasons(f) and C.diagnostics_covering(card, f):
                    dist += "<br>→ 用什麼確認：" + "、".join(diag_link(x) for x in C.diagnostics_covering(card, f))
                side = chip(side_title(card, f["side"]), SIDE_CHIP) + " " if f.get("side") in C.SIDES else ""
                out.append(f"| <span id=\"f-{f['id']}\"></span>{side}{esc(codeify(' '.join(str(f['trigger']).split())))} | "
                           f"{esc(codeify(' '.join(str(f['effect']).split())))} | {fm_detect(card, f, blind)} | {dist} | "
                           f"{fm_evidence(f)} |")
            out.append("")
        out += tune_tables(card, by_mech[m["id"]], fms)
        if m.get("not_studied"):
            out.append(f"還沒研究：{codeify(' '.join(str(m['not_studied']).split()))}\n")

    # SQL 與應用：從訊號找到語句 (bad_queries; the title depends on the database)
    out.append(f"## {bq_title} {{#bad-queries}}\n")
    sql_diags = {x["id"] for f in modes if f.get("side") == "sql" for x in C.diagnostics_covering(card, f)}
    if sql_diags:
        out.append("成因在這一側（`side: sql`）的失效模式，用這些診斷方法確認："
                   + "、".join(diag_link(x) for x in card["diagnostics"] if isinstance(x, dict) and x.get("id") in sql_diags) + "。\n")
    bq = card.get("bad_queries") or []
    if bq:
        out.append("| 情況 | 看得到 | 看不到 | 訊號 |\n|---|---|---|---|")
        for q in bq:
            out.append(f"| {query_case(card, q, 'usage/' + usage_slug(card) + '.md')}{marks(q)} | {esc(codeify(' '.join(str(q.get('visible', '')).split())))} | "
                       f"{esc(codeify(' '.join(str(q.get('not_visible', '')).split())))} | {sig_links(cid, q.get('signals') or [])} |")
        out.append("")
        if not CM.has_map(card):
            # without a map the steps and spreads are printed here (on a card with a map: the queries page)
            for q in CM.query_cases(card):
                out.append(f"### {q['case']} {{#query-{q['id']}}}\n")
                if q.get("definition"):
                    out.append(" ".join(str(q["definition"]).split()) + "\n")
                out += CM.query_md(card, q, 'usage/' + usage_slug(card) + '.md')
                if q.get("order_note"):
                    out.append(f"<small>順序：{' '.join(str(q['order_note']).split())}</small>\n")
                out += CM.query_limits_md(card, q, 'usage/' + usage_slug(card) + '.md')
        out += CM.not_covered_md(card, 'usage/' + usage_slug(card) + '.md')
    else:
        out.append("卡片還沒有整理寫得不好的查詢。\n")

    # 出事當下怎麼診斷
    out.append("## 出事當下怎麼診斷 {#diagnose}\n")
    out.append("### 要靠診斷才知道成因的失效模式 {#diagnose-modes}\n")
    rows = []
    has_diag = bool(card.get("diagnostics"))
    for f in modes:
        d = f.get("detected_by") or {}
        why = diag_why(f)
        if not why:
            continue
        cell = "、".join(why)
        if d.get("signals"):
            cell += "<br>訊號：" + sig_links(cid, d["signals"])
        lack = [f"[{esc(blind[b]['what'])}]({comp}#blind)" if b in blind else f"`{b}`" for b in d.get("blind_spots") or []]
        if lack:
            cell += "<br>缺：" + "；".join(lack)
        if d.get("accepted"):
            cell += "<br>" + esc(codeify(" ".join(str(d["accepted"]).split())))
        rows.append(f"| [{esc(mech_name.get(f['mechanism'], f['mechanism']))}](#m-{f['mechanism']})："
                    f"[{esc(codeify(' '.join(str(f['trigger']).split())))}](#f-{f['id']}) | {cell} |"
                    + (f" {diag_links(card, f)} |" if has_diag else ""))
    if not mechs:
        out.append("這個資料庫的失效模式還沒整理。\n")
    elif rows:
        out.append("三種情況：訊號分不出成因（`distinguishes` 是否或部分）、有一塊 exporter 看不到（缺的那一塊寫在同一格）、"
                   "沒有訊號（卡片寫明接受不偵測的理由）。\n")
        out.append("| 失效模式 | 為什麼要診斷 |" + (" 用什麼確認 |" if has_diag else "")
                   + "\n|---|---|" + ("---|" if has_diag else ""))
        out += rows + [""]
    else:
        out.append("沒有這類失效模式。\n")
    if has_diag:
        out += diag_methods(card)
    out.append("### exporter 看不到、卡片有寫方案的 {#diagnose-blind}\n")
    opts = [b for b in card.get("blind_spots") or [] if b.get("options")]
    if opts:
        out.append("| 範圍 | 為什麼 | 方案 |\n|---|---|---|")
        for b in opts:
            out.append(f"| [{esc(b['what'])}]({comp}#blind) | {esc(codeify(b.get('why', '')))} | {esc(codeify(b['options']))} |")
        out.append("")
    else:
        out.append("卡片還沒有寫方案的項目。\n")
    out.append(f"全部 {len(card.get('blind_spots') or [])} 項看不到的痕跡見元件卡的[目前無法觀測的痕跡]({comp}#blind)。\n")
    out.append("### 資料庫內的歷史與診斷 {#diagnose-history}\n")
    page = DB_PAGES[cid][1]
    links = [f"[監控模型：{name} 那一節](../targets/models.md#{MODELS_ANCHOR.get(page, page[:-3])})"]
    if cid == "mariadb":
        links.append("[查詢與 session 分析](../targets/mariadb-ash.md)")
    out.append("、".join(links) + "。\n")
    if not card.get("diagnostics"):
        out.append("診斷方法的整理還沒做。\n")

    # 其他設定與限制
    out.append("## 其他設定與限制 {#other}\n")
    if other:
        out.append("沒有歸到機制、也不是為了監控要做的設定。\n")
        out += usage_table(card, other)
    else:
        out.append("沒有。\n")

    # 監控要先設定的（放最後、收合）
    out.append("## 監控要先設定的 {#monitoring-setup}\n")
    if monitoring:
        out.append(f"exporter、collector、帳號這類為了監控要做的設定，和元件卡的[正確使用]({comp}#usage)是同一批項目。\n")
        out.append(f'??? note "展開：監控要先設定的（{len(monitoring)} 筆）"\n')
        out += usage_table(card, monitoring, indent="    ")
    else:
        out.append(f"還沒有標成為了監控要做的設定的用法；全部用法見元件卡的[正確使用]({comp}#usage)。\n")
    out.append(f"\n<small>來源檔：[`{card['_path']}`]({C.REPO_URL}/blob/main/{card['_path']})</small>\n")
    return "\n".join(out)


def usage_index(cards: list[dict]) -> str:
    """docs/usage/index.md: who it is for, three layers, bridges, database × theme, per-database counts."""
    dbs = [c for c in cards if c["id"] in DB_PAGES]
    dbs.sort(key=lambda c: list(DB_PAGES).index(c["id"]))
    # front matter first: the theme table is wide, so this page gives up the right-hand table of contents
    out = ["---\nhide:\n  - toc\n---\n", GENERATED, "# 資料庫使用\n", '<div class="at-brief" markdown>\n',
           "- **給誰**：用資料庫的人（DBA、寫 SQL 的開發者）。",
           "- **和「資料庫與主機」的差別**：[那邊](../targets/index.md)是監控的目錄（訊號、規則、看不到什麼）；"
           "這邊從用法出發，每個資源回答會怎麼壞、怎麼監控、出事當下怎麼診斷、怎麼優化。",
           "- **資料來自**：元件卡的欄位，這裡不加新的說法。",
           f"- **「效能」的邊界**：{PERF_BOUNDARY}實驗量到的數字照 lab 結果原樣引用。",
           "\n</div>\n",
           "## 怎麼讀 {#how-to-read}\n",
           "每頁「依資源看」的每個機制一段，照下面的順序讀；最後一步回到觀察。\n",
           "| 步驟 | 在每頁的哪裡 |\n|---|---|",
           "| 1 架構 | 機制段開頭：這個機制怎麼運作 |",
           "| 2 會怎麼壞 | 「會怎麼壞、怎麼觀察」表的「用法或設定」「內部結果」 |",
           "| 3 觀察 | 同一張表的「怎麼知道」；要先做的設定在「監控要先設定的」 |",
           "| 4 診斷 | 同一張表「分得出成因嗎」的「→ 用什麼確認」，以及「出事當下怎麼診斷」；"
           "成因在 SQL 與應用這一側時，先看「SQL 與應用：從訊號找到語句」（MongoDB、Valkey 是查詢與指令） |",
           f"| 5 優化 | 「怎麼優化、優化後看什麼」：「{SIDE_DB_TITLE}」與「調 SQL 與應用」兩個小表"
           f"（MongoDB、Valkey 是調查詢、調指令）；「{NOT_TUNED}」是知道會壞、卡片還沒有寫怎麼調 |",
           "| 6 回頭觀察 | 同一個小表的「做了之後看哪個訊號」 |",
           "",
           "## 三層 {#layers}\n",
           "| 層 | 做什麼 | 在每頁的哪裡 |\n|---|---|---|",
           "| 持續監控 | exporter 或內建端點輸出的訊號，接成告警 | 「依資源看」的「會怎麼壞、怎麼觀察」（「怎麼知道」那一欄）、「監控要先設定的」 |",
           "| 出事當下的診斷 | 告警之後確認成因；訊號分不出成因或 exporter 看不到的部分 | 「出事當下怎麼診斷」 |",
           "| 事後回查 | 資料庫自己留的歷史，見[監控模型](../targets/models.md#tradeoffs)的 (d) 那一列 | 「出事當下怎麼診斷」最後的連結 |",
           ""]
    out.append("## 監控和診斷之間的橋 {#bridges}\n")
    out.append("每個診斷方法都寫明怎麼接回監控（卡片 `diagnostics` 的 `bridge`）。exporter 只接得起數得出來的東西；"
               "文字細節、scrape 間隔之間就消失的事件、連線打滿時 exporter 自己也連不進去的情況，要靠其他幾座。\n")
    out.append("| 橋 | 意思 | 診斷方法（各資料庫合計） |\n|---|---|---|")
    for b, title in C.DIAG_BRIDGES.items():
        n = sum(1 for c in dbs for x in c.get("diagnostics") or [] if isinstance(x, dict) and x.get("bridge") == b)
        out.append(f"| {chip(title, BRIDGE_CHIP)} | {BRIDGE_MEANING[b]} | {n} |")
    out.append("")
    # only the themes some mechanism uses, in the fixed order of MECHANISM_THEMES
    used = {m.get("theme") for c in dbs for m in c.get("mechanisms") or []}
    themes = [t for t in C.MECHANISM_THEMES if t in used]
    unthemed = any(not m.get("theme") or m["theme"] not in C.MECHANISM_THEMES for c in dbs for m in c.get("mechanisms") or [])
    cols = themes + ([None] if unthemed else [])
    out.append("## 資料庫 × 主題 {#themes}\n")
    out.append("數字是那個主題的失效模式數，連到該頁第一個屬於這個主題的機制段；「—」是沒有這個主題的機制。"
               "主題只是導覽分組，不是事實宣稱。"
               + (f"機制還沒標主題時歸在「{UNTHEMED}」。" if unthemed else "") + "\n")
    out.append("| 資料庫 | " + " | ".join(C.MECHANISM_THEMES[t] if t else UNTHEMED for t in cols) + " |")
    out.append("|---|" + "---|" * len(cols))
    for c in dbs:
        slug = usage_slug(c)
        mechs = c.get("mechanisms") or []
        if not mechs:
            out.append(f"| [{DB_PAGES[c['id']][0]}]({slug}.md) | 還沒整理 |" + " |" * (len(cols) - 1))
            continue
        row = []
        for t in cols:
            ms = [m for m in mechs if (m.get("theme") if m.get("theme") in C.MECHANISM_THEMES else None) == t]
            if not ms:
                row.append("—")
                continue
            ids = {m["id"] for m in ms}
            n = sum(1 for f in c.get("failure_modes") or [] if f.get("mechanism") in ids)
            row.append(f"[{n}]({slug}.md#m-{ms[0]['id']})")
        out.append(f"| [{DB_PAGES[c['id']][0]}]({slug}.md) | " + " | ".join(row) + " |")
    out.append("")
    out.append("## 各資料庫一覽 {#databases}\n")
    out.append("| 資料庫 | 用法 | 機制 | 失效模式（實測／讀碼／推論） | 訊號分不出成因的 | 看不到的項目 | 要靠診斷的失效模式 | "
               "其中還沒有診斷方法的 | 診斷方法 |\n|---|---|---|---|---|---|---|---|---|")
    for c in dbs:
        slug = usage_slug(c)
        modes = c.get("failure_modes") or []
        mechs = c.get("mechanisms") or []
        diags = c.get("diagnostics") or []
        out.append(f"| [{DB_PAGES[c['id']][0]}]({slug}.md) | {len(c.get('usage') or [])} | "
                   f"{f'[{len(mechs)}]({slug}.md#by-resource)' if mechs else '還沒整理'} | "
                   f"{fm_counts(modes) if modes else '—'} | {sum(1 for f in modes if not_distinguished(f)) if modes else '—'} | "
                   f"[{len(c.get('blind_spots') or [])}](../components/{c['id']}.md#blind) | "
                   f"{sum(1 for f in modes if C.diagnosis_reasons(f)) if modes else '—'} | "
                   f"{len(C.undiagnosed_modes(c)) if modes else '—'} | "
                   f"{f'[{len(diags)}]({slug}.md#diagnose-methods)' if diags else '還沒整理'} |")
    out.append("")
    return "\n".join(out)


def main() -> int:
    sources, contracts, cards = C.load_sources(), C.load_contracts(), C.load_components()
    comp_dir = os.path.join(C.ROOT, "docs", "components")
    ref_dir = os.path.join(C.ROOT, "docs", "reference")
    os.makedirs(comp_dir, exist_ok=True)
    os.makedirs(ref_dir, exist_ok=True)
    for card in cards:
        with open(os.path.join(comp_dir, f"{card['id']}.md"), "w", encoding="utf-8") as f:
            f.write(component_page(card, sources, contracts))
    by_id = {c["id"]: c for c in cards}
    for old_id, info in MOVED.items():
        if old_id not in by_id:
            with open(os.path.join(comp_dir, f"{old_id}.md"), "w", encoding="utf-8") as f:
                f.write(moved_page(old_id, info, by_id))
    with open(os.path.join(comp_dir, "index.md"), "w", encoding="utf-8") as f:
        f.write(index_page(cards))
    with open(os.path.join(ref_dir, "sources.md"), "w", encoding="utf-8") as f:
        f.write(sources_page(sources))
    with open(os.path.join(C.ROOT, "docs", "targets", "index.md"), "w", encoding="utf-8") as f:
        f.write(targets_overview(cards))
    with open(os.path.join(ref_dir, "terms.md"), "w", encoding="utf-8") as f:
        f.write(terms_page(C.load_terms()))
    usage_dir = os.path.join(C.ROOT, "docs", "usage")
    os.makedirs(usage_dir, exist_ok=True)
    with open(os.path.join(usage_dir, "index.md"), "w", encoding="utf-8") as f:
        f.write(usage_index(cards))
    db_cards = [c for c in cards if c["id"] in DB_PAGES]
    for card in db_cards:
        with open(os.path.join(usage_dir, DB_PAGES[card["id"]][1]), "w", encoding="utf-8") as f:
            f.write(usage_page(card))
    M.write_map(cards)
    print(f"wrote {len(cards)} component pages, index, sources, {len(db_cards)} usage pages, catalog/map.yaml")
    return 0


if __name__ == "__main__":
    sys.exit(main())
