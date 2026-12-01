"""
Graph Explorer: choose a neighbourhood of the legal graph and draw it, so the
attorney can pick the provisions that make up a research scope.

The drawing is a self-contained SVG built here, so nothing is loaded from the
internet.
"""

import html
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from graph.citations import cite_for, source_key
from graph.schema import connect, rows

STANDARDS = "Incorporated standards"
MAX_NODES = 60
_PROVISION_RELS = ("CITES", "INCORPORATES", "AMENDS")


def short_label(node_id: str, cite: str = "") -> str:
    """A citation short enough to fit in a diagram box."""
    return (cite or cite_for(node_id)).replace(" C.F.R. ", " CFR ")


def long_label(node_id: str, title: str, cite: str = "") -> str:
    """Citation and heading, for lists."""
    label = short_label(node_id, cite)
    return f"{label} — {title}" if title else label


def available_sources(db_path: str) -> list[str]:
    """Loaded sources, plus the incorporated standards if there are any."""
    from config import load_graph_registry
    with connect(db_path) as conn:
        if conn is None:
            return []
        sources = sorted(load_graph_registry())
        if rows(
            conn, "MATCH (p:Provision) WHERE p.type = 'standard' RETURN p.id LIMIT 1",
        ):
            sources.append(STANDARDS)
    return sources


def neighbourhood(
    start_ids: list[str],
    sources: list[str],
    depth: int,
    db_path: str,
    max_nodes: int = MAX_NODES,
) -> dict:
    """
    Provisions within *depth* links of the starting provisions, following links
    in either direction.  Only provisions from *sources* are reached or passed
    through; the starting provisions are always kept.  Links lead to whole
    sections: a subsection appears only if it is a starting provision.

    Returns {"nodes": [{id, title, cite, depth}] (nearest first),
             "edges": [{source, target, type}],
             "omitted": number found but dropped by the size limit}.
    """
    allowed = set(sources)
    nodes: dict[str, dict] = {}
    omitted: set[str] = set()

    with connect(db_path) as conn:
        if conn is None:
            return {"nodes": [], "edges": [], "omitted": 0}
        found = {
            r[0]: (r[1], r[2]) for r in rows(
                conn,
                "MATCH (p:Provision) WHERE p.id IN $ids RETURN p.id, p.title, p.cite",
                {"ids": list(start_ids)},
            )
        } if start_ids else {}
        for node_id in start_ids:
            if node_id in found:
                title, cite = found[node_id]
                nodes[node_id] = {
                    "id": node_id, "title": title, "cite": cite, "depth": 0}

        frontier = list(nodes)
        for level in range(1, depth + 1):
            if not frontier:
                break
            reached: dict[str, tuple[str, str]] = {}
            for rel in _PROVISION_RELS:
                for row in rows(
                    conn,
                    f"MATCH (a:Provision)-[:{rel}]->(b:Provision) "
                    "WHERE a.id IN $ids OR b.id IN $ids "
                    "RETURN a.id, a.title, a.cite, a.type, "
                    "b.id, b.title, b.cite, b.type",
                    {"ids": frontier},
                ):
                    for node_id, title, cite, kind in (row[:4], row[4:]):
                        if node_id not in nodes and source_key(node_id) in allowed \
                                and not str(kind).endswith("-sub"):
                            reached[node_id] = (title, cite)
            frontier = []
            for node_id in sorted(reached):
                if len(nodes) < max_nodes:
                    title, cite = reached[node_id]
                    nodes[node_id] = {
                        "id": node_id, "title": title, "cite": cite, "depth": level,
                    }
                    frontier.append(node_id)
                    omitted.discard(node_id)
                else:
                    omitted.add(node_id)

        edges = []
        if nodes:
            for rel in _PROVISION_RELS:
                edges += [
                    {"source": a, "target": b, "type": rel}
                    for a, b in rows(
                        conn,
                        f"MATCH (a:Provision)-[:{rel}]->(b:Provision) "
                        "WHERE a.id IN $ids AND b.id IN $ids "
                        "RETURN a.id, b.id ORDER BY a.id, b.id",
                        {"ids": list(nodes)},
                    )
                ]

    return {"nodes": list(nodes.values()), "edges": edges, "omitted": len(omitted)}


# ── Drawing ───────────────────────────────────────────────────────────────────

_FILLS = ("#dbeafe", "#dcfce7", "#fef3c7", "#fce7f3", "#ede9fe", "#ccfbf1", "#ffedd5")
_BOX_W, _BOX_H, _COL_GAP, _ROW_GAP, _PAD = 180, 30, 90, 12, 24


def _message(text: str) -> str:
    return f'<p style="padding:16px">{html.escape(text)}</p>'


def render_svg(graph: dict, selected: set[str], sources: list[str]) -> str:
    """
    Draw the graph in columns by distance from the starting provisions.
    Provisions not in *selected* are drawn greyed out with a dashed border.
    """
    if not graph["nodes"]:
        return _message("Choose a starting provision to draw its graph.")

    colour = {s: _FILLS[i % len(_FILLS)] for i, s in enumerate(sorted(sources))}
    columns: dict[int, list[dict]] = {}
    for node in graph["nodes"]:
        columns.setdefault(node["depth"], []).append(node)

    place: dict[str, tuple[int, int]] = {}
    for depth, members in columns.items():
        for row, node in enumerate(members):
            place[node["id"]] = (
                _PAD + depth * (_BOX_W + _COL_GAP),
                _PAD + 20 + row * (_BOX_H + _ROW_GAP),
            )
    width = _PAD * 2 + len(columns) * _BOX_W + (len(columns) - 1) * _COL_GAP + 50
    height = _PAD * 2 + 20 + max(map(len, columns.values())) * (_BOX_H + _ROW_GAP)

    out = [
        f'<div style="overflow:auto;max-height:600px;background:#fff;'
        f'border:1px solid #d1d5db;border-radius:8px">'
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="sans-serif" font-size="12" '
        'role="img" aria-label="Legal graph">'
        '<defs><marker id="lx-arrow" viewBox="0 0 8 8" refX="8" refY="4" '
        'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
        '<path d="M0,0L8,4L0,8z" fill="#6b7280"/></marker></defs>'
    ]
    for depth in columns:
        x = _PAD + depth * (_BOX_W + _COL_GAP)
        heading = "Start" if depth == 0 else f"{depth} link{'s' if depth > 1 else ''} away"
        out.append(f'<text x="{x}" y="{_PAD}" fill="#374151" font-weight="bold">{heading}</text>')

    cites = {n["id"]: n.get("cite", "") for n in graph["nodes"]}
    for edge in graph["edges"]:
        (ax, ay), (bx, by) = place[edge["source"]], place[edge["target"]]
        ay, by = ay + _BOX_H // 2, by + _BOX_H // 2
        if ax == bx:  # same column: bow out to the right
            x = ax + _BOX_W
            path = f"M{x},{ay} C{x + 45},{ay} {x + 45},{by} {x},{by}"
        else:
            x1, x2 = (ax + _BOX_W, bx) if ax < bx else (ax, bx + _BOX_W)
            mid = (x1 + x2) // 2
            path = f"M{x1},{ay} C{mid},{ay} {mid},{by} {x2},{by}"
        live = edge["source"] in selected and edge["target"] in selected
        dash = ' stroke-dasharray="5 3"' if edge["type"] == "INCORPORATES" else ""
        out.append(
            f'<path d="{path}" fill="none" stroke="#6b7280" '
            f'stroke-opacity="{0.75 if live else 0.2}"{dash} marker-end="url(#lx-arrow)">'
            f'<title>{html.escape(short_label(edge["source"], cites[edge["source"]]))} '
            f'{edge["type"].lower()} '
            f'{html.escape(short_label(edge["target"], cites[edge["target"]]))}</title></path>'
        )

    for node in graph["nodes"]:
        x, y = place[node["id"]]
        on = node["id"] in selected
        label = short_label(node["id"], node.get("cite", ""))
        if len(label) > 26:
            label = label[:25] + "…"
        fill = colour.get(source_key(node["id"]), "#e5e7eb") if on else "#f9fafb"
        border = "#1f2937" if on else "#9ca3af"
        dash = "" if on else ' stroke-dasharray="4 3"'
        weight = 2.5 if node["depth"] == 0 and on else 1
        out.append(
            f'<g><title>{html.escape(long_label(node["id"], node["title"], node.get("cite", "")))}'
            f'{"" if on else " (not selected)"}</title>'
            f'<rect x="{x}" y="{y}" width="{_BOX_W}" height="{_BOX_H}" rx="6" '
            f'fill="{fill}" stroke="{border}" stroke-width="{weight}"{dash}/>'
            f'<text x="{x + _BOX_W // 2}" y="{y + 19}" text-anchor="middle" '
            f'fill="{"#111827" if on else "#6b7280"}">{html.escape(label)}</text></g>'
        )
    out.append("</svg></div>")

    shown = sorted({source_key(n["id"]) for n in graph["nodes"]})
    legend = "".join(
        f'<span style="display:inline-block;margin-right:14px">'
        f'<span style="display:inline-block;width:12px;height:12px;border:1px solid #1f2937;'
        f'background:{colour.get(s, "#e5e7eb")};margin-right:4px"></span>{html.escape(s)}</span>'
        for s in shown
    )
    out.append(
        f'<div style="margin-top:6px;font-size:12px">{legend}'
        "<span>Arrows point to the cited provision; dashed arrows mean "
        "“incorporates”. Faded boxes are not selected.</span></div>"
    )
    return "".join(out)
