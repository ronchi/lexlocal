"""Link user documents to the provisions they cite."""

import sys
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).parent.parent))
from graph.citations import extract_citations, provision_id
from graph.schema import connect, rows, write_lock


def known_cfr_parts() -> dict[int, set[int]]:
    """CFR parts that make a bare "§ x.y" recognisable: PHMSA plus ingested ones."""
    from config import load_graph_registry
    from graph.cfr_ingestion import PHMSA_PARTS
    known = {title: set(parts) for title, parts in PHMSA_PARTS.items()}
    for entry in load_graph_registry().values():
        if entry.get("type") == "cfr":
            known.setdefault(entry["title"], set()).add(entry["part"])
    return known


def extract_and_link_citations(
    doc_path: Path,
    doc_id: str,
    db_path: str,
    progress_cb: Callable[[str], None] | None = None,
) -> int:
    """
    Extract USC and CFR citations from a document and create DOCUMENT_CITES
    edges to the provisions already in the graph.  Re-running replaces the
    document's previous links.  Returns the number of edges created.
    """
    from rag.ingestion import _load_office_doc, _load_pdf

    log = progress_cb or (lambda m: None)
    doc_path = Path(doc_path)
    if doc_path.suffix.lower() == ".pdf":
        text = _load_pdf(doc_path, log)
    else:
        text = _load_office_doc(doc_path)

    targets = list(dict.fromkeys(
        provision_id(*c)
        for c in extract_citations(text, known_parts=known_cfr_parts())
    ))

    with write_lock, connect(db_path) as conn:
        conn.execute(
            "MATCH (d:Document {id: $id}) DETACH DELETE d", {"id": doc_id},
        )
        present = [r[0] for r in rows(
            conn, "MATCH (p:Provision) WHERE p.id IN $ids RETURN p.id",
            {"ids": targets},
        )] if targets else []
        if present:
            conn.execute(
                "MERGE (d:Document {id: $id}) "
                "SET d.title = $title, d.path = $path, d.source = 'user'",
                {"id": doc_id, "title": doc_path.name, "path": str(doc_path)},
            )
            conn.execute(
                "UNWIND $ids AS target "
                "MATCH (d:Document {id: $id}), (p:Provision {id: target}) "
                "MERGE (d)-[:DOCUMENT_CITES]->(p)",
                {"ids": present, "id": doc_id},
            )
    log(f"    {len(targets)} citation(s) found, {len(present)} linked to the graph.")
    return len(present)
