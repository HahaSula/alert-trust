#!/usr/bin/env python3
"""Validate the catalog, the rule files and the links between them.

  python3 tools/validate.py            # errors exit 1, warnings are printed
  python3 tools/validate.py --strict   # warnings also exit 1
  python3 tools/validate.py --lint-rules user/*.yml   # presence lint on someone's own rule files (advice only)

Checks: required fields and enums, unique ids, every source/contract/rule reference resolves,
every alerting rule has a runbook_url that points at an existing signal, every contract has an
anchor in docs/contracts.md, every `evidence: tested` item cites a ref of kind experiment (E1), catalog/map.yaml is current and every card has a plugin (build_map.py), the optional `versions` field on signals ({min, max, note, refs}; min inclusive,
max exclusive; refs must exist) and the rule annotation `alert_trust_min_version` (a version string).
The optional component map (`map`, `part`; tools/catalog.py check_component_map) and the component-map markers in
docs (the card has `map`, the marker sits on its architecture page). System maps (catalog/systems/*.yaml;
check_system_map) and the optional silent_failures[].id (check_item_ids).
"""
from __future__ import annotations

import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_map as M  # noqa: E402
import catalog as C  # noqa: E402
import component_map as CM  # noqa: E402


def validate(root: str = C.ROOT) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    sources = C.load_sources(root)
    contracts = C.load_contracts(root)
    rules = C.load_rules(root)
    components = C.load_components(root)
    all_refs = C.load_refs(root)
    systems = C.load_systems(root)
    marker_cards = CM.marker_cards(components, systems)

    for cid, c in contracts.items():
        if not C.ID_RE.match(cid):
            errors.append(f"contracts.yaml: id {cid!r} 不是 kebab-case")
        if c.get("source") not in sources:
            errors.append(f"contracts.yaml: {cid} 的 source {c.get('source')!r} 不存在")
        if c.get("evidence") not in C.EVIDENCE:
            errors.append(f"contracts.yaml: {cid} 的 evidence {c.get('evidence')!r} 無效")
    contracts_doc = os.path.join(root, "docs", "contracts.md")
    if os.path.exists(contracts_doc):
        text = open(contracts_doc, encoding="utf-8").read()
        for cid in contracts:
            if "{#" + cid + "}" not in text:
                errors.append(f"docs/contracts.md: 缺少契約 {cid} 的錨點 {{#{cid}}}")

    errors += C.check_hypotheses(all_refs)
    no_section = 0
    signal_ids: dict[str, set[str]] = {}
    referenced_rules: set[str] = set()
    seen_components: set[str] = set()
    for card in components:
        where = card["_path"]
        for field in ("id", "name", "kind", "status", "stages", "role", "signals"):
            if field not in card:
                errors.append(f"{where}: 缺少 {field}")
        comp = card.get("id", "")
        if not C.COMPONENT_ID_RE.match(comp):
            errors.append(f"{where}: id {comp!r} 只能用小寫英數與底線")
        if os.path.splitext(os.path.basename(where))[0] != comp:
            errors.append(f"{where}: 檔名要和 id {comp!r} 相同")
        if comp in seen_components:
            errors.append(f"{where}: id {comp!r} 重複")
        seen_components.add(comp)
        if card.get("family") not in C.FAMILIES:
            errors.append(f"{where}: family {card.get('family')!r} 要是 {', '.join(C.FAMILIES)} 之一")
        if card.get("architecture"):
            page, _, anchor = card["architecture"].partition("#")
            path = os.path.join(root, "docs", page)
            if not os.path.exists(path):
                errors.append(f"{where}: architecture 頁 {page} 不存在")
            elif anchor and ("{#" + anchor + "}") not in open(path, encoding="utf-8").read() \
                    and f'id="{anchor}"' not in open(path, encoding="utf-8").read() \
                    and anchor not in CM.marker_anchors(open(path, encoding="utf-8").read(), marker_cards):
                errors.append(f"{where}: architecture 頁 {page} 沒有錨點 #{anchor}")
        if card.get("kind") not in C.KINDS:
            errors.append(f"{where}: kind {card.get('kind')!r} 無效")
        if card.get("status") not in C.STATUS:
            errors.append(f"{where}: status {card.get('status')!r} 無效")
        for ref in card.get("contracts", []):
            if ref not in contracts:
                errors.append(f"{where}: 契約 {ref!r} 不存在")
        for i, sf in enumerate(card.get("silent_failures", [])):
            if sf.get("evidence") not in C.EVIDENCE:
                errors.append(f"{where}: silent_failures[{i}] evidence 無效")
            if sf.get("source") not in sources:
                errors.append(f"{where}: silent_failures[{i}] source {sf.get('source')!r} 不存在")

        fs_errors, fs_missing = C.check_five_sections(card, all_refs)
        errors += C.check_mechanisms(card, all_refs)
        errors += C.check_component_map(card, all_refs, root)
        errors += C.check_item_ids(card)
        errors += C.check_tested_by(card, all_refs)
        errors += fs_errors
        no_section += fs_missing
        import check_coverage as CC
        errors += C.check_must_ask(card, all_refs, set(CC.FEATURES))
        ids = signal_ids.setdefault(comp, set())
        for s in card.get("signals", []):
            sid = s.get("id", "")
            at = f"{where}#{sid}"
            if not C.ID_RE.match(sid):
                errors.append(f"{at}: signal id 要是 kebab-case")
            if sid in ids:
                errors.append(f"{at}: signal id 重複")
            ids.add(sid)
            for field in ("tier", "question", "signal", "metrics", "evaluate_on", "evidence", "source", "upstream", "rules"):
                if field not in s:
                    errors.append(f"{at}: 缺少 {field}")
            errors += [f"{at}: {e}" for e in C.check_metric_fields(s)]
            errors += [f"{at}: {e}" for e in C.check_versions_field(s, all_refs)]
            if s.get("aspect") is not None and s.get("aspect") not in C.ASPECTS:
                errors.append(f"{at}: aspect {s.get('aspect')!r} 要是 {', '.join(C.ASPECTS)} 之一")
            if s.get("tier") not in C.TIERS:
                errors.append(f"{at}: tier 要是 1、2 或 3")
            if s.get("evaluate_on") not in C.EVALUATE_ON:
                errors.append(f"{at}: evaluate_on {s.get('evaluate_on')!r} 無效")
            if s.get("evidence") not in C.EVIDENCE:
                errors.append(f"{at}: evidence {s.get('evidence')!r} 無效")
            if s.get("source") not in sources:
                errors.append(f"{at}: source {s.get('source')!r} 不存在")
            if (s.get("upstream") or {}).get("status") not in C.UPSTREAM:
                errors.append(f"{at}: upstream.status 要是 yes、partial 或 no")
            if s.get("contract") and s["contract"] not in contracts:
                errors.append(f"{at}: 契約 {s['contract']!r} 不存在")
            for ref in s.get("rules", []):
                referenced_rules.add(ref)
                if ref not in rules:
                    errors.append(f"{at}: 規則 {ref} 不存在")
            if (s.get("tier") == 1 and not s.get("rules") and s.get("evaluate_on") in ("observer", "federate")
                    and (s.get("upstream") or {}).get("status") != "yes"):
                warnings.append(f"{at}: 第 1 級訊號沒有規則範本，上游也沒有完整涵蓋")

    pattern = re.compile(re.escape(C.SITE_URL) + r"/components/([a-z0-9_]+)/#([a-z0-9-]+)$")
    for ref, rule in rules.items():
        url = (rule.get("annotations") or {}).get("runbook_url")
        if not url:
            errors.append(f"{ref}: 缺少 annotations.runbook_url")
            continue
        m = pattern.match(url)
        if not m:
            errors.append(f"{ref}: runbook_url 格式不對：{url}")
        elif m.group(2) not in signal_ids.get(m.group(1), set()):
            errors.append(f"{ref}: runbook_url 指向不存在的訊號 {m.group(1)}#{m.group(2)}")
        if ref not in referenced_rules:
            warnings.append(f"{ref}: 沒有任何訊號引用這條規則")
        mv = (rule.get("annotations") or {}).get(C.RULE_MIN_VERSION)
        if mv is not None and (not isinstance(mv, str) or C.parse_version(mv) is None):
            errors.append(f"{ref}: annotations.{C.RULE_MIN_VERSION} 要是加引號的版本字串（例如 \"2024.2\"），不是 {mv!r}")
        tier = (rule.get("labels") or {}).get("tier")
        if tier not in ("1", "2", "3"):
            errors.append(f"{ref}: labels.tier 要是字串 \"1\"、\"2\" 或 \"3\"")

    errors += C.check_systems(systems, {c.get("id"): c for c in components}, all_refs, root)
    errors += M.check_map(components, os.path.join(root, "catalog", "map.yaml"), systems)
    if no_section:
        warnings.append(f"{no_section} 個訊號還沒有 section（observe／misuse），五段框架遷移中")
    PENDING_ASPECTS.clear()
    errors += check_target_pattern(components, root)
    warnings += list(PENDING_ASPECTS)
    ref_errors, missing_refs = check_refs(components, contracts, root, systems)
    errors += ref_errors
    errors += check_tested_refs(components, contracts, all_refs)
    if missing_refs:
        warnings.append(f"{len(missing_refs)} 個項目標了實測或讀碼，但還沒有 refs（用 --refs 列出）")
    MISSING_REFS[:] = missing_refs
    presence_errors, presence_warnings = check_presence(rules)
    errors += presence_errors
    warnings += presence_warnings
    return errors, warnings


MISSING_REFS: list[str] = []
PENDING_ASPECTS: list[str] = []
DOC_MARK = re.compile(r"\[\^([a-z0-9][a-z0-9-]*)\](?!:)")


def check_refs(components: list[dict], contracts: dict, root: str,
               systems: list[dict] | None = None) -> tuple[list[str], list[str]]:
    """Every [^key] in docs and every refs: [key] in the catalog must resolve; list items that lack refs."""
    refs = C.load_refs(root)
    sources = C.load_sources(root)
    errors, missing = [], []
    for key, r in refs.items():
        if r.get("kind") not in ("code", "experiment"):
            errors.append(f"refs: {key} 的 kind 要是 code 或 experiment")
        if r.get("kind") == "experiment" and not r.get("url") and r.get("visibility") != "private":
            errors.append(f"refs: {key} 沒有 url，也沒有標 visibility: private")
    docs = os.path.join(root, "docs")
    cards = CM.marker_cards(components, C.load_systems(root) if systems is None else systems)
    for dirpath, _, names in os.walk(docs):
        if os.path.relpath(dirpath, docs).startswith("components"):
            continue  # generated from the catalog, checked below
        for n in names:
            if n.endswith(".md"):
                path = os.path.join(dirpath, n)
                text = re.sub(r"`[^`\n]*`", "", open(path, encoding="utf-8").read())
                for fig in re.findall(r"^<!-- figure: ([a-z0-9-]+) -->$", text, re.M):
                    if not os.path.exists(os.path.join(docs, "assets", "figures", fig + ".svg")):
                        errors.append(f"{os.path.relpath(path, root)}: 圖 {fig} 不存在")
                # component-map markers: the card has `map` and the page is its architecture page
                errors += [f"{os.path.relpath(path, root)}: {e}" for e in
                           CM.marker_problems(os.path.relpath(path, docs).replace(os.sep, "/"), text, cards)]
                for m in DOC_MARK.finditer(text):
                    if m.group(1) not in refs and f"[^{m.group(1)}]:" not in text:
                        errors.append(f"{os.path.relpath(path, root)}: 參考 [^{m.group(1)}] 不存在")

    def check(where: str, item: dict) -> None:
        for key in item.get("refs", []) or []:
            if key not in refs:
                errors.append(f"{where}: refs 裡的 {key} 不存在")
        if item.get("evidence") in ("tested", "code") and not item.get("refs"):
            src = sources.get(item.get("source"), {})
            # code read from a public upstream file already has a file-level link
            if not (item.get("evidence") == "code" and src.get("visibility") == "public" and src.get("url")):
                missing.append(where)

    for cid, c in contracts.items():
        check(f"contracts.yaml#{cid}", c)
    seen_tokens: dict[str, str] = {}
    for key, t in C.load_terms(root).items():
        if t.get("kind") not in ("config", "metric"):
            errors.append(f"terms.yaml: {key} 的 kind 要是 config 或 metric")
        if not t.get("refs"):
            errors.append(f"terms.yaml: {key} 沒有 refs")
        for r in t.get("refs", []) or []:
            if r not in refs:
                errors.append(f"terms.yaml: {key} 的 refs 裡的 {r} 不存在")
        for tok in t.get("tokens", []) or []:
            if tok in seen_tokens:
                errors.append(f"terms.yaml: token {tok!r} 同時屬於 {seen_tokens[tok]} 與 {key}")
            seen_tokens[tok] = key
    for card in components:
        for i, sf in enumerate(card.get("silent_failures", [])):
            check(f"{card['_path']}#silent_failures[{i}]", sf)
        for s in card.get("signals", []):
            check(f"{card['_path']}#{s['id']}", s)
    return errors, missing


def check_tested_refs(components: list[dict], contracts: dict, refs: dict) -> list[str]:
    """Gate E1: every item marked `evidence: tested` (signals, usage, silent_failures, any other card item, and
    contracts) cites at least one ref whose kind is experiment. A code ref alone does not make it tested."""
    errors: list[str] = []

    def walk(obj, where: str) -> None:
        if isinstance(obj, dict):
            if obj.get("evidence") == "tested" and not any(
                    (refs.get(r) or {}).get("kind") == "experiment" for r in obj.get("refs") or [] if isinstance(r, str)):
                errors.append(f"{where}: evidence 是 tested，但 refs 裡沒有 kind: experiment 的參考（E1；沒有實驗就降級）")
            for k, v in obj.items():
                if not str(k).startswith("_"):
                    walk(v, f"{where}.{k}")
        elif isinstance(obj, list):
            for i, x in enumerate(obj):
                walk(x, f"{where}[{i}]" if not (isinstance(x, dict) and x.get("id")) else f"{where}[{x['id']}]")

    for card in components:
        walk({k: v for k, v in card.items() if k != "evidence"}, card.get("_path", card.get("id", "?")))
    for cid, c in contracts.items():
        walk(c, f"contracts.yaml#{cid}")
    return errors


def check_target_pattern(components: list[dict], root: str) -> list[str]:
    """Every target card answers the questions in catalog/target-pattern.yaml, or says why not."""
    path = os.path.join(root, "catalog", "target-pattern.yaml")
    if not os.path.exists(path):
        return []
    pattern = C._load(path)
    aspects_required = pattern.get("required_aspects", [])
    errors = []
    for card in components:
        if card.get("kind") != "target":
            continue
        model = card.get("model", "exporter")
        if model not in C.TARGET_MODELS:
            errors.append(f"{card['_path']}: model 要是 {'、'.join(C.TARGET_MODELS)}")
            continue
        required = C.required_target_signals(pattern, card)
        by_id = {s["id"]: s for s in card.get("signals", [])}
        na = card.get("not_applicable") or {}
        blind = card.get("blind_spots") or []
        if not blind:
            errors.append(f"{card['_path']}: target 卡要列出 blind_spots（目前無法監控的範圍）")
        all_rules = {ref.split("#", 1)[1] for ref in C.load_rules(root)}
        all_refs = C.load_refs(root)
        for b in blind:
            if b.get("category") not in C.BLIND_CATEGORIES or not b.get("what") or not b.get("workaround"):
                errors.append(f"{card['_path']}: blind_spots 每項要有 what、category（{', '.join(C.BLIND_CATEGORIES)}）、workaround")
            cov = b.get("covered_by")
            if cov:
                where = f"{card['_path']}: blind_spots「{b.get('what')}」的 covered_by"
                if not cov.get("tool") or not cov.get("config") or not cov.get("metrics"):
                    errors.append(f"{where} 要有 tool、config、metrics")
                elif not os.path.exists(os.path.join(root, cov["config"])):
                    errors.append(f"{where} 的 config {cov['config']} 不存在")
                for r in cov.get("rules", []) or []:
                    if r not in all_rules:
                        errors.append(f"{where} 的規則 {r} 不存在")
                if not cov.get("refs"):
                    errors.append(f"{where} 要有 refs（實驗或原始碼）")
                for r in cov.get("refs", []) or []:
                    if r not in all_refs:
                        errors.append(f"{where} 的 refs {r} 不存在")
        have = {s.get("aspect") for s in card.get("signals", [])}
        na_asp = card.get("not_applicable_aspects") or {}
        for asp in aspects_required:
            if asp in have:
                continue
            reason = na_asp.get(asp)
            if not reason:
                PENDING_ASPECTS.append(f"{card['_path']}: 沒有 {asp} 面向的訊號，也沒有在 not_applicable_aspects 寫理由")
            elif not (isinstance(reason, dict) and reason.get("why") and reason.get("refs")):
                errors.append(f"{card['_path']}: not_applicable_aspects.{asp} 要有 why 與 refs")
        for req in required:
            rid = req["id"]
            found = next((a for a in [rid] + list(req.get("aliases", [])) if a in by_id), None)
            if found:
                rid = found
            if rid in na or req["id"] in na:
                rid = req["id"] if req["id"] in na else rid
                if not str(na[rid]).strip():
                    errors.append(f"{card['_path']}: not_applicable.{rid} 要寫理由")
                continue
            if rid not in by_id:
                errors.append(f"{card['_path']}: 缺少 target 標準訊號 {rid}（{req['question']}），或在 not_applicable 寫理由")
            elif by_id[rid].get("tier", 9) > req["min_tier"]:
                errors.append(f"{card['_path']}#{rid}: 標準訊號至少要第 {req['min_tier']} 級")
            elif req.get("contract") and by_id[rid].get("contract") != req["contract"]:
                errors.append(f"{card['_path']}#{rid}: 要引用契約 {req['contract']}")
            else:
                miss = [m for m in req.get("key_metrics") or [] if m not in (by_id[rid].get("key_metrics") or [])]
                if miss:
                    errors.append(f"{card['_path']}#{rid}: 標準訊號要把 {', '.join(miss)} 列在 key_metrics（完整涵蓋一定要有）")
    return errors


# metric{...} == 0 / != 1 / < 1 written directly on a selector. When the series disappears the expression
# returns nothing, so the alert cannot fire exactly when the source is gone.
PRESENCE_RE = re.compile(
    r"(?<![\w:\])])([a-zA-Z_:][a-zA-Z0-9_:]*)\s*(\{[^}]*\})?\s*(==\s*0|!=\s*1|<\s*1)(?![\d.])")
PRESENCE_SKIP = {"up", "bool", "by", "on", "without", "ignoring", "group_left", "group_right", "offset"}


def check_presence(rules: dict[str, dict]) -> tuple[list[str], list[str]]:
    """Lint: a 'value is bad' rule needs a companion that fires when the series is missing."""
    names = {ref.split("#", 1)[1] for ref in rules}
    errors, warnings = [], []
    for ref, rule in rules.items():
        expr = str(rule.get("expr", ""))
        hits = [m.group(1) for m in PRESENCE_RE.finditer(expr) if m.group(1) not in PRESENCE_SKIP]
        if not hits:
            continue
        if re.search(r"\babsent(_over_time)?\s*\(|\bunless\b|\bor\b", expr):
            continue
        covered = (rule.get("annotations") or {}).get("absence_covered_by")
        if not covered:
            warnings.append(f"{ref}: {', '.join(sorted(set(hits)))} 消失時這條規則回傳空；"
                            f"加上 absent／unless，或用 annotations.absence_covered_by 指出補位的規則")
            continue
        for alert in [a.strip() for a in str(covered).split(",") if a.strip()]:
            if alert not in names:
                errors.append(f"{ref}: absence_covered_by 指向不存在的規則 {alert}")
    return errors, warnings


def load_rule_files(paths: list[str]) -> dict[str, dict]:
    """{"path#Alert": rule} for arbitrary Prometheus / vmalert rule files (not only the repo's rules/)."""
    import rulefile as RF  # plain files, PrometheusRule / VMRule, *List, multi-document YAML, ConfigMap
    out = {}
    docs, _ = RF.load(paths)
    for doc in docs:
        path = doc["source"]["file"]
        for group in doc["groups"]:
            for rule in group.get("rules", []) or []:
                if "alert" in rule:
                    out[f"{path}#{rule['alert']}"] = rule
    return out


def check_absence_jobs(rules: dict[str, dict]) -> list[str]:
    """absence_covered_by must name a rule that exists in the given files and whose job matcher selects the same
    job as the annotated rule; otherwise the cover never fires when this rule's data disappears."""
    import check_metric_sources as MS
    by_name: dict[str, list[dict]] = {}
    for ref, rule in rules.items():
        by_name.setdefault(ref.split("#", 1)[1], []).append(rule)

    def jobs_of(rule: dict) -> list[str]:
        return sorted({v for sel in MS.selectors(str(rule.get("expr", "")))
                       for (l, op, v) in sel["matchers"] if l == "job" and op == "="})

    def selects(rule: dict, job: str) -> bool:
        sels = [x for x in MS.selectors(str(rule.get("expr", ""))) if any(l == "job" for (l, _, _) in x["matchers"])]
        if not sels:
            return True  # no job matcher: covers every job
        return any(all(MS.matches(op, v, job) for (l, op, v) in x["matchers"] if l == "job") for x in sels)
    errors = []
    for ref, rule in rules.items():
        covered = (rule.get("annotations") or {}).get("absence_covered_by")
        if not covered:
            continue
        mine = jobs_of(rule)
        for alert in [a.strip() for a in str(covered).split(",") if a.strip()]:
            targets = by_name.get(alert)
            if not targets:
                errors.append(f"{ref}: absence_covered_by 指向不存在的規則 {alert}")
                continue
            bad = [j for j in mine if not any(selects(t, j) for t in targets)]
            if bad:
                theirs = sorted({j for t in targets for j in jobs_of(t)}) or ["（正規式）"]
                errors.append(f"{ref}: absence_covered_by 指向的 {alert} 選的是 job {', '.join(theirs)}，"
                              f"不是這條的 job {', '.join(bad)}：這條的資料消失時 {alert} 不會響")
    return errors


def lint_rules(rules: dict[str, dict]) -> tuple[list[str], list[str]]:
    """(errors, advice) for a user's rule set: the presence lint, plus jobs that no `up == 0` / `absent(up)`
    rule watches (when that exporter is down, every rule on the job returns nothing at once)."""
    import check_metric_sources as MS
    errors, advice = check_presence(rules)
    advice = [f"{w}" for w in advice]
    used: dict[str, list[str]] = {}
    guarded: set[str] = set()
    for ref, rule in rules.items():
        expr = str(rule.get("expr", ""))
        for sel in MS.selectors(expr):
            jobs = [v for (l, op, v) in sel["matchers"] if l == "job" and op == "="]
            if sel["metric"] == "up":
                if re.search(r"==\s*0|\babsent\s*\(|\bunless\b", expr):
                    guarded.update(jobs)
            elif sel["metric"] and not sel["metric"].startswith(("ALERTS", "scrape_")):
                for j in jobs:
                    used.setdefault(j, []).append(ref.split("#", 1)[1])
    errors = list(dict.fromkeys(errors + check_absence_jobs(rules)))  # same text when check_presence found it too
    for job, names in sorted(used.items()):
        if job not in guarded:
            names = list(dict.fromkeys(names))
            advice.append(f"job {job}：{len(names)} 條規則（{', '.join(names[:5])}{' 等' if len(names) > 5 else ''}）讀它的 metric，"
                          f"但沒有 `up{{job=\"{job}\"}} == 0` 或 `absent(up{{job=\"{job}\"}})` 規則；exporter 掛掉時這些規則一起回傳空、"
                          f"沒有人知道。建議加上這兩條（範本見 rules/targets/）；代價：多兩條規則")
    return errors, advice


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--strict", action="store_true", help="警告也視為失敗")
    ap.add_argument("--refs", action="store_true", help="列出還沒有 refs 的項目")
    ap.add_argument("--lint-rules", nargs="+", metavar="FILE",
                    help="只對這些 rule 檔做 presence lint（使用者自己的檔案）；印出建議，不檢查目錄")
    a = ap.parse_args()
    if a.lint_rules:
        rules = load_rule_files(a.lint_rules)
        errors, advice = lint_rules(rules)
        for w in advice:
            print(f"建議  {w}")
        for e in errors:
            print(f"錯誤  {e}")
        print(f"\n{len(rules)} 條 alert；{len(advice)} 項建議、{len(errors)} 個引用錯誤")
        return 1 if errors else 0
    errors, warnings = validate()
    for w in warnings:
        print(f"WARN  {w}")
    for e in errors:
        print(f"ERROR {e}")
    if a.refs:
        for m in MISSING_REFS:
            print(f"NOREF {m}")
    comps = C.load_components()
    n_sig = sum(len(c.get("signals", [])) for c in comps)
    print(f"\n{len(comps)} 張卡、{n_sig} 個訊號、{len(C.load_rules())} 條規則；{len(errors)} 個錯誤、{len(warnings)} 個警告")
    return 1 if errors or (a.strict and warnings) else 0


if __name__ == "__main__":
    sys.exit(main())
