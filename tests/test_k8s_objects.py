"""Kubernetes rule objects (docs/tools/rule-review.md#k8s-objects): every tool that reads a user's rule files goes
through tools/rulefile.py; the same rules wrapped in PrometheusRule / VMRule / List / multi-document YAML / ConfigMap
give the same inventory as the plain file (except where the rules came from), files with no group and skipped
objects are never silent, and --write-fitted keeps the object around the rules."""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import check_metric_sources as MS  # noqa: E402
import fit_contracts as FC  # noqa: E402
import inventory as I  # noqa: E402
import proposal_check as PC  # noqa: E402
import rulefile as RF  # noqa: E402
import rules_to_snapshot as RS  # noqa: E402
import validate as VAL  # noqa: E402

FX = os.path.join(ROOT, "tests", "fixtures", "k8s")
WRAPPED = {  # file -> (kind of the rule documents, ruler the inventory should infer from the kind)
    "prometheusrule.yaml": ("PrometheusRule", "prometheus"),
    "vmrule.yaml": ("VMRule", "vmalert"),
    "list.yaml": ("PrometheusRule", "prometheus"),
    "helm.yaml": ("PrometheusRule", "prometheus"),
    "configmap.yaml": ("ConfigMap", None),
}


def fx(name):
    return os.path.join(FX, name)


def inventory(files, answers=None):
    tmp = tempfile.mkdtemp()
    out = os.path.join(tmp, "inv.yaml")
    argv = ["--rules", *[fx(f) for f in files], "--out", out, "--md", os.path.join(tmp, "inv.md")]
    if answers:
        ap = os.path.join(tmp, "answers.yaml")
        with open(ap, "w", encoding="utf-8") as f:
            yaml.safe_dump(answers, f)
        argv += ["--answers", ap]
    err = io.StringIO()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
        I.main(argv)
    with open(out, encoding="utf-8") as f:
        inv = yaml.safe_load(f)
    with open(os.path.join(tmp, "inv.md"), encoding="utf-8") as f:
        md = f.read()
    shutil.rmtree(tmp)
    return inv, md, err.getvalue()


def fresh_warnings():
    RF._WARNED.clear()


class ReadShapesTest(unittest.TestCase):
    def test_every_shape_gives_the_same_groups(self):
        plain = RF.read(fx("plain.yml"))
        self.assertEqual(plain["docs"][0]["source"]["kind"], None)
        for name, (kind, _) in WRAPPED.items():
            res = RF.read(fx(name))
            with self.subTest(name):
                self.assertEqual([d["groups"] for d in res["docs"]], [d["groups"] for d in plain["docs"]])
                self.assertEqual(res["docs"][0]["source"]["kind"], kind)

    def test_source_carries_object_metadata(self):
        s = RF.read(fx("prometheusrule.yaml"))["docs"][0]["source"]
        self.assertEqual((s["namespace"], s["name"], s["labels"]), ("monitoring", "demo", {"release": "kps", "role": "alert-rules"}))
        self.assertEqual(RF.object_text(RF.object_of(s)), "monitoring/demo（PrometheusRule）")
        cm = RF.read(fx("configmap.yaml"))["docs"][0]["source"]
        self.assertEqual(cm["key"], "monitoring-demo.yaml")
        self.assertEqual(RF.read(fx("helm.yaml"))["docs"][0]["source"]["doc"], 3)  # the empty document still counts

    def test_typed_list_items_without_kind(self):
        tmp = tempfile.mkdtemp()
        p = os.path.join(tmp, "typed.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"apiVersion": "operator.victoriametrics.com/v1beta1", "kind": "VMRuleList",
                       "items": [{"metadata": {"name": "a", "namespace": "vm"},
                                  "spec": {"groups": [{"name": "g", "rules": [{"alert": "A", "expr": "up == 0"}]}]}}]}, f)
        res = RF.read(p)
        shutil.rmtree(tmp)
        self.assertEqual(res["docs"][0]["source"]["kind"], "VMRule")
        self.assertEqual(RF.n_groups(res), 1)

    def test_skipped_objects_are_counted(self):
        res = RF.read(fx("helm.yaml"))
        self.assertEqual(dict(res["skipped"]), {"Deployment": 1, "Service": 1, "ServiceMonitor": 1})
        self.assertIn("略過 3 個不是 rule 的物件：Deployment × 1、Service × 1、ServiceMonitor × 1", RF.notes(res)[0])

    def test_no_groups_says_what_was_seen(self):
        kinds = RF.notes(RF.read(fx("no-rules.yaml")))
        self.assertTrue(any("讀不到任何 rule group" in x and "Service × 2" in x and "Deployment × 1" in x for x in kinds))
        keys = RF.notes(RF.read(fx("not-rules.yml")))
        self.assertEqual(len(keys), 1)
        self.assertIn("最上層的 key：global、scrape_configs", keys[0])

    def test_rule_kind_with_foreign_api_group_is_not_read(self):
        tmp = tempfile.mkdtemp()
        p = os.path.join(tmp, "x.yaml")
        with open(p, "w", encoding="utf-8") as f:
            f.write("apiVersion: example.com/v1\nkind: PrometheusRule\nspec: {groups: [{name: g, rules: []}]}\n")
        res = RF.read(p)
        shutil.rmtree(tmp)
        self.assertEqual(res["docs"], [])
        self.assertEqual(dict(res["skipped"]), {"PrometheusRule（apiVersion example.com/v1）": 1})

    def test_configmap_with_only_binary_data_is_named(self):
        tmp = tempfile.mkdtemp()
        p = os.path.join(tmp, "cm.yaml")
        with open(p, "w", encoding="utf-8") as f:
            f.write("apiVersion: v1\nkind: ConfigMap\nmetadata: {name: vm-x-rulefiles-0}\nbinaryData: {rules.yaml: H4sI}\n")
        res = RF.read(p)
        shutil.rmtree(tmp)
        self.assertEqual(dict(res["skipped"]), {"ConfigMap（只有 binaryData，沒有讀）": 1})

    def test_plain_file_has_no_notes(self):
        self.assertEqual(RF.notes(RF.read(fx("plain.yml"))), [])


class FieldNamesTest(unittest.TestCase):
    """At prometheus-operator v0.95.2 / VictoriaMetrics operator v0.76.0 every group and rule field has the rule-file
    name (FIELD_ALIASES empty): each field the tools read arrives under that name; the alias hook renames when set."""

    def _vm(self):
        return RF.read(fx("vmrule-fields.yaml"))["docs"][0]["groups"][0]

    def _prom(self):
        return RF.read(fx("prometheusrule-fields.yaml"))["docs"][0]["groups"][0]

    def test_aliases_empty_at_pinned_tags(self):
        self.assertEqual(RF.FIELD_ALIASES, {"PrometheusRule": {"group": {}, "rule": {}}, "VMRule": {"group": {}, "rule": {}}})

    def test_vmrule_interval(self):
        self.assertEqual(self._vm()["interval"], "1m")

    def test_vmrule_eval_offset(self):
        self.assertEqual(self._vm()["eval_offset"], "30s")

    def test_vmrule_eval_delay(self):
        self.assertEqual(self._vm()["eval_delay"], "20s")

    def test_vmrule_eval_alignment(self):
        self.assertIs(self._vm()["eval_alignment"], False)

    def test_vmrule_for(self):
        self.assertEqual(self._vm()["rules"][0]["for"], "3m")

    def test_vmrule_keep_firing_for(self):
        self.assertEqual(self._vm()["rules"][0]["keep_firing_for"], "5m")

    def test_prometheusrule_query_offset(self):
        self.assertEqual(self._prom()["query_offset"], "30s")

    def test_prometheusrule_keep_firing_for(self):
        self.assertEqual(self._prom()["rules"][0]["keep_firing_for"], "5m")

    def test_vmrule_fields_count_as_vmalert_evidence(self):
        inv, _, _ = inventory(["vmrule-fields.yaml"])
        self.assertEqual(I.IU.val(inv["stack"]["ruler"]), "vmalert")
        self.assertEqual(next(r for r in inv["rules"] if r["name"] == "QueueBacklog")["for"], "3m")

    def test_prometheusrule_query_offset_reaches_fit_contracts(self):
        docs = FC.load([fx("prometheusrule-fields.yaml")])
        self.assertEqual(FC.dur(docs[0][1]["groups"][0]["query_offset"]), 30.0)

    def test_alias_hook_renames(self):
        with mock.patch.dict(RF.FIELD_ALIASES, {"VMRule": {"group": {"evalDelay": "eval_delay"}, "rule": {"keepFiringFor": "keep_firing_for"}}}):
            g = RF._rename([{"name": "g", "evalDelay": "20s", "rules": [{"alert": "A", "keepFiringFor": "1m"}]}], "VMRule")
        self.assertEqual(g[0]["eval_delay"], "20s")
        self.assertEqual(g[0]["rules"][0]["keep_firing_for"], "1m")


class InventorySameAsPlainTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plain = {}
        for ruler in (None, "prometheus", "vmalert"):
            cls.plain[ruler], _, _ = inventory(["plain.yml"], {"ruler": ruler} if ruler else None)

    def test_same_rules_and_findings(self):
        for name, (_, ruler) in WRAPPED.items():
            inv, _, _ = inventory([name])
            base = self.plain[ruler]
            with self.subTest(name):
                self.assertEqual(len(inv["rules"]), len(base["rules"]))
                self.assertEqual([r["name"] for r in inv["rules"]], [r["name"] for r in base["rules"]])
                kinds = [f["kind"] for f in inv["findings_from_files"] if not f["kind"].startswith("rule_file_")]
                self.assertEqual(kinds, [f["kind"] for f in base["findings_from_files"]])

    def test_rules_keep_their_object(self):
        inv, md, _ = inventory(["prometheusrule.yaml"])
        self.assertEqual(inv["rules"][0]["object"], {"kind": "PrometheusRule", "namespace": "monitoring", "name": "demo"})
        self.assertEqual(inv["sources"]["objects"][0]["labels"], {"release": "kps", "role": "alert-rules"})
        self.assertIn("| HighErrors（monitoring/demo） |", md)
        plain, _, _ = inventory(["plain.yml"])
        self.assertNotIn("object", plain["rules"][0])
        self.assertNotIn("objects", plain["sources"])

    def test_ruler_from_kind(self):
        for name, ruler in (("vmrule.yaml", "vmalert"), ("prometheusrule.yaml", "prometheus")):
            inv, _, _ = inventory([name])
            self.assertEqual((inv["stack"]["ruler"]["value"], inv["stack"]["ruler"]["from"]), (ruler, "file"))
            self.assertEqual(inv["placement"]["rulers"]["ruler"]["kind"]["from"], "file")

    def test_mixed_kinds_keep_the_guess_and_say_so(self):
        inv, _, _ = inventory(["vmrule.yaml", "prometheusrule.yaml"])
        r = inv["stack"]["ruler"]
        self.assertEqual(r["from"], "unknown")
        self.assertEqual(r["object_kinds"], ["PrometheusRule", "VMRule"])
        self.assertIn("兩種都有", r["note"])

    def test_findings_name_the_object(self):
        tmp = tempfile.mkdtemp()
        p = os.path.join(tmp, "r.yaml")
        with open(p, "w", encoding="utf-8") as f:
            f.write("apiVersion: operator.victoriametrics.com/v1beta1\nkind: VMRule\nmetadata: {name: meta, namespace: vm}\n"
                    "spec:\n  groups:\n    - name: g\n      rules:\n        - alert: VMAlertDown\n          expr: up{job=\"vmalert\"} == 0\n")
        inv, md, _ = inventory([p])
        shutil.rmtree(tmp)
        f = [x for x in inv["findings_from_files"] if "VMAlertDown" in (x.get("rules") or [])]
        self.assertTrue(f)
        self.assertEqual(f[0]["objects"], {"VMAlertDown": "vm/meta（VMRule）"})
        self.assertIn("VMAlertDown → vm/meta（VMRule）", md)


class NeverSilentTest(unittest.TestCase):
    def test_inventory_no_groups(self):
        fresh_warnings()
        inv, md, err = inventory(["no-rules.yaml"])
        f = {x["kind"]: x for x in inv["findings_from_files"]}
        self.assertIn("Service × 2", f["rule_file_no_groups"]["fact"])
        self.assertEqual(f["rule_file_skipped_objects"]["skipped"], {"Service": 2, "Deployment": 1})
        self.assertIn("讀不到任何 rule group", err)
        self.assertIn("讀不到任何 rule group", md)

    def test_inventory_wrong_file(self):
        fresh_warnings()
        inv, _, err = inventory(["not-rules.yml"])
        self.assertIn("最上層的 key：global、scrape_configs", err)
        self.assertEqual([x["kind"] for x in inv["findings_from_files"]], ["rule_file_no_groups"])

    def test_other_tools_warn_on_stderr(self):
        calls = {
            "check_metric_sources": lambda: MS.load_rules([fx("no-rules.yaml")]),
            "rules_to_snapshot": lambda: RS.convert([fx("no-rules.yaml")]),
            "validate": lambda: VAL.load_rule_files([fx("no-rules.yaml")]),
            "fit_contracts": lambda: FC.load([fx("no-rules.yaml")]),
            "proposal_check": lambda: PC.check([fx("no-rules.yaml")]),
        }
        for name, call in calls.items():
            fresh_warnings()
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                call()
            with self.subTest(name):
                self.assertIn("略過 3 個不是 rule 的物件", err.getvalue())
                self.assertIn("讀不到任何 rule group", err.getvalue())

    def test_warned_once_per_process(self):
        fresh_warnings()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            RF.load([fx("helm.yaml")])
            RF.load([fx("helm.yaml")])
        self.assertEqual(err.getvalue().count("略過"), 1)


class OtherReadersTest(unittest.TestCase):
    def test_each_reader_sees_the_wrapped_rules(self):
        quiet = contextlib.redirect_stderr(io.StringIO())
        with quiet:
            for name in WRAPPED:
                with self.subTest(name):
                    self.assertEqual([r["name"] for r in MS.load_rules([fx(name)])],
                                     [r["name"] for r in MS.load_rules([fx("plain.yml")])])
                    snap = RS.convert([fx(name)])
                    self.assertEqual(sum(len(g["rules"]) for g in snap["data"]["groups"]), 3)
                    self.assertEqual([k.split("#")[1] for k in VAL.load_rule_files([fx(name)])], ["HighErrors", "HostDown"])
                    self.assertEqual(PC._rule_names(PC._rule_docs([fx(name)])), ["HighErrors", "HostDown"])
        self.assertEqual(MS.load_rules([fx("prometheusrule.yaml")])[0]["object"]["name"], "demo")
        self.assertNotIn("object", MS.load_rules([fx("plain.yml")])[0])


class WriteFittedTest(unittest.TestCase):
    def _fit(self, name):
        tmp = tempfile.mkdtemp()
        out = os.path.join(tmp, "fitted.yml")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            FC.main(["--rules", fx(name), "--stack", "prometheus", "--scrape-interval", "30s", "--eval-interval", "30s",
                     "--change-range", "HighErrors", "--out", tmp, "--write-fitted", out])
        with open(out, encoding="utf-8") as f:
            docs = [d for d in yaml.safe_load_all(f) if d is not None]
        with open(os.path.join(tmp, "contracts-fit.md"), encoding="utf-8") as f:
            md = f.read()
        shutil.rmtree(tmp)
        return docs, md

    def _expr(self, groups):
        return groups[0]["rules"][0]["expr"]

    def test_plain_stays_one_groups_document(self):
        docs, md = self._fit("plain.yml")
        self.assertEqual(len(docs), 1)
        self.assertEqual(list(docs[0]), ["groups"])
        self.assertIn("[2m]", self._expr(docs[0]["groups"]))
        self.assertNotIn("Kubernetes 物件", md)

    def test_object_kept(self):
        docs, md = self._fit("prometheusrule.yaml")
        self.assertEqual(len(docs), 1)
        d = docs[0]
        self.assertEqual((d["apiVersion"], d["kind"], d["metadata"]["labels"]),
                         ("monitoring.coreos.com/v1", "PrometheusRule", {"release": "kps", "role": "alert-rules"}))
        self.assertIn("[2m]", self._expr(d["spec"]["groups"]))
        self.assertIn("| HighErrors | monitoring/demo（PrometheusRule） |", md)

    def test_multi_document_kept(self):
        docs, _ = self._fit("helm.yaml")
        self.assertEqual([d["kind"] for d in docs], ["Deployment", "Service", "PrometheusRule", "ServiceMonitor"])
        self.assertIn("[2m]", self._expr(docs[2]["spec"]["groups"]))

    def test_list_kept(self):
        docs, _ = self._fit("list.yaml")
        self.assertEqual(docs[0]["kind"], "List")
        self.assertIn("[2m]", self._expr(docs[0]["items"][0]["spec"]["groups"]))

    def test_configmap_value_rewritten(self):
        docs, _ = self._fit("configmap.yaml")
        data = docs[0]["data"]
        self.assertEqual(data["README"], "not a rule file")
        self.assertIn("[2m]", self._expr(yaml.safe_load(data["monitoring-demo.yaml"])["groups"]))


if __name__ == "__main__":
    unittest.main()
