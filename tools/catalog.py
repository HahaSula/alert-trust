"""Load the alert-trust catalog. Requires PyYAML."""
from __future__ import annotations

import glob
import os
import re

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE_URL = "https://hahasula.github.io/alert-trust"
REPO_URL = "https://github.com/HahaSula/alert-trust"

TIERS = {1, 2, 3}
EVIDENCE = {"tested": "實測", "code": "讀碼", "upstream": "上游", "inferred": "推論"}
UPSTREAM = {"yes": "有", "partial": "部分", "no": "無"}
EVALUATE_ON = {
    "self": "被監控的元件自己",
    "observer": "外部觀察者",
    "federate": "外部觀察者（經 /federate）",
    "dedicated": "獨立的 ruler",
    "external": "外部服務",
    "inventory": "盤點時檢查",
    "interview": "問架構",
}
KINDS = {"infra", "target", "architecture"}
FAMILIES = {
    "prometheus": "Prometheus 體系",
    "victoriametrics": "VictoriaMetrics 體系",
    "shared": "共用：通知與外部觀察",
    "database": "Target：資料庫",
}
STATUS = {"stable", "draft"}
BLIND_CATEGORIES = {"exporter": "元件有、exporter 或 endpoint 沒輸出", "database": "元件本身沒提供", "other": "要靠其他元件"}
ASPECTS = {
    "exporter": "監測自檢：exporter 有沒有真的在量",
    "cluster": "叢集與共識：quorum、成員、flow control",
    "replication": "複寫與 HA：延遲、角色、failover",
    "availability": "可用性：活著、連得上、寫得進去",
    "saturation": "資源與飽和：連線、執行緒、cache、IO、鎖等待",
    "workload": "工作量與效能：吞吐、錯誤、延遲、慢 SQL",
    "maintenance": "資料維護與完整性：vacuum／purge、wraparound、損毀",
    "protection": "資料保護：備份、log archive、可還原",
    "capacity": "容量與成長：趨勢與預測",
}
ID_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
COMPONENT_ID_RE = re.compile(r"^[a-z0-9_]+$")


class _StrictLoader(yaml.SafeLoader):
    """SafeLoader that rejects duplicate keys instead of silently keeping the last one."""


def _no_duplicates(loader, node, deep=False):
    seen = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in seen:
            raise ValueError(f"{node.start_mark.name}:{key_node.start_mark.line + 1}: 重複的 key {key!r}")
        seen.add(key)
    return loader.construct_mapping(node, deep=deep)


_StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _no_duplicates)


def _load(path: str):
    with open(path, encoding="utf-8") as f:
        return yaml.load(f, Loader=_StrictLoader)  # noqa: S506 - SafeLoader subclass


def load_sources(root: str = ROOT) -> dict:
    """catalog/sources.yaml plus catalog/sources.d/*.yaml (one file per target keeps edits apart)."""
    out = dict(_load(os.path.join(root, "catalog", "sources.yaml"))["sources"])
    for path in sorted(glob.glob(os.path.join(root, "catalog", "sources.d", "*.yaml"))):
        for key, val in ((_load(path) or {}).get("sources") or {}).items():
            if key in out:
                raise ValueError(f"{path}: source key {key!r} 重複")
            out[key] = val
    return out


def load_refs(root: str = ROOT) -> dict:
    """catalog/refs-code.yaml (generated, pinned source lines) plus catalog/refs.yaml (experiments)."""
    out: dict = {}
    paths = [os.path.join(root, "catalog", n) for n in ("refs-code.yaml", "refs.yaml")]
    paths += sorted(glob.glob(os.path.join(root, "catalog", "refs.d", "*.yaml")))
    for path in paths:
        if os.path.exists(path):
            for key, val in ((_load(path) or {}).get("refs") or {}).items():
                if key in out:
                    raise ValueError(f"{path}: ref key {key!r} 重複")
                out[key] = val
    return out


def load_terms(root: str = ROOT) -> dict:
    path = os.path.join(root, "catalog", "terms.yaml")
    return (_load(path) or {}).get("terms", {}) if os.path.exists(path) else {}


def term_anchor(key: str) -> str:
    return key.replace("_", "-").replace(".", "-")


def load_contracts(root: str = ROOT) -> dict:
    return _load(os.path.join(root, "catalog", "contracts.yaml"))["contracts"]


def component_files(root: str = ROOT) -> list[str]:
    files = glob.glob(os.path.join(root, "catalog", "components", "*.yaml"))
    files += glob.glob(os.path.join(root, "catalog", "targets", "*.yaml"))
    return sorted(files)


def load_components(root: str = ROOT) -> list[dict]:
    out = []
    for path in component_files(root):
        card = _load(path)
        card["_path"] = os.path.relpath(path, root)
        for s in card.get("signals", []):
            up = s.get("upstream") or {}
            # YAML 1.1 reads bare yes/no as booleans
            if isinstance(up.get("status"), bool):
                up["status"] = "yes" if up["status"] else "no"
        out.append(card)
    fam = list(FAMILIES)
    within = {"prometheus": 0, "vmagent": 0, "victoriametrics": 1, "victorialogs": 2, "vmalert": 3, "thanos": 1, "grafana_alerting": 0, "alertmanager": 1, "observer": 2}
    return sorted(out, key=lambda c: (fam.index(c["family"]) if c.get("family") in fam else 9,
                                      within.get(c.get("id"), 5), c.get("_path")))


def system_files(root: str = ROOT) -> list[str]:
    return sorted(glob.glob(os.path.join(root, "catalog", "systems", "*.yaml")))


def load_systems(root: str = ROOT) -> list[dict]:
    """catalog/systems/*.yaml: system maps that draw several cards in one picture (check_system_map); [] when the
    directory does not exist."""
    out = []
    for path in system_files(root):
        s = _load(path)
        if isinstance(s, dict):
            s["_path"] = os.path.relpath(path, root)
            out.append(s)
    return out


def rule_files(root: str = ROOT) -> list[str]:
    return sorted(glob.glob(os.path.join(root, "rules", "**", "*.yml"), recursive=True))


def load_rules(root: str = ROOT) -> dict[str, dict]:
    """Return {"rules/x/y.yml#Alert": rule} for every alerting rule."""
    out = {}
    for path in rule_files(root):
        rel = os.path.relpath(path, root)
        for group in (_load(path) or {}).get("groups", []):
            for rule in group.get("rules", []):
                if "alert" in rule:
                    out[f"{rel}#{rule['alert']}"] = rule
    return out


# Five-section framework (docs/map.md): every card answers
#   1 architecture (card.architecture), 2 usage (card.usage), 3 observe and 4 misuse (signal.section;
#   card.bad_queries maps kinds of badly written queries to misuse signals),
#   5 blind (card.blind_spots, one-line options).
SECTIONS = {"observe": "正確觀測：看到的數字是不是真的", "misuse": "不正確使用時的觀測：誤用或故障時看得到什麼"}
USAGE_EVIDENCE = {"tested": "實測（本機小實驗）", "code": "讀碼（原始碼推理）", "doc": "官方文件"}
OPTIONS_MAX = 120


def check_five_sections(card: dict, all_refs: dict) -> tuple[list[str], int]:
    """Errors for usage / section / blind_spots.options, and how many signals still lack a section."""
    where = card.get("_path", card.get("id", "?"))
    errors, missing = [], 0
    seen = set()
    for i, u in enumerate(card.get("usage") or []):
        at = f"{where}: usage[{i}]"
        uid = u.get("id", "")
        if not ID_RE.match(uid):
            errors.append(f"{at} id 要是 kebab-case")
        if uid in seen:
            errors.append(f"{at} id {uid!r} 重複")
        seen.add(uid)
        if not str(u.get("text", "")).strip():
            errors.append(f"{at} 缺少 text")
        if u.get("evidence") not in USAGE_EVIDENCE:
            errors.append(f"{at} evidence 只能是 {'、'.join(USAGE_EVIDENCE)}（正確使用只寫原始碼推理、本機小實驗或標明的官方文件）")
        refs = u.get("refs") or []
        if not refs:
            errors.append(f"{at} 要有 refs")
        for r in refs:
            if r not in all_refs:
                errors.append(f"{at} refs {r!r} 不存在")
        _check_also(u, at, all_refs, errors)
        _check_usage_after(u, at, card, all_refs, errors)
        _check_usage_queries(u, at, card, all_refs, errors)
        errors += [f"{at} {e}" for e in check_versions_field(u, all_refs)]
    for s in card.get("signals", []):
        sec = s.get("section")
        if sec is None:
            missing += 1
        elif sec not in SECTIONS:
            errors.append(f"{where}#{s.get('id')}: section 要是 {'、'.join(SECTIONS)} 之一")
    errors += check_bad_queries(card, all_refs)
    errors += check_not_covered_queries(card, all_refs)
    errors += check_monitor_queries(card, all_refs)
    for i, sf in enumerate(card.get("silent_failures") or []):
        if isinstance(sf, dict):
            _check_also(sf, f"{where}: silent_failures[{i}]", all_refs, errors)
    for i, b in enumerate(card.get("blind_spots") or []):
        opt = b.get("options")
        if opt is not None and (not isinstance(opt, str) or "\n" in opt.strip() or len(opt) > OPTIONS_MAX):
            errors.append(f"{where}: blind_spots[{i}].options 要是一行、{OPTIONS_MAX} 字以內（方案點到為止）")
    return errors, missing


# Optional card fields (P1 harness, piloted on catalog/targets/mariadb.yaml):
#   mechanisms: [{id, name, resource, text, evidence, refs, not_studied?}]
#       an internal mechanism and the resource it consumes, queues on or is blocked by; written from the source code,
#       not from the metric list. evidence is one of EVIDENCE; refs are required unless evidence is inferred.
#   failure_modes: [{id, mechanism, trigger, effect, detected_by: {signals?, blind_spots?, accepted?},
#                    evidence, refs, distinguishes?, versions?, sources?}]
#       one way a mechanism goes wrong (trigger = the usage or setting, effect = what happens inside) and how the card
#       accounts for it: signal ids of this card, ids of this card's blind_spots, or `accepted` (a sentence saying why
#       it is deliberately not detected). distinguishes (optional): true / false / "partial", whether the signals tell
#       this cause from others showing on the same signal (a note, not checked further). versions: same shape as a
#       signal's. sources: issue keys as plain text (not evidence). A claim taken from an issue stays `inferred` until
#       it is pinned to a commit or reproduced in a lab.
#   blind_spots[].id (optional, kebab-case, unique in the card): what failure_modes point at.
#   mechanisms[].theme (optional): one of MECHANISM_THEMES; groups mechanisms across databases on the site
#       (docs/usage/), a navigation aid, not a claim.
#   usage[].mechanism (optional): id of a mechanism of the same card that this usage item belongs under.
#   usage[].kind (optional): only `monitoring` (a setting made for monitoring: exporter, collector, account), never
#       together with `mechanism`.
#   usage[].if_not (optional, non-empty string): what happens when the item is not followed, or when its limit is hit.
#       It shares the item's evidence / refs / tested_by.
#   usage[].prevents (optional, non-empty list of ids of this card's failure_modes, no duplicates): the failure modes
#       whose trigger is exactly "this item not followed".
#   usage[].related (optional, same shape): failure modes about the same thing that the item does not prevent (it only
#       describes a behaviour). Never shares an id with `prevents`.
#   usage[].side (optional): one of SIDES, who acts on this item; not on `kind: monitoring` items.
#   usage[].bounds (optional, same shape as prevents): failure modes the item does not prevent but puts a limit on
#       (how long, how much); needs `limit`, the sentence saying what is limited and up to what.
#   usage[].reduces (optional, same shape): failure modes the item makes less likely or smaller without a limit.
#       One id appears at most once across prevents / bounds / reduces / related.
#   usage[].why / limit / then / cost (optional, non-empty strings): why it works (what the refs show), the limit
#       (with bounds), what happens after doing it, what it costs. They share the item's evidence / refs.
#   usage[].also / versions (optional): sentences with another evidence level (see the map notes: tested needs
#       tested_by, inferred needs missing), and a version range shaped like a signal's.
#   silent_failures[].also (optional): same shape as usage[].also.
#   usage[].after (optional): what to look at once the item is done, a non-empty list in the order
#       setting -> trips -> effect: [{kind, signal?, none?, counters?, metrics?, text, evidence, refs?, tested_by?,
#       missing?, cites?}]. kind setting (is the setting in effect): exactly one of metrics (the exporter metric that
#       carries the value) or none: true, no signal. kind trips (is the limit being hit; only on an item with
#       bounds): exactly one of signal (this card's signal id) or none: true. kind effect (how an existing signal
#       changes): signal required, no none. counters (status names, not checked against map.counters) and metrics
#       (strings, existence not checked) are optional. text / evidence / refs / tested_by / missing / cites follow
#       the `also` rules (tested needs tested_by, inferred needs missing).
#   usage[].queries (optional): what the item does to one kind of bad query, [{query, effect, text, evidence, refs?,
#       tested_by?, missing?, cites?}]: query is an id of this card's bad_queries (once per item), effect a short
#       label; the rest as `also`.
#   failure_modes[].side (optional): one of SIDES, where the cause in `trigger` sits.
# Gates: T1 every id pointed at exists (mechanism, signals, blind_spots, refs, usage[].mechanism,
# usage[].prevents, usage[].related, diagnostics[].covers); T2 every failure
# mode is accounted for (detected_by has signals, blind_spots or accepted); T3 every mechanism has a failure mode or
# `not_studied`.
FAILURE_DETECTED_KEYS = ("signals", "blind_spots", "accepted")
DISTINGUISHES = (True, False, "partial")
MECHANISM_THEMES = {
    "connections": "連線",
    "locks": "鎖與並行",
    "mvcc": "交易與舊版本回收",
    "replication": "複寫與高可用",
    "memory": "記憶體與暫存",
    "log-storage": "日誌與持久化",
    "execution": "指令執行",
    "monitoring": "監控本身",
    "other": "其他",
}
USAGE_KINDS = {"monitoring": "為了監控要做的設定"}
# usage[].side / failure_modes[].side: who acts (usage) or where the cause sits (failure mode)
SIDES = {
    "db": "資料庫（參數、容量、拓撲）",
    "sql": "SQL 與應用（語句、交易寫法、schema、index、資料模型、連線方式）",
    "ops": "操作與版本（操作程序、升級）",
}
# Optional card field (stage 2 of docs/usage/):
#   diagnostics: [{id, kind, tool, answers, bridge, evidence, refs, needs?, keeps?, cost?, covers?, bridge_note?,
#                  limits?, tested_by?, versions?}]
#       one way to find the cause once an alert fired: kind is one of DIAG_KINDS, tool the command / table / tool name
#       shown as written, answers what it can answer (only what the refs show), needs what has to be on first, keeps
#       how long / how many it keeps (builtin-history), cost the cost the refs state, covers ids of this card's
#       failure_modes or blind_spots, bridge (one of DIAG_BRIDGES) how it connects back to monitoring, bridge_note
#       why that bridge / which signal or collector, limits what the refs do not show. evidence / refs / tested_by /
#       versions follow the rules of every other item.
DIAG_KINDS = {
    "builtin-live": "當下的狀態",
    "builtin-history": "資料庫自己留的紀錄",
    "self-diagnosis": "自動收集或自己下結論",
    "external-tool": "外部工具",
}
DIAG_BRIDGES = {
    "collector": "exporter 已經在收",
    "custom-query": "可用自訂查詢轉成 metric",
    "sampler": "要靠取樣器存成歷史",
    "log": "走 log",
    "runbook": "告警後人工查",
    "triggered-capture": "門檻或告警觸發的自動收集",
}
DIAG_KEYS = {"id", "kind", "tool", "answers", "needs", "keeps", "cost", "covers", "bridge", "bridge_note", "limits",
             "evidence", "refs", "tested_by", "versions"}
DIAG_TEXT_KEYS = ("needs", "keeps", "cost", "bridge_note", "limits")


def diagnosis_reasons(f: dict) -> list[str]:
    """Why a failure mode needs diagnosis to find its cause (empty: it does not). One shared judgement for the
    usage page (#diagnose-modes) and check_trace.py G8:
      not_distinguished  distinguishes is false or "partial"
      blind              detected_by.blind_spots is not empty
      accepted_only      only `accepted` (no signals, no blind spots)"""
    d = f.get("detected_by") or {}
    out = []
    if f.get("distinguishes") in (False, "partial"):
        out.append("not_distinguished")
    if d.get("blind_spots"):
        out.append("blind")
    if d.get("accepted") and not d.get("signals") and not d.get("blind_spots"):
        out.append("accepted_only")
    return out


def diagnostics_covering(card: dict, f: dict) -> list[dict]:
    """The diagnostics whose `covers` names this failure mode or one of its detected_by.blind_spots."""
    ids = {f.get("id")} | set((f.get("detected_by") or {}).get("blind_spots") or [])
    return [x for x in card.get("diagnostics") or [] if isinstance(x, dict) and ids & set(x.get("covers") or [])]


def undiagnosed_modes(card: dict) -> list[dict]:
    """G8: failure modes that need diagnosis and that no diagnostics entry covers."""
    return [f for f in card.get("failure_modes") or [] if diagnosis_reasons(f) and not diagnostics_covering(card, f)]


def _check_diagnostics(card: dict, all_refs: dict, blind_ids: set[str], errors: list[str]) -> None:
    where = card.get("_path", card.get("id", "?"))
    if "diagnostics" not in card:
        return
    diags = card["diagnostics"]
    if not isinstance(diags, list):
        errors.append(f"{where}: diagnostics 要是清單")
        return
    _ids(diags, f"{where}: diagnostics", errors)
    mode_ids = {f.get("id") for f in card.get("failure_modes") or [] if isinstance(f, dict)}
    for i, x in enumerate(diags):
        if not isinstance(x, dict):
            continue
        at = f"{where}: diagnostics[{x.get('id', i)}]"
        errors += [f"{at} 不認得 {k!r}（只有 {'、'.join(sorted(DIAG_KEYS))}）" for k in x if k not in DIAG_KEYS]
        if not isinstance(x.get("kind"), str) or x["kind"] not in DIAG_KINDS:
            errors.append(f"{at} kind 只能是 {'、'.join(DIAG_KINDS)}")
        if not isinstance(x.get("bridge"), str) or x["bridge"] not in DIAG_BRIDGES:
            errors.append(f"{at} bridge 只能是 {'、'.join(DIAG_BRIDGES)}")
        for k in ("tool", "answers"):
            if not isinstance(x.get(k), str) or not x[k].strip():
                errors.append(f"{at} 缺少 {k}")
        for k in DIAG_TEXT_KEYS:
            if k in x and not (isinstance(x[k], str) and x[k].strip()):
                errors.append(f"{at} {k} 要是非空字串")
        if "covers" in x:
            cov = x["covers"]
            if not isinstance(cov, list) or not cov or not all(isinstance(c, str) for c in cov):
                errors.append(f"{at} covers 要是非空的 id 清單（這張卡的 failure_modes 或 blind_spots）")
            else:
                errors += [f"{at} covers 的 {c!r} 不是這張卡 failure_modes 或 blind_spots 的 id（T1）"
                           for c in cov if c not in mode_ids and c not in blind_ids]
        errors += [f"{at} {e}" for e in check_versions_field(x, all_refs)]
        _evidence_refs(x, at, all_refs, errors)


def _ids(items: list, at: str, errors: list[str]) -> set[str]:
    seen: set[str] = set()
    for i, x in enumerate(items):
        xid = x.get("id", "") if isinstance(x, dict) else ""
        if not isinstance(xid, str) or not ID_RE.match(xid):
            errors.append(f"{at}[{i}] id 要是 kebab-case")
        elif xid in seen:
            errors.append(f"{at}[{i}] id {xid!r} 重複")
        seen.add(xid)
    return seen


def _evidence_refs(x: dict, at: str, all_refs: dict, errors: list[str]) -> None:
    if x.get("evidence") not in EVIDENCE:
        errors.append(f"{at} evidence 只能是 {'、'.join(EVIDENCE)}")
    refs = x.get("refs") or []
    if not refs and x.get("evidence") != "inferred":
        errors.append(f"{at} 要有 refs（只有 evidence: inferred 可以沒有）")
    for r in refs:
        if r not in all_refs:
            errors.append(f"{at} refs {r!r} 不存在")


USAGE_MODE_LISTS = ("prevents", "bounds", "reduces", "related")
USAGE_TEXT_KEYS = ("why", "limit", "then", "cost")


def _check_usage_consequence(u: dict, at: str, mode_ids: set, errors: list[str]) -> None:
    """usage[].if_not / prevents / bounds / reduces / related / side / why / limit / then / cost (field notes above)."""
    if "if_not" in u and not (isinstance(u["if_not"], str) and u["if_not"].strip()):
        errors.append(f"{at} if_not 要是非空字串")
    for k in USAGE_TEXT_KEYS:
        if k in u and not (isinstance(u[k], str) and u[k].strip()):
            errors.append(f"{at} {k} 要是非空字串")
    lists = {}
    for k in USAGE_MODE_LISTS:
        if k not in u:
            continue
        v = u[k]
        if not isinstance(v, list) or not v or not all(isinstance(x, str) for x in v):
            errors.append(f"{at} {k} 要是非空的 id 清單（這張卡的 failure_modes）")
            continue
        errors += [f"{at} {k} 的 {x!r} 不是這張卡 failure_modes 的 id（T1）" for x in dict.fromkeys(v) if x not in mode_ids]
        errors += [f"{at} {k} 的 {x!r} 重複" for x in dict.fromkeys(v) if v.count(x) > 1]
        lists[k] = v
    both = [x for x in dict.fromkeys(lists.get("prevents", [])) if x in lists.get("related", [])]
    if both:
        errors.append(f"{at} prevents 和 related 不能有相同的 id：{'、'.join(both)}")
    seen: dict[str, str] = {}
    for k, v in lists.items():
        for x in dict.fromkeys(v):
            if x in seen and {seen[x], k} != {"prevents", "related"}:
                errors.append(f"{at} {x!r} 同時在 {seen[x]} 和 {k}（同一個 id 只能出現在一個清單）")
            seen.setdefault(x, k)
    if "bounds" in u and "limit" not in u:
        errors.append(f"{at} 有 bounds 就要有 limit（限縮的是什麼、上限多少）")
    if "side" in u:
        if not isinstance(u["side"], str) or u["side"] not in SIDES:
            errors.append(f"{at} side 只能是 {'、'.join(SIDES)}")
        if u.get("kind") == "monitoring":
            errors.append(f"{at} kind: monitoring 的用法不標 side")


def check_mechanisms(card: dict, all_refs: dict) -> list[str]:
    """Shape of mechanisms / failure_modes / blind_spots[].id / diagnostics and the gates T1–T3."""
    where = card.get("_path", card.get("id", "?"))
    errors: list[str] = []
    mechs = card.get("mechanisms") or []
    modes = card.get("failure_modes") or []
    blind_ids = _ids([b for b in card.get("blind_spots") or [] if isinstance(b, dict) and "id" in b],
                     f"{where}: blind_spots（有 id 的）", errors)
    known_mechs = {m.get("id") for m in mechs if isinstance(m, dict)}
    mode_ids = {f.get("id") for f in modes if isinstance(f, dict)}
    for i, u in enumerate(card.get("usage") or []):
        at = f"{where}: usage[{u.get('id', i)}]"
        if "mechanism" in u and (not isinstance(u["mechanism"], str) or u["mechanism"] not in known_mechs):
            errors.append(f"{at} mechanism {u['mechanism']!r} 不在這張卡的 mechanisms（T1）")
        if "kind" in u:
            if not isinstance(u["kind"], str) or u["kind"] not in USAGE_KINDS:
                errors.append(f"{at} kind 只能是 {'、'.join(USAGE_KINDS)}")
            if "mechanism" in u:
                errors.append(f"{at} kind 和 mechanism 不能同時出現")
        _check_usage_consequence(u, at, mode_ids, errors)
    _check_diagnostics(card, all_refs, blind_ids, errors)
    if not mechs and not modes:
        return errors
    sig_ids = {s.get("id") for s in card.get("signals", [])}
    mech_ids = _ids(mechs, f"{where}: mechanisms", errors)
    _ids(modes, f"{where}: failure_modes", errors)
    used = set()
    for i, f in enumerate(modes):
        at = f"{where}: failure_modes[{f.get('id', i)}]"
        for k in ("trigger", "effect"):
            if not str(f.get(k, "")).strip():
                errors.append(f"{at} 缺少 {k}")
        if f.get("mechanism") not in mech_ids:
            errors.append(f"{at} mechanism {f.get('mechanism')!r} 不在這張卡的 mechanisms（T1）")
        used.add(f.get("mechanism"))
        d = f.get("detected_by")
        if not isinstance(d, dict) or not any(d.get(k) for k in FAILURE_DETECTED_KEYS):
            errors.append(f"{at} detected_by 至少要有 signals、blind_spots 或 accepted（T2：每個失效模式都要有交代）")
            d = {}
        for k in d:
            if k not in FAILURE_DETECTED_KEYS:
                errors.append(f"{at} detected_by 不認得 {k!r}（只有 {'、'.join(FAILURE_DETECTED_KEYS)}）")
        for sid in d.get("signals") or []:
            if sid not in sig_ids:
                errors.append(f"{at} detected_by.signals 的 {sid!r} 不在這張卡（T1）")
        for bid in d.get("blind_spots") or []:
            if bid not in blind_ids:
                errors.append(f"{at} detected_by.blind_spots 的 {bid!r} 不是這張卡 blind_spots 的 id（T1）")
        if "accepted" in d and not (isinstance(d["accepted"], str) and d["accepted"].strip()):
            errors.append(f"{at} detected_by.accepted 要寫明為什麼接受不偵測")
        if "distinguishes" in f and f["distinguishes"] not in DISTINGUISHES:
            errors.append(f"{at} distinguishes 只能是 true、false 或 \"partial\"")
        if "side" in f and (not isinstance(f["side"], str) or f["side"] not in SIDES):
            errors.append(f"{at} side 只能是 {'、'.join(SIDES)}")
        if "sources" in f and not (isinstance(f["sources"], list) and all(isinstance(x, str) for x in f["sources"])):
            errors.append(f"{at} sources 要是字串清單（issue 編號）")
        errors += [f"{at} {e}" for e in check_versions_field(f, all_refs)]
        _evidence_refs(f, at, all_refs, errors)
    for i, m in enumerate(mechs):
        at = f"{where}: mechanisms[{m.get('id', i)}]"
        for k in ("name", "resource", "text"):
            if not str(m.get(k, "")).strip():
                errors.append(f"{at} 缺少 {k}")
        _evidence_refs(m, at, all_refs, errors)
        if "theme" in m and (not isinstance(m["theme"], str) or m["theme"] not in MECHANISM_THEMES):
            errors.append(f"{at} theme 只能是 {'、'.join(MECHANISM_THEMES)}")
        studied, note = m.get("id") in used, m.get("not_studied")
        if note is not None and not (isinstance(note, str) and note.strip()):
            errors.append(f"{at} not_studied 要寫明還沒研究什麼")
        elif not studied and not note:
            errors.append(f"{at} 沒有任何 failure mode，也沒有 not_studied（T3）")
        elif studied and note:
            errors.append(f"{at} 已有 failure mode，拿掉 not_studied")
    return errors


# Optional card field `map` (component map; docs/contributing.md#component-map, drawn by tools/component_map.py):
#   map:
#     basis: "MariaDB 11.4.13"                            optional: the version every sentence of the map is based on
#     views: [{id, title}]                                optional: the flows split into views (one picture each);
#                                                         with views every flow names one, every view has a flow
#     rows:  [{id, title, parts: [part id, ...]}]        top to bottom; parts left to right; every part in exactly one row;
#                                                         a blank (`~`, null) keeps a cell empty so parts line up
#                                                         with related parts in the rows above and below
#     page: "architecture/<x>.md"                         optional: the page of the component-map, -parts and -cases
#                                                         markers (default the card's architecture page); that page
#                                                         must have component-map and component-map-parts
#     queries_page: "architecture/<x>.md"                 optional: the page of component-map-queries (default page);
#                                                         with bad_queries steps that page must have the marker
#     monitor_page: "architecture/<x>.md"                 optional: the page of component-map-monitor (default page);
#                                                         with monitor_queries that page must have the marker
#     parts: [{id, name, anchor?, title?, text?, scope?, when?, params?, counters?, signals?, evidence?, refs?,
#              cites?, also?, versions?}]
#         name is the short label in the box, title the full name when name is not enough. anchor: a `{#anchor}` on
#         the card's `architecture` page. text says what the part is; a part with text needs evidence (+ refs) or
#         cites. scope is one of MAP_SCOPES; when says when the part is used; params are setting names; counters are
#         status names, each with a line in map.counters; signals are this card's signal ids (a signal may sit on
#         several parts).
#     flows: [{from, to, to_name?, kind?, view?, text, evidence | cites, refs?, versions?}]
#         one line between two parts. `to: external` with `to_name` is an end outside the component (drawn as a box
#         that is not a link and is not a part). kind is one of MAP_FLOW_KINDS. On a card whose map restates pages
#         (Prometheus): text must be a sentence an existing page already has (shortened is fine), refs the footnote
#         ids that sentence carries; no supporting sentence with a footnote: evidence inferred, no refs (drawn dashed).
#     other_versions: {parts: [...], flows: [...]}        parts and flows the basis version does not have; same
#         shape (flows without view), `versions` required; their part ids are not in parts or rows.
#     counters: {<status name>: {ref, member, note?}}     the line that defines each status name; every entry used by
#         a part or a bad_queries step, every counter of a basis part or step listed (other_versions parts are
#         exempt: their names are defined in other versions, see the part's refs). note (optional): what is not
#         read about how the name relates to that line.
#     cases: [{id, title, report, steps: [{part, text, evidence, refs?}], outcome?: {text, evidence, refs?, title?},
#              signals?: [signal id, ...]}]
#         a known case: the parts it passes in order, each step taken from the `report` page (under docs/) with that
#         sentence's footnotes; outcome.title is the label shown before the outcome (default 結果).
#         steps[].also / outcome.also (optional): [{text, evidence, refs?}] when one sentence mixes evidence levels:
#         the main text keeps what was observed, `also` holds the mechanism or the estimate, each with its own level.
#   cites: [id, ...] (parts, flows, bad_queries steps and spreads): ids of this card's mechanisms or failure_modes;
#     the sentence restates that item and leans on its evidence. An item has either evidence (+ refs) or cites.
#   also (parts, bad_queries steps and spreads, usage, silent_failures): [{text, evidence, refs?, tested_by?,
#     missing?}]: evidence tested needs tested_by (gates E1 / E2), inferred needs missing (what is not known).
#     cases keep the older shape (no tested_by / missing required).
#   An arrow A → B means: kind handoff, A hands its data or work to B; kind blocks, B is affected when A stalls, runs
#   out or is held. Without kind the text says which.
#   Where a signal belongs, one of two forms per card (never both):
#     signals[].part: one part per signal; with `map` every signal needs one;
#     map.parts[].signals: a signal may sit on several parts, and signals that belong to no part (exporter and
#       monitoring-side signals) are allowed.
#   silent_failures[].part, blind_spots[].part: the part the item belongs to. Evidence follows EVIDENCE; only
#   inferred may go without refs.
MAP_KEYS = {"basis", "views", "rows", "parts", "flows", "other_versions", "counters", "cases", "page", "queries_page",
            "monitor_page"}
MAP_VIEW_KEYS = {"id", "title"}
MAP_ROW_KEYS = {"id", "title", "parts"}
MAP_PART_KEYS = {"id", "name", "anchor", "title", "text", "scope", "when", "params", "counters", "signals", "evidence",
                 "refs", "cites", "also", "versions"}
MAP_FLOW_KEYS = {"from", "to", "to_name", "kind", "view", "text", "evidence", "refs", "cites", "versions"}
MAP_CASE_KEYS = {"id", "title", "report", "steps", "outcome", "signals"}
MAP_STEP_KEYS = {"part", "text", "evidence", "refs", "also"}
MAP_ALSO_KEYS = {"text", "evidence", "refs", "tested_by", "missing"}
MAP_OUTCOME_KEYS = {"text", "evidence", "refs", "title", "also"}
MAP_COUNTER_KEYS = {"ref", "member", "note"}
MAP_EXTERNAL = "external"
MAP_SCOPES = {"per-connection": "每條連線一份", "per-statement": "每個語句一份", "shared": "所有連線共用", "os": "作業系統"}
MAP_FLOW_KINDS = {"handoff": "交給對方", "blocks": "from 卡住、用完或被佔住時 to 受影響"}


def _unknown(x: dict, allowed: set, at: str) -> list[str]:
    return [f"{at} 不認得 {k!r}（只有 {'、'.join(sorted(allowed))}）" for k in x if k not in allowed]


def _text(x: dict, k: str, at: str, errors: list[str]) -> None:
    if not isinstance(x.get(k), str) or not x[k].strip():
        errors.append(f"{at} 缺少 {k}")


def _opt_text(x: dict, keys, at: str, errors: list[str]) -> None:
    for k in keys:
        if k in x and not (isinstance(x[k], str) and x[k].strip()):
            errors.append(f"{at} {k} 要是非空字串")


def _str_list(x: dict, k: str, at: str, errors: list[str]) -> list[str]:
    """An optional non-empty list of strings; [] when absent or malformed (the error is recorded)."""
    if k not in x:
        return []
    v = x[k]
    if not isinstance(v, list) or not v or not all(isinstance(s, str) and s for s in v):
        errors.append(f"{at} {k} 要是非空的字串清單")
        return []
    errors += [f"{at} {k} 的 {s!r} 重複" for s in dict.fromkeys(v) if v.count(s) > 1]
    return v


def _page_anchors(path: str) -> set[str]:
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return set()
    return set(re.findall(r"\{[^}\n]*#([A-Za-z0-9_:.-]+)[^}\n]*\}", text)) | set(re.findall(r'\bid="([^"]+)"', text))


def citable_ids(card: dict) -> set[str]:
    """What `cites` may name: this card's mechanism and failure-mode ids."""
    return {x.get("id") for f in ("mechanisms", "failure_modes") for x in card.get(f) or [] if isinstance(x, dict)}


def _claim(x: dict, at: str, all_refs: dict, citable: set, errors: list[str], need_missing: bool = True) -> None:
    """evidence (+ refs, + missing when inferred) or cites, never both."""
    if "cites" in x:
        c = x["cites"]
        if "evidence" in x or "refs" in x:
            errors.append(f"{at} evidence＋refs 與 cites 二選一")
        if not isinstance(c, list) or not c or not all(isinstance(i, str) for i in c):
            errors.append(f"{at} cites 要是非空的 id 清單（這張卡的 mechanisms 或 failure_modes）")
        else:
            errors += [f"{at} cites 的 {i!r} 不是這張卡 mechanisms 或 failure_modes 的 id" for i in c if i not in citable]
        if "missing" in x:
            errors.append(f"{at} missing 只用在 evidence: inferred")
        return
    _evidence_refs(x, at, all_refs, errors)
    if "missing" in x:
        if x.get("evidence") != "inferred":
            errors.append(f"{at} missing 只用在 evidence: inferred")
        elif not (isinstance(x["missing"], str) and x["missing"].strip()):
            errors.append(f"{at} missing 要是非空字串（缺什麼依據）")
    elif need_missing and x.get("evidence") == "inferred":
        errors.append(f"{at} evidence: inferred 要有 missing（缺什麼依據）")


def _claim_entry(a: dict, aat: str, all_refs: dict, citable: set, errors: list[str]) -> None:
    """text + evidence / refs / tested_by / missing (or cites): the strict `also` rules for one entry."""
    _text(a, "text", aat, errors)
    _claim(a, aat, all_refs, citable, errors)
    if a.get("evidence") == "tested" and "tested_by" not in a:
        errors.append(f"{aat} evidence: tested 要有 tested_by（實驗 ref#假設 id）")


def _entry_list(x: dict, k: str, at: str, errors: list[str]) -> list[dict]:
    v = x[k]
    if not isinstance(v, list) or not v or not all(isinstance(a, dict) for a in v):
        errors.append(f"{at} {k} 要是非空清單，每筆是對應表")
        return []
    return v


USAGE_AFTER_KINDS = {"setting": "設定有沒有生效", "trips": "上限有沒有在被觸發", "effect": "既有的訊號會怎麼變"}
USAGE_AFTER_KEYS = {"kind", "signal", "none", "counters", "metrics"} | MAP_ALSO_KEYS | {"cites"}
USAGE_QUERY_KEYS = {"query", "effect"} | MAP_ALSO_KEYS | {"cites"}


def _check_usage_after(u: dict, at: str, card: dict, all_refs: dict, errors: list[str]) -> None:
    """usage[].after (field notes above check_mechanisms)."""
    if "after" not in u:
        return
    sig_ids = {s.get("id") for s in card.get("signals") or [] if isinstance(s, dict)}
    citable = citable_ids(card)
    order = list(USAGE_AFTER_KINDS)
    last = 0
    for k, a in enumerate(_entry_list(u, "after", at, errors)):
        aat = f"{at}.after[{k}]"
        errors += _unknown(a, USAGE_AFTER_KEYS, aat)
        kind = a.get("kind")
        if kind not in USAGE_AFTER_KINDS:
            errors.append(f"{aat} kind 只能是 {'、'.join(USAGE_AFTER_KINDS)}")
        else:
            if order.index(kind) < last:
                errors.append(f"{aat} 順序要是 {' → '.join(USAGE_AFTER_KINDS)}（{kind} 排在後面的種類之後）")
            last = max(last, order.index(kind))
        if "none" in a and a["none"] is not True:
            errors.append(f"{aat} none 只能是 true")
        none = a.get("none") is True
        has_sig = "signal" in a
        if has_sig and not (isinstance(a["signal"], str) and a["signal"] in sig_ids):
            errors.append(f"{aat} signal {a.get('signal')!r} 不在這張卡")
        _str_list(a, "counters", aat, errors)
        metrics = _str_list(a, "metrics", aat, errors)
        if kind == "trips":
            if has_sig == none:
                errors.append(f"{aat} kind: trips 要恰好有 signal 或 none: true 其中之一")
            if not u.get("bounds"):
                errors.append(f"{aat} kind: trips 只用在有 bounds 的用法（沒有上限就沒有東西會被觸發）")
        elif kind == "effect":
            if not has_sig:
                errors.append(f"{aat} kind: effect 要有 signal")
            if "none" in a:
                errors.append(f"{aat} kind: effect 不能有 none")
        elif kind == "setting":
            if has_sig:
                errors.append(f"{aat} kind: setting 不能有 signal")
            if bool(metrics or "metrics" in a) == none:
                errors.append(f"{aat} kind: setting 要恰好有 metrics 或 none: true 其中之一")
        _claim_entry(a, aat, all_refs, citable, errors)


def _check_usage_queries(u: dict, at: str, card: dict, all_refs: dict, errors: list[str]) -> None:
    """usage[].queries (field notes above check_mechanisms)."""
    if "queries" not in u:
        return
    qids = {q.get("id") for q in card.get("bad_queries") or [] if isinstance(q, dict) and q.get("id")}
    citable = citable_ids(card)
    seen: set = set()
    for k, a in enumerate(_entry_list(u, "queries", at, errors)):
        aat = f"{at}.queries[{k}]"
        errors += _unknown(a, USAGE_QUERY_KEYS, aat)
        q = a.get("query")
        if not isinstance(q, str) or q not in qids:
            errors.append(f"{aat} query {q!r} 不是這張卡 bad_queries 的 id")
        elif q in seen:
            errors.append(f"{aat} query {q!r} 重複")
        seen.add(q)
        _text(a, "effect", aat, errors)
        _claim_entry(a, aat, all_refs, citable, errors)


def _check_also(x: dict, at: str, all_refs: dict, errors: list[str], strict: bool = True) -> None:
    """`also`: strict (every place except map.cases) needs tested_by on tested and missing on inferred."""
    if "also" not in x:
        return
    also = x["also"]
    if not isinstance(also, list) or not also or not all(isinstance(a, dict) for a in also):
        errors.append(f"{at} also 要是非空清單，每筆 {{text, evidence, refs}}")
        return
    for k, a in enumerate(also):
        aat = f"{at}.also[{k}]"
        errors += _unknown(a, MAP_ALSO_KEYS if strict else {"text", "evidence", "refs"}, aat)
        _text(a, "text", aat, errors)
        _claim(a, aat, all_refs, set(), errors, need_missing=strict)
        if strict and a.get("evidence") == "tested" and "tested_by" not in a:
            errors.append(f"{aat} evidence: tested 要有 tested_by（實驗 ref#假設 id）")


def _check_counters(x: dict, at: str, defined: dict | None, errors: list[str]) -> list[str]:
    names = _str_list(x, "counters", at, errors)
    if defined is not None:
        errors += [f"{at} counters 的 {n!r} 在 map.counters 沒有定義行" for n in names if n not in defined]
    return names


def _check_signal_ids(x: dict, at: str, sig_ids: set, errors: list[str]) -> None:
    errors += [f"{at} signals 的 {s!r} 不在這張卡" for s in _str_list(x, "signals", at, errors) if s not in sig_ids]


def _check_part(p: dict, pat: str, ctx: dict, errors: list[str]) -> None:
    errors += _unknown(p, MAP_PART_KEYS, pat)
    _text(p, "name", pat, errors)
    _opt_text(p, ("title", "text", "when"), pat, errors)
    if "anchor" in p:
        if not ctx["arch"]:
            errors.append(f"{pat} 有 anchor，但卡片沒有 architecture 頁")
        elif not isinstance(p["anchor"], str) or p["anchor"] not in ctx["anchors"]:
            errors.append(f"{pat} anchor {p['anchor']!r} 不在 docs/{ctx['arch']}（要有 {{#{p['anchor']}}}）")
    if "scope" in p and p["scope"] not in MAP_SCOPES:
        errors.append(f"{pat} scope 只能是 {'、'.join(MAP_SCOPES)}")
    _str_list(p, "params", pat, errors)
    ctx["used_counters"].update(_check_counters(p, pat, ctx["counters"] if not ctx.get("other") else None, errors))
    _check_signal_ids(p, pat, ctx["sig_ids"], errors)
    if any(k in p for k in ("evidence", "refs", "cites")) or "text" in p:
        if "text" in p and not any(k in p for k in ("evidence", "cites")):
            errors.append(f"{pat} 有 text 就要有 evidence（＋refs）或 cites")
        else:
            _claim(p, pat, ctx["refs"], ctx["citable"], errors)
    _check_also(p, pat, ctx["refs"], errors)
    errors += [f"{pat} {e}" for e in check_versions_field(p, ctx["refs"])]


def _check_flow(f: dict, fat: str, ends: set, ctx: dict, errors: list[str]) -> tuple:
    errors += _unknown(f, MAP_FLOW_KEYS, fat)
    if f.get("from") not in ends:
        errors.append(f"{fat} from {f.get('from')!r} 不是 map.parts 的 id")
    if f.get("to") == MAP_EXTERNAL:
        _text(f, "to_name", fat, errors)
    else:
        if f.get("to") not in ends:
            errors.append(f"{fat} to {f.get('to')!r} 不是 map.parts 的 id，也不是 {MAP_EXTERNAL}")
        if "to_name" in f:
            errors.append(f"{fat} to_name 只用在 to: {MAP_EXTERNAL}")
    if f.get("from") == f.get("to"):
        errors.append(f"{fat} from 和 to 相同")
    if "kind" in f and f["kind"] not in MAP_FLOW_KINDS:
        errors.append(f"{fat} kind 只能是 {'、'.join(MAP_FLOW_KINDS)}")
    _text(f, "text", fat, errors)
    _claim(f, fat, ctx["refs"], ctx["citable"], errors, need_missing=False)
    errors += [f"{fat} {e}" for e in check_versions_field(f, ctx["refs"])]
    return f.get("from"), f.get("to"), f.get("to_name"), f.get("kind")


def _check_rows(rows: list[dict], part_ids: set, ov_ids: set, at: str, errors: list[str],
                allowed: set = MAP_ROW_KEYS) -> None:
    """map.rows: titles, no empty row (blanks are `~`), every part in exactly one row."""
    seen_in_row: dict[str, int] = {}
    for i, r in enumerate(rows):
        rat = f"{at}.rows[{r.get('id', i)}]"
        errors += _unknown(r, allowed, rat)
        _text(r, "title", rat, errors)
        _opt_text(r, ("label",), rat, errors)
        rp = r.get("parts")
        if not isinstance(rp, list) or not [x for x in rp if x is not None]:
            errors.append(f"{rat} parts 要是非空的 part id 清單（空位寫 ~）")
            continue
        for pid in rp:
            if pid is None:   # a blank cell
                continue
            if pid in ov_ids:
                errors.append(f"{rat} parts 的 {pid!r} 是 other_versions 的元件，不放進 rows")
            elif pid not in part_ids:
                errors.append(f"{rat} parts 的 {pid!r} 不是 map.parts 的 id")
            seen_in_row[pid] = seen_in_row.get(pid, 0) + 1
    for pid in sorted(part_ids):
        if seen_in_row.get(pid, 0) != 1:
            errors.append(f"{at}: part {pid!r} 要剛好出現在一列（目前 {seen_in_row.get(pid, 0)} 次）")


def check_component_map(card: dict, all_refs: dict, root: str = ROOT) -> list[str]:
    """Shape of `map` and of the `part` fields (see the notes above)."""
    where = card.get("_path", card.get("id", "?"))
    errors: list[str] = []
    m = card.get("map")
    tagged = [(f, i, x) for f in ("signals", "silent_failures", "blind_spots")
              for i, x in enumerate(card.get(f) or []) if isinstance(x, dict) and "part" in x]
    if m is None:
        errors += [f"{where}: {f}[{x.get('id', i)}] 有 part，但卡片沒有 map" for f, i, x in tagged]
        return errors
    if not isinstance(m, dict):
        return [f"{where}: map 要是對應表（rows、parts、flows、cases）"]
    at = f"{where}: map"
    errors += _unknown(m, MAP_KEYS, at)
    if "basis" in m and not (isinstance(m["basis"], str) and parse_version(m["basis"])):
        errors.append(f"{at}.basis 要是版本字串（例如 \"MariaDB 11.4.13\"）")
    for k in ("rows", "parts"):
        if not isinstance(m.get(k), list) or not m[k]:
            errors.append(f"{at}.{k} 要是非空清單")
    for k in ("flows", "cases", "views"):
        if k in m and not isinstance(m[k], list):
            errors.append(f"{at}.{k} 要是清單")

    def dicts(v):
        return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []
    plist, rows, flows, cases = dicts(m.get("parts")), dicts(m.get("rows")), dicts(m.get("flows")), dicts(m.get("cases"))
    views = dicts(m.get("views"))
    ov = m.get("other_versions")
    if ov is not None and (not isinstance(ov, dict) or set(ov) - {"parts", "flows"}):
        errors.append(f"{at}.other_versions 要是 {{parts, flows}}")
        ov = {}
    ov = ov or {}
    ov_parts, ov_flows = dicts(ov.get("parts")), dicts(ov.get("flows"))
    counters = m.get("counters")
    if counters is not None and not isinstance(counters, dict):
        errors.append(f"{at}.counters 要是對應表（status 名稱 → {{ref, member}}）")
        counters = {}
    part_ids = _ids(plist, f"{at}.parts", errors)
    ov_ids = _ids(ov_parts, f"{at}.other_versions.parts", errors) if ov_parts else set()
    if MAP_EXTERNAL in part_ids | ov_ids:
        errors.append(f"{at}.parts 的 id 不能是 {MAP_EXTERNAL}（保留給行程外的終點）")
    errors += [f"{at}.other_versions.parts 的 {p!r} 和 map.parts 重複" for p in sorted(ov_ids & part_ids)]
    _ids(rows, f"{at}.rows", errors)
    _ids(cases, f"{at}.cases", errors)
    view_ids = _ids(views, f"{at}.views", errors) if "views" in m else set()
    for i, v in enumerate(views):
        errors += _unknown(v, MAP_VIEW_KEYS, f"{at}.views[{v.get('id', i)}]")
        _text(v, "title", f"{at}.views[{v.get('id', i)}]", errors)
    arch = (card.get("architecture") or "").partition("#")[0]
    sig_ids = {s.get("id") for s in card.get("signals") or [] if isinstance(s, dict)}
    ctx = {"arch": arch, "anchors": _page_anchors(os.path.join(root, "docs", arch)) if arch else set(),
           "refs": all_refs, "citable": citable_ids(card), "sig_ids": sig_ids,
           "counters": counters if counters is not None else {}, "used_counters": set()}
    for i, p in enumerate(plist):
        _check_part(p, f"{at}.parts[{p.get('id', i)}]", ctx, errors)
    for i, p in enumerate(ov_parts):
        pat = f"{at}.other_versions.parts[{p.get('id', i)}]"
        _check_part(p, pat, dict(ctx, other=True), errors)
        if "versions" not in p:
            errors.append(f"{pat} 要有 versions（哪些版本才有）")
    _check_rows(rows, part_ids, ov_ids, at, errors)
    pairs = set()
    per_view: dict[str, int] = {}
    for i, f in enumerate(flows):
        fat = f"{at}.flows[{i}]"
        key = _check_flow(f, fat, part_ids, ctx, errors)
        if key in pairs:
            errors.append(f"{fat} 同一條線重複（{f.get('from')} → {f.get('to_name') or f.get('to')}）")
        pairs.add(key)
        if view_ids and f.get("to") == MAP_EXTERNAL:
            errors.append(f"{fat} map 有 views 時不能用 to: {MAP_EXTERNAL}（分 view 的畫法沒有行程外的終點）")
        if "view" in f:
            if not view_ids:
                errors.append(f"{fat} 有 view，但 map 沒有 views")
            elif f["view"] not in view_ids:
                errors.append(f"{fat} view {f['view']!r} 不是 map.views 的 id")
            else:
                per_view[f["view"]] = per_view.get(f["view"], 0) + 1
        elif view_ids:
            errors.append(f"{fat} map 有 views，每條線都要有 view")
    errors += [f"{at}.views[{v}] 沒有任何一條線" for v in sorted(view_ids) if not per_view.get(v)]
    for i, f in enumerate(ov_flows):
        fat = f"{at}.other_versions.flows[{i}]"
        key = _check_flow(f, fat, part_ids | ov_ids, ctx, errors)
        if key in pairs:
            errors.append(f"{fat} 同一條線重複（{f.get('from')} → {f.get('to')}）")
        pairs.add(key)
        if "versions" not in f:
            errors.append(f"{fat} 要有 versions（哪些版本才有）")
        if "view" in f:
            errors.append(f"{fat} other_versions 的線不用 view")
    for i, c in enumerate(cases):
        cat = f"{at}.cases[{c.get('id', i)}]"
        errors += _unknown(c, MAP_CASE_KEYS, cat)
        _text(c, "title", cat, errors)
        rep = c.get("report")
        if not isinstance(rep, str) or not rep.endswith(".md") or not os.path.exists(os.path.join(root, "docs", rep)):
            errors.append(f"{cat} report {rep!r} 不是 docs/ 底下存在的頁面")
        steps = c.get("steps")
        if not isinstance(steps, list) or not steps:
            errors.append(f"{cat} steps 要是非空清單")
            steps = []
        for n, st in enumerate(steps, 1):
            sat = f"{cat}.steps[{n}]"
            if not isinstance(st, dict):
                errors.append(f"{sat} 要是對應表")
                continue
            errors += _unknown(st, MAP_STEP_KEYS, sat)
            if st.get("part") not in part_ids:
                errors.append(f"{sat} part {st.get('part')!r} 不是 map.parts 的 id")
            _text(st, "text", sat, errors)
            _evidence_refs(st, sat, all_refs, errors)
            _check_also(st, sat, all_refs, errors, strict=False)
        if "outcome" in c:
            oc = c["outcome"]
            if not isinstance(oc, dict):
                errors.append(f"{cat}.outcome 要是對應表")
            else:
                errors += _unknown(oc, MAP_OUTCOME_KEYS, f"{cat}.outcome")
                _text(oc, "text", f"{cat}.outcome", errors)
                if "title" in oc:
                    _text(oc, "title", f"{cat}.outcome", errors)
                _evidence_refs(oc, f"{cat}.outcome", all_refs, errors)
                _check_also(oc, f"{cat}.outcome", all_refs, errors, strict=False)
        sigs = c.get("signals")
        if sigs is not None:
            if not isinstance(sigs, list) or not all(isinstance(s, str) for s in sigs):
                errors.append(f"{cat} signals 要是訊號 id 清單")
            else:
                errors += [f"{cat} signals 的 {s!r} 不在這張卡" for s in sigs if s not in sig_ids]
    # map.counters: every entry defined by an existing ref and used by a part or a bad_queries step
    for q in card.get("bad_queries") or []:
        for st in (q.get("steps") if isinstance(q, dict) else None) or []:
            if isinstance(st, dict) and isinstance(st.get("counters"), list):
                ctx["used_counters"].update(x for x in st["counters"] if isinstance(x, str))
    ctx["used_counters"].update(monitor_step_counters(card))
    for name, d in (counters or {}).items():
        cat = f"{at}.counters[{name}]"
        if not isinstance(d, dict):
            errors.append(f"{cat} 要是 {{ref, member}}")
            continue
        errors += _unknown(d, MAP_COUNTER_KEYS, cat)
        if d.get("ref") not in all_refs:
            errors.append(f"{cat} ref {d.get('ref')!r} 不存在")
        _text(d, "member", cat, errors)
        _opt_text(d, ("note",), cat, errors)
        if name not in ctx["used_counters"]:
            errors.append(f"{cat} 沒有任何元件或 bad_queries 的步驟用到")
    # map.page / map.queries_page: existing pages that carry the markers
    marker_pages = {}
    for k in ("page", "queries_page", "monitor_page"):
        if k not in m:
            continue
        pg = m[k]
        if not isinstance(pg, str) or not pg.endswith(".md") or not os.path.exists(os.path.join(root, "docs", pg)):
            errors.append(f"{at}.{k} {pg!r} 不是 docs/ 底下存在的頁面")
        else:
            marker_pages[k] = pg

    def has_marker(pg: str, kind: str) -> bool:
        try:
            with open(os.path.join(root, "docs", pg), encoding="utf-8") as fh:
                text = fh.read()
        except OSError:
            return False
        return re.search(rf"^<!-- {kind}: {re.escape(str(card.get('id')))} -->$", text, re.M) is not None
    if "page" in marker_pages:
        errors += [f"{at}.page {marker_pages['page']} 要有 <!-- {kind}: {card.get('id')} -->"
                   for kind in ("component-map", "component-map-parts") if not has_marker(marker_pages["page"], kind)]
    if any(isinstance(q, dict) and q.get("steps") for q in card.get("bad_queries") or []):
        qkey = "queries_page" if "queries_page" in m else "page" if "page" in m else None
        qp = marker_pages.get(qkey) if qkey else arch   # an invalid page is reported above
        if qp and not has_marker(qp, "component-map-queries"):
            errors.append(f"{at}: bad_queries 有 steps，{qp} 要有 <!-- component-map-queries: {card.get('id')} -->")
    if card.get("monitor_queries"):
        mkey = "monitor_page" if "monitor_page" in m else "page" if "page" in m else None
        mp = marker_pages.get(mkey) if mkey else arch
        if mp and not has_marker(mp, "component-map-monitor"):
            errors.append(f"{at}: 有 monitor_queries，{mp} 要有 <!-- component-map-monitor: {card.get('id')} -->")
    # where signals belong: signals[].part or map.parts[].signals, one form per card
    on_parts = any("signals" in p for p in plist)
    sig_tagged = [x for f, _, x in tagged if f == "signals"]
    if on_parts and sig_tagged:
        errors.append(f"{where}: 訊號的元件只能用一種寫法：signals[].part 或 map.parts[].signals，不能混用")
    for f, i, x in tagged:
        if x["part"] not in part_ids:
            errors.append(f"{where}: {f}[{x.get('id', i)}] part {x['part']!r} 不是 map.parts 的 id")
    if not on_parts:
        errors += [f"{where}#{s.get('id')}: 卡片有 map，每個訊號都要有 part"
                   for s in card.get("signals") or [] if isinstance(s, dict) and "part" not in s]
    return errors


# System maps (catalog/systems/*.yaml; docs/contributing.md#system-map, drawn by tools/component_map.py): several
# cards drawn in one picture, one row per process. Not the `map` of any card.
#   id: vm-system                     kebab-case; not a card id, not another system's id (the page markers use it)
#   name: VictoriaMetrics 系統        the picture's title
#   members: [card id, ...]           the cards drawn (catalog/components or catalog/targets)
#   map:
#     basis: "VictoriaMetrics v1.155.0"   optional: the version the lines are based on
#     page: architecture/<x>.md            required: the page with component-map and component-map-parts
#     views: [{id, title}]                 required: every flow names one, every view has a flow
#     rows: [{id, title, label?, parts}]   as on a card (`~` keeps a cell empty, every part in exactly one row);
#                                          label: the short name the picture's band shows when the title is too
#                                          long for the band header (lines into the tops of the boxes keep clear of it)
#     parts: [{id, name, title?, card, anchor?, signals?, silent_failures?, blind_spots?}]
#         card: the member card the part belongs to; anchor: a {#anchor} on that card's architecture page;
#         signals / silent_failures / blind_spots: ids in that card (silent_failures[].id, blind_spots[].id).
#         Every signal of every member card sits on at least one part; silent failures and blind spots may not.
#       or {id, name, title?, external: true}: an end outside the processes (a target, Alertmanager), a box in a
#         row like any other part, never a link; flows name it by its id (no `to: external` / `to_name`).
#     flows: [{from, to, kind, view, text, evidence, refs?}]  as on a card; both ends are part ids.
#   No cites, counters, cases, other_versions, queries_page, and no part text / scope / when / params.
SYSTEM_KEYS = {"id", "name", "members", "map", "_path"}
SYSTEM_MAP_KEYS = {"basis", "page", "views", "rows", "parts", "flows"}
SYSTEM_ROW_KEYS = MAP_ROW_KEYS | {"label"}
SYSTEM_PART_KEYS = {"id", "name", "title", "card", "anchor", "signals", "silent_failures", "blind_spots", "external"}
SYSTEM_EXTERNAL_KEYS = {"id", "name", "title", "external"}
SYSTEM_FLOW_KEYS = {"from", "to", "kind", "view", "text", "evidence", "refs"}
SYSTEM_ITEM_LISTS = (("signals", "signals"), ("silent_failures", "silent_failures"), ("blind_spots", "blind_spots"))


def check_item_ids(card: dict) -> list[str]:
    """silent_failures[].id (optional, kebab-case, unique in the card) and no id shared by silent_failures and
    blind_spots (blind_spots[].id themselves are checked in check_mechanisms). Handles only: no page shows them."""
    where = card.get("_path", card.get("id", "?"))
    errors: list[str] = []
    sf = _ids([x for x in card.get("silent_failures") or [] if isinstance(x, dict) and "id" in x],
              f"{where}: silent_failures（有 id 的）", errors)
    bl = {b.get("id") for b in card.get("blind_spots") or [] if isinstance(b, dict) and "id" in b}
    errors += [f"{where}: silent_failures 與 blind_spots 都用了 id {x!r}" for x in sorted(sf & bl)]
    return errors


def check_system_map(system: dict, cards: dict, all_refs: dict, root: str = ROOT) -> list[str]:
    """Shape of one system map (see the notes above). cards: {card id: card}."""
    where = system.get("_path", system.get("id", "?"))
    errors: list[str] = []
    errors += _unknown(system, SYSTEM_KEYS, f"{where}:")
    sid = system.get("id")
    if not isinstance(sid, str) or not ID_RE.match(sid):
        errors.append(f"{where}: id 要是 kebab-case")
    elif sid in cards:
        errors.append(f"{where}: id {sid!r} 和卡片 id 相同（頁面上的標記分不出來）")
    _text(system, "name", f"{where}:", errors)
    members = system.get("members")
    if not isinstance(members, list) or not members or not all(isinstance(x, str) for x in members):
        errors.append(f"{where}: members 要是非空的卡片 id 清單")
        members = []
    errors += [f"{where}: members 的 {x!r} 不是卡片" for x in members if x not in cards]
    errors += [f"{where}: members 的 {x!r} 重複" for x in dict.fromkeys(members) if members.count(x) > 1]
    member_cards = {x: cards[x] for x in members if x in cards}
    m = system.get("map")
    if not isinstance(m, dict):
        return errors + [f"{where}: map 要是對應表（page、views、rows、parts、flows）"]
    at = f"{where}: map"
    errors += _unknown(m, SYSTEM_MAP_KEYS, at)
    if "basis" in m and not (isinstance(m["basis"], str) and parse_version(m["basis"])):
        errors.append(f"{at}.basis 要是版本字串（例如 \"VictoriaMetrics v1.155.0\"）")
    for k in ("views", "rows", "parts", "flows"):
        if not isinstance(m.get(k), list) or not m[k]:
            errors.append(f"{at}.{k} 要是非空清單")

    def dicts(v):
        return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []
    views, rows, plist, flows = dicts(m.get("views")), dicts(m.get("rows")), dicts(m.get("parts")), dicts(m.get("flows"))
    view_ids = _ids(views, f"{at}.views", errors)
    for i, v in enumerate(views):
        errors += _unknown(v, MAP_VIEW_KEYS, f"{at}.views[{v.get('id', i)}]")
        _text(v, "title", f"{at}.views[{v.get('id', i)}]", errors)
    part_ids = _ids(plist, f"{at}.parts", errors)
    if MAP_EXTERNAL in part_ids:
        errors.append(f"{at}.parts 的 id 不能是 {MAP_EXTERNAL}（行程外的端點用 external: true）")
    on_parts: dict[str, set] = {x: set() for x in member_cards}
    for i, p in enumerate(plist):
        pat = f"{at}.parts[{p.get('id', i)}]"
        _text(p, "name", pat, errors)
        _opt_text(p, ("title",), pat, errors)
        if "external" in p:
            if p["external"] is not True:
                errors.append(f"{pat} external 只能是 true")
            errors += [f"{pat} 是 external，不能有 {k}（行程外的端點只有 id、name、title）"
                       for k in p if k in SYSTEM_PART_KEYS - SYSTEM_EXTERNAL_KEYS]
            errors += _unknown(p, SYSTEM_PART_KEYS, pat)
            continue
        errors += _unknown(p, SYSTEM_PART_KEYS, pat)
        cid = p.get("card")
        if cid not in members:
            errors.append(f"{pat} card {cid!r} 不在 members（不是行程外的端點時要寫屬於哪張成員卡）")
            continue
        card = member_cards.get(cid)
        if card is None:
            continue
        if "anchor" in p:
            arch = (card.get("architecture") or "").partition("#")[0]
            if not arch:
                errors.append(f"{pat} 有 anchor，但卡片 {cid} 沒有 architecture 頁")
            elif not isinstance(p["anchor"], str) or p["anchor"] not in _page_anchors(os.path.join(root, "docs", arch)):
                errors.append(f"{pat} anchor {p['anchor']!r} 不在 docs/{arch}（要有 {{#{p['anchor']}}}）")
        for k, field in SYSTEM_ITEM_LISTS:
            known = {x.get("id") for x in card.get(field) or [] if isinstance(x, dict) and x.get("id")}
            ids = _str_list(p, k, pat, errors)
            errors += [f"{pat} {k} 的 {x!r} 不是卡片 {cid} 的 {field} id" for x in ids if x not in known]
            if k == "signals":
                on_parts[cid] |= set(ids)
    for cid, card in member_cards.items():
        errors += [f"{at}: 訊號 {cid}#{s.get('id')} 沒有掛在任何 part 上（每張成員卡的每個訊號都要掛）"
                   for s in card.get("signals") or [] if isinstance(s, dict) and s.get("id") not in on_parts[cid]]
    _check_rows(rows, part_ids, set(), at, errors, SYSTEM_ROW_KEYS)
    ctx = {"refs": all_refs, "citable": set()}
    pairs = set()
    per_view: dict[str, int] = {}
    for i, f in enumerate(flows):
        fat = f"{at}.flows[{i}]"
        errors += _unknown(f, SYSTEM_FLOW_KEYS, fat)
        if f.get("to") == MAP_EXTERNAL or f.get("from") == MAP_EXTERNAL or "to_name" in f:
            errors.append(f"{fat} 系統地圖不用 {MAP_EXTERNAL}／to_name：行程外的端點是 external: true 的 part，寫它的 id")
        key = _check_flow({k: v for k, v in f.items() if k in MAP_FLOW_KEYS - {"to_name"}}, fat, part_ids, ctx, errors)
        if key in pairs:
            errors.append(f"{fat} 同一條線重複（{f.get('from')} → {f.get('to')}，{f.get('kind')}）")
        pairs.add(key)
        if f.get("view") not in view_ids:
            errors.append(f"{fat} view {f.get('view')!r} 不是 map.views 的 id（每條線都要有 view）")
        else:
            per_view[f["view"]] = per_view.get(f["view"], 0) + 1
    errors += [f"{at}.views[{v}] 沒有任何一條線" for v in sorted(view_ids) if not per_view.get(v)]
    pg = m.get("page")
    if not isinstance(pg, str) or not pg.endswith(".md") or not os.path.exists(os.path.join(root, "docs", pg)):
        errors.append(f"{at}.page {pg!r} 不是 docs/ 底下存在的頁面")
    else:
        with open(os.path.join(root, "docs", pg), encoding="utf-8") as fh:
            text = fh.read()
        errors += [f"{at}.page {pg} 要有 <!-- {kind}: {sid} -->" for kind in ("component-map", "component-map-parts")
                   if re.search(rf"^<!-- {kind}: {re.escape(str(sid))} -->$", text, re.M) is None]
    return errors


def check_systems(systems: list[dict], cards: dict, all_refs: dict, root: str = ROOT) -> list[str]:
    """Every system map, and no two systems with the same id."""
    errors: list[str] = []
    seen: set = set()
    for s in systems:
        errors += check_system_map(s, cards, all_refs, root)
        if s.get("id") in seen:
            errors.append(f"{s.get('_path', '?')}: id {s.get('id')!r} 和另一個系統地圖重複")
        seen.add(s.get("id"))
    return errors


# Optional fields on bad_queries[] (the existing {case, signals, visible, not_visible, refs} stay required):
#   id (kebab-case, unique in the card), definition (what counts as this kind of query), order_note (how sure the
#   order of the steps is), continues (ids of other bad_queries this one leads into),
#   steps: [{part, text, counters?, signals?, evidence | cites, refs?, missing?, also?, versions?}] in order;
#       part is a map.parts id when the card has `map`, free text otherwise; counters need a map.counters line when
#       the card has `map`; inferred needs missing.
#       steps[].metrics (optional): exporter metric names for the step's counters; only on a step that has an `also`
#       with evidence tested (the names were seen in an experiment).
#       On a card without `map`, every steps[].counters name needs a line in the top-level `counters` (below).
#   spreads: [{via, to, text, evidence | cites, refs?, missing?, tested_by?, also?}] who else is affected: via a part
#       (map.parts id when the card has `map`), to a part id or a short phrase. A spread that is itself tested has
#       tested_by (gates E1 / E2: refs name the experiment).
#   variants: [{name, text, evidence | cites, refs?, missing?, tested_by?, also?}] other shapes of the same load
#       (e.g. the same writes inside a multi-document transaction); same rules as a step, without part.
#   With steps, signals may be [] (the steps reach no signal of the card); visible then says only counters move.
#   failure_modes: [{id, why}] (only on a query with an id) the failure modes this kind of query causes, or is one
#       side of the cause of: id of this card's failure_modes (no duplicates), why one sentence on when and which
#       side. Only links where the query is the cause: the page lists the usage items of the failure mode under the
#       query, so a link by shared effect alone would bring items that do not apply.
# Optional top-level card fields that go with bad_queries:
#   counters: {<status name>: {ref, member?, note?}}  only on a card without `map` (a card with `map` uses
#       map.counters): the line that defines each name used by bad_queries[].steps[].counters; ref exists, every
#       entry used; note says what is not read about how the name relates to that line.
#   not_covered_queries: [{id, title, text, evidence, refs}]  situations studied but not written up as a kind of
#       query, and why. id kebab-case, unique; title and text non-empty; evidence and refs as everywhere.
BQ_KEYS = {"id", "case", "definition", "signals", "visible", "not_visible", "refs", "steps", "variants", "spreads",
           "continues", "order_note", "failure_modes"}
BQ_MODE_KEYS = {"id", "why"}
BQ_STEP_KEYS = {"part", "text", "counters", "metrics", "signals", "evidence", "refs", "cites", "missing", "also",
                "versions"}
BQ_SPREAD_KEYS = {"via", "to", "text", "evidence", "refs", "cites", "missing", "tested_by", "also"}
BQ_VARIANT_KEYS = {"name", "text", "evidence", "refs", "cites", "missing", "tested_by", "also"}
TOP_COUNTER_KEYS = {"ref", "member", "note"}
NOT_COVERED_KEYS = {"id", "title", "text", "evidence", "refs"}


def _check_path_entries(q: dict, k: str, keys: set, at: str, ctx: dict, all_refs: dict, errors: list[str]) -> set[str]:
    """One list of a path through the parts: bad_queries[].steps / variants / spreads, monitor_queries[].steps.
    ctx: parts (map.parts ids, or None on a card without map: part is free text), counters (the defined names),
    sig_ids, citable, steps_need_tested_by (monitor_queries: a tested step needs tested_by, which a bad_queries step
    cannot carry). Returns the counter names the steps use."""
    used: set[str] = set()
    if not isinstance(q[k], list) or not q[k] or not all(isinstance(x, dict) for x in q[k]):
        errors.append(f"{at} {k} 要是非空清單")
        return used
    part_ids = ctx["parts"]
    for n, x in enumerate(q[k], 1):
        xat = f"{at}.{k}[{n}]"
        errors += _unknown(x, keys, xat)
        _text(x, "text", xat, errors)
        ends = {"steps": ("part",), "variants": ("name",), "spreads": ("via",)}[k]
        for e in ends:
            if k == "variants":
                _text(x, e, xat, errors)
                continue
            if part_ids is not None:
                if x.get(e) not in part_ids:
                    errors.append(f"{xat} {e} {x.get(e)!r} 不是 map.parts 的 id")
            else:
                _text(x, e, xat, errors)
        if k == "spreads":
            _text(x, "to", xat, errors)
        elif k == "steps":
            used.update(_check_counters(x, xat, ctx["counters"], errors))
            _check_signal_ids(x, xat, ctx["sig_ids"], errors)
            errors += [f"{xat} {e}" for e in check_versions_field(x, all_refs)]
            if _str_list(x, "metrics", xat, errors) and not any(
                    isinstance(a, dict) and a.get("evidence") == "tested" for a in x.get("also") or []):
                errors.append(f"{xat} metrics 只用在有 evidence: tested 的 also 的步驟（名稱要在實驗看到）")
        if (k != "steps" or ctx.get("steps_need_tested_by")) and x.get("evidence") == "tested" and "tested_by" not in x:
            errors.append(f"{xat} evidence: tested 要有 tested_by（實驗 ref#假設 id）")
        _claim(x, xat, all_refs, ctx["citable"], errors)
        _check_also(x, xat, all_refs, errors)
    return used


def check_bad_queries(card: dict, all_refs: dict) -> list[str]:
    """Shape of bad_queries (see the notes above)."""
    where = card.get("_path", card.get("id", "?"))
    errors: list[str] = []
    bqs = [q for q in card.get("bad_queries") or [] if isinstance(q, dict)]
    sig_ids = {s.get("id") for s in card.get("signals", []) if isinstance(s, dict)}
    m = card.get("map") if isinstance(card.get("map"), dict) else None
    part_ids = {p.get("id") for p in (m or {}).get("parts") or [] if isinstance(p, dict)} if m else None
    top = card.get("counters")
    if m is not None:
        defined = m.get("counters") or {}
        if top is not None:
            errors.append(f"{where}: counters（最上層）只用在沒有 map 的卡片；有 map 的寫在 map.counters")
    elif top is not None and not isinstance(top, dict):
        errors.append(f"{where}: counters 要是對應表（名稱 → {{ref, member?, note?}}）")
        defined = {}
    else:
        defined = top or {}
    used: set[str] = set()
    citable = citable_ids(card)
    mode_ids = {f.get("id") for f in card.get("failure_modes") or [] if isinstance(f, dict)}
    with_id = [q for q in bqs if "id" in q]
    ids = _ids(with_id, f"{where}: bad_queries（有 id 的）", errors) if with_id else set()
    for i, q in enumerate(bqs):
        at = f"{where}: bad_queries[{q.get('id', i)}]"
        errors += _unknown(q, BQ_KEYS, at)
        for f in ("case", "visible", "not_visible", "refs"):
            if not q.get(f):
                errors.append(f"{at} 缺少 {f}")
        sigs = q.get("signals")
        if not isinstance(sigs, list) or (not sigs and not q.get("steps")):
            errors.append(f"{at} 缺少 signals（只有帶 steps 的才可以是 []，這時 visible 寫明只有計數）")
        for sid in sigs or []:
            if sid not in sig_ids:
                errors.append(f"{at} 訊號 {sid!r} 不在這張卡")
        for r in q.get("refs") or []:
            if r not in all_refs:
                errors.append(f"{at} refs {r!r} 不存在")
        _opt_text(q, ("definition", "order_note"), at, errors)
        if "failure_modes" in q:
            if "id" not in q:
                errors.append(f"{at} failure_modes 只用在有 id 的查詢")
            fseen: set = set()
            for n, f in enumerate(_entry_list(q, "failure_modes", at, errors)):
                fat = f"{at}.failure_modes[{n}]"
                errors += _unknown(f, BQ_MODE_KEYS, fat)
                fid = f.get("id")
                if not isinstance(fid, str) or fid not in mode_ids:
                    errors.append(f"{fat} id {fid!r} 不是這張卡 failure_modes 的 id")
                elif fid in fseen:
                    errors.append(f"{fat} id {fid!r} 重複")
                fseen.add(fid)
                _text(f, "why", fat, errors)
        for c in _str_list(q, "continues", at, errors):
            if c == q.get("id"):
                errors.append(f"{at} continues 不能指自己")
            elif c not in ids:
                errors.append(f"{at} continues 的 {c!r} 不是這張卡 bad_queries 的 id")
        for k, keys in (("steps", BQ_STEP_KEYS), ("variants", BQ_VARIANT_KEYS), ("spreads", BQ_SPREAD_KEYS)):
            if k in q:
                used.update(_check_path_entries(q, k, keys, at, {"parts": part_ids, "counters": defined,
                                                                 "sig_ids": sig_ids, "citable": citable}, all_refs, errors))
    used.update(monitor_step_counters(card))
    if m is None and isinstance(top, dict):
        for name, d in top.items():
            cat = f"{where}: counters[{name}]"
            if not isinstance(d, dict):
                errors.append(f"{cat} 要是 {{ref, member?, note?}}")
                continue
            errors += _unknown(d, TOP_COUNTER_KEYS, cat)
            if d.get("ref") not in all_refs:
                errors.append(f"{cat} ref {d.get('ref')!r} 不存在")
            _opt_text(d, ("member", "note"), cat, errors)
            if name not in used:
                errors.append(f"{cat} 沒有任何 bad_queries 的步驟用到")
    return errors


def check_not_covered_queries(card: dict, all_refs: dict) -> list[str]:
    """Shape of not_covered_queries (see the notes above check_bad_queries)."""
    where = card.get("_path", card.get("id", "?"))
    if "not_covered_queries" not in card:
        return []
    items = card["not_covered_queries"]
    if not isinstance(items, list) or not items or not all(isinstance(x, dict) for x in items):
        return [f"{where}: not_covered_queries 要是非空清單，每筆 {{id, title, text, evidence, refs}}"]
    errors: list[str] = []
    _ids(items, f"{where}: not_covered_queries", errors)
    for i, x in enumerate(items):
        at = f"{where}: not_covered_queries[{x.get('id', i)}]"
        errors += _unknown(x, NOT_COVERED_KEYS, at)
        _text(x, "title", at, errors)
        _text(x, "text", at, errors)
        _evidence_refs(x, at, all_refs, errors)
    return errors


# Optional top-level card field monitor_queries (docs/contributing.md#monitor-queries, drawn by tools/component_map.py
# at the component-map-monitor marker): what the exporter's queries read inside the database. One entry per collector,
# or per group of collectors that send the same kind of SQL and read the same place.
#   id: kebab-case, unique in the card (page anchor #mq-<id>)
#   collectors: [name, ...]   mysqld_exporter collector names (the collect[] names); a name is in one entry only
#   default: true / false     whether the collector runs without a flag
#   sends: {text, evidence, refs, missing?, tested_by?}   what one scrape sends (the SQL, how many, one per what)
#   work: {by, text, evidence, refs, missing?, tested_by?, also?}   what the database's work to answer grows with
#   series: {by, text, ...same as work}                             what the number of series grows with
#       by: non-empty list of MONITOR_BY keys, no duplicates; `fixed` never with another value
#   holds: [{part, text, evidence, refs, missing?, tested_by?}]   locks taken on the way that other work also takes;
#       [] when there are none. part: a map.parts id (card with map; it must also be a step), free text otherwise
#   steps: [{part, text, counters?, metrics?, signals?, evidence | cites, refs?, missing?, tested_by?, also?,
#            versions?}]   the parts read, in order; the bad_queries step rules (shared check), and a tested step needs
#       tested_by. Required unless on_basis.state is fails or absent.
#   order_note: optional text, how sure the order of the steps is (as on bad_queries)
#   on_basis: {state, text, evidence, refs, missing?, tested_by?, also?}   the result on the card's map.basis version;
#       state one of MONITOR_STATES (empty: text says which setting turns the rows on)
#   placement / placement_why: optional, one of MONITOR_PLACEMENTS and the sentence why; one needs the other
# Every claim follows _claim (inferred needs missing, only inferred may go without refs) and tested needs tested_by.
MONITOR_BY = {"connections": "連線數", "tables": "表的數量", "transactions": "交易數", "accounts": "帳號數",
              "buffers": "performance_schema 緩衝的大小", "files": "檔案數", "channels": "複寫通道或 worker 數",
              "statements": "不同語句的種類數", "schemas": "schema 數", "fixed": "固定"}
MONITOR_STATES = {"ok": "有資料", "empty": "成功但沒有列", "fails": "語句失敗", "absent": "預設安裝沒有"}
MONITOR_PLACEMENTS = {"main": "留在主要的 job", "slow": "移到間隔較長的 job", "on-demand": "平常不開，要查時才開"}
MQ_KEYS = {"id", "collectors", "default", "sends", "work", "series", "holds", "steps", "order_note", "on_basis",
           "placement", "placement_why"}
MQ_REQUIRED = ("id", "collectors", "default", "sends", "work", "series", "holds", "on_basis")
MQ_CLAIM_KEYS = {"text", "evidence", "refs", "missing", "tested_by"}
MQ_SCALE_KEYS = MQ_CLAIM_KEYS | {"by", "also"}
MQ_HOLD_KEYS = MQ_CLAIM_KEYS | {"part"}
MQ_BASIS_KEYS = MQ_CLAIM_KEYS | {"state", "also"}
MQ_STEP_KEYS = BQ_STEP_KEYS | {"tested_by"}


def monitor_items(card: dict) -> list[dict]:
    return [q for q in card.get("monitor_queries") or [] if isinstance(q, dict)]


def monitor_step_counters(card: dict) -> set[str]:
    """Counter names the monitor_queries steps use (they count as used in map.counters / the top-level counters)."""
    return {c for q in monitor_items(card) for st in q.get("steps") or [] if isinstance(st, dict)
            for c in (st.get("counters") if isinstance(st.get("counters"), list) else []) if isinstance(c, str)}


def _check_mq_claim(x, keys: set, at: str, all_refs: dict, errors: list[str]) -> bool:
    if not isinstance(x, dict):
        errors.append(f"{at} 要是對應表（text、evidence、refs）")
        return False
    errors += _unknown(x, keys, at)
    _claim_entry(x, at, all_refs, set(), errors)
    if "also" in keys:
        _check_also(x, at, all_refs, errors)
    return True


def check_monitor_queries(card: dict, all_refs: dict) -> list[str]:
    """Shape of monitor_queries (see the notes above)."""
    if "monitor_queries" not in card:
        return []
    where = card.get("_path", card.get("id", "?"))
    items = card["monitor_queries"]
    if not isinstance(items, list) or not items or not all(isinstance(x, dict) for x in items):
        return [f"{where}: monitor_queries 要是非空清單，每筆是對應表"]
    errors: list[str] = []
    _ids(items, f"{where}: monitor_queries", errors)
    m = card.get("map") if isinstance(card.get("map"), dict) else None
    part_ids = {p.get("id") for p in m.get("parts") or [] if isinstance(p, dict)} if m else None
    top = card.get("counters")
    defined = (m.get("counters") or {}) if m else (top if isinstance(top, dict) else {})
    ctx = {"parts": part_ids, "counters": defined, "citable": citable_ids(card), "steps_need_tested_by": True,
           "sig_ids": {s.get("id") for s in card.get("signals") or [] if isinstance(s, dict)}}
    owner: dict[str, str] = {}
    for i, q in enumerate(items):
        at = f"{where}: monitor_queries[{q.get('id', i)}]"
        errors += _unknown(q, MQ_KEYS, at)
        errors += [f"{at} 缺少 {k}" for k in MQ_REQUIRED if k not in q]
        for c in _str_list(q, "collectors", at, errors):
            if c in owner and owner[c] != q.get("id"):
                errors.append(f"{at} collector {c!r} 已經在 {owner[c]}（一個名稱只能在一個項目）")
            owner.setdefault(c, q.get("id"))
        if "default" in q and not isinstance(q["default"], bool):
            errors.append(f"{at} default 要是 true 或 false")
        if "sends" in q:
            _check_mq_claim(q["sends"], MQ_CLAIM_KEYS, f"{at}.sends", all_refs, errors)
        for k in ("work", "series"):
            if k in q and _check_mq_claim(q[k], MQ_SCALE_KEYS, f"{at}.{k}", all_refs, errors):
                by = q[k].get("by")
                if not isinstance(by, list) or not by:
                    errors.append(f"{at}.{k} by 要是非空清單（{'、'.join(MONITOR_BY)}）")
                    continue
                errors += [f"{at}.{k} by 的 {b!r} 不在允許的值（{'、'.join(MONITOR_BY)}）" for b in by if b not in MONITOR_BY]
                errors += [f"{at}.{k} by 的 {b!r} 重複" for b in dict.fromkeys(by) if by.count(b) > 1]
                if "fixed" in by and len(set(by)) > 1:
                    errors.append(f"{at}.{k} by 有 fixed 就不能再有別的值")
        basis = q.get("on_basis")
        state = basis.get("state") if isinstance(basis, dict) else None
        if "on_basis" in q and _check_mq_claim(basis, MQ_BASIS_KEYS, f"{at}.on_basis", all_refs, errors):
            if state not in MONITOR_STATES:
                errors.append(f"{at}.on_basis state 只能是 {'、'.join(MONITOR_STATES)}")
        if "steps" in q:
            _check_path_entries(q, "steps", MQ_STEP_KEYS, at, ctx, all_refs, errors)
        elif state not in ("fails", "absent"):
            errors.append(f"{at} 缺少 steps（只有 on_basis.state 是 fails 或 absent 時可以沒有）")
        step_parts = {st.get("part") for st in q.get("steps") or [] if isinstance(st, dict)}
        holds = q.get("holds")
        if "holds" in q and not (isinstance(holds, list) and all(isinstance(h, dict) for h in holds)):
            errors.append(f"{at} holds 要是清單（沒有就寫 []），每筆 {{part, text, evidence, refs}}")
            holds = []
        for n, h in enumerate(holds or [], 1):
            hat = f"{at}.holds[{n}]"
            _check_mq_claim(h, MQ_HOLD_KEYS, hat, all_refs, errors)
            if part_ids is not None:
                if h.get("part") not in part_ids:
                    errors.append(f"{hat} part {h.get('part')!r} 不是 map.parts 的 id")
                elif h.get("part") not in step_parts:
                    errors.append(f"{hat} part {h.get('part')!r} 不在這個項目的 steps（拿那裡的鎖就要經過那裡）")
            else:
                _text(h, "part", hat, errors)
        _opt_text(q, ("order_note", "placement_why"), at, errors)
        if "placement" in q:
            if q["placement"] not in MONITOR_PLACEMENTS:
                errors.append(f"{at} placement 只能是 {'、'.join(MONITOR_PLACEMENTS)}")
            if "placement_why" not in q:
                errors.append(f"{at} 有 placement 就要有 placement_why")
        elif "placement_why" in q:
            errors.append(f"{at} placement_why 只用在有 placement 時")
    return errors


# P2 harness (piloted on the MariaDB card and its two labs).
# Optional field on an experiment ref (catalog/refs.yaml, refs.d/*.yaml):
#   hypotheses: [{id, claim, versions, method, expect: {appear?, disappear?}, result, limits?}]
#       what one scenario of the experiment set out to show: claim (the statement), versions (what it ran on, e.g.
#       "MariaDB 11.4.13"), method (which scenario, how), expect.appear / expect.disappear (the metrics or states that
#       should show up or vanish), result (pass / fail / inconclusive: was that seen), limits (what it does not show).
# Optional field on any card item with evidence: tested (signal, usage, silent_failure, failure_mode ...):
#   tested_by: ["<experiment ref key>#<hypothesis id>", ...]
# Gates, applied to items that have tested_by (the others are counted by check_trace.py as G7):
#   E1  the item is `tested`, each entry names an existing hypothesis of an experiment ref that is also in the item's
#       refs, and every named hypothesis has result pass.
#   E2  versions overlap: when the card has versions_checked, at least one named hypothesis ran on one of them (an
#       entry of versions_checked starts with the hypothesis version, so "MariaDB 11.4.13" matches
#       "MariaDB 11.4.13（lab 與原始碼參考）" and a MySQL-only run does not back a MariaDB card); when the item has a
#       `versions` range, at least one hypothesis version is inside it.
HYPOTHESIS_RESULTS = ("pass", "fail", "inconclusive")
HYPOTHESIS_KEYS = {"id", "claim", "versions", "method", "expect", "result", "limits"}


def check_hypotheses(all_refs: dict) -> list[str]:
    """Shape of `hypotheses` on experiment refs."""
    errors: list[str] = []
    for key, ref in all_refs.items():
        if not isinstance(ref, dict) or "hypotheses" not in ref:
            continue
        at = f"refs {key}"
        if ref.get("kind") != "experiment":
            errors.append(f"{at}: 只有 kind: experiment 的參考可以有 hypotheses")
        hyps = ref["hypotheses"]
        if not isinstance(hyps, list) or not hyps:
            errors.append(f"{at}: hypotheses 要是非空清單")
            continue
        _ids(hyps, f"{at}: hypotheses", errors)
        for i, h in enumerate(hyps):
            if not isinstance(h, dict):
                continue
            hat = f"{at}: hypotheses[{h.get('id', i)}]"
            errors += [f"{hat} 不認得 {k!r}" for k in h if k not in HYPOTHESIS_KEYS]
            for k in ("claim", "method"):
                if not str(h.get(k, "")).strip():
                    errors.append(f"{hat} 缺少 {k}")
            v = h.get("versions")
            if not (isinstance(v, list) and v and all(isinstance(x, str) and parse_version(x) for x in v)):
                errors.append(f"{hat} versions 要是非空的版本字串清單（例如 \"MariaDB 11.4.13\"）")
            e = h.get("expect")
            if not isinstance(e, dict) or not (e.get("appear") or e.get("disappear")) or set(e) - {"appear", "disappear"} \
                    or not all(isinstance(x, str) for k in ("appear", "disappear") for x in e.get(k) or []):
                errors.append(f"{hat} expect 要有 appear 或 disappear（字串清單：預期出現／消失的訊號）")
            if h.get("result") not in HYPOTHESIS_RESULTS:
                errors.append(f"{hat} result 只能是 {'、'.join(HYPOTHESIS_RESULTS)}")
            if "limits" in h and not (isinstance(h["limits"], str) and h["limits"].strip()):
                errors.append(f"{hat} limits 要是非空字串")
    return errors


def evidence_items(card: dict, restated: bool = True):
    """(where, item) for every dict inside a card that carries `evidence` (signals, usage, failure_modes, bad_queries
    steps / spreads / also, map parts / flows / also ...). map.cases is left out. restated=False also leaves out
    map.flows: on a card whose map restates existing pages (Prometheus) the flows carry those sentences' footnotes,
    so check_trace.py G7 does not count them as separate tested items; check_tested_by still walks them."""
    def walk(obj, where: str):
        if isinstance(obj, dict):
            if "evidence" in obj:
                yield where, obj
            for k, v in obj.items():
                if not str(k).startswith("_"):
                    yield from walk(v, f"{where}.{k}")
        elif isinstance(obj, list):
            for i, x in enumerate(obj):
                yield from walk(x, f"{where}[{x['id']}]" if isinstance(x, dict) and x.get("id") else f"{where}[{i}]")
    where = card.get("_path", card.get("id", "?"))
    yield from walk({k: v for k, v in card.items() if k not in ("evidence", "map")}, where)
    if isinstance(card.get("map"), dict):
        skip = ("cases",) if restated else ("cases", "flows")
        yield from walk({k: v for k, v in card["map"].items() if k not in skip}, f"{where}.map")


def check_tested_by(card: dict, all_refs: dict) -> list[str]:
    """Gates E1 / E2 for the card items that have `tested_by`."""
    errors: list[str] = []
    checked = [v for v in card.get("versions_checked") or [] if isinstance(v, str)]
    for where, item in evidence_items(card):
        if "tested_by" not in item:
            continue
        tb = item["tested_by"]
        if not (isinstance(tb, list) and tb and all(isinstance(x, str) and x.count("#") == 1 for x in tb)):
            errors.append(f"{where}: tested_by 要是「實驗 ref#假設 id」的非空清單")
            continue
        if item.get("evidence") != "tested":
            errors.append(f"{where}: 有 tested_by 但 evidence 不是 tested")
        versions: list[str] = []
        for entry in tb:
            key, hid = entry.split("#")
            ref = all_refs.get(key)
            hyp = next((h for h in (ref or {}).get("hypotheses") or [] if isinstance(h, dict) and h.get("id") == hid), None)
            if ref is None or ref.get("kind") != "experiment":
                errors.append(f"{where}: tested_by 的 {key!r} 不是實驗參考（E1）")
            elif key not in (item.get("refs") or []):
                errors.append(f"{where}: tested_by 的 {key!r} 要同時列在 refs（E1）")
            elif hyp is None:
                errors.append(f"{where}: tested_by 的 {entry!r}：{key} 沒有這個假設（E1）")
            elif hyp.get("result") != "pass":
                errors.append(f"{where}: tested_by 的 {entry!r} 結果是 {hyp.get('result')}，不是 pass（E1；沒有通過就降級）")
            else:
                versions += [v for v in hyp.get("versions") or [] if isinstance(v, str)]
        if not versions:
            continue
        if checked and not any(c.startswith(v) for v in versions for c in checked):
            errors.append(f"{where}: tested_by 的假設跑在 {'、'.join(versions)}，不在這張卡的 versions_checked（E2）")
        rng = item.get("versions")
        if isinstance(rng, dict) and not check_versions_field(item) and not any(version_in_range(v, rng) for v in versions):
            errors.append(f"{where}: tested_by 的假設跑在 {'、'.join(versions)}，不在這個項目的版本範圍 "
                          f"{version_range_text(rng)}（E2）")
    return errors


# Optional card field (catalog/components/*.yaml, catalog/targets/*.yaml):
#   must_ask: [{id, question, why, refs, applies_when?, answer_key?, effects?, default?}]
# Component-specific questions whose answer changes conclusions (a flag that decides whether a metric exists, an
# exporter deadline, the data latency of a ruler). tools/inventory.py asks them, ranked high, for every card present
# in the inventory. id kebab-case and unique in the card; question / why non-empty strings; refs non-empty and
# existing; applies_when (optional) a feature from tools/check_coverage.py FEATURES: only asked when the inventory
# shows that feature (e.g. a patroni job); answer_key (optional) the answers.yaml key the answer goes to
# (default facts.<card>.<id>).
# effects (optional, needs a facts.* answer_key): how the answer changes conclusions, so a given answer re-judges the
# rules and signals instead of leaving them as before:
#   effects: [{when: <value or [values]>, verdict: no_data | available, metrics: [m, ...]?, signals: [signal id, ...]?,
#              why: "..."?}]
# `when` matches the answer case-insensitively, as the whole answer or one of its words (「basic（3.5.9）」 matches basic).
# verdict no_data: rules reading those metrics (histogram _bucket/_sum/_count count as one family; an entry ending in
# `*` is a name prefix, e.g. mongodb_ss_*) are
# 「這個設定下沒有資料」 (check_metric_sources.py status setting_absent → fit_contracts.py 沒有資料, review.py detection), and
# the signals with rules become rule_no_data in check_coverage.py; available: the metrics exist (needs_input → confirmed).
# default (optional, needs a facts.* answer_key): the documented default of the setting (e.g. etcd --metrics basic,
# backed by the question's refs). Until the user answers, or after 「不知道」, tools/inventory.py applies it as an
# assumption: facts.<card>.<id> is {value: <default>, from: default, assumed: true} and the effects whose `when`
# matches it apply, labelled 「假設：預設值」 (so rules reading those metrics count as no data under the default).
MUST_ASK_KEYS = {"id", "question", "why", "refs", "applies_when", "answer_key", "effects", "default"}
EFFECT_KEYS = {"when", "verdict", "metrics", "signals", "why"}
EFFECT_VERDICTS = ("no_data", "available")
_ANSWER_KEY_RE = re.compile(r"^[a-z_][a-z0-9_]*(\.[a-z0-9_.-]+)?$")


def check_must_ask(card: dict, all_refs: dict, features: set | None = None) -> list[str]:
    """Errors for the optional `must_ask` field of a card."""
    if "must_ask" not in card:
        return []
    where = card.get("_path", card.get("id", "?"))
    ma = card["must_ask"]
    if not isinstance(ma, list) or not ma:
        return [f"{where}: must_ask 要是非空清單（[{{id, question, why, refs}}]）"]
    errors, seen = [], set()
    for i, q in enumerate(ma):
        at = f"{where}: must_ask[{i}]"
        if not isinstance(q, dict):
            errors.append(f"{at} 要是 {{id, question, why, refs}}")
            continue
        errors += [f"{at} 不認得 {k!r}（只有 {'、'.join(sorted(MUST_ASK_KEYS))}）" for k in q if k not in MUST_ASK_KEYS]
        qid = q.get("id", "")
        if not isinstance(qid, str) or not ID_RE.match(qid):
            errors.append(f"{at} id 要是 kebab-case")
        elif qid in seen:
            errors.append(f"{at} id {qid!r} 重複")
        seen.add(qid)
        for f in ("question", "why"):
            if not isinstance(q.get(f), str) or not q[f].strip():
                errors.append(f"{at} 缺少 {f}")
        refs = q.get("refs")
        if not isinstance(refs, list) or not refs or not all(isinstance(r, str) for r in refs):
            errors.append(f"{at} 要有 refs（ref key 清單）")
        else:
            errors += [f"{at} refs {r!r} 不存在" for r in refs if r not in all_refs]
        aw = q.get("applies_when")
        if aw is not None and (not isinstance(aw, str) or (features is not None and aw not in features)):
            errors.append(f"{at} applies_when 要是 check_coverage.FEATURES 裡的功能，不是 {aw!r}")
        ak = q.get("answer_key")
        if ak is not None and (not isinstance(ak, str) or not _ANSWER_KEY_RE.match(ak)):
            errors.append(f"{at} answer_key 要是 answers.yaml 的 key（例如 latency、exporter_deadline）")
        if "effects" in q:
            errors += check_effects(card, q, at)
        if "default" in q:
            d = q["default"]
            if isinstance(d, bool) or not isinstance(d, (str, int, float)) or not str(d).strip():
                errors.append(f"{at} default 要是設定的預設值（字串或數字）")
            elif ak is not None and not str(ak).startswith("facts."):
                errors.append(f"{at} default 只能用在 facts.* 的回答（answer_key {ak!r}）")
    return errors


def check_effects(card: dict, q: dict, at: str) -> list[str]:
    """Errors for must_ask[].effects (see MUST_ASK_KEYS above)."""
    eff = q.get("effects")
    if not isinstance(eff, list) or not eff:
        return [f"{at} effects 要是非空清單（[{{when, verdict, metrics|signals}}]）"]
    errors = []
    ak = q.get("answer_key")
    if ak is not None and not str(ak).startswith("facts."):
        errors.append(f"{at} effects 只能用在 facts.* 的回答（answer_key {ak!r}）")
    sids = {s.get("id") for s in card.get("signals") or []}
    for i, e in enumerate(eff):
        w = f"{at} effects[{i}]"
        if not isinstance(e, dict):
            errors.append(f"{w} 要是 {{when, verdict, metrics|signals}}")
            continue
        errors += [f"{w} 不認得 {k!r}（只有 {'、'.join(sorted(EFFECT_KEYS))}）" for k in e if k not in EFFECT_KEYS]
        wh = e.get("when")
        whs = wh if isinstance(wh, list) else [wh]
        if not whs or not all(isinstance(x, (str, int, float)) and not isinstance(x, bool) and str(x).strip() for x in whs):
            errors.append(f"{w} when 要是回答的值（字串或字串清單）")
        if e.get("verdict") not in EFFECT_VERDICTS:
            errors.append(f"{w} verdict 要是 {'／'.join(EFFECT_VERDICTS)}，不是 {e.get('verdict')!r}")
        ms, ss = e.get("metrics"), e.get("signals")
        if ms is None and ss is None:
            errors.append(f"{w} 要有 metrics 或 signals（回答影響哪些 rule／訊號）")
        if ms is not None and (not isinstance(ms, list) or not ms or not all(isinstance(m, str) and m for m in ms)):
            errors.append(f"{w} metrics 要是非空的 metric 名稱清單")
        if ss is not None:
            if not isinstance(ss, list) or not ss or not all(isinstance(x, str) for x in ss):
                errors.append(f"{w} signals 要是非空的訊號 id 清單")
            else:
                errors += [f"{w} 訊號 {x!r} 不在這張卡" for x in ss if x not in sids]
        if "why" in e and (not isinstance(e["why"], str) or not e["why"].strip()):
            errors.append(f"{w} why 要是非空字串")
    return errors


def effect_matches(when, answer) -> bool:
    """must_ask effects `when` against an answer: case-insensitive, the whole answer or one of its words."""
    if answer is None:
        return False
    a = str(answer).strip().lower()
    words = set(re.split(r"[^0-9a-z_.\-]+", a)) - {""}
    for w in (when if isinstance(when, list) else [when]):
        w = str(w).strip().lower()
        if w and (w == a or w in words):
            return True
    return False


def runbook_url(component_id: str, signal_id: str) -> str:
    return f"{SITE_URL}/components/{component_id}/#{signal_id}"


def check_metric_fields(signal: dict) -> list[str]:
    """Optional signal fields that say what full coverage needs (tools/check_coverage.py `partial`):
      key_metrics: [m, ...]          every one must be read by a rule
      metrics_any: [[a, b], [c, d]]  each group is alternatives: one of them is enough
    Every name must also be in `metrics`. Without either field every `metrics` entry is required."""
    errs = []
    metrics = set(signal.get("metrics") or [])
    if "key_metrics" in signal:
        km = signal["key_metrics"]
        if not isinstance(km, list) or not km or not all(isinstance(m, str) and m for m in km):
            errs.append("key_metrics 要是非空的 metric 名稱清單")
        else:
            errs += [f"key_metrics 的 {m} 不在 metrics 裡" for m in km if m not in metrics]
            if len(set(km)) != len(km):
                errs.append("key_metrics 有重複")
    if "metrics_any" in signal:
        ma = signal["metrics_any"]
        if not isinstance(ma, list) or not ma or not all(isinstance(g, list) and len(g) >= 2 and
                                                         all(isinstance(m, str) and m for m in g) for g in ma):
            errs.append("metrics_any 要是清單的清單，每組至少 2 個可以互相替代的 metric")
        else:
            errs += [f"metrics_any 的 {m} 不在 metrics 裡" for g in ma for m in g if m not in metrics]
            km = set(signal.get("key_metrics") or [])
            errs += [f"{m} 同時在 key_metrics 與 metrics_any（key 一定要有，不會是替代）" for g in ma for m in g if m in km]
    return errs


TARGET_MODELS = {"exporter": "required_signals", "native": "required_signals_native"}


def required_target_signals(pattern: dict, card: dict) -> list[dict]:
    """The standard questions for a target card, by its model (exporter is the default)."""
    return pattern.get(TARGET_MODELS.get(card.get("model", "exporter"), ""), []) or []


# ---------- versions ----------
# Optional signal field (catalog/targets/*.yaml):
#   versions: {min: "3.6", max: "4.0", note: "...", refs: [ver-...]}
# The signal's metrics exist only for versions v with  min <= v < max  (min inclusive, max exclusive: `max` is the
# first version that no longer has them). At least one of min / max; note and refs optional (refs must exist).
# Only for a signal that is version-bound as a whole; when one rule inside a signal is, the rule carries the
# annotation `alert_trust_min_version: "x.y"` (same comparison, inclusive) instead.
# The versions are the database / server version (MySQL, PostgreSQL, etcd...), not the exporter's.
VERSION_KEYS = {"min", "max", "note", "refs"}
RULE_MIN_VERSION = "alert_trust_min_version"
_VERSION_RE = re.compile(r"(\d+(?:\.\d+)*)")


def parse_version(v) -> tuple[int, ...] | None:
    """"8.4.13", "v3.6.16", "2024.2.3.0", "26.8.3.1", "11.4.13-MariaDB", "PostgreSQL 16.4" -> int tuple;
    None when there is no number (unknown, empty, None)."""
    if v is None or isinstance(v, bool):
        return None
    m = _VERSION_RE.search(str(v).strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def compare_versions(a, b) -> int:
    """-1 / 0 / 1; missing trailing parts count as 0 ("3.6" == "3.6.0", "3.6" < "3.6.16")."""
    pa, pb = parse_version(a), parse_version(b)
    if pa is None or pb is None:
        raise ValueError(f"版本無法比較：{a!r}、{b!r}")
    n = max(len(pa), len(pb))
    pa, pb = pa + (0,) * (n - len(pa)), pb + (0,) * (n - len(pb))
    return (pa > pb) - (pa < pb)


def version_in_range(v, versions: dict) -> bool | None:
    """True / False for a known version, None when the version cannot be parsed."""
    if parse_version(v) is None:
        return None
    if versions.get("min") is not None and compare_versions(v, versions["min"]) < 0:
        return False
    if versions.get("max") is not None and compare_versions(v, versions["max"]) >= 0:
        return False
    return True


def version_range_text(versions: dict) -> str:
    """'≥ 3.6', '< 4.0', '≥ 3.6、< 4.0'."""
    parts = []
    if versions.get("min") is not None:
        parts.append(f"≥ {versions['min']}")
    if versions.get("max") is not None:
        parts.append(f"< {versions['max']}")
    return "、".join(parts)


def check_versions_field(signal: dict, refs: dict | None = None) -> list[str]:
    """Shape of `versions` on a signal; refs must exist when `refs` (the loaded refs) is given."""
    if "versions" not in signal:
        return []
    v = signal["versions"]
    if not isinstance(v, dict):
        return ["versions 要是 {min, max, note, refs}"]
    errs = [f"versions 不認得 {k!r}（只有 min、max、note、refs）" for k in v if k not in VERSION_KEYS]
    if v.get("min") is None and v.get("max") is None:
        errs.append("versions 至少要有 min 或 max")
    for k in ("min", "max"):
        if v.get(k) is not None and (not isinstance(v[k], str) or parse_version(v[k]) is None):
            errs.append(f"versions.{k} 要是加引號的版本字串（例如 \"3.6\"），不是 {v[k]!r}")
    if not errs and v.get("min") is not None and v.get("max") is not None and compare_versions(v["min"], v["max"]) >= 0:
        errs.append("versions.min 要小於 max（max 不含）")
    if "note" in v and not (isinstance(v["note"], str) and v["note"].strip()):
        errs.append("versions.note 要是非空字串")
    if "refs" in v:
        if not isinstance(v["refs"], list) or not all(isinstance(r, str) for r in v["refs"]):
            errs.append("versions.refs 要是 ref key 清單")
        elif refs is not None:
            errs += [f"versions.refs 裡的 {r} 不存在" for r in v["refs"] if r not in refs]
    return errs
