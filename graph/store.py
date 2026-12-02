"""
Writing and deleting provisions in the graph.  Used by LexGraph only.

The provision dicts handed in by the parsers include each section's text, which
is read here to find definitions and citations and is then discarded: only
identifiers and relationships are stored.
"""

import re
from datetime import datetime

from graph.citations import cite_for, subsection_citations
from graph.schema import connect, rows

_BATCH = 500
_COLUMNS = ("id", "cite", "title", "source", "type", "title_num", "part_num",
            "section", "url", "refs")

# “term” means …   (quoted terms, as used in the U.S. Code and some CFR parts)
_QUOTED_DEF_RE = re.compile(
    r"[“\"]([^“”\"\n]{1,80})[”\"],?[^“”\"\n.;]{0,100}?\b(?:means?|includes?|has the meaning|have the meaning)\b"
)


def _chunks(items: list, size: int = _BATCH):
    for start in range(0, len(items), size):
        yield items[start:start + size]


def _rollback(conn) -> None:
    """Roll back, keeping the original error if the engine already did so."""
    try:
        conn.execute("ROLLBACK")
    except RuntimeError:
        pass


def quoted_terms(body: str) -> list[str]:
    """Terms defined with quotation marks."""
    return [m.group(1).strip(" ,") for m in _QUOTED_DEF_RE.finditer(body)]


def _node_row(p: dict, not_own: set[str]) -> dict:
    """
    not_own  Ids that name another section although one of this section's
             subsections would be written the same way.
    """
    default_title = p["title_num"] if p["source"] == "CFR" else None
    targets = list(p.get("refs", []))
    for _, full, section in subsection_citations(
        p.get("body", ""), default_cfr_title=default_title,
        part_references=default_title is not None,
    ):
        targets += [section, full]
    row = {k: p.get(k) for k in _COLUMNS}
    row["cite"] = cite_for(p["id"])
    # A section's links to its own subsections are containment, not citation
    own = {p["id"], *(s["id"] for s in p.get("subsections", []))} - set(not_own)
    row["refs"] = sorted(set(targets) - own)
    return row


def _subsection_rows(section: dict, section_ids: set[str]) -> list[dict]:
    """Node rows for a section's subsections, each with its "parent" id."""
    found = []
    # A subsection written like another section gives its parts to its own parent
    stands_in: dict[str, str] = {}
    for s in section.get("subsections", []):
        parent = stands_in.get(s["parent"], s["parent"])
        # 42 U.S.C. § 300g(1) and § 300g-1 share an id; the section takes it
        if s["id"] in section_ids:
            stands_in[s["id"]] = parent
            continue
        inside = (section["id"], s["id"] + "-")
        refs = {
            t for t in s.get("refs", [])
            # Not itself, nor anything it is part of or that is part of it
            if t != s["id"] and t != inside[0] and not t.startswith(inside[1])
            and not s["id"].startswith(t + "-")
        }
        found.append({
            "id": s["id"], "parent": parent, "cite": s["cite"],
            "title": s["title"], "source": section["source"],
            "type": f"{section['type']}-sub", "title_num": section["title_num"],
            "part_num": section.get("part_num"), "section": s["section"],
            "url": section.get("url"), "refs": sorted(refs),
        })
    return found


def store_provisions(provisions: list[dict], scope_prefix: str, db_dir: str, log) -> int:
    """
    Insert or update *provisions* and rebuild their subsections, definitions and
    links.  Every provision id must start with *scope_prefix*; older provisions in
    that scope that are no longer present are removed.  Returns the number of
    sections and subsections stored.

    Each provision dict has: id, title, source, type, title_num, section, url,
    body, and optionally part_num, refs (extra provision ids), definitions
    [(term, text)], standards [name] and subsections [{id, parent, cite, title,
    section, refs}].
    """
    by_id: dict[str, dict] = {}
    for p in provisions:
        if p["id"] in by_id:  # the same number printed twice: scan both texts
            first = by_id[p["id"]]
            first["body"] += "\n\n" + p["body"]
            for key in ("refs", "subsections"):
                first[key] = [*first.get(key, []), *p.get(key, [])]
        else:
            by_id[p["id"]] = dict(p)
    section_ids = set(by_id)
    section_rows = [_node_row(p, section_ids - {p["id"]}) for p in by_id.values()]
    sub_rows: dict[str, dict] = {}
    for p in by_id.values():
        for row in _subsection_rows(p, section_ids):
            if row["id"] in sub_rows:
                sub_rows[row["id"]]["refs"] = sorted(
                    {*sub_rows[row["id"]]["refs"], *row["refs"]})
            else:
                sub_rows[row["id"]] = row
    node_rows = section_rows + list(sub_rows.values())
    stored = {r["id"] for r in node_rows}

    with connect(db_dir, read_only=False) as conn:
        conn.execute("BEGIN TRANSACTION")
        try:
            old = [r[0] for r in rows(
                conn, "MATCH (p:Provision) WHERE p.id STARTS WITH $s RETURN p.id",
                {"s": scope_prefix},
            )]
            for batch in _chunks([i for i in old if i not in stored]):
                conn.execute(
                    "MATCH (p:Provision) WHERE p.id IN $ids DETACH DELETE p",
                    {"ids": batch},
                )
            conn.execute(
                "MATCH (d:Definition) WHERE d.id STARTS WITH $s DETACH DELETE d",
                {"s": scope_prefix},
            )
            for rel in ("CITES", "INCORPORATES", "CONTAINS"):
                conn.execute(
                    f"MATCH (a:Provision)-[r:{rel}]->() "
                    "WHERE a.id STARTS WITH $s DELETE r",
                    {"s": scope_prefix},
                )

            # part_num is empty for every U.S.C. section, and a column of empty
            # values has no type of its own
            setters = ", ".join(
                f"p.{c} = CAST(r.{c} AS INT64)" if c == "part_num" else f"p.{c} = r.{c}"
                for c in _COLUMNS[1:]
            )
            for batch in _chunks(node_rows):
                conn.execute(
                    f"UNWIND $rows AS r MERGE (p:Provision {{id: r.id}}) SET {setters}",
                    {"rows": [{k: r[k] for k in _COLUMNS} for r in batch]},
                )
            log(f"   Stored {len(section_rows):,} section(s) and "
                f"{len(sub_rows):,} subsection(s).")
            contains = [{"s": r["parent"], "d": r["id"]} for r in sub_rows.values()]
            for batch in _chunks(contains):
                conn.execute(
                    "UNWIND $rows AS r "
                    "MATCH (a:Provision {id: r.s}), (b:Provision {id: r.d}) "
                    "CREATE (a)-[:CONTAINS]->(b)",
                    {"rows": batch},
                )

            _store_definitions(conn, by_id, log)
            _store_standards(conn, by_id, log)

            # Citations from the new provisions, then into them from ones loaded
            # earlier.  MATCH keeps only links whose two ends both exist.
            edge_rows = [{"s": r["id"], "d": t} for r in node_rows for t in r["refs"]]
            for batch in _chunks(edge_rows):
                conn.execute(
                    "UNWIND $rows AS r "
                    "MATCH (a:Provision {id: r.s}), (b:Provision {id: r.d}) "
                    "MERGE (a)-[:CITES]->(b)",
                    {"rows": batch},
                )
            incoming = [
                {"s": source, "d": target}
                for source, refs in rows(
                    conn,
                    "MATCH (p:Provision) WHERE NOT p.id STARTS WITH $s "
                    "RETURN p.id, p.refs",
                    {"s": scope_prefix},
                )
                for target in (refs or []) if target in stored
            ]
            for batch in _chunks(incoming):
                conn.execute(
                    "UNWIND $rows AS r "
                    "MATCH (a:Provision {id: r.s}), (b:Provision {id: r.d}) "
                    "MERGE (a)-[:CITES]->(b)",
                    {"rows": batch},
                )
            _delete_orphans(conn)
            conn.execute("COMMIT")
        except Exception:
            _rollback(conn)
            raise
        count = rows(
            conn,
            "MATCH (a:Provision)-[:CITES]->() WHERE a.id STARTS WITH $s "
            "RETURN count(*)", {"s": scope_prefix},
        )[0][0]
    log(f"   {count:,} citation link(s) from these provisions.")
    return len(node_rows)


def _store_definitions(conn, by_id: dict, log) -> None:
    definitions: dict[str, dict] = {}
    for p in by_id.values():
        terms = [t for t, _ in p.get("definitions", [])] + quoted_terms(p["body"])
        for term in terms:
            term = term.strip(" .,:;—-")
            if not term:
                continue
            slug = re.sub(r"[^a-z0-9]+", "-", term.lower()).strip("-")
            def_id = f"{p['id']}#{slug}"
            definitions.setdefault(def_id, {
                "id": def_id, "term": term, "source": p["source"], "prov": p["id"],
            })
    for batch in _chunks(list(definitions.values())):
        conn.execute(
            "UNWIND $rows AS r MERGE (d:Definition {id: r.id}) "
            "SET d.term = r.term, d.source = r.source",
            {"rows": batch},
        )
        conn.execute(
            "UNWIND $rows AS r "
            "MATCH (p:Provision {id: r.prov}), (d:Definition {id: r.id}) "
            "MERGE (p)-[:DEFINES]->(d)",
            {"rows": [{"prov": r["prov"], "id": r["id"]} for r in batch]},
        )
    log(f"   Recorded {len(definitions):,} defined term(s).")


def _store_standards(conn, by_id: dict, log) -> None:
    """Create a node per incorporated industry standard and link to it."""
    links = [
        {"prov": p["id"], "id": "STD-" + name.replace(" ", "-"), "name": name}
        for p in by_id.values() for name in p.get("standards", [])
    ]
    if not links:
        return
    nodes = {l["id"]: {"id": l["id"], "name": l["name"]} for l in links}
    for batch in _chunks(list(nodes.values())):
        conn.execute(
            "UNWIND $rows AS r MERGE (p:Provision {id: r.id}) "
            "SET p.cite = r.name, p.title = 'Incorporated by reference', "
            "p.source = 'STD', p.type = 'standard', p.url = ''",
            {"rows": batch},
        )
    for batch in _chunks(links):
        conn.execute(
            "UNWIND $rows AS r "
            "MATCH (a:Provision {id: r.prov}), (b:Provision {id: r.id}) "
            "MERGE (a)-[:INCORPORATES]->(b)",
            {"rows": [{"prov": l["prov"], "id": l["id"]} for l in batch]},
        )
    log(f"   Linked {len(nodes):,} incorporated standard(s).")


def _delete_orphans(conn) -> None:
    """Remove standards that nothing incorporates any more."""
    conn.execute(
        "MATCH (s:Provision) WHERE s.type = 'standard' "
        "AND NOT EXISTS { MATCH (s)<-[:INCORPORATES]-() } DETACH DELETE s"
    )


def set_aside_old_registry(db_dir: str) -> str:
    """
    Earlier versions listed sources held in data/kuzu_graph in the same registry
    file.  If the new graph does not exist yet, rename that list so it is not
    mistaken for what the new graph holds.  Returns the new name, or "".
    """
    from config import GRAPH_REGISTRY_FILE
    from graph.schema import graph_exists
    if graph_exists(db_dir) or not GRAPH_REGISTRY_FILE.exists():
        return ""
    target = GRAPH_REGISTRY_FILE.with_name("graph_registry.old.json")
    if target.exists():
        return ""
    GRAPH_REGISTRY_FILE.rename(target)
    return target.name


def record_source(key: str, entry: dict) -> None:
    """Add a loaded corpus to the graph registry."""
    from config import load_graph_registry, save_graph_registry
    registry = load_graph_registry()
    registry[key] = {**entry, "ingested_at": datetime.now().isoformat(timespec="seconds")}
    save_graph_registry(registry)


def delete_source(key: str, db_dir: str) -> int:
    """
    Remove loaded provisions by source id: "USC-26", "CFR-49" (every loaded part
    of the title), "CFR-49-192" or "TX-PE" (a Texas code).  Returns the number of provisions deleted.
    """
    from config import load_graph_registry, save_graph_registry
    key = (key or "").strip().upper()
    if not re.fullmatch(r"USC-\d+A?|CFR-\d+(-\d+)?|TX-[A-Z0-9]{2}", key):
        raise KeyError(
            f"'{key}' is not a source id such as USC-26, CFR-49, CFR-49-192 or TX-PE.")
    if key.startswith("USC-") and key.endswith("A"):
        key = key[:-1] + "a"  # appendix titles are written "5a"
    prefix = key + "-"
    registry = load_graph_registry()
    matching = [k for k in registry if k == key or k.startswith(prefix)]

    with connect(db_dir, read_only=False) as conn:
        count = rows(
            conn, "MATCH (p:Provision) WHERE p.id STARTS WITH $s RETURN count(*)",
            {"s": prefix},
        )[0][0]
        if not count and not matching:
            raise KeyError(f"Nothing loaded under '{key}'.")
        conn.execute("BEGIN TRANSACTION")
        try:
            conn.execute(
                "MATCH (d:Definition) WHERE d.id STARTS WITH $s DETACH DELETE d",
                {"s": prefix},
            )
            conn.execute(
                "MATCH (p:Provision) WHERE p.id STARTS WITH $s DETACH DELETE p",
                {"s": prefix},
            )
            _delete_orphans(conn)
            conn.execute("COMMIT")
        except Exception:
            _rollback(conn)
            raise
    for k in matching:
        registry.pop(k, None)
    save_graph_registry(registry)
    return count
