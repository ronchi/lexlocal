"""
LexGraph — browse, search and scope the statutory / regulatory knowledge graph.

    Run with:  python lexgraph/app.py        (or: uv run lexgraph/app.py)

LexGraph loads statutes and regulations into data/ladybug_graph/ and exports
research scopes that LexLocal can import.

Copyright, 2026 by Ronald L. Chichester
This application is distributed under the MIT license.
"""

import argparse
import html
import threading
import time
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import gradio as gr
import pandas as pd

from agents.courtlistener_agent import (
    CL_BASE, download_opinions, make_checkbox_choices, search_opinions,
)
from config import (
    DATA_DIR, LADYBUG_DIR, LEGAL_SOURCES_DIR, PLANS_DIR, load_graph_registry, load_settings,
)
from graph import caselaw
from graph.citations import cite_for
from graph.citations import PHMSA_PARTS
from graph.loaded import loaded_summary, reload_notices
from graph.texas import CODES as TEXAS_CODES
from graph.query import (
    MAX_VIEW_NODES, get_neighbors, get_provisions, resolve_provisions,
    search_provisions,
)
from graph.scope import ScopeError, load_scope, save_scope
from graph.store import delete_source, set_aside_old_registry
from graph.visualize import render_graph_html
from ui_common import REDRAW_TABLES_JS, header_html, parse_numbers, stream_job

DEFAULT_PORT = 7861
_SEARCH_TIMEOUT = 180   # seconds CourtListener may take per request
_SEARCH_DEADLINE = 300  # seconds before the search is given up
_RESULT_COLUMNS = ["✓", "ID", "Citation", "Title", "Source"]
_SCOPE_COLUMNS = ["ID", "Citation", "Title"]
_EMPTY_GRAPH = {"nodes": [], "edges": []}
_CASE_COLUMNS = ["Filed", "Case", "Court", "Citations", "Excerpt"]
# A right-click in the drawing posts the node's id here; these hidden boxes hand it to Python
_BRIDGE_JS = """
() => {
  window.addEventListener("message", (ev) => {
    const d = ev.data;
    if (!d || d.lexgraph !== "cases" || typeof d.id !== "string") return;
    const box = document.querySelector("#lx-case-id textarea, #lx-case-id input");
    const go = document.querySelector("#lx-case-go");
    if (!box || !go) return;
    box.value = d.id;
    box.dispatchEvent(new Event("input", { bubbles: true }));
    setTimeout(() => go.click(), 150);
  });
}
"""
# Make the ✓ boxes visible and keep the table's cell menu from covering them
_CSS = """
footer { display: none !important; }
#lx-bridge { display: none !important; }
.lx-results input[type=checkbox] { border: 2px solid #4b5563 !important; }
.lx-results .cell-menu-button { display: none !important; }
"""


def _plain_text(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", str(text or ""))).strip()


def _results_frame(matches: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(
        [[False, m["id"], m["cite"], m["title"], m["source"]] for m in matches],
        columns=_RESULT_COLUMNS,
    )


def _scope_frame(scope: list[str]) -> pd.DataFrame:
    known = {p["id"]: p for p in get_provisions(scope, LADYBUG_DIR)}
    return pd.DataFrame(
        [
            [i, known[i]["cite"], known[i]["title"]] if i in known
            else [i, "(not in this graph)", ""]
            for i in scope
        ],
        columns=_SCOPE_COLUMNS,
    )


def _loaded_markdown() -> str:
    return loaded_summary(load_graph_registry())


def _status_frame() -> pd.DataFrame:
    return pd.DataFrame(
        [
            [key, entry.get("count", 0),
             str(entry.get("ingested_at", "")).replace("T", " ")]
            for key, entry in sorted(load_graph_registry().items())
        ],
        columns=["Source", "Provisions", "Indexed At"],
    )


def merge_graph(current: dict, added: dict) -> tuple[dict, int]:
    """
    Add *added* to the view without removing anything, up to the node limit.
    Returns (graph, number of provisions that did not fit).
    """
    nodes = {n["id"]: n for n in current["nodes"]}
    omitted = 0
    for node in added["nodes"]:
        if node["id"] in nodes or len(nodes) < MAX_VIEW_NODES:
            nodes[node["id"]] = node
        else:
            omitted += 1
    edges = {
        (e["from"], e["to"], e["label"]): e
        for e in [*current["edges"], *added["edges"]]
        if e["from"] in nodes and e["to"] in nodes
    }
    return {"nodes": list(nodes.values()), "edges": list(edges.values())}, omitted


def _with_links(graph: dict) -> dict:
    """Include links between provisions that arrived in separate steps."""
    if not graph["nodes"]:
        return graph
    links = get_neighbors([n["id"] for n in graph["nodes"]], LADYBUG_DIR, hops=0)
    return {"nodes": graph["nodes"], "edges": links["edges"]}


def _draw(graph: dict, scope: list[str]) -> str:
    return render_graph_html(graph, highlight_ids=set(scope), height="640px")


def _title(graph: dict, scope: list[str], note: str = "") -> str:
    if not graph["nodes"]:
        return note
    shown = {n["id"] for n in graph["nodes"]}
    text = (
        f"**{len(graph['nodes'])}** provision(s) shown (limit {MAX_VIEW_NODES}) · "
        f"**{len(shown & set(scope))}** of them in scope, drawn in red. "
        "Double-click a node to open its official page; right-click for case law."
    )
    if any(e["label"] == "CONTAINS" for e in graph["edges"]):
        text += " Dashed lines join a provision to its subsections."
    return f"{note}\n\n{text}" if note else text


def build_ui() -> gr.Blocks:
    with gr.Blocks(title="LexGraph — Legal Provision Graph") as demo:
        header = gr.HTML()
        _graph = gr.State(dict(_EMPTY_GRAPH))
        _scope = gr.State([])
        _scope_selected = gr.State("")

        with gr.Row():
            # ── Controls ──────────────────────────────────────────────────
            with gr.Column(scale=35, min_width=360):
                with gr.Accordion("⬇ Load Legal Sources", open=False):
                    loaded_md = gr.Markdown(_loaded_markdown())
                    usc_titles_tb = gr.Textbox(
                        label="USC titles",
                        placeholder="Title numbers, comma-separated, e.g. 26, 49",
                    )
                    usc_btn = gr.Button("Load USC Titles", variant="primary")
                    cfr_title_tb = gr.Textbox(label="CFR title", placeholder="49")
                    cfr_parts_tb = gr.Textbox(
                        label="CFR parts",
                        placeholder="Parts, comma-separated; blank = all",
                    )
                    phmsa_btn = gr.Button("🔧 PHMSA Preset (49 CFR 191–199)")
                    cfr_btn = gr.Button("Load CFR Parts", variant="primary")
                    tx_codes_tb = gr.Textbox(
                        label="Texas codes",
                        placeholder="Codes, comma-separated, e.g. PE, FA, CN "
                        "(CN = Constitution; ALL = everything)",
                    )
                    tx_btn = gr.Button("Load Texas Statutes", variant="primary")
                    ingest_log = gr.Textbox(
                        label="Loading log", lines=6, interactive=False,
                    )
                    gr.Markdown(
                        "The graph holds citations and links only. The text of "
                        f"what you load is saved in `{LEGAL_SOURCES_DIR}`; add "
                        "that folder as a knowledge base in LexLocal (file type "
                        "**Statute XML**) so the assistant can read it."
                    )

                gr.Markdown("### Search & Filter")
                search_tb = gr.Textbox(
                    show_label=False,
                    placeholder="Search citation or keyword (e.g. '192.611' or 'plastic pipe')",
                )
                source_dd = gr.Dropdown(
                    ["USC", "CFR", "TX"], value=[], multiselect=True,
                    label="Sources", info="Leave empty to search all sources",
                )
                # Each source is limited by its own titles or parts; blank = whole source
                with gr.Group(visible=True) as usc_limits:
                    usc_title_filter_tb = gr.Textbox(
                        label="USC titles", placeholder="e.g. 35, 42 (blank = all)",
                    )
                with gr.Group(visible=True) as cfr_limits:
                    cfr_title_filter_tb = gr.Textbox(
                        label="CFR titles", placeholder="e.g. 49 (blank = all)",
                    )
                    cfr_part_filter_tb = gr.Textbox(
                        label="CFR parts", placeholder="e.g. 192, 195 (blank = all)",
                    )
                with gr.Group(visible=True) as tx_limits:
                    tx_code_filter_tb = gr.Textbox(
                        label="Texas codes",
                        placeholder="e.g. PE, FA, CN (blank = all)",
                    )
                hops_sl = gr.Slider(
                    0, 3, value=1, step=1, label="Expand neighbors (hops)",
                )
                search_btn = gr.Button("🔍 Search", variant="primary")
                results_df = gr.Dataframe(
                    value=_results_frame([]), headers=_RESULT_COLUMNS,
                    datatype=["bool", "str", "str", "str", "str"],
                    interactive=True, static_columns=[1, 2, 3, 4], wrap=True,
                    column_widths=["14%", "25%", "24%", "24%", "13%"],
                    elem_classes=["lx-results"],
                )
                with gr.Row():
                    add_to_scope_btn = gr.Button("➕ Add Checked to Scope")
                    clear_scope_btn = gr.Button("✕ Clear Scope")

                gr.Markdown("### Scope")
                scope_df = gr.Dataframe(
                    value=pd.DataFrame(columns=_SCOPE_COLUMNS),
                    headers=_SCOPE_COLUMNS, interactive=False, wrap=True,
                )
                scope_msg = gr.Markdown("Click a row to select it for removal.")
                remove_from_scope_btn = gr.Button("Remove Selected")
                scope_hops_sl = gr.Slider(
                    1, 3, value=1, step=1, label="Agent retrieval hops from scope",
                )
                note_tb = gr.Textbox(label="Note (optional)", placeholder="Matter or purpose")
                export_btn = gr.Button("💾 Export Scope to File", variant="primary")
                export_status = gr.Markdown("")
                with gr.Row():
                    import_tb = gr.Textbox(
                        show_label=False, scale=3,
                        placeholder="Path to a scope file to reopen",
                    )
                    import_btn = gr.Button("Load Scope File", scale=1)

                gr.Markdown("### Graph Status")
                status_df = gr.Dataframe(
                    value=_status_frame(), interactive=False, wrap=True,
                )
                refresh_status_btn = gr.Button("↺ Refresh")
                delete_source_tb = gr.Textbox(
                    show_label=False,
                    placeholder="Source ID to delete (e.g. CFR-49 or TX-PE)",
                )
                delete_source_btn = gr.Button("🗑 Delete Source", variant="stop")
                delete_status = gr.Markdown("")

            # ── Graph view ────────────────────────────────────────────────
            with gr.Column(scale=65, min_width=420):
                graph_title_md = gr.Markdown("")
                graph_html = gr.HTML(_draw(_EMPTY_GRAPH, []))
                with gr.Row():
                    expand_node_tb = gr.Textbox(
                        show_label=False, scale=4,
                        placeholder="Expand a citation or ID, e.g. 49 CFR 192.611 "
                        "(search keywords on the left)",
                    )
                    expand_btn = gr.Button("Expand Node", scale=1)
                    clear_graph_btn = gr.Button("✕ Clear Graph View", scale=1)
                with gr.Accordion("Cases citing a provision (CourtListener)", open=False) as cases_acc:
                    cases_msg = gr.Markdown(
                        "Right-click a node and choose **List cases in the table below**. "
                        "Only the provision's citation is sent to CourtListener."
                    )
                    with gr.Row():
                        tx_only_cb = gr.Checkbox(label="Texas state courts only", value=False)
                        whole_cb = gr.Checkbox(
                            label="Whole section (ignore the subsection)", value=False)
                        cases_max = gr.Slider(10, 200, value=25, step=5, label="Most cases to list")
                    cases_stop_btn = gr.Button("⏹ Stop", variant="stop", size="sm")
                    cases_df = gr.Dataframe(
                        headers=_CASE_COLUMNS, datatype=["str", "markdown", "str", "str", "str"],
                        interactive=False, wrap=True,
                    )
                    with gr.Accordion("Save cases to a folder for LexLocal", open=False):
                        cases_pick = gr.CheckboxGroup(label="Cases", choices=[])
                        save_folder_tb = gr.Textbox(
                            label="Folder name", placeholder="Cases citing 35 USC 102")
                        save_cases_btn = gr.Button("Download selected opinions")
                        save_cases_log = gr.Textbox(label="Download log", lines=4, interactive=False)
                with gr.Row(elem_id="lx-bridge"):
                    case_id_tb = gr.Textbox(elem_id="lx-case-id", label="case id")
                    case_go_btn = gr.Button("go", elem_id="lx-case-go")
                _cases = gr.State([])

        _none = gr.update()
        _no_rows = pd.DataFrame(columns=_CASE_COLUMNS)
        _no_picks = gr.update(choices=[], value=[])

        def show_cases(node_id, graph, tx_only, whole, limit):
            """List cases that cite the right-clicked provision, newest first."""
            nodes = {n["id"]: n for n in graph["nodes"]}
            if node_id not in nodes:           # only provisions on screen are searched
                yield _none, "That provision is no longer in the drawing.", _no_rows, _no_picks, []
                return
            cite = nodes[node_id].get("cite") or cite_for(node_id)
            query = caselaw.query_for(cite, include_subsection=not whole)
            if not query:
                yield gr.update(open=True), f"No case-law search is defined for {cite}.", \
                    _no_rows, _no_picks, []
                return
            web = caselaw.web_url(cite, not whole, bool(tx_only))
            token = (load_settings().get("cl_api_token") or "").strip()
            shown = f"**{cite}** · search sent: `{query}`"
            if not token:
                yield gr.update(open=True), (
                    f"{shown}\n\nCourtListener's search needs a free API token: add yours on "
                    f"LexLocal's Settings tab. You can still [open the search on CourtListener]({web})."
                ), _no_rows, _no_picks, []
                return

            box: dict = {}

            def work():
                try:
                    box["data"] = search_opinions(
                        query, token, semantic=False,
                        court=caselaw.TEXAS_STATE_COURTS if tx_only else "",
                        page_size=int(limit), order_by=caselaw.NEWEST_FIRST,
                        timeout=_SEARCH_TIMEOUT,
                    )
                except Exception as exc:
                    box["error"] = exc

            thread = threading.Thread(target=work, daemon=True)
            started = time.monotonic()
            thread.start()
            while thread.is_alive() and time.monotonic() - started < _SEARCH_DEADLINE:
                thread.join(1.0)
                waited = int(time.monotonic() - started)
                yield gr.update(open=True), (
                    f"{shown}\n\n⏳ Waiting for CourtListener… {waited} s. A common citation can "
                    f"take a minute or two to count. Press **Stop** to cancel."
                ), _none, _none, _none
            if thread.is_alive():
                yield gr.update(open=True), (
                    f"{shown}\n\n✗ CourtListener did not answer in {_SEARCH_DEADLINE} s. Try "
                    f"again later, or [open the search on CourtListener]({web})."
                ), _no_rows, _no_picks, []
                return
            if "error" in box:
                yield gr.update(open=True), (
                    f"{shown}\n\n✗ CourtListener search failed: {box['error']}"
                ), _no_rows, _no_picks, []
                return
            data = box["data"]
            results = data["results"]
            rows = []
            for r in results:
                name = _plain_text(r.get("caseName") or "Unknown").replace("[", "(").replace("]", ")")
                path = r.get("absolute_url") or ""
                link = f"[{name}]({CL_BASE}{path})" if path.startswith("/") else name
                ops = r.get("opinions") or [{}]
                rows.append([
                    r.get("dateFiled", ""), link,
                    _plain_text(r.get("court_citation_string") or r.get("court") or ""),
                    ", ".join(_plain_text(c) for c in (r.get("citation") or [])),
                    _plain_text(ops[0].get("snippet", ""))[:240],
                ])
            total = data.get("count") or len(results)
            more = (f" Raise **Most cases to list** (up to 200) to see more; the rest are on "
                    f"CourtListener." if total > len(results) else "")
            yield (
                gr.update(open=True),
                f"{shown}\n\nCourtListener reports **{total}** matching case(s). Listing the "
                f"newest **{len(results)}**, in {int(time.monotonic() - started)} s. LexGraph "
                f"does not read the opinions; it only lists them.{more} A match is a lead, not "
                f"proof that the case turns on the provision. [Open this search on "
                f"CourtListener]({web}).",
                pd.DataFrame(rows, columns=_CASE_COLUMNS),
                gr.update(choices=make_checkbox_choices(results), value=[]), results,
            )

        case_search = case_go_btn.click(
            show_cases, [case_id_tb, _graph, tx_only_cb, whole_cb, cases_max],
            [cases_acc, cases_msg, cases_df, cases_pick, _cases],
            show_progress="hidden", concurrency_limit=None,
        )
        case_search.then(None, None, None, js=REDRAW_TABLES_JS)
        cases_stop_btn.click(
            lambda: "⏹ Stopped. Right-click a node to search again.", None, cases_msg,
            cancels=[case_search],
        )

        def save_cases(results, labels, folder_name):
            if not labels:
                return "Tick at least one case first."
            token = (load_settings().get("cl_api_token") or "").strip()
            name = re.sub(r"[^A-Za-z0-9._ -]", "_", folder_name or "").strip() or "LexGraph cases"
            dest = DATA_DIR / "courtlistener_downloads" / name
            log: list[str] = []
            saved = download_opinions(results, labels, dest, token, progress_cb=log.append)
            log.append(
                f"{len(saved)} file(s) saved in {dest}. In LexLocal, add that folder as a "
                "knowledge base to ask questions about them."
            )
            return "\n".join(log)

        save_cases_btn.click(save_cases, [_cases, cases_pick, save_folder_tb], save_cases_log)
        demo.load(None, None, None, js=_BRIDGE_JS)

        demo.load(
            lambda: header_html(
                "LexGraph — Legal Provision Graph",
                "Browse statutes and regulations, and choose the scope of your research.",
            ),
            outputs=[header],
        )

        # ── Loading sources ───────────────────────────────────────────────
        phmsa_btn.click(
            lambda: ("49", ", ".join(str(p) for p in PHMSA_PARTS[49])),
            outputs=[cfr_title_tb, cfr_parts_tb],
        )

        def usc_fn(titles_text):
            try:
                titles = parse_numbers(titles_text)
            except ValueError as exc:
                yield f"⚠ {exc}"
                return
            if not titles:
                yield "⚠ Enter at least one title number."
                return

            def job(log):
                from graph.usc_ingestion import download_usc_title
                for line in reload_notices(load_graph_registry(), usc_titles=titles):
                    log(line)
                for title in titles:
                    try:
                        download_usc_title(title, LADYBUG_DIR, log)
                    except Exception as exc:
                        log(f"✗ Title {title} failed: {exc}")

            yield from stream_job(job)

        def cfr_fn(title_text, parts_text):
            try:
                titles = parse_numbers(title_text)
                parts = parse_numbers(parts_text)
            except ValueError as exc:
                yield f"⚠ {exc}"
                return
            if len(titles) != 1:
                yield "⚠ Enter exactly one title number."
                return

            def job(log):
                from graph.cfr_ingestion import download_cfr_parts
                for line in reload_notices(
                        load_graph_registry(), cfr_title=titles[0], cfr_parts=parts):
                    log(line)
                download_cfr_parts(titles[0], parts or None, LADYBUG_DIR, log)

            yield from stream_job(job)

        def tx_fn(codes_text):
            codes = [c for c in re.split(r"[,\s]+", (codes_text or "").upper()) if c]
            if not codes:
                yield "⚠ Enter Texas code letters such as PE or FA, CN for the Constitution, or ALL."
                return

            def job(log):
                from graph.tx_ingestion import download_texas
                for line in reload_notices(
                        load_graph_registry(),
                        tx_codes=list(TEXAS_CODES) if codes == ["ALL"] else codes):
                    log(line)
                try:
                    download_texas(None if codes == ["ALL"] else codes, LADYBUG_DIR, log)
                except Exception as exc:
                    log(f"✗ Texas load failed: {exc}")

            yield from stream_job(job)

        for button, fn, inputs in (
            (usc_btn, usc_fn, [usc_titles_tb]),
            (cfr_btn, cfr_fn, [cfr_title_tb, cfr_parts_tb]),
            (tx_btn, tx_fn, [tx_codes_tb]),
        ):
            button.click(
                fn, inputs=inputs, outputs=[ingest_log], concurrency_id="graph-write",
            ).then(_status_frame, outputs=[status_df]).then(
                _loaded_markdown, outputs=[loaded_md],
            ).then(fn=None, js=REDRAW_TABLES_JS)

        # ── Search, expand and clear ──────────────────────────────────────
        def show_limits(sources):
            """Only the limit boxes of the chosen sources; all of them if none is."""
            return [gr.update(visible=not sources or name in sources)
                    for name in ("USC", "CFR", "TX")]

        source_dd.change(
            show_limits, inputs=[source_dd],
            outputs=[usc_limits, cfr_limits, tx_limits],
        )

        def source_limits(usc_titles, cfr_titles, cfr_parts, tx_codes):
            """The per-source limits the boxes describe, as search_provisions() takes."""
            texas_ids = []
            for letters in re.split(r"[,\s]+", (tx_codes or "").upper()):
                if not letters:
                    continue
                if letters not in TEXAS_CODES:
                    raise ValueError(
                        f"'{letters}' is not a Texas code: choose from "
                        + ", ".join(sorted(TEXAS_CODES)) + ".")
                texas_ids.append(TEXAS_CODES[letters][0])
            return {
                "USC": {"titles": parse_numbers(usc_titles)},
                "CFR": {"titles": parse_numbers(cfr_titles),
                        "parts": parse_numbers(cfr_parts)},
                "TX": {"titles": texas_ids},
            }

        def search_fn(query, source, usc_titles, cfr_titles, cfr_parts, tx_codes,
                      hops, graph, scope):
            def nothing(message):
                return (_results_frame([]), graph, _draw(graph, scope),
                        _title(graph, scope, message))

            if not (query or "").strip():
                return nothing("⚠ Enter a citation or keywords to search for.")
            try:
                limits = source_limits(usc_titles, cfr_titles, cfr_parts, tx_codes)
            except ValueError as exc:
                return nothing(f"⚠ {exc}")
            try:
                matches = search_provisions(
                    query, LADYBUG_DIR, source=source or None, limits=limits,
                )
                if not matches:
                    return nothing(
                        "⚠ Nothing found." if load_graph_registry()
                        else "⚠ The graph is empty. Load legal sources first."
                    )
                found = get_neighbors(
                    [m["id"] for m in matches], LADYBUG_DIR, hops=int(hops),
                )
                # A search replaces the view.  Only the research scope stays in it
                kept = get_provisions(list(scope), LADYBUG_DIR)
                merged, _ = merge_graph(found, {"nodes": kept, "edges": []})
                merged = _with_links(merged)
            except Exception as exc:
                return nothing(f"⚠ Search failed: {exc}")
            note = f"{len(matches)} match(es) for “{query.strip()}”."
            return (_results_frame(matches), merged, _draw(merged, scope),
                    _title(merged, scope, note))

        _search_inputs = [search_tb, source_dd, usc_title_filter_tb,
                          cfr_title_filter_tb, cfr_part_filter_tb, tx_code_filter_tb,
                          hops_sl, _graph, _scope]
        _search_outputs = [results_df, _graph, graph_html, graph_title_md]
        for trigger in (search_btn.click, search_tb.submit):
            trigger(search_fn, inputs=_search_inputs, outputs=_search_outputs).then(
                fn=None, js=REDRAW_TABLES_JS,
            )

        def expand_fn(entry, hops, graph, scope):
            entry = (entry or "").strip()

            def unchanged(message):
                return graph, gr.update(), _title(graph, scope, message)

            if not entry:
                return unchanged("⚠ Enter a citation or provision ID.")
            try:
                ids, missing = resolve_provisions(entry, LADYBUG_DIR)
                if not ids:
                    if missing:
                        return unchanged(
                            f"⚠ Not in the graph: `{', '.join(missing)}`. "
                            "Load its source first.")
                    return unchanged(
                        f"⚠ `{entry}` is not a citation or provision ID. To find "
                        "provisions by keyword, use **Search & Filter** on the left.")
                # Expanding also opens the subsections and shows what it is part of
                found = get_neighbors(
                    ids, LADYBUG_DIR, hops=max(int(hops), 1), parts=True)
                merged, omitted = merge_graph(graph, found)
                merged = _with_links(merged)
            except Exception as exc:
                return unchanged(f"⚠ Expand failed: {exc}")
            note = f"Expanded `{', '.join(ids)}`."
            if missing:
                note += f" Not in the graph: `{', '.join(missing)}`."
            if omitted:
                note += f" {omitted} provision(s) did not fit."
            return merged, _draw(merged, scope), _title(merged, scope, note)

        for trigger in (expand_btn.click, expand_node_tb.submit):
            trigger(
                expand_fn, inputs=[expand_node_tb, hops_sl, _graph, _scope],
                outputs=[_graph, graph_html, graph_title_md],
            )

        clear_graph_btn.click(
            lambda: (dict(_EMPTY_GRAPH), _draw(_EMPTY_GRAPH, []), ""),
            outputs=[_graph, graph_html, graph_title_md],
        )

        # ── Scope ─────────────────────────────────────────────────────────
        _scope_outputs = [_scope, scope_df, _scope_selected, scope_msg,
                          _graph, graph_html, graph_title_md]

        def scope_result(scope, graph, message):
            """Everything that changes when the scope does."""
            # Scope provisions are always part of the view
            missing = [i for i in scope if i not in {n["id"] for n in graph["nodes"]}]
            if missing:
                found = get_provisions(missing, LADYBUG_DIR)
                graph, _ = merge_graph(graph, {"nodes": found, "edges": []})
                graph = _with_links(graph)
            return (scope, _scope_frame(scope), "", message, graph,
                    _draw(graph, scope), _title(graph, scope))

        def add_fn(results, scope, graph):
            checked = [
                str(row[1]) for row in results.itertuples(index=False)
                if str(row[0]).lower() in ("true", "1") and str(row[1]).strip()
            ]
            if not checked:
                return scope_result(scope, graph, "⚠ Tick the ✓ box of a search result first.")
            added = [i for i in checked if i not in scope]
            return scope_result(
                [*scope, *added], graph, f"Added {len(added)} provision(s).",
            )

        add_to_scope_btn.click(
            add_fn, inputs=[results_df, _scope, _graph], outputs=_scope_outputs,
        ).then(fn=None, js=REDRAW_TABLES_JS)

        def select_fn(evt: gr.SelectData):
            row = evt.row_value or []
            key = str(row[0]) if row else ""
            return key, (f"Selected: `{key}`" if key
                         else "Click a row to select it for removal.")

        scope_df.select(select_fn, outputs=[_scope_selected, scope_msg])

        def remove_fn(selected, scope, graph):
            if selected not in scope:
                return scope_result(scope, graph, "⚠ Click a scope row first.")
            return scope_result(
                [i for i in scope if i != selected], graph, f"Removed `{selected}`.",
            )

        remove_from_scope_btn.click(
            remove_fn, inputs=[_scope_selected, _scope, _graph], outputs=_scope_outputs,
        ).then(fn=None, js=REDRAW_TABLES_JS)

        clear_scope_btn.click(
            lambda graph: scope_result([], graph, "Scope cleared."),
            inputs=[_graph], outputs=_scope_outputs,
        ).then(fn=None, js=REDRAW_TABLES_JS)

        def export_fn(scope, hops, note):
            if not scope:
                return "⚠ The scope is empty."
            try:
                path = save_scope(scope, int(hops), PLANS_DIR, (note or "").strip())
            except (OSError, ScopeError) as exc:
                return f"⚠ Could not export: {exc}"
            return f"✓ Exported {len(scope)} provision(s) to `{path}`"

        export_btn.click(
            export_fn, inputs=[_scope, scope_hops_sl, note_tb], outputs=[export_status],
        )

        def import_fn(path, scope, graph, hops, note):
            try:
                loaded = load_scope(path)
            except (OSError, ScopeError) as exc:
                return (*scope_result(scope, graph, f"⚠ {exc}"), hops, note)
            ids = loaded["scope_ids"]
            return (
                *scope_result(ids, graph, f"Loaded {len(ids)} provision(s)."),
                loaded["hops"], loaded["note"],
            )

        import_btn.click(
            import_fn, inputs=[import_tb, _scope, _graph, scope_hops_sl, note_tb],
            outputs=[*_scope_outputs, scope_hops_sl, note_tb],
        ).then(fn=None, js=REDRAW_TABLES_JS)

        # ── Graph status ──────────────────────────────────────────────────
        for trigger in (refresh_status_btn.click, demo.load):
            trigger(_status_frame, outputs=[status_df]).then(
                _loaded_markdown, outputs=[loaded_md],
            ).then(fn=None, js=REDRAW_TABLES_JS)

        def delete_fn(key, scope):
            try:
                count = delete_source(key, LADYBUG_DIR)
            except KeyError as exc:
                return (_status_frame(), f"⚠ {exc.args[0]}", gr.update(),
                        gr.update(), gr.update(), gr.update())
            except Exception as exc:
                return (_status_frame(), f"⚠ Could not delete: {exc}", gr.update(),
                        gr.update(), gr.update(), gr.update())
            # The view may show deleted provisions, so start it again
            return (
                _status_frame(),
                f"✓ Deleted **{key.strip().upper()}** ({count:,} provision(s)).",
                dict(_EMPTY_GRAPH), _draw(_EMPTY_GRAPH, []), "", _scope_frame(scope),
            )

        delete_source_btn.click(
            delete_fn, inputs=[delete_source_tb, _scope],
            outputs=[status_df, delete_status, _graph, graph_html, graph_title_md,
                     scope_df],
            concurrency_id="graph-write",
        ).then(_loaded_markdown, outputs=[loaded_md]).then(
            fn=None, js=REDRAW_TABLES_JS)

    return demo


def main() -> None:
    parser = argparse.ArgumentParser(description="LexGraph legal provision graph")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()

    old = set_aside_old_registry(LADYBUG_DIR)
    if old:
        print(f"Sources loaded by an earlier version are listed in data/{old}. "
              "Load them again here to add them to the new graph.")
    # Create the graph and its tables so LexLocal finds them
    from graph.schema import connect
    with connect(LADYBUG_DIR, read_only=False):
        pass

    build_ui().launch(
        server_name=args.host,
        server_port=args.port,
        show_error=True,
        theme=gr.themes.Soft(primary_hue="slate", neutral_hue="gray"),
        css=_CSS,
    )


if __name__ == "__main__":
    main()
