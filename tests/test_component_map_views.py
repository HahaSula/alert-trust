"""Pictures and pages of a component map with views (the MariaDB card and a small test card): one picture per view,
faded boxes, the two kinds of line, the bad-query pictures, the part blocks, the query sections, the usage page
detail blocks, the markers on map.page / map.queries_page, blanks in rows, and the layout checks."""
import copy
import os
import re
import sys
import unittest

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_pages as B  # noqa: E402
import catalog as C  # noqa: E402
import check_docs_links as L  # noqa: E402
import component_map as CM  # noqa: E402
import test_card_map_fields as F  # noqa: E402

FONT_DEFAULT = {"cm-name": CM.NAME_SIZE, "cm-count": CM.COUNT_SIZE, "cm-row": CM.TITLE_SIZE, "cm-legend": CM.LEGEND_SIZE,
                "cm-badge-t": CM.BADGE_SIZE}
TEXT = re.compile(r'<text class="([a-z-]+)"([^>]*)>([^<]*)</text>')


def font_size(cls: str, attrs: str) -> float:
    m = re.search(r'style="font-size:([\d.]+)px"', attrs)
    return float(m.group(1)) if m else FONT_DEFAULT[cls]


def small():
    """The test card of test_card_map_fields with a page for the usage links."""
    return copy.deepcopy(F.BASE)


def figures(card):
    return [(v["id"], None) for v in card["map"]["views"]] + [(None, q) for q in CM.query_cases(card)]


class MariaDBPictures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cards = {c["id"]: c for c in C.load_components()}
        cls.card = cls.cards["mariadb"]

    def test_view_draws_only_its_flows(self):
        for v in self.card["map"]["views"]:
            svg = CM.svg(self.card, view=v["id"])
            flows = [f for f in self.card["map"]["flows"] if f["view"] == v["id"]]
            self.assertEqual(svg.count('<g class="cm-edge">'), len(flows), v["id"])
            names = CM.part_names(self.card)
            for f in flows:
                self.assertIn(f"<title>{CM.esc(names[f['from']])} → {CM.esc(names[f['to']])}（", svg)

    def test_faded_boxes_are_the_ones_no_line_touches(self):
        for v in self.card["map"]["views"]:
            svg = CM.svg(self.card, view=v["id"])
            ends = {x for f in self.card["map"]["flows"] if f["view"] == v["id"] for x in (f["from"], f["to"])}
            dim = set(re.findall(r'<a class="cm-link cm-dim" href="#part-([a-z-]+)"', svg))
            lit = set(re.findall(r'<a class="cm-link" href="#part-([a-z-]+)"', svg))
            self.assertEqual(lit, ends, v["id"])
            self.assertEqual(dim, {p["id"] for p in self.card["map"]["parts"]} - ends, v["id"])

    def test_blocks_lines_are_thick_with_a_flat_end(self):
        for v in self.card["map"]["views"]:
            svg = CM.svg(self.card, view=v["id"])
            blocks = sum(1 for f in self.card["map"]["flows"] if f["view"] == v["id"] and f["kind"] == "blocks")
            handoff = sum(1 for f in self.card["map"]["flows"] if f["view"] == v["id"] and f["kind"] == "handoff")
            # every picture has one legend sample of each kind
            self.assertEqual(len(re.findall(r'class="cm-ln cm-ln-blocks" d="[^"]+" marker-end="url\(#[^)]+-bar\)"', svg)),
                             blocks + 1)
            self.assertEqual(len(re.findall(r'class="cm-ln" d="[^"]+" marker-end="url\(#[^)]+-ah\)"', svg)), handoff + 1)
            self.assertIn(CM.LEGEND["handoff"], svg)
            self.assertIn(CM.LEGEND["blocks"], svg)

    def test_cites_lines_are_solid(self):
        cited = [f for f in self.card["map"]["flows"] if "cites" in f]
        self.assertTrue(cited)
        for v in {f["view"] for f in cited}:
            svg = CM.svg(self.card, view=v)
            self.assertNotIn("cm-ln-inferred", svg)

    def test_box_title_and_second_line(self):
        svg = CM.svg(self.card, view="read")
        self.assertIn('<a class="cm-link" href="#part-bp"><title>InnoDB buffer pool</title>', svg)
        self.assertIn('href="#part-sql"><title>SQL 執行</title>', svg)
        asg = CM.assignments(self.card)
        for p in self.card["map"]["parts"]:
            texts = CM.view_count_texts(self.card, p, asg[p["id"]])
            self.assertTrue(any(f">{t}</text>" in svg for t in texts), p["id"])
        bp = next(p for p in self.card["map"]["parts"] if p["id"] == "bp")
        self.assertEqual(CM.view_count_texts(self.card, bp, asg["bp"])[0], "訊號 2｜計數 1")
        files = next(p for p in self.card["map"]["parts"] if p["id"] == "files")
        self.assertEqual(CM.view_count_texts(self.card, files, asg["files"])[0], "沒有訊號｜計數 1")

    def test_boxes_stay_put_in_every_picture(self):
        where = None
        for view, q in figures(self.card):
            lay = CM.view_layout(self.card, view, q)
            pos = {k: (round(n.x, 3), round(n.y, 3)) for k, n in lay.nodes.items()}
            where = where or pos
            self.assertEqual(pos, where, view or q["id"])

    def test_query_picture(self):
        for q in CM.query_cases(self.card):
            svg = CM.svg(self.card, query=q, link="mariadb.md")
            steps, spread = CM.query_parts(self.card, q)
            nums = re.findall(r'class="cm-badge-t"[^>]*>([^<]+)<', svg)
            self.assertEqual(sorted(int(x) for n in nums for x in n.split("·")), list(range(1, len(q["steps"]) + 1)))
            self.assertEqual(svg.count("cm-node cm-node-spread"), len(spread) + (1 if spread else 0), q["id"])
            keep = set(steps) | set(spread)
            n = sum(1 for f in self.card["map"]["flows"] if f["from"] in keep and f["to"] in keep)
            self.assertEqual(svg.count('<g class="cm-edge">'), n, q["id"])
            self.assertIn('href="mariadb.md#part-', svg)
            dim = set(re.findall(r'<a class="cm-link cm-dim" href="mariadb.md#part-([a-z-]+)"', svg))
            self.assertEqual(dim, {p["id"] for p in self.card["map"]["parts"]} - keep)

    def test_close_parallels(self):
        """Same-direction segments overlapping longer than PARALLEL_RUN must be PARALLEL_GAP apart (THICK for two
        blocks lines); shorter overlaps, crossings and exact overlaps are other checks."""
        class Lay:
            flows = [{"from": "a", "to": "b", "kind": "handoff"}, {"from": "c", "to": "d", "kind": "handoff"},
                     {"from": "e", "to": "f", "kind": "blocks"}, {"from": "g", "to": "h", "kind": "blocks"}]
        real = CM.segments
        try:
            CM.segments = lambda lay: [(0, (100, 0, 100, 100)), (1, (104, 10, 104, 90)),   # 4 apart, run 80
                                       (2, (300, 0, 300, 100)), (3, (307, 0, 307, 100)),   # thick, 7 apart
                                       (0, (0, 200, 100, 200)), (1, (90, 203, 200, 203)),  # overlap only 10
                                       (2, (500, 0, 500, 100)), (3, (510, 0, 510, 100))]   # thick, 10 apart
            got = CM.close_parallels(Lay())
        finally:
            CM.segments = real
        self.assertEqual([(a, b, d) for a, b, d, _ in got], [("a → b", "c → d", 4), ("e → f", "g → h", 7)])

    def test_layout_checks_every_picture(self):
        """No segment through a box or a row title, ends on one side at least PORT_GAP apart, no two segments on
        top of each other, no text under MIN_FONT, every end inside its side."""
        for c in [x for x in self.cards.values() if CM.has_views(x)]:
            for view, q in figures(c):
                with self.subTest(card=c["id"], figure=view or q["id"]):
                    lay = CM.view_layout(c, view, q)
                    self.assertEqual(CM.layout_problems(lay), [])
                    svg = CM.svg(c, view=view, query=q)
                    room = lay.nw - 12
                    for cls, attrs, text in TEXT.findall(svg):
                        size = font_size(cls, attrs)
                        self.assertGreaterEqual(size, CM.MIN_FONT, (cls, text))
                        if cls in ("cm-name", "cm-count"):
                            self.assertLessEqual(CM.text_width(text, size, cls == "cm-name"), room + 0.5, text)

    def test_pages_expand(self):
        for page in (CM.map_page(self.card), CM.queries_page(self.card)):
            raw = open(os.path.join(ROOT, "docs", page), encoding="utf-8").read()
            out = CM.expand(raw, page, self.cards)
            self.assertIsNone(CM.MARKER.search(out))
            anchors = L.anchors_of(out)
            self.assertLessEqual(CM.marker_anchors(raw, self.cards), anchors | {"map-parts"})
            refs = C.load_refs()
            for k in set(re.findall(r"\[\^([a-z0-9][a-z0-9-]*)\]", out)):
                self.assertIn(k, refs)
        raw = open(os.path.join(ROOT, "docs", "architecture/mariadb.md"), encoding="utf-8").read()
        out = CM.expand(raw, "architecture/mariadb.md", self.cards)
        self.assertEqual(out.count('<svg class="cm"'), len(self.card["map"]["views"]))
        for p in self.card["map"]["parts"]:
            self.assertEqual(out.count(f'<span id="part-{p["id"]}"></span>'), 1)
        for r in self.card["map"]["rows"]:
            self.assertIn(f"{{#row-{r['id']}}}", out)
        self.assertIn("{#map-other-versions}", out)
        q = open(os.path.join(ROOT, "docs", "architecture/mariadb-queries.md"), encoding="utf-8").read()
        qout = CM.expand(q, "architecture/mariadb-queries.md", self.cards)
        self.assertEqual(qout.count('<svg class="cm"'), len(CM.query_cases(self.card)))

    def test_map_yaml_entry(self):
        with open(os.path.join(ROOT, "catalog", "map.yaml"), encoding="utf-8") as f:
            m = yaml.safe_load(f)["cards"]["mariadb"]["map"]
        self.assertEqual(m, CM.index(self.card))
        self.assertEqual(m["basis"], "MariaDB 11.4.13")
        self.assertEqual([v["id"] for v in m["views"]], ["read", "work", "memory", "write", "wait"])
        self.assertTrue(all(None not in r["parts"] for r in m["rows"]))
        self.assertEqual(sum(len(r["parts"]) for r in m["rows"]), len(self.card["map"]["parts"]))
        bp = next(p for p in m["parts"] if p["id"] == "bp")
        self.assertEqual(bp["scope"], "shared")
        self.assertEqual(bp["counters"], ["Innodb_buffer_pool_wait_free"])
        self.assertIn({"from": "sql", "to": "mdl", "kind": "handoff", "view": "read", "cites": ["metadata-lock"]}, m["flows"])
        self.assertTrue(all("evidence" not in f for f in m["flows"] if "cites" in f))
        q = next(x for x in m["queries"] if x["id"] == "full-scan")
        self.assertEqual(q["steps"][0], "sql")
        self.assertEqual(set(q), {"id", "case", "steps", "spreads", "continues"})
        self.assertEqual(len(m["queries"]), len(CM.query_cases(self.card)))


class SmallCardOutput(unittest.TestCase):
    def setUp(self):
        self.card = small()
        self.page = "architecture/x.md"

    def test_view_picture_and_table(self):
        md = CM.render_views(self.card, self.page)
        self.assertIn("依據的版本：MariaDB 11.4.13。", md)
        self.assertIn("{#view-read}", md)
        self.assertIn("{#view-write}", md)
        read = md.split("{#view-write}")[0]
        self.assertEqual(read.count('<g class="cm-edge">'), 1)
        # the cites line: 同 and the failure mode (no usage page for this card: plain id)
        self.assertIn("| 卡住時影響 | t | 同 `f-wait` |", md)
        # an inferred line is dashed
        write = md.split("{#view-write}")[1]
        self.assertEqual(write.count('class="cm-ln cm-ln-inferred" d="M'), 2)   # the line and the legend sample
        self.assertIn('href="#part-p-a"><title>A 的全名</title>', md)

    def test_part_blocks(self):
        md = CM.render_parts_text(self.card, self.page)
        self.assertIn("### 列一 {#row-r1}", md)
        a = md.split('<span id="part-p-a"></span>')[1].split("---")[0]
        self.assertIn("**A**（A 的全名）", a)
        self.assertIn("每條連線一份", a)
        self.assertIn('<span class="at-chip at-ev-code">讀碼</span>[^r1]', a)
        self.assertIn("- **什麼時候用到：**何時", a)
        self.assertIn("- **參數：**`x_size`", a)
        self.assertIn("- **status 計數：**`Cnt_a`[^r1]", a)
        self.assertIn("- **另外：**實驗 <span class=\"at-chip at-ev-tested\">實測</span>[^x1]", a)
        self.assertIn("- **另外：**推論 缺：缺什麼", a)
        self.assertIn("- **版本：**<span class=\"at-chip at-ver\">版本：≥ 11.4</span>", a)
        self.assertIn("- **線：**交給 [B](#view-read)", a)
        self.assertIn("卡住時影響 [B](#view-write)", a)
        self.assertIn("接手自 [C](#view-write)", a)
        self.assertIn("[一](#query-q-1) 第 1 步", a)
        c = md.split('<span id="part-p-c"></span>')[1]
        self.assertIn("[一](#query-q-1) 被波及", c)
        b = md.split('<span id="part-p-b"></span>')[1].split("---")[0]
        self.assertIn("同 鎖", b)
        self.assertIn("### 其他版本才有的 {#map-other-versions}", md)
        self.assertIn("**舊**", md)
        self.assertIn("**A → 舊**（交給）", md)

    def test_other_version_part_fields(self):
        # a part only other versions have prints the same fields as any part (whatever it has)
        old = self.card["map"]["other_versions"]["parts"][0]
        old.update(when="舊版才用", params=["old_size"])
        md = CM.render_parts_text(self.card, self.page)
        o = md.split("{#map-other-versions}")[1].split("- **A → 舊**")[0]
        self.assertIn('<span id="part-p-old"></span>**舊**', o)
        for line in ("- **什麼時候用到：**舊版才用", "- **參數：**`old_size`", "- **status 計數：**`Old_cnt`",
                     "- **版本：**"):
            self.assertIn(line, o)
        self.assertNotIn("- **線：**", o)

    def test_query_section(self):
        md = CM.render_queries(self.card, self.page)
        self.assertIn("### 一 {#query-q-1}", md)
        self.assertIn("定義", md)
        self.assertIn("1. [A](#part-p-a)：t <span class=\"at-chip at-ev-code\">讀碼</span>[^r1]", md)
        self.assertIn("    - status 計數：`Cnt_b`[^r2]", md)
        self.assertIn("2. [B](#part-p-b)：t 同 `f-wait`", md)
        self.assertIn("3. [C](#part-p-c)：t 缺：缺", md)
        self.assertIn("| [A](#part-p-a) | 其他連線 | t 缺：缺 |", md)
        self.assertIn("| [B](#part-p-b) | [C](#part-p-c) |", md)
        self.assertIn("**看得到**：v[^r1]", md)
        self.assertIn("**接著會走到**：[二](#query-q-2)", md)
        self.assertIn("<small>順序：順序</small>", md)
        self.assertNotIn("舊格式", md)
        self.assertEqual(md.count('<svg class="cm"'), 2)
        # the map lives on another page: parts link there
        other = CM.render_queries(dict(self.card, map=dict(self.card["map"], page="architecture/x.md",
                                                            queries_page="architecture/y.md")), "architecture/y.md")
        self.assertIn("[A](x.md#part-p-a)", other)
        self.assertIn('href="x.md#part-p-a"', other)

    def test_query_md_without_map(self):
        c = small()
        c.pop("map")
        for q in c["bad_queries"]:
            for st in q.get("steps") or []:
                st.pop("counters", None)
            for st in q.get("steps") or []:
                st["part"] = {"p-a": "寫入路徑", "p-b": "鎖", "p-c": "日誌"}[st["part"]]
            for sp in q.get("spreads") or []:
                sp["via"] = "寫入路徑"
        md = "\n".join(CM.query_md(c, c["bad_queries"][0], "usage/x.md"))
        self.assertIn("1. 寫入路徑：t", md)
        self.assertIn("| 寫入路徑 | 其他連線 |", md)
        self.assertNotIn("](#part-", md)
        self.assertNotIn("<svg", md)

    def test_marker_anchors(self):
        cards = {"t": self.card}
        text = "<!-- component-map: t -->\n<!-- component-map-parts: t -->\n<!-- component-map-queries: t -->\n"
        a = CM.marker_anchors(text, cards)
        self.assertTrue({"view-read", "view-write", "row-r1", "row-r2", "part-p-a", "map-other-versions",
                         "query-q-1", "query-q-2"} <= a)
        self.assertNotIn("map-flows", a)

    def test_marker_pages(self):
        c = dict(self.card, map=dict(self.card["map"], page="architecture/x.md", queries_page="architecture/y.md"))
        cards = {"t": c}
        self.assertEqual(CM.marker_problems("architecture/x.md", "<!-- component-map: t -->", cards), [])
        self.assertTrue(CM.marker_problems("architecture/y.md", "<!-- component-map: t -->", cards))
        self.assertEqual(CM.marker_problems("architecture/y.md", "<!-- component-map-queries: t -->", cards), [])
        self.assertTrue(CM.marker_problems("architecture/x.md", "<!-- component-map-queries: t -->", cards))

    def test_index_new_fields(self):
        c = small()
        c["map"]["rows"][0]["parts"].insert(1, None)
        m = CM.index(c)
        self.assertEqual(m["rows"][0]["parts"], ["p-a", "p-b"])
        self.assertEqual(m["queries"][0], {"id": "q-1", "case": "一", "steps": ["p-a", "p-b", "p-c"],
                                           "spreads": [{"via": "p-a", "to": "其他連線"}, {"via": "p-b", "to": "p-c"}],
                                           "continues": ["q-2"]})
        self.assertEqual([q["id"] for q in m["queries"]], ["q-1", "q-2"])
        self.assertIn({"from": "p-a", "to": "p-b", "kind": "blocks", "view": "write", "cites": ["f-wait"]}, m["flows"])


class Blanks(unittest.TestCase):
    def test_blank_cells(self):
        c = small()
        c["map"]["rows"][0]["parts"] = ["p-a", None, "p-b"]
        self.assertEqual(F.all_errors(c), [])
        lay = CM.view_layout(c, "read")
        self.assertEqual((lay.nodes["p-a"].col, lay.nodes["p-b"].col), (0, 2))
        # only blanks between: a straight line in the row
        self.assertEqual([e["kind"] for e in lay.edges], ["straight"])
        self.assertEqual(CM.layout_problems(lay), [])

    def test_blank_row_rejected(self):
        c = small()
        c["map"]["rows"][1]["parts"] = [None]
        self.assertTrue(any("空位寫 ~" in e for e in F.all_errors(c)))
        c = small()
        c["map"]["rows"][0]["parts"] = ["p-a", None, "p-b", "p-a"]
        self.assertTrue(any("要剛好出現在一列" in e for e in F.all_errors(c)))


class MarkerPageChecks(unittest.TestCase):
    def test_page_must_exist(self):
        c = small()
        c["map"]["page"] = "architecture/nope.md"
        self.assertTrue(any("map.page 'architecture/nope.md' 不是 docs/ 底下存在的頁面" in e for e in F.all_errors(c)))

    def test_page_needs_both_markers(self):
        c = small()
        c["map"]["page"] = "architecture/prometheus.md"   # exists, has the markers of another card only
        errs = F.all_errors(c)
        self.assertTrue(any("<!-- component-map: t -->" in e for e in errs), errs)
        self.assertTrue(any("<!-- component-map-parts: t -->" in e for e in errs), errs)

    def test_queries_page_needs_marker(self):
        c = small()
        c["map"]["queries_page"] = "architecture/prometheus.md"
        errs = F.all_errors(c)
        self.assertTrue(any("<!-- component-map-queries: t -->" in e for e in errs), errs)

    def test_mariadb_pages_pass(self):
        cards = {x["id"]: x for x in C.load_components()}
        card = cards["mariadb"]
        self.assertEqual([e for e in C.check_component_map(card, C.load_refs()) if "page" in e or "component-map" in e], [])
        for page in ("architecture/mariadb.md", "architecture/mariadb-queries.md"):
            raw = open(os.path.join(ROOT, "docs", page), encoding="utf-8").read()
            self.assertEqual(CM.marker_problems(page, raw, cards), [])


class UsagePage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.card = {c["id"]: c for c in C.load_components()}["mariadb"]
        cls.page = B.usage_page(cls.card)

    def test_detail_blocks(self):
        for u in self.card["usage"]:
            if B.has_details(u):
                self.assertEqual(self.page.count(f'<span id="u-{u["id"]}"></span>'), 1, u["id"])
                self.assertIn(f"[`{u['id']}`](#u-{u['id']})", self.page)
        u = next(x for x in self.card["usage"] if x["id"] == "idle-transaction-timeout")
        block = self.page.split(f'<span id="u-{u["id"]}"></span>')[1].split("---")[0]
        for label in ("為什麼有效", "上限", "做了之後", "代價", "另外"):
            self.assertIn(f"- **{label}：**", block)
        self.assertIn("(../components/mariadb.md#usage-idle-transaction-timeout)", block)

    def test_labels_and_after_signals(self):
        # the card has usage[].after: the note also says the detail blocks list what to look at once done
        self.assertIn(B.TUNE_NOTE_SCOPED.replace("</small>", B.TUNE_NOTE_AFTER + "</small>"), self.page)
        self.assertIn("限縮：[`", self.page)
        self.assertIn("降低機會：[`", self.page)
        u = next(x for x in self.card["usage"] if x.get("reduces") and not x.get("prevents"))
        modes = {f["id"]: f for f in self.card["failure_modes"]}
        sigs = [s for x in u["reduces"] for s in modes[x]["detected_by"].get("signals") or []]
        self.assertTrue(sigs)
        self.assertIn(B.sig_links("mariadb", list(dict.fromkeys(sigs))), B.after_signals(self.card, u))

    def test_query_links(self):
        for q in CM.query_cases(self.card):
            self.assertIn(f"](../architecture/mariadb-queries.md#query-{q['id']})", self.page)

    def test_card_without_map_prints_steps(self):
        c = small()
        c.pop("map")
        c["id"] = "mysql"
        for q in c["bad_queries"]:
            for st in q.get("steps") or []:
                st.pop("counters", None)
        out = B.usage_page(c)
        self.assertIn("### 一 {#query-q-1}", out)
        self.assertIn("1. p-a：t", out)
        self.assertNotIn("#part-", out)
        self.assertNotIn("mariadb-queries", out)

    def test_components_page(self):
        out = B.component_page(self.card, C.load_sources(), C.load_contracts())
        self.assertIn("[內部元件地圖](../architecture/mariadb.md)", out)
        self.assertIn("](../architecture/mariadb-queries.md#query-full-scan)", out)


class CardWithoutMapOutput(unittest.TestCase):
    """The usage page of a card without map: variants, step metrics, counter notes and footnotes from the top-level
    counters, the tested spread, not_covered_queries; the components page links the query to the usage page."""
    def setUp(self):
        self.card = F.no_map_card()
        self.card["id"] = "mongodb_exporter"
        self.page = "usage/mongodb.md"

    def test_query_md(self):
        q = self.card["bad_queries"][0]
        md = "\n".join(CM.query_md(self.card, q, self.page))
        self.assertIn("    - status 計數：`Cnt_x`[^r2]（對應沒有讀）", md)
        self.assertIn("    - exporter 的 metric：`exp_cnt_x_total`", md)
        self.assertIn("**變形**", md)
        self.assertIn(f"- **包在交易裡**：t {CM.chip('code')}[^r1]", md)
        self.assertIn(f"    - a {CM.chip('tested')}[^x1]", md)
        self.assertIn(f"| 交易 | 其他寫入者 | 實驗看到 | {CM.chip('tested')}[^x1] |", md)
        self.assertLess(md.index("**變形**"), md.index("**波及誰**"))
        self.assertNotIn("](#part-", md)

    def test_counter_note_with_map(self):
        c = small()
        c["map"]["counters"]["Cnt_b"]["note"] = "n"
        self.assertEqual(CM.counter_links(c, ["Cnt_b", "Cnt_a"]), "`Cnt_b`[^r2]（n）、`Cnt_a`[^r1]")

    def test_not_covered_md(self):
        md = "\n".join(CM.not_covered_md(self.card, self.page))
        self.assertIn("### 研究過、沒有收成查詢的情況 {#not-covered-queries}", md)
        self.assertIn(f'- <span id="not-covered-nc-1"></span>**沒收的情況**：為什麼 {CM.chip("code")}[^r1]', md)
        self.assertEqual(CM.not_covered_md(small(), self.page), [])

    def test_usage_page(self):
        out = B.usage_page(self.card)
        self.assertIn("| [一](#query-q-1)", out)
        sec = out.split("### 一 {#query-q-1}")[1]
        self.assertTrue(sec.lstrip().startswith("定義"), sec[:40])
        self.assertIn("<small>順序：順序</small>", sec)
        self.assertIn("{#not-covered-queries}", out)
        self.assertLess(out.index("{#not-covered-queries}"), out.index("{#diagnose}"))

    def test_components_page(self):
        page = "components/mongodb_exporter.md"
        bq = self.card["bad_queries"]
        self.assertEqual(B.query_case(self.card, bq[0], page), "[一](../usage/mongodb.md#query-q-1)")
        self.assertEqual(B.query_case(self.card, bq[2], page), "舊格式")
        self.assertEqual(B.query_case(dict(self.card, id="not_a_db"), bq[0], page), "一")


class MongoDBPages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.card = {c["id"]: c for c in C.load_components()}["mongodb_exporter"]

    def test_usage_page(self):
        out = B.usage_page(self.card)
        for q in CM.query_cases(self.card):
            self.assertIn(f"### {q['case']} {{#query-{q['id']}}}", out)
        self.assertIn("`wiredTiger.transaction.update conflicts`[^mg80-hs-wtuc]（欄位與顯示名稱的對應沒有讀；依據是實驗）", out)
        self.assertIn("exporter 的 metric：`mongodb_ss_metrics_operation_writeConflicts`", out)
        self.assertIn("- **多文件交易**：", out)
        self.assertIn("**讀取集中在少數文件**", out)
        self.assertIn("[^exp-mongodb-hotspot]", out)

    def test_components_page(self):
        out = B.component_page(self.card, C.load_sources(), C.load_contracts())
        self.assertIn("](../usage/mongodb.md#query-hot-document-writes)", out)
        self.assertIn("](../usage/mongodb.md#query-increasing-key-inserts)", out)


if __name__ == "__main__":
    unittest.main()
