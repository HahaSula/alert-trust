"""catalog/map.yaml generation and the five-section layout of the generated component pages."""
import os
import re
import sys
import tempfile
import unittest

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import build_map as M  # noqa: E402
import build_pages as B  # noqa: E402
import catalog as C  # noqa: E402

ORDER = ["architecture", "usage", "observe", "misuse", "blind"]
DBS = {"mysql", "mariadb", "postgres_exporter", "redis_exporter", "mongodb_exporter", "etcd", "tidb", "yugabytedb", "clickhouse"}


def fake_card(**kw):
    c = {"_path": "catalog/targets/t.yaml", "id": "t", "name": "T", "kind": "target", "family": "database",
         "status": "draft", "role": "測試用", "architecture": "architecture/db-kv.md",
         "usage": [{"id": "acct", "text": "帳號", "evidence": "doc", "refs": ["r1"]}],
         "signals": [
             {"id": "up-ok", "section": "observe", "tier": 1, "question": "活著嗎", "signal": "up", "metrics": ["up"],
              "evaluate_on": "observer", "evidence": "code", "source": "s", "upstream": {"status": "no"}, "rules": []},
             {"id": "too-slow", "section": "misuse", "tier": 2, "question": "太慢嗎", "signal": "x", "metrics": [],
              "evaluate_on": "self", "evidence": "tested", "source": "s", "upstream": {"status": "yes"}, "rules": []}],
         "bad_queries": [{"case": "全表掃描", "signals": ["too-slow"], "visible": "看得到", "not_visible": "看不到", "refs": ["r1"]}],
         "blind_spots": [{"what": "鎖的持有者", "category": "exporter", "why": "沒查", "workaround": "w", "options": "建議：自訂查詢"}]}
    c.update(kw)
    return c


class MapTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cards = C.load_components()
        cls.map = M.build_map(cls.cards)

    def test_sections_and_plugins(self):
        self.assertEqual([s["id"] for s in self.map["sections"]], ORDER)
        plugins = self.map["plugins"]
        self.assertNotIn("depends", plugins[M.CORE])
        for name, p in plugins.items():
            if name != M.CORE:
                self.assertEqual(p["depends"], [M.CORE], name)
        self.assertEqual(plugins["alert-trust-host"]["cards"], ["host"])
        self.assertEqual(plugins["alert-trust-postgresql"]["cards"], ["postgres_exporter"])
        self.assertEqual({c for p, i in plugins.items() if p not in (M.CORE, "alert-trust-host") for c in i["cards"]}, DBS)

    def test_every_card_once_and_sections_partition_signals(self):
        owners = [c for p in self.map["plugins"].values() for c in p["cards"]]
        self.assertEqual(sorted(owners), sorted(c["id"] for c in self.cards))
        for card in self.cards:
            e = self.map["cards"][card["id"]]
            self.assertTrue(e["plugin"])
            self.assertEqual(e["usage"], [u["id"] for u in card.get("usage") or []])
            self.assertEqual(sorted(e["observe"] + e["misuse"] + e.get("unsectioned", [])),
                             sorted(s["id"] for s in card["signals"]))
            self.assertEqual(len(e["blind"]), len(card.get("blind_spots") or []))
            self.assertEqual([q["case"] for q in e["bad_queries"]], [q["case"] for q in card.get("bad_queries") or []])
            if card["id"] in DBS:
                self.assertTrue(os.path.exists(os.path.join(ROOT, "docs", e["guide"])), e["guide"])

    def test_render_is_marked_and_round_trips(self):
        text = M.render(self.map)
        self.assertIn("產生的檔案，不要手改", text.splitlines()[0])
        self.assertEqual(yaml.safe_load(text), self.map)
        self.assertEqual(text, M.render(M.build_map(self.cards)))

    def test_check_map_stale_missing_and_plugin(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "map.yaml")
            self.assertTrue(any("不存在" in e for e in M.check_map(self.cards, path)))
            M.write_map(self.cards, path)
            self.assertEqual(M.check_map(self.cards, path), [])
            with open(path, "a", encoding="utf-8") as f:
                f.write("# edited\n")
            self.assertTrue(any("過期" in e for e in M.check_map(self.cards, path)))
            errs = M.check_map(self.cards + [fake_card()], path)
            self.assertTrue(any("剛好屬於一個 plugin" in e for e in errs))
            bad = fake_card(id="t2", signals=[dict(fake_card()["signals"][0], id="observe-exporter")])
            self.assertTrue(any("段落錨點" in e for e in M.check_map([bad], path)))

    def test_committed_map_is_current(self):
        self.assertEqual(M.check_map(self.cards), [])


def headings(page: str) -> list[tuple[int, str]]:
    return [(len(m.group(1)), m.group(2)) for m in re.finditer(r"^(#{2,4}) .*\{#([a-z0-9-]+)\}\s*$", page, re.M)]


class ComponentPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sources, cls.contracts = C.load_sources(), C.load_contracts()

    def page(self, card):
        return B.component_page(card, self.sources, self.contracts)

    def test_fake_card_layout(self):
        sources = {"s": {"title": "S", "visibility": "public", "url": "https://example.invalid"}}
        old = B._RULES
        B._RULES = {}
        try:
            page = B.component_page(fake_card(), sources, {})
        finally:
            B._RULES = old
        top = [a for lvl, a in headings(page) if lvl == 2]
        self.assertEqual(top, ORDER)
        sec = {a: page.index("{#" + a + "}") for a in ORDER + ["bad-query-table", "up-ok", "too-slow"]}
        self.assertTrue(sec["observe"] < sec["up-ok"] < sec["misuse"] < sec["too-slow"] < sec["bad-query-table"] < sec["blind"])
        self.assertIn('<span id="usage-acct"></span>', page)
        self.assertIn("at-ev-doc", page)
        self.assertIn("[`too-slow`](#too-slow)", page)
        self.assertIn("建議：自訂查詢", page)

    def test_usage_if_not_column(self):
        sources = {"s": {"title": "S", "visibility": "public", "url": "https://example.invalid"}}
        old = B._RULES
        B._RULES = {}
        try:
            plain = B.component_page(fake_card(), sources, {})
            c = fake_card(usage=[{"id": "acct", "text": "帳號", "evidence": "doc", "refs": ["r1"], "if_not": "抓不到 | 任何東西"},
                                 {"id": "other", "text": "另一筆", "evidence": "doc", "refs": ["r1"]}])
            page = B.component_page(c, sources, {})
        finally:
            B._RULES = old
        self.assertIn("| 項目 | 說明 | 證據 |\n|---|---|---|", plain)
        self.assertNotIn("沒做到會怎樣", plain)
        self.assertIn("| 項目 | 說明 | 沒做到會怎樣 | 證據 |\n|---|---|---|---|", page)
        self.assertIn('`acct` | 帳號 | 抓不到 \\| 任何東西 | <span class="at-chip at-ev-doc">', page)
        self.assertIn('`other` | 另一筆 | — | <span class="at-chip at-ev-doc">', page)

    def test_real_cards_keep_every_anchor(self):
        rules = C.load_rules()
        wanted: dict[str, set[str]] = {}
        for rule in rules.values():
            m = re.search(r"/components/([a-z0-9_]+)/#([a-z0-9-]+)$", (rule.get("annotations") or {}).get("runbook_url", ""))
            if m:
                wanted.setdefault(m.group(1), set()).add(m.group(2))
        for card in C.load_components():
            page = self.page(card)
            hs = headings(page)
            ids = [a for _, a in hs]
            self.assertEqual([a for lvl, a in hs if lvl == 2], ORDER, card["id"])
            self.assertEqual(len(ids), len(set(ids)), f"{card['id']}: duplicate anchors")
            for s in card["signals"]:
                self.assertEqual(ids.count(s["id"]), 1, f"{card['id']}#{s['id']}")
                where = "observe" if s.get("section") == "observe" else "misuse"
                pos = page.index("{#" + s["id"] + "}")
                self.assertLess(page.index("{#" + where + "}"), pos)
                self.assertLess(pos, page.index("{#" + ORDER[ORDER.index(where) + 1] + "}"))
            self.assertLessEqual(wanted.get(card["id"], set()), set(ids), card["id"])
            for b in card.get("blind_spots") or []:
                if b.get("section"):
                    self.assertIn(f"](../{b['section']})", page)

    def test_targets_overview_has_section_counts(self):
        cards = C.load_components()
        page = B.targets_overview(cards)
        self.assertIn("{#sections}", page)
        pg = next(c for c in cards if c["id"] == "postgres_exporter")
        n = B.section_counts(pg)
        self.assertIn(f"[{n['usage']}](../components/postgres_exporter.md#usage)", page)
        self.assertIn(f"[{n['blind']}](../components/postgres_exporter.md#blind)", page)


def usage_card(**kw):
    """A fake database card for docs/usage/: two mechanisms, four failure modes, usage in every group."""
    c = fake_card(
        id="mysql",
        usage=[{"id": "u-mech", "text": "用法甲", "evidence": "code", "refs": ["r1"], "mechanism": "lock"},
               {"id": "u-mon", "text": "帳號", "evidence": "doc", "refs": ["r1"], "kind": "monitoring"},
               {"id": "u-plain", "text": "其他", "evidence": "tested", "refs": ["r2"]}],
        mechanisms=[{"id": "lock", "name": "Row lock", "resource": "列鎖", "text": "鎖到 commit", "evidence": "code",
                     "refs": ["r1"], "theme": "locks"},
                    {"id": "conn", "name": "連線", "resource": "名額", "text": "每條連線一個名額", "evidence": "inferred",
                     "not_studied": "還沒讀 thread pool"}],
        failure_modes=[
            {"id": "fm-sig", "mechanism": "lock", "trigger": "不 commit", "effect": "排隊", "evidence": "tested",
             "refs": ["r1"], "detected_by": {"signals": ["too-slow"]}, "distinguishes": True},
            {"id": "fm-partial", "mechanism": "lock", "trigger": "反向更新", "effect": "deadlock", "evidence": "inferred",
             "detected_by": {"signals": ["too-slow"]}, "distinguishes": "partial", "sources": ["MDEV-1"]},
            {"id": "fm-blind", "mechanism": "lock", "trigger": "掃描", "effect": "等鎖", "evidence": "code", "refs": ["r2"],
             "detected_by": {"signals": ["too-slow"], "blind_spots": ["holder"]}},
            {"id": "fm-nosig", "mechanism": "lock", "trigger": "舊版本", "effect": "計數不同", "evidence": "inferred",
             "detected_by": {"signals": ["too-slow"]}},
            {"id": "fm-acc", "mechanism": "lock", "trigger": "重置連線", "effect": "讀到舊資料", "evidence": "inferred",
             "detected_by": {"accepted": "不會留下計數"}}],
        blind_spots=[{"id": "holder", "what": "鎖的持有者", "category": "exporter", "why": "沒查", "workaround": "w",
                      "options": "建議：自訂查詢"}])
    c.update(kw)
    return c


USAGE_DIAGS = [
    {"id": "lock-waits", "kind": "builtin-live", "tool": "`sys.innodb_lock_waits`", "answers": "誰在等誰",
     "needs": "要開 performance_schema", "cost": "每次查詢掃一次", "covers": ["fm-partial", "holder"], "bridge": "runbook",
     "bridge_note": "告警後查", "evidence": "code", "refs": ["r1"]},
    {"id": "status-var", "kind": "builtin-live", "tool": "`SHOW STATUS`", "answers": "計數", "bridge": "collector",
     "bridge_note": "collect.global_status", "evidence": "code", "refs": ["r1"]},
    {"id": "history", "kind": "builtin-history", "tool": "`events_statements_history`", "answers": "最近的語句",
     "keeps": "每個 thread 10 筆，重啟後不在", "covers": ["fm-acc"], "bridge": "sampler", "evidence": "inferred",
     "versions": {"min": "8.0"}},
    {"id": "digest", "kind": "builtin-history", "tool": "`events_statements_summary_by_digest`", "answers": "依 digest 累計",
     "bridge": "custom-query", "evidence": "inferred"},
    {"id": "deadlock-log", "kind": "self-diagnosis", "tool": "`innodb_print_all_deadlocks`", "answers": "每次 deadlock",
     "limits": "不顯示 deadlock 之前的語句", "covers": ["nope"], "bridge": "log", "evidence": "tested", "refs": ["r2"]},
    {"id": "pt-stalk", "kind": "external-tool", "tool": "pt-stalk", "answers": "門檻觸發時收集現場",
     "bridge": "triggered-capture", "evidence": "inferred"},
]


def diag_card(**kw):
    """usage_card with diagnostics: four kinds, six bridges, covers pointing at a failure mode, a blind spot and a
    missing id, one item with limits, one with keeps, items without cost."""
    return usage_card(diagnostics=[dict(x) for x in USAGE_DIAGS], **kw)


class UsagePageTest(unittest.TestCase):
    ANCHORS = ["overview", "by-resource", "bad-queries", "diagnose", "other", "monitoring-setup"]

    def test_classified_layout(self):
        page = B.usage_page(usage_card())
        self.assertTrue(page.startswith(B.GENERATED))
        self.assertIn("# MySQL：怎麼用、怎麼監控、怎麼診斷", page)
        self.assertEqual([a for lvl, a in headings(page) if lvl == 2], self.ANCHORS)
        pos = [page.index("{#" + a + "}") for a in self.ANCHORS]
        self.assertEqual(pos, sorted(pos))
        self.assertIn("{#m-lock}", page)
        self.assertIn("{#m-conn}", page)
        self.assertIn('class="at-brief"', page)
        self.assertIn('class="at-route"', page)
        lock = page[page.index("{#m-lock}"):page.index("{#m-conn}")]
        # 機制說明 → 會怎麼壞、怎麼觀察 → 怎麼優化、優化後看什麼, usage keeps the link back to the component card
        self.assertLess(lock.index("鎖到 commit"), lock.index("**會怎麼壞、怎麼觀察**"))
        self.assertLess(lock.index("**會怎麼壞、怎麼觀察**"), lock.index("**怎麼優化、優化後看什麼**"))
        self.assertIn("[`u-mech`](../components/mysql.md#usage-u-mech)：用法甲", lock)
        self.assertIn("[`too-slow`](../components/mysql.md#too-slow)", lock)
        self.assertIn("看不到：[鎖的持有者](../components/mysql.md#blind)", lock)
        self.assertIn("不偵測：不會留下計數", lock)
        self.assertIn("issue MDEV-1（issue，不算證據）", lock)
        self.assertNotIn("[^MDEV-1]", page)
        fm_rows = {r.split("</span>")[0].split('"')[1]: r for r in lock.splitlines() if r.startswith('| <span id="f-')}
        self.assertEqual(len(fm_rows), 5)
        self.assertIn("| 是 |", fm_rows["f-fm-sig"])
        self.assertIn("| 部分 |", fm_rows["f-fm-partial"])
        self.assertIn("| 沒有標 |", fm_rows["f-fm-nosig"])
        self.assertIn("[^r1]", fm_rows["f-fm-sig"])
        # 連線 has no usage and no failure mode: the subsection is omitted, the overview shows —
        conn = page[page.index("{#m-conn}"):page.index("{#bad-queries}")]
        self.assertNotIn("怎麼優化", conn)
        self.assertIn("還沒研究：還沒讀 thread pool", conn)
        self.assertIn("| [連線](#m-conn)：名額 | — | — | 0 | — |", page)
        self.assertIn("| [Row lock](#m-lock)：列鎖 | 5（實測 1／讀碼 1／推論 3） | [`too-slow`](../components/mysql.md#too-slow) | 1 | "
                      "1；還沒有寫怎麼調 5 個 |", page)

    def test_diagnose_lists_the_three_kinds_only(self):
        page = B.usage_page(usage_card())
        diag = page[page.index("{#diagnose}"):page.index("{#other}")]
        for fid in ("fm-partial", "fm-blind", "fm-acc"):
            self.assertIn(f"(#f-{fid})", diag)
        for fid in ("fm-sig", "fm-nosig"):
            self.assertNotIn(f"(#f-{fid})", diag)
        self.assertIn("建議：自訂查詢", diag)
        self.assertIn("../targets/models.md#mysql", diag)
        self.assertIn("診斷方法的整理還沒做", diag)

    def test_groups_monitoring_and_other(self):
        page = B.usage_page(usage_card())
        other = page[page.index("{#other}"):page.index("{#monitoring-setup}")]
        mon = page[page.index("{#monitoring-setup}"):]
        self.assertIn("u-plain", other)
        self.assertNotIn("u-mon", other)
        self.assertIn('??? note "展開：監控要先設定的（1 筆）"', mon)
        self.assertIn("    | [`u-mon`](../components/mysql.md#usage-u-mon)", mon)
        self.assertIn("../components/mysql.md#usage)", mon)

    def test_nothing_classified(self):
        c = usage_card()
        for u in c["usage"]:
            u.pop("mechanism", None)
            u.pop("kind", None)
        for m in c["mechanisms"]:
            m.pop("theme", None)
        page = B.usage_page(c)
        self.assertNotIn("| 做法 | 沒做到會怎樣 |", page[page.index("{#by-resource}"):page.index("{#bad-queries}")])
        other = page[page.index("{#other}"):page.index("{#monitoring-setup}")]
        for uid in ("u-mech", "u-mon", "u-plain"):
            self.assertIn(uid, other)
        self.assertNotIn("??? note", page)
        idx = B.usage_index([c])
        self.assertIn("| 未分類 |", idx)
        self.assertIn("[5](mysql.md#m-lock)", idx)

    def test_card_without_mechanisms(self):
        c = usage_card(id="etcd", mechanisms=[], failure_modes=[])
        for u in c["usage"]:
            u.pop("mechanism", None)
        page = B.usage_page(c)
        self.assertEqual([a for lvl, a in headings(page) if lvl == 2], self.ANCHORS)
        self.assertIn("這個資料庫的機制與失效模式還沒整理", page)
        self.assertNotIn("{#m-", page)
        idx = B.usage_index([usage_card(), c])
        self.assertIn("| [etcd](etcd.md) | 還沒整理 |", idx)
        self.assertIn("[5](mysql.md#m-lock)", idx)     # theme locks
        self.assertIn("[0](mysql.md#m-conn)", idx)     # no theme: 未分類
        c2 = usage_card()
        c2["mechanisms"][1]["theme"] = "connections"
        self.assertNotIn("未分類", B.usage_index([c2, c]))

    def test_without_diagnostics_no_methods_section(self):
        page = B.usage_page(usage_card())
        self.assertNotIn("diagnose-methods", page)
        self.assertNotIn("用什麼確認", page)
        self.assertEqual(B.usage_page(usage_card(diagnostics=[])), page)

    def test_diagnose_modes_layout(self):
        page = B.usage_page(usage_card())
        modes = page[page.index("{#diagnose-modes}"):page.index("{#diagnose-blind}")]
        self.assertIn("（缺的那一塊寫在同一格）", modes)
        self.assertIn("| 失效模式 | 為什麼要診斷 |\n|---|---|\n", modes)
        self.assertNotIn("缺什麼", modes)
        rows = {r.split("(#f-")[1].split(")")[0]: r for r in modes.splitlines() if "(#f-" in r}
        # 原因 → 訊號 → 缺 → accepted text, all in one cell
        self.assertTrue(rows["fm-blind"].endswith("| 有一塊 exporter 看不到<br>訊號：[`too-slow`](../components/mysql.md#too-slow)"
                                                  "<br>缺：[鎖的持有者](../components/mysql.md#blind) |"), rows["fm-blind"])
        self.assertTrue(rows["fm-acc"].endswith("| 沒有訊號<br>不會留下計數 |"), rows["fm-acc"])   # no signals: no 訊號 line
        self.assertTrue(rows["fm-partial"].endswith("| 訊號分不出成因（部分）<br>訊號：[`too-slow`](../components/mysql.md#too-slow) |"))
        for r in rows.values():
            self.assertEqual(r.count(" | "), 1, r)

    @staticmethod
    def method_blocks(page):
        """{d-<id>: the block of one method} in #diagnose-methods (title line up to the next method, --- or heading)."""
        sec = page[page.index("{#diagnose-methods}"):page.index("{#diagnose-blind}")]
        out = {}
        for chunk in re.split(r'(?=<span id="d-)', sec)[1:]:
            block = re.split(r"\n(?:---\n|####|###)", chunk)[0]
            out[chunk.split('"')[1]] = block.rstrip("\n")
        return sec, out

    def test_diagnose_methods(self):
        page = B.usage_page(diag_card())
        self.assertEqual([a for lvl, a in headings(page) if lvl == 2], self.ANCHORS)
        diag = page[page.index("{#diagnose}"):page.index("{#other}")]
        pos = [diag.index("{#" + a + "}") for a in ("diagnose-modes", "diagnose-methods", "diagnose-blind", "diagnose-history")]
        self.assertEqual(pos, sorted(pos))
        self.assertNotIn("診斷方法的整理還沒做", diag)
        methods, blocks = self.method_blocks(page)
        self.assertIn(B.DIAG_METHODS_NOTE, methods)
        kinds = [methods.index("#### " + t) for t in C.DIAG_KINDS.values()]
        self.assertEqual(kinds, sorted(kinds))
        self.assertEqual(sorted(blocks), sorted("d-" + x["id"] for x in USAGE_DIAGS))
        self.assertNotIn("| 方法", methods)          # no table any more
        self.assertNotIn("沒有依據", page)
        self.assertEqual(blocks["d-lock-waits"],
                         '<span id="d-lock-waits"></span>**`sys.innodb_lock_waits`** <span class="at-chip at-ev-code">讀碼</span>[^r1]'
                         ' <span class="at-chip at-res-na">告警後人工查</span>\n\n'
                         "誰在等誰\n\n"
                         "- **要先有：**要開 performance_schema\n"
                         "- **代價：**每次查詢掃一次\n"
                         "- **接回監控：**告警後查\n"
                         "- **涵蓋：**[`fm-partial`](#f-fm-partial)、[`holder`](../components/mysql.md#blind)")
        # none of the six lines: no list at all
        self.assertEqual(blocks["d-pt-stalk"].split("\n\n")[1:], ["門檻觸發時收集現場"])
        self.assertTrue(blocks["d-pt-stalk"].endswith('<span class="at-chip at-res-na">門檻或告警觸發的自動收集</span>\n\n門檻觸發時收集現場'))
        self.assertIn("- **接回監控：**collect.global_status", blocks["d-status-var"])
        self.assertNotIn("涵蓋", blocks["d-status-var"])
        self.assertIn("- **保留：**每個 thread 10 筆，重啟後不在", blocks["d-history"])
        self.assertIn('推論</span> <span class="at-chip at-ver">版本：≥ 8.0</span> <span class="at-chip at-res-na">要靠取樣器存成歷史</span>',
                      blocks["d-history"])
        self.assertIn("- **沒有顯示：**不顯示 deadlock 之前的語句", blocks["d-deadlock-log"])
        self.assertTrue(blocks["d-deadlock-log"].endswith("- **涵蓋：**`nope`"))   # dangling id: plain text
        # label order: 要先有、保留、代價、沒有顯示、接回監控、涵蓋
        c = diag_card()
        c["diagnostics"][0].update(keeps="k", limits="l")
        lines = [ln.split("：**")[0] for ln in self.method_blocks(B.usage_page(c))[1]["d-lock-waits"].splitlines() if ln.startswith("- **")]
        self.assertEqual(lines, ["- **要先有", "- **保留", "- **代價", "- **沒有顯示", "- **接回監控", "- **涵蓋"])
        # --- only between two methods of the same kind
        live = methods[methods.index("{#dk-builtin-live}"):methods.index("{#dk-builtin-history}")]
        self.assertEqual(live.count("\n---\n"), 1)
        hist = methods[methods.index("{#dk-builtin-history}"):methods.index("{#dk-self-diagnosis}")]
        self.assertEqual(hist.count("\n---\n"), 1)
        for k in ("self-diagnosis", "external-tool"):
            one = methods[methods.index("{#dk-" + k + "}"):]
            one = one[:one.index("####", 5)] if "####" in one[5:] else one
            self.assertNotIn("\n---\n", one, k)
        for b in C.DIAG_BRIDGES.values():
            self.assertIn(f'at-res-na">{b}</span>', methods)
        # a kind without items says so
        c = diag_card()
        c["diagnostics"] = [x for x in c["diagnostics"] if x["kind"] != "external-tool"]
        m2 = B.usage_page(c)
        m2 = m2[m2.index("{#dk-external-tool}"):m2.index("{#diagnose-blind}")]
        self.assertIn("卡片沒有列這一類。", m2)

    def test_diagnostics_escape_asterisk(self):
        c = diag_card()
        x = c["diagnostics"][0]
        x.update(answers="看 a/* 與 b_*，也看 `memory/temptable/*`", needs="LAST_ERROR_*、RETRIES_COUNT",
                 keeps="k*", cost="c*", limits="l*", bridge_note="n*", tool="`events_*`")
        block = self.method_blocks(B.usage_page(c))[1]["d-lock-waits"]
        self.assertIn("看 a/\\* 與 b_\\*，也看 `memory/temptable/*`", block)
        self.assertIn("- **要先有：**LAST_ERROR_\\*、RETRIES_COUNT", block)
        for k in ("保留：**k", "代價：**c", "沒有顯示：**l", "接回監控：**n"):
            self.assertIn(k + "\\*", block)
        self.assertIn("**`events_*`**", block)           # tool as written
        self.assertNotIn("`events_\\*`", block)
        # esc() itself is unchanged
        self.assertEqual(B.esc("a*b|c"), "a*b\\|c")

    def test_diagnose_modes_confirm_column(self):
        page = B.usage_page(diag_card())
        modes = page[page.index("{#diagnose-modes}"):page.index("{#diagnose-methods}")]
        self.assertIn("| 失效模式 | 為什麼要診斷 | 用什麼確認 |\n|---|---|---|", modes)
        rows = {r.split("(#f-")[1].split(")")[0]: r for r in modes.splitlines() if "(#f-" in r}
        self.assertEqual(sorted(rows), ["fm-acc", "fm-blind", "fm-partial"])
        # plain text (no code style) with <wbr> after every . and _, one method per line
        lw = "[sys.<wbr>innodb_<wbr>lock_<wbr>waits](#d-lock-waits)"
        self.assertTrue(rows["fm-partial"].endswith(f"| {lw} |"))
        self.assertTrue(rows["fm-blind"].endswith(f"| {lw} |"))   # via blind spot holder
        self.assertTrue(rows["fm-acc"].endswith("| [events_<wbr>statements_<wbr>history](#d-history) |"))
        for r in rows.values():
            self.assertEqual(r.count(" | "), 2, r)
        c = diag_card()
        c["diagnostics"][1]["covers"] = ["fm-partial"]
        p1 = B.usage_page(c)
        self.assertIn(f"| {lw}<br>[SHOW STATUS](#d-status-var) |", p1)
        c = diag_card()
        c["diagnostics"] = [x for x in c["diagnostics"] if x["id"] != "history"]
        p2 = B.usage_page(c)
        self.assertIn("| 還沒有 |", p2[p2.index("{#diagnose-modes}"):p2.index("{#diagnose-methods}")])

    def test_index_bridges_and_counts(self):
        idx = B.usage_index([usage_card(), diag_card(id="mariadb")])
        bridges = idx[idx.index("{#bridges}"):idx.index("{#themes}")]
        self.assertLess(idx.index("{#layers}"), idx.index("{#bridges}"))
        order = [bridges.index(f">{t}</span>") for t in C.DIAG_BRIDGES.values()]
        self.assertEqual(order, sorted(order))
        for b in C.DIAG_BRIDGES:
            self.assertIn(B.BRIDGE_MEANING[b], bridges)
        self.assertIn('告警後人工查</span> | 文字或每個 session 一列，不適合做成 metric | 1 |', bridges)
        # usage_card: 3 modes need diagnosis, none covered; diag_card: all 3 covered
        self.assertIn("| [1](../components/mysql.md#blind) | 3 | 3 | 還沒整理 |", idx)
        self.assertIn("| 3 | 0 | [6](mariadb.md#diagnose-methods) |", idx)
        bare = usage_card(id="etcd", mechanisms=[], failure_modes=[])
        self.assertIn("| — | — | 還沒整理 |", B.usage_index([bare]))

    def test_index_how_to_read(self):
        idx = B.usage_index([usage_card()])
        self.assertLess(idx.index("{#how-to-read}"), idx.index("{#layers}"))
        read = idx[idx.index("{#how-to-read}"):idx.index("{#layers}")]
        steps = [read.index(f"| {i} {t} |") for i, t in enumerate(["架構", "會怎麼壞", "觀察", "診斷", "優化", "回頭觀察"], 1)]
        self.assertEqual(steps, sorted(steps))
        for name in ("會怎麼壞、怎麼觀察", "怎麼優化、優化後看什麼", "做了之後看哪個訊號", "SQL 與應用：從訊號找到語句"):
            self.assertIn(name, read)
        self.assertNotIn("怎麼用比較好", idx)

    def test_real_cards(self):
        cards = [c for c in C.load_components() if c["id"] in B.DB_PAGES]
        self.assertEqual(len(cards), 9)
        total_m = total_f = 0
        for c in cards:
            page = B.usage_page(c)
            ids = [a for _, a in headings(page)]
            self.assertEqual(len(ids), len(set(ids)), c["id"])
            self.assertEqual(ids.count("by-resource"), 1)
            n_m = sum(1 for a in ids if a.startswith("m-"))
            n_f = page.count('<span id="f-')
            self.assertEqual(n_m, len(c.get("mechanisms") or []), c["id"])
            self.assertEqual(n_f, len(c.get("failure_modes") or []), c["id"])
            for u in c.get("usage") or []:
                self.assertIn(f"#usage-{u['id']})", page)
            total_m, total_f = total_m + n_m, total_f + n_f
        self.assertEqual((total_m, total_f), (37, 85))

    def test_nav_lists_every_usage_page(self):
        with open(os.path.join(ROOT, "mkdocs.yml"), encoding="utf-8") as f:
            text = f.read()
        nav = text[text.index("  - 資料庫使用:"):]
        self.assertLess(text.index("  - 持續改善:"), text.index("  - 資料庫使用:"))
        order = [nav.index(f"usage/{p}") for p in ["index.md"] + [v[1] for v in B.DB_PAGES.values()]]
        self.assertEqual(order, sorted(order))

    def test_component_page_links_to_usage(self):
        pg = next(c for c in C.load_components() if c["id"] == "postgres_exporter")
        page = B.component_page(pg, C.load_sources(), C.load_contracts())
        self.assertIn("怎麼用與診斷 → [資料庫使用](../usage/postgres.md)", page)


def side_card(**kw):
    """usage_card with sides: fm-sig sql, fm-partial db, fm-blind ops, fm-nosig db, fm-acc not set; usage in every
    table (db, ops, sql, no side), with if_not / prevents / related."""
    c = usage_card(**kw)
    for fid, side in (("fm-sig", "sql"), ("fm-partial", "db"), ("fm-blind", "ops"), ("fm-nosig", "db")):
        next(f for f in c["failure_modes"] if f["id"] == fid)["side"] = side
    c["usage"][0].update(side="db", if_not="會排隊", prevents=["fm-partial"], related=["fm-nosig"])
    c["usage"][1:1] = [
        {"id": "u-sql", "text": "交易要短", "evidence": "code", "refs": ["r1"], "mechanism": "lock", "side": "sql",
         "prevents": ["fm-sig"]},
        {"id": "u-ops", "text": "升級", "evidence": "doc", "refs": ["r1"], "mechanism": "lock", "side": "ops"},
        {"id": "u-unset", "text": "還沒分", "evidence": "doc", "refs": ["r1"], "mechanism": "lock"}]
    return c


class TuningTablesTest(unittest.TestCase):
    """docs/usage/: 怎麼優化、優化後看什麼 split by side (usage[].side, failure_modes[].side)."""

    @staticmethod
    def tables(page):
        """(the #m-lock section, its 怎麼優化 block, {small table title: the table}) of a usage page."""
        lock = page[page.index("{#m-lock}"):page.index("{#m-conn}")]
        tune = lock[lock.index("**怎麼優化、優化後看什麼**"):]
        out, title = {}, None
        for ln in tune.splitlines():
            if re.fullmatch(r"\*[^*]+\*", ln):
                title = ln.strip("*")
                out[title] = []
            elif title and ln.startswith("|"):
                out[title].append(ln)
            elif title and out[title] and not ln.startswith("|"):
                title = None
        return lock, tune, {k: "\n".join(v) for k, v in out.items()}

    def test_order_and_tables(self):
        page = B.usage_page(side_card())
        lock, tune, t = self.tables(page)
        self.assertLess(lock.index("鎖到 commit"), lock.index("**會怎麼壞、怎麼觀察**"))
        self.assertLess(lock.index("**會怎麼壞、怎麼觀察**"), lock.index("**怎麼優化、優化後看什麼**"))
        self.assertEqual(list(t), ["調資料庫", "調 SQL 與應用", "還沒有標是哪一側"])
        self.assertIn(B.TUNE_NOTE, tune)
        for body in t.values():
            self.assertTrue(body.startswith(B.TUNE_COLS), body)
        db, sql, unset = t["調資料庫"], t["調 SQL 與應用"], t["還沒有標是哪一側"]
        self.assertIn("u-mech", db)
        self.assertIn('| <span class="at-chip at-res-na">操作與版本</span> [`u-ops`](../components/mysql.md#usage-u-ops)：升級 |', db)
        self.assertNotIn("u-sql", db)
        self.assertIn("u-sql", sql)
        self.assertNotIn("u-mech", sql)
        self.assertIn("u-unset", unset)
        self.assertNotIn("操作與版本", sql + unset)

    def test_not_tuned_rows_and_line(self):
        _, tune, t = self.tables(B.usage_page(side_card()))
        # fm-partial and fm-sig are prevented; fm-blind (ops) and fm-nosig (db) go to 調資料庫, fm-acc has no side
        self.assertTrue(t["調資料庫"].rstrip().endswith("| 還沒有寫怎麼調 | [`fm-blind`](#f-fm-blind)、[`fm-nosig`](#f-fm-nosig) | — | — |"))
        self.assertNotIn("還沒有寫怎麼調", t["調 SQL 與應用"])
        self.assertIn("成因在哪一側還沒有標、也還沒有寫怎麼調：[`fm-acc`](#f-fm-acc)", tune)
        # a side with no usage but an untuned failure mode: the table has only that row
        c = side_card()
        c["usage"] = [u for u in c["usage"] if u["id"] != "u-sql"]
        sql = self.tables(B.usage_page(c))[2]["調 SQL 與應用"]
        self.assertEqual(sql.strip(), B.TUNE_COLS + "\n| 還沒有寫怎麼調 | [`fm-sig`](#f-fm-sig) | — | — |")
        # overview: 4 usage items under lock, 3 failure modes nobody prevents
        self.assertIn("| 1 | 4；還沒有寫怎麼調 3 個 |", B.usage_page(side_card()))

    def test_consequence_and_after_signals(self):
        _, tune, t = self.tables(B.usage_page(side_card()))
        rows = {r.split("](../components/mysql.md#usage-")[1].split(")")[0]: r for r in tune.splitlines() if "#usage-" in r}
        cells = {k: [x.strip() for x in r.split(" | ")] for k, r in rows.items()}
        self.assertEqual(cells["u-mech"][1], "會排隊<br>[`fm-partial`](#f-fm-partial)<br>相關：[`fm-nosig`](#f-fm-nosig)")
        self.assertEqual(cells["u-mech"][2], "[`too-slow`](../components/mysql.md#too-slow)")   # from fm-partial
        self.assertEqual(cells["u-sql"][1], "[`fm-sig`](#f-fm-sig)")
        self.assertEqual(cells["u-sql"][2], "[`too-slow`](../components/mysql.md#too-slow)")
        self.assertEqual(cells["u-ops"][1:3], ["—", "—"])                                    # no if_not, no prevents
        # prevents pointing at a mode with no signal: — in 做了之後看哪個訊號
        c = side_card()
        c["usage"][0]["prevents"] = ["fm-acc"]
        c["usage"][0].pop("related")
        r = next(x for x in self.tables(B.usage_page(c))[1].splitlines() if "#usage-u-mech" in x)
        self.assertEqual([x.strip() for x in r.split(" | ")][1:3], ["會排隊<br>[`fm-acc`](#f-fm-acc)", "—"])

    def test_failure_mode_side_chip_and_confirm_link(self):
        page = B.usage_page(dict(side_card(), diagnostics=[dict(x) for x in USAGE_DIAGS]))
        lock = self.tables(page)[0]
        rows = {r.split("</span>")[0].split('"')[1]: r for r in lock.splitlines() if r.startswith('| <span id="f-')}
        self.assertIn('<span id="f-fm-sig"></span><span class="at-chip at-res-na">調 SQL 與應用</span> 不 commit |', rows["f-fm-sig"])
        self.assertIn('<span class="at-chip at-res-na">調資料庫</span> 反向更新', rows["f-fm-partial"])
        self.assertIn('<span class="at-chip at-res-na">操作與版本</span> 掃描', rows["f-fm-blind"])
        self.assertIn('<span id="f-fm-acc"></span>重置連線 |', rows["f-fm-acc"])           # no side: no chip
        lw = "[sys.<wbr>innodb_<wbr>lock_<wbr>waits](#d-lock-waits)"
        self.assertIn(f"| 部分<br>→ 用什麼確認：{lw} |", rows["f-fm-partial"])
        self.assertIn(f"| 沒有標<br>→ 用什麼確認：{lw} |", rows["f-fm-blind"])            # via blind spot holder
        self.assertIn("| 是 |", rows["f-fm-sig"])                                           # needs no diagnosis
        self.assertIn("| 沒有標 |", rows["f-fm-nosig"])

    def test_bad_queries_title_and_sql_diagnostics(self):
        page = B.usage_page(side_card())
        self.assertIn("## SQL 與應用：從訊號找到語句 {#bad-queries}", page)
        self.assertIn("1. [SQL 與應用：從訊號找到語句](#bad-queries)", page)
        self.assertNotIn("成因在這一側", page)                       # no diagnostics
        for cid, title, table in (("mongodb_exporter", "查詢與應用：從訊號找到查詢", "調查詢與應用"),
                                  ("redis_exporter", "指令與應用：從訊號找到指令", "調指令與應用"),
                                  ("etcd", "查詢與應用：從訊號找到查詢", "調查詢與應用")):
            p = B.usage_page(side_card(id=cid))
            self.assertIn(f"## {title} {{#bad-queries}}", p)
            self.assertIn(table, self.tables(p)[2])
        c = side_card(diagnostics=[dict(x) for x in USAGE_DIAGS])
        next(f for f in c["failure_modes"] if f["id"] == "fm-acc")["side"] = "sql"   # covered by history
        bq = B.usage_page(c)
        bq = bq[bq.index("{#bad-queries}"):bq.index("{#diagnose}")]
        self.assertIn("成因在這一側（`side: sql`）的失效模式，用這些診斷方法確認："
                      "[events_<wbr>statements_<wbr>history](#d-history)。", bq)
        self.assertNotIn("| 怎麼改", bq)

    def test_other_and_monitoring_columns(self):
        c = side_card()
        page = B.usage_page(c)
        self.assertIn("| 做法 | 證據 |", page[page.index("{#other}"):])
        c["usage"][-1]["if_not"] = "看不到"          # u-plain (#other)
        page = B.usage_page(c)
        other = page[page.index("{#other}"):page.index("{#monitoring-setup}")]
        self.assertIn("| 做法 | 沒做到會怎樣 | 證據 |\n|---|---|---|", other)
        self.assertIn("：其他 | 看不到 |", other)
        self.assertIn("    | 做法 | 證據 |", page[page.index("{#monitoring-setup}"):])

    def test_card_without_new_fields(self):
        page = B.usage_page(usage_card())
        _, tune, t = self.tables(page)
        self.assertEqual(list(t), ["還沒有標是哪一側"])
        self.assertNotIn("at-res-na", page[page.index("{#by-resource}"):page.index("{#bad-queries}")])
        self.assertIn("成因在哪一側還沒有標、也還沒有寫怎麼調：", tune)


class TargetGuideTest(unittest.TestCase):
    def test_guides_link_to_five_sections(self):
        for cid, guide in M.GUIDES.items():
            with open(os.path.join(ROOT, "docs", guide), encoding="utf-8") as f:
                text = f.read()
            self.assertIn("{#five-sections}", text, guide)
            for a in ORDER:
                self.assertIn(f"../components/{cid}.md#{a}", text, guide)


if __name__ == "__main__":
    unittest.main()
