#!/usr/bin/env python3
"""Component map: the parts of one component, the signals of each part, the flows between parts and known cases.

The data is the optional `map` field of a card plus `part` on signals, silent_failures and blind_spots, or the
signals listed on the parts (map.parts[].signals) (format and checks: tools/catalog.py check_component_map,
docs/contributing.md#component-map).
hooks/refs.py replaces five markers, each on a line of its own. The first three sit on the card's map page
(map.page, default the card's `architecture` page), component-map-queries on map.queries_page and
component-map-monitor on map.monitor_page (both default map.page):

  <!-- component-map: <card id> -->          the map (inline SVG, nodes are plain links) and the table of flows;
                                             with map.views one section per view: its own picture and flow table
  <!-- component-map-parts: <card id> -->    one row per part (signals, silent failures, blind spots, cases); when
                                             the parts have `text`, one block per part grouped by row instead
  <!-- component-map-cases: <card id> -->    each case: the map with its steps numbered, the steps, outcome, signals
  <!-- component-map-queries: <card id> -->  each bad_queries entry with steps: definition, picture, steps, spreads
  <!-- component-map-monitor: <card id> -->  monitor_queries: the table grouped by work.by (#mq-table), the map with
                                             how many entries read each part (#mq-map), one section per entry
                                             (#mq-<id>: picture with numbered steps, sends / work / series / holds /
                                             on_basis, steps). These pictures draw no lines.

  python3 tools/component_map.py <card id> [--case <case id> | --view <view id> | --query <query id> |
                                            --monitor <monitor_queries id, or "all" for the overview>]
      print the SVG (for checking the layout)

Cards with map.views get the second drawing (ViewLayout): the boxes sit at the same place in every picture of the
card, each picture draws only its own flows and fades the boxes no drawn line touches; blanks (`~`) in
rows[].parts keep a cell empty. Cards without views keep the first drawing (Layout) unchanged.

System maps (catalog/systems/*.yaml; tools/catalog.py check_system_map) draw several cards in one picture. They go
through system_card, which gives them the shape of a card with views (parts carry `card` or `external: true`), so
they use the second drawing; only component-map and component-map-parts apply, the latter printed by
render_system_parts. marker_cards builds the {id: card} lookup the markers use, cards and system maps together.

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

MARKER = re.compile(r"^<!-- (component-map|component-map-parts|component-map-cases|component-map-queries|"
                    r"component-map-monitor): ([a-z0-9_-]+) -->$", re.M)
EXTERNAL = "external"
# anchors the markers add to the page on a card without views and without part text (besides #part-<id> and
# #case-<id>); see marker_anchors for the other cards
MAP_ANCHORS = {"component-map": ["map-flows"], "component-map-parts": ["map-parts"], "component-map-cases": [],
               "component-map-queries": [], "component-map-monitor": ["mq-table", "mq-map"]}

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


def signals_on_parts(card: dict) -> bool:
    """True when the card lists signals on the parts (map.parts[].signals) instead of signals[].part."""
    return any(isinstance(p, dict) and "signals" in p for p in parts(card))


def assignments(card: dict) -> dict[str, dict[str, list]]:
    """{part id: {"signals": [...], "silent": [...], "blind": [...]}} in card order.
    Signals come from map.parts[].signals (part order, a signal may sit on several parts) when the card uses that
    form, otherwise from signals[].part (one part per signal)."""
    if is_system(card):
        return system_assignments(card)
    out = {p["id"]: {"signals": [], "silent": [], "blind": []} for p in parts(card)}
    fields = [("silent", "silent_failures"), ("blind", "blind_spots")]
    if signals_on_parts(card):
        by_id = {s.get("id"): s for s in card.get("signals") or [] if isinstance(s, dict)}
        for p in parts(card):
            out[p["id"]]["signals"] = [by_id[sid] for sid in p.get("signals") or [] if sid in by_id]
    else:
        fields.insert(0, ("signals", "signals"))
    for key, field in fields:
        for x in card.get(field) or []:
            if isinstance(x, dict) and x.get("part") in out:
                out[x["part"]][key].append(x)
    return out


# ---------- system maps (catalog/systems/*.yaml): several cards in one picture ----------
def system_card(system: dict, cards: dict[str, dict]) -> dict:
    """A system map as a card the drawing functions take: id, name and map from the system file, `members` the
    member cards ({id: card}; a missing card counts as empty). The parts carry `card` (or `external: true`) and
    the ids of their signals, silent failures and blind spots in that card (system_assignments)."""
    return {"id": system["id"], "name": system["name"], "map": system["map"], "_path": system.get("_path"),
            "members": {cid: cards.get(cid) or {} for cid in system.get("members") or []}}


def is_system(card: dict) -> bool:
    return "members" in card


def is_external(p: dict) -> bool:
    return p.get("external") is True


def system_assignments(card: dict) -> dict[str, dict[str, list]]:
    """{part id: {"signals", "silent", "blind"}} of a system map: the items of the part's own card, in part order."""
    out = {}
    for p in parts(card):
        member = card["members"].get(p.get("card")) or {}
        a = {}
        for key, field in (("signals", "signals"), ("silent", "silent_failures"), ("blind", "blind_spots")):
            by_id = {x.get("id"): x for x in member.get(field) or [] if isinstance(x, dict) and x.get("id")}
            a[key] = [by_id[i] for i in p.get(field) or [] if i in by_id]
        out[p["id"]] = a
    return out


def marker_cards(cards, systems: list[dict] | None = None) -> dict[str, dict]:
    """{id: card} for the page markers: every card (list or {id: card}) and every system map (as system_card).
    hooks/refs.py, check_docs_links.py, validate.py and main() all build the lookup here."""
    by_id = dict(cards) if isinstance(cards, dict) else {c.get("id"): c for c in cards}
    out = dict(by_id)
    for s in systems or []:
        if isinstance(s, dict) and s.get("id") and isinstance(s.get("map"), dict) and s["id"] not in by_id:
            out[s["id"]] = system_card(s, by_id)
    return out


def system_index(system: dict, cards: dict[str, dict]) -> dict:
    """A system map in catalog/map.yaml (tools/build_map.py): what a skill reads instead of the picture."""
    card = system_card(system, cards)
    m = system["map"]
    out_parts = []
    for p in parts(card):
        e = {"id": p["id"], "name": p["name"]}
        if is_external(p):
            e["external"] = True
        else:
            e["card"] = p.get("card")
            if p.get("anchor"):
                e["anchor"] = p["anchor"]
            e["signals"] = list(p.get("signals") or [])
            e["silent_failures"] = list(p.get("silent_failures") or [])
            e["blind_spots"] = list(p.get("blind_spots") or [])
        out_parts.append(e)
    out = {"name": system["name"], "members": list(system.get("members") or []), "page": m.get("page")}
    if m.get("basis"):
        out["basis"] = m["basis"]
    out.update({"views": [{"id": v["id"], "title": v["title"]} for v in m.get("views") or []],
                "rows": [{"id": r["id"], "title": r["title"], "parts": row_parts(r)} for r in m.get("rows") or []],
                "parts": out_parts,
                "flows": [{k: f[k] for k in ("from", "to", "kind", "view", "evidence") if k in f}
                          for f in m.get("flows") or []]})
    return out


def row_label(row: dict) -> str:
    """What the band of a row shows in the second drawing: `label` (system maps, a short name when the title is too
    long for the band header) or the title."""
    return row.get("label") or row["title"]


def row_parts(row: dict) -> list[str]:
    """The part ids of a row without its blanks (`~` in rows[].parts keeps a cell empty)."""
    return [p for p in row.get("parts") or [] if p is not None]


def has_views(card: dict) -> bool:
    return has_map(card) and bool(card["map"].get("views"))


def parts_have_text(card: dict) -> bool:
    """Parts described in the card (text): component-map-parts prints one block per part instead of the table."""
    return any("text" in p for p in parts(card))


def map_page(card: dict) -> str:
    """The page of component-map, -parts and -cases: map.page, else the card's architecture page."""
    return (card["map"].get("page") or card.get("architecture") or "").partition("#")[0]


def queries_page(card: dict) -> str:
    """The page of component-map-queries: map.queries_page, else map_page."""
    return card["map"].get("queries_page") or map_page(card)


def monitor_page(card: dict) -> str:
    """The page of component-map-monitor: map.monitor_page, else map_page."""
    return card["map"].get("monitor_page") or map_page(card)


def monitor_cases(card: dict) -> list[dict]:
    """monitor_queries entries (the ones component-map-monitor prints)."""
    return [q for q in card.get("monitor_queries") or [] if isinstance(q, dict) and q.get("id")]


def query_cases(card: dict) -> list[dict]:
    """bad_queries entries that have steps (the ones component-map-queries prints)."""
    return [q for q in card.get("bad_queries") or [] if isinstance(q, dict) and q.get("steps")]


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
        if p.get("scope"):
            e["scope"] = p["scope"]
        e["signals"] = [s["id"] for s in a["signals"]]
        if p.get("counters"):
            e["counters"] = list(p["counters"])
        e["silent_failures"] = len(a["silent"])
        e["blind_spots"] = len(a["blind"])
        out_parts.append(e)

    def flow(f: dict) -> dict:
        e = {"from": f["from"], "to": f["to"]}
        for k in ("to_name", "kind", "view"):
            if f.get(k):
                e[k] = f[k]
        if "cites" in f:
            e["cites"] = list(f["cites"])
        else:
            e["evidence"] = f["evidence"]
        return e
    flows = [flow(f) for f in card["map"].get("flows") or []]
    cases = [{"id": c["id"], "title": c["title"], "report": c["report"],
              "steps": [st["part"] for st in c.get("steps") or []], "signals": list(c.get("signals") or [])}
             for c in card["map"].get("cases") or []]
    out = {}
    if card["map"].get("basis"):
        out["basis"] = card["map"]["basis"]
    if card["map"].get("views"):
        out["views"] = [{"id": v["id"], "title": v["title"]} for v in card["map"]["views"]]
    out.update({"rows": [{"id": r["id"], "title": r["title"], "parts": row_parts(r)} for r in card["map"]["rows"]],
                "parts": out_parts, "flows": flows, "cases": cases})
    queries = [{"id": q["id"], "case": q["case"], "steps": [st["part"] for st in q["steps"]],
                "spreads": [{"via": sp["via"], "to": sp["to"]} for sp in q.get("spreads") or []],
                "continues": list(q.get("continues") or [])} for q in query_cases(card)]
    if queries:
        out["queries"] = queries
    ov = card["map"].get("other_versions")
    if ov:
        out["other_versions"] = {
            "parts": [{"id": p["id"], "name": p["name"], "versions": C.version_range_text(p.get("versions") or {})}
                      for p in ov.get("parts") or []],
            "flows": [dict(flow(f), versions=C.version_range_text(f.get("versions") or {})) for f in ov.get("flows") or []]}
    return out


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
                if pid is None:   # a blank cell
                    continue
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


# ---------- the second drawing: cards with map.views ----------
MIN_FONT = 10.0     # no text is drawn smaller than this; a longer text is written another way instead
PORT_GAP = 8        # least distance between two ends of lines on the same side of a box
PORT_SPREAD = 16    # distance between ends when the side has room
PORT_INSET = 12     # ends keep this far from the corners of a box
TITLE_CLEAR = 6     # ends and corridors keep this far right of a row title
CORR_HALF = 9       # corridors sit within ±CORR_HALF of the middle of the gap between two columns
CORR_MAX = 4        # corridors one gap holds (spread over 2·CORR_HALF: at least 6 apart)
CORR_MAX_THICK = 3  # ... when a blocks line is among them (at least 8 apart)
PARALLEL_GAP = 6    # least distance between two parallel segments that run side by side
PARALLEL_GAP_THICK = 8   # ... when both are blocks lines
PARALLEL_RUN = 30   # side by side means overlapping longer than this
NAME2_SIZE = 13     # a name on two lines
COUNT2_Y = 50       # the count line under a name on two lines


def view_count_texts(card: dict, p: dict, a: dict) -> list[str]:
    """The second line of a box (signals of this card, status counters), the usual form first, shorter forms after."""
    if is_external(p):
        return ["行程外"]
    ns, nc = len(a["signals"]), len(p.get("counters") or [])
    if ns and nc:
        return [f"訊號 {ns}｜計數 {nc}", f"訊號{ns}｜計數{nc}"]
    if ns:
        return [f"訊號 {ns}"]
    if nc:
        return [f"沒有訊號｜計數 {nc}", f"無訊號｜計數 {nc}", f"無訊號｜計數{nc}"]
    return ["沒有訊號"]


def split_name(name: str) -> tuple[str, str]:
    """Two lines for a name that does not fit on one: at the space nearest the middle, else in the middle."""
    spaces = [i for i, ch in enumerate(name) if ch == " "]
    if spaces:
        i = min(spaces, key=lambda k: abs(k - len(name) / 2))
        return name[:i], name[i + 1:]
    i = (len(name) + 1) // 2
    return name[:i], name[i:]


class ViewLayout:
    """Grid positions, ports, corridors and lanes for one picture of a card with map.views.

    `flows` are the lines this picture draws, `badges` {part id: label} the numbered boxes (a query), `gap_h`
    the height of every gap between rows, the same for every picture of the card (card_gap_heights) so the boxes
    stay put. Lines: next to each other in a row (or with only blanks between) a straight line between the sides;
    otherwise out of the bottom / top of a box, along a lane in the gap between rows, into the top / bottom of the
    other box; a line that skips rows runs down a corridor between two columns. Ends on the same side of a box
    are at least PORT_GAP apart, ends and corridors keep clear of the row titles."""

    def __init__(self, card: dict, flows: list[dict], badges: dict | None = None, gap_h: dict | None = None):
        self.card = card
        names = part_names(card)
        self.rows = card["map"]["rows"]
        self.nodes: dict[str, Node] = {}
        self.cell: dict[tuple, Node] = {}
        for r, row in enumerate(self.rows):
            for c, pid in enumerate(row["parts"]):
                if pid is not None:
                    self.nodes[pid] = self.cell[(r, c)] = Node(pid, names[pid], r, c)
        self.cols = max(len(row["parts"]) for row in self.rows)
        self.nw = (W - 2 * M - 2 * PAD - (self.cols - 1) * GX) / self.cols
        for n in self.nodes.values():
            n.w, n.x = self.nw, self.col_x(n.col)
        self.flows = list(flows)
        self.badges = badges or {}
        self.title_end = {r: M + PAD + text_width(row_label(row), TITLE_SIZE, True) for r, row in enumerate(self.rows)}
        self.fixed_gap_h = gap_h
        self._route()

    def col_x(self, c: int) -> float:
        return M + PAD + c * (self.nw + GX)

    def badge_w(self, key: str) -> float:
        label = self.badges.get(key)
        return max(BADGE_R * 2, text_width(label, BADGE_SIZE, True) + 10) if label else 0.0

    def _side_range(self, n: Node, side: str) -> tuple[float, float]:
        """Where ends may sit on one side of a box: away from the corners, the row title and the step badge."""
        lo, hi = n.x + PORT_INSET, n.x + n.w - PORT_INSET
        if side == "top":
            if n.x < self.title_end[n.row] + TITLE_CLEAR:
                lo = max(lo, self.title_end[n.row] + TITLE_CLEAR)
            if n.key in self.badges:
                hi = min(hi, n.x + n.w - self.badge_w(n.key) - 6)
        return lo, hi

    def _between_blank(self, a: Node, b: Node) -> bool:
        lo, hi = sorted((a.col, b.col))
        return all((a.row, c) not in self.cell for c in range(lo + 1, hi))

    def _route(self):
        nrows = len(self.rows)
        edges = []
        for i, f in enumerate(self.flows):
            a, b = self.nodes[f["from"]], self.nodes[f["to"]]
            e = {"i": i, "flow": f, "a": a, "b": b}
            if a.row == b.row and self._between_blank(a, b):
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
        self._corridors()
        self._finish()
        # the order of the lanes inside each corridor: the one with the fewest crossings
        for k, group in self._corr_groups.items():
            if len(group) < 2 or len(group) > CORR_MAX:
                continue
            xs = sorted(e["corridor"] for e in group)
            best, best_n = [e["corridor"] for e in group], crossings(self)
            for perm in set(itertools.permutations(xs)):
                if any(abs(perm[i] - perm[j]) < 1e-6 and min(group[i]["gaps"]) <= max(group[j]["gaps"])
                       and min(group[j]["gaps"]) <= max(group[i]["gaps"])
                       for i in range(len(group)) for j in range(i + 1, len(group))):
                    continue   # two corridors whose spans overlap on the same x
                for e, x in zip(group, perm):
                    e["corridor"] = x
                self._finish()
                n = crossings(self)
                if n < best_n:
                    best, best_n = list(perm), n
            for e, x in zip(group, best):
                e["corridor"] = x
            self._finish()

    def _finish(self):
        """Ports, gap heights, row positions and lanes once the corridors are set."""
        nrows = len(self.rows)
        edges = self.edges
        for e in edges:
            e.pop("lane", None)
        self._ports()
        # lanes per gap; the gap heights are the card's (every picture the same) when given
        gap_edges: dict[int, list] = {}
        for e in edges:
            if e["kind"] == "ortho":
                for g in e["gaps"]:
                    gap_edges.setdefault(g, []).append(e)
        self.lanes_needed = {g: len(gap_edges.get(g, [])) for g in range(nrows + 1)}
        self.gap_h = {}
        for g in range(nrows + 1):
            base = 30 if 0 < g < nrows else 8
            need = max(base, LANE * (self.lanes_needed[g] + 1))
            self.gap_h[g] = max(need, (self.fixed_gap_h or {}).get(g, 0))
        y = M
        self.band_y = {}
        for r in range(nrows):
            y += self.gap_h[r]
            self.band_y[r] = y
            y += HEAD + NH + BPAD
        self.gap_top = {g: (self.band_y[g] - self.gap_h[g]) if g < nrows else y for g in range(nrows + 1)}
        y += self.gap_h[nrows]
        self.legend_y = y + 8
        for n in self.nodes.values():
            n.y = self.band_y[n.row] + HEAD
        for g, es in gap_edges.items():
            order = self._lane_order(g, es)
            for k, e in enumerate(order):
                e.setdefault("lane", {})[g] = self.gap_top[g] + (k + 1) * self.gap_h[g] / (len(order) + 1)
        pairs: dict[frozenset, list] = {}
        for e in edges:
            if e["kind"] == "straight":
                pairs.setdefault(frozenset((e["a"].key, e["b"].key)), []).append(e)
        for es in pairs.values():
            for k, e in enumerate(es):
                e["dy"] = 0 if len(es) == 1 else (k - (len(es) - 1) / 2) * 12

    def _corridors(self):
        """A corridor (the vertical part of a line that skips rows) between two columns, clear of the row titles
        of the rows it passes, as close to both ends as possible. Corridors in the same gap whose spans overlap
        take different lanes; the lanes a gap uses are spread evenly over its width (CORR_MAX lanes at most, or
        CORR_MAX_THICK with a blocks line among them, so neighbours stay PARALLEL_GAP / PARALLEL_GAP_THICK apart)."""
        used: dict[int, list] = {}   # boundary -> [(first gap, last gap, lane, blocks, edge)]
        for e in self.edges:
            if e["kind"] != "ortho" or len(e["gaps"]) != 2:
                continue
            a, b = e["a"], e["b"]
            g1, g2 = sorted(e["gaps"])
            thick = e["flow"].get("kind") == "blocks"
            passed = range(min(a.row, b.row) + 1, max(a.row, b.row))
            cands = []
            for k in range(1, self.cols):
                x = self.col_x(k) - GX / 2
                if any(x - CORR_HALF < self.title_end[r] + TITLE_CLEAR for r in passed):
                    continue
                cands.append((abs(x - a.cx) + abs(x - b.cx), k, x))
            cands.sort()
            pick = None
            for _, k, x in cands:
                here = used.get(k, [])
                taken = {ln for lo, hi, ln, _, _ in here if lo <= g2 and g1 <= hi}
                lane = next(i for i in range(len(here) + 1) if i not in taken)
                lanes = max([ln for _, _, ln, _, _ in here] + [lane]) + 1
                limit = CORR_MAX_THICK if thick or any(t for *_, t, _ in here) else CORR_MAX
                if lanes <= limit:
                    pick = (k, lane)
                    break
            if pick is None:   # no corridor with room: the layout checks report it
                k = cands[0][1] if cands else 1
                here = used.get(k, [])
                taken = {ln for lo, hi, ln, _, _ in here if lo <= g2 and g1 <= hi}
                pick = (k, next(i for i in range(len(here) + 1) if i not in taken))
            used.setdefault(pick[0], []).append((g1, g2, pick[1], thick, e))
        self._corr_groups = {k: [e for *_, e in here] for k, here in used.items()}
        for k, here in used.items():
            n = max(ln for _, _, ln, _, _ in here) + 1
            x = self.col_x(k) - GX / 2
            for _, _, ln, _, e in here:
                e["corridor"] = x if n == 1 else x - CORR_HALF + 2 * CORR_HALF * ln / (n - 1)

    def _ports(self):
        """Ends on the top and bottom sides. The bottom of a box and the top of the box under it share one gap and
        one column, so their ends are placed together and never coincide; both ends of a line that goes straight
        down to the next row share one x. Ends are ordered by where their lane heads."""
        groups: dict[tuple, list] = {}
        for e in self.edges:
            if e["kind"] != "ortho":
                continue
            for end, node, side in (("a", e["a"], e["sides"][0]), ("b", e["b"], e["sides"][1])):
                gap = node.row + 1 if side == "bottom" else node.row
                groups.setdefault((gap, node.col), []).append((e, end, node, side))
        for (gap, col), users in groups.items():
            units: dict[int, dict] = {}
            for e, end, node, side in users:
                u = units.setdefault(e["i"], {"ends": [], "e": e})
                u["ends"].append((end, node, side))
            lo, hi = self.col_x(col) + PORT_INSET, self.col_x(col) + self.nw - PORT_INSET
            for u in units.values():
                for end, node, side in u["ends"]:
                    l2, h2 = self._side_range(node, side)
                    lo, hi = max(lo, l2), min(hi, h2)
                e = u["e"]
                if len(u["ends"]) == 2:
                    u["toward"] = e["a"].cx
                elif "corridor" in e:
                    u["toward"] = e["corridor"]
                else:
                    other = e["b"] if u["ends"][0][0] == "a" else e["a"]
                    u["toward"] = other.cx
            order = sorted(units.values(), key=lambda u: (u["toward"], u["e"]["i"]))
            n = len(order)
            cx = self.col_x(col) + self.nw / 2
            if hi < lo:
                hi = lo
            step = 0.0 if n == 1 else min(PORT_SPREAD, (hi - lo) / (n - 1))
            total = step * (n - 1)
            start = min(max(cx - total / 2, lo), hi - total)
            for k, u in enumerate(order):
                for end, _, _ in u["ends"]:
                    u["e"]["px_" + end] = start + k * step

    def _gap_shape(self, e: dict, g: int) -> tuple[float, float, list]:
        return Layout._gap_shape(self, e, g)

    def _crossings_in_gap(self, perm: list, shapes: dict) -> int:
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
        return n

    def _lane_order(self, g: int, es: list) -> list:
        """The order of the lanes in one gap with the fewest crossings: every order up to 6 lines; more lines start
        from the best of a few sorted orders and move single lanes while that lowers the count."""
        shapes = {id(e): self._gap_shape(e, g) for e in es}
        if len(es) <= 6:
            best, best_n = es, None
            for perm in itertools.permutations(es):
                n = self._crossings_in_gap(list(perm), shapes)
                if best_n is None or n < best_n:
                    best, best_n = list(perm), n
            return best
        starts = [list(es)]
        for key in (lambda e: shapes[id(e)][0], lambda e: shapes[id(e)][1],
                    lambda e: (shapes[id(e)][0] + shapes[id(e)][1]) / 2, lambda e: shapes[id(e)][1] - shapes[id(e)][0]):
            starts.append(sorted(es, key=key))
        best = min(starts, key=lambda p: self._crossings_in_gap(p, shapes))
        best_n = self._crossings_in_gap(best, shapes)
        improved = True
        while improved and best_n:
            improved = False
            for i in range(len(best)):
                for j in range(len(best)):
                    if i == j:
                        continue
                    cand = best[:i] + best[i + 1:]
                    cand.insert(j, best[i])
                    n = self._crossings_in_gap(cand, shapes)
                    if n < best_n:
                        best, best_n, improved = cand, n, True
                        break
                if improved:
                    break
        return best

    def points(self, e: dict, lanes: dict | None = None) -> list[tuple[float, float]]:
        a, b = e["a"], e["b"]
        if e["kind"] == "straight":
            y = a.y + NH / 2 + e.get("dy", 0)
            if a.col < b.col:
                return [(a.x + a.w, y), (b.x, y)]
            return [(a.x, y), (b.x + b.w, y)]
        return Layout.points(self, e, lanes)

    @property
    def height(self) -> float:
        return self.legend_y + 16


def segments(lay) -> list[tuple[int, tuple[float, float, float, float]]]:
    """(edge index, (x1, y1, x2, y2)) of every drawn segment that has a length."""
    out = []
    for e in lay.edges:
        pts = lay.points(e)
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            if abs(x1 - x2) > 1e-6 or abs(y1 - y2) > 1e-6:
                out.append((e["i"], (x1, y1, x2, y2)))
    return out


def crossings(lay) -> int:
    """How many times two lines cross (a horizontal and a vertical segment of different lines meeting inside both)."""
    segs = segments(lay)
    hs = [(i, s) for i, s in segs if abs(s[1] - s[3]) < 1e-6]
    vs = [(i, s) for i, s in segs if abs(s[0] - s[2]) < 1e-6]
    n = 0
    for i, (x1, y, x2, _) in hs:
        lx, hx = sorted((x1, x2))
        for j, (x, y1, _, y2) in vs:
            if i == j:
                continue
            ly, hy = sorted((y1, y2))
            if lx + 1e-6 < x < hx - 1e-6 and ly + 1e-6 < y < hy - 1e-6:
                n += 1
    return n


# ---------- SVG ----------
def svg(card: dict, case: dict | None = None, uid: str | None = None, view: str | None = None,
        query: dict | None = None, link: str = "") -> str:
    """The map as one line of inline SVG. With `case`, the parts its steps pass are highlighted and numbered.
    A card with map.views is drawn by svg_view: `view` draws only that view's flows, `query` (a bad_queries entry
    with steps) numbers its steps and outlines its spreads; `link` goes before #part-<id> in the box links."""
    if has_views(card):
        return svg_view(card, view, query, uid, link)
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


def layout_problems(lay) -> list[str]:
    """What the layout checks reject in one picture: a segment through a box or a row title, two ends on the same
    side of a box closer than PORT_GAP, two segments of different lines on top of each other."""
    out = []
    segs = segments(lay)
    boxes = [(n.key, n.x, n.y, n.x + n.w, n.y + NH) for n in lay.nodes.values()]
    titles = [(f"row {r}", M + PAD, lay.band_y[r] + 5, lay.title_end[r], lay.band_y[r] + 24) for r in range(len(lay.rows))]
    for i, (x1, y1, x2, y2) in segs:
        lx, hx, ly, hy = min(x1, x2), max(x1, x2), min(y1, y2), max(y1, y2)
        f = lay.flows[i]
        for key, bx1, by1, bx2, by2 in boxes + titles:
            if lx < bx2 - 1e-6 and bx1 + 1e-6 < hx and ly < by2 - 1e-6 and by1 + 1e-6 < hy or \
                    (lx == hx and bx1 < lx < bx2 and ly < by2 and by1 < hy and not (hy <= by1 + 1e-6 or ly >= by2 - 1e-6)) or \
                    (ly == hy and by1 < ly < by2 and lx < bx2 and bx1 < hx and not (hx <= bx1 + 1e-6 or lx >= bx2 - 1e-6)):
                out.append(f"{f['from']} → {f['to']} 穿過 {key}")
    sides: dict[tuple, list] = {}
    for e in lay.edges:
        if e["kind"] != "ortho":
            continue
        for end, node, side in (("a", e["a"], e["sides"][0]), ("b", e["b"], e["sides"][1])):
            sides.setdefault((node.key, side), []).append(e["px_" + end])
    for (key, side), xs in sides.items():
        n = lay.nodes[key]
        lo, hi = lay._side_range(n, side) if hasattr(lay, "_side_range") else (n.x, n.x + n.w)
        out += [f"{key} 的 {side} 落點 {x:.1f} 不在可用的範圍（{lo:.1f}–{hi:.1f}）" for x in xs
                if x < lo - 1e-6 or x > hi + 1e-6]
        xs = sorted(xs)
        for x1, x2 in zip(xs, xs[1:]):
            if x2 - x1 < PORT_GAP - 1e-6:
                out.append(f"{key} 的 {side} 兩個落點只隔 {x2 - x1:.1f}")
    for k, (i, a) in enumerate(segs):
        for j, b in segs[k + 1:]:
            if i == j:
                continue
            if abs(a[0] - a[2]) < 1e-6 and abs(b[0] - b[2]) < 1e-6 and abs(a[0] - b[0]) < 1e-6:
                lo, hi = max(min(a[1], a[3]), min(b[1], b[3])), min(max(a[1], a[3]), max(b[1], b[3]))
            elif abs(a[1] - a[3]) < 1e-6 and abs(b[1] - b[3]) < 1e-6 and abs(a[1] - b[1]) < 1e-6:
                lo, hi = max(min(a[0], a[2]), min(b[0], b[2])), min(max(a[0], a[2]), max(b[0], b[2]))
            else:
                continue
            if hi - lo > 1e-6:
                out.append(f"{lay.flows[i]['from']} → {lay.flows[i]['to']} 和 {lay.flows[j]['from']} → {lay.flows[j]['to']} 重疊")
    out += [f"{a} 和 {b} 並行 {run:.0f}，只隔 {d:.1f}" for a, b, d, run in close_parallels(lay)]
    return out


def close_parallels(lay) -> list[tuple[str, str, float, float]]:
    """Segments of two lines that run side by side (same direction, overlapping longer than PARALLEL_RUN) closer
    than PARALLEL_GAP (PARALLEL_GAP_THICK when both are blocks lines): (line, line, distance, overlap)."""
    segs = segments(lay)
    out = []
    name = lambda i: f"{lay.flows[i]['from']} → {lay.flows[i]['to']}"  # noqa: E731
    for k, (i, a) in enumerate(segs):
        for j, b in segs[k + 1:]:
            if i == j:
                continue
            if abs(a[0] - a[2]) < 1e-6 and abs(b[0] - b[2]) < 1e-6:
                d = abs(a[0] - b[0])
                lo, hi = max(min(a[1], a[3]), min(b[1], b[3])), min(max(a[1], a[3]), max(b[1], b[3]))
            elif abs(a[1] - a[3]) < 1e-6 and abs(b[1] - b[3]) < 1e-6:
                d = abs(a[1] - b[1])
                lo, hi = max(min(a[0], a[2]), min(b[0], b[2])), min(max(a[0], a[2]), max(b[0], b[2]))
            else:
                continue
            thick = lay.flows[i].get("kind") == "blocks" and lay.flows[j].get("kind") == "blocks"
            if hi - lo > PARALLEL_RUN and 1e-6 < d < (PARALLEL_GAP_THICK if thick else PARALLEL_GAP) - 1e-6:
                out.append((name(i), name(j), d, hi - lo))
    return out


# ---------- SVG: cards with map.views ----------
KIND_TEXT = {"handoff": "交給", "blocks": "卡住時影響"}
LEGEND = {
    "handoff": "細線箭頭：交給對方",
    "blocks": "粗線平頭：起點卡住、用完或被佔住時，終點受影響",
    "dashed": "虛線：推論，沒有依據",
    "dim-view": "淡色：這張圖沒有畫到線的元件",
    "step": "強調色＋數字：這種查詢經過的元件，數字是步驟",
    "spread": "框線：被波及的元件，見下方的表",
    "dim-query": "淡色：這種查詢沒有碰到的元件",
    "ext": "虛線框：行程外，不可點",
    "mq-step": "強調色＋數字：這個監控查詢依序讀到的元件，數字是步驟",
    "mq-all": "強調色＋數字：有監控查詢讀到的元件，數字是讀到它的項目數",
    "dim-mq": "淡色：沒有監控查詢讀到的元件",
}


def query_parts(card: dict, q: dict) -> tuple[dict[str, list[int]], list[str]]:
    """({part id: [step numbers]}, [part ids of spreads that are not steps]) for one bad query."""
    steps: dict[str, list[int]] = {}
    for n, st in enumerate(q.get("steps") or [], 1):
        steps.setdefault(st["part"], []).append(n)
    ids = {p["id"] for p in parts(card)}
    spread = []
    for sp in q.get("spreads") or []:
        for k in ("via", "to"):
            pid = sp.get(k)
            if pid in ids and pid not in steps and pid not in spread:
                spread.append(pid)
    return steps, spread


def figure_flows(card: dict, view: str | None = None, query: dict | None = None) -> list[dict]:
    """The lines one picture draws: a view's flows; for a query the flows (all views) whose two ends are both
    steps or spreads of it; all flows otherwise."""
    flows = card["map"].get("flows") or []
    if view:
        return [f for f in flows if f.get("view") == view]
    if query and query.get("_monitor"):
        return []   # monitor pictures draw no lines, so they never change the card's gap heights
    if query:
        steps, spread = query_parts(card, query)
        keep = set(steps) | set(spread)
        return [f for f in flows if f["from"] in keep and f["to"] in keep]
    return list(flows)


def _badges(card: dict, query: dict | None) -> dict[str, str]:
    if not query:
        return {}
    if "_badges" in query:
        return dict(query["_badges"])
    return {pid: "·".join(str(k) for k in ns) for pid, ns in query_parts(card, query)[0].items()}


_GAP_CACHE: dict = {}


def card_gap_heights(card: dict) -> dict[int, float]:
    """The gap heights every picture of the card uses: for each gap the most any view or query picture needs."""
    key = (card.get("id"), id(card))
    if key not in _GAP_CACHE:
        figs = [(v["id"], None) for v in card["map"].get("views") or []] + [(None, q) for q in query_cases(card)]
        out: dict[int, float] = {}
        for view, q in figs or [(None, None)]:
            lay = ViewLayout(card, figure_flows(card, view, q), _badges(card, q))
            for g, h in lay.gap_h.items():
                out[g] = max(out.get(g, 0), h)
        _GAP_CACHE.clear()
        _GAP_CACHE[key] = out
    return _GAP_CACHE[key]


def view_layout(card: dict, view: str | None = None, query: dict | None = None) -> ViewLayout:
    return ViewLayout(card, figure_flows(card, view, query), _badges(card, query), card_gap_heights(card))


def _legend(items: list[tuple[str, str]], y0: float, uid: str) -> tuple[list[str], float]:
    """Legend samples and labels, wrapped onto more lines when they do not fit; returns (svg, bottom y)."""
    out = []
    x, y = M + 4, y0
    for kind, label in items:
        need = 36 + text_width(label, LEGEND_SIZE) + 24
        if x > M + 4 and x + need - 24 > W - M:
            x, y = M + 4, y + 22
        if kind in ("handoff", "blocks", "dashed"):
            cls = {"handoff": "cm-ln", "blocks": "cm-ln cm-ln-blocks", "dashed": "cm-ln cm-ln-inferred"}[kind]
            mk = "bar" if kind == "blocks" else "ah"
            out.append(f'<path class="{cls}" d="M{x:.1f} {y:.1f} L{x + 28:.1f} {y:.1f}" marker-end="url(#{uid}-{mk})"/>')
        elif kind == "step":
            out.append(f'<rect class="cm-node cm-node-step" x="{x:.1f}" y="{y - 7:.1f}" width="28" height="14" rx="3"/>')
        elif kind == "spread":
            out.append(f'<rect class="cm-node cm-node-spread" x="{x:.1f}" y="{y - 7:.1f}" width="28" height="14" rx="3"/>')
        elif kind == "ext":
            out.append(f'<rect class="cm-node-ext" x="{x:.1f}" y="{y - 7:.1f}" width="28" height="14" rx="3"/>')
        else:
            out.append(f'<rect class="cm-node cm-dim" x="{x:.1f}" y="{y - 7:.1f}" width="28" height="14" rx="3"/>')
        out.append(f'<text class="cm-legend" x="{x + 36:.1f}" y="{y + 4:.1f}">{esc(label)}</text>')
        x += need
    return out, y + 12


def _box_text(card: dict, n: Node, p: dict, a: dict) -> str:
    """The name (one line, or two when one line would need a font under MIN_FONT) and the count line."""
    room = n.w - 12
    out = []
    count_y = 44
    if _fit(n.name, NAME_SIZE, True, room) >= MIN_FONT:
        out.append(f'<text class="cm-name" x="{n.cx:.1f}" y="{n.y + 24:.1f}" text-anchor="middle" '
                   f'{_size_attr(n.name, NAME_SIZE, True, room)}>{esc(n.name)}</text>')
    else:
        l1, l2 = split_name(n.name)
        size = min(NAME2_SIZE, _fit(l1, NAME2_SIZE, True, room), _fit(l2, NAME2_SIZE, True, room))
        for k, line in enumerate((l1, l2)):
            out.append(f'<text class="cm-name" x="{n.cx:.1f}" y="{n.y + 19 + 15 * k:.1f}" text-anchor="middle" '
                       f'style="font-size:{size:.1f}px">{esc(line)}</text>')
        count_y = COUNT2_Y
    texts = view_count_texts(card, p, a)
    ct = next((t for t in texts if _fit(t, COUNT_SIZE, False, room) >= MIN_FONT), texts[-1])
    out.append(f'<text class="cm-count" x="{n.cx:.1f}" y="{n.y + count_y:.1f}" text-anchor="middle" '
               f'{_size_attr(ct, COUNT_SIZE, False, room)}>{esc(ct)}</text>')
    return "".join(out)


def svg_view(card: dict, view: str | None = None, query: dict | None = None, uid: str | None = None,
             link: str = "") -> str:
    """One picture of a card with map.views: a view's flows, or a query's steps (numbered), spreads (outlined)
    and the flows between them. Boxes no drawn line touches (a view) or the query does not reach are faded.
    `link` is put before #part-<id> when the boxes link to another page."""
    L = view_layout(card, view, query)
    vt = {v["id"]: v["title"] for v in card["map"].get("views") or []}
    uid = uid or f"cm-{card['id']}-" + (f"v-{view}" if view else f"q-{query['id']}" if query else "all")
    asg = assignments(card)
    pmap = {p["id"]: p for p in parts(card)}
    steps, spread = query_parts(card, query) if query else ({}, [])
    ends = {f["from"] for f in L.flows} | {f["to"] for f in L.flows}
    lit = (set(steps) | set(spread)) if query else ends
    title = card["name"] + "：" + (vt.get(view, "") if view else query["case"] if query else "元件地圖")
    out = [f'<svg class="cm" viewBox="0 0 {W} @H@" role="img" aria-label="{esc(title)}">',
           f'<defs><marker id="{uid}-ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
           f'orient="auto-start-reverse"><path class="cm-ah" d="M0 0 10 5 0 10z"/></marker>'
           f'<marker id="{uid}-bar" viewBox="0 0 4 14" refX="3.5" refY="7" markerWidth="4" markerHeight="14" '
           f'markerUnits="userSpaceOnUse" orient="auto"><rect class="cm-bar" x="0" y="0" width="4" height="14"/>'
           f'</marker></defs>']
    for r, row in enumerate(L.rows):
        by = L.band_y[r]
        out.append(f'<rect class="cm-band" x="{M}" y="{by:.1f}" width="{W - 2 * M}" height="{HEAD + NH + BPAD}" rx="6"/>')
        out.append(f'<text class="cm-row" x="{M + PAD}" y="{by + 19:.1f}">{esc(row_label(row))}</text>')
    for e in L.edges:
        f = e["flow"]
        d = "M" + " L".join(f"{x:.1f} {y:.1f}" for x, y in L.points(e))
        blocks = f.get("kind") == "blocks"
        cls = "cm-ln" + (" cm-ln-blocks" if blocks else "") + (" cm-ln-inferred" if f.get("evidence") == "inferred" else "")
        tip = f"{e['a'].name} → {e['b'].name}（{KIND_TEXT.get(f.get('kind'), '')}）：{f['text']}"
        out.append(f'<g class="cm-edge"><title>{esc(tip)}</title>'
                   f'<path class="{cls}" d="{d}" marker-end="url(#{uid}-{"bar" if blocks else "ah"})"/></g>')
    for n in L.nodes.values():
        p = pmap[n.key]
        if is_external(p):   # a system map's end outside the processes: dashed, grey, not a link
            out.append(f'<g class="cm-ext{"" if n.key in lit else " cm-dim"}"><title>{esc(p.get("title") or n.name)}（行程外）</title>'
                       f'<rect class="cm-node-ext" x="{n.x:.1f}" y="{n.y:.1f}" width="{n.w:.1f}" height="{NH}" rx="6"/>'
                       + _box_text(card, n, p, asg[n.key]) + "</g>")
            continue
        cls = "cm-node" + (" cm-node-step" if n.key in steps else " cm-node-spread" if n.key in spread else "")
        link_cls = "cm-link" + ("" if n.key in lit else " cm-dim")
        out.append(f'<a class="{link_cls}" href="{link}#part-{n.key}"><title>{esc(p.get("title") or n.name)}</title>'
                   f'<rect class="{cls}" x="{n.x:.1f}" y="{n.y:.1f}" width="{n.w:.1f}" height="{NH}" rx="6"/>'
                   + _box_text(card, n, p, asg[n.key]))
        if n.key in steps:
            label = L.badges.get(n.key) or "·".join(str(k) for k in steps[n.key])
            bw = L.badge_w(n.key)
            bx, byy = n.x + n.w - bw / 2 - 4, n.y + 2
            if bw == BADGE_R * 2:
                out.append(f'<circle class="cm-badge" cx="{bx:.1f}" cy="{byy:.1f}" r="{BADGE_R}"/>')
            else:
                out.append(f'<rect class="cm-badge" x="{bx - bw / 2:.1f}" y="{byy - BADGE_R:.1f}" width="{bw:.1f}" '
                           f'height="{BADGE_R * 2}" rx="{BADGE_R}"/>')
            out.append(f'<text class="cm-badge-t" x="{bx:.1f}" y="{byy + 4:.1f}" text-anchor="middle">{esc(label)}</text>')
        out.append("</a>")
    items = [] if query and query.get("_monitor") else [("handoff", LEGEND["handoff"]), ("blocks", LEGEND["blocks"])]
    if any(f.get("evidence") == "inferred" for f in L.flows):
        items.append(("dashed", LEGEND["dashed"]))
    if query and query.get("_monitor"):
        items.append(("step", LEGEND["mq-all" if "_badges" in query else "mq-step"]))
    elif query:
        items.append(("step", LEGEND["step"]))
        if spread:
            items.append(("spread", LEGEND["spread"]))
    if any(k not in lit for k in L.nodes):
        items.append(("dim", LEGEND["dim-mq" if query and query.get("_monitor") else
                              "dim-query" if query else "dim-view"]))
    if any(is_external(pmap[k]) for k in L.nodes):
        items.append(("ext", LEGEND["ext"]))
    leg, bottom = _legend(items, L.legend_y, uid)
    out += leg
    out.append("</svg>")
    return "".join(out).replace("@H@", f"{bottom + 8:.0f}", 1)


def figure_view(card: dict, view: str | None = None, query: dict | None = None, link: str = "") -> str:
    return (f'<figure class="at-fig at-cm" markdown="0"><div class="at-fig-scroll">\n'
            f'{svg_view(card, view, query, link=link)}\n</div></figure>')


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


# ---------- Markdown: cards with views, parts with text, bad queries with steps ----------
def _usage_page(card: dict) -> str | None:
    """docs/usage/<page> of the card (tools/build_pages.py DB_PAGES), where #m-<mechanism> and #f-<failure mode> are."""
    import build_pages   # noqa: PLC0415 - build_pages imports this module through build_map
    page = build_pages.DB_PAGES.get(card["id"])
    return f"usage/{page[1]}" if page else None


def cite_link(card: dict, cid: str, page_uri: str) -> str:
    """A mechanism (its name) or a failure mode (its id) linked to the usage page."""
    mechs = {m.get("id"): m for m in card.get("mechanisms") or []}
    usage = _usage_page(card)
    if cid in mechs:
        return f"[{mechs[cid]['name']}]({rel(page_uri, usage)}#m-{cid})" if usage else mechs[cid]["name"]
    return f"[`{cid}`]({rel(page_uri, usage)}#f-{cid})" if usage else f"`{cid}`"


def versions_text(v: dict) -> str:
    """The version chip (as on the generated pages), the note and its footnotes."""
    out = f'<span class="at-chip at-ver">版本：{C.version_range_text(v)}</span>'
    if v.get("note"):
        out += " " + " ".join(str(v["note"]).split())
    return out + "".join(f"[^{r}]" for r in v.get("refs") or [])


def basis(card: dict, x: dict, page_uri: str) -> str:
    """依據 of one item: the evidence chip with footnotes, or 同 and the mechanisms / failure modes it restates;
    then the versions when the item has them."""
    if "cites" in x:
        out = "同 " + "、".join(cite_link(card, c, page_uri) for c in x["cites"])
    else:
        out = chip(x["evidence"]) + notes(x)
    if x.get("versions"):
        out += " " + versions_text(x["versions"])
    return out


def sentence(x: dict) -> str:
    """The text on one line; an inferred item adds 缺： and what is missing."""
    out = " ".join(str(x["text"]).split())
    if x.get("evidence") == "inferred" and x.get("missing"):
        out += " 缺：" + " ".join(str(x["missing"]).split())
    return out


def also_lines(card: dict, x: dict, page_uri: str) -> list[str]:
    """Each `also` sentence with its own chip and footnotes."""
    return [f"{sentence(a)} {basis(card, a, page_uri)}" for a in x.get("also") or []]


def page_link(page_uri: str, page: str) -> str:
    """What goes before #anchor to reach `page` from page_uri: nothing on the same page (or when there is none)."""
    return "" if not page or page == page_uri else rel(page_uri, page)


def part_href(card: dict, pid: str, page_uri: str) -> str:
    """#part-<id> on the card's map page, relative from page_uri."""
    return page_link(page_uri, map_page(card)) + f"#part-{pid}"


def part_ref(card: dict, pid: str, page_uri: str) -> str:
    """A part as a link when the card has a map and the id is a part, else the text itself."""
    if has_map(card):
        names = part_names(card)
        if pid in names:
            return f"[{names[pid]}]({part_href(card, pid, page_uri)})"
    return " ".join(str(pid).split())


def counter_defs(card: dict) -> dict:
    """The lines that define the counter names: map.counters, or the top-level counters on a card without map."""
    if has_map(card):
        return card["map"].get("counters") or {}
    top = card.get("counters")
    return top if isinstance(top, dict) else {}


def counter_links(card: dict, names: list[str]) -> str:
    """status names, each with the footnote of the line that defines it when there is one, and its note."""
    defs = counter_defs(card)
    out = []
    for n in names:
        d = defs.get(n) or {}
        out.append(f"`{n}`" + (f"[^{d['ref']}]" if d.get("ref") else "")
                   + (f"（{' '.join(str(d['note']).split())}）" if d.get("note") else ""))
    return "、".join(out)


def signal_refs(card: dict, ids: list[str], page_uri: str) -> str:
    sigs = {s["id"]: s for s in card.get("signals") or []}
    return "；".join(f"[`{s}`]({rel(page_uri, 'components/' + card['id'] + '.md')}#{s})"
                    + (f"（{' '.join(sigs[s]['question'].split())}）" if s in sigs and sigs[s].get("question") else "")
                    for s in ids)


def query_md(card: dict, q: dict, page_uri: str) -> list[str]:
    """The steps and spreads of one bad query. Does not need `map`: without it steps[].part is plain text."""
    out = ["**步驟**", ""]
    for n, st in enumerate(q.get("steps") or [], 1):
        out.append(f"{n}. {part_ref(card, st['part'], page_uri)}：{sentence(st)} {basis(card, st, page_uri)}")
        sub = [f"    - {line}" for line in also_lines(card, st, page_uri)]
        if st.get("counters"):
            sub.append(f"    - status 計數：{counter_links(card, st['counters'])}")
        if st.get("metrics"):
            sub.append("    - exporter 的 metric：" + "、".join(f"`{x}`" for x in st["metrics"]))
        if st.get("signals"):
            sub.append(f"    - 訊號：{signal_refs(card, st['signals'], page_uri)}")
        out += ([""] + sub if sub else []) + [""]
    if q.get("variants"):
        out += ["**變形**", ""]
        for v in q["variants"]:
            out.append(f"- **{' '.join(str(v['name']).split())}**：{sentence(v)} {basis(card, v, page_uri)}")
            sub = [f"    - {line}" for line in also_lines(card, v, page_uri)]
            out += ([""] + sub if sub else []) + [""]
    if q.get("spreads"):
        out += ["**波及誰**", "", "| 經由 | 波及 | 說明 | 依據 |", "|---|---|---|---|"]
        for sp in q["spreads"]:
            text = "<br>".join([cell(sentence(sp))] + [cell(x) for x in also_lines(card, sp, page_uri)])
            out.append(f"| {part_ref(card, sp['via'], page_uri)} | {cell(part_ref(card, sp['to'], page_uri))} | "
                       f"{text} | {basis(card, sp, page_uri)} |")
        out.append("")
    return out


LIMITS_TITLE = "限住它的做法"
LIMITS_MODES_NOTE = ("這種查詢是下面失效模式的成因或成因裡的一方；列出的是限住那個失效模式的做法，"
                     "每個做法管得到的範圍見它自己的「上限」與「代價」。")
LIMITS_NONE = "卡片裡沒有限住這種查詢的做法。"
LIMITS_MODE_NONE = "卡片裡沒有做法指到這個失效模式"


def has_query_limits(card: dict) -> bool:
    """True when some bad query has failure_modes or some usage has queries (only then the section is printed)."""
    return any(q.get("failure_modes") for q in card.get("bad_queries") or [] if isinstance(q, dict)) or \
        any(u.get("queries") for u in card.get("usage") or [] if isinstance(u, dict))


def usage_ref(card: dict, uid: str, page_uri: str) -> str:
    """A usage id linked to its detail block on the usage page (#u-<id>), or to the card's usage when it has none."""
    import build_pages   # noqa: PLC0415
    u = next((x for x in card.get("usage") or [] if x.get("id") == uid), {})
    usage = _usage_page(card)
    if usage and build_pages.has_details(u):
        return f"[`{uid}`]({page_link(page_uri, usage)}#u-{uid})"
    return f"[`{uid}`]({rel(page_uri, 'components/' + card['id'] + '.md')}#usage-{uid})"


def query_limits_md(card: dict, q: dict, page_uri: str) -> list[str]:
    """限住它的做法 of one bad query: the usage items whose queries name it (做法｜作用｜說明), then the failure modes
    it causes (failure_modes) with the usage items that prevent, bound or reduce each. Empty unless the card has
    any failure_modes or queries (has_query_limits)."""
    if not has_query_limits(card):
        return []
    import build_pages   # noqa: PLC0415
    out = [f"**{LIMITS_TITLE}**", ""]
    rows = [(u["id"], x) for u in card.get("usage") or [] for x in u.get("queries") or [] if x.get("query") == q.get("id")]
    if rows:
        out += ["| 做法 | 作用 | 說明 |", "|---|---|---|"]
        out += [f"| {usage_ref(card, uid, page_uri)} | {cell(x['effect'])} | {cell(sentence(x))} {basis(card, x, page_uri)} |"
                for uid, x in rows]
        out.append("")
    fms = q.get("failure_modes") or []
    if fms:
        out += [LIMITS_MODES_NOTE, ""]
        for f in fms:
            out.append(f"- {cite_link(card, f['id'], page_uri)}：{' '.join(str(f['why']).split())}")
            subs = []
            for k, label in build_pages.CONSEQUENCE_LABELS:
                if k == "related":
                    continue
                ids = [u["id"] for u in card.get("usage") or [] if f["id"] in (u.get(k) or [])]
                if ids:
                    subs.append(f"    - {label}" + "、".join(usage_ref(card, i, page_uri) for i in ids))
            out += subs or [f"    - {LIMITS_MODE_NONE}"]
        out.append("")
    if not rows and not fms:
        out += [LIMITS_NONE, ""]
    return out


def not_covered_md(card: dict, page_uri: str) -> list[str]:
    """not_covered_queries: situations studied but not written up as a kind of query. Does not need `map`."""
    items = card.get("not_covered_queries") or []
    if not items:
        return []
    out = ["### 研究過、沒有收成查詢的情況 {#not-covered-queries}", ""]
    for x in items:
        out.append(f'- <span id="not-covered-{x["id"]}"></span>**{" ".join(str(x["title"]).split())}**：'
                   f"{sentence(x)} {basis(card, x, page_uri)}")
    return out + [""]


def render_queries(card: dict, page_uri: str) -> str:
    """component-map-queries: each bad query with steps in its own section."""
    cases = {q["id"]: q["case"] for q in card.get("bad_queries") or [] if q.get("id")}
    link = page_link(page_uri, map_page(card))
    out = []
    for q in query_cases(card):
        out += [f"### {q['case']} {{#query-{q['id']}}}", ""]
        if q.get("definition"):
            out += [" ".join(q["definition"].split()), ""]
        if has_views(card):
            out += [figure_view(card, query=q, link=link), ""]
        out += query_md(card, q, page_uri)
        refs = notes(q)
        out += [f"**看得到**：{' '.join(str(q['visible']).split())}{refs}", "",
                f"**看不到**：{' '.join(str(q['not_visible']).split())}{refs}", ""]
        if q.get("continues"):
            out += ["**接著會走到**：" + "、".join(f"[{cases[c]}](#query-{c})" for c in q["continues"]), ""]
        if q.get("order_note"):
            out += [f"<small>順序：{' '.join(q['order_note'].split())}</small>", ""]
        out += query_limits_md(card, q, page_uri)
    return "\n".join(out)


# ---------- component-map-monitor: monitor_queries ----------
def monitor_name(q: dict) -> str:
    return "、".join(q.get("collectors") or [q["id"]])


def monitor_figure_query(q: dict) -> dict:
    """A monitor_queries entry in the shape svg_view takes for a query: numbered steps, no spreads, no lines."""
    return {"id": f"mq-{q['id']}", "case": monitor_name(q), "steps": list(q.get("steps") or []), "_monitor": True}


def monitor_reads(card: dict) -> dict[str, list[tuple[dict, list[int]]]]:
    """{part id: [(entry, [step numbers]), ...]} in map part order: which monitor_queries entries read each part."""
    out: dict[str, list] = {p["id"]: [] for p in parts(card)}
    for q in monitor_cases(card):
        for pid, ns in query_parts(card, {"steps": q.get("steps") or []})[0].items():
            if pid in out:
                out[pid].append((q, ns))
    return {pid: v for pid, v in out.items() if v}


def monitor_overview_query(card: dict) -> dict:
    """The overview picture: every part some entry reads, its badge the number of entries."""
    reads = monitor_reads(card)
    return {"id": "mq-all", "case": "監控查詢讀到的元件", "steps": [{"part": pid} for pid in reads],
            "_badges": {pid: str(len(v)) for pid, v in reads.items()}, "_monitor": True}


def monitor_groups(card: dict) -> list[tuple[str, list[dict]]]:
    """(work.by key, entries) grouped by the first value of work.by, in the order of catalog.MONITOR_BY (fixed last)."""
    order = [k for k in C.MONITOR_BY if k != "fixed"] + ["fixed"]
    groups: dict[str, list] = {k: [] for k in order}
    for q in monitor_cases(card):
        by = (q.get("work") or {}).get("by") or ["fixed"]
        groups.setdefault(by[0], []).append(q)
    return [(k, v) for k, v in groups.items() if v]


def by_text(by: list[str]) -> str:
    return "、".join(C.MONITOR_BY.get(b, b) for b in by or [])


def with_by(by: list[str]) -> str:
    """「跟…」: a space after 跟 when the label starts with a Latin word."""
    text = by_text(by)
    return f"跟{' ' if text[:1].isascii() else ''}{text}"


def hold_names(card: dict, q: dict) -> str:
    names = part_names(card)
    seen = list(dict.fromkeys(h.get("part") for h in q.get("holds") or []))
    return "、".join(names.get(p, p) for p in seen) or "沒有"


def monitor_table_md(card: dict) -> list[str]:
    """分類總表: one small table per work.by group; the 建議 column only when some entry has placement."""
    show_place = any(q.get("placement") for q in monitor_cases(card))
    head = "| collector | 預設 | 送什麼 | 工作量跟什麼成正比 | 拿的鎖 | series 數跟什麼成正比 | 在基準版本上 |"
    sep = "|---|---|---|---|---|---|---|"
    if show_place:
        head, sep = head + " 建議 |", sep + "---|"
    out = ["### 分類總表 {#mq-table}", ""]
    for key, items in monitor_groups(card):
        title = "工作量固定" if key == "fixed" else f"工作量{with_by([key])}成正比"
        out += [f"#### {title} {{#mq-by-{key}}}", "", head, sep]
        for q in items:
            coll = "、".join(f"[`{c}`](#mq-{q['id']})" for c in q.get("collectors") or [])
            row = [coll, "開" if q.get("default") else "關", cell(q["sends"]["text"]), by_text(q["work"].get("by")),
                   hold_names(card, q), by_text(q["series"].get("by")),
                   C.MONITOR_STATES.get(q["on_basis"].get("state"), "")]
            if show_place:
                row.append(C.MONITOR_PLACEMENTS.get(q.get("placement"), "") if q.get("placement") else "")
            out.append("| " + " | ".join(row) + " |")
        out.append("")
    return out


def monitor_map_md(card: dict, page_uri: str) -> list[str]:
    """總圖: the map with the number of entries that read each part, then 方框 → 讀它的 collector."""
    link = page_link(page_uri, map_page(card))
    out = ["### 總圖 {#mq-map}", "", figure_view(card, query=monitor_overview_query(card), link=link), "",
           "| 方框 | 讀它的 collector |", "|---|---|"]
    for pid, v in monitor_reads(card).items():
        out.append(f"| {part_ref(card, pid, page_uri)} | "
                   + "、".join(f"[{monitor_name(q)}](#mq-{q['id']}) 第 {'、'.join(str(n) for n in ns)} 步" for q, ns in v)
                   + " |")
    return out + [""]


def monitor_item_md(card: dict, q: dict, page_uri: str) -> list[str]:
    """One entry: picture, the labelled lines (each sentence with its chip and footnotes), then the steps."""
    link = page_link(page_uri, map_page(card))
    title = "、".join(f"`{c}`" for c in q.get("collectors") or [q["id"]])
    out = [f"### {title} {{#mq-{q['id']}}}", ""]
    if q.get("steps"):
        out += [figure_view(card, query=monitor_figure_query(q), link=link), ""]

    def line(label: str, x: dict, lead: str = "") -> list[str]:
        sub = [f"    - {s}" for s in also_lines(card, x, page_uri)]
        return [f"- **{label}：**{lead}{sentence(x)} {basis(card, x, page_uri)}"] + sub

    out.append(f"- **預設：**{'開（不帶旗標就會跑）' if q.get('default') else '關（要加旗標才會跑）'}")
    out += line("送什麼", q["sends"])
    out += line("工作量", q["work"], f"{with_by(q['work'].get('by'))}成正比。" if q["work"].get("by") != ["fixed"]
                else "固定。")
    out += line("series 數", q["series"], f"{with_by(q['series'].get('by'))}成正比。"
                if q["series"].get("by") != ["fixed"] else "固定。")
    if q.get("holds"):
        out.append("- **拿的鎖：**")
        for h in q["holds"]:
            out.append(f"    - {part_ref(card, h['part'], page_uri)}：{sentence(h)} {basis(card, h, page_uri)}")
    else:
        out.append("- **拿的鎖：**沒有")
    b = q["on_basis"]
    version = card["map"].get("basis") if has_map(card) else None
    out += line(f"在 {version} 上" if version else "在基準版本上", b, f"{C.MONITOR_STATES.get(b.get('state'), '')}。")
    if q.get("placement"):
        out.append(f"- **建議：**{C.MONITOR_PLACEMENTS[q['placement']]}。{' '.join(str(q['placement_why']).split())}")
    out.append("")
    if q.get("steps"):
        out += query_md(card, {"steps": q["steps"]}, page_uri)
    if q.get("order_note"):
        out += [f"<small>順序：{' '.join(q['order_note'].split())}</small>", ""]
    return out


def render_monitor(card: dict, page_uri: str) -> str:
    """component-map-monitor: 分類總表 (#mq-table), 總圖 (#mq-map), one section per entry (#mq-<id>)."""
    out = []
    if card["map"].get("basis"):
        out += [f"依據的版本：{card['map']['basis']}。", ""]
    out += monitor_table_md(card) + monitor_map_md(card, page_uri)
    for q in monitor_cases(card):
        out += monitor_item_md(card, q, page_uri)
    return "\n".join(out)


def monitor_index(card: dict) -> list[dict]:
    """monitor_queries in catalog/map.yaml (tools/build_map.py): what a skill reads instead of the page."""
    out = []
    for q in monitor_cases(card):
        e = {"id": q["id"], "collectors": list(q.get("collectors") or []), "default": q.get("default"),
             "work_by": list((q.get("work") or {}).get("by") or []),
             "series_by": list((q.get("series") or {}).get("by") or []),
             "on_basis": (q.get("on_basis") or {}).get("state")}
        if q.get("placement"):
            e["placement"] = q["placement"]
        e["steps"] = [st.get("part") for st in q.get("steps") or []]
        out.append(e)
    return out


def view_end(card: dict, names: dict, pid: str) -> str:
    """One end in a view's flow table: a link to #part-<id>; an external end of a system map adds （行程外）."""
    ext = is_system(card) and any(is_external(p) and p["id"] == pid for p in parts(card))
    return f"[{names[pid]}](#part-{pid})" + ("（行程外）" if ext else "")


def render_views(card: dict, page_uri: str) -> str:
    """component-map on a card with views: the basis, then per view the picture and the table of its flows."""
    names = part_names(card)
    out = []
    if card["map"].get("basis"):
        out += [f"依據的版本：{card['map']['basis']}。", ""]
    for v in card["map"]["views"]:
        out += [f"### {v['title']} {{#view-{v['id']}}}", "", figure_view(card, view=v["id"]), "",
                "| 從 → 到 | 種類 | 說明 | 依據 |", "|---|---|---|---|"]
        for f in figure_flows(card, view=v["id"]):
            out.append(f"| {view_end(card, names, f['from'])} → {view_end(card, names, f['to'])} | "
                       f"{KIND_TEXT.get(f.get('kind'), '—')} | {cell(sentence(f))} | {basis(card, f, page_uri)} |")
        out.append("")
    return "\n".join(out)


def _part_block(card: dict, p: dict, page_uri: str, asg: dict, qrefs: dict, view_title: dict,
                flows: bool = True, mrefs: dict | None = None) -> list[str]:
    """One part: a title line (name, full name, scope, evidence), its text, then a labelled list. A part only
    other versions have passes flows=False (its flows are listed after it) and has no signals."""
    pid = p["id"]
    names = part_names(card)
    head = f'<span id="part-{pid}"></span>**{p["name"]}**' + (f"（{p['title']}）" if p.get("title") else "")
    if p.get("scope"):
        head += f' <span class="at-chip at-res-na">{C.MAP_SCOPES[p["scope"]]}</span>'
    if "evidence" in p or "cites" in p:
        head += " " + basis(card, dict(p, versions=None), page_uri)
    out = [head, ""]
    if p.get("text"):
        out += [sentence(p), ""]
    lines = []
    if p.get("when"):
        lines.append(f"- **什麼時候用到：**{' '.join(p['when'].split())}")
    if p.get("params"):
        lines.append("- **參數：**" + "、".join(f"`{x}`" for x in p["params"]))
    if p.get("counters"):
        lines.append(f"- **status 計數：**{counter_links(card, p['counters'])}")
    if pid in asg and asg[pid]["signals"]:
        lines.append(f"- **訊號：**{signal_refs(card, [s['id'] for s in asg[pid]['signals']], page_uri)}")
    lines += [f"- **另外：**{line}" for line in also_lines(card, p, page_uri)]
    if p.get("versions"):
        lines.append(f"- **版本：**{versions_text(p['versions'])}")
    groups = {"out-handoff": [], "in-handoff": [], "out-blocks": [], "in-blocks": []}
    for f in (card["map"].get("flows") or []) if flows else []:
        kind = f.get("kind") or "handoff"
        if f["from"] == pid and f["to"] in names:
            groups[f"out-{kind}"].append((f["to"], f.get("view")))
        if f["to"] == pid and f["from"] in names:
            groups[f"in-{kind}"].append((f["from"], f.get("view")))
    labels = {"out-handoff": "交給", "in-handoff": "接手自", "out-blocks": "卡住時影響",
              "in-blocks": "這些卡住時影響它"}
    bits = []
    for k, label in labels.items():
        if groups[k]:
            bits.append(f"{label} " + "、".join(
                f"[{names[o]}](#view-{v})" if v in view_title else names[o] for o, v in groups[k]))
    if bits:
        lines.append("- **線：**" + "；".join(bits))
    if qrefs.get(pid):
        lines.append("- **出現在哪些查詢：**" + "；".join(qrefs[pid]))
    if (mrefs or {}).get(pid):
        lines.append("- **讀這裡的監控查詢：**" + "；".join(mrefs[pid]))
    return out + lines + [""] if lines else out


def render_parts_text(card: dict, page_uri: str) -> str:
    """component-map-parts when the parts have text: one section per row, one block per part (#part-<id>), then
    the parts and flows only other versions have."""
    asg = assignments(card)
    pmap = {p["id"]: p for p in parts(card)}
    view_title = {v["id"]: v["title"] for v in card["map"].get("views") or []}
    qpage = queries_page(card)
    qlink = page_link(page_uri, qpage)
    qrefs: dict[str, list[str]] = {}
    for q in query_cases(card):
        at = f"[{q['case']}]({qlink}#query-{q['id']})"
        steps, _ = query_parts(card, q)
        for pid, ns in steps.items():
            qrefs.setdefault(pid, []).append(f"{at} 第 {'、'.join(str(n) for n in ns)} 步")
        tos = dict.fromkeys(sp.get("to") for sp in q.get("spreads") or [])
        vias = dict.fromkeys(sp.get("via") for sp in q.get("spreads") or [] if sp.get("via") not in tos)
        for pid in tos:
            if pid in pmap:
                qrefs.setdefault(pid, []).append(f"{at} 被波及")
        for pid in vias:
            if pid in pmap:
                qrefs.setdefault(pid, []).append(f"{at} 經由這裡波及別處")
    mlink = page_link(page_uri, monitor_page(card))
    mrefs = {pid: [f"[{monitor_name(q)}]({mlink}#mq-{q['id']}) 第 {'、'.join(str(n) for n in ns)} 步" for q, ns in v]
             for pid, v in monitor_reads(card).items()}
    out = []
    for row in card["map"]["rows"]:
        out += [f"### {row['title']} {{#row-{row['id']}}}", ""]
        for i, pid in enumerate(row_parts(row)):
            if i:
                out += ["---", ""]
            out += _part_block(card, pmap[pid], page_uri, asg, qrefs, view_title, mrefs=mrefs)
    ov = card["map"].get("other_versions") or {}
    if ov.get("parts") or ov.get("flows"):
        names = dict(part_names(card), **{p["id"]: p["name"] for p in ov.get("parts") or []})
        out += ["### 其他版本才有的 {#map-other-versions}", "",
                f"{card['map'].get('basis', '這個版本')} 沒有、其他版本才有的元件與線。", ""]
        for i, p in enumerate(ov.get("parts") or []):
            out += (["---", ""] if i else []) + _part_block(card, p, page_uri, asg, {}, view_title, flows=False)
        for f in ov.get("flows") or []:
            out.append(f"- **{names.get(f['from'], f['from'])} → {names.get(f['to'], f['to'])}**"
                       f"（{KIND_TEXT.get(f.get('kind'), '—')}）：{sentence(f)} "
                       f"{basis(card, dict(f, versions=None), page_uri)}<br>{versions_text(f['versions'])}")
        out.append("")
    return "\n".join(out)


def render_system_parts(card: dict, page_uri: str) -> str:
    """component-map-parts of a system map: one section per row (#row-<id>), a table per row (段落｜行程｜訊號｜
    靜默失效｜盲區; every part has #part-<id>), then the gaps: parts without signals, parts no picture draws a line
    to, and the silent failures / blind spots of the member cards no part names."""
    asg = assignments(card)
    pmap = {p["id"]: p for p in parts(card)}
    members = card["members"]
    out = ['<span id="map-parts"></span>', ""]
    for row in card["map"]["rows"]:
        out += [f"### {row['title']} {{#row-{row['id']}}}", "",
                "| 段落 | 行程 | 訊號 | 靜默失效 | 盲區 |", "|---|---|---|---|---|"]
        for pid in row_parts(row):
            p = pmap[pid]
            name = cell(p["name"])
            member = members.get(p.get("card")) or {}
            arch = (member.get("architecture") or "").partition("#")[0]
            if p.get("anchor") and arch:
                name = f"[{name}]({rel(page_uri, arch)}#{p['anchor']})"
            head = f'<span id="part-{pid}"></span>{name}'
            if p.get("title") and p["title"] != p["name"]:
                head += f"<br>{cell(p['title'])}"
            if is_external(p):
                out.append(f"| {head} | 行程外 | — | — | — |")
                continue
            comp = rel(page_uri, f"components/{p['card']}.md")
            a = asg[pid]
            sig = "<br>".join(f"[`{x['id']}`]({comp}#{x['id']}) {cell(x.get('question', ''))}" for x in a["signals"]) or "—"
            sil = "<br>".join(cell(x.get("text", "")) for x in a["silent"]) or "—"
            bl = "<br>".join(cell(x.get("what", "")) for x in a["blind"]) or "—"
            out.append(f"| {head} | [{cell(member.get('name', p['card']))}]({comp}) | {sig} | {sil} | {bl} |")
        out.append("")
    link = lambda p: f"[{p['name']}](#part-{p['id']})"  # noqa: E731
    no_sig = [link(p) for p in parts(card) if not is_external(p) and not asg[p["id"]]["signals"]]
    if no_sig:
        out += ["沒有訊號的段：" + "、".join(no_sig) + "。", ""]
    ends = {x for f in card["map"].get("flows") or [] for x in (f["from"], f["to"])}
    no_line = [link(p) for p in parts(card) if p["id"] not in ends]
    if no_line:
        out += ["任何一張圖都沒有線的段：" + "、".join(no_line) + "。", ""]
    used = {(p.get("card"), field, i) for p in parts(card) for field in ("silent_failures", "blind_spots")
            for i in p.get(field) or []}
    loose = []
    for cid, member in members.items():
        comp = rel(page_uri, f"components/{cid}.md")
        for field, label, key in (("silent_failures", "靜默失效", "text"), ("blind_spots", "盲區", "what")):
            for x in member.get(field) or []:
                if isinstance(x, dict) and (cid, field, x.get("id")) not in used:
                    loose.append(f"- [{member.get('name', cid)}]({comp}) {label}：{' '.join(str(x.get(key, '')).split())}")
    if loose:
        out += ["沒有掛到任何一段的項目：", ""] + loose + [""]
    return "\n".join(out)


def expand(markdown: str, page_uri: str, cards: dict[str, dict], root: str = C.ROOT) -> str:
    """Replace the five markers. An unknown card or a card without `map` raises (validate reports it first)."""
    def repl(m):
        kind, cid = m.group(1), m.group(2)
        card = cards.get(cid)
        if not card or not has_map(card):
            raise ValueError(f"{page_uri}: <!-- {kind}: {cid} --> 的卡片不存在或沒有 map")
        if is_system(card):
            if kind == "component-map":
                return render_views(card, page_uri)
            if kind == "component-map-parts":
                return render_system_parts(card, page_uri)
            raise ValueError(f"{page_uri}: <!-- {kind}: {cid} --> 系統地圖只有 component-map 與 component-map-parts")
        if kind == "component-map":
            return render_views(card, page_uri) if has_views(card) else render_map(card, page_uri)
        if kind == "component-map-parts":
            return render_parts_text(card, page_uri) if parts_have_text(card) else render_parts(card, page_uri)
        if kind == "component-map-queries":
            return render_queries(card, page_uri)
        if kind == "component-map-monitor":
            return render_monitor(card, page_uri)
        return render_cases(card, page_uri, root)
    return MARKER.sub(repl, markdown)


def marker_anchors(text: str, cards: dict[str, dict]) -> set[str]:
    """Anchors the markers on a page will add (for the link checkers, which read the raw Markdown).
    component-map: #map-flows, or #view-<id> per view; component-map-parts: #map-parts and #part-<id>, or with
    part text #row-<id>, #part-<id> and #map-other-versions (the page's own heading carries the section anchor);
    component-map-cases: #case-<id>; component-map-queries: #query-<id>; component-map-monitor: #mq-table, #mq-map,
    #mq-by-<work.by> per group and #mq-<id>."""
    ids: set[str] = set()
    for m in MARKER.finditer(text):
        kind, card = m.group(1), cards.get(m.group(2))
        if not card or not has_map(card):
            ids |= set(MAP_ANCHORS[kind])
            continue
        if is_system(card):
            if kind == "component-map":
                ids |= {f"view-{v['id']}" for v in card["map"].get("views") or []}
            elif kind == "component-map-parts":
                ids |= {"map-parts"} | {f"part-{p['id']}" for p in parts(card)} | \
                    {f"row-{r['id']}" for r in card["map"].get("rows") or []}
            continue
        if kind == "component-map":
            ids |= {f"view-{v['id']}" for v in card["map"]["views"]} if has_views(card) else set(MAP_ANCHORS[kind])
        elif kind == "component-map-parts":
            ids |= {f"part-{p['id']}" for p in parts(card)}
            if parts_have_text(card):
                ids |= {f"row-{r['id']}" for r in card["map"]["rows"]}
                ov = card["map"].get("other_versions") or {}
                if ov.get("parts") or ov.get("flows"):
                    ids.add("map-other-versions")
            else:
                ids |= set(MAP_ANCHORS[kind])
        elif kind == "component-map-cases":
            ids |= {f"case-{c['id']}" for c in card["map"].get("cases") or []}
        elif kind == "component-map-monitor":
            ids |= set(MAP_ANCHORS[kind]) | {f"mq-{q['id']}" for q in monitor_cases(card)} | \
                {f"mq-by-{k}" for k, _ in monitor_groups(card)}
        else:
            ids |= {f"query-{q['id']}" for q in query_cases(card)}
    return ids


def marker_problems(page: str, text: str, cards: dict[str, dict]) -> list[str]:
    """A marker must name a card with `map` and sit on its page: component-map-queries on map.queries_page,
    component-map-monitor on map.monitor_page, the others on map.page (all default to the card's architecture page)."""
    out = []
    for m in MARKER.finditer(text):
        kind, cid = m.group(1), m.group(2)
        card = cards.get(cid)
        if not card or not has_map(card):
            out.append(f"<!-- {kind}: {cid} --> 的卡片不存在或沒有 map")
        elif is_system(card) and kind not in ("component-map", "component-map-parts"):
            out.append(f"<!-- {kind}: {cid} --> 系統地圖只有 component-map 與 component-map-parts")
        elif kind == "component-map-queries":
            if queries_page(card) != page:
                out.append(f"<!-- {kind}: {cid} --> 要放在卡片的 map.queries_page（{queries_page(card)}）")
        elif kind == "component-map-monitor":
            if monitor_page(card) != page:
                out.append(f"<!-- {kind}: {cid} --> 要放在卡片的 map.monitor_page（{monitor_page(card)}）")
        elif map_page(card) != page:
            if card["map"].get("page"):
                out.append(f"<!-- {kind}: {cid} --> 要放在卡片的 map.page（{map_page(card)}）")
            else:
                out.append(f"<!-- {kind}: {cid} --> 要放在卡片的 architecture 頁（{card.get('architecture')}）")
    return out


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("card", help="a card id or a system map id")
    ap.add_argument("--case")
    ap.add_argument("--view")
    ap.add_argument("--query")
    ap.add_argument("--monitor", help='a monitor_queries id, or "all" for the overview')
    a = ap.parse_args()
    cards = marker_cards(C.load_components(), C.load_systems())
    card = cards[a.card]
    case = next(c for c in card["map"]["cases"] if c["id"] == a.case) if a.case else None
    query = next(q for q in query_cases(card) if q["id"] == a.query) if a.query else None
    if a.monitor:
        query = monitor_overview_query(card) if a.monitor == "all" else \
            monitor_figure_query(next(q for q in monitor_cases(card) if q["id"] == a.monitor))
    print(svg(card, case, view=a.view, query=query))
    return 0


if __name__ == "__main__":
    sys.exit(main())
