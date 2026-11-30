"""Read-only graph queries used by both LexLocal and LexGraph."""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from graph.citations import extract_citations, known_cfr_parts, provision_id
from graph.schema import connect, rows

MAX_VIEW_NODES = 200
# Largest research scope after expansion; far above what is drawn
MAX_SCOPE_IDS = 5_000
_FIELDS = ("id", "cite", "title", "source", "url")
_RETURN = ", ".join(f"p.{f}" for f in _FIELDS)

_STOPWORDS = frozenset(
    "a an and are as at be by does do for from how in is it its of on or shall "
    "should that the their this to under what when where which who with within "
    "must may can will would about any all there i we my our code cfr usc "
    "section sections part title regulation regulations statute law rule rules "
    "require requires required requirement requirements apply applies".split()
)


def _provision(row: list) -> dict:
    return {f: (value or "") for f, value in zip(_FIELDS, row)}


def search_provisions(
    query_text: str,
    db_path: str,
    source: str | None = None,      # "USC" | "CFR" | None for both
    title_num: int | None = None,
    part_num: int | None = None,
    limit: int = 50,
    allowed: list[str] | None = None,
) -> list[dict]:
    """
    Search citations, headings and defined terms.  Results are ordered:
    provisions cited in the query, then those whose citation or heading contains
    the whole query, then those matching its keywords.  When *allowed* is given,
    only those provision ids are searched.
    """
    query_text = (query_text or "").strip()
    if not query_text or (allowed is not None and not allowed):
        return []

    filters, base = [], {}
    if source:
        filters.append("p.source = $source")
        base["source"] = source
    if title_num is not None:
        filters.append("p.title_num = $title_num")
        base["title_num"] = int(title_num)
    if part_num is not None:
        filters.append("p.part_num = $part_num")
        base["part_num"] = int(part_num)
    if allowed is not None:
        filters.append("p.id IN $allowed")
        base["allowed"] = list(allowed)

    results: dict[str, dict] = {}

    with connect(db_path) as conn:
        if conn is None:
            return []

        def add(condition: str, params: dict, order: str = "p.id") -> None:
            if len(results) >= limit:
                return
            where = " AND ".join([f"({condition})", *filters])
            for row in rows(
                conn,
                f"MATCH (p:Provision) WHERE {where} RETURN {_RETURN} "
                f"ORDER BY {order} LIMIT {int(limit)}",
                {**base, **params},
            ):
                if len(results) < limit:
                    results.setdefault(row[0], _provision(row))

        cited = [
            provision_id(*c)
            for c in extract_citations(query_text, known_parts=known_cfr_parts())
        ]
        for pid in cited:
            add("p.id = $id", {"id": pid})

        add(
            "lower(p.cite) CONTAINS $q OR lower(p.title) CONTAINS $q",
            {"q": query_text.lower()},
            order="CASE WHEN lower(p.cite) CONTAINS $q THEN 0 ELSE 1 END, "
                  "size(p.cite), p.id",
        )

        words = [
            w for w in dict.fromkeys(re.findall(r"[a-z][a-z\-]{2,}", query_text.lower()))
            if w not in _STOPWORDS
        ][:8]
        if words:
            # Provisions that define one of the words
            if len(results) < limit:
                where = " AND ".join(["lower(d.term) IN $words", *filters])
                for row in rows(
                    conn,
                    f"MATCH (p:Provision)-[:DEFINES]->(d:Definition) WHERE {where} "
                    f"RETURN DISTINCT {_RETURN} ORDER BY p.id LIMIT 5",
                    {**base, "words": words},
                ):
                    if len(results) < limit:
                        results.setdefault(row[0], _provision(row))
            params = {f"w{i}": w for i, w in enumerate(words)}
            matched = " + ".join(
                f"CASE WHEN lower(p.title) CONTAINS $w{i} THEN 1 ELSE 0 END"
                for i in range(len(words))
            )
            # Headings are short, so require fewer of the words than there are
            needed = max(1, min(2, (len(words) + 1) // 2))
            add(f"({matched}) >= {needed}", params, order=f"({matched}) DESC, p.id")

    return list(results.values())


def get_provisions(provision_ids: list[str], db_path: str) -> list[dict]:
    """The provisions with these ids that are in the graph, in the order given."""
    if not provision_ids:
        return []
    with connect(db_path) as conn:
        if conn is None:
            return []
        found = {
            r[0]: _provision(r) for r in rows(
                conn, f"MATCH (p:Provision) WHERE p.id IN $ids RETURN {_RETURN}",
                {"ids": list(provision_ids)},
            )
        }
    return [found[i] for i in dict.fromkeys(provision_ids) if i in found]


def get_neighbors(
    provision_ids: list[str],
    db_path: str,
    hops: int = 1,
    limit_per_node: int = 20,
) -> dict:
    """
    Traverse outward from provision_ids up to hops steps.
    Returns {"nodes": [...], "edges": [...]} for rendering.  At most 200 nodes.
    With hops=0, returns just those provisions and the links among them.
    """
    seeds = list(dict.fromkeys(provision_ids))
    nodes = {p["id"]: p for p in get_provisions(seeds[:MAX_VIEW_NODES], db_path)}
    edges: dict[tuple[str, str, str], dict] = {}
    if not nodes:
        return {"nodes": [], "edges": []}

    with connect(db_path) as conn:
        frontier = list(nodes)
        for _ in range(max(hops, 0)):
            if not frontier:
                break
            next_frontier: list[str] = []
            taken: dict[str, int] = {}
            for row in rows(
                conn,
                "MATCH (a:Provision)-[r]->(p:Provision) WHERE a.id IN $ids "
                f"RETURN a.id, label(r), {_RETURN} ORDER BY a.id, p.id",
                {"ids": frontier},
            ):
                origin, rel, found = row[0], row[1], _provision(row[2:])
                if taken.get(origin, 0) >= limit_per_node:
                    continue
                if found["id"] not in nodes:
                    if len(nodes) >= MAX_VIEW_NODES:
                        continue
                    nodes[found["id"]] = found
                    next_frontier.append(found["id"])
                taken[origin] = taken.get(origin, 0) + 1
            frontier = next_frontier
        # Every link among the provisions shown
        for a, rel, b in rows(
            conn,
            "MATCH (a:Provision)-[r]->(b:Provision) "
            "WHERE a.id IN $ids AND b.id IN $ids "
            "RETURN a.id, label(r), b.id ORDER BY a.id, b.id",
            {"ids": list(nodes)},
        ):
            edges[(a, rel, b)] = {"from": a, "to": b, "label": rel}

    return {"nodes": list(nodes.values()), "edges": list(edges.values())}


def scope_to_lancedb_filter(scope_ids: list[str], hops: int, db_path: str) -> list[str]:
    """
    Expand scope_ids by hops (following links outward) and return every
    provision id the agent may retrieve text for.  The scope ids are always
    included, even if the graph does not hold them.  This is not subject to the
    drawing limits of get_neighbors.
    """
    if not scope_ids:
        return []
    allowed = dict.fromkeys(scope_ids)
    with connect(db_path) as conn:
        frontier = list(allowed) if conn is not None else []
        for _ in range(max(hops, 0)):
            if not frontier or len(allowed) >= MAX_SCOPE_IDS:
                break
            found = [
                r[0] for r in rows(
                    conn,
                    "MATCH (a:Provision)-[]->(b:Provision) WHERE a.id IN $ids "
                    "RETURN DISTINCT b.id ORDER BY b.id",
                    {"ids": frontier},
                )
            ]
            frontier = []
            for pid in found:
                if pid not in allowed and len(allowed) < MAX_SCOPE_IDS:
                    allowed[pid] = None
                    frontier.append(pid)
    return list(allowed)
