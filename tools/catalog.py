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
    for s in card.get("signals", []):
        sec = s.get("section")
        if sec is None:
            missing += 1
        elif sec not in SECTIONS:
            errors.append(f"{where}#{s.get('id')}: section 要是 {'、'.join(SECTIONS)} 之一")
    sig_ids = {s.get("id") for s in card.get("signals", [])}
    for i, q in enumerate(card.get("bad_queries") or []):
        at = f"{where}: bad_queries[{i}]"
        for f in ("case", "signals", "visible", "not_visible", "refs"):
            if not q.get(f):
                errors.append(f"{at} 缺少 {f}")
        for sid in q.get("signals") or []:
            if sid not in sig_ids:
                errors.append(f"{at} 訊號 {sid!r} 不在這張卡")
        for r in q.get("refs") or []:
            if r not in all_refs:
                errors.append(f"{at} refs {r!r} 不存在")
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


def _check_usage_consequence(u: dict, at: str, mode_ids: set, errors: list[str]) -> None:
    """usage[].if_not / prevents / related / side (see the field notes above)."""
    if "if_not" in u and not (isinstance(u["if_not"], str) and u["if_not"].strip()):
        errors.append(f"{at} if_not 要是非空字串")
    lists = {}
    for k in ("prevents", "related"):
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
#     rows:  [{id, title, parts: [part id, ...]}]        top to bottom; parts left to right; every part in exactly one row
#     parts: [{id, name, anchor?}]                        anchor: a `{#anchor}` on the card's `architecture` page
#     flows: [{from, to, to_name?, text, evidence, refs?}]
#         one line between two parts. `to: external` with `to_name` is an end outside the component (drawn as a box
#         that is not a link and is not a part). text must be a sentence an existing page already has (shortened is
#         fine), refs the footnote ids that sentence carries; no supporting sentence with a footnote: evidence
#         inferred, no refs (drawn dashed).
#     cases: [{id, title, report, steps: [{part, text, evidence, refs?}], outcome?: {text, evidence, refs?, title?},
#              signals?: [signal id, ...]}]
#         a known case: the parts it passes in order, each step taken from the `report` page (under docs/) with that
#         sentence's footnotes; outcome.title is the label shown before the outcome (default 結果).
#         steps[].also / outcome.also (optional): [{text, evidence, refs?}] when one sentence mixes evidence levels:
#         the main text keeps what was observed, `also` holds the mechanism or the estimate, each with its own level.
#   An arrow A → B means: A hands its data or work to B, or B is affected when A stalls or fails; the text says which.
#   signals[].part, silent_failures[].part, blind_spots[].part: the part the item belongs to. With `map`, every signal
#   needs one. Evidence follows EVIDENCE; only inferred may go without refs.
MAP_KEYS = {"rows", "parts", "flows", "cases"}
MAP_ROW_KEYS = {"id", "title", "parts"}
MAP_PART_KEYS = {"id", "name", "anchor"}
MAP_FLOW_KEYS = {"from", "to", "to_name", "text", "evidence", "refs"}
MAP_CASE_KEYS = {"id", "title", "report", "steps", "outcome", "signals"}
MAP_STEP_KEYS = {"part", "text", "evidence", "refs", "also"}
MAP_ALSO_KEYS = {"text", "evidence", "refs"}
MAP_OUTCOME_KEYS = {"text", "evidence", "refs", "title", "also"}
MAP_EXTERNAL = "external"


def _unknown(x: dict, allowed: set, at: str) -> list[str]:
    return [f"{at} 不認得 {k!r}（只有 {'、'.join(sorted(allowed))}）" for k in x if k not in allowed]


def _text(x: dict, k: str, at: str, errors: list[str]) -> None:
    if not isinstance(x.get(k), str) or not x[k].strip():
        errors.append(f"{at} 缺少 {k}")


def _page_anchors(path: str) -> set[str]:
    try:
        text = open(path, encoding="utf-8").read()
    except OSError:
        return set()
    return set(re.findall(r"\{[^}\n]*#([A-Za-z0-9_:.-]+)[^}\n]*\}", text)) | set(re.findall(r'\bid="([^"]+)"', text))


def _check_also(x: dict, at: str, all_refs: dict, errors: list[str]) -> None:
    if "also" not in x:
        return
    also = x["also"]
    if not isinstance(also, list) or not also or not all(isinstance(a, dict) for a in also):
        errors.append(f"{at} also 要是非空清單，每筆 {{text, evidence, refs}}")
        return
    for k, a in enumerate(also):
        aat = f"{at}.also[{k}]"
        errors += _unknown(a, MAP_ALSO_KEYS, aat)
        _text(a, "text", aat, errors)
        _evidence_refs(a, aat, all_refs, errors)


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
    for k in ("rows", "parts"):
        if not isinstance(m.get(k), list) or not m[k]:
            errors.append(f"{at}.{k} 要是非空清單")
    for k in ("flows", "cases"):
        if k in m and not isinstance(m[k], list):
            errors.append(f"{at}.{k} 要是清單")
    plist = [p for p in m.get("parts") or [] if isinstance(p, dict)] if isinstance(m.get("parts"), list) else []
    rows = [r for r in m.get("rows") or [] if isinstance(r, dict)] if isinstance(m.get("rows"), list) else []
    flows = [f for f in m.get("flows") or [] if isinstance(f, dict)] if isinstance(m.get("flows"), list) else []
    cases = [c for c in m.get("cases") or [] if isinstance(c, dict)] if isinstance(m.get("cases"), list) else []
    part_ids = _ids(plist, f"{at}.parts", errors)
    if MAP_EXTERNAL in part_ids:
        errors.append(f"{at}.parts 的 id 不能是 {MAP_EXTERNAL}（保留給行程外的終點）")
    _ids(rows, f"{at}.rows", errors)
    _ids(cases, f"{at}.cases", errors)
    arch = (card.get("architecture") or "").partition("#")[0]
    anchors = _page_anchors(os.path.join(root, "docs", arch)) if arch else set()
    for i, p in enumerate(plist):
        pat = f"{at}.parts[{p.get('id', i)}]"
        errors += _unknown(p, MAP_PART_KEYS, pat)
        _text(p, "name", pat, errors)
        if "anchor" in p:
            if not arch:
                errors.append(f"{pat} 有 anchor，但卡片沒有 architecture 頁")
            elif not isinstance(p["anchor"], str) or p["anchor"] not in anchors:
                errors.append(f"{pat} anchor {p['anchor']!r} 不在 docs/{arch}（要有 {{#{p['anchor']}}}）")
    seen_in_row: dict[str, int] = {}
    for i, r in enumerate(rows):
        rat = f"{at}.rows[{r.get('id', i)}]"
        errors += _unknown(r, MAP_ROW_KEYS, rat)
        _text(r, "title", rat, errors)
        rp = r.get("parts")
        if not isinstance(rp, list) or not rp:
            errors.append(f"{rat} parts 要是非空的 part id 清單")
            continue
        for pid in rp:
            if pid not in part_ids:
                errors.append(f"{rat} parts 的 {pid!r} 不是 map.parts 的 id")
            seen_in_row[pid] = seen_in_row.get(pid, 0) + 1
    for pid in sorted(part_ids):
        if seen_in_row.get(pid, 0) != 1:
            errors.append(f"{at}: part {pid!r} 要剛好出現在一列（目前 {seen_in_row.get(pid, 0)} 次）")
    pairs = set()
    for i, f in enumerate(flows):
        fat = f"{at}.flows[{i}]"
        errors += _unknown(f, MAP_FLOW_KEYS, fat)
        if f.get("from") not in part_ids:
            errors.append(f"{fat} from {f.get('from')!r} 不是 map.parts 的 id")
        if f.get("to") == MAP_EXTERNAL:
            _text(f, "to_name", fat, errors)
        else:
            if f.get("to") not in part_ids:
                errors.append(f"{fat} to {f.get('to')!r} 不是 map.parts 的 id，也不是 {MAP_EXTERNAL}")
            if "to_name" in f:
                errors.append(f"{fat} to_name 只用在 to: {MAP_EXTERNAL}")
        if f.get("from") == f.get("to"):
            errors.append(f"{fat} from 和 to 相同")
        key = (f.get("from"), f.get("to"), f.get("to_name"))
        if key in pairs:
            errors.append(f"{fat} 同一條線重複（{f.get('from')} → {f.get('to_name') or f.get('to')}）")
        pairs.add(key)
        _text(f, "text", fat, errors)
        _evidence_refs(f, fat, all_refs, errors)
    sig_ids = {s.get("id") for s in card.get("signals") or [] if isinstance(s, dict)}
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
            _check_also(st, sat, all_refs, errors)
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
                _check_also(oc, f"{cat}.outcome", all_refs, errors)
        sigs = c.get("signals")
        if sigs is not None:
            if not isinstance(sigs, list) or not all(isinstance(s, str) for s in sigs):
                errors.append(f"{cat} signals 要是訊號 id 清單")
            else:
                errors += [f"{cat} signals 的 {s!r} 不在這張卡" for s in sigs if s not in sig_ids]
    for f, i, x in tagged:
        if x["part"] not in part_ids:
            errors.append(f"{where}: {f}[{x.get('id', i)}] part {x['part']!r} 不是 map.parts 的 id")
    errors += [f"{where}#{s.get('id')}: 卡片有 map，每個訊號都要有 part"
               for s in card.get("signals") or [] if isinstance(s, dict) and "part" not in s]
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


def evidence_items(card: dict):
    """(where, item) for every dict inside a card that carries `evidence` (signals, usage, failure_modes ...).
    `map` is left out: its flows and case steps restate sentences of existing pages and carry those sentences'
    footnotes, so they are not separate tested items (no tested_by, not counted by G7)."""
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
    yield from walk({k: v for k, v in card.items() if k not in ("evidence", "map")}, card.get("_path", card.get("id", "?")))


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
