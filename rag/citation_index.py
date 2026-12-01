"""
Builds a KB Citation Index: the union of the provisions in one or more knowledge
bases, taken from the tags on their LanceDB chunks.

The index maps provision_id -> list of chunk ids.  A chunk counts toward the
provisions it cites ("provision_ids") and, if it is the text of a statute or
regulation, toward that provision ("provision_id").
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Sequence

import lancedb

sys.path.insert(0, str(Path(__file__).parent.parent))
from config import kb_table_name
from rag.citations import parse_ids

logger = logging.getLogger("lexlocal.citations")
_TAG_FIELDS = ("provision_id", "provision_ids")


def _tag_fields(table) -> list[str]:
    present = {f.name for f in table.schema.field("metadata").type}
    return [f for f in _TAG_FIELDS if f in present]


def _open(db, kb_name: str):
    try:
        return db.open_table(kb_table_name(kb_name))
    except Exception:
        return None


def untagged_kbs(kb_names: Sequence[str], lancedb_dir: str) -> list[str]:
    """Knowledge bases indexed before their chunks were tagged with citations."""
    db = lancedb.connect(lancedb_dir)
    missing = []
    for kb_name in kb_names:
        table = _open(db, kb_name)
        if table is not None and "provision_ids" not in _tag_fields(table):
            missing.append(kb_name)
    return missing


def build_kb_citation_index(
    kb_names: Sequence[str], lancedb_dir: str,
) -> dict[str, list[str]]:
    """
    Return {provision_id: [chunk_id, ...]} for the union of the given knowledge
    bases, most cited first.  Empty if none are selected or none are tagged.
    """
    db = lancedb.connect(lancedb_dir)
    index: dict[str, dict[str, None]] = {}

    for kb_name in kb_names or []:
        table = _open(db, kb_name)
        if table is None:
            continue
        try:
            fields = _tag_fields(table)
            total = table.count_rows()
            if not fields or not total:
                continue
            # Read only the tags: text and vectors stay on disk
            columns = {"id": "id", **{f: f"metadata.{f}" for f in fields}}
            data = table.search().select(columns).limit(total).to_arrow()
        except Exception as exc:
            logger.warning("Could not read citations from '%s': %s", kb_name, exc)
            continue
        ids = data.column("id").to_pylist()
        for field in fields:
            for chunk_id, value in zip(ids, data.column(field).to_pylist()):
                if not value:
                    continue
                pids = [value] if field == "provision_id" else parse_ids(value)
                for pid in pids:
                    index.setdefault(pid, {})[str(chunk_id)] = None

    ordered = sorted(index, key=lambda pid: (-len(index[pid]), pid))
    return {pid: list(index[pid]) for pid in ordered}
