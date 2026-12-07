#!/usr/bin/env python3
"""Check the MkDocs site without building it: nav entries, relative links, anchors and [^key] markers.

  python3 tools/build_pages.py            # generated pages must exist first
  python3 tools/check_docs_links.py [--all]

Checks
  1. every file in mkdocs.yml `nav` exists; every docs/**/*.md is in `nav` (pages that are not are listed).
  2. every relative Markdown link points to an existing file; a `#anchor` must exist in the target page.
     Anchors a page has: explicit `{#id}` / `id="..."`, and the toc slug of each heading without an explicit id
     (Python-Markdown's default slugify, which drops non-ASCII characters).
     Anchors the component-map markers add (`#map-flows`, `#map-parts`, `#part-<id>`, `#case-<id>`, `#view-<id>`,
     `#row-<id>`, `#map-other-versions`, `#query-<id>`) count when the page has the marker; a marker must name a
     card with `map` and sit on its page (map.page / map.queries_page, default the card's architecture page).
     On a page with markers the links and footnotes the markers generate are checked too.
  3. every `[^key]` marker is defined in catalog/refs-code.yaml, catalog/refs.yaml, catalog/refs.d/*.yaml
     or on the page itself (`[^key]: ...`).

Pages added or changed in the working tree (git status; the generated docs/components pages count as changed
when tools/build_pages.py changed) must have no problems: the exit status is 1 otherwise. Problems in other
pages are listed as existing ones. --all makes every problem fail the run.
Only the standard library and PyYAML are used.
"""
from __future__ import annotations

import argparse
import glob
import os
import re
import subprocess
import sys
import unicodedata

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = os.path.join(ROOT, "docs")

FENCE = re.compile(r"^\s*(```|~~~)")
LINK = re.compile(r"(?<!!)\[(?:[^\[\]]|\[[^\[\]]*\])*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
IMG = re.compile(r"!\[[^\]]*\]\(\s*([^)\s]+)")
INLINE_CODE = re.compile(r"`[^`\n]*`")
MARK = re.compile(r"\[\^([a-z0-9][a-z0-9-]*)\](?!:)")
DEF = re.compile(r"^\[\^([a-z0-9][a-z0-9-]*)\]:", re.M)
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
ATTR_ID = re.compile(r"\{[^}]*#([A-Za-z0-9_:.-]+)[^}]*\}\s*$")
EXPLICIT = re.compile(r"\{[^}\n]*#([A-Za-z0-9_:.-]+)[^}\n]*\}|\bid=\"([^\"]+)\"")


class _Loader(yaml.SafeLoader):
    pass


# mkdocs.yml uses !!python/name tags; read them as plain strings
_Loader.add_multi_constructor("tag:yaml.org,2002:python/", lambda loader, suffix, node: None)


def slugify(value: str, sep: str = "-") -> str:
    """Python-Markdown toc's default slugify."""
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    value = re.sub(r"[^\w\s-]", "", value).strip().lower()
    return re.sub(r"[%s\s]+" % sep, sep, value)


def nav_files(nav) -> list[str]:
    out = []
    if isinstance(nav, list):
        for item in nav:
            out += nav_files(item)
    elif isinstance(nav, dict):
        for v in nav.values():
            out += nav_files(v)
    elif isinstance(nav, str) and not re.match(r"^[a-z]+://", nav):
        out.append(nav)
    return out


def strip_code(text: str) -> list[tuple[int, str]]:
    """Lines outside fenced code, with inline code removed."""
    out, fence = [], False
    for n, line in enumerate(text.split("\n"), 1):
        if FENCE.match(line):
            fence = not fence
            continue
        if not fence:
            out.append((n, INLINE_CODE.sub("``", line)))
    return out


def anchors_of(text: str) -> set[str]:
    ids: set[str] = set()
    seen: dict[str, int] = {}
    for _, line in strip_code(text):
        for m in EXPLICIT.finditer(line):
            ids.add(m.group(1) or m.group(2))
    fence = False
    for line in text.split("\n"):
        if FENCE.match(line):
            fence = not fence
            continue
        h = HEADING.match(line) if not fence else None
        if not h:
            continue
        if ATTR_ID.search(h.group(2)):
            continue
        title = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", h.group(2))
        title = re.sub(r"[`*_]", "", title)
        slug = slugify(title)
        # toc.unique: duplicates get _1, _2 …; an empty slug is still a (useless) id
        if slug in seen:
            seen[slug] += 1
            slug = f"{slug}_{seen[slug]}"
        else:
            seen[slug] = 0
        if slug:
            ids.add(slug)
    return ids


def load_refs() -> set[str]:
    keys: set[str] = set()
    paths = [os.path.join(ROOT, "catalog", n) for n in ("refs-code.yaml", "refs.yaml")]
    paths += sorted(glob.glob(os.path.join(ROOT, "catalog", "refs.d", "*.yaml")))
    for p in paths:
        with open(p, encoding="utf-8") as f:
            keys |= set(((yaml.safe_load(f) or {}).get("refs") or {}).keys())
    return keys


def changed_pages(generated: bool = True) -> set[str]:
    try:
        out = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=ROOT,
                             capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return set()
    paths = {line[3:].split(" -> ")[-1].strip('"') for line in out.splitlines()}
    pages = {os.path.relpath(os.path.join(ROOT, p), DOCS) for p in paths if p.startswith("docs/") and p.endswith(".md")}
    if generated and "tools/build_pages.py" in paths:
        pages |= {os.path.relpath(p, DOCS) for p in glob.glob(os.path.join(DOCS, "components", "*.md"))}
    return pages


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--all", action="store_true", help="fail on problems in any page, not only changed ones")
    a = ap.parse_args()

    with open(os.path.join(ROOT, "mkdocs.yml"), encoding="utf-8") as f:
        cfg = yaml.load(f, Loader=_Loader)
    pages = sorted(os.path.relpath(p, DOCS) for p in glob.glob(os.path.join(DOCS, "**", "*.md"), recursive=True))
    texts = {p: open(os.path.join(DOCS, p), encoding="utf-8").read() for p in pages}
    anchors = {p: anchors_of(t) for p, t in texts.items()}
    # anchors added by the component-map markers (hooks/refs.py fills them in at build time)
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import catalog as C
    import component_map as CM
    cards = CM.marker_cards(C.load_components(), C.load_systems())
    for p, t in texts.items():
        anchors[p] |= CM.marker_anchors(t, cards)
    refs = load_refs()
    problems: dict[str, list[str]] = {}

    def add(page: str, msg: str) -> None:
        problems.setdefault(page, []).append(msg)

    navs = nav_files(cfg.get("nav"))
    for n in navs:
        if n not in texts:
            add("mkdocs.yml", f"nav: {n} does not exist")
    dup = sorted({n for n in navs if navs.count(n) > 1})
    for n in dup:
        add("mkdocs.yml", f"nav: {n} listed more than once")
    not_in_nav = [p for p in pages if p not in navs]

    for page, text in texts.items():
        base = os.path.dirname(page)
        defined = set(DEF.findall(text))
        scan = text
        if CM.MARKER.search(text):
            try:   # the links and footnotes the markers generate (hooks/refs.py inserts them at build time)
                scan = CM.expand(text, page.replace(os.sep, "/"), cards)
            except Exception as e:  # noqa: BLE001 - reported below as a marker problem
                add(page, f"component-map markers could not be expanded: {e}")
        for n, line in strip_code(scan):
            for m in LINK.finditer(line):
                target = m.group(1)
                if re.match(r"^[a-z][a-z0-9+.-]*:", target) or target.startswith("//"):
                    continue
                path, _, frag = target.partition("#")
                if not path:
                    dest = page
                else:
                    dest = os.path.normpath(os.path.join(base, path))
                    if not os.path.exists(os.path.join(DOCS, dest)):
                        add(page, f"line {n}: link to missing file {target}")
                        continue
                if frag and dest.endswith(".md") and dest in anchors and frag not in anchors[dest]:
                    add(page, f"line {n}: anchor #{frag} not found in {dest}")
            for m in IMG.finditer(line):
                t = m.group(1)
                if not re.match(r"^[a-z]+:", t) and not os.path.exists(os.path.join(DOCS, base, t)):
                    add(page, f"line {n}: image missing {t}")
            for m in MARK.finditer(line):
                k = m.group(1)
                if k not in refs and k not in defined:
                    add(page, f"line {n}: footnote [^{k}] is not in catalog refs nor defined on the page")
        for msg in CM.marker_problems(page.replace(os.sep, "/"), text, cards):
            add(page, msg)
        for m in re.finditer(r"^<!-- figure: ([a-z0-9-]+) -->$", text, re.M):
            if not os.path.exists(os.path.join(DOCS, "assets", "figures", m.group(1) + ".svg")):
                add(page, f"figure {m.group(1)} has no docs/assets/figures/{m.group(1)}.svg")

    changed = changed_pages() | ({"mkdocs.yml"} if "mkdocs.yml" in problems else set())
    print(f"{len(pages)} pages, {len(navs)} nav entries, {len(refs)} refs")
    if not_in_nav:
        print("\nnot in nav:")
        for p in not_in_nav:
            print(f"  {p}")
    bad = 0
    for title, sel in (("changed or new pages", lambda p: p in changed), ("existing pages", lambda p: p not in changed)):
        group = {p: v for p, v in sorted(problems.items()) if sel(p)}
        n = sum(len(v) for v in group.values())
        print(f"\n{title}: {n} problem(s)")
        for p, v in group.items():
            for msg in v:
                print(f"  {p}: {msg}")
        if title.startswith("changed") or a.all:
            bad += n
    touched = changed_pages(generated=False)
    if any(p in touched for p in not_in_nav):
        print("\nchanged or new pages missing from nav: " + ", ".join(p for p in not_in_nav if p in touched))
        bad += 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
