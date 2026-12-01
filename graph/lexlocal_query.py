"""
LexLocal's read-only view of the legal graph, for the knowledge-base citation
maps and response provenance.  Nothing here writes, and nothing raises.

Every query goes through graph.schema.connect(), which opens the database
read-only under the file lock that keeps LexLocal from reading while LexGraph is
writing.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from graph.query import MAX_SCOPE_IDS, MAX_VIEW_NODES
from graph.schema import connect, rows

logger = logging.getLogger("lexlocal.graph")
_FIELDS = ("id", "cite", "title", "source", "type", "url")
_RETURN = ", ".join(f"p.{f}" for f in _FIELDS)
# Share of a full drawing kept for knowledge-base provisions when there are also
# more neighbours than fit
_SEED_SHARE = 0.6


def _empty(error: str = "") -> dict:
    return {
        "seed_nodes": [], "neighbor_nodes": [], "edges": [], "truncated": False,
        "seed_total": 0, "neighbor_total": 0, "error": error,
    }


def _nodes(conn, ids: list[str]) -> list[dict]:
    """The provisions with these ids that are in the graph, in the order given."""
    found = {
        r[0]: {f: (value or "") for f, value in zip(_FIELDS, r)}
        for r in rows(
            conn, f"MATCH (p:Provision) WHERE p.id IN $ids RETURN {_RETURN}",
            {"ids": ids},
        )
    }
    return [found[i] for i in ids if i in found]


def _edges_among(conn, ids: list[str]) -> list[dict]:
    return [
        {"src": src, "dst": dst, "rel": rel}
        for src, dst, rel in rows(
            conn,
            "MATCH (a:Provision)-[r]->(b:Provision) "
            "WHERE a.id IN $ids AND b.id IN $ids "
            "RETURN a.id, b.id, label(r) ORDER BY a.id, b.id",
            {"ids": ids},
        )
    ]


def lookup_provisions(provision_ids: list[str], ladybug_dir: str) -> list[dict]:
    """
    The graph's records for these ids: {id, cite, title, source, type, url}.
    Ids not in the graph are omitted.
    """
    ids = list(dict.fromkeys(provision_ids or []))
    if not ids:
        return []
    try:
        with connect(ladybug_dir) as conn:
            return [] if conn is None else _nodes(conn, ids)
    except Exception as exc:
        logger.warning("Could not read the legal graph: %s", exc)
        return []


def get_edges(provision_ids: list[str], ladybug_dir: str) -> list[dict]:
    """The links among these provisions: {src, dst, rel}."""
    ids = list(dict.fromkeys(provision_ids or []))
    if not ids:
        return []
    try:
        with connect(ladybug_dir) as conn:
            return [] if conn is None else _edges_among(conn, ids)
    except Exception as exc:
        logger.warning("Could not read the legal graph: %s", exc)
        return []


def get_neighborhood(
    provision_ids: list[str],
    ladybug_dir: str,
    hops: int = 1,
    node_cap: int = MAX_VIEW_NODES,
) -> dict:
    """
    Expand outward from the knowledge base's provisions by *hops* links, in
    either direction.  Being part of a section is not a link, and only whole
    sections (and standards) are reported as neighbours: a citation to a
    subsection is also a citation to its section.

    Returns
        seed_nodes      knowledge-base provisions found in the graph
        neighbor_nodes  provisions within reach that are NOT in the knowledge base
        edges           [{src, dst, rel}] among the nodes returned
        truncated       True if not everything found fits within node_cap
        seed_total, neighbor_total   how many were found, before the cap
        error           why the graph could not be read, or ""

    *provision_ids* should be in order of importance: when they do not all fit,
    the first are kept.  Neighbours are ranked by distance, then by how many
    links they have to the knowledge-base provisions drawn.  seed_nodes and
    neighbor_nodes together never exceed node_cap.
    """
    in_kb = list(dict.fromkeys(provision_ids or []))
    if not in_kb or hops < 1:
        return _empty()
    node_cap = min(node_cap, MAX_VIEW_NODES)
    try:
        with connect(ladybug_dir) as conn:
            if conn is None:
                return _empty()
            seeds = _nodes(conn, in_kb)
            if not seeds:
                return _empty()
            kb = set(in_kb)
            drawn_first = {n["id"] for n in seeds[:int(node_cap * _SEED_SHARE)]}

            # id -> (distance, -links to drawn seeds, -links, id)
            reached: dict[str, tuple] = {}
            visited = {n["id"] for n in seeds}
            frontier = list(visited)
            capped = False
            for distance in range(1, hops + 1):
                if not frontier:
                    break
                current = set(frontier)
                links: dict[str, list[int]] = {}
                for a, a_type, b, b_type in rows(
                    conn,
                    "MATCH (a:Provision)-[r]->(b:Provision) "
                    "WHERE (a.id IN $ids OR b.id IN $ids) "
                    "AND label(r) <> 'CONTAINS' RETURN a.id, a.type, b.id, b.type",
                    {"ids": frontier},
                ):
                    for origin, other, kind in ((a, b, b_type), (b, a, a_type)):
                        if origin in current and other not in visited \
                                and not str(kind).endswith("-sub"):
                            count = links.setdefault(other, [0, 0])
                            count[0] += origin in drawn_first
                            count[1] += 1
                visited.update(links)
                frontier = sorted(links, key=lambda i: (-links[i][0], -links[i][1], i))
                for node_id in frontier:
                    # Reaching a knowledge-base id does not make it a gap
                    if node_id not in kb:
                        reached[node_id] = (
                            distance, -links[node_id][0], -links[node_id][1], node_id)
                if len(frontier) > MAX_SCOPE_IDS:
                    frontier, capped = frontier[:MAX_SCOPE_IDS], True

            ranked = sorted(reached, key=reached.get)
            seed_room = max(node_cap - len(ranked), int(node_cap * _SEED_SHARE))
            shown_seeds = seeds[:seed_room]
            shown = _nodes(conn, ranked[:node_cap - len(shown_seeds)])
            ids = [n["id"] for n in shown_seeds + shown]
            return {
                "seed_nodes": shown_seeds,
                "neighbor_nodes": shown,
                "edges": _edges_among(conn, ids),
                "truncated": capped or len(shown_seeds) < len(seeds)
                or len(shown) < len(ranked),
                "seed_total": len(seeds),
                "neighbor_total": len(ranked),
                "error": "",
            }
    except Exception as exc:
        logger.warning("Could not read the legal graph: %s", exc)
        return _empty(str(exc))
