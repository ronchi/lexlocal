"""Retrieval: query one or more LanceDB knowledge bases via LlamaIndex."""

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
from config import LANCEDB_DIR, DEFAULT_OLLAMA_BASE, DEFAULT_EMBED_MODEL, kb_table_name

TOP_K = 6
MAX_CONTEXT_CHARS = 12_000
# Share of the context reserved for graph provisions when both sources compete
_GRAPH_SHARE = 0.5
_MAX_PROVISION_CHARS = 3_000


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
    if not kb_names:
        return "No knowledge bases selected."

    db = lancedb.connect(LANCEDB_DIR)
    existing_tables = set(db.table_names())
    available = [
        kb for kb in kb_names if kb_table_name(kb) in existing_tables
    ]
    if not available:
        return "None of the selected knowledge bases have been indexed yet."

    all_nodes = []
    for kb_name in available:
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
                        "metadata": {"kb_name": kb_name},
                    })(),
                    "score": 0.0,
                })()
            )

    # Sort all nodes by score descending, keep best top_k * len(kbs) overall
    all_nodes.sort(key=lambda n: n.score or 0.0, reverse=True)

    sections = []
    for i, node in enumerate(all_nodes, 1):
        kb = node.node.metadata.get("kb_name", "unknown")
        source = node.node.metadata.get("filename", "unknown")
        score = node.score or 0.0
        text = node.node.text.strip()
        sections.append(
            f"--- [Source {i}: {source} | KB: {kb} | relevance: {score:.3f}] ---\n{text}"
        )

    return "\n\n".join(sections) if sections else "No relevant content found."


def retrieve_with_graph(
    query: str,
    kb_names: Sequence[str],
    embed_model: str = DEFAULT_EMBED_MODEL,
    ollama_base: str = DEFAULT_OLLAMA_BASE,
    graph_hops: int = 2,
    top_k: int = TOP_K,
) -> str:
    """
    Vector retrieval enriched from the legal graph.

    Provisions cited in the query or in any retrieved chunk are looked up in the
    graph and appended after the vector chunks, one entry per provision.
    graph_hops=0 disables the graph; above 1, more distantly related provisions
    are also listed.  The result is at most MAX_CONTEXT_CHARS long.
    """
    from config import KUZU_DIR
    from graph.citations import extract_citations, provision_id
    from graph.doc_citations import known_cfr_parts
    from graph.query import get_provision_text, traverse_from_provision

    vector_text = retrieve(query, kb_names, embed_model, ollama_base, top_k)
    if graph_hops < 1:
        return vector_text[:MAX_CONTEXT_CHARS]

    sections: list[str] = []
    try:
        known = known_cfr_parts()
        # The query's own citations come first, then each chunk's in rank order
        chunks = [query, *vector_text.split("--- [Source ")]
        ids = dict.fromkeys(
            provision_id(*citation)
            for chunk in chunks
            for citation in extract_citations(chunk, known_parts=known)
        )
        used = 0
        budget = max(
            int(MAX_CONTEXT_CHARS * _GRAPH_SHARE),
            MAX_CONTEXT_CHARS - len(vector_text),
        )
        for pid in ids:
            if used >= budget:
                break
            text = get_provision_text(pid, KUZU_DIR)
            if not text:
                continue
            if len(text) > _MAX_PROVISION_CHARS:
                text = text[:_MAX_PROVISION_CHARS] + " […]"
            if graph_hops > 1:
                related = [
                    n["label"] + f" [{n['id']}]"
                    for n in traverse_from_provision(pid, graph_hops, KUZU_DIR)["nodes"]
                    if n["depth"] > 1 and n["kind"] == "Provision"
                ][:10]
                if related:
                    text += "\nFurther related: " + "; ".join(related)
            section = f"--- [Legal graph: {pid}] ---\n{text}"
            sections.append(section)
            used += len(section) + 2
    except Exception as exc:
        sections.append(f"[Legal graph unavailable: {exc}]")

    if not sections:
        return vector_text[:MAX_CONTEXT_CHARS]
    graph_text = "\n\n".join(sections)
    graph_text = graph_text[:max(
        int(MAX_CONTEXT_CHARS * _GRAPH_SHARE),
        MAX_CONTEXT_CHARS - len(vector_text) - 2,
    )]
    vector_room = MAX_CONTEXT_CHARS - len(graph_text) - 2
    return f"{vector_text[:vector_room]}\n\n{graph_text}"
