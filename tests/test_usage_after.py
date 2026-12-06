"""usage[].after (調完看什麼), usage[].queries, bad_queries[].failure_modes, gap G11, the pages that show them,
and the MariaDB card that uses them."""
import copy
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_pages as B  # noqa: E402
import catalog as C  # noqa: E402
import check_trace as T  # noqa: E402
import component_map as CM  # noqa: E402
from test_card_map_fields import BASE, REFS, all_errors  # noqa: E402

SETTING = {"kind": "setting", "metrics": ["m_value"], "text": "設定值看得到", "evidence": "tested", "refs": ["x1"],
           "tested_by": ["x1#h1"]}
TRIPS = {"kind": "trips", "signal": "s-b", "counters": ["Cnt_a"], "metrics": ["m_cnt"], "text": "觸發時會動",
         "evidence": "code", "refs": ["r1"]}
TRIPS_NONE = {"kind": "trips", "none": True, "counters": ["Hidden_cnt"], "text": "沒有訊號在看", "evidence": "code",
              "refs": ["r2"]}
EFFECT = {"kind": "effect", "signal": "s-a", "text": "訊號變安靜", "evidence": "inferred", "missing": "沒有實驗"}
QUERY = {"query": "q-1", "effect": "有作用", "text": "語句被切掉", "evidence": "code", "refs": ["r1"]}


def card(after=None, queries=None, modes=None, cid="t"):
    c = copy.deepcopy(BASE)
    c["id"] = cid
    u = c["usage"][0]
    if after is not None:
        u["after"] = copy.deepcopy(after)
    if queries is not None:
        u["queries"] = copy.deepcopy(queries)
    if modes is not None:
        c["bad_queries"][0]["failure_modes"] = copy.deepcopy(modes)
    return c


def errs(c):
    return "\n".join(all_errors(c))


class AfterChecks(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(all_errors(card(after=[SETTING, TRIPS, TRIPS_NONE, EFFECT])), [])
        self.assertEqual(all_errors(card(after=[{"kind": "setting", "none": True, "text": "t", "evidence": "code",
                                                 "refs": ["r1"]}])), [])
        self.assertEqual(all_errors(card()), [])   # no after: nothing to check

    def test_shape_and_kind(self):
        self.assertIn("after 要是非空清單", errs(card(after=[])))
        self.assertIn("kind 只能是", errs(card(after=[dict(SETTING, kind="other")])))
        self.assertIn("不認得 'from'", errs(card(after=[dict(SETTING, **{"from": "x"})])))
        self.assertIn("順序要是", errs(card(after=[TRIPS, SETTING])))
        self.assertIn("順序要是", errs(card(after=[EFFECT, TRIPS])))
        self.assertIn("none 只能是 true", errs(card(after=[dict(TRIPS_NONE, none=False)])))

    def test_trips(self):
        both = dict(TRIPS, none=True)
        neither = {k: v for k, v in TRIPS.items() if k != "signal"}
        self.assertIn("trips 要恰好有 signal 或 none", errs(card(after=[both])))
        self.assertIn("trips 要恰好有 signal 或 none", errs(card(after=[neither])))
        self.assertIn("signal 's-x' 不在這張卡", errs(card(after=[dict(TRIPS, signal="s-x")])))
        c = card(after=[TRIPS])
        del c["usage"][0]["bounds"], c["usage"][0]["limit"]
        self.assertIn("trips 只用在有 bounds 的用法", errs(c))
        self.assertIn("counters 要是非空的字串清單", errs(card(after=[dict(TRIPS, counters=[])])))
        # counters need no map.counters line
        self.assertEqual(all_errors(card(after=[dict(TRIPS, counters=["Not_defined"])])), [])

    def test_effect_and_setting(self):
        self.assertIn("effect 要有 signal", errs(card(after=[{k: v for k, v in EFFECT.items() if k != "signal"}])))
        self.assertIn("effect 不能有 none", errs(card(after=[dict(EFFECT, none=True)])))
        self.assertIn("setting 不能有 signal", errs(card(after=[dict(SETTING, signal="s-a")])))
        self.assertIn("setting 要恰好有 metrics 或 none", errs(card(after=[dict(SETTING, none=True)])))
        self.assertIn("setting 要恰好有 metrics 或 none", errs(card(after=[{k: v for k, v in SETTING.items()
                                                                         if k != "metrics"}])))
        self.assertIn("metrics 要是非空的字串清單", errs(card(after=[dict(SETTING, metrics=[])])))

    def test_also_rules(self):
        self.assertIn("缺少 text", errs(card(after=[dict(SETTING, text="")])))
        self.assertIn("tested 要有 tested_by", errs(card(after=[{k: v for k, v in SETTING.items() if k != "tested_by"}])))
        self.assertIn("inferred 要有 missing", errs(card(after=[{k: v for k, v in EFFECT.items() if k != "missing"}])))
        self.assertIn("要有 refs", errs(card(after=[dict(TRIPS, refs=[])])))
        self.assertIn("refs 'nope' 不存在", errs(card(after=[dict(TRIPS, refs=["nope"])])))
        self.assertIn("要同時列在 refs（E1）", errs(card(after=[dict(SETTING, refs=["r1"])])))


class QueriesChecks(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(all_errors(card(queries=[QUERY, dict(QUERY, query="q-2")])), [])

    def test_errors(self):
        self.assertIn("queries 要是非空清單", errs(card(queries=[])))
        self.assertIn("query 'q-9' 不是這張卡 bad_queries 的 id", errs(card(queries=[dict(QUERY, query="q-9")])))
        self.assertIn("query 'q-1' 重複", errs(card(queries=[QUERY, QUERY])))
        self.assertIn("缺少 effect", errs(card(queries=[dict(QUERY, effect="")])))
        self.assertIn("缺少 text", errs(card(queries=[dict(QUERY, text="")])))
        self.assertIn("不認得 'mode'", errs(card(queries=[dict(QUERY, mode="x")])))
        self.assertIn("tested 要有 tested_by", errs(card(queries=[dict(QUERY, evidence="tested", refs=["x1"])])))


class FailureModesChecks(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(all_errors(card(modes=[{"id": "f-wait", "why": "成因"}, {"id": "f-full", "why": "一方"}])), [])

    def test_errors(self):
        self.assertIn("failure_modes 要是非空清單", errs(card(modes=[])))
        self.assertIn("id 'f-x' 不是這張卡 failure_modes 的 id", errs(card(modes=[{"id": "f-x", "why": "w"}])))
        self.assertIn("id 'f-wait' 重複", errs(card(modes=[{"id": "f-wait", "why": "w"}, {"id": "f-wait", "why": "w"}])))
        self.assertIn("缺少 why", errs(card(modes=[{"id": "f-wait"}])))
        self.assertIn("不認得 'mode'", errs(card(modes=[{"id": "f-wait", "why": "w", "mode": "x"}])))
        c = card()
        c["bad_queries"][2]["failure_modes"] = [{"id": "f-wait", "why": "w"}]   # the query without an id
        self.assertIn("failure_modes 只用在有 id 的查詢", errs(c))


class G11Test(unittest.TestCase):
    def g11(self, c):
        return T.trace_card(c, {}, {})["G11"]

    def test_three_cases(self):
        self.assertEqual(self.g11(card()), [{"usage": "u-1", "counters": []}])                 # bounds, no after
        self.assertEqual(self.g11(card(after=[SETTING, TRIPS_NONE])),
                         [{"usage": "u-1", "counters": ["Hidden_cnt"]}])                         # only trips none
        self.assertEqual(self.g11(card(after=[TRIPS, TRIPS_NONE])), [])                         # trips with a signal
        c = card()
        del c["usage"][0]["bounds"], c["usage"][0]["limit"]
        self.assertEqual(self.g11(c), [])                                                        # no bounds
        self.assertEqual(T.trace_card({"id": "x", "signals": [], "usage": [{"id": "a", "bounds": ["f"]}]}, {}, {})["G11"],
                         [{"usage": "a", "counters": []}])                                       # every card counts

    def test_g1_counts_trips_of_bounded_usage(self):
        def g1(c):
            for sg in c["signals"]:
                sg["section"] = "misuse"
            return sorted(g["signal"] for g in T.trace_card(c, {}, {})["G1"])
        self.assertEqual(g1(card()), ["s-b", "s-out"])                                   # only detected_by
        self.assertEqual(g1(card(after=[SETTING, TRIPS])), ["s-out"])                     # trips of a bounded item
        self.assertEqual(g1(card(after=[SETTING, TRIPS, EFFECT])), ["s-out"])             # effect does not count
        c = card(after=[SETTING, TRIPS])
        del c["usage"][0]["bounds"], c["usage"][0]["limit"]
        self.assertEqual(g1(c), ["s-b", "s-out"])                                        # no bounds: not counted

    def test_report_and_ratchet(self):
        t = T.trace_card(card(after=[SETTING, TRIPS_NONE]), {}, {})
        self.assertEqual(T.counts(t)["G11"], 1)
        text = T.render([dict(t, path="t.yaml")])
        self.assertIn("  G11 t#u-1（Hidden_cnt）", text)
        self.assertIn("| G9 | G10 | G11 |", text)
        self.assertIn("G11 " + T.GAP_LABEL["G11"], text)
        self.assertIn("G11", T.RATCHET)
        self.assertIn("G11", T.COLS)
        self.assertIn("G11", T.GAPS)
        base = T.baseline_of([t])
        self.assertEqual(base["cards"]["t"]["G11"], 1)
        base["cards"]["t"]["G11"] = 0
        self.assertEqual(T.ratchet([t], base), ["t G11: 0 → 1"])


class Pages(unittest.TestCase):
    """Without map, on a database id the usage page knows (links go to the usage page)."""
    def page_card(self, **kw):
        c = card(cid="mysql", **kw)
        del c["map"]
        for q in c["bad_queries"]:
            for st in q.get("steps") or []:
                st.pop("counters", None)
        return c

    def test_tune_cell(self):
        c = self.page_card(after=[SETTING, TRIPS, TRIPS_NONE, dict(TRIPS_NONE, counters=["Hidden_cnt"]), EFFECT])
        u = c["usage"][0]
        cell = B.trips_cell(c, u)
        # a signal and none entries: only the signal (none entries print in the detail block)
        self.assertEqual(cell, "<br>上限被觸發時：[`s-b`](../components/mysql.md#s-b)")
        self.assertEqual(B.trips_cell(c, dict(u, after=[SETTING, EFFECT])), "")
        bare = {k: v for k, v in TRIPS_NONE.items() if k != "counters"}
        # only none entries: 沒有訊號 once, with the counters of all of them
        self.assertEqual(B.trips_cell(c, dict(u, after=[TRIPS_NONE, bare])), "<br>上限被觸發時：沒有訊號（`Hidden_cnt`）")
        self.assertEqual(B.trips_cell(c, dict(u, after=[bare, TRIPS, dict(TRIPS_NONE, counters=["Other_cnt", "Hidden_cnt"]),
                                                        TRIPS_NONE])),
                         "<br>上限被觸發時：[`s-b`](../components/mysql.md#s-b)")
        self.assertEqual(B.trips_cell(c, dict(u, after=[bare, dict(bare, text="另一筆")])), "<br>上限被觸發時：沒有訊號")
        # only signals
        self.assertEqual(B.trips_cell(c, dict(u, after=[TRIPS, dict(TRIPS, text="另一筆")])),
                         "<br>上限被觸發時：[`s-b`](../components/mysql.md#s-b)")
        u["mechanism"] = "m-lock"
        table = "\n".join(B.tune_tables(c, [u], c["failure_modes"]))
        self.assertIn("[`s-a`](../components/mysql.md#s-a)<br>上限被觸發時：", table)
        self.assertIn(B.TUNE_NOTE_AFTER, table)
        self.assertNotIn(B.TUNE_NOTE_AFTER, "\n".join(B.tune_tables(self.page_card(), [self.page_card()["usage"][0]],
                                                                    c["failure_modes"])))

    def test_detail_block(self):
        c = self.page_card(after=[SETTING, TRIPS, TRIPS_NONE, EFFECT], queries=[QUERY])
        text = "\n".join(B.usage_details(c, c["usage"]))
        lines = text.splitlines()
        i = lines.index("- **調完看什麼：**")
        self.assertEqual(lines[i + 1:i + 9], [
            "    - *設定有沒有生效*",
            "        - `m_value`：設定值看得到 " + B.ev("tested") + "[^x1]",
            "    - *上限有沒有在被觸發*",
            "        - [`s-b`](../components/mysql.md#s-b)：觸發時會動 " + B.ev("code") + "[^r1]",
            "        - 沒有訊號（`Hidden_cnt`）：沒有訊號在看 " + B.ev("code") + "[^r2]",
            "    - *既有的訊號會怎麼變*",
            "        - [`s-a`](../components/mysql.md#s-a)：訊號變安靜 缺：沒有實驗 " + B.ev("inferred"),
            ""])
        self.assertIn("**對各種查詢**", text)
        self.assertIn("| [一](#query-q-1) | 有作用 | 語句被切掉 " + B.ev("code") + "[^r1] |", text)
        # order: 調完看什麼, 對各種查詢, 另外, 版本
        pos = [text.index(k) for k in ("**調完看什麼：**", "**對各種查詢**", "**另外：**", "**版本：**")]
        self.assertEqual(pos, sorted(pos))
        # without after / queries the block is as before
        plain = self.page_card()
        self.assertNotIn("調完看什麼", "\n".join(B.usage_details(plain, plain["usage"])))

    def test_query_limits_three_cases(self):
        c = self.page_card(queries=[QUERY], modes=[{"id": "f-wait", "why": "成因的一方"},
                                                   {"id": "f-third", "why": "成因"}])
        md = "\n".join(CM.query_limits_md(c, c["bad_queries"][0], "usage/mysql.md"))
        self.assertIn("**限住它的做法**", md)
        self.assertIn("| [`u-1`](#u-u-1) | 有作用 | 語句被切掉 ", md)
        self.assertIn(CM.LIMITS_MODES_NOTE, md)
        self.assertIn("- [`f-wait`](mysql.md#f-f-wait)：成因的一方\n    - 限縮：[`u-1`](#u-u-1)", md)
        self.assertIn("- [`f-third`](mysql.md#f-f-third)：成因\n    - " + CM.LIMITS_MODE_NONE, md)
        # only the failure modes
        only = self.page_card(modes=[{"id": "f-full", "why": "w"}])
        md = "\n".join(CM.query_limits_md(only, only["bad_queries"][0], "usage/mysql.md"))
        self.assertNotIn("| 做法 | 作用 | 說明 |", md)
        self.assertIn("    - 降低機會：[`u-1`](#u-u-1)", md)
        # a query neither names
        md = "\n".join(CM.query_limits_md(c, c["bad_queries"][1], "usage/mysql.md"))
        self.assertIn(CM.LIMITS_NONE, md)
        # a card with neither field prints nothing
        self.assertEqual(CM.query_limits_md(self.page_card(), c["bad_queries"][0], "usage/mysql.md"), [])

    def test_usage_page_and_queries_page(self):
        c = self.page_card(queries=[QUERY])
        page = B.usage_page(c)
        self.assertIn("**限住它的做法**", page.split("{#query-q-1}")[1].split("{#query-q-2}")[0])
        self.assertIn(CM.LIMITS_NONE, page.split("{#query-q-2}")[1])
        self.assertNotIn("限住它的做法", B.usage_page(self.page_card()))
        m = card(queries=[QUERY])
        self.assertIn("**限住它的做法**", CM.render_queries(m, CM.queries_page(m)))


class MariaDBCard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.card = next(c for c in C.load_components() if c["id"] == "mariadb")

    def test_bounds_have_trips(self):
        bounded = [u for u in self.card["usage"] if u.get("bounds")]
        self.assertEqual(len(bounded), 7)
        for u in bounded:
            self.assertTrue(any(a["kind"] == "trips" for a in u.get("after") or []), u["id"])

    def test_max_statement_time_queries(self):
        u = next(u for u in self.card["usage"] if u["id"] == "max-statement-time")
        qids = [q["id"] for q in self.card["bad_queries"]]
        self.assertEqual(len(qids), 9)
        self.assertEqual(sorted(x["query"] for x in u["queries"]), sorted(qids))
        self.assertFalse(any(a["text"].startswith("`" + q + "`（") for a in u["also"] for q in qids))

    def test_every_query_has_limits_on_the_page(self):
        md = CM.render_queries(self.card, CM.queries_page(self.card))
        for q in self.card["bad_queries"]:
            section = md.split(f"{{#query-{q['id']}}}")[1].split("\n### ")[0]
            self.assertIn("**限住它的做法**", section, q["id"])
            self.assertNotIn(CM.LIMITS_NONE, section, q["id"])

    def test_statement_timeouts(self):
        sig = {s["id"]: s for s in self.card["signals"]}["statement-timeouts"]
        self.assertEqual(sig["rules"], ["rules/targets/mariadb.yml#MariaDBStatementTimeouts"])
        self.assertEqual(sig["metrics"], ["mysql_global_status_max_statement_time_exceeded"])
        self.assertEqual(len(sig["tested_by"]), 7)
        u = next(u for u in self.card["usage"] if u["id"] == "max-statement-time")
        trips = [a for a in u["after"] if a["kind"] == "trips"]
        self.assertEqual([a.get("signal") for a in trips], ["statement-timeouts", "statement-errors"])
        self.assertFalse(any(a.get("none") for a in trips))
        parts = {p["id"]: p for p in self.card["map"]["parts"]}
        self.assertIn("statement-timeouts", parts["sql"]["signals"])
        self.assertNotIn("statement-timeouts", {x for q in self.card["bad_queries"] for x in q.get("signals") or []})

    def test_aborted_clients(self):
        sig = {s["id"]: s for s in self.card["signals"]}["aborted-clients"]
        self.assertEqual(sig["rules"], ["rules/targets/mariadb.yml#MariaDBAbortedClients"])
        self.assertEqual(sig["metrics"], ["mysql_global_status_aborted_clients"])
        self.assertEqual(sig["section"], "misuse")
        self.assertEqual(len(sig["tested_by"]), 15)
        usages = {u["id"]: u for u in self.card["usage"]}
        for uid in ("idle-transaction-timeout", "wait-timeout-idle-connection"):
            trips = [a for a in usages[uid]["after"] if a["kind"] == "trips"]
            self.assertEqual([a for a in trips if a.get("signal") == "aborted-clients"][0]["counters"], ["Aborted_clients"], uid)
            self.assertFalse(any(a.get("none") and a.get("counters") == ["Aborted_clients"] for a in trips), uid)
        # the error log entry of wait_timeout stays none; the table cell lists only the signal
        self.assertEqual(B.trips_cell(self.card, usages["wait-timeout-idle-connection"]),
                         "<br>上限被觸發時：[`aborted-clients`](../components/mariadb.md#aborted-clients)")
        parts = {p["id"]: p for p in self.card["map"]["parts"]}
        self.assertIn("aborted-clients", parts["conn"]["signals"])
        step = next(st for q in self.card["bad_queries"] if q.get("id") == "large-result-set"
                    for st in q["steps"] if st.get("counters") == ["Aborted_clients"])
        self.assertEqual(step["signals"], ["aborted-clients"])

    def test_g11(self):
        t = next(t for t in T.trace() if t["card"] == "mariadb")
        self.assertEqual(t["G11"], [])


if __name__ == "__main__":
    unittest.main()
