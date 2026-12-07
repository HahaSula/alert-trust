"""System maps (catalog/systems/*.yaml): several cards in one picture. The checks (check_system_map, check_item_ids,
the card-side `to: external` with views), the assignment of signals to the parts of their own card, the picture
(external boxes, links, second line, faded boxes), the parts table and the gaps after it, catalog/map.yaml
`systems`, the markers, and the VictoriaMetrics system map in the repo."""
import copy
import os
import re
import sys
import tempfile
import unittest

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_map as M  # noqa: E402
import catalog as C  # noqa: E402
import check_docs_links as L  # noqa: E402
import component_map as CM  # noqa: E402

REFS = {"r1": {"kind": "code"}}
CARDS = {
    "ca": {"_path": "ca.yaml", "id": "ca", "name": "A 卡", "architecture": "architecture/a.md",
           "signals": [{"id": "up", "question": "A 活著嗎"}, {"id": "lag", "question": "A 慢嗎"}],
           "silent_failures": [{"id": "sf-a", "text": "A 安靜壞掉"}, {"id": "sf-loose", "text": "沒掛的靜默失效"}],
           "blind_spots": [{"id": "bl-a", "what": "A 看不到"}, {"id": "bl-loose", "what": "沒掛的盲區"}]},
    "cb": {"_path": "cb.yaml", "id": "cb", "name": "B 卡", "architecture": "architecture/b.md",
           "signals": [{"id": "up", "question": "B 活著嗎"}]},
}
SYSTEM = {
    "_path": "catalog/systems/t.yaml", "id": "t-system", "name": "測試系統", "members": ["ca", "cb"],
    "map": {
        "basis": "X v1.0", "page": "architecture/sys.md",
        "views": [{"id": "v1", "title": "一"}, {"id": "v2", "title": "二"}],
        "rows": [{"id": "r1", "title": "A｜很長的列標題", "label": "A", "parts": ["ext-in", "pa1", "pa2"]},
                 {"id": "r2", "title": "B", "parts": [None, "pb1", "pb-idle"]}],
        "parts": [
            {"id": "ext-in", "name": "In", "title": "進來的東西", "external": True},
            {"id": "pa1", "name": "A1", "title": "A 的第一段", "card": "ca", "anchor": "pa", "signals": ["up"],
             "silent_failures": ["sf-a"], "blind_spots": ["bl-a"]},
            {"id": "pa2", "name": "A2", "card": "ca", "signals": ["lag"]},
            {"id": "pb1", "name": "B1", "card": "cb", "signals": ["up"]},
            {"id": "pb-idle", "name": "B 閒置", "card": "cb"}],
        "flows": [
            {"from": "ext-in", "to": "pa1", "kind": "handoff", "view": "v1", "text": "進來", "evidence": "inferred"},
            {"from": "pa1", "to": "pb1", "kind": "handoff", "view": "v1", "text": "交給 B", "evidence": "code",
             "refs": ["r1"]},
            {"from": "pb1", "to": "pa2", "kind": "blocks", "view": "v2", "text": "B 卡住", "evidence": "code",
             "refs": ["r1"]}],
    },
}
PAGE = "architecture/sys.md"


def system(fn=None):
    s = copy.deepcopy(SYSTEM)
    if fn:
        fn(s)
    return s


class Fixture(unittest.TestCase):
    """A docs tree with the system page (both markers) and the member cards' architecture pages."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        os.makedirs(os.path.join(self.root, "docs", "architecture"))
        self.write("architecture/sys.md", "# S\n\n<!-- component-map: t-system -->\n\n<!-- component-map-parts: t-system -->\n")
        self.write("architecture/a.md", "# A\n\n## P {#pa}\n")
        self.write("architecture/b.md", "# B\n")
        self.cards = copy.deepcopy(CARDS)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, page, text):
        with open(os.path.join(self.root, "docs", page), "w", encoding="utf-8") as f:
            f.write(text)

    def errors(self, s, cards=None):
        return C.check_system_map(s, cards or self.cards, REFS, self.root)

    def assertError(self, s, needle, cards=None):
        errs = self.errors(s, cards)
        self.assertTrue(any(needle in e for e in errs), (needle, errs))


class Checks(Fixture):
    def test_valid_system_passes(self):
        self.assertEqual(self.errors(system()), [])

    def test_id_name_members(self):
        self.assertError(system(lambda s: s.pop("id")), "id 要是 kebab-case")
        self.assertError(system(lambda s: s.update(id="ca")), "和卡片 id 相同")
        self.assertError(system(lambda s: s.pop("name")), "缺少 name")
        self.assertError(system(lambda s: s.update(members=[])), "members 要是非空的卡片 id 清單")
        self.assertError(system(lambda s: s.update(members=["ca", "cb", "zz"])), "members 的 'zz' 不是卡片")
        errs = C.check_systems([system(), system()], self.cards, REFS, self.root)
        self.assertTrue(any("和另一個系統地圖重複" in e for e in errs), errs)

    def test_unknown_and_forbidden_fields(self):
        self.assertError(system(lambda s: s.update(extra=1)), "不認得 'extra'")
        for k in ("cases", "counters", "other_versions", "queries_page"):
            self.assertError(system(lambda s: s["map"].update({k: []})), f"不認得 {k!r}")
        for k in ("text", "scope", "when", "params"):
            self.assertError(system(lambda s: s["map"]["parts"][1].update({k: "x"})), f"不認得 {k!r}")
        self.assertError(system(lambda s: s["map"]["flows"][1].update(cites=["m"])), "不認得 'cites'")
        self.assertError(system(lambda s: s["map"]["rows"][0].update(extra=1)), "不認得 'extra'")
        self.assertError(system(lambda s: s["map"]["views"][0].update(extra=1)), "不認得 'extra'")

    def test_page_and_markers(self):
        self.assertError(system(lambda s: s["map"].pop("page")), "map.page None 不是 docs/ 底下存在的頁面")
        self.assertError(system(lambda s: s["map"].update(page="architecture/none.md")), "不是 docs/ 底下存在的頁面")
        self.write(PAGE, "# S\n\n<!-- component-map: t-system -->\n")
        self.assertError(system(), "要有 <!-- component-map-parts: t-system -->")

    def test_parts(self):
        self.assertError(system(lambda s: s["map"]["parts"][0].update(card="ca")), "是 external，不能有 card")
        self.assertError(system(lambda s: s["map"]["parts"][0].update(signals=["up"])), "是 external，不能有 signals")
        self.assertError(system(lambda s: s["map"]["parts"][2].pop("card")), "card None 不在 members")
        self.assertError(system(lambda s: s["map"]["parts"][2].update(card="zz")), "card 'zz' 不在 members")
        self.assertError(system(lambda s: s["map"]["parts"][1].update(anchor="nope")), "anchor 'nope' 不在 docs/architecture/a.md")
        self.assertError(system(lambda s: s["map"]["parts"][2].update(signals=["lag", "nope"])), "'nope' 不是卡片 ca 的 signals id")
        self.assertError(system(lambda s: s["map"]["parts"][1].update(silent_failures=["nope"])), "不是卡片 ca 的 silent_failures id")
        self.assertError(system(lambda s: s["map"]["parts"][1].update(blind_spots=["nope"])), "不是卡片 ca 的 blind_spots id")
        self.assertError(system(lambda s: s["map"]["parts"][2].update(signals=["lag", "lag"])), "signals 的 'lag' 重複")
        # signal ids are looked up in the part's own card: cb has no `lag`
        self.assertError(system(lambda s: s["map"]["parts"][3].update(signals=["up", "lag"])), "'lag' 不是卡片 cb 的 signals id")

    def test_every_signal_on_a_part(self):
        self.assertError(system(lambda s: s["map"]["parts"][2].pop("signals")), "訊號 ca#lag 沒有掛在任何 part 上")
        self.assertError(system(lambda s: s["map"]["parts"][3].pop("signals")), "訊號 cb#up 沒有掛在任何 part 上")

    def test_rows(self):
        self.assertError(system(lambda s: s["map"]["rows"][1].update(parts=[None])), "parts 要是非空的 part id 清單")
        self.assertError(system(lambda s: s["map"]["rows"][1]["parts"].remove("pb-idle")), "part 'pb-idle' 要剛好出現在一列（目前 0 次）")
        self.assertError(system(lambda s: s["map"]["rows"][1]["parts"].append("pa1")), "part 'pa1' 要剛好出現在一列（目前 2 次）")

    def test_flows(self):
        self.assertError(system(lambda s: s["map"]["flows"][1].update(to="external", to_name="X")), "系統地圖不用 external／to_name")
        self.assertError(system(lambda s: s["map"]["flows"][1].update(to="nope")), "to 'nope' 不是 map.parts 的 id")
        self.assertError(system(lambda s: s["map"]["flows"][1].pop("refs")), "要有 refs")
        self.assertError(system(lambda s: s["map"]["flows"][1].update(kind="x")), "kind 只能是")
        self.assertError(system(lambda s: s["map"]["flows"][1].pop("view")), "每條線都要有 view")
        self.assertError(system(lambda s: s["map"]["flows"].append(dict(s["map"]["flows"][1]))), "同一條線重複")
        self.assertError(system(lambda s: s["map"]["flows"].pop()), "views[v2] 沒有任何一條線")

    def test_card_item_ids(self):
        c = copy.deepcopy(CARDS["ca"])
        self.assertEqual(C.check_item_ids(c), [])
        c["silent_failures"][1]["id"] = "Bad_Id"
        self.assertTrue(any("kebab-case" in e for e in C.check_item_ids(c)))
        c["silent_failures"][1]["id"] = "sf-a"
        self.assertTrue(any("'sf-a' 重複" in e for e in C.check_item_ids(c)))
        c["silent_failures"][1]["id"] = "bl-a"
        self.assertTrue(any("都用了 id 'bl-a'" in e for e in C.check_item_ids(c)))
        c["silent_failures"][1].pop("id")   # an item without id is fine
        self.assertEqual(C.check_item_ids(c), [])

    def test_card_map_with_views_rejects_external(self):
        import test_card_map_fields as F
        c = F.card(lambda c: c["map"]["flows"].append({"from": "p-c", "to": "external", "to_name": "X",
                                                      "view": "read", "text": "t", "evidence": "inferred"}))
        self.assertTrue(any("有 views 時不能用 to: external" in e for e in F.all_errors(c)))


class Output(unittest.TestCase):
    def setUp(self):
        self.card = CM.system_card(system(), CARDS)

    def test_assignment_per_member_card(self):
        a = CM.assignments(self.card)
        self.assertEqual([s["question"] for s in a["pa1"]["signals"]], ["A 活著嗎"])
        self.assertEqual([s["question"] for s in a["pb1"]["signals"]], ["B 活著嗎"])
        self.assertEqual([x["id"] for x in a["pa1"]["silent"]], ["sf-a"])
        self.assertEqual(a["ext-in"], {"signals": [], "silent": [], "blind": []})
        out = CM.render_system_parts(self.card, PAGE)
        row = lambda pid: next(l for l in out.splitlines() if f'id="part-{pid}"' in l)  # noqa: E731
        self.assertIn("[`up`](../components/ca.md#up) A 活著嗎", row("pa1"))
        self.assertIn("[`up`](../components/cb.md#up) B 活著嗎", row("pb1"))

    def test_picture(self):
        svg = CM.svg(self.card, view="v1")
        self.assertIn('aria-label="測試系統：一"', svg)
        ext = re.search(r'<g class="cm-ext"><title>進來的東西（行程外）</title><rect class="cm-node-ext".*?</g>', svg)
        self.assertIsNotNone(ext)
        self.assertNotIn("<a", ext.group(0))
        self.assertIn(">行程外</text>", ext.group(0))
        self.assertNotIn('href="#part-ext-in"', svg)
        self.assertIn('<a class="cm-link" href="#part-pa1"><title>A 的第一段</title>', svg)
        self.assertIn('<a class="cm-link cm-dim" href="#part-pb-idle"><title>B 閒置</title>', svg)
        self.assertIn("虛線框：行程外，不可點", svg)
        self.assertRegex(svg, r'href="#part-pa1">.*?>訊號 1</text>')
        self.assertRegex(svg, r'href="#part-pb-idle">.*?>沒有訊號</text>')
        self.assertIn('<text class="cm-row" x="18" y="', svg)
        self.assertIn(">A</text>", svg)                    # the row label, not the long title
        self.assertNotIn("很長的列標題", svg)
        v2 = CM.svg(self.card, view="v2")
        self.assertIn('<g class="cm-ext cm-dim">', v2)       # no line touches the external box in v2
        for v in ("v1", "v2"):
            self.assertEqual(CM.layout_problems(CM.view_layout(self.card, v)), [])

    def test_view_tables(self):
        out = CM.render_views(self.card, PAGE)
        self.assertIn("依據的版本：X v1.0。", out)
        self.assertIn("| [In](#part-ext-in)（行程外） → [A1](#part-pa1) | 交給 |", out)
        self.assertIn("| [B1](#part-pb1) → [A2](#part-pa2) | 卡住時影響 |", out)
        self.assertIn("{#view-v1}", out)

    def test_parts_table(self):
        out = CM.render_system_parts(self.card, PAGE)
        self.assertIn("### A｜很長的列標題 {#row-r1}", out)
        self.assertIn("| 段落 | 行程 | 訊號 | 靜默失效 | 盲區 |", out)
        self.assertIn('| <span id="part-ext-in"></span>In<br>進來的東西 | 行程外 | — | — | — |', out)
        self.assertIn('<span id="part-pa1"></span>[A1](a.md#pa)<br>A 的第一段 | [A 卡](../components/ca.md) |', out)
        self.assertIn('<span id="part-pa2"></span>A2 | [A 卡](../components/ca.md) |', out)
        self.assertIn("A 安靜壞掉", out)
        self.assertIn("沒有訊號的段：[B 閒置](#part-pb-idle)。", out)
        self.assertIn("任何一張圖都沒有線的段：[B 閒置](#part-pb-idle)。", out)
        self.assertIn("- [A 卡](../components/ca.md) 靜默失效：沒掛的靜默失效", out)
        self.assertIn("- [A 卡](../components/ca.md) 盲區：沒掛的盲區", out)
        self.assertNotIn("A 看不到", out.split("沒有掛到任何一段的項目")[1])

    def test_no_gap_lines_when_nothing_is_missing(self):
        def full(s):
            s["map"]["parts"][4]["signals"] = ["up"]
            s["map"]["flows"].append({"from": "pb-idle", "to": "pb1", "kind": "handoff", "view": "v2", "text": "t",
                                      "evidence": "inferred"})
            s["map"]["parts"][1]["silent_failures"].append("sf-loose")
            s["map"]["parts"][1]["blind_spots"].append("bl-loose")
        out = CM.render_system_parts(CM.system_card(system(full), CARDS), PAGE)
        for line in ("沒有訊號的段", "任何一張圖都沒有線的段", "沒有掛到任何一段的項目"):
            self.assertNotIn(line, out)


class MapYaml(unittest.TestCase):
    def test_systems_entry(self):
        s = CM.system_index(system(), CARDS)
        self.assertEqual(list(s), ["name", "members", "page", "basis", "views", "rows", "parts", "flows"])
        self.assertEqual(s["rows"][1]["parts"], ["pb1", "pb-idle"])
        self.assertEqual(s["parts"][0], {"id": "ext-in", "name": "In", "external": True})
        self.assertEqual(s["parts"][1], {"id": "pa1", "name": "A1", "card": "ca", "anchor": "pa", "signals": ["up"],
                                         "silent_failures": ["sf-a"], "blind_spots": ["bl-a"]})
        self.assertEqual(s["flows"][2], {"from": "pb1", "to": "pa2", "kind": "blocks", "view": "v2", "evidence": "code"})
        cards = C.load_components()
        self.assertEqual(M.build_map(cards, [system()])["systems"]["t-system"]["members"], ["ca", "cb"])
        self.assertNotIn("systems", M.build_map(cards, []))
        self.assertEqual(M.build_map(cards, [system()])["cards"], M.build_map(cards, [])["cards"])

    def test_stale_systems(self):
        cards = C.load_components()
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "map.yaml")
            M.write_map(cards, path, [])
            self.assertEqual(M.check_map(cards, path, []), [])
            self.assertTrue(any("過期" in e for e in M.check_map(cards, path, [system()])))

    def test_committed_map_has_vm_system(self):
        with open(M.MAP_PATH, encoding="utf-8") as f:
            m = yaml.safe_load(f)
        cards = {c["id"]: c for c in C.load_components()}
        vm = next(s for s in C.load_systems() if s["id"] == "vm-system")
        self.assertEqual(m["systems"]["vm-system"], CM.system_index(vm, cards))


class Markers(unittest.TestCase):
    def setUp(self):
        self.cards = CM.marker_cards(CARDS, [system()])

    def test_lookup(self):
        self.assertIn("t-system", self.cards)
        self.assertTrue(CM.is_system(self.cards["t-system"]))
        # a system cannot take a card's id in the lookup
        self.assertIs(CM.marker_cards(CARDS, [system(lambda s: s.update(id="ca"))])["ca"], CARDS["ca"])

    def test_anchors(self):
        text = "<!-- component-map: t-system -->\n<!-- component-map-parts: t-system -->\n"
        ids = CM.marker_anchors(text, self.cards)
        self.assertLessEqual({"view-v1", "view-v2", "map-parts", "part-ext-in", "part-pb-idle", "row-r1"}, ids)
        out = CM.expand(text, PAGE, self.cards)
        self.assertLessEqual(ids, L.anchors_of(out))

    def test_problems(self):
        text = "<!-- component-map: t-system -->\n"
        self.assertEqual(CM.marker_problems(PAGE, text, self.cards), [])
        self.assertTrue(any("map.page（architecture/sys.md）" in e for e in CM.marker_problems("index.md", text, self.cards)))
        self.assertTrue(CM.marker_problems(PAGE, "<!-- component-map-cases: t-system -->\n", self.cards))
        with self.assertRaises(ValueError):
            CM.expand("<!-- component-map-queries: t-system -->\n", PAGE, self.cards)


class RepoVMSystem(unittest.TestCase):
    def test_passes_checks_and_layout(self):
        cards = {c["id"]: c for c in C.load_components()}
        systems = C.load_systems()
        self.assertEqual(C.check_systems(systems, cards, C.load_refs()), [])
        vm = CM.marker_cards(cards, systems)["vm-system"]
        for v in vm["map"]["views"]:
            with self.subTest(view=v["id"]):
                self.assertEqual(CM.layout_problems(CM.view_layout(vm, v["id"])), [])
        with open(os.path.join(ROOT, "docs", CM.map_page(vm)), encoding="utf-8") as f:
            raw = f.read()
        out = CM.expand(raw, CM.map_page(vm), CM.marker_cards(cards, systems))
        self.assertEqual(out.count('<svg class="cm"'), len(vm["map"]["views"]))
        for p in vm["map"]["parts"]:
            self.assertEqual(out.count(f'<span id="part-{p["id"]}"></span>'), 1)


if __name__ == "__main__":
    unittest.main()
