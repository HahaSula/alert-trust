#!/usr/bin/env python3
"""Read one rule file a user gave into rule documents. Every tool that reads a user's rule files goes through here.

  docs, results = load(files)        # docs: [{"groups": [...], "source": {...}}], one per rule document

Recognised shapes (docs/tools/rule-review.md#k8s-objects):

  plain rule file                       top-level `groups` (unchanged behaviour)
  multi-document YAML (`---`)           each document on its own; empty documents skipped (helm template output)
  kind PrometheusRule                   spec.groups   (apiVersion monitoring.coreos.com/*)
  kind VMRule                           spec.groups   (apiVersion operator.victoriametrics.com/*)
  kind List, or any *List with items    each item, recursively (items of a typed list may lack kind: the list's)
  kind ConfigMap                        each `data` value that parses as a rule file with `groups`
  anything else                         not a rule object: skipped and counted (kind -> count)

source = {file, doc (0-based document index), kind, api_version, namespace, name, labels, path (where the groups
sit inside the document, e.g. ["items", 2, "spec"]), key (ConfigMap data key)}; kind is None for a plain document.

Field names: at prometheus-operator v0.95.2 and VictoriaMetrics operator v0.76.0 the group and rule fields of
PrometheusRule / VMRule have the same JSON names as the rule files the tools read (interval, query_offset,
eval_offset, eval_delay, eval_alignment, for, keep_firing_for, ...), so FIELD_ALIASES is empty; a name that differs
in a later release goes there and is renamed while reading.
"""
from __future__ import annotations

import sys
from collections import Counter

import yaml

import catalog as C

RULE_KINDS = {"PrometheusRule": "monitoring.coreos.com/", "VMRule": "operator.victoriametrics.com/"}
RULER_OF_KIND = {"PrometheusRule": "prometheus", "VMRule": "vmalert"}
# {kind: {"group": {crd_name: rule_file_name}, "rule": {...}}}; empty at the pinned tags (see the module docstring)
FIELD_ALIASES: dict[str, dict[str, dict[str, str]]] = {"PrometheusRule": {"group": {}, "rule": {}},
                                                      "VMRule": {"group": {}, "rule": {}}}

_WARNED: set[str] = set()


def _loader(strict: bool):
    return C._StrictLoader if strict else yaml.SafeLoader


def _rename(groups: list, kind: str | None) -> list:
    al = FIELD_ALIASES.get(kind or "") or {}
    if not (al.get("group") or al.get("rule")):
        return groups
    out = []
    for g in groups:
        if not isinstance(g, dict):
            out.append(g)
            continue
        g = {al["group"].get(k, k): v for k, v in g.items()}
        if isinstance(g.get("rules"), list):
            g["rules"] = [{al["rule"].get(k, k): v for k, v in r.items()} if isinstance(r, dict) else r for r in g["rules"]]
        out.append(g)
    return out


def _groups(container: dict) -> list:
    g = container.get("groups")
    return g if isinstance(g, list) else []


def _walk(obj, res: dict, doc_i: int, path: list, strict: bool, inherit: tuple[str | None, str | None] = (None, None)):
    if not isinstance(obj, dict):
        return
    kind = obj.get("kind") or inherit[0]
    api = str(obj.get("apiVersion") or inherit[1] or "")
    src = {"file": res["file"], "doc": doc_i, "kind": kind, "api_version": api or None}
    if not kind:
        res["seen_keys"].update(str(k) for k in obj)
        if "groups" in obj:
            res["docs"].append({"groups": _groups(obj), "source": dict(src, path=list(path))})
        return
    meta = obj.get("metadata") if isinstance(obj.get("metadata"), dict) else {}
    src.update({"namespace": meta.get("namespace"), "name": meta.get("name"), "labels": dict(meta.get("labels") or {})})
    if kind in RULE_KINDS and api.startswith(RULE_KINDS[kind]):
        res["kinds"][kind] += 1
        spec = obj.get("spec") if isinstance(obj.get("spec"), dict) else {}
        res["docs"].append({"groups": _rename(_groups(spec), kind), "source": dict(src, path=list(path) + ["spec"])})
        return
    if (kind == "List" or kind.endswith("List")) and isinstance(obj.get("items"), list):
        item_kind = kind[:-4] if kind != "List" else None
        for i, it in enumerate(obj["items"]):
            _walk(it, res, doc_i, list(path) + ["items", i], strict, (item_kind, api if item_kind else None))
        return
    if kind == "ConfigMap" and api in ("v1", ""):
        found = 0
        for key, val in (obj.get("data") or {}).items():
            if not isinstance(val, str):
                continue
            try:
                parsed = yaml.load(val, Loader=_loader(strict))  # noqa: S506 - SafeLoader subclass
            except (yaml.YAMLError, ValueError):
                continue
            if isinstance(parsed, dict) and isinstance(parsed.get("groups"), list):
                found += 1
                res["docs"].append({"groups": parsed["groups"], "source": dict(src, path=list(path) + ["data"], key=key)})
        if found:
            res["kinds"][kind] += 1
            return
        label = "ConfigMap（只有 binaryData，沒有讀）" if obj.get("binaryData") and not obj.get("data") else "ConfigMap"
        res["skipped"][label] += 1
        return
    res["skipped"][kind if kind not in RULE_KINDS else f"{kind}（apiVersion {api or '—'}）"] += 1


def read(path: str, strict: bool = True) -> dict:
    """{file, docs: [{groups, source}], skipped: Counter(kind), kinds: Counter(rule kind), seen_keys: Counter,
    n_docs}. strict: reject duplicate keys (catalog._StrictLoader), as the tools did before."""
    res = {"file": path, "docs": [], "skipped": Counter(), "kinds": Counter(), "seen_keys": Counter(), "n_docs": 0}
    with open(path, encoding="utf-8") as f:
        raw = list(yaml.load_all(f, Loader=_loader(strict)))  # noqa: S506 - SafeLoader subclass
    for i, doc in enumerate(raw):
        if doc is None:
            continue
        res["n_docs"] += 1
        _walk(doc, res, i, [], strict)
    return res


def n_groups(res: dict) -> int:
    return sum(len(d["groups"]) for d in res["docs"])


def _counts(c: Counter) -> str:
    return "、".join(f"{k} × {v}" for k, v in sorted(c.items(), key=lambda x: (-x[1], x[0])))


def seen_text(res: dict) -> str:
    """What the file holds, for the 0-group note: rule kinds, skipped kinds, top-level keys."""
    parts = []
    if res["kinds"]:
        parts.append("rule 物件 " + _counts(res["kinds"]) + "（裡面沒有 group）")
    if res["skipped"]:
        parts.append("kind " + _counts(res["skipped"]))
    if res["seen_keys"]:
        parts.append("最上層的 key：" + "、".join(sorted(res["seen_keys"])))
    return "；".join(parts) or "檔案是空的"


def skipped_text(res: dict) -> str:
    return f"{res['file']}：略過 {sum(res['skipped'].values())} 個不是 rule 的物件：{_counts(res['skipped'])}"


def notes(res: dict) -> list[str]:
    """User-facing lines: a file with no group, objects that are not rules. Empty for an ordinary rule file."""
    out = []
    if res["skipped"]:
        out.append(skipped_text(res))
    if n_groups(res) == 0:
        out.append(f"{res['file']}：讀不到任何 rule group（看到的是：{seen_text(res)}）")
    return out


def warn(results: list[dict], stream=None) -> None:
    """Print notes() to stderr once per process (review.py runs several tools on the same files)."""
    stream = stream or sys.stderr
    for res in results:
        for line in notes(res):
            if line not in _WARNED:
                _WARNED.add(line)
                print(f"警告：{line}", file=stream)


def load(files: list[str], strict: bool = True, quiet: bool = False) -> tuple[list[dict], list[dict]]:
    """(rule documents of all files in order, per-file results). Prints the notes to stderr unless quiet."""
    results = [read(p, strict) for p in files]
    if not quiet:
        warn(results)
    return [d for r in results for d in r["docs"]], results


def object_of(source: dict | None) -> dict | None:
    """{kind, namespace, name} of the object a rule document came from; None for a plain rule file."""
    if not source or not source.get("kind"):
        return None
    o = {"kind": source["kind"], "namespace": source.get("namespace"), "name": source.get("name")}
    if source.get("key"):
        o["key"] = source["key"]
    return o


def object_text(obj: dict | None) -> str:
    """`monitoring/demo`（PrometheusRule）; ConfigMap entries add the data key."""
    if not obj:
        return ""
    ref = "/".join(x for x in (obj.get("namespace"), obj.get("name")) if x) or "（沒有名稱）"
    return f"{ref}（{obj['kind']}{'，' + obj['key'] if obj.get('key') else ''}）"


# ---------- writing back (fit_contracts.py --write-fitted) ----------

def wrapped(docs: list[dict]) -> bool:
    """True when any rule document came from an object or a multi-document file: writing it back as one plain
    `groups:` file would drop the object around it."""
    return any(d["source"].get("kind") or d["source"].get("doc", 0) > 0 for d in docs)


def _set(root, path: list, groups: list, key: str | None):
    node = root
    for p in path:
        node = node[p]
    if key is not None:
        text = yaml.safe_dump({**yaml.safe_load(node[key]), "groups": groups}, allow_unicode=True, sort_keys=False, width=1000)
        node[key] = text
    else:
        node["groups"] = groups


def rewrite(files: list[str], new_docs: list[dict], strict: bool = True) -> list:
    """Every document of every file, in order, with each rule document's groups replaced by new_docs[i]["groups"]
    (matched on source file / doc / path / key). Objects that are not rules stay as they were."""
    out = []
    by_file: dict[str, list] = {}
    for p in dict.fromkeys(files):
        with open(p, encoding="utf-8") as f:
            by_file[p] = list(yaml.load_all(f, Loader=_loader(strict)))  # noqa: S506 - SafeLoader subclass
    for d in new_docs:
        s = d["source"]
        _set(by_file[s["file"]][s["doc"]], s["path"], d["groups"], s.get("key"))
    for p in dict.fromkeys(files):
        out += [x for x in by_file[p] if x is not None]
    return out


def objects_md(pairs) -> list[str]:
    """Report lines「rule 來自的 Kubernetes 物件」for [(rule name, object or None)]; [] when no rule came from one."""
    seen = {}
    for name, obj in pairs:
        if obj:
            seen.setdefault(name, [])
            t = object_text(obj)
            if t not in seen[name]:
                seen[name].append(t)
    if not seen:
        return []
    return ["## rule 來自的 Kubernetes 物件", "", "| rule | 物件（namespace/name） |", "|---|---|"] + \
        [f"| {n} | {'、'.join(ts)} |" for n, ts in seen.items()]


class _BlockDumper(yaml.SafeDumper):
    """Multi-line strings (a ConfigMap's rule file) as `|` blocks, so the written file stays readable."""


_BlockDumper.add_representer(str, lambda d, v: d.represent_scalar("tag:yaml.org,2002:str", v, style="|" if "\n" in v else None))


def dump_all(docs: list, stream) -> None:
    yaml.dump_all(docs, stream, Dumper=_BlockDumper, allow_unicode=True, sort_keys=False, width=1000)
