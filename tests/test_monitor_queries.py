"""monitor_queries: the shape checks in tools/catalog.py (one failing example per rule) and the
component-map-monitor marker in tools/component_map.py (table groups, overview counts, one section per entry)."""
import copy
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import catalog as C  # noqa: E402
import component_map as CM  # noqa: E402

REFS = C.load_refs(ROOT)
MARIADB = next(c for c in C.load_components(ROOT) if c.get("id") == "mariadb")
PAGE = "architecture/mariadb-monitoring.md"


def card(fn=None):
    c = copy.deepcopy(MARIADB)
    if fn:
        fn(c)
    return c


def item(c, i=0):
    return c["monitor_queries"][i]


def errors(c):
    return C.check_monitor_queries(c, REFS) + C.check_component_map(c, REFS, ROOT)


class Checks(unittest.TestCase):
    def test_card_is_valid(self):
        self.assertEqual(errors(card()), [])

    def test_each_rule(self):
        cases = [
            (lambda c: item(c).update(extra=1), "extra"),
            (lambda c: item(c)["work"].update(by=["rows"]), "'rows' 不在允許的值"),
            (lambda c: item(c)["work"].update(by=[]), "by 要是非空清單"),
            (lambda c: item(c)["series"].update(by=["fixed", "tables"]), "有 fixed 就不能再有別的值"),
            (lambda c: item(c, 1).update(collectors=["global_status"]), "已經在 global-status"),
            (lambda c: item(c, 1).update(id="global-status"), "global-status"),
            (lambda c: item(c)["on_basis"].update(state="maybe"), "state 只能是"),
            (lambda c: item(c).pop("steps"), "缺少 steps"),
            (lambda c: item(c)["steps"][0].update(part="nowhere"), "'nowhere' 不是 map.parts 的 id"),
            (lambda c: item(c)["holds"][0].update(part="nowhere"), "'nowhere' 不是 map.parts 的 id"),
            (lambda c: item(c)["holds"][0].update(part="pfs"), "不在這個項目的 steps"),
            (lambda c: (item(c).pop("placement_why", None), item(c).update(placement="slow")), "有 placement 就要有 placement_why"),
            (lambda c: item(c).update(placement="later", placement_why="w"), "placement 只能是"),
            (lambda c: (item(c).pop("placement", None), item(c).update(placement_why="w")), "placement_why 只用在有 placement 時"),
            (lambda c: item(c)["sends"].update(evidence="tested"), "tested_by"),
            (lambda c: item(c)["steps"][0].update(evidence="tested"), "tested_by"),
            (lambda c: item(c)["sends"].update(evidence="inferred"), "missing"),
            (lambda c: item(c).update(default="yes"), "default 要是 true 或 false"),
            (lambda c: item(c).update(holds=None), "holds 要是清單"),
            (lambda c: item(c).pop("series"), "缺少 series"),
            (lambda c: c["map"].update(monitor_page="architecture/mariadb-queries.md"), "component-map-monitor"),
        ]
        for fn, text in cases:
            with self.subTest(text=text):
                e = errors(card(fn))
                self.assertTrue(any(text in x for x in e), (text, e))

    def test_steps_optional_when_fails_or_absent(self):
        def fn(c):
            item(c).pop("steps")
            item(c)["holds"] = []
            item(c)["on_basis"]["state"] = "absent"
        self.assertEqual(errors(card(fn)), [])

    def test_monitor_step_counters_count_as_used(self):
        c = card()
        self.assertEqual(C.monitor_step_counters(c), set())
        item(c)["steps"][0]["counters"] = ["Questions"]
        self.assertIn("Questions", C.monitor_step_counters(c))


class Render(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.card = card()
        cls.md = CM.render_monitor(cls.card, PAGE)

    def test_sections_and_anchors(self):
        for q in self.card["monitor_queries"]:
            self.assertIn(f"{{#mq-{q['id']}}}", self.md)
        for a in ("mq-table", "mq-map"):
            self.assertIn(f"{{#{a}}}", self.md)
        heads = set(re.findall(r"\{#([a-z0-9-]+)\}", self.md))
        with open(os.path.join(ROOT, "docs", PAGE), encoding="utf-8") as fh:
            raw = fh.read()
        self.assertTrue(CM.marker_anchors(raw, {"mariadb": self.card}) <= heads)
        self.assertEqual(CM.marker_problems(raw, PAGE, {"mariadb": self.card}), [])

    def test_group_order(self):
        groups = re.findall(r"\{#mq-by-([a-z]+)\}", self.md)
        order = [k for k in C.MONITOR_BY if k != "fixed"] + ["fixed"]
        self.assertEqual(groups, sorted(groups, key=order.index))
        present = {q["work"]["by"][0] for q in self.card["monitor_queries"]}
        self.assertEqual(groups, [k for k in order if k in present])

    def test_overview_counts(self):
        q = CM.monitor_overview_query(self.card)
        want = {}
        for mq in self.card["monitor_queries"]:
            for pid in {st["part"] for st in mq.get("steps") or []}:
                want[pid] = want.get(pid, 0) + 1
        self.assertEqual({k: int(v) for k, v in q["_badges"].items()}, want)
        svg = CM.figure_view(self.card, query=q, link="")
        for pid, n in want.items():
            self.assertIn(f">{n}<", svg)
        self.assertEqual(CM.figure_flows(self.card, query=q), [])

    def test_place_column_only_when_filled(self):
        def strip(c):
            for q in c["monitor_queries"]:
                q.pop("placement", None)
                q.pop("placement_why", None)
        self.assertNotIn("建議 |", CM.render_monitor(card(strip), PAGE).split("{#mq-map}")[0])
        c = card(lambda c: (strip(c), item(c).update(placement="slow", placement_why="w")))
        self.assertIn("建議 |", CM.render_monitor(c, PAGE).split("{#mq-map}")[0])

    def test_parts_list_links_back(self):
        md = CM.render_parts_text(self.card, "architecture/mariadb.md")
        self.assertIn("讀這裡的監控查詢", md)
        self.assertIn("mariadb-monitoring.md#mq-global-status", md)

    def test_index(self):
        idx = CM.monitor_index(self.card)
        self.assertEqual([e["id"] for e in idx], [q["id"] for q in self.card["monitor_queries"]])
        self.assertEqual(idx[0]["work_by"], ["connections"])


if __name__ == "__main__":
    unittest.main()
