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
        # 機制說明 → 怎麼用比較好 → 會怎麼壞, usage keeps the link back to the component card
        self.assertLess(lock.index("鎖到 commit"), lock.index("**怎麼用比較好**"))
        self.assertLess(lock.index("**怎麼用比較好**"), lock.index("**會怎麼壞**"))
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
        # 連線 has no usage: the subsection is omitted, the overview shows —
        conn = page[page.index("{#m-conn}"):page.index("{#bad-queries}")]
        self.assertNotIn("怎麼用比較好", conn)
        self.assertIn("還沒研究：還沒讀 thread pool", conn)
        self.assertIn("| [連線](#m-conn)：名額 | — | — |", page)
        self.assertIn("| [Row lock](#m-lock)：列鎖 | 1 | 5（實測 1／讀碼 1／推論 3） |", page)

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
        self.assertNotIn("怎麼用比較好**", page)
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
