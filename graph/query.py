"""Read-only graph queries used by both LexLocal and LexGraph."""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from graph.citations import known_cfr_parts, subsection_citations
from graph.schema import connect, rows

MAX_VIEW_NODES = 200
# Largest research scope after expansion; far above what is drawn
MAX_SCOPE_IDS = 5_000
_FIELDS = ("id", "cite", "title", "source", "url")
_RETURN = ", ".join(f"p.{f}" for f in _FIELDS)

# Sorts whole sections ahead of subsections
_SECTIONS_FIRST = "CASE WHEN {}.type ENDS WITH '-sub' THEN 1 ELSE 0 END"

_STOPWORDS = frozenset(
    "a an and are as at be by does do for from how in is it its of on or shall "
    "should that the their this to under what when where which who with within "
    "must may can will would about any all there i we my our code cfr usc "
    "section sections part title regulation regulations statute law rule rules "
    "require requires required requirement requirements apply applies".split()
)


def _provision(row: list) -> dict:
    return {f: (value or "") for f, value in zip(_FIELDS, row)}


def _limits_clause(
    limits: dict[str, dict[str, list[int]]] | None,
    source: str | list[str] | None,
    params: dict,
) -> str:
    """
    A condition that limits each source to its own titles and parts, or "" if no
    source in play is limited.  Sources without limits stay whole, and so does
    every source not named in *limits* when no sources are chosen.
    """
    chosen = [source] if isinstance(source, str) else list(source or [])
    limited = {
        name: {k: [int(n) for n in v] for k, v in spec.items() if v}
        for name, spec in (limits or {}).items()
        if (not chosen or name in chosen) and any(spec.get(k) for k in ("titles", "parts"))
    }
    if not limited:
        return ""
    alternatives = []
    for i, (name, spec) in enumerate(limited.items()):
        params[f"lim_source{i}"] = name
        parts = [f"p.source = $lim_source{i}"]
        for key, column in (("titles", "title_num"), ("parts", "part_num")):
            if spec.get(key):
                params[f"lim_{key}{i}"] = spec[key]
                parts.append(f"p.{column} IN $lim_{key}{i}")
        alternatives.append("(" + " AND ".join(parts) + ")")
    params["lim_names"] = list(limited)
    # Whole sources: those chosen without limits, or every other one if none chosen
    if chosen:
        params["lim_whole"] = [s for s in chosen if s not in limited]
        alternatives.append("p.source IN $lim_whole")
    else:
        alternatives.append("NOT p.source IN $lim_names")
    return "(" + " OR ".join(alternatives) + ")"


def search_provisions(
    query_text: str,
    db_path: str,
    source: str | list[str] | None = None,  # "USC", "CFR", "TX", several, or None for all
    title_num: int | None = None,
    part_num: int | None = None,
    limit: int = 50,
    allowed: list[str] | None = None,
    limits: dict[str, dict[str, list[int]]] | None = None,
) -> list[dict]:
    """
    Search citations, headings and defined terms.  *limits* narrows individual
    sources: {"CFR": {"titles": [49], "parts": [192, 195]}, "USC": {"titles":
    [35]}}.  A source that is not named there, or is named with nothing in it, is
    searched whole.  Results are ordered:
    provisions cited in the query, then those whose citation or heading contains
    the whole query, then those matching its keywords, with sections ahead of
    subsections.  When *allowed* is given, only those provision ids are searched.
    """
    query_text = (query_text or "").strip()
    if not query_text or (allowed is not None and not allowed):
        return []

    filters, base = [], {}
    if source:
        filters.append("p.source IN $sources")
        base["sources"] = [source] if isinstance(source, str) else list(source)
    if clause := _limits_clause(limits, source, base):
        filters.append(clause)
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
            order = f"{_SECTIONS_FIRST.format('p')}, {order}"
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

        # A subsection asked for comes first, then its section
        cited = [
            pid for _, full, section in sorted(subsection_citations(
                query_text, known_parts=known_cfr_parts()))
            for pid in (full, section)
        ]
        for pid in dict.fromkeys(cited):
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


def resolve_provisions(text: str, db_path: str) -> tuple[list[str], list[str]]:
    """
    The provisions in the graph that *text* names, by id ("CFR-49-192-611") or by
    citation ("49 CFR 192.611(a)").  Returns (ids, citations asked for that the
    graph lacks).  A missing subsection gives its section instead.  Both lists are
    empty when the text names no provision, as keywords do not.
    """
    text = (text or "").strip()
    if not text:
        return [], []
    if get_provisions([text], db_path):
        return [text], []
    cited = list(dict.fromkeys(
        (full, section) for _, full, section in subsection_citations(
            text, known_parts=known_cfr_parts(), whole_parts=False)
    ))
    held = {p["id"] for p in get_provisions(
        [i for pair in cited for i in pair], db_path)}
    ids: dict[str, None] = {}
    missing: list[str] = []
    for full, section in cited:
        if full in held:
            ids[full] = None
        else:
            missing.append(full)
            if section in held:
                ids[section] = None
    return list(ids), missing


def get_neighbors(
    provision_ids: list[str],
    db_path: str,
    hops: int = 1,
    limit_per_node: int = 20,
    parts: bool = False,
) -> dict:
    """
    Traverse outward from provision_ids up to hops steps, following citations
    and incorporations (being part of a section is not a step).  With *parts*,
    also include what each provision is part of and the subsections directly
    below it.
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
        if parts and frontier:
            for end, other in (("a", "b"), ("b", "a")):
                for row in rows(
                    conn,
                    # By label, so that a graph made without CONTAINS can be read
                    "MATCH (a:Provision)-[r]->(b:Provision) "
                    f"WHERE {end}.id IN $ids AND label(r) = 'CONTAINS' RETURN "
                    f"{', '.join(f'{other}.{f}' for f in _FIELDS)} ORDER BY {other}.id",
                    {"ids": list(nodes)[:len(seeds)]},
                ):
                    if len(nodes) < MAX_VIEW_NODES:
                        nodes.setdefault(row[0], _provision(row))
        for _ in range(max(hops, 0)):
            if not frontier:
                break
            next_frontier: list[str] = []
            taken: dict[str, int] = {}
            for row in rows(
                conn,
                "MATCH (a:Provision)-[r]->(p:Provision) WHERE a.id IN $ids "
                "AND label(r) <> 'CONTAINS' "
                f"RETURN a.id, label(r), {_RETURN} "
                f"ORDER BY a.id, {_SECTIONS_FIRST.format('p')}, p.id",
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


def _descendants(conn, ids: list[str]) -> list[str]:
    """Every subsection below any of these provisions."""
    found: dict[str, None] = {}
    frontier = list(ids)
    while frontier:
        below = [
            r[0] for r in rows(
                conn,
                "MATCH (a:Provision)-[r]->(b:Provision) WHERE a.id IN $ids "
                "AND label(r) = 'CONTAINS' RETURN b.id ORDER BY b.id",
                {"ids": frontier},
            )
        ]
        frontier = [i for i in below if i not in found]
        found.update(dict.fromkeys(frontier))
    return list(found)


def scope_to_lancedb_filter(scope_ids: list[str], hops: int, db_path: str) -> list[str]:
    """
    Expand scope_ids to include their subsections, then by hops (following
    citations and incorporations outward), and return every provision id a chunk
    may cite to be retrieved.  The scope ids are always included, even if the
    graph does not hold them.  This is not subject to the drawing limits of
    get_neighbors.  See scope_text_sections for the text of scoped subsections.
    """
    if not scope_ids:
        return []
    allowed = dict.fromkeys(scope_ids)
    with connect(db_path) as conn:
        if conn is None:
            return list(allowed)
        allowed.update(dict.fromkeys(_descendants(conn, list(allowed))))
        # Subsections of the scope do not count against the limit on linked ones
        limit = MAX_SCOPE_IDS + len(allowed) - len(set(scope_ids))
        frontier = list(allowed)
        for _ in range(max(hops, 0)):
            if not frontier or len(allowed) >= limit:
                break
            found = [
                r[0] for r in rows(
                    conn,
                    "MATCH (a:Provision)-[r]->(b:Provision) WHERE a.id IN $ids "
                    "AND label(r) <> 'CONTAINS' RETURN DISTINCT b.id ORDER BY b.id",
                    {"ids": frontier},
                )
            ]
            frontier = []
            for pid in found:
                if pid not in allowed and len(allowed) < limit:
                    allowed[pid] = None
                    frontier.append(pid)
    return list(allowed)


def scope_text_sections(provision_ids: list[str], db_path: str) -> list[str]:
    """
    The sections containing any subsections among these ids, other than sections
    already listed.  Statute text is stored by whole section, so this is where the
    text of those subsections is.  It does not widen what a document may cite to
    be in scope.
    """
    listed = set(provision_ids or [])
    if not listed:
        return []
    sections: dict[str, None] = {}
    with connect(db_path) as conn:
        frontier, seen = list(listed) if conn is not None else [], set()
        while frontier:
            above = rows(
                conn,
                "MATCH (a:Provision)-[r]->(b:Provision) WHERE b.id IN $ids "
                "AND label(r) = 'CONTAINS' RETURN a.id, a.type",
                {"ids": frontier},
            )
            frontier = []
            for parent, kind in above:
                if parent in seen:
                    continue
                seen.add(parent)
                if kind.endswith("-sub"):
                    frontier.append(parent)
                elif parent not in listed:
                    sections[parent] = None
    return list(sections)
