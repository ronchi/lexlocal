"""Writing and deleting provisions in the graph (shared by both ingesters)."""

import re
from datetime import datetime

from graph.citations import extract_citations, provision_id
from graph.schema import connect, rows, write_lock

_BATCH = 500
_MAX_DEFINITION_CHARS = 2_000

# “term” means …   (quoted terms, as used in the U.S. Code and some CFR parts)
_QUOTED_DEF_RE = re.compile(
    r"[“\"]([^“”\"\n]{1,80})[”\"],?[^“”\"\n.;]{0,100}?\b(?:means?|includes?|has the meaning|have the meaning)\b"
)


def _chunks(items: list, size: int = _BATCH):
    for start in range(0, len(items), size):
        yield items[start:start + size]


def quoted_definitions(body: str) -> list[tuple[str, str]]:
    """Extract (term, defining text) pairs from lines using quoted terms."""
    found: list[tuple[str, str]] = []
    for line in body.split("\n"):
        matches = list(_QUOTED_DEF_RE.finditer(line))
        for i, m in enumerate(matches):
            end = matches[i + 1].start() if i + 1 < len(matches) else len(line)
            found.append((m.group(1).strip(" ,"), line[m.start():end].strip()))
    return found


def store_provisions(
    provisions: list[dict],
    scope_prefix: str,
    db_path: str,
    log,
    default_cfr_title: int | None = None,
) -> int:
    """
    Insert or update *provisions* and rebuild their definitions and outgoing
    edges.  Every provision id must start with *scope_prefix*; older provisions
    in that scope that are no longer present are removed.

    Each provision dict has: id, title, body, source, url, type, and optionally
    refs (extra provision ids), definitions [(term, text)] and standards [name].
    """
    by_id: dict[str, dict] = {}
    for p in provisions:
        if p["id"] in by_id:  # the same number printed twice: keep both texts
            by_id[p["id"]]["body"] += "\n\n" + p["body"]
        else:
            by_id[p["id"]] = dict(p)
    ids = list(by_id)
    node_rows = [
        {k: p[k] for k in ("id", "title", "body", "source", "url", "type")}
        for p in by_id.values()
    ]

    with write_lock, connect(db_path) as conn:
        conn.execute("BEGIN TRANSACTION")
        try:
            old = [r[0] for r in rows(
                conn, "MATCH (p:Provision) WHERE p.id STARTS WITH $s RETURN p.id",
                {"s": scope_prefix},
            )]
            stale = [i for i in old if i not in by_id]
            for batch in _chunks(stale):
                conn.execute(
                    "MATCH (p:Provision) WHERE p.id IN $ids DETACH DELETE p",
                    {"ids": batch},
                )
            conn.execute(
                "MATCH (d:Definition) WHERE d.id STARTS WITH $s DETACH DELETE d",
                {"s": scope_prefix},
            )
            for rel in ("CITES", "INCORPORATES"):
                conn.execute(
                    f"MATCH (a:Provision)-[r:{rel}]->() "
                    "WHERE a.id STARTS WITH $s DELETE r",
                    {"s": scope_prefix},
                )

            for batch in _chunks(node_rows):
                conn.execute(
                    "UNWIND $rows AS r MERGE (p:Provision {id: r.id}) "
                    "SET p.title = r.title, p.body = r.body, p.source = r.source, "
                    "p.url = r.url, p.type = r.type",
                    {"rows": batch},
                )
            log(f"   Stored {len(node_rows):,} provision(s).")

            _store_definitions(conn, by_id, log)
            _store_standards(conn, by_id, log)

            # Outgoing citations from the new provisions
            cites: set[tuple[str, str]] = set()
            for p in by_id.values():
                targets = list(p.get("refs", []))
                targets += [
                    provision_id(*c) for c in extract_citations(
                        p["body"], default_cfr_title=default_cfr_title,
                        part_references=default_cfr_title is not None,
                    )
                ]
                cites.update((p["id"], t) for t in targets if t != p["id"])

            # Citations *into* the new provisions from ones loaded earlier.
            # Such a citation must mention the new part (CFR) or title (USC)
            # number, which narrows the text that has to be scanned.
            number = re.findall(r"\d+", scope_prefix)[-1]
            others = rows(
                conn,
                "MATCH (p:Provision) WHERE NOT p.id STARTS WITH $s "
                "AND p.body CONTAINS $n RETURN p.id, p.body",
                {"s": scope_prefix, "n": number},
            )
            for other_id, body in others:
                own = re.match(r"cfr-(\d+)-", other_id)
                title = int(own.group(1)) if own else None
                for c in extract_citations(
                    body or "", default_cfr_title=title,
                    part_references=title is not None,
                ):
                    target = provision_id(*c)
                    if target in by_id:
                        cites.add((other_id, target))

            # MATCH keeps only edges whose two ends both exist
            edge_rows = [{"s": s, "d": d} for s, d in sorted(cites)]
            for batch in _chunks(edge_rows):
                conn.execute(
                    "UNWIND $rows AS r "
                    "MATCH (a:Provision {id: r.s}), (b:Provision {id: r.d}) "
                    "MERGE (a)-[:CITES]->(b)",
                    {"rows": batch},
                )
            _delete_orphans(conn)
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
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
        pairs = list(p.get("definitions", [])) + quoted_definitions(p["body"])
        for term, text in pairs:
            term = term.strip(" .,:;—-")
            if not term:
                continue
            slug = re.sub(r"[^a-z0-9]+", "-", term.lower()).strip("-")
            def_id = f"{p['id']}#{slug}"
            definitions.setdefault(def_id, {
                "id": def_id, "term": term,
                "definition": text[:_MAX_DEFINITION_CHARS],
                "source": p["source"], "prov": p["id"],
            })
    for batch in _chunks(list(definitions.values())):
        conn.execute(
            "UNWIND $rows AS r MERGE (d:Definition {id: r.id}) "
            "SET d.term = r.term, d.definition = r.definition, d.source = r.source",
            {"rows": batch},
        )
        conn.execute(
            "UNWIND $rows AS r "
            "MATCH (p:Provision {id: r.prov}), (d:Definition {id: r.id}) "
            "MERGE (p)-[:DEFINES]->(d)",
            {"rows": [{"prov": r["prov"], "id": r["id"]} for r in batch]},
        )
    log(f"   Extracted {len(definitions):,} definition(s).")


def _store_standards(conn, by_id: dict, log) -> None:
    """Create a node per incorporated industry standard and link to it."""
    links = [
        {"prov": p["id"], "id": "std-" + name.replace(" ", "-"), "name": name}
        for p in by_id.values() for name in p.get("standards", [])
    ]
    if not links:
        return
    nodes = {l["id"]: {"id": l["id"], "name": l["name"]} for l in links}
    for batch in _chunks(list(nodes.values())):
        conn.execute(
            "UNWIND $rows AS r MERGE (p:Provision {id: r.id}) "
            "SET p.title = r.name, "
            "p.body = 'Industry standard incorporated by reference: ' + r.name, "
            "p.source = 'Incorporated standard', p.url = '', p.type = 'document'",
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
    """Remove standards and user documents that no longer have any link."""
    conn.execute(
        "MATCH (s:Provision) WHERE s.type = 'document' "
        "AND NOT EXISTS { MATCH (s)<-[:INCORPORATES]-() } DETACH DELETE s"
    )
    conn.execute(
        "MATCH (d:Document) WHERE NOT EXISTS { MATCH (d)-[:DOCUMENT_CITES]->() } "
        "DETACH DELETE d"
    )


def record_source(key: str, entry: dict) -> None:
    """Add an ingested corpus to the graph registry."""
    from config import load_graph_registry, save_graph_registry
    with write_lock:
        registry = load_graph_registry()
        registry[key] = {
            **entry, "ingested_at": datetime.now().isoformat(timespec="seconds"),
        }
        save_graph_registry(registry)


def delete_source(key: str, db_path: str) -> int:
    """
    Remove one ingested corpus ("USC-26" or "CFR-49-192") from the graph and
    the registry.  Returns the number of provisions deleted.
    """
    from config import load_graph_registry, save_graph_registry
    registry = load_graph_registry()
    entry = registry.get(key)
    if not entry:
        raise KeyError(f"Source '{key}' not found in the graph registry.")
    if entry["type"] == "usc":
        prefix = f"/us/usc/t{entry['title']}/"
    else:
        prefix = f"cfr-{entry['title']}-{entry['part']}-"

    with write_lock, connect(db_path) as conn:
        count = rows(
            conn, "MATCH (p:Provision) WHERE p.id STARTS WITH $s RETURN count(*)",
            {"s": prefix},
        )[0][0]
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
            conn.execute("ROLLBACK")
            raise
        registry = load_graph_registry()
        registry.pop(key, None)
        save_graph_registry(registry)
    return count
