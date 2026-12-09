"""Retrieval: query one or more LanceDB knowledge bases via LlamaIndex."""

import json
import logging
import sys
from pathlib import Path
from typing import Sequence

import lancedb

from llama_index.core import VectorStoreIndex, Settings
from llama_index.core.llms import MockLLM
from llama_index.core.retrievers import VectorIndexRetriever
from llama_index.vector_stores.lancedb import LanceDBVectorStore
from llama_index.core.storage.storage_context import StorageContext
from llama_index.embeddings.ollama import OllamaEmbedding

sys.path.insert(0, str(Path(__file__).parent.parent))
from config import (
    LADYBUG_DIR, LANCEDB_DIR, DEFAULT_OLLAMA_BASE, DEFAULT_EMBED_MODEL, kb_table_name,
)
from graph.citations import cite_for
from graph.query import scope_text_sections, scope_to_lancedb_filter
from rag.citations import parse_ids

TOP_K = 6
# Chunks per KB examined by a research scope: a first pass, then a much deeper
# one before concluding that too little falls inside the scope
_SCOPE_POOLS = (60, 5_000)
# Longest provision text returned by a lookup by id
_MAX_LOOKUP_CHARS = 12_000
SCOPE_FALLBACK_WARNING = (
    "Scope filter too narrow — falling back to unfiltered retrieval"
)
logger = logging.getLogger("lexlocal.retrieval")


def _get_index(kb_name: str, embed_model: str, ollama_base: str) -> VectorStoreIndex:
    embedding = OllamaEmbedding(model_name=embed_model, base_url=ollama_base)
    Settings.embed_model = embedding
    Settings.llm = MockLLM()  # silences "LLM explicitly disabled" warning; never called

    vector_store = LanceDBVectorStore(
        uri=LANCEDB_DIR,
        table_name=kb_table_name(kb_name),
    )
    storage_ctx = StorageContext.from_defaults(vector_store=vector_store)
    return VectorStoreIndex.from_vector_store(
        vector_store, storage_context=storage_ctx
    )


def _available_tables(kb_names: Sequence[str]) -> list[str]:
    db = lancedb.connect(LANCEDB_DIR)
    existing_tables = set(db.table_names())
    return [kb for kb in kb_names if kb_table_name(kb) in existing_tables]


def _search(
    query: str, kb_names: Sequence[str], embed_model: str, ollama_base: str,
    top_k: int,
) -> list:
    """Scored chunks from every knowledge base, best first."""
    all_nodes = []
    for kb_name in kb_names:
        try:
            index = _get_index(kb_name, embed_model, ollama_base)
            retriever = VectorIndexRetriever(index=index, similarity_top_k=top_k)
            nodes = retriever.retrieve(query)
            for node in nodes:
                node.node.metadata["kb_name"] = kb_name
            all_nodes.extend(nodes)
        except Exception as exc:
            all_nodes.append(
                type("FakeNode", (), {
                    "node": type("N", (), {
                        "text": f"[Error retrieving from '{kb_name}': {exc}]",
                        "metadata": {"kb_name": kb_name, "error": True},
                    })(),
                    "score": 0.0,
                })()
            )

    # Sort all nodes by score descending, keep best top_k * len(kbs) overall
    all_nodes.sort(key=lambda n: n.score or 0.0, reverse=True)
    return all_nodes


def _web_address(kb_name: str, filename: str) -> str:
    """The address of a page saved from a website, so answers cite the page."""
    if not filename.startswith("websites/"):
        return ""
    from config import load_registry
    from rag.websites import page_url

    folder = load_registry().get(kb_name, {}).get("folder")
    return page_url(folder, filename) if folder else ""


def _format(nodes: list) -> str:
    sections = []
    for i, node in enumerate(nodes, 1):
        kb = node.node.metadata.get("kb_name", "unknown")
        source = node.node.metadata.get("filename", "unknown")
        if url := _web_address(kb, source):
            source = url
        score = node.score or 0.0
        text = node.node.text.strip()
        pid = node.node.metadata.get("provision_id")
        provision = f" | provision: {cite_for(pid)}" if pid else ""
        sections.append(
            f"--- [Source {i}: {source} | KB: {kb}{provision} | "
            f"relevance: {score:.3f}] ---\n{text}"
        )

    return "\n\n".join(sections) if sections else "No relevant content found."


def _unavailable(kb_names: Sequence[str]) -> str:
    if not kb_names:
        return "No knowledge bases selected."
    return "None of the selected knowledge bases have been indexed yet."


def retrieve(
    query: str,
    kb_names: Sequence[str],
    embed_model: str = DEFAULT_EMBED_MODEL,
    ollama_base: str = DEFAULT_OLLAMA_BASE,
    top_k: int = TOP_K,
) -> str:
    """
    Retrieve the most relevant chunks from all selected knowledge bases.
    Returns a single formatted context string suitable for passing to an LLM.
    """
    available = _available_tables(kb_names) if kb_names else []
    if not available:
        return _unavailable(kb_names)
    return _format(_search(query, available, embed_model, ollama_base, top_k))


def _chunk_position(row: dict) -> tuple:
    """Where a stored chunk falls in its section, for reading order."""
    try:
        node = json.loads(row["metadata"].get("_node_content") or "{}")
    except (TypeError, json.JSONDecodeError):
        node = {}
    return (row["metadata"].get("filename") or "", node.get("start_char_idx") or 0)


def fetch_provisions(
    provision_ids: Sequence[str],
    kb_names: Sequence[str],
    max_chars: int = _MAX_LOOKUP_CHARS,
) -> tuple[str, list[str]]:
    """
    The text of specific provisions, looked up by the id each statute chunk is
    tagged with.  Similarity search alone often misses a section asked for by
    its number.  Returns (formatted text, ids found); ("", []) when the
    knowledge bases hold none of them.
    """
    available = _available_tables(kb_names) if kb_names else []
    if not provision_ids or not available:
        return "", []
    db = lancedb.connect(LANCEDB_DIR)
    sections: list[str] = []
    found: list[str] = []
    used = 0
    for pid in dict.fromkeys(provision_ids):
        quoted = pid.replace("'", "''")
        for kb_name in available:
            table = db.open_table(kb_table_name(kb_name))
            fields = {f.name for f in table.schema.field("metadata").type}
            if "provision_id" not in fields:
                continue
            chunks = (
                table.search().where(f"metadata.provision_id = '{quoted}'")
                .limit(200).to_list()
            )
            if not chunks:
                continue
            for chunk in sorted(chunks, key=_chunk_position):
                section = (
                    f"--- [Provision text: {cite_for(pid)} | KB: {kb_name}] ---\n"
                    f"{chunk['text'].strip()}"
                )
                if used + len(section) > max_chars:
                    sections.append(f"[{cite_for(pid)}: further text omitted for length]")
                    return "\n\n".join(sections), list(dict.fromkeys([*found, pid]))
                sections.append(section)
                used += len(section)
                found.append(pid)
            break  # one knowledge base's copy of a section is enough
    return "\n\n".join(sections), list(dict.fromkeys(found))


def _chunk_provisions(metadata: dict) -> list[str]:
    """The provisions a chunk is the text of, or else cites."""
    if metadata.get("provision_id"):
        return [metadata["provision_id"]]
    return parse_ids(metadata.get("provision_ids") or [])


def retrieve_with_scope(
    query: str,
    kb_names: Sequence[str],
    embed_model: str = DEFAULT_EMBED_MODEL,
    ollama_base: str = DEFAULT_OLLAMA_BASE,
    scope_ids: Sequence[str] | None = None,
    scope_hops: int = 1,
    top_k: int = TOP_K,
) -> tuple[str, list[str], str]:
    """
    Vector retrieval limited to an attorney's research scope.

    Without a scope this returns what retrieve() would.  With one, only chunks
    that are the text of, or cite, a provision in the scope (expanded by
    *scope_hops* links) are kept.  If fewer than top_k / 2 survive, the search is
    repeated without the filter (any in-scope chunks stay at the top) and a
    warning is returned.

    Returns (context, provision ids, warning or "").  The ids are those the
    returned passages are the text of, or cite, in order of relevance.
    """
    available = _available_tables(kb_names) if kb_names else []
    if not available:
        return _unavailable(kb_names), [], ""

    warning = ""
    nodes = None
    if scope_ids:
        try:
            allowed = set(scope_to_lancedb_filter(list(scope_ids), scope_hops, LADYBUG_DIR))
            # A scoped subsection's text is stored under its whole section
            texts = allowed.union(scope_text_sections(list(allowed), LADYBUG_DIR))
        except Exception as exc:
            logger.warning("Could not expand the research scope: %s", exc)
            allowed = texts = set(scope_ids)
        for pool in _SCOPE_POOLS:
            candidates = _search(query, available, embed_model, ollama_base, pool)
            kept = [
                n for n in candidates
                if (texts if n.node.metadata.get("provision_id") else allowed)
                .intersection(_chunk_provisions(n.node.metadata))
            ]
            if len(kept) >= top_k / 2:
                break
        if len(kept) >= top_k / 2:
            nodes = kept[:top_k * len(available)]
        else:
            logger.warning(SCOPE_FALLBACK_WARNING)
            warning = (
                f"{SCOPE_FALLBACK_WARNING}. Only {len(kept)} passage(s) in the "
                "selected knowledge bases matched the research scope, so the "
                "answer may draw on material outside it."
            )

    if nodes is None:
        nodes = _search(query, available, embed_model, ollama_base, top_k)
        if scope_ids and kept:
            # Widening the search must not lose the passages that were in scope
            seen = {n.node.text for n in kept}
            nodes = [*kept, *(n for n in nodes if n.node.text not in seen)]
            nodes = nodes[:top_k * len(available)]

    used: dict[str, None] = {}
    for node in nodes:
        used.update(dict.fromkeys(_chunk_provisions(node.node.metadata)))
    return _format(nodes), list(used), warning
