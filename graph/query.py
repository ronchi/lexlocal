"""Read-side queries over the legal knowledge graph."""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from graph.citations import extract_citations, provision_id
from graph.schema import REL_TABLES, connect, rows

_MAX_NODES = 200
_MAX_LINKED_IN_TEXT = 15
_MAX_LINKED_CHARS = 1_500

_STOPWORDS = frozenset(
    "a an and are as at be by does do for from how in is it its of on or shall "
    "should that the their this to under what when where which who with within "
    "must may can will would about any all there i we my our code cfr usc "
    "section sections part title regulation regulations statute law rule rules "
    "require requires required requirement requirements apply applies".split()
)


def traverse_from_provision(provision_id: str, hops: int, db_path: str) -> dict:
    """
    Walk up to *hops* relationships out from a provision, following every
    relationship type in either direction.

    Returns {"nodes": [{id, label, kind, depth}], "edges": [{source, target,
    type}]}; both lists are empty when the provision is not in the graph.
    """
    nodes: dict[str, dict] = {}
    edges: dict[tuple[str, str, str], dict] = {}

    with connect(db_path) as conn:
        start = rows(
            conn, "MATCH (p:Provision {id: $id}) RETURN p.title",
            {"id": provision_id},
        )
        if not start:
            return {"nodes": [], "edges": []}
        nodes[provision_id] = {
            "id": provision_id, "label": start[0][0], "kind": "Provision", "depth": 0,
        }
        frontier = [provision_id]
        for depth in range(1, max(hops, 0) + 1):
            next_frontier: list[str] = []
            for rel, (src, dst) in REL_TABLES.items():
                src_label = "term" if src == "Definition" else "title"
                dst_label = "term" if dst == "Definition" else "title"
                found = rows(
                    conn,
                    f"MATCH (a:{src})-[:{rel}]->(b:{dst}) "
                    "WHERE a.id IN $ids OR b.id IN $ids "
                    f"RETURN a.id, a.{src_label}, b.id, b.{dst_label} "
                    "ORDER BY a.id, b.id",
                    {"ids": frontier},
                )
                for a_id, a_label, b_id, b_label in found:
                    for node_id, label, kind in ((a_id, a_label, src), (b_id, b_label, dst)):
                        if node_id not in nodes and len(nodes) < _MAX_NODES:
                            nodes[node_id] = {
                                "id": node_id, "label": label, "kind": kind,
                                "depth": depth,
                            }
                            next_frontier.append(node_id)
                    if a_id in nodes and b_id in nodes:
                        edges[(a_id, rel, b_id)] = {
                            "source": a_id, "target": b_id, "type": rel,
                        }
            if not next_frontier:
                break
            frontier = next_frontier

    return {"nodes": list(nodes.values()), "edges": list(edges.values())}


def get_provision_text(
    provision_id: str, db_path: str, allowed: set[str] | None = None,
) -> str:
    """
    The full text of a provision followed by the provisions it cites or
    incorporates (one hop).  Returns "" when the provision is not in the graph.
    When *allowed* is given, only linked provisions in it are appended.
    """
    with connect(db_path) as conn:
        main = rows(
            conn, "MATCH (p:Provision {id: $id}) RETURN p.title, p.body",
            {"id": provision_id},
        )
        if not main:
            return ""
        linked = []
        for rel, heading in (("CITES", "Cites"), ("INCORPORATES", "Incorporates")):
            for row in rows(
                conn,
                f"MATCH (:Provision {{id: $id}})-[:{rel}]->(b:Provision) "
                "RETURN b.id, b.title, b.body ORDER BY b.id",
                {"id": provision_id},
            ):
                if allowed is None or row[0] in allowed:
                    linked.append((heading, *row))

    title, body = main[0]
    out = [f"{title}  [{provision_id}]\n{body}"]
    for heading, linked_id, linked_title, linked_body in linked[:_MAX_LINKED_IN_TEXT]:
        text = linked_body or ""
        if len(text) > _MAX_LINKED_CHARS:
            text = text[:_MAX_LINKED_CHARS] + " […]"
        out.append(f"--- {heading}: {linked_title}  [{linked_id}] ---\n{text}")
    if len(linked) > _MAX_LINKED_IN_TEXT:
        out.append("Also linked: " + ", ".join(l[1] for l in linked[_MAX_LINKED_IN_TEXT:]))
    return "\n\n".join(out)


def _summaries(
    conn, where: str, params: dict, limit: int, order: str = "p.id",
    allowed: list[str] | None = None,
) -> list[dict]:
    if allowed is not None:
        where = f"({where}) AND p.id IN $allowed"
        params = {**params, "allowed": list(allowed)}
    return [
        {"id": r[0], "title": r[1], "source": r[2], "url": r[3]}
        for r in rows(
            conn,
            f"MATCH (p:Provision) WHERE {where} "
            f"RETURN p.id, p.title, p.source, p.url ORDER BY {order} LIMIT {int(limit)}",
            params,
        )
    ]


def search_provisions(
    query_text: str,
    db_path: str,
    limit: int = 20,
    allowed: list[str] | None = None,
) -> list[dict]:
    """
    Search provisions.  Results are ordered: provisions cited in the query, then
    those containing the whole phrase, then those matching most of its keywords.
    When *allowed* is given, only those provision ids are searched.
    """
    query_text = (query_text or "").strip()
    if not query_text or (allowed is not None and not allowed):
        return []
    results: dict[str, dict] = {}

    def add(found: list[dict]) -> None:
        for item in found:
            if len(results) < limit:
                results.setdefault(item["id"], item)

    with connect(db_path) as conn:
        from graph.doc_citations import known_cfr_parts
        for citation in extract_citations(query_text, known_parts=known_cfr_parts()):
            add(_summaries(
                conn, "p.id = $id", {"id": provision_id(*citation)}, 1,
                allowed=allowed,
            ))

        add(_summaries(
            conn,
            "lower(p.title) CONTAINS $q OR lower(p.body) CONTAINS $q",
            {"q": query_text.lower()}, limit,
            order="CASE WHEN lower(p.title) CONTAINS $q THEN 0 ELSE 1 END, p.id",
            allowed=allowed,
        ))

        words = [
            w for w in dict.fromkeys(re.findall(r"[a-z][a-z\-]{2,}", query_text.lower()))
            if w not in _STOPWORDS
        ][:8]
        if words and len(results) < limit:
            params = {f"w{i}": w for i, w in enumerate(words)}
            # A title hit outweighs a body hit
            score = " + ".join(
                f"CASE WHEN lower(p.title) CONTAINS $w{i} THEN 3 ELSE 0 END + "
                f"CASE WHEN lower(p.body) CONTAINS $w{i} THEN 1 ELSE 0 END"
                for i in range(len(words))
            )
            matched = " + ".join(
                f"CASE WHEN lower(p.title) CONTAINS $w{i} OR "
                f"lower(p.body) CONTAINS $w{i} THEN 1 ELSE 0 END"
                for i in range(len(words))
            )
            needed = (len(words) + 1) // 2
            add(_summaries(
                conn, f"({matched}) >= {needed}", params, limit,
                order=f"({score}) DESC, p.id", allowed=allowed,
            ))

    return list(results.values())
