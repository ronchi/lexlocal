"""LangGraph ReAct agent for multi-step legal reasoning.

Each call to run_agent() creates its own tool closures so concurrent users
on the LAN cannot share or overwrite each other's KB/model state.
"""

import sys
import threading
from pathlib import Path
from typing import Generator, Sequence

from langchain_ollama import ChatOllama
from langchain_core.tools import tool
from langchain_core.messages import HumanMessage
from langgraph.prebuilt import create_react_agent

sys.path.insert(0, str(Path(__file__).parent.parent))
from config import (
    DEFAULT_OLLAMA_BASE, DEFAULT_EMBED_MODEL, LADYBUG_DIR, LEGAL_SYSTEM_PROMPT,
)

# Human-readable labels shown in the chat bubble during tool execution
_TOOL_STATUS = {
    "search_knowledge_base": "🔍 Searching knowledge bases…",
    "draft_legal_document":  "📝 Drafting document…",
    "search_legal_graph":    "⚖ Searching the legal graph…",
}
# Scope citations listed to the model
_MAX_SCOPE_LISTED = 40


class ResearchTrace:
    """
    What one request consulted: the provisions it traversed and any warnings.

    One is made per request and shared by that request's tools, so concurrent
    users stay separate.  It is an object, not thread-local storage, because the
    agent runs tools on worker threads.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ids: dict[str, None] = {}
        self._warnings: dict[str, None] = {}

    def record_traversal(self, ids) -> None:
        with self._lock:
            self._ids.update(dict.fromkeys(ids))

    def warn(self, message: str) -> None:
        with self._lock:
            self._warnings[message] = None

    @property
    def traversal_ids(self) -> list[str]:
        with self._lock:
            return list(self._ids)

    @property
    def warnings(self) -> list[str]:
        with self._lock:
            return list(self._warnings)


def _make_tools(
    kb_names: list[str], embed_model: str, ollama_base: str, graph_hops: int,
    scope_ids: list[str], scope_hops: int, trace: ResearchTrace,
):
    """
    Return a fresh set of tool functions whose KB/model settings are
    captured in a closure.  This makes every request fully independent,
    which is required for safe concurrent use.
    """

    @tool
    def search_knowledge_base(query: str) -> str:
        """
        Search the active knowledge bases for content relevant to the query.
        Use this when you need factual support, case details, contract terms,
        the text of a statute or regulation, or any information likely found in
        the uploaded documents. To read a particular statute or regulation,
        include its citation in the query (for example "49 CFR 192.611").
        """
        from graph.citations import extract_citations, known_cfr_parts, provision_id
        from graph.query import scope_text_sections, scope_to_lancedb_filter
        from rag.retrieval import fetch_provisions, retrieve_with_scope

        # Provisions cited by number are looked up directly, within any scope
        cited = [
            provision_id(*c) for c in extract_citations(
                query, known_parts=known_cfr_parts(), whole_parts=False,
            )
        ]
        if cited and scope_ids:
            try:
                allowed = set(
                    scope_to_lancedb_filter(scope_ids, scope_hops, LADYBUG_DIR))
                allowed.update(scope_text_sections(list(allowed), LADYBUG_DIR))
            except Exception:
                allowed = set(scope_ids)
            outside = [i for i in cited if i not in allowed]
            if outside:
                trace.warn(
                    "A provision outside the research scope was asked for, so its "
                    "text was not looked up directly: " + ", ".join(outside)
                )
            cited = [i for i in cited if i in allowed]
        exact, found = fetch_provisions(cited, kb_names)
        text, used, warning = retrieve_with_scope(
            query, kb_names, embed_model, ollama_base, scope_ids, scope_hops,
        )
        if exact:
            text = f"{exact}\n\n{text}"
        trace.record_traversal([*found, *used])
        if warning:
            trace.warn(warning)
            text = f"Note: {warning}\n\n{text}"
        return text

    @tool
    def draft_legal_document(document_type: str, instructions: str, context: str = "") -> str:
        """
        Draft a legal document (motion, letter, contract clause, memo, etc.).
        Provide the document_type (e.g. 'demand letter', 'motion to dismiss'),
        specific instructions, and any context already retrieved.
        """
        prompt = f"Draft a {document_type}.\n\nInstructions: {instructions}\n\n"
        if context:
            prompt += f"Relevant context from documents:\n{context}"
        return prompt

    @tool
    def search_legal_graph(query: str, hops: int = 1) -> str:
        """
        Search the legal provision graph for statutes and regulations matching the
        query. Returns citation identifiers and titles of matching provisions and
        their neighbors. Use this BEFORE search_knowledge_base when the question
        names a specific statute, regulation, defined term, or CFR part. The
        graph holds no statutory text: pass the identifiers returned to
        search_knowledge_base to retrieve the full text.
        """
        from graph.query import (
            get_neighbors, scope_to_lancedb_filter, search_provisions,
        )

        # The caller's graph_hops is the ceiling; the model may only narrow it
        depth = min(max(int(hops), 0), graph_hops)
        try:
            allowed = (
                scope_to_lancedb_filter(scope_ids, scope_hops, LADYBUG_DIR)
                if scope_ids else None
            )
            matches = search_provisions(query, LADYBUG_DIR, limit=10, allowed=allowed)
            if not matches and allowed is not None:
                matches = search_provisions(query, LADYBUG_DIR, limit=10)
                if matches:
                    allowed = None
                    trace.warn(
                        "No provision in the research scope matched a legal graph "
                        "search, so the whole graph was searched."
                    )
            if not matches:
                return "No matching provisions found in the legal graph."
            matches = matches[:5]
            ids = [m["id"] for m in matches]
            neighbors = get_neighbors(ids, LADYBUG_DIR, hops=depth)
            related = [n for n in neighbors["nodes"] if n["id"] not in set(ids)]
            if allowed is not None:  # stay inside the scope
                related = [n for n in related if n["id"] in set(allowed)]
            trace.record_traversal(ids + [n["id"] for n in related])
            lines = [
                f"- **{m['cite']}** — {m['title']} ({m['url']})" for m in matches
            ]
            if related:
                lines.append("\nRelated provisions:")
                lines += [f"  - {n['cite']} — {n['title']}" for n in related[:10]]
            lines.append(
                "\nThese are citations and headings only. Use search_knowledge_base "
                "for the text, and do not state what a provision says unless you "
                "have retrieved it."
            )
            return "\n".join(lines)
        except Exception as exc:
            return f"The legal graph could not be searched: {exc}"

    return [search_knowledge_base, draft_legal_document, search_legal_graph]


def _scope_note(scope_ids: list[str]) -> str:
    from graph.citations import cite_for
    from graph.query import get_provisions
    shown = scope_ids[:_MAX_SCOPE_LISTED]
    try:
        # The graph knows how a subsection's citation is written
        cites = {p["id"]: p["cite"] for p in get_provisions(shown, LADYBUG_DIR)}
    except Exception:
        cites = {}
    listed = "; ".join(cites.get(i) or cite_for(i) for i in shown)
    if len(scope_ids) > _MAX_SCOPE_LISTED:
        listed += f"; and {len(scope_ids) - _MAX_SCOPE_LISTED} more"
    return (
        "The attorney has set a research scope. Concentrate on these provisions "
        f"and what they cite: {listed}"
    )


def run_agent(
    user_message: str,
    chat_model: str,
    temperature: float,
    kb_names: Sequence[str],
    embed_model: str = DEFAULT_EMBED_MODEL,
    ollama_base: str = DEFAULT_OLLAMA_BASE,
    graph_hops: int = 2,
    context: str = "",
    scope_ids: Sequence[str] | None = None,
    scope_hops: int = 1,
    trace: ResearchTrace | None = None,
) -> Generator[str, None, None]:
    """
    Run the LangGraph ReAct agent and stream back text fragments.

    Yields status strings (e.g. "🔍 Searching…") during tool calls so the
    UI always shows activity, followed by the final answer tokens as they
    stream from the model.

    graph_hops bounds how far search_legal_graph may walk the legal graph.
    context is background (such as research-plan results) given to the model
    ahead of the user's message.  scope_ids and scope_hops are the attorney's
    research scope.  Pass a ResearchTrace to learn which provisions were
    traversed (trace.traversal_ids) and any warnings (trace.warnings).
    """
    llm = ChatOllama(
        model=chat_model,
        temperature=temperature,
        base_url=ollama_base,
        streaming=True,
    )

    scope = list(scope_ids or [])
    tools = _make_tools(
        list(kb_names), embed_model, ollama_base, graph_hops, scope, scope_hops,
        trace if trace is not None else ResearchTrace(),
    )
    agent = create_react_agent(llm, tools=tools, prompt=LEGAL_SYSTEM_PROMPT)

    background = []
    if scope:
        background.append(_scope_note(scope))
    if context:
        background.append(f"Background from earlier research:\n{context}")
    if background:
        user_message = "\n\n".join(background) + f"\n\nCurrent request:\n{user_message}"
    messages = [HumanMessage(content=user_message)]

    current_tool: str | None = None   # track which tool is running
    answer_started = False            # True once we start streaming the final answer

    for chunk, meta in agent.stream(
        {"messages": messages},
        stream_mode="messages",
    ):
        node = meta.get("langgraph_node", "")

        if node == "agent":
            # ── LLM is either calling a tool OR generating the final answer ──
            tool_calls = getattr(chunk, "tool_calls", None)
            if tool_calls:
                # The model decided to call a tool; show the user what's happening
                tool_name = tool_calls[0].get("name", "")
                status = _TOOL_STATUS.get(tool_name, f"⚙ Running {tool_name}…")
                if status != current_tool:
                    current_tool = status
                    yield f"\n\n_{status}_\n\n"
            else:
                # Content tokens — the final answer is streaming
                content = chunk.content if hasattr(chunk, "content") else ""
                if isinstance(content, str) and content:
                    if not answer_started:
                        answer_started = True
                        current_tool = None
                    yield content
                elif isinstance(content, list):
                    for part in content:
                        if isinstance(part, dict) and part.get("type") == "text":
                            text = part["text"]
                            if text:
                                if not answer_started:
                                    answer_started = True
                                    current_tool = None
                                yield text

        elif node == "tools":
            # A tool just finished; briefly acknowledge before the model resumes
            tool_msg = getattr(chunk, "name", None)
            label = _TOOL_STATUS.get(tool_msg, "⚙ Tool") if tool_msg else "⚙ Tool"
            yield f"\n\n_✓ {label.lstrip('🔍📝⚖⚙ ').rstrip('…')} complete — reasoning…_\n\n"

    if not answer_started:
        yield "\n\n_(No response generated — check that the Ollama model is running and the selected KBs are indexed.)_"
