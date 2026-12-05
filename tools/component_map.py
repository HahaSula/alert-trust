#!/usr/bin/env python3
"""Component map: the parts of one component, the signals of each part, the flows between parts and known cases.

The data is the optional `map` field of a card plus `part` on signals, silent_failures and blind_spots
(format and checks: tools/catalog.py check_component_map, docs/contributing.md#component-map).
hooks/refs.py replaces three markers, each on a line of its own, on the card's `architecture` page:

  <!-- component-map: <card id> -->        the map (inline SVG, nodes are plain links) and the table of flows
  <!-- component-map-parts: <card id> -->  one row per part: signals, silent failures, blind spots, cases
  <!-- component-map-cases: <card id> -->  each case: the map with its steps numbered, the steps, outcome, signals

  python3 tools/component_map.py <card id> [--case <case id>]   # print the SVG (for checking the layout)

No JavaScript: the SVG is generated here and every node is an `<a href>` to the part's section on the same page.
Nothing here is specific to one card. tools/build_map.py puts index() into catalog/map.yaml.
"""
from __future__ import annotations

import html
import itertools
import os
import re
import sys
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog as C  # noqa: E402

MARKER = re.compile(r"^<!-- (component-map|component-map-parts|component-map-cases): ([a-z0-9_]+) -->$", re.M)
EXTERNAL = "external"
# anchors the markers add to the page (besides #part-<id> and #case-<id>)
MAP_ANCHORS = {"component-map": ["map-flows"], "component-map-parts": ["map-parts"], "component-map-cases": []}

# ---------- layout constants (SVG user units; the figure scales to the column width) ----------
W = 960            # viewBox width
M = 8              # outer margin (the figure has its own padding)
PAD = 10           # band padding left / right
GX = 24            # horizontal gap between nodes
HEAD = 28          # band header (row title) above the nodes
NH = 58            # node height
BPAD = 12          # band padding below the nodes
TITLE_SIZE = 13
NAME_SIZE = 14.5
COUNT_SIZE = 12
LEGEND_SIZE = 12
BADGE_SIZE = 12
LANE = 11          # distance between lanes in a gap
BADGE_R = 10


# ---------- data helpers ----------
def has_map(card: dict) -> bool:
    return isinstance(card.get("map"), dict)


def parts(card: dict) -> list[dict]:
    return list(card["map"].get("parts") or [])


def part_names(card: dict) -> dict[str, str]:
    return {p["id"]: p["name"] for p in parts(card)}


def assignments(card: dict) -> dict[str, dict[str, list]]:
    """{part id: {"signals": [...], "silent": [...], "blind": [...]}} in card order."""
    out = {p["id"]: {"signals": [], "silent": [], "blind": []} for p in parts(card)}
    for key, field in (("signals", "signals"), ("silent", "silent_failures"), ("blind", "blind_spots")):
        for x in card.get(field) or []:
            if isinstance(x, dict) and x.get("part") in out:
                out[x["part"]][key].append(x)
    return out


def count_text(a: dict) -> str:
    bits = [f"{label} {len(a[k])}" for k, label in (("signals", "訊號"), ("silent", "靜默失效"), ("blind", "盲區")) if a[k]]
    return "｜".join(bits) or "沒有訊號"


def case_steps(card: dict) -> dict[str, list[tuple[dict, int]]]:
    """{part id: [(case, step number), ...]}"""
    out: dict[str, list] = {}
    for case in card["map"].get("cases") or []:
        for n, st in enumerate(case.get("steps") or [], 1):
            out.setdefault(st["part"], []).append((case, n))
    return out


def flow_target(f: dict) -> str:
    return f"{EXTERNAL}:{f['to_name']}" if f.get("to") == EXTERNAL else f["to"]


def index(card: dict) -> dict:
    """The map in catalog/map.yaml: what a skill reads instead of the picture."""
    asg = assignments(card)
    out_parts = []
    for p in parts(card):
        a = asg[p["id"]]
        e = {"id": p["id"], "name": p["name"]}
        if p.get("anchor"):
            e["anchor"] = p["anchor"]
        e["signals"] = [s["id"] for s in a["signals"]]
        e["silent_failures"] = len(a["silent"])
        e["blind_spots"] = len(a["blind"])
        out_parts.append(e)
    flows = []
    for f in card["map"].get("flows") or []:
        e = {"from": f["from"], "to": f["to"]}
        if f.get("to_name"):
            e["to_name"] = f["to_name"]
        e["evidence"] = f["evidence"]
        flows.append(e)
    cases = [{"id": c["id"], "title": c["title"], "report": c["report"],
              "steps": [st["part"] for st in c.get("steps") or []], "signals": list(c.get("signals") or [])}
             for c in card["map"].get("cases") or []]
    return {"rows": [{"id": r["id"], "title": r["title"], "parts": list(r["parts"])} for r in card["map"]["rows"]],
            "parts": out_parts, "flows": flows, "cases": cases}


# ---------- text width (no browser to measure; CJK is one em, Latin about 0.6 em) ----------
def text_width(s: str, size: float, bold: bool = False) -> float:
    w = 0.0
    for ch in s:
        if unicodedata.east_asian_width(ch) in ("W", "F"):
            w += 1.0
        elif ch == " ":
            w += 0.3
        else:
            w += 0.64 if bold else 0.6
    return w * size


def esc(s: str) -> str:
    return html.escape(s.replace("`", ""), quote=True)


# ---------- layout ----------
class Node:
    def __init__(self, key, name, row, col, external=False, anchor=None):
        self.key, self.name, self.row, self.col, self.external, self.anchor = key, name, row, col, external, anchor
        self.x = self.y = self.w = 0.0

    @property
    def cx(self):
        return self.x + self.w / 2


def _fit(s: str, size: float, bold: bool, room: float) -> float:
    """Font size that fits `room`; shrinks only when needed."""
    w = text_width(s, size, bold)
    return size if w <= room else max(8.0, size * room / w)


def _size_attr(s: str, size: float, bold: bool, room: float) -> str:
    """An inline style when the text has to shrink (the CSS class sets the normal size; a style beats it)."""
    f = _fit(s, size, bold, room)
    return "" if f == size else f' style="font-size:{f:.1f}px"'


class Layout:
    """Grid positions, bands, ports and lanes for one card's map."""

    def __init__(self, card: dict):
        self.card = card
        m = card["map"]
        names = part_names(card)
        anchors = {p["id"]: p.get("anchor") for p in parts(card)}
        self.rows = m["rows"]
        self.nodes: dict[str, Node] = {}
        row_of = {}
        for r, row in enumerate(self.rows):
            for c, pid in enumerate(row["parts"]):
                self.nodes[pid] = Node(pid, names[pid], r, c, anchor=anchors.get(pid))
                row_of[pid] = r
        # external endpoints go at the end of the row of the part that points at them
        for f in m.get("flows") or []:
            key = flow_target(f)
            if key.startswith(EXTERNAL + ":") and key not in self.nodes:
                r = row_of[f["from"]]
                col = sum(1 for n in self.nodes.values() if n.row == r)
                self.nodes[key] = Node(key, f["to_name"], r, col, external=True)
        self.cols = max(n.col for n in self.nodes.values()) + 1
        self.nw = (W - 2 * M - 2 * PAD - (self.cols - 1) * GX) / self.cols
        self.flows = list(m.get("flows") or [])
        self.title_end = {r: M + PAD + text_width(row["title"], TITLE_SIZE, True) for r, row in enumerate(self.rows)}
        self._route()

    # x of a column
    def col_x(self, c: int) -> float:
        return M + PAD + c * (self.nw + GX)

    def _route(self):
        nrows = len(self.rows)
        edges = []
        for i, f in enumerate(self.flows):
            a, b = self.nodes[f["from"]], self.nodes[flow_target(f)]
            e = {"i": i, "flow": f, "a": a, "b": b}
            if a.row == b.row and abs(a.col - b.col) == 1:
                e["kind"] = "straight"
            else:
                e["kind"] = "ortho"
                if a.row == b.row:
                    e["sides"], e["gaps"] = ("top", "top"), [a.row]
                elif b.row == a.row + 1:
                    e["sides"], e["gaps"] = ("bottom", "top"), [b.row]
                elif b.row == a.row - 1:
                    e["sides"], e["gaps"] = ("top", "bottom"), [a.row]
                elif b.row > a.row:
                    e["sides"], e["gaps"] = ("bottom", "top"), [a.row + 1, b.row]
                else:
                    e["sides"], e["gaps"] = ("top", "bottom"), [a.row, b.row + 1]
            edges.append(e)
        self.edges = edges
        # x positions first (lanes need ports)
        for n in self.nodes.values():
            n.w = self.nw
            n.x = self.col_x(n.col)
        # ports on top / bottom sides, ordered by where the other end is
        side_users: dict[tuple, list] = {}
        for e in edges:
            if e["kind"] != "ortho":
                continue
            side_users.setdefault((e["a"].key, e["sides"][0]), []).append((e, "a"))
            side_users.setdefault((e["b"].key, e["sides"][1]), []).append((e, "b"))
        for (key, side), users in side_users.items():
            n = self.nodes[key]
            users.sort(key=lambda u: (u[0]["b"] if u[1] == "a" else u[0]["a"]).cx)
            lo, hi = n.x + 12, n.x + n.w - (BADGE_R * 2 + 2)
            if side == "top" and lo < self.title_end[n.row] + 8:
                lo = self.title_end[n.row] + 8
            if len(users) == 1 and lo <= n.cx <= hi:
                xs = [n.cx]
            else:
                xs = [lo + (hi - lo) * (k + 1) / (len(users) + 1) for k in range(len(users))]
            for (e, end), x in zip(users, xs):
                e["px_" + end] = x
        # corridors for edges that skip a row
        corr_used: dict[int, int] = {}
        for e in edges:
            if e["kind"] == "ortho" and len(e["gaps"]) == 2:
                mid = (e["px_a"] + e["px_b"]) / 2
                k = min(range(self.cols - 1), key=lambda k: abs(self.col_x(k + 1) - GX / 2 - mid)) if self.cols > 1 else 0
                use = corr_used.get(k, 0)
                corr_used[k] = use + 1
                e["corridor"] = self.col_x(k + 1) - GX / 2 + (use - 0) * 5 * (1 if use % 2 else -1)
        # lanes per gap, in the order with the fewest crossings
        gap_edges: dict[int, list] = {}
        for e in edges:
            if e["kind"] == "ortho":
                for g in e["gaps"]:
                    gap_edges.setdefault(g, []).append(e)
        self.gap_h = {}
        for g in range(nrows + 1):
            n = len(gap_edges.get(g, []))
            base = 30 if 0 < g < nrows else 8
            self.gap_h[g] = max(base, LANE * (n + 1))
        # y positions of bands and nodes
        y = M
        self.band_y = {}
        for r in range(nrows):
            y += self.gap_h[r]
            self.band_y[r] = y
            y += HEAD + NH + BPAD
        self.gap_top = {g: (self.band_y[g] - self.gap_h[g]) if g < nrows else y for g in range(nrows + 1)}
        y += self.gap_h[nrows]
        self.legend_y = y + 8
        self.height = self.legend_y + 16
        for n in self.nodes.values():
            n.y = self.band_y[n.row] + HEAD
        for g, es in gap_edges.items():
            order = self._lane_order(g, es)
            for k, e in enumerate(order):
                e.setdefault("lane", {})[g] = self.gap_top[g] + (k + 1) * self.gap_h[g] / (len(order) + 1)
        # straight edges between the same two nodes are offset
        pair_count: dict[frozenset, list] = {}
        for e in edges:
            if e["kind"] == "straight":
                pair_count.setdefault(frozenset((e["a"].key, e["b"].key)), []).append(e)
        for es in pair_count.values():
            for k, e in enumerate(es):
                e["dy"] = 0 if len(es) == 1 else (k - (len(es) - 1) / 2) * 12

    def _gap_shape(self, e: dict, g: int) -> tuple[float, float, list]:
        """(x1, x2, stubs) of an edge inside gap g; a stub is (x, "up"|"down") from the lane to the gap edge."""
        pts = self.points(e, lanes={g: 0.0} | {k: 0.0 for k in e["gaps"]})
        # the horizontal segment that sits in this gap is the one whose gap index matches
        i = e["gaps"].index(g)
        if len(e["gaps"]) == 1:
            xa, xb = pts[1][0], pts[2][0]
            stubs = [(xa, "up" if e["sides"][0] == "bottom" else "down"),
                     (xb, "up" if e["sides"][1] == "bottom" else "down")]
            if e["sides"] == ("top", "top"):
                stubs = [(xa, "down"), (xb, "down")]
        elif i == 0:
            xa, xb = pts[1][0], pts[2][0]
            down = e["sides"][0] == "bottom"
            stubs = [(xa, "up" if down else "down"), (xb, "down" if down else "up")]
        else:
            xa, xb = pts[3][0], pts[4][0]
            down = e["sides"][1] == "top"
            stubs = [(xa, "up" if down else "down"), (xb, "down" if down else "up")]
        return min(xa, xb), max(xa, xb), stubs

    def _lane_order(self, g: int, es: list) -> list:
        if len(es) > 6:
            return es
        shapes = {id(e): self._gap_shape(e, g) for e in es}
        best, best_n = es, None
        for perm in itertools.permutations(es):
            lane = {id(e): k for k, e in enumerate(perm)}
            n = 0
            for i in perm:
                x1, x2, _ = shapes[id(i)]
                for j in perm:
                    if i is j:
                        continue
                    for x, d in shapes[id(j)][2]:
                        if x1 < x < x2 and ((d == "up" and lane[id(i)] < lane[id(j)]) or
                                            (d == "down" and lane[id(i)] > lane[id(j)])):
                            n += 1
            if best_n is None or n < best_n:
                best, best_n = list(perm), n
        return best

    def points(self, e: dict, lanes: dict | None = None) -> list[tuple[float, float]]:
        a, b = e["a"], e["b"]
        if e["kind"] == "straight":
            y = a.y + NH / 2 + e.get("dy", 0)
            if a.col < b.col:
                return [(a.x + a.w, y), (b.x, y)]
            return [(a.x, y), (b.x + b.w, y)]
        lanes = lanes if lanes is not None else e["lane"]
        sy = a.y if e["sides"][0] == "top" else a.y + NH
        ty = b.y if e["sides"][1] == "top" else b.y + NH
        sx, tx = e["px_a"], e["px_b"]
        if len(e["gaps"]) == 1:
            ly = lanes[e["gaps"][0]]
            return [(sx, sy), (sx, ly), (tx, ly), (tx, ty)]
        l1, l2 = lanes[e["gaps"][0]], lanes[e["gaps"][1]]
        cx = e["corridor"]
        return [(sx, sy), (sx, l1), (cx, l1), (cx, l2), (tx, l2), (tx, ty)]


# ---------- SVG ----------
def svg(card: dict, case: dict | None = None, uid: str | None = None) -> str:
    """The map as one line of inline SVG. With `case`, the parts its steps pass are highlighted and numbered."""
    L = Layout(card)
    uid = uid or f"cm-{card['id']}" + (f"-{case['id']}" if case else "")
    asg = assignments(card)
    steps: dict[str, list[int]] = {}
    if case:
        for n, st in enumerate(case.get("steps") or [], 1):
            steps.setdefault(st["part"], []).append(n)
    title = card["name"] + (f"：{case['title']}" if case else " 的元件地圖")
    out = [f'<svg class="cm" viewBox="0 0 {W} {L.height:.0f}" role="img" aria-label="{esc(title)}">',
           f'<defs><marker id="{uid}-ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
           f'orient="auto-start-reverse"><path class="cm-ah" d="M0 0 10 5 0 10z"/></marker></defs>']
    for r, row in enumerate(L.rows):
        by = L.band_y[r]
        out.append(f'<rect class="cm-band" x="{M}" y="{by:.1f}" width="{W - 2 * M}" height="{HEAD + NH + BPAD}" rx="6"/>')
        out.append(f'<text class="cm-row" x="{M + PAD}" y="{by + 19:.1f}">{esc(row["title"])}</text>')
    # edges under the nodes
    for e in L.edges:
        f = e["flow"]
        pts = L.points(e)
        d = "M" + " L".join(f"{x:.1f} {y:.1f}" for x, y in pts)
        cls = "cm-ln cm-ln-inferred" if f["evidence"] == "inferred" else "cm-ln"
        tip = f"{e['a'].name} → {e['b'].name}：{f['text']}"
        out.append(f'<g class="cm-edge"><title>{esc(tip)}</title>'
                   f'<path class="{cls}" d="{d}" marker-end="url(#{uid}-ah)"/></g>')
    for n in L.nodes.values():
        room = n.w - 12
        if n.external:
            out.append(f'<g class="cm-ext"><title>{esc(n.name)}（行程外，不在這張卡）</title>'
                       f'<rect class="cm-node-ext" x="{n.x:.1f}" y="{n.y:.1f}" width="{n.w:.1f}" height="{NH}" rx="6"/>'
                       f'<text class="cm-name" x="{n.cx:.1f}" y="{n.y + 24:.1f}" text-anchor="middle" '
                       f'{_size_attr(n.name, NAME_SIZE, True, room)}>{esc(n.name)}</text>'
                       f'<text class="cm-count" x="{n.cx:.1f}" y="{n.y + 44:.1f}" text-anchor="middle">行程外</text></g>')
            continue
        href = f"#{n.anchor}" if n.anchor else f"#part-{n.key}"
        ct = count_text(asg[n.key])
        hot = n.key in steps
        out.append(f'<a class="cm-link" href="{href}"><title>{esc(n.name)}</title>'
                   f'<rect class="{"cm-node cm-node-step" if hot else "cm-node"}" x="{n.x:.1f}" y="{n.y:.1f}" '
                   f'width="{n.w:.1f}" height="{NH}" rx="6"/>'
                   f'<text class="cm-name" x="{n.cx:.1f}" y="{n.y + 24:.1f}" text-anchor="middle" '
                   f'{_size_attr(n.name, NAME_SIZE, True, room)}>{esc(n.name)}</text>'
                   f'<text class="cm-count" x="{n.cx:.1f}" y="{n.y + 44:.1f}" text-anchor="middle" '
                   f'{_size_attr(ct, COUNT_SIZE, False, room)}>{esc(ct)}</text>')
        if hot:
            label = "·".join(str(k) for k in steps[n.key])
            bw = max(BADGE_R * 2, text_width(label, BADGE_SIZE, True) + 10)
            bx, byy = n.x + n.w - bw / 2 - 4, n.y + 2
            if bw == BADGE_R * 2:
                out.append(f'<circle class="cm-badge" cx="{bx:.1f}" cy="{byy:.1f}" r="{BADGE_R}"/>')
            else:
                out.append(f'<rect class="cm-badge" x="{bx - bw / 2:.1f}" y="{byy - BADGE_R:.1f}" width="{bw:.1f}" '
                           f'height="{BADGE_R * 2}" rx="{BADGE_R}"/>')
            out.append(f'<text class="cm-badge-t" x="{bx:.1f}" y="{byy + 4:.1f}" text-anchor="middle">{esc(label)}</text>')
        out.append("</a>")
    # legend
    y = L.legend_y
    x = M + 4
    items = [("solid", "實線：有依據（見表）"), ("dashed", "虛線：推論，沒有依據")]
    if any(n.external for n in L.nodes.values()):
        items.append(("ext", "虛線框：行程外，不可點"))
    if case:
        items.append(("step", "強調色：這個案例經過的段落，數字是步驟"))
    for kind, label in items:
        if kind in ("solid", "dashed"):
            cls = "cm-ln" if kind == "solid" else "cm-ln cm-ln-inferred"
            out.append(f'<path class="{cls}" d="M{x:.1f} {y:.1f} L{x + 28:.1f} {y:.1f}" marker-end="url(#{uid}-ah)"/>')
        elif kind == "ext":
            out.append(f'<rect class="cm-node-ext" x="{x:.1f}" y="{y - 7:.1f}" width="28" height="14" rx="3"/>')
        else:
            out.append(f'<rect class="cm-node cm-node-step" x="{x:.1f}" y="{y - 7:.1f}" width="28" height="14" rx="3"/>')
        out.append(f'<text class="cm-legend" x="{x + 36:.1f}" y="{y + 4:.1f}">{esc(label)}</text>')
        x += 36 + text_width(label, LEGEND_SIZE) + 24
    out.append("</svg>")
    return "".join(out)


def figure(card: dict, case: dict | None = None) -> str:
    return f'<figure class="at-fig at-cm" markdown="0"><div class="at-fig-scroll">\n{svg(card, case)}\n</div></figure>'


# ---------- Markdown ----------
def chip(evidence: str) -> str:
    return f'<span class="at-chip at-ev-{evidence}">{C.EVIDENCE[evidence]}</span>'


def notes(item: dict) -> str:
    return "".join(f"[^{r}]" for r in item.get("refs") or [])


def claim(x: dict) -> str:
    """A step or outcome: the main sentence and each `also` sentence, every one with its own chip and footnotes."""
    parts = [x] + list(x.get("also") or [])
    return "　".join(f"{' '.join(p['text'].split())} {chip(p['evidence'])}{notes(p)}" for p in parts)


def cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def rel(page_uri: str, target: str) -> str:
    return os.path.relpath(target, os.path.dirname(page_uri) or ".").replace(os.sep, "/")


def part_link(card: dict, pid: str) -> str:
    p = next(x for x in parts(card) if x["id"] == pid)
    return f"[{p['name']}](#{p['anchor'] if p.get('anchor') else 'part-' + pid})"


def end_name(card: dict, f: dict) -> str:
    return f"{f['to_name']}（行程外）" if f.get("to") == EXTERNAL else part_link(card, f["to"])


def render_map(card: dict, page_uri: str) -> str:
    out = [figure(card), "", "### 線的依據 {#map-flows}", "",
           "| 從 → 到 | 說明 | 證據 |", "|---|---|---|"]
    for f in card["map"].get("flows") or []:
        ev = chip(f["evidence"]) + notes(f)
        if f["evidence"] == "inferred":
            ev += " 沒有帶註腳的句子支持，圖上畫虛線"
        out.append(f"| {part_link(card, f['from'])} → {end_name(card, f)} | {cell(f['text'])} | {ev} |")
    return "\n".join(out) + "\n"


def signal_link(card: dict, s: dict, page_uri: str) -> str:
    return f"[`{s['id']}`]({rel(page_uri, 'components/' + card['id'] + '.md')}#{s['id']})"


def render_parts(card: dict, page_uri: str) -> str:
    asg = assignments(card)
    cs = case_steps(card)
    out = ["### 每一段有什麼 {#map-parts}", "",
           "| 段落 | 訊號 | 靜默失效 | 盲區 | 出現在哪個案例 |", "|---|---|---|---|---|"]
    for p in parts(card):
        a = asg[p["id"]]
        name = f'<span id="part-{p["id"]}"></span>' + part_link(card, p["id"])
        sig = "<br>".join(f"{signal_link(card, s, page_uri)} {cell(s.get('question', ''))}" for s in a["signals"]) or "—"
        sil = "<br>".join(cell(x.get("text", "")) for x in a["silent"]) or "—"
        bl = "<br>".join(cell(x.get("what", "")) for x in a["blind"]) or "—"
        cases = "<br>".join(f"[{c['title']}](#case-{c['id']}) 第 {n} 步" for c, n in cs.get(p["id"], [])) or "—"
        out.append(f"| {name} | {sig} | {sil} | {bl} | {cases} |")
    return "\n".join(out) + "\n"


def page_title(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.startswith("# "):
                    return line[2:].strip()
    except OSError:
        pass
    return os.path.basename(path)


def render_cases(card: dict, page_uri: str, root: str = C.ROOT) -> str:
    sigs = {s["id"]: s for s in card.get("signals", [])}
    out = []
    for case in card["map"].get("cases") or []:
        out += [f"### {case['title']} {{#case-{case['id']}}}", "", figure(case=case, card=card), ""]
        for n, st in enumerate(case.get("steps") or [], 1):
            out.append(f"{n}. {part_link(card, st['part'])}：{claim(st)}")
        out.append("")
        oc = case.get("outcome")
        if oc:
            out.append(f"**{oc.get('title', '結果')}**：{claim(oc)}")
            out.append("")
        if case.get("signals"):
            links = "、".join(f"{signal_link(card, sigs[s], page_uri)}（{sigs[s].get('question', '')}）" for s in case["signals"])
            out.append(f"**看哪些訊號**：{links}")
            out.append("")
        title = page_title(os.path.join(root, "docs", case["report"]))
        out.append(f"**完整內容**：[{title}]({rel(page_uri, case['report'])})")
        out.append("")
    return "\n".join(out)


def expand(markdown: str, page_uri: str, cards: dict[str, dict], root: str = C.ROOT) -> str:
    """Replace the three markers. An unknown card or a card without `map` raises (validate reports it first)."""
    def repl(m):
        kind, cid = m.group(1), m.group(2)
        card = cards.get(cid)
        if not card or not has_map(card):
            raise ValueError(f"{page_uri}: <!-- {kind}: {cid} --> 的卡片不存在或沒有 map")
        if kind == "component-map":
            return render_map(card, page_uri)
        if kind == "component-map-parts":
            return render_parts(card, page_uri)
        return render_cases(card, page_uri, root)
    return MARKER.sub(repl, markdown)


def marker_anchors(text: str, cards: dict[str, dict]) -> set[str]:
    """Anchors the markers on a page will add (for the link checkers, which read the raw Markdown)."""
    ids: set[str] = set()
    for m in MARKER.finditer(text):
        kind, card = m.group(1), cards.get(m.group(2))
        ids |= set(MAP_ANCHORS[kind])
        if not card or not has_map(card):
            continue
        if kind == "component-map-parts":
            ids |= {f"part-{p['id']}" for p in parts(card)}
        elif kind == "component-map-cases":
            ids |= {f"case-{c['id']}" for c in card["map"].get("cases") or []}
    return ids


def marker_problems(page: str, text: str, cards: dict[str, dict]) -> list[str]:
    """A marker must name a card with `map`, and sit on that card's architecture page."""
    out = []
    for m in MARKER.finditer(text):
        kind, cid = m.group(1), m.group(2)
        card = cards.get(cid)
        if not card or not has_map(card):
            out.append(f"<!-- {kind}: {cid} --> 的卡片不存在或沒有 map")
        elif (card.get("architecture") or "").partition("#")[0] != page:
            out.append(f"<!-- {kind}: {cid} --> 要放在卡片的 architecture 頁（{card.get('architecture')}）")
    return out


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("card")
    ap.add_argument("--case")
    a = ap.parse_args()
    cards = {c["id"]: c for c in C.load_components()}
    card = cards[a.card]
    case = next(c for c in card["map"]["cases"] if c["id"] == a.case) if a.case else None
    print(svg(card, case))
    return 0


if __name__ == "__main__":
    sys.exit(main())
