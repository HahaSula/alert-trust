"""Component map: the `map` field checks, the generated SVG and tables, catalog/map.yaml and the link checkers."""
import copy
import os
import re
import sys
import unittest

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import build_map as M  # noqa: E402
import catalog as C  # noqa: E402
import check_docs_links as L  # noqa: E402
import component_map as CM  # noqa: E402

REFS = {"r1": {"kind": "code"}, "x1": {"kind": "experiment"}}
BASE = {
    "_path": "t.yaml", "id": "t", "name": "T", "architecture": "architecture/prometheus.md",
    "signals": [{"id": "s-a", "part": "p-a"}, {"id": "s-b", "part": "p-c"}],
    "silent_failures": [{"text": "x", "part": "p-a"}],
    "blind_spots": [{"what": "y", "part": "p-b"}],
    "map": {
        "rows": [{"id": "r1", "title": "列一", "parts": ["p-a", "p-b"]}, {"id": "r2", "title": "列二", "parts": ["p-c"]}],
        "parts": [{"id": "p-a", "name": "A", "anchor": "wal"}, {"id": "p-b", "name": "B"}, {"id": "p-c", "name": "C"}],
        "flows": [{"from": "p-a", "to": "p-b", "text": "t", "evidence": "code", "refs": ["r1"]},
                  {"from": "p-c", "to": "p-a", "text": "t", "evidence": "inferred"},
                  {"from": "p-b", "to": "external", "to_name": "外面", "text": "t", "evidence": "code", "refs": ["r1"]}],
        "cases": [{"id": "c-1", "title": "案例", "report": "reports/retention-blocking.md",
                   "steps": [{"part": "p-b", "text": "一", "evidence": "tested", "refs": ["x1"],
                              "also": [{"text": "機制", "evidence": "code", "refs": ["r1"]}]},
                             {"part": "p-a", "text": "二", "evidence": "code", "refs": ["r1"]}],
                   "outcome": {"text": "結果", "evidence": "code", "refs": ["r1"], "title": "為什麼"},
                   "signals": ["s-a"]}],
    },
}


def card(fn=None):
    c = copy.deepcopy(BASE)
    if fn:
        fn(c)
    return c


def errs(c):
    return C.check_component_map(c, REFS, ROOT)


class FieldChecks(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(errs(card()), [])

    def assertErr(self, fn, text):
        e = errs(card(fn))
        self.assertTrue(any(text in x for x in e), e)

    def test_errors(self):
        cases = [
            (lambda c: c["map"]["parts"].append({"id": "p-a", "name": "dup"}), "重複"),
            (lambda c: c["map"]["rows"][0]["parts"].append("nope"), "不是 map.parts 的 id"),
            (lambda c: c["map"]["rows"][1]["parts"].append("p-a"), "要剛好出現在一列"),
            (lambda c: c["map"]["rows"][1].update(parts=["p-a"]), "要剛好出現在一列"),
            (lambda c: c["map"]["flows"][0].update(to="nope"), "to 'nope' 不是"),
            (lambda c: c["map"]["flows"][0].update(**{"from": "nope"}), "from 'nope' 不是"),
            (lambda c: c["map"]["flows"][2].pop("to_name"), "缺少 to_name"),
            (lambda c: c["map"]["flows"][0].update(to_name="x"), "to_name 只用在"),
            (lambda c: c["map"]["flows"].append(dict(c["map"]["flows"][0])), "同一條線重複"),
            (lambda c: c["map"]["flows"][0].pop("refs"), "要有 refs"),
            (lambda c: c["map"]["flows"][0].update(evidence="doc"), "evidence 只能是"),
            (lambda c: c["map"]["flows"][0].update(refs=["missing"]), "refs 'missing' 不存在"),
            (lambda c: c["map"]["flows"][0].update(color="red"), "不認得 'color'"),
            (lambda c: c["map"]["cases"][0]["steps"][0].update(part="nope"), "part 'nope' 不是"),
            (lambda c: c["map"]["cases"][0]["steps"][0].pop("refs"), "要有 refs"),
            (lambda c: c["map"]["cases"][0]["outcome"].pop("refs"), "outcome 要有 refs"),
            (lambda c: c["map"]["cases"][0].update(signals=["nope"]), "signals 的 'nope' 不在這張卡"),
            (lambda c: c["map"]["cases"][0].update(report="reports/nope.md"), "report"),
            (lambda c: c["map"]["cases"][0].update(steps=[]), "steps 要是非空清單"),
            (lambda c: c["map"]["parts"][0].update(anchor="no-such-anchor"), "anchor 'no-such-anchor' 不在"),
            (lambda c: c["map"]["parts"].append({"id": "external", "name": "x"}), "不能是 external"),
            (lambda c: c["signals"][0].pop("part"), "每個訊號都要有 part"),
            (lambda c: c["signals"][0].update(part="nope"), "part 'nope' 不是"),
            (lambda c: c["silent_failures"][0].update(part="nope"), "part 'nope' 不是"),
            (lambda c: c["blind_spots"][0].update(part="nope"), "part 'nope' 不是"),
            (lambda c: c.pop("map"), "卡片沒有 map"),
            (lambda c: c["map"].update(extra=1), "不認得 'extra'"),
            (lambda c: c["map"]["cases"][0]["steps"][0].update(also=[]), "also 要是非空清單"),
            (lambda c: c["map"]["cases"][0]["steps"][0]["also"][0].pop("refs"), "also[0] 要有 refs"),
            (lambda c: c["map"]["cases"][0]["steps"][0]["also"][0].update(part="p-a"), "不認得 'part'"),
            (lambda c: c["map"]["cases"][0]["outcome"].update(also=[{"text": "x", "evidence": "nope"}]), "evidence 只能是"),
        ]
        for fn, text in cases:
            with self.subTest(text=text):
                self.assertErr(fn, text)

    def test_inferred_needs_no_refs(self):
        self.assertEqual(errs(card(lambda c: c["map"]["cases"][0]["steps"][1].update(evidence="inferred", refs=[]))), [])


class PrometheusCard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cards = {c["id"]: c for c in C.load_components()}
        cls.card = cls.cards["prometheus"]
        cls.arch = open(os.path.join(ROOT, "docs", "architecture", "prometheus.md"), encoding="utf-8").read()

    def test_card_is_valid(self):
        self.assertEqual(C.check_component_map(self.card, C.load_refs()), [])

    def test_every_signal_has_a_part_and_anchors_exist(self):
        parts = {p["id"] for p in self.card["map"]["parts"]}
        for s in self.card["signals"]:
            self.assertIn(s.get("part"), parts, s["id"])
        for p in self.card["map"]["parts"]:
            if p.get("anchor"):
                self.assertIn("{#" + p["anchor"] + "}", self.arch, p["id"])

    def test_solid_lines_have_refs(self):
        for f in self.card["map"]["flows"]:
            if f["evidence"] != "inferred":
                self.assertTrue(f.get("refs"), f)
            else:
                self.assertFalse(f.get("refs"), f)

    def test_svg_links_point_at_existing_anchors(self):
        anchors = L.anchors_of(self.arch) | CM.marker_anchors(self.arch, self.cards)
        for case in [None] + self.card["map"]["cases"]:
            svg = CM.svg(self.card, case)
            hrefs = re.findall(r'<a class="cm-link" href="#([^"]+)"', svg)
            self.assertEqual(len(hrefs), len(self.card["map"]["parts"]))
            for h in hrefs:
                self.assertIn(h, anchors)
            # dashed lines are exactly the inferred flows
            self.assertEqual(svg.count('class="cm-ln cm-ln-inferred" d="M') - 1,  # minus the legend sample
                             sum(1 for f in self.card["map"]["flows"] if f["evidence"] == "inferred"))
            self.assertNotIn("`", svg)
            self.assertNotIn("[^", svg)

    def test_layout_text_fits_and_nodes_do_not_overlap(self):
        lay = CM.Layout(self.card)
        boxes = [(n.x, n.y, n.x + n.w, n.y + CM.NH) for n in lay.nodes.values()]
        for i, a in enumerate(boxes):
            for b in boxes[i + 1:]:
                self.assertFalse(a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3], (a, b))
        asg = CM.assignments(self.card)
        for n in lay.nodes.values():
            self.assertLessEqual(CM.text_width(n.name, CM.NAME_SIZE, True), n.w - 12, n.name)
            if not n.external:
                self.assertLessEqual(CM.text_width(CM.count_text(asg[n.key]), CM.COUNT_SIZE), n.w - 12, n.key)
        # orthogonal segments stay outside every node box (except where they touch their own end)
        for e in lay.edges:
            pts = lay.points(e)
            for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
                for n in lay.nodes.values():
                    if n in (e["a"], e["b"]):
                        continue
                    lx, hx, ly, hy = min(x1, x2), max(x1, x2), min(y1, y2), max(y1, y2)
                    self.assertFalse(lx < n.x + n.w and n.x < hx and ly < n.y + CM.NH and n.y < hy,
                                     (e["flow"]["from"], e["flow"]["to"], n.key))

    def test_case_steps_numbered_in_order(self):
        for case in self.card["map"]["cases"]:
            svg = CM.svg(self.card, case)
            nums = re.findall(r'class="cm-badge-t"[^>]*>([^<]+)<', svg)
            self.assertEqual(sorted(int(x) for n in nums for x in n.split("·")), list(range(1, len(case["steps"]) + 1)))
            md = CM.render_cases(self.card, "architecture/prometheus.md")
            block = md.split(f"{{#case-{case['id']}}}")[1].split("### ")[0]
            names = CM.part_names(self.card)
            items = re.findall(r"^(\d+)\. \[([^\]]+)\]", block, re.M)
            self.assertEqual([int(n) for n, _ in items], list(range(1, len(case["steps"]) + 1)))
            self.assertEqual([nm for _, nm in items], [names[s["part"]] for s in case["steps"]])

    def test_expand_leaves_no_marker(self):
        out = CM.expand(self.arch, "architecture/prometheus.md", self.cards)
        self.assertIsNone(CM.MARKER.search(out))
        self.assertNotIn("<!-- component-map", out)
        for p in self.card["map"]["parts"]:
            self.assertIn(f'id="part-{p["id"]}"', out)
        for c in self.card["map"]["cases"]:
            self.assertIn(f"{{#case-{c['id']}}}", out)
        self.assertIn("../components/prometheus.md#wal-write-failed", out)
        self.assertIn("[^p-wal-log]", out)
        # an `also` sentence carries its own chip and footnotes
        self.assertIn("由定義倒推，最後一次 reload 約在 85s／95s", out)
        self.assertIn('<span class="at-chip at-ev-inferred">推論</span>[^exp-prom-storage]', out)

    def test_map_yaml_entry(self):
        with open(os.path.join(ROOT, "catalog", "map.yaml"), encoding="utf-8") as f:
            m = yaml.safe_load(f)["cards"]["prometheus"]["map"]
        self.assertEqual(m, CM.index(self.card))
        self.assertEqual([r["id"] for r in m["rows"]], ["write", "read", "shared"])
        wal = next(p for p in m["parts"] if p["id"] == "wal")
        self.assertEqual(wal, {"id": "wal", "name": "WAL 寫入", "anchor": "wal", "signals": ["wal-write-failed"],
                               "silent_failures": 1, "blind_spots": 0})
        self.assertEqual(sum(len(p["signals"]) for p in m["parts"]), len(self.card["signals"]))
        self.assertIn({"from": "notifier", "to": "external", "to_name": "Alertmanager", "evidence": "code"}, m["flows"])
        case = next(c for c in m["cases"] if c["id"] == "disk-full-wal")
        self.assertEqual(case["steps"], ["wal", "tsdb-maintenance", "disk", "head"])
        # cards without map have no map entry
        built = M.build_map(list(self.cards.values()))
        self.assertTrue(all("map" not in e for cid, e in built["cards"].items() if not CM.has_map(self.cards[cid])))

    def test_marker_problems(self):
        self.assertEqual(CM.marker_problems("architecture/prometheus.md", self.arch, self.cards), [])
        self.assertTrue(CM.marker_problems("index.md", "<!-- component-map: prometheus -->", self.cards))
        self.assertTrue(CM.marker_problems("architecture/vmagent.md", "<!-- component-map: vmagent -->", self.cards))


if __name__ == "__main__":
    unittest.main()
