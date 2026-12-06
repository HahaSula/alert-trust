"""Second form of the component map (views, counters, cites, other_versions, signals on parts), the bad_queries
steps / spreads, the usage fields bounds / reduces / why / limit / then / cost / also, silent_failures also, and the
MariaDB card that uses them."""
import copy
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import catalog as C  # noqa: E402
import component_map as CM  # noqa: E402

REFS = {"r1": {"kind": "code"}, "r2": {"kind": "code"},
        "x1": {"kind": "experiment", "hypotheses": [
            {"id": "h1", "claim": "c", "versions": ["MariaDB 11.4.13"], "method": "m", "expect": {"appear": ["a"]},
             "result": "pass"}]}}
BASE = {
    "_path": "t.yaml", "id": "t", "name": "T",
    "signals": [{"id": "s-a"}, {"id": "s-b"}, {"id": "s-out"}],
    "mechanisms": [{"id": "m-lock", "name": "鎖", "resource": "r", "text": "t", "evidence": "code", "refs": ["r1"]}],
    "failure_modes": [{"id": f, "mechanism": "m-lock", "trigger": "t", "effect": "e", "detected_by": {"signals": ["s-a"]},
                       "evidence": "code", "refs": ["r1"]} for f in ("f-wait", "f-full", "f-third")],
    "usage": [{"id": "u-1", "text": "做法", "evidence": "code", "refs": ["r1"], "why": "原因", "bounds": ["f-wait"],
               "limit": "上限", "reduces": ["f-full"], "then": "之後", "cost": "代價",
               "also": [{"text": "實驗看到", "evidence": "tested", "refs": ["x1"], "tested_by": ["x1#h1"]}],
               "versions": {"max": "10.11", "note": "n"}}],
    "silent_failures": [{"text": "x", "evidence": "code", "source": "src", "refs": ["r1"],
                         "also": [{"text": "y", "evidence": "tested", "refs": ["x1"], "tested_by": ["x1#h1"]}]}],
    "map": {
        "basis": "MariaDB 11.4.13",
        "views": [{"id": "read", "title": "讀"}, {"id": "write", "title": "寫"}],
        "rows": [{"id": "r1", "title": "列一", "parts": ["p-a", "p-b"]}, {"id": "r2", "title": "列二", "parts": ["p-c"]}],
        "parts": [
            {"id": "p-a", "name": "A", "title": "A 的全名", "text": "說明", "scope": "per-connection", "when": "何時",
             "params": ["x_size"], "counters": ["Cnt_a"], "signals": ["s-a", "s-b"], "evidence": "code", "refs": ["r1"],
             "also": [{"text": "實驗", "evidence": "tested", "refs": ["x1"], "tested_by": ["x1#h1"]},
                      {"text": "推論", "evidence": "inferred", "missing": "缺什麼"}],
             "versions": {"min": "11.4"}},
            {"id": "p-b", "name": "B", "text": "重述", "scope": "shared", "signals": ["s-a"], "cites": ["m-lock"]},
            {"id": "p-c", "name": "C"}],
        "flows": [{"from": "p-a", "to": "p-b", "kind": "handoff", "view": "read", "text": "t", "evidence": "code",
                   "refs": ["r1"]},
                  {"from": "p-a", "to": "p-b", "kind": "blocks", "view": "write", "text": "t", "cites": ["f-wait"]},
                  {"from": "p-c", "to": "p-a", "kind": "handoff", "view": "write", "text": "t", "evidence": "inferred"}],
        "other_versions": {
            "parts": [{"id": "p-old", "name": "舊", "text": "t", "scope": "shared", "counters": ["Old_cnt"],
                       "evidence": "code", "refs": ["r2"], "versions": {"max": "10.11"}}],
            "flows": [{"from": "p-a", "to": "p-old", "kind": "handoff", "text": "t", "evidence": "code", "refs": ["r2"],
                       "versions": {"max": "10.11"}}]},
        "counters": {"Cnt_a": {"ref": "r1", "member": "a_count"}, "Cnt_b": {"ref": "r2", "member": "b_count"}},
    },
    "bad_queries": [
        {"id": "q-1", "case": "一", "definition": "定義", "signals": ["s-a"], "visible": "v", "not_visible": "n",
         "refs": ["r1"], "order_note": "順序",
         "steps": [{"part": "p-a", "text": "t", "counters": ["Cnt_b"], "signals": ["s-a"], "evidence": "code",
                    "refs": ["r1"], "also": [{"text": "a", "evidence": "tested", "refs": ["x1"], "tested_by": ["x1#h1"]}]},
                   {"part": "p-b", "text": "t", "cites": ["f-wait"]},
                   {"part": "p-c", "text": "t", "evidence": "inferred", "missing": "缺"}],
         "spreads": [{"via": "p-a", "to": "其他連線", "text": "t", "evidence": "inferred", "missing": "缺"},
                     {"via": "p-b", "to": "p-c", "text": "t", "cites": ["f-full"]}],
         "continues": ["q-2"]},
        {"id": "q-2", "case": "二", "signals": [], "visible": "只有計數", "not_visible": "n", "refs": ["r1"],
         "steps": [{"part": "p-c", "text": "t", "evidence": "code", "refs": ["r1"]}]},
        {"case": "舊格式", "signals": ["s-b"], "visible": "v", "not_visible": "n", "refs": ["r1"]},
    ],
}


def card(fn=None):
    c = copy.deepcopy(BASE)
    if fn:
        fn(c)
    return c


def all_errors(c):
    errors, _ = C.check_five_sections(c, REFS)
    return errors + C.check_mechanisms(c, REFS) + C.check_component_map(c, REFS, ROOT) + C.check_tested_by(c, REFS)


class Valid(unittest.TestCase):
    def test_base_is_valid(self):
        self.assertEqual(all_errors(card()), [])


class Checks(unittest.TestCase):
    def assertErr(self, fn, text):
        e = all_errors(card(fn))
        self.assertTrue(any(text in x for x in e), (text, e))

    def run_cases(self, cases):
        for fn, text in cases:
            with self.subTest(text=text):
                self.assertErr(fn, text)

    def test_map_cites(self):  # rule 1
        m = lambda c: c["map"]  # noqa: E731
        self.run_cases([
            (lambda c: m(c)["parts"][1].update(evidence="code"), "evidence＋refs 與 cites 二選一"),
            (lambda c: m(c)["flows"][1].update(refs=["r1"]), "evidence＋refs 與 cites 二選一"),
            (lambda c: m(c)["parts"][1].update(cites=["nope"]), "cites 的 'nope' 不是這張卡"),
            (lambda c: m(c)["flows"][1].update(cites=[]), "cites 要是非空的 id 清單"),
            (lambda c: m(c)["flows"][0].pop("evidence"), "evidence 只能是"),
        ])

    def test_map_kind_and_views(self):  # rule 2
        m = lambda c: c["map"]  # noqa: E731
        self.run_cases([
            (lambda c: m(c)["flows"][0].update(kind="feeds"), "kind 只能是"),
            (lambda c: m(c)["flows"][0].pop("view"), "每條線都要有 view"),
            (lambda c: m(c)["flows"][0].update(view="nope"), "view 'nope' 不是 map.views 的 id"),
            (lambda c: m(c)["views"].append({"id": "read", "title": "x"}), "id 'read' 重複"),
            (lambda c: m(c)["views"].append({"id": "idle", "title": "x"}), "views[idle] 沒有任何一條線"),
            (lambda c: m(c).pop("views"), "有 view，但 map 沒有 views"),
            (lambda c: m(c)["views"][0].pop("title"), "缺少 title"),
        ])

    def test_map_scope_and_text(self):  # rule 3
        m = lambda c: c["map"]  # noqa: E731
        self.run_cases([
            (lambda c: m(c)["parts"][0].update(scope="global"), "scope 只能是"),
            (lambda c: (m(c)["parts"][0].pop("evidence"), m(c)["parts"][0].pop("refs")), "有 text 就要有 evidence"),
            (lambda c: m(c)["parts"][0].update(title=""), "title 要是非空字串"),
            (lambda c: m(c)["parts"][0].update(params="x_size"), "params 要是非空的字串清單"),
        ])

    def test_map_counters(self):  # rule 4
        m = lambda c: c["map"]  # noqa: E731
        self.run_cases([
            (lambda c: m(c)["parts"][0].update(counters=["Nope"]), "counters 的 'Nope' 在 map.counters 沒有定義行"),
            (lambda c: c["bad_queries"][0]["steps"][0].update(counters=["Nope"]), "'Nope' 在 map.counters 沒有定義行"),
            (lambda c: m(c)["counters"]["Cnt_a"].update(ref="missing"), "ref 'missing' 不存在"),
            (lambda c: m(c)["counters"].update(Unused={"ref": "r1", "member": "u"}), "counters[Unused] 沒有任何元件"),
            (lambda c: m(c)["counters"]["Cnt_a"].pop("member"), "缺少 member"),
        ])
        # a step counts as use; other_versions parts need no line
        self.assertEqual(all_errors(card(lambda c: c["map"]["parts"][0].pop("counters")))[:1],
                         ["t.yaml: map.counters[Cnt_a] 沒有任何元件或 bad_queries 的步驟用到"])

    def test_map_part_signals(self):  # rule 5
        self.assertErr(lambda c: c["map"]["parts"][0].update(signals=["nope"]), "signals 的 'nope' 不在這張卡")

    def test_also(self):  # rule 6
        p = lambda c: c["map"]["parts"][0]  # noqa: E731
        self.run_cases([
            (lambda c: p(c)["also"][0].pop("tested_by"), "evidence: tested 要有 tested_by"),
            (lambda c: p(c)["also"][1].pop("missing"), "evidence: inferred 要有 missing"),
            (lambda c: p(c)["also"][0].update(tested_by=["x1#nope"]), "x1 沒有這個假設（E1）"),
            (lambda c: p(c)["also"][0].update(refs=["r1"]), "要同時列在 refs（E1）"),
            (lambda c: c["map"]["flows"][0].update(evidence="tested", refs=["x1"], tested_by=["x1#nope"]), "沒有這個假設（E1）"),
            (lambda c: c["bad_queries"][0]["steps"][0]["also"][0].pop("tested_by"), "要有 tested_by"),
            (lambda c: c["bad_queries"][0]["spreads"][0].pop("missing"), "evidence: inferred 要有 missing"),
            (lambda c: c["bad_queries"][0]["steps"][0].update(missing="x"), "missing 只用在 evidence: inferred"),
        ])

    def test_other_versions(self):  # rule 7
        ov = lambda c: c["map"]["other_versions"]  # noqa: E731
        self.run_cases([
            (lambda c: ov(c)["parts"][0].pop("versions"), "要有 versions"),
            (lambda c: ov(c)["flows"][0].pop("versions"), "要有 versions"),
            (lambda c: ov(c)["parts"][0].update(id="p-a"), "和 map.parts 重複"),
            (lambda c: c["map"]["rows"][1]["parts"].append("p-old"), "不放進 rows"),
            (lambda c: ov(c)["flows"][0].update(view="read"), "other_versions 的線不用 view"),
            (lambda c: ov(c)["flows"][0].update(to="nope"), "to 'nope' 不是"),
            (lambda c: c["map"]["flows"][0].update(to="p-old"), "to 'p-old' 不是"),
        ])

    def test_duplicate_flows(self):  # rule 8: same from, to, kind
        self.assertErr(lambda c: c["map"]["flows"].append(dict(c["map"]["flows"][0], view="write")), "同一條線重複")
        # same ends, different kind: allowed (BASE already has handoff and blocks between p-a and p-b)
        self.assertEqual(all_errors(card()), [])

    def test_signal_forms(self):
        self.assertErr(lambda c: c["signals"][2].update(part="p-a"), "不能混用")
        # with signals on parts, a signal without a part is fine; without them every signal needs a part
        self.assertErr(lambda c: [p.pop("signals", None) for p in c["map"]["parts"]], "每個訊號都要有 part")

    def test_assignments_both_forms(self):
        c = card()
        a = CM.assignments(c)
        self.assertEqual([s["id"] for s in a["p-a"]["signals"]], ["s-a", "s-b"])
        self.assertEqual([s["id"] for s in a["p-b"]["signals"]], ["s-a"])
        self.assertEqual(a["p-c"]["signals"], [])
        c2 = card(lambda c: ([p.pop("signals", None) for p in c["map"]["parts"]],
                             c["signals"][0].update(part="p-c"), c["signals"][1].update(part="p-c"),
                             c["signals"][2].update(part="p-a")))
        a2 = CM.assignments(c2)
        self.assertEqual([s["id"] for s in a2["p-c"]["signals"]], ["s-a", "s-b"])
        self.assertEqual([s["id"] for s in a2["p-a"]["signals"]], ["s-out"])
        idx = CM.index(c)
        self.assertEqual(idx["basis"], "MariaDB 11.4.13")
        self.assertEqual(idx["parts"][0]["signals"], ["s-a", "s-b"])
        self.assertIn({"from": "p-a", "to": "p-b", "kind": "blocks", "view": "write", "cites": ["f-wait"]}, idx["flows"])
        self.assertEqual(idx["other_versions"]["parts"], [{"id": "p-old", "name": "舊", "versions": "< 10.11"}])

    def test_bad_queries(self):
        q = lambda c, i=0: c["bad_queries"][i]  # noqa: E731
        self.run_cases([
            (lambda c: q(c, 1).update(id="q-1"), "id 'q-1' 重複"),
            (lambda c: q(c).update(id="Q 1"), "id 要是 kebab-case"),
            (lambda c: q(c).update(continues=["nope"]), "continues 的 'nope' 不是"),
            (lambda c: q(c).update(continues=["q-1"]), "continues 不能指自己"),
            (lambda c: q(c)["steps"][0].update(part="nope"), "part 'nope' 不是 map.parts 的 id"),
            (lambda c: q(c)["spreads"][0].update(via="nope"), "via 'nope' 不是 map.parts 的 id"),
            (lambda c: q(c)["spreads"][0].pop("to"), "缺少 to"),
            (lambda c: q(c)["steps"][0].update(signals=["nope"]), "signals 的 'nope' 不在這張卡"),
            (lambda c: q(c)["steps"][1].update(cites=["nope"]), "cites 的 'nope' 不是"),
            (lambda c: q(c)["steps"][2].pop("missing"), "evidence: inferred 要有 missing"),
            (lambda c: q(c)["steps"][0].update(versions={"note": "n"}), "versions 至少要有 min 或 max"),
            (lambda c: q(c).update(steps=[]), "steps 要是非空清單"),
            (lambda c: q(c).update(color="red"), "不認得 'color'"),
            (lambda c: q(c).update(definition=""), "definition 要是非空字串"),
            (lambda c: q(c, 1).pop("steps"), "缺少 signals"),       # [] only with steps
            (lambda c: q(c, 2).update(signals=[]), "缺少 signals"),
            (lambda c: q(c, 1).update(visible=""), "缺少 visible"),
        ])

    def test_bad_queries_without_map(self):
        c = card(lambda c: c.pop("map"))
        c["bad_queries"][0]["steps"][0].update(part="任何文字", counters=["Whatever"])
        c["counters"] = {"Whatever": {"ref": "r1"}}
        c["bad_queries"][0]["spreads"][1].update(via="另一段")
        self.assertEqual(C.check_bad_queries(c, REFS), [])
        c["bad_queries"][0]["steps"][0]["part"] = ""
        self.assertTrue(any("缺少 part" in e for e in C.check_bad_queries(c, REFS)))

    def test_usage_fields(self):
        u = lambda c: c["usage"][0]  # noqa: E731
        self.run_cases([
            (lambda c: u(c).update(bounds=["nope"]), "bounds 的 'nope' 不是這張卡 failure_modes 的 id"),
            (lambda c: u(c).update(reduces=["f-full", "f-full"]), "reduces 的 'f-full' 重複"),
            (lambda c: u(c).update(reduces=[]), "reduces 要是非空的 id 清單"),
            (lambda c: u(c).update(prevents=["f-wait"]), "'f-wait' 同時在 prevents 和 bounds"),
            (lambda c: u(c).update(related=["f-full"]), "'f-full' 同時在 reduces 和 related"),
            (lambda c: u(c).pop("limit"), "有 bounds 就要有 limit"),
            (lambda c: u(c).update(why=""), "why 要是非空字串"),
            (lambda c: u(c).update(then="  "), "then 要是非空字串"),
            (lambda c: u(c).update(cost=1), "cost 要是非空字串"),
            (lambda c: u(c).update(limit=""), "limit 要是非空字串"),
            (lambda c: u(c)["also"][0].pop("tested_by"), "要有 tested_by"),
            (lambda c: u(c).update(versions={"note": "n"}), "versions 至少要有 min 或 max"),
            (lambda c: c["silent_failures"][0]["also"][0].pop("tested_by"), "要有 tested_by"),
            (lambda c: c["silent_failures"][0].update(also=[]), "also 要是非空清單"),
        ])
        # prevents and related keep their own message (and are not reported twice)
        e = all_errors(card(lambda c: c["usage"][0].update(prevents=["f-third"], related=["f-third"])))
        self.assertEqual(sum("usage[u-1]" in x and "f-third" in x for x in e), 1, e)

    def test_tested_items_walked(self):
        items = [w for w, x in C.evidence_items(card()) if x.get("evidence") == "tested"]
        self.assertTrue(any(".map.parts[p-a].also" in w for w in items), items)
        self.assertTrue(any("bad_queries[q-1].steps" in w for w in items), items)
        self.assertTrue(any("silent_failures" in w for w in items), items)
        c = card(lambda c: c["map"]["flows"][0].update(evidence="tested", refs=["x1"]))
        self.assertTrue(any(".map.flows" in w for w, x in C.evidence_items(c) if x.get("evidence") == "tested"))
        self.assertFalse(any(".map.flows" in w for w, x in C.evidence_items(c, restated=False)))


def no_map_card(fn=None):
    """A card without map that uses the fields of the MongoDB card: top-level counters, steps[].metrics,
    variants, a tested spread, not_covered_queries."""
    c = card(lambda c: c.pop("map"))
    q = c["bad_queries"][0]
    for st, part in zip(q["steps"], ("寫入路徑", "鎖", "日誌")):
        st["part"] = part
    q["steps"][0].update(counters=["Cnt_x"], metrics=["exp_cnt_x_total"])
    q["spreads"][0]["via"] = "寫入路徑"
    q["spreads"][1]["via"] = "鎖"
    q["spreads"].append({"via": "交易", "to": "其他寫入者", "text": "實驗看到", "evidence": "tested", "refs": ["x1"],
                         "tested_by": ["x1#h1"]})
    q["variants"] = [{"name": "包在交易裡", "text": "t", "evidence": "code", "refs": ["r1"],
                      "also": [{"text": "a", "evidence": "tested", "refs": ["x1"], "tested_by": ["x1#h1"]}]}]
    c["bad_queries"][1]["steps"][0]["part"] = "日誌"
    c["counters"] = {"Cnt_x": {"ref": "r2", "note": "對應沒有讀"}}
    c["not_covered_queries"] = [{"id": "nc-1", "title": "沒收的情況", "text": "為什麼", "evidence": "code",
                                 "refs": ["r1"]}]
    if fn:
        fn(c)
    return c


class CardWithoutMap(unittest.TestCase):
    """The format items of the cards without map (MongoDB): 1 steps[].metrics, 2 spreads tested_by, 3 variants,
    4 top-level counters (and note on map.counters), 5 not_covered_queries, 6 free-text part / via."""
    def errs(self, fn=None, c=None):
        c = c if c is not None else no_map_card(fn)
        errors, _ = C.check_five_sections(c, REFS)
        return errors + C.check_component_map(c, REFS, ROOT) + C.check_tested_by(c, REFS)

    def assertErr(self, fn, text, c=None):
        e = self.errs(fn, c)
        self.assertTrue(any(text in x for x in e), (text, e))

    def test_valid(self):
        self.assertEqual(self.errs(), [])

    def test_metrics(self):  # 1
        st = lambda c: c["bad_queries"][0]["steps"][0]  # noqa: E731
        self.assertErr(lambda c: st(c).pop("also"), "metrics 只用在有 evidence: tested 的 also 的步驟")
        self.assertErr(lambda c: st(c).update(also=[{"text": "a", "evidence": "code", "refs": ["r1"]}]),
                       "metrics 只用在有 evidence: tested 的 also 的步驟")
        self.assertErr(lambda c: st(c).update(metrics=[]), "metrics 要是非空的字串清單")
        self.assertErr(lambda c: st(c).update(metrics=["a", "a"]), "metrics 的 'a' 重複")

    def test_spread_tested(self):  # 2
        sp = lambda c: c["bad_queries"][0]["spreads"][2]  # noqa: E731
        self.assertErr(lambda c: sp(c).pop("tested_by"), "spreads[3] evidence: tested 要有 tested_by")
        self.assertErr(lambda c: sp(c).update(refs=["r1"]), "tested_by 的 'x1' 要同時列在 refs（E1）")
        self.assertErr(lambda c: sp(c).update(tested_by=["x1#nope"]), "x1 沒有這個假設（E1）")
        self.assertErr(lambda c: sp(c).update(evidence="code"), "有 tested_by 但 evidence 不是 tested")
        items = [w for w, x in C.evidence_items(no_map_card()) if x.get("tested_by")]
        self.assertTrue(any(w.endswith(".spreads[2]") for w in items), items)

    def test_variants(self):  # 3
        v = lambda c: c["bad_queries"][0]["variants"][0]  # noqa: E731
        self.assertErr(lambda c: v(c).pop("name"), "variants[1] 缺少 name")
        self.assertErr(lambda c: v(c).update(text=""), "variants[1] 缺少 text")
        self.assertErr(lambda c: v(c).update(part="x"), "variants[1] 不認得 'part'")
        self.assertErr(lambda c: v(c).update(evidence="inferred"), "variants[1] evidence: inferred 要有 missing")
        self.assertErr(lambda c: v(c).update(cites=["m-lock"]), "variants[1] evidence＋refs 與 cites 二選一")
        self.assertErr(lambda c: v(c)["also"][0].pop("tested_by"), "variants[1].also[0] evidence: tested 要有 tested_by")
        self.assertErr(lambda c: v(c).update(evidence="tested", refs=["x1"]), "variants[1] evidence: tested 要有 tested_by")
        self.assertErr(lambda c: c["bad_queries"][0].update(variants=[]), "variants 要是非空清單")
        def cites(c):
            v(c).update(text="重述", cites=["m-lock"])
            del v(c)["evidence"], v(c)["refs"]
        self.assertEqual(self.errs(cites), [])

    def test_top_counters(self):  # 4
        self.assertErr(lambda c: c["counters"].pop("Cnt_x"), "counters 的 'Cnt_x' 在 map.counters 沒有定義行")
        self.assertErr(lambda c: c["counters"].update(Unused={"ref": "r1"}), "counters[Unused] 沒有任何 bad_queries 的步驟用到")
        self.assertErr(lambda c: c["counters"]["Cnt_x"].update(ref="nope"), "counters[Cnt_x] ref 'nope' 不存在")
        self.assertErr(lambda c: c["counters"]["Cnt_x"].update(note=""), "counters[Cnt_x] note 要是非空字串")
        self.assertErr(lambda c: c["counters"]["Cnt_x"].update(member=""), "counters[Cnt_x] member 要是非空字串")
        self.assertErr(lambda c: c["counters"]["Cnt_x"].update(line=1), "counters[Cnt_x] 不認得 'line'")
        self.assertErr(lambda c: c.update(counters=["Cnt_x"]), "counters 要是對應表")
        # a card with map keeps its counters in map.counters; note is allowed there too
        self.assertErr(None, "counters（最上層）只用在沒有 map 的卡片", c=card(lambda c: c.update(counters={})))
        self.assertEqual(all_errors(card(lambda c: c["map"]["counters"]["Cnt_a"].update(note="n"))), [])
        self.assertTrue(any("note 要是非空字串" in e
                            for e in all_errors(card(lambda c: c["map"]["counters"]["Cnt_a"].update(note=" ")))))

    def test_not_covered(self):  # 5
        n = lambda c: c["not_covered_queries"][0]  # noqa: E731
        self.assertErr(lambda c: n(c).pop("title"), "not_covered_queries[nc-1] 缺少 title")
        self.assertErr(lambda c: n(c).update(text=" "), "not_covered_queries[nc-1] 缺少 text")
        self.assertErr(lambda c: n(c).update(id="NC 1"), "id 要是 kebab-case")
        self.assertErr(lambda c: c["not_covered_queries"].append(dict(n(c))), "id 'nc-1' 重複")
        self.assertErr(lambda c: n(c).pop("refs"), "要有 refs")
        self.assertErr(lambda c: n(c).update(refs=["nope"]), "refs 'nope' 不存在")
        self.assertErr(lambda c: n(c).update(evidence="maybe"), "evidence 只能是")
        self.assertErr(lambda c: n(c).update(signals=["s-a"]), "不認得 'signals'")
        self.assertErr(lambda c: c.update(not_covered_queries=[]), "not_covered_queries 要是非空清單")

    def test_free_text_part_and_via(self):  # 6
        self.assertEqual(C.check_bad_queries(no_map_card(), REFS), [])
        self.assertErr(lambda c: c["bad_queries"][0]["steps"][0].update(part=""), "缺少 part")
        self.assertErr(lambda c: c["bad_queries"][0]["spreads"][0].update(via=""), "缺少 via")


class MongoDBCard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.card = next(c for c in C.load_components() if c["id"] == "mongodb_exporter")
        cls.refs = C.load_refs()

    def test_valid(self):
        self.assertEqual(C.check_bad_queries(self.card, self.refs), [])
        self.assertEqual(C.check_not_covered_queries(self.card, self.refs), [])
        self.assertEqual(C.check_tested_by(self.card, self.refs), [])

    def test_shape(self):
        self.assertNotIn("map", self.card)
        bq = self.card["bad_queries"]
        self.assertEqual(len(bq), 7)
        self.assertFalse(any("id" in q for q in bq[:5]))
        new = {q["id"]: q for q in bq[5:]}
        self.assertEqual({k: len(q["steps"]) for k, q in new.items()}, {"hot-document-writes": 5, "increasing-key-inserts": 4})
        self.assertEqual({k: len(q["spreads"]) for k, q in new.items()}, {"hot-document-writes": 6, "increasing-key-inserts": 2})
        self.assertEqual(len(new["hot-document-writes"]["variants"]), 1)
        self.assertEqual(new["hot-document-writes"]["signals"], ["tickets"])
        self.assertEqual(new["increasing-key-inserts"]["signals"], [])
        self.assertEqual(set(self.card["counters"]), {"wiredTiger.transaction.update conflicts",
                                                      "metrics.operation.writeConflicts"})
        self.assertNotIn("member", self.card["counters"]["wiredTiger.transaction.update conflicts"])
        self.assertEqual([x["id"] for x in self.card["not_covered_queries"]], ["sharded-shard-key", "read-concentration"])


class MariaDBCard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.card = next(c for c in C.load_components() if c["id"] == "mariadb")
        cls.refs = C.load_refs()

    def test_valid(self):
        self.assertEqual(C.check_component_map(self.card, self.refs), [])
        self.assertEqual(C.check_bad_queries(self.card, self.refs), [])
        self.assertEqual(C.check_tested_by(self.card, self.refs), [])

    def test_shape(self):
        m = self.card["map"]
        self.assertEqual(len(m["parts"]), 30)
        self.assertEqual(len(m["flows"]), 55)
        self.assertEqual({v["id"]: sum(f["view"] == v["id"] for f in m["flows"]) for v in m["views"]},
                         {"read": 17, "work": 10, "memory": 6, "write": 16, "wait": 6})
        self.assertEqual(sum("cites" in p for p in m["parts"]), 9)
        self.assertEqual(sum("cites" in f for f in m["flows"]), 8)
        self.assertNotIn("anchor", {k for p in m["parts"] for k in p})
        self.assertFalse(any("part" in s for s in self.card["signals"]))
        steps = [s for q in self.card["bad_queries"] for s in q.get("steps") or []]
        self.assertEqual(len(steps), 70)
        self.assertEqual(sum(len(q.get("spreads") or []) for q in self.card["bad_queries"]), 31)
        large_sort = next(q for q in self.card["bad_queries"] if q.get("id") == "large-sort")
        self.assertEqual(large_sort["signals"], [])
        self.assertIn("卡片沒有對應的訊號", large_sort["visible"])

    def test_timeout_usage(self):
        usage = {u["id"]: u for u in self.card["usage"]}
        for uid in ("wait-timeout-idle-connection", "max-statement-time"):
            u = usage[uid]
            self.assertEqual(u["evidence"], "code")
            if u.get("bounds"):
                self.assertTrue(u.get("limit"))
            tested = [h for a in u.get("also") or [] for h in a.get("tested_by") or []]
            self.assertTrue(any(h.startswith("exp-mariadb-timeouts#") for h in tested), uid)

    def test_timeout_counter(self):
        m = self.card["map"]
        self.assertIn("Max_statement_time_exceeded", m["counters"])
        parts = {p["id"]: p for p in m["parts"]}
        self.assertIn("Max_statement_time_exceeded", parts["sql"]["counters"])
        self.assertIn("max_statement_time", parts["sql"]["params"])
        self.assertIn("wait_timeout", parts["conn"]["params"])


if __name__ == "__main__":
    unittest.main()
