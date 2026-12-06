import copy
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import catalog as C  # noqa: E402
import check_trace as T  # noqa: E402

REFS = {"r1": {"kind": "code"}}
CARD = {
    "_path": "t.yaml", "id": "t",
    "signals": [{"id": "sig-a", "section": "misuse", "tier": 2}, {"id": "sig-b", "section": "misuse", "tier": 3},
                {"id": "sig-o", "section": "observe", "tier": 1}],
    "blind_spots": [{"id": "blind-opt", "what": "x", "category": "exporter", "options": "建議：…"},
                    {"id": "blind-plain", "what": "y", "category": "exporter"}, {"what": "沒有 id 的舊寫法"}],
    "mechanisms": [
        {"id": "purge", "name": "Purge", "resource": "undo", "text": "t", "evidence": "code", "refs": ["r1"]},
        {"id": "redo", "name": "Redo", "resource": "log", "text": "t", "evidence": "inferred",
         "not_studied": "還沒讀 checkpoint"}],
    "failure_modes": [
        {"id": "by-signal", "mechanism": "purge", "trigger": "a", "effect": "b", "evidence": "inferred",
         "detected_by": {"signals": ["sig-a"]}, "distinguishes": "partial", "sources": ["MDEV-1"]},
        {"id": "by-blind", "mechanism": "purge", "trigger": "a", "effect": "b", "evidence": "code", "refs": ["r1"],
         "detected_by": {"blind_spots": ["blind-opt"]}, "versions": {"max": "10.6.19"}},
        {"id": "by-plain-blind", "mechanism": "purge", "trigger": "a", "effect": "b", "evidence": "inferred",
         "detected_by": {"blind_spots": ["blind-plain"]}},
        {"id": "accepted", "mechanism": "purge", "trigger": "a", "effect": "b", "evidence": "inferred",
         "detected_by": {"accepted": "只影響已 EOL 的版本"}}],
}


def card(**change):
    c = copy.deepcopy(CARD)
    c.update(change)
    return c


def errors_of(c):
    return "\n".join(C.check_mechanisms(c, REFS))


class GatesTest(unittest.TestCase):
    def test_valid_card_and_card_without_p1(self):
        self.assertEqual(C.check_mechanisms(card(), REFS), [])
        self.assertEqual(C.check_mechanisms({"_path": "t.yaml", "signals": [], "blind_spots": [{"what": "x"}]}, REFS), [])

    def test_t1_dangling_ids(self):
        c = card()
        c["failure_modes"][0]["mechanism"] = "nope"
        c["failure_modes"][0]["detected_by"] = {"signals": ["sig-x"], "blind_spots": ["沒有 id 的舊寫法"]}
        c["failure_modes"][1]["refs"] = ["r-missing"]
        text = errors_of(c)
        for frag in ("mechanism 'nope'", "'sig-x' 不在這張卡", "不是這張卡 blind_spots 的 id", "refs 'r-missing' 不存在"):
            self.assertIn(frag, text)

    def test_t2_every_failure_mode_is_accounted_for(self):
        for d in (None, {}, {"signals": []}, {"accepted": "  "}):
            c = card()
            c["failure_modes"][0]["detected_by"] = d
            self.assertTrue("T2" in errors_of(c) or "accepted 要寫明" in errors_of(c), d)
        c = card()
        c["failure_modes"][0]["detected_by"] = {"signals": ["sig-a"], "rules": ["x"]}
        self.assertIn("不認得 'rules'", errors_of(c))

    def test_t3_mechanism_needs_failure_mode_or_not_studied(self):
        c = card()
        del c["mechanisms"][1]["not_studied"]
        self.assertIn("mechanisms[redo] 沒有任何 failure mode，也沒有 not_studied（T3）", errors_of(c))
        c = card()
        c["mechanisms"][0]["not_studied"] = "x"
        self.assertIn("拿掉 not_studied", errors_of(c))

    def test_shape(self):
        c = card()
        c["mechanisms"].append({"id": "Purge 2", "evidence": "doc"})
        c["failure_modes"].append(dict(c["failure_modes"][0], trigger="", distinguishes="maybe", sources="MDEV-1",
                                       versions={"max": 10}))
        c["failure_modes"][1]["refs"] = []          # code evidence without refs
        c["blind_spots"].append({"id": "blind-opt", "what": "dup"})
        text = errors_of(c)
        for frag in ("mechanisms[2] id 要是 kebab-case", "缺少 name", "evidence 只能是", "id 'by-signal' 重複",
                     "缺少 trigger", "distinguishes 只能是", "sources 要是字串清單", "versions.max",
                     "要有 refs（只有 evidence: inferred 可以沒有）", "id 'blind-opt' 重複"):
            self.assertIn(frag, text)

    def test_usage_mechanism_kind_and_theme(self):
        c = card(usage=[{"id": "u-mech", "mechanism": "purge"}, {"id": "u-mon", "kind": "monitoring"}, {"id": "u-plain"}])
        c["mechanisms"][0]["theme"] = "mvcc"
        c["mechanisms"][1]["theme"] = "other"
        self.assertEqual(C.check_mechanisms(c, REFS), [])
        c = card(usage=[{"id": "u1", "mechanism": "nope"}, {"id": "u2", "kind": "perf"},
                        {"id": "u3", "kind": "monitoring", "mechanism": "purge"}, {"id": "u4", "mechanism": ["purge"]}])
        c["mechanisms"][0]["theme"] = "locking"
        text = errors_of(c)
        for frag in ("usage[u1] mechanism 'nope' 不在這張卡的 mechanisms（T1）", "usage[u2] kind 只能是 monitoring",
                     "usage[u3] kind 和 mechanism 不能同時出現", "usage[u4] mechanism", "mechanisms[purge] theme 只能是"):
            self.assertIn(frag, text)
        # a card without mechanisms: usage.mechanism has nothing to point at; kind: monitoring is fine
        bare = {"_path": "t.yaml", "signals": [], "usage": [{"id": "a", "kind": "monitoring"}]}
        self.assertEqual(C.check_mechanisms(bare, REFS), [])
        bare["usage"].append({"id": "b", "mechanism": "purge"})
        self.assertIn("usage[b] mechanism 'purge'", errors_of(bare))

    def test_theme_titles(self):
        self.assertEqual(list(C.MECHANISM_THEMES), ["connections", "locks", "mvcc", "replication", "memory",
                                                    "log-storage", "execution", "monitoring", "other"])
        self.assertEqual(C.MECHANISM_THEMES["mvcc"], "交易與舊版本回收")
        self.assertEqual(list(C.USAGE_KINDS), ["monitoring"])

    def test_real_catalog(self):
        refs = C.load_refs()
        cards = C.load_components()
        for c in cards:
            self.assertEqual(C.check_mechanisms(c, refs), [], c["id"])
        mdb = next(c for c in cards if c["id"] == "mariadb")
        self.assertTrue(mdb["mechanisms"] and mdb["failure_modes"])
        # a claim taken from an issue only (sources, no refs) must stay inferred
        for f in mdb["failure_modes"]:
            if f.get("sources") and not f.get("refs"):
                self.assertEqual(f["evidence"], "inferred", f["id"])


class GapsTest(unittest.TestCase):
    def test_g1_g2(self):
        t = T.trace_card(card(), {}, {})
        self.assertEqual([g["signal"] for g in t["G1"]], ["sig-b"])      # sig-o is observe, sig-a is pointed at
        self.assertEqual([(g["failure_mode"], g["by"]) for g in t["G2"]],
                         [("by-plain-blind", "blind_spots"), ("accepted", "accepted")])
        self.assertEqual((t["mechanisms"], t["failure_modes"]), (2, 4))
        self.assertEqual((T.counts(t)["G1"], T.counts(t)["G2"]), (1, 2))

    def test_cards_without_p1_count_zero(self):
        t = T.trace_card({"id": "t", "signals": CARD["signals"]}, {}, {})
        self.assertFalse(t["p1"])
        self.assertEqual((t["G1"], t["G2"]), ([], []))

    def test_listed_and_ratcheted(self):
        self.assertIn("G1", T.RATCHET)
        self.assertIn("G2", T.RATCHET)
        text = T.render([dict(T.trace_card(card(), {}, {}), path="t.yaml")])
        self.assertIn("  G1 t#sig-b tier 3", text)
        self.assertIn("  G2 t: accepted（機制 purge，accepted）", text)


DIAGS = [
    {"id": "d-live", "kind": "builtin-live", "tool": "`SHOW ENGINE INNODB STATUS`", "answers": "a", "bridge": "runbook",
     "covers": ["by-signal"], "evidence": "code", "refs": ["r1"]},
    {"id": "d-hist", "kind": "builtin-history", "tool": "t", "answers": "a", "bridge": "sampler", "keeps": "k",
     "covers": ["blind-opt"], "evidence": "inferred"},
    {"id": "d-self", "kind": "self-diagnosis", "tool": "t", "answers": "a", "bridge": "triggered-capture",
     "evidence": "inferred", "limits": "l", "cost": "c", "needs": "n", "bridge_note": "b", "versions": {"min": "10.6"}},
    {"id": "d-ext", "kind": "external-tool", "tool": "t", "answers": "a", "bridge": "log", "evidence": "inferred"},
    {"id": "d-col", "kind": "builtin-live", "tool": "t", "answers": "a", "bridge": "collector", "evidence": "inferred"},
    {"id": "d-cq", "kind": "builtin-live", "tool": "t", "answers": "a", "bridge": "custom-query", "evidence": "inferred"},
]
EXP = {"r1": {"kind": "code"}, "lab-x": {"kind": "experiment", "hypotheses": [
    {"id": "h-ok", "result": "pass", "versions": ["MariaDB 11.4.13"]},
    {"id": "h-bad", "result": "fail", "versions": ["MariaDB 11.4.13"]}]}}


class DiagnosticsTest(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(list(C.DIAG_KINDS), ["builtin-live", "builtin-history", "self-diagnosis", "external-tool"])
        self.assertEqual(list(C.DIAG_KINDS.values()), ["當下的狀態", "資料庫自己留的紀錄", "自動收集或自己下結論", "外部工具"])
        self.assertEqual(list(C.DIAG_BRIDGES), ["collector", "custom-query", "sampler", "log", "runbook", "triggered-capture"])
        self.assertEqual(list(C.DIAG_BRIDGES.values()), ["exporter 已經在收", "可用自訂查詢轉成 metric", "要靠取樣器存成歷史",
                                                         "走 log", "告警後人工查", "門檻或告警觸發的自動收集"])

    def test_valid(self):
        self.assertEqual(C.check_mechanisms(card(diagnostics=copy.deepcopy(DIAGS)), REFS), [])
        # covers can point at a blind spot on a card without failure modes
        bare = {"_path": "t.yaml", "signals": [], "blind_spots": [{"id": "b1", "what": "x"}],
                "diagnostics": [dict(DIAGS[3], covers=["b1"])]}
        self.assertEqual(C.check_mechanisms(bare, REFS), [])

    def test_shape(self):
        bad = [{"id": "Bad Id", "kind": "live", "bridge": "exporter", "evidence": "doc", "cover": ["x"]},
               dict(DIAGS[0], tool="  ", answers=None, cost="", keeps=3),
               dict(DIAGS[1]),                                       # duplicate id d-hist after the next line
               dict(DIAGS[1], refs=[]),
               dict(DIAGS[2], id="d-v", versions={"min": 10.6}),
               dict(DIAGS[3], id="d-c", covers="by-signal"),
               dict(DIAGS[0], id="d-code", refs=[])]               # code without refs
        text = "\n".join(C.check_mechanisms(card(diagnostics=bad), REFS))
        for frag in ("diagnostics[0] id 要是 kebab-case", "kind 只能是 builtin-live", "bridge 只能是 collector",
                     "缺少 tool", "缺少 answers", "evidence 只能是", "不認得 'cover'", "cost 要是非空字串",
                     "keeps 要是非空字串", "id 'd-hist' 重複", "versions.min", "diagnostics[d-c] covers 要是非空的 id 清單",
                     "diagnostics[d-code] 要有 refs（只有 evidence: inferred 可以沒有）"):
            self.assertIn(frag, text)
        self.assertIn("diagnostics 要是清單", errors_of(card(diagnostics={"id": "x"})))

    def test_covers_t1(self):
        c = card(diagnostics=[dict(DIAGS[0], covers=["by-signal", "blind-opt", "nope"])])
        text = errors_of(c)
        self.assertIn("diagnostics[d-live] covers 的 'nope' 不是這張卡 failure_modes 或 blind_spots 的 id（T1）", text)
        self.assertNotIn("'by-signal' 不是", text)
        self.assertNotIn("'blind-opt' 不是", text)
        c["diagnostics"][0]["refs"] = ["r-missing"]
        self.assertIn("refs 'r-missing' 不存在", errors_of(c))

    def test_tested_uses_existing_gates(self):
        ok = dict(DIAGS[0], evidence="tested", refs=["r1", "lab-x"], tested_by=["lab-x#h-ok"])
        c = card(diagnostics=[ok], versions_checked=["MariaDB 11.4.13"])
        self.assertEqual(C.check_tested_by(c, EXP), [])
        self.assertEqual(C.check_mechanisms(c, EXP), [])
        for bad, frag in ((dict(ok, tested_by=["lab-x#h-bad"]), "不是 pass（E1"),
                          (dict(ok, refs=["r1"]), "要同時列在 refs（E1）"),
                          (dict(ok, evidence="code"), "evidence 不是 tested")):
            text = "\n".join(C.check_tested_by(card(diagnostics=[bad]), EXP))
            self.assertIn("diagnostics[d-live]", text)
            self.assertIn(frag, text)
        # E1 in validate.py: tested without an experiment ref
        import validate as V
        errs = V.check_tested_refs([card(diagnostics=[dict(DIAGS[0], evidence="tested")])], {}, EXP)
        self.assertTrue(any("diagnostics[d-live]" in e and "kind: experiment" in e for e in errs), errs)

    def test_needs_diagnosis_is_shared(self):
        modes = {f["id"]: f for f in CARD["failure_modes"]}
        self.assertEqual(C.diagnosis_reasons(modes["by-signal"]), ["not_distinguished"])
        self.assertEqual(C.diagnosis_reasons(modes["by-blind"]), ["blind"])
        self.assertEqual(C.diagnosis_reasons(modes["accepted"]), ["accepted_only"])
        self.assertEqual(C.diagnosis_reasons({"detected_by": {"signals": ["s"]}, "distinguishes": True}), [])
        self.assertEqual(C.diagnosis_reasons({"detected_by": {"signals": ["s"], "accepted": "x"}}), [])
        self.assertEqual(C.diagnosis_reasons({"detected_by": {"blind_spots": ["b"]}, "distinguishes": False}),
                         ["not_distinguished", "blind"])


class G8Test(unittest.TestCase):
    def test_without_diagnostics_counts_every_mode_that_needs_diagnosis(self):
        t = T.trace_card(card(), {}, {})
        self.assertEqual([g["failure_mode"] for g in t["G8"]], ["by-signal", "by-blind", "by-plain-blind", "accepted"])
        self.assertEqual(T.counts(t)["G8"], 4)

    def test_covered_by_mode_id_or_blind_spot_id(self):
        # d-live covers by-signal (its own id); d-hist covers blind-opt, a blind spot of by-blind
        t = T.trace_card(card(diagnostics=copy.deepcopy(DIAGS)), {}, {})
        self.assertEqual([g["failure_mode"] for g in t["G8"]], ["by-plain-blind", "accepted"])
        # a mode that needs no diagnosis never counts, even uncovered
        c = card()
        c["failure_modes"][0]["distinguishes"] = True
        self.assertNotIn("by-signal", [g["failure_mode"] for g in T.trace_card(c, {}, {})["G8"]])

    def test_only_cards_with_failure_modes(self):
        t = T.trace_card({"id": "t", "signals": [], "diagnostics": copy.deepcopy(DIAGS[3:4])}, {}, {})
        self.assertEqual(t["G8"], [])

    def test_listed_and_ratcheted(self):
        self.assertIn("G8", T.RATCHET)
        self.assertIn("G8", T.COLS)
        self.assertEqual(T.GAP_LABEL["G8"], "要靠診斷的失效模式沒有診斷方法")
        text = T.render([dict(T.trace_card(card(), {}, {}), path="t.yaml")])
        self.assertIn("  G8 t: accepted（機制 purge）", text)
        self.assertIn("| G7 | G8 |", text)

    def test_real_catalog_totals(self):
        by = {t["card"]: T.counts(t)["G8"] for t in T.trace()}
        cards = {c["id"]: c for c in C.load_components()}
        for cid, n in by.items():
            if not cards[cid].get("diagnostics"):
                need = sum(1 for f in cards[cid].get("failure_modes") or [] if C.diagnosis_reasons(f))
                self.assertEqual(n, need, cid)


class ConsequenceFieldsTest(unittest.TestCase):
    """usage[].if_not / prevents / related / side and failure_modes[].side."""

    def test_constants(self):
        self.assertEqual(list(C.SIDES), ["db", "sql", "ops"])

    def test_valid(self):
        c = card(usage=[{"id": "u1", "mechanism": "purge", "if_not": "history list 變長", "prevents": ["by-signal"],
                         "related": ["by-blind", "accepted"], "side": "sql"},
                        {"id": "u2", "side": "ops"}, {"id": "u3", "kind": "monitoring", "if_not": "沒有 series"}])
        c["failure_modes"][0]["side"] = "sql"
        c["failure_modes"][1]["side"] = "db"
        self.assertEqual(C.check_mechanisms(c, REFS), [])

    def test_if_not_empty(self):
        for v in ("", "  ", None, ["x"]):
            self.assertIn("usage[u1] if_not 要是非空字串", errors_of(card(usage=[{"id": "u1", "if_not": v}])), v)

    def test_prevents_t1_and_shape(self):
        text = errors_of(card(usage=[{"id": "u1", "prevents": ["by-signal", "nope"]}]))
        self.assertIn("usage[u1] prevents 的 'nope' 不是這張卡 failure_modes 的 id（T1）", text)
        self.assertNotIn("'by-signal' 不是", text)
        for v in ([], "by-signal", [1]):
            self.assertIn("usage[u1] prevents 要是非空的 id 清單", errors_of(card(usage=[{"id": "u1", "prevents": v}])), v)
        self.assertIn("usage[u1] prevents 的 'by-signal' 重複",
                      errors_of(card(usage=[{"id": "u1", "prevents": ["by-signal", "by-signal"]}])))
        # a card without failure modes has nothing to point at
        bare = {"_path": "t.yaml", "signals": [], "usage": [{"id": "a", "prevents": ["x"]}]}
        self.assertIn("usage[a] prevents 的 'x' 不是這張卡 failure_modes 的 id（T1）", errors_of(bare))

    def test_related_t1_and_overlap(self):
        self.assertIn("usage[u1] related 的 'nope' 不是這張卡 failure_modes 的 id（T1）",
                      errors_of(card(usage=[{"id": "u1", "related": ["nope"]}])))
        text = errors_of(card(usage=[{"id": "u1", "prevents": ["by-signal", "by-blind"], "related": ["by-blind"]}]))
        self.assertIn("usage[u1] prevents 和 related 不能有相同的 id：by-blind", text)

    def test_usage_side(self):
        self.assertIn("usage[u1] side 只能是 db、sql、ops", errors_of(card(usage=[{"id": "u1", "side": "app"}])))
        self.assertIn("usage[u1] side 只能是 db、sql、ops", errors_of(card(usage=[{"id": "u1", "side": "unclear"}])))
        self.assertIn("usage[u1] kind: monitoring 的用法不標 side",
                      errors_of(card(usage=[{"id": "u1", "kind": "monitoring", "side": "db"}])))

    def test_failure_mode_side(self):
        c = card()
        c["failure_modes"][0]["side"] = "monitoring"
        self.assertIn("failure_modes[by-signal] side 只能是 db、sql、ops", errors_of(c))


class G9G10Test(unittest.TestCase):
    def test_g9_every_card(self):
        usage = [{"id": "plain"}, {"id": "with-if-not", "if_not": "x"}, {"id": "with-prevents", "prevents": ["by-signal"]},
                 {"id": "related-only", "related": ["by-blind"]}]
        t = T.trace_card(card(usage=copy.deepcopy(usage)), {}, {})
        self.assertEqual([g["usage"] for g in t["G9"]], ["plain", "related-only"])
        bare = T.trace_card({"id": "t", "signals": [], "usage": [{"id": "a"}, {"id": "b", "if_not": "x"}]}, {}, {})
        self.assertEqual(([g["usage"] for g in bare["G9"]], bare["G10"]), (["a"], []))
        self.assertEqual(T.counts(bare)["G9"], 1)

    def test_g10_and_side_totals(self):
        c = card(usage=[{"id": "u1", "prevents": ["by-signal"]}, {"id": "u2", "related": ["by-blind"]}])
        c["failure_modes"][1]["side"] = "db"
        c["failure_modes"][2]["side"] = "sql"
        t = T.trace_card(c, {}, {})
        self.assertEqual([(g["failure_mode"], g["side"]) for g in t["G10"]],
                         [("by-blind", "db"), ("by-plain-blind", "sql"), ("accepted", None)])
        self.assertEqual(T.counts(t)["G10"], 3)
        self.assertEqual(T.side_totals([t]), "db 1、sql 1、ops 0、未標 1")
        text = T.render([dict(t, path="t.yaml")])
        self.assertIn("  G10 t: by-blind（機制 purge，side db）", text)
        self.assertIn("  G10 t: accepted（機制 purge，side 未標）", text)
        self.assertIn("  G10 依 side：db 1、sql 1、ops 0、未標 1", text)
        self.assertIn("G10 依 side：db 1、sql 1、ops 0、未標 1。", text)
        self.assertIn("  G9 t#u2", text)
        self.assertIn("| G8 | G9 | G10 |", text)
        self.assertIn("G10", T.P1_NOTE)

    def test_bounds_and_reduces_count(self):
        c = card(usage=[{"id": "bounds-only", "bounds": ["by-signal"], "limit": "x"},
                        {"id": "reduces-only", "reduces": ["by-blind"]},
                        {"id": "related-only", "related": ["by-plain-blind"]}])
        t = T.trace_card(c, {}, {})
        self.assertEqual([g["usage"] for g in t["G9"]], ["related-only"])
        self.assertEqual([g["failure_mode"] for g in t["G10"]], ["by-plain-blind", "accepted"])

    def test_ratchet(self):
        for g in ("G9", "G10"):
            self.assertIn(g, T.RATCHET)
            self.assertIn(g, T.COLS)
        t = T.trace_card(card(usage=[{"id": "u1"}]), {}, {})          # G9 1, G10 4
        base = T.baseline_of([t])
        self.assertEqual(T.ratchet([t], base), [])
        base["cards"]["t"]["G9"], base["cards"]["t"]["G10"] = 0, 5     # G9 went up, G10 went down
        self.assertEqual(T.ratchet([t], base), ["t G9: 0 → 1"])
        del base["cards"]["t"]["G10"]                                  # a baseline without the key counts from 0
        self.assertIn("t G10: 0 → 4", T.ratchet([t], base))


if __name__ == "__main__":
    unittest.main()
