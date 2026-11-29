"""
======================================================================

LexLocal — AI-powered legal document assistant.

This application enables the user to create knowledge bases that can 
be accessed via a web-interface for use as a RAG (retrieval augmented
generation) so that the user can "chat" with their documents with a 
language interface.  This application uses Ollama and models that are 
downloaded via Ollama.

    Run with:  uv run app.py

    For LAN access, run with:  uv run app.py --lan

Copyright, 2026 by Ronald L. Chichester

This application is distributed under the MIT license.
    
======================================================================
"""

import functools
import os
import re
import sys
import json
import queue
import socket
import platform
import subprocess
import threading
import uuid
from pathlib import Path

import gradio as gr
import httpx
import pandas as pd

# Set after demo.launch() so URL-display handlers can read live URLs.
_demo_ref: gr.Blocks | None = None


def _display_env() -> dict:
    """
    Build an environment dict for tkinter subprocesses.

    On Linux the subprocess must inherit DISPLAY / XAUTHORITY (X11) or
    WAYLAND_DISPLAY so that tkinter can connect to the graphical session.
    We pass the full current environment and ensure those keys are present.
    """
    env = os.environ.copy()
    # Ensure X11 / Wayland keys propagate (they may be absent on a headless
    # server, in which case tkinter will fail — see _has_display()).
    for key in ("DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR"):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def _has_display() -> bool:
    """Return True if a graphical display appears to be available."""
    if platform.system() in ("Darwin", "Windows"):
        return True
    # Linux / other POSIX: need X11 or Wayland
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _pick_folder() -> str:
    """
    Open a native OS folder-picker dialog and return the chosen path.

    Runs tkinter in a subprocess so it gets its own main thread — required
    on macOS (and avoids any Gradio thread-safety issues on all platforms).
    Returns an empty string if the user cancels or no display is available.
    """
    if not _has_display():
        return ""

    # The focus/topmost dance is macOS-specific.  On Linux the same sequence
    # can crash some window managers (especially under Wayland), so we use a
    # simpler approach there.
    if platform.system() == "Darwin":
        focus_lines = (
            "root.wm_attributes('-topmost', True);"
            "root.deiconify();"
            "root.lift();"
            "root.focus_force();"
            "root.update();"
            "root.withdraw();"
        )
    else:
        # Linux / Windows: just withdraw immediately; the dialog raises itself.
        focus_lines = "root.withdraw();"

    script = (
        "import tkinter as tk;"
        "from tkinter import filedialog;"
        "root = tk.Tk();"
        + focus_lines +
        "path = filedialog.askdirectory(parent=root, title='Select Knowledge Base Folder');"
        "root.destroy();"
        "print(path, end='')"
    )
    try:
        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True, text=True, timeout=120,
            env=_display_env(),
        )
        return result.stdout.strip()
    except Exception:
        return ""


def _pick_file() -> str:
    """
    Open a native OS file-picker dialog restricted to supported document types.
    Runs in a subprocess for the same reason as _pick_folder.
    Returns the chosen path, or an empty string on cancel / no display.
    """
    if not _has_display():
        return ""

    if platform.system() == "Darwin":
        focus_lines = (
            "root.wm_attributes('-topmost', True);"
            "root.deiconify();"
            "root.lift();"
            "root.focus_force();"
            "root.update();"
            "root.withdraw();"
        )
    else:
        focus_lines = "root.withdraw();"

    script = (
        "import tkinter as tk;"
        "from tkinter import filedialog;"
        "root = tk.Tk();"
        + focus_lines +
        "path = filedialog.askopenfilename("
        "    parent=root,"
        "    title='Select Document to Summarize',"
        "    filetypes=["
        "        ('All supported', '*.pdf *.docx *.xlsx *.odt *.txt *.md'),"
        "        ('PDF files', '*.pdf'),"
        "        ('Word documents', '*.docx'),"
        "        ('Excel workbooks', '*.xlsx'),"
        "        ('OpenDocument Text', '*.odt'),"
        "        ('Text / Markdown', '*.txt *.md'),"
        "        ('All files', '*.*'),"
        "    ]"
        ");"
        "root.destroy();"
        "print(path, end='')"
    )
    try:
        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True, text=True, timeout=120,
            env=_display_env(),
        )
        return result.stdout.strip()
    except Exception:
        return ""


# Maximum characters sent to the LLM for summarisation.  Very large documents
# are truncated with a warning rather than silently failing with a context error.
_MAX_SUMMARY_CHARS = 120_000


def _extract_file_text(file_path: Path) -> tuple[str, str]:
    """
    Extract the full text of *file_path* using the same extractors as ingestion.
    Returns (text, info_message).  info_message describes any truncation or
    warnings; it is an empty string when everything went smoothly.
    """
    from rag.ingestion import _load_pdf, _load_office_doc, SUPPORTED_EXTENSIONS

    suffix = file_path.suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        return "", f"⚠ Unsupported file type '{suffix}'. Supported: {SUPPORTED_EXTENSIONS}"

    warnings: list[str] = []

    try:
        if suffix == ".pdf":
            text = _load_pdf(file_path, log=lambda m: warnings.append(m))
        else:
            text = _load_office_doc(file_path)
    except Exception as exc:
        return "", f"⚠ Could not read file: {exc}"

    if not text.strip():
        return "", "⚠ No text could be extracted from this file."

    info = ""
    if len(text) > _MAX_SUMMARY_CHARS:
        original_chars = len(text)
        text = text[:_MAX_SUMMARY_CHARS]
        info = (
            f"⚠ Document is very large ({original_chars:,} characters). "
            f"Only the first {_MAX_SUMMARY_CHARS:,} characters were sent to the model. "
            "Consider splitting the document or using a model with a larger context window."
        )

    return text, info


sys.path.insert(0, str(Path(__file__).parent))
from config import (
    DEFAULT_OLLAMA_BASE,
    DEFAULT_EMBED_MODEL,
    DEFAULT_CHAT_MODEL,
    DEFAULT_SUMMARIZE_PROMPT,
    load_registry,
    register_kb,
    remove_kb,
    rename_kb,
    load_settings,
    save_settings,
    set_kb_extensions,
    load_graph_registry,
    KUZU_DIR,
)
from agents.legal_agent import run_agent
from graph.explore import (
    available_sources,
    long_label,
    neighbourhood,
    render_svg,
    selection_text,
    short_label,
)
from agents.mind_map import (
    PlanError,
    generate_mind_map,
    list_plans,
    load_plan,
    mind_map_to_task_list,
    save_plan,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_ollama_models(base_url: str = DEFAULT_OLLAMA_BASE) -> list[str]:
    """
    Fetch the list of models currently installed in the Ollama instance.
    Returns an empty list (not a fake default) so callers can distinguish
    "Ollama is unreachable" from "Ollama is running but has no models".
    """
    try:
        resp = httpx.get(f"{base_url}/api/tags", timeout=4)
        resp.raise_for_status()
        models = [m["name"] for m in resp.json().get("models", [])]
        return sorted(models)
    except Exception:
        return []


def _validated_model(model: str, models: list[str]) -> str:
    """
    Return *model* if it is in the *models* list, otherwise return the first
    available model, or an empty string if Ollama has no models at all.
    """
    if model in models:
        return model
    return models[0] if models else ""


def _registry_to_table(registry: dict) -> list[list]:
    rows = []
    for name, info in registry.items():
        status = "✓ Indexed" if info.get("indexed") else "⏳ Not indexed"
        rows.append([name, info.get("folder", ""), status, info.get("doc_count", 0)])
    return rows


def _kb_choices(registry: dict) -> list[str]:
    return [name for name, info in registry.items() if info.get("indexed")]


# File-type filter shown on the Knowledge Bases tab
_FILE_TYPES = [
    ("PDF", ".pdf"),
    ("Word (.docx)", ".docx"),
    ("Markdown (.md)", ".md"),
    ("Excel (.xlsx)", ".xlsx"),
    ("OpenDocument (.odt)", ".odt"),
    ("Text (.txt)", ".txt"),
]
_DEFAULT_FILE_TYPES = [".pdf", ".docx", ".md", ".txt"]


# ---------------------------------------------------------------------------
# Legal graph and research planner helpers
# ---------------------------------------------------------------------------

def _graph_status_rows() -> list[list]:
    return [
        [key, entry.get("count", 0), str(entry.get("ingested_at", "")).replace("T", " ")]
        for key, entry in sorted(load_graph_registry().items())
    ]


def _parse_numbers(text: str) -> list[int]:
    """Parse "26, 49" into [26, 49].  Raises ValueError on anything else."""
    items = [t for t in (text or "").replace(";", ",").replace(" ", ",").split(",") if t]
    if not all(t.isdigit() and int(t) > 0 for t in items):
        raise ValueError("Enter positive whole numbers separated by commas.")
    return list(dict.fromkeys(int(t) for t in items))


def _stream_job(job):
    """
    Run job(log) in a background thread and yield the growing log text, the
    same way ingestion is streamed.
    """
    log_q: queue.Queue[str | None] = queue.Queue()

    def worker():
        try:
            job(log_q.put)
        except Exception as exc:
            log_q.put(f"✗ Failed: {exc}")
        finally:
            log_q.put(None)

    threading.Thread(target=worker, daemon=True).start()
    lines: list[str] = []
    while True:
        try:
            msg = log_q.get(timeout=2)
        except queue.Empty:
            yield "\n".join(lines) + "\n⏳ working…"
            continue
        if msg is None:
            break
        lines.append(msg)
        yield "\n".join(lines)
    yield "\n".join(lines) + "\n\n✅ Finished."


# Gradio's virtual table keeps the old number of visible rows after an update
# until it is scrolled.  Run this after changing a table's contents.
_REDRAW_TABLES_JS = """
() => { for (const ms of [100, 600]) setTimeout(() => document
    .querySelectorAll('.virtual-table-viewport')
    .forEach(v => v.dispatchEvent(new Event('scroll'))), ms); }
"""

_PLAN_COLUMNS = ["ID", "Task", "Depth", "Include"]
# Longest research context handed to the model from the Chat tab
_MAX_CHAT_CONTEXT = 12_000
# Provision text sent from the Graph Explorer, within the chat context limit
_MAX_GRAPH_TEXT = 12_000


def _plan_frame(tasks: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(
        [[t["id"], t["label"], int(t["depth"]), bool(t.get("include", True))] for t in tasks],
        columns=_PLAN_COLUMNS,
    )


def _plan_rows(frame, default_depth: int) -> list[dict]:
    """Read the (possibly hand-edited) plan editor back into task dicts."""
    from agents.mind_map import clamp_depth
    tasks = []
    if frame is None:
        return tasks
    for index, row in enumerate(frame.itertuples(index=False), 1):
        task_id, label, depth, include = list(row)[:4]
        label = "" if pd.isna(label) else str(label).strip()
        if not label:
            continue
        if isinstance(include, str):
            include = include.strip().lower() in ("true", "1", "yes", "y")
        tasks.append({
            "id": f"row{index}" if pd.isna(task_id) or not str(task_id).strip() else str(task_id),
            "label": label,
            "depth": clamp_depth(depth, int(default_depth)),
            "include": bool(include) and not pd.isna(include),
        })
    return tasks


# First line of a Graph Explorer context; the id ties it to its selection
_GRAPH_CONTEXT_RE = re.compile(r"^⚖ Legal graph selection #(\w+)( \(restricted\))?")


def _allowed_provisions(context: str, focus: dict | None) -> list[str] | None:
    """
    The provisions the graph search is limited to for this chat context, or
    None when it is unrestricted.  A restricted context whose selection is no
    longer held allows nothing, rather than everything.
    """
    match = _GRAPH_CONTEXT_RE.match(context or "")
    if not match or not match.group(2):
        return None
    return list((focus or {}).get(match.group(1), []))


def _message_text(content) -> str:
    """Text of a chat message, which Gradio may return as a list of parts."""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        return str(content.get("text", ""))
    if isinstance(content, list):
        return "".join(_message_text(part) for part in content)
    return ""


# ---------------------------------------------------------------------------
# Ingestion thread
# ---------------------------------------------------------------------------

def _ingest_streaming(
    kb_name: str,
    folder: str,
    embed_model: str,
    ollama_base: str,
    log_q: "queue.Queue[str | None]",
    force_full: bool = False,
) -> None:
    """Run ingestion in a background thread; push each log line onto log_q.
    Puts None as a sentinel when done."""
    from rag.ingestion import ingest_folder
    extensions = load_registry().get(kb_name, {}).get("extensions")

    def cb(msg: str):
        log_q.put(msg)

    try:
        ingest_folder(
            kb_name, folder, embed_model, ollama_base,
            progress_cb=cb, force_full=force_full, extensions=extensions,
        )
    except Exception as exc:
        log_q.put(f"✗ Ingestion failed: {exc}")
    finally:
        log_q.put(None)  # sentinel — signals completion to the UI generator


# ---------------------------------------------------------------------------
# Build the Gradio interface
# ---------------------------------------------------------------------------

def build_ui(lan_mode: bool = False) -> gr.Blocks:

    # Load persisted settings and validate the saved chat model against whatever
    # Ollama actually has installed right now.
    _settings         = load_settings()
    _ollama_models    = _get_ollama_models(_settings["ollama_base"])
    _active_model     = _validated_model(_settings["chat_model"], _ollama_models)
    _active_sum_model = _validated_model(_settings.get("sum_model", _settings["chat_model"]), _ollama_models)
    _chat_temperature = float(_settings.get("chat_temperature", 0.1))
    _sum_temperature  = float(_settings.get("sum_temperature",  0.1))

    # If the saved chat model no longer exists, update the settings file immediately
    # so the stale name is not written back on the next auto-save.
    if _active_model != _settings["chat_model"]:
        save_settings({**_settings, "chat_model": _active_model})
        _settings["chat_model"] = _active_model
    # Same validation for the summarizer model.
    if _active_sum_model != _settings.get("sum_model"):
        save_settings({**_settings, "sum_model": _active_sum_model})
        _settings["sum_model"] = _active_sum_model

    with gr.Blocks(title="LexLocal — Legal AI Assistant") as demo:

        gr.Markdown(
            "# ⚖ LexLocal — Legal AI Assistant\n"
            "A locally-running legal research assistant powered by Ollama. "
            "No data leaves your machine."
        )

        # Shared state: raw CourtListener search results list
        _cl_results_state = gr.State([])
        # Graph Explorer selections sent to Chat: {selection id: [provision ids]}
        _graph_focus = gr.State({})

        # No background timers for KB or URL — refreshes are triggered explicitly
        # after each mutating operation so the UI is never interrupted mid-scroll.

        # ================================================================
        # Tab 1 — Settings
        # ================================================================
        with gr.Tab("⚙ Settings"):

            with gr.Row():
                # ── Ollama ─────────────────────────────────────────────
                with gr.Column():
                    gr.Markdown("### 🦙 Ollama Server")
                    ollama_url = gr.Textbox(
                        label="Ollama Base URL",
                        value=_settings["ollama_base"],
                        placeholder="http://localhost:11434",
                    )
                    embed_model_box = gr.Textbox(
                        label="Embedding Model",
                        value=_settings["embed_model"],
                        info="Must be pulled in Ollama (e.g. nomic-embed-text)",
                    )
                    test_btn    = gr.Button("🔌 Test Connection", variant="secondary")
                    conn_status = gr.Markdown("")

                # ── CourtListener ───────────────────────────────────────
                with gr.Column():
                    gr.Markdown("### 🏛 CourtListener API")
                    gr.Markdown(
                        "CourtListener provides free access to millions of published court "
                        "opinions. An API token raises your rate limit and is **free** — "
                        "register at "
                        "[courtlistener.com/register](https://www.courtlistener.com/register/)."
                    )
                    cl_token = gr.Textbox(
                        label="CourtListener API Token  (optional)",
                        value=_settings["cl_api_token"],
                        placeholder="Token abc123def456…",
                        type="password",
                    )

            gr.Markdown("---")
            gr.Markdown("### 🌐 App URLs")
            if lan_mode:
                gr.Markdown(
                    "✅ **LAN mode is active.** "
                    "Share the URL below with colleagues on the same network — "
                    "anyone on the LAN can open it in their browser."
                )
            else:
                gr.Markdown(
                    "⚠️ **LAN mode is not enabled.** "
                    "The app is only accessible on *this machine*. "
                    "To allow other devices on the network to connect, "
                    "restart with:  \n"
                    "`uv run app.py --lan`"
                )
            with gr.Row():
                local_url_box = gr.Textbox(
                    label="Local / LAN URL" if lan_mode else "Local URL (this machine only)",
                    interactive=False, scale=4, buttons=["copy"],
                    placeholder="(loading…)",
                )
                refresh_url_btn = gr.Button("↺ Refresh", scale=1, size="sm")
            share_note = gr.Markdown("")

        # ================================================================
        # Tab 2 — Knowledge Bases
        # ================================================================
        with gr.Tab("📚 Knowledge Bases"):

            gr.Markdown("### Current Knowledge Bases")
            kb_table = gr.Dataframe(
                headers=["Name", "Folder", "Status", "Documents"],
                value=_registry_to_table(load_registry()),
                interactive=False,
                wrap=True,
            )
            gr.Markdown(
                "💾 Backup tip: copy the entire data/lancedb/ folder to back up "
                "all knowledge bases."
            )

            with gr.Row():
                # ── Add KB ──────────────────────────────────────────────
                with gr.Column():
                    gr.Markdown("### ➕ Add Knowledge Base")
                    kb_name_input = gr.Textbox(
                        label="Knowledge Base Name",
                        placeholder="e.g. Johnson v Smith Case File",
                    )
                    with gr.Row():
                        kb_folder_input = gr.Textbox(
                            label="Folder Path",
                            placeholder="/Users/you/Documents/case-001",
                            scale=4,
                        )
                        browse_btn = gr.Button("📁 Browse…", scale=1, min_width=110)
                    file_types_chk = gr.CheckboxGroup(
                        choices=_FILE_TYPES,
                        value=_DEFAULT_FILE_TYPES,
                        label="File types to ingest",
                        info="Saved with the KB and reused when it is re-indexed.",
                    )
                    with gr.Row():
                        add_btn    = gr.Button("Add KB (no index)", variant="secondary")
                        ingest_btn = gr.Button("Add + Ingest Now",  variant="primary")
                    ingest_log = gr.Textbox(
                        label="Ingestion Log",
                        lines=10, interactive=False,
                        elem_classes=["log-box"],
                    )

                # ── Modify KB ────────────────────────────────────────────
                with gr.Column():
                    gr.Markdown("### ✏ Modify a Knowledge Base")
                    modify_kb_dd = gr.Dropdown(
                        choices=list(load_registry().keys()),
                        label="Select Knowledge Base",
                        allow_custom_value=False,
                    )
                    with gr.Row():
                        reindex_btn = gr.Button("↺ Re-index", variant="primary", scale=1)
                        delete_btn  = gr.Button("🗑 Delete",   variant="stop",    scale=1)
                    force_full_chk = gr.Checkbox(
                        label="Force full re-index",
                        value=False,
                        info=(
                            "Unchecked = fast incremental (only new/changed files).  "
                            "Checked = drop table and re-embed everything from scratch "
                            "(use when switching embedding models)."
                        ),
                    )

                    gr.Markdown("#### ✏ Rename Knowledge Base")
                    with gr.Row():
                        rename_input = gr.Textbox(
                            label="New Name",
                            placeholder="Enter new KB name…",
                            scale=3,
                        )
                        rename_btn = gr.Button("✏ Rename", variant="secondary", scale=1)
                    rename_msg  = gr.Markdown("")
                    delete_msg  = gr.Markdown("")
                    reindex_log = gr.Textbox(
                        label="Re-index Log",
                        lines=10, interactive=False,
                        elem_classes=["log-box"],
                    )

            gr.Markdown("---")
            with gr.Row():
                view_log_btn = gr.Button("📋 View Ingestion Log File", size="sm")
                from config import DATA_DIR as _DATA_DIR
                gr.Markdown(
                    f"Log: `{_DATA_DIR}/ingestion.log`  "
                    "(tail it in a terminal for live output during long ingestions)"
                )
            log_viewer = gr.Textbox(
                label="ingestion.log (last 100 lines)",
                lines=12, interactive=False,
                elem_classes=["log-box"], visible=False,
            )

        # ================================================================
        # Legal Sources (statutory / regulatory graph)
        # ================================================================
        with gr.Tab("⚖ Legal Sources") as legal_tab:

            gr.Markdown(
                "Load statutes and regulations into the legal knowledge graph, "
                "which records how provisions cite, define and incorporate one "
                "another. This is separate from the knowledge bases."
            )
            with gr.Row():
                with gr.Column():
                    gr.Markdown("### A — United States Code")
                    usc_title_input = gr.Textbox(
                        label="Title numbers", placeholder="26, 49",
                    )
                    usc_download_btn = gr.Button(
                        "⬇ Download & Index USC Titles", variant="primary",
                    )
                    usc_log = gr.Textbox(
                        label="USC Log", lines=10, interactive=False,
                        elem_classes=["log-box"],
                    )
                with gr.Column():
                    gr.Markdown("### B — Code of Federal Regulations")
                    cfr_title_input = gr.Textbox(label="Title number", placeholder="49")
                    cfr_parts_input = gr.Textbox(
                        label="Part numbers",
                        placeholder="192, 195  (blank = every part in the title)",
                    )
                    cfr_phmsa_btn = gr.Button(
                        "🔧 Load All PHMSA Parts (49 CFR 191–199)", variant="secondary",
                    )
                    cfr_download_btn = gr.Button(
                        "⬇ Download & Index CFR Parts", variant="primary",
                    )
                    cfr_log = gr.Textbox(
                        label="CFR Log", lines=10, interactive=False,
                        elem_classes=["log-box"],
                    )

            gr.Markdown("---\n### C — Graph Database Status")
            graph_status_table = gr.Dataframe(
                headers=["Source", "Provisions", "Indexed At"],
                value=_graph_status_rows(),
                interactive=False,
                wrap=True,
            )
            _graph_selected = gr.State("")
            graph_selected_msg = gr.Markdown("Click a row to select a source.")
            with gr.Row():
                graph_refresh_btn = gr.Button("↺ Refresh", variant="secondary")
                graph_delete_btn  = gr.Button("🗑 Delete Selected Source", variant="stop")

            gr.Markdown(
                "---\n### D — Document Citation Linking\n"
                "Find the USC and CFR citations in a knowledge base's documents and "
                "link them to provisions already in the graph."
            )
            with gr.Row():
                link_doc_dd = gr.Dropdown(
                    choices=list(load_registry().keys()),
                    value=None,
                    label="Knowledge Base",
                    scale=3,
                )
                link_doc_btn = gr.Button("🔗 Extract & Link Citations to Graph", scale=1)
            link_log = gr.Textbox(
                label="Citation Linking Log", lines=10, interactive=False,
                elem_classes=["log-box"],
            )

        # ================================================================
        # Graph Explorer
        # ================================================================
        with gr.Tab("🕸 Graph Explorer") as explorer_tab:

            gr.Markdown(
                "See how loaded provisions link to one another, choose the ones "
                "that matter, and send them to the 💬 Chat tab as the focus of "
                "your next question."
            )
            _gx_graph = gr.State({"nodes": [], "edges": [], "omitted": 0})
            _gx_excluded = gr.State([])
            _gx_known_sources = gr.State([])
            with gr.Row():
                with gr.Column(scale=1):
                    gr.Markdown("### 1 — Starting provisions")
                    gx_query = gr.Textbox(
                        label="Search the graph",
                        placeholder="49 CFR 192.611, or keywords",
                    )
                    gx_search_btn = gr.Button("🔎 Search")
                    gx_start = gr.Dropdown(
                        choices=[], value=[], multiselect=True,
                        label="Start from (pick one or more)",
                    )
                    gr.Markdown("### 2 — Focus")
                    gx_sources = gr.CheckboxGroup(
                        choices=[], value=[], label="Sources to include",
                    )
                    gx_depth = gr.Slider(
                        minimum=1, maximum=4, value=1, step=1,
                        label="Links out from the start",
                    )
                    gx_status = gr.Markdown("")
                with gr.Column(scale=2):
                    gx_diagram = gr.HTML(render_svg({"nodes": [], "edges": []}, set(), []))
                    gr.Markdown("### 3 — Provisions in focus")
                    with gr.Row():
                        gx_all_btn = gr.Button("Select all", size="sm")
                        gx_none_btn = gr.Button("Select none", size="sm")
                    gx_nodes = gr.CheckboxGroup(
                        choices=[], value=[], label="Untick a provision to leave it out",
                        elem_classes=["gx-nodes"],
                    )
                    gr.Markdown("### 4 — Use in Chat")
                    gx_size = gr.Markdown("")
                    gx_strict = gr.Checkbox(
                        value=True,
                        label="Limit the assistant's legal graph search to this selection",
                        info="Knowledge bases ticked on the Chat tab are still searched.",
                    )
                    gx_send_btn = gr.Button("💬 Send to Chat", variant="primary")
                    gx_send_status = gr.Markdown("")

        # ================================================================
        # Tab 3 — CourtListener
        # ================================================================
        with gr.Tab("🏛 CourtListener"):

            gr.Markdown(
                "## 🏛 CourtListener — AI-Assisted Opinion Search\n"
                "Describe your legal research need in plain English and let the AI "
                "extract search parameters for you, or fill them in manually.  \n"
                "Select the opinions you want, then download and ingest them into any "
                "knowledge base in one step."
            )

            with gr.Row():
                # ── Left: AI description → parameters ───────────────────
                with gr.Column(scale=1):
                    gr.Markdown(
                        "### 🤖 Describe Your Research Need\n"
                        "Type what you are looking for in plain English. "
                        "The AI will extract a query, court filter, and date range "
                        "and pre-fill the search parameters for you."
                    )
                    cl_natural = gr.Textbox(
                        label="What are you looking for?",
                        placeholder=(
                            "e.g.  Recent 9th Circuit decisions about GPS tracking "
                            "devices and the automobile exception to the Fourth "
                            "Amendment, decided after 2018."
                        ),
                        lines=6,
                    )
                    cl_ai_btn    = gr.Button(
                        "🤖 Generate Search Parameters", variant="secondary"
                    )
                    cl_ai_status = gr.Markdown("")
                    gr.Markdown(
                        "_Uses whichever **Chat Model** is selected on the 💬 Chat tab. "
                        "Ollama must be running._"
                    )

                # ── Right: Search parameters (manual or AI-filled) ───────
                with gr.Column(scale=1):
                    gr.Markdown("### 🔎 Search Parameters")
                    cl_query = gr.Textbox(
                        label="Search Query",
                        placeholder=(
                            "e.g.  fourth amendment automobile exception "
                            "warrantless search"
                        ),
                        lines=2,
                    )
                    with gr.Row():
                        cl_semantic = gr.Checkbox(
                            label="Semantic (AI) search",
                            value=True,
                            info="Uncheck for exact keyword matching",
                            scale=1,
                        )
                        cl_page_size = gr.Slider(
                            minimum=5, maximum=1000, value=20, step=5,
                            label="Max results", scale=2,
                            info="Large values (>100) fetch multiple API pages and may take a moment.",
                        )
                    with gr.Row():
                        cl_court = gr.Textbox(
                            label="Court filter",
                            placeholder="scotus  ca9  nyed … (blank = all courts)",
                            scale=2,
                        )
                        cl_after  = gr.Textbox(
                            label="Opinion issued after",
                            placeholder="YYYY-MM-DD",
                            info="Date the opinion was issued by the court",
                            scale=1,
                        )
                        cl_before = gr.Textbox(
                            label="Opinion issued before",
                            placeholder="YYYY-MM-DD",
                            info="Date the opinion was issued by the court",
                            scale=1,
                        )
                    cl_search_btn = gr.Button(
                        "🔍 Search CourtListener", variant="primary"
                    )

            cl_search_status = gr.Markdown("")
            cl_query_sent = gr.Textbox(
                label="Query sent to CourtListener",
                interactive=False,
                placeholder="(URL will appear here after you click Search)",
                lines=2,
            )

            cl_results_table = gr.Dataframe(
                headers=["ID", "Case Name", "Court", "Date Issued", "Citations", "PDF?"],
                value=[],
                interactive=False,
                wrap=True,
                label="Search Results",
            )

            with gr.Row():
                cl_select_all_btn = gr.Button(
                    "☑ Select All",      size="sm", variant="secondary"
                )
                cl_clear_sel_btn  = gr.Button(
                    "☐ Clear Selection", size="sm", variant="secondary"
                )

            cl_checkboxes = gr.CheckboxGroup(
                choices=[],
                label="Select opinions to download",
                interactive=True,
            )

            gr.Markdown("---")
            gr.Markdown(
                "### 📥 Add Selected Opinions to a Knowledge Base\n"
                "Choose an **existing** KB to append documents to its folder (they "
                "will be indexed automatically), or select **— New KB —** to create "
                "a fresh knowledge base."
            )
            with gr.Row():
                cl_dest_dd = gr.Dropdown(
                    choices=["— New KB —"] + list(load_registry().keys()),
                    label="Destination Knowledge Base",
                    value="— New KB —",
                    scale=2,
                    allow_custom_value=False,
                    info=(
                        "Existing KB: documents are saved to a courtlistener/ "
                        "sub-folder and re-indexed automatically."
                    ),
                )
                cl_new_kb_name = gr.Textbox(
                    label="New KB name  (only when creating a new KB)",
                    placeholder="e.g.  4th Amendment Automobile Cases",
                    scale=2,
                )
            cl_download_btn = gr.Button(
                "⬇ Download Selected Opinions & Ingest into KB",
                variant="primary",
            )
            cl_log = gr.Textbox(
                label="Download / Ingestion Log",
                lines=14, interactive=False,
                elem_classes=["log-box"],
            )

        # ================================================================
        # Research Planner
        # ================================================================
        with gr.Tab("🗺 Research Planner") as planner_tab:

            _plan_state = gr.State({})

            with gr.Row():
                with gr.Column(scale=1):
                    gr.Markdown("### Research Planner")
                    plan_prompt = gr.Textbox(
                        label="Describe your research question or task", lines=6,
                    )
                    generate_plan_btn = gr.Button("🤖 Generate Research Plan")
                    plan_model_dd = gr.Dropdown(
                        choices=_ollama_models,
                        value=_active_model,
                        label="Model",
                        allow_custom_value=True,
                    )
                    traversal_depth_sl = gr.Slider(
                        minimum=1, maximum=4, value=2, step=1,
                        label="Default graph traversal depth",
                    )
                    plan_status = gr.Markdown("")
                    plan_history_dd = gr.Dropdown(
                        choices=list_plans(), value=None,
                        label="Saved plans (most recent first)",
                    )

                with gr.Column(scale=2):
                    gr.Markdown(
                        "### Plan Editor\n"
                        "Edit tasks or depth, and untick **Include** to skip a task. "
                        "Execution uses the knowledge bases and temperature selected "
                        "on the 💬 Chat tab."
                    )
                    plan_tree = gr.Dataframe(
                        value=_plan_frame([]),
                        headers=_PLAN_COLUMNS,
                        datatype=["str", "str", "number", "bool"],
                        interactive=True,
                        wrap=True,
                        column_widths=["10%", "65%", "12%", "13%"],
                    )
                    with gr.Row():
                        run_plan_btn = gr.Button("▶ Execute Research Plan", variant="primary")
                        stop_plan_btn = gr.Button("⏹ Stop", variant="stop")
                        add_to_chat_btn = gr.Button("💬 Send to Chat")

            plan_log = gr.Textbox(
                label="Execution Log", lines=6, interactive=False,
                elem_classes=["log-box"],
            )
            plan_results = gr.Chatbot(
                label="Plan Results", height=500,
                buttons=["copy", "copy_all"], render_markdown=True,
            )

        # ================================================================
        # Tab 4 — Chat
        # ================================================================
        with gr.Tab("💬 Chat"):

            with gr.Row():
                with gr.Column(scale=1):
                    gr.Markdown("### Session Settings")
                    chat_model_dd = gr.Dropdown(
                        choices=_ollama_models,
                        value=_active_model,
                        label="Chat Model",
                        allow_custom_value=True,
                    )
                    refresh_models_btn    = gr.Button("↺ Refresh Models", size="sm")
                    refresh_models_status = gr.Markdown("")
                    temperature_sl = gr.Slider(
                        minimum=0.0, maximum=2.0, value=_chat_temperature, step=0.05,
                        label="Temperature",
                        info="Lower = more deterministic; higher = more creative",
                    )

                    gr.Markdown("### Active Knowledge Bases")
                    kb_checkboxes = gr.CheckboxGroup(
                        choices=_kb_choices(load_registry()),
                        label="Select KBs for this conversation",
                        info="Only indexed KBs appear here",
                    )
                    chat_kb_refresh_btn = gr.Button(
                        "↺ Refresh KB List", size="sm", variant="secondary"
                    )
                    gr.Markdown("### Ollama URL")
                    chat_ollama_url = gr.Textbox(
                        label="", value=_settings["ollama_base"], show_label=False
                    )

                with gr.Column(scale=3):
                    chatbot = gr.Chatbot(
                        label="Legal Assistant",
                        height=540,
                        buttons=["copy", "copy_all"],
                        render_markdown=True,
                    )
                    with gr.Row():
                        msg_input = gr.Textbox(
                            placeholder=(
                                "Ask a question about your documents, request a draft, "
                                "or describe a legal task…"
                            ),
                            show_label=False, scale=5, lines=2,
                        )
                        send_btn = gr.Button("Send",    variant="primary", scale=1)
                        stop_btn = gr.Button("⏹ Stop", variant="stop",    scale=1,
                                             visible=False)
                    clear_btn = gr.Button("Clear Conversation", size="sm")

        # ================================================================
        # Event handlers
        # ================================================================

        # ── Tab 1: Settings ───────────────────────────────────────────────────

        def test_connection(base_url):
            models = _get_ollama_models(base_url)
            if models == [DEFAULT_CHAT_MODEL]:
                return "⚠ Could not reach Ollama — is it running?"
            return (
                f"✓ Connected. {len(models)} model(s) available: "
                f"{', '.join(models[:5])}"
            )

        test_btn.click(test_connection, inputs=[ollama_url], outputs=[conn_status])

        # ── Auto-save settings whenever any field on the Settings tab changes ──
        # Each handler receives the new value of its own field plus the current
        # values of the others so the full settings dict can be written atomically.

        # Each Settings-tab auto-save handler calls load_settings() first so it
        # always merges with the full current state (including summarize_prompt)
        # rather than overwriting keys it doesn't explicitly set.
        def _save_ollama_url(val, embed, token, chat_model):
            save_settings({**load_settings(), "ollama_base":  val,
                           "embed_model": embed, "cl_api_token": token,
                           "chat_model":  chat_model})

        def _save_embed_model(val, url, token, chat_model):
            save_settings({**load_settings(), "embed_model":  val,
                           "ollama_base": url, "cl_api_token": token,
                           "chat_model":  chat_model})

        def _save_cl_token(val, url, embed, chat_model):
            save_settings({**load_settings(), "cl_api_token": val,
                           "ollama_base": url, "embed_model":  embed,
                           "chat_model":  chat_model})

        def _save_chat_model(val, url, embed, token):
            save_settings({**load_settings(), "chat_model":   val,
                           "ollama_base": url, "embed_model":  embed,
                           "cl_api_token": token})

        ollama_url.change(
            _save_ollama_url,
            inputs=[ollama_url, embed_model_box, cl_token, chat_model_dd],
        )
        # Keep the Chat-tab Ollama URL mirror in sync with the Settings-tab value
        ollama_url.change(lambda v: v, inputs=[ollama_url], outputs=[chat_ollama_url])
        embed_model_box.change(
            _save_embed_model,
            inputs=[embed_model_box, ollama_url, cl_token, chat_model_dd],
        )
        cl_token.change(
            _save_cl_token,
            inputs=[cl_token, ollama_url, embed_model_box, chat_model_dd],
        )
        chat_model_dd.change(
            _save_chat_model,
            inputs=[chat_model_dd, ollama_url, embed_model_box, cl_token],
        )

        def _get_lan_ip() -> str:
            """Return the machine's LAN IP address.

            Uses a UDP-connect trick: connecting a datagram socket to an
            external address causes the OS to select the outbound interface
            without actually sending any packets.  This reliably returns the
            real LAN IP even on Linux systems where /etc/hosts maps the
            hostname to 127.0.1.1.
            """
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                    s.connect(("8.8.8.8", 80))   # no packets sent
                    return s.getsockname()[0]
            except Exception:
                pass
            # Fallback: iterate interface addresses and return the first
            # non-loopback IPv4 address found.
            try:
                for info in socket.getaddrinfo(socket.gethostname(), None,
                                               socket.AF_INET):
                    addr = info[4][0]
                    if not addr.startswith("127."):
                        return addr
            except Exception:
                pass
            # Last resort — may return 127.x on some systems but better than crashing.
            return socket.gethostbyname(socket.gethostname())

        def _get_urls():
            local = ""
            if _demo_ref is not None:
                local = getattr(_demo_ref, "local_url", "") or ""
            if not local:
                try:
                    ip   = _get_lan_ip()
                    port = (
                        getattr(_demo_ref, "server_port", None)
                        or getattr(_demo_ref, "port", None)
                        or 7860
                    )
                    local = f"http://{ip}:{port}"
                except Exception:
                    local = "(unavailable)"
            if lan_mode:
                note = "✅ LAN mode active — share the URL above with colleagues."
            else:
                note = "⚠️ LAN mode not active — restart with `uv run app.py --lan` to allow sharing with colleagues on your Local Area Network."
            return local, note

        refresh_url_btn.click(_get_urls, outputs=[local_url_box, share_note])
        # Populate URL once when the page loads — no repeating timer needed.
        demo.load(_get_urls, outputs=[local_url_box, share_note])

        # ── Tab 2: Knowledge Bases ────────────────────────────────────────────

        # Helper used by every KB-mutating operation to refresh all KB UI components.
        # Defined here so it is available to all handlers below.
        def _kb_refresh():
            """Return updated values for all KB-related UI components."""
            reg = load_registry()
            return (
                _registry_to_table(reg),
                gr.Dropdown(choices=list(reg.keys())),
                gr.CheckboxGroup(choices=_kb_choices(reg)),
                gr.Dropdown(choices=["— New KB —"] + list(reg.keys())),
            )

        _KB_OUTPUTS = [kb_table, modify_kb_dd, kb_checkboxes, cl_dest_dd]
        _KB_NOOP    = (gr.update(), gr.update(), gr.update(), gr.update())

        browse_btn.click(
            lambda: (
                (lambda p: gr.Textbox(value=p) if p else gr.Textbox())(_pick_folder())
            ),
            outputs=[kb_folder_input],
        )

        def add_kb(name, folder, file_types):
            name, folder = name.strip(), folder.strip()
            if not name or not folder:
                return ("⚠ Both name and folder are required.", *_KB_NOOP)
            if not Path(folder).exists():
                return (f"⚠ Folder not found: {folder}", *_KB_NOOP)
            if not file_types:
                return ("⚠ Select at least one file type.", *_KB_NOOP)
            register_kb(name, folder)
            set_kb_extensions(name, file_types)
            return (f"✓ KB '{name}' registered (not yet indexed).", *_kb_refresh())

        add_btn.click(
            add_kb,
            inputs=[kb_name_input, kb_folder_input, file_types_chk],
            outputs=[ingest_log, *_KB_OUTPUTS],
        )

        def add_and_ingest(name, folder, embed_model, ollama_base, file_types):
            name, folder = name.strip(), folder.strip()
            if not name or not folder:
                yield ("⚠ Both name and folder are required.", *_KB_NOOP)
                return
            if not Path(folder).exists():
                yield (f"⚠ Folder not found: {folder}", *_KB_NOOP)
                return
            if not file_types:
                yield ("⚠ Select at least one file type.", *_KB_NOOP)
                return
            register_kb(name, folder)
            set_kb_extensions(name, file_types)
            yield (f"Registered '{name}'. Starting ingestion…\n", *_KB_NOOP)

            log_q: queue.Queue[str | None] = queue.Queue()
            threading.Thread(
                target=_ingest_streaming,
                args=(name, folder, embed_model, ollama_base, log_q),
                daemon=True,
            ).start()

            log_lines: list[str] = []
            while True:
                try:
                    msg = log_q.get(timeout=2)
                except queue.Empty:
                    yield ("\n".join(log_lines) + "\n⏳ working…", *_KB_NOOP)
                    continue
                if msg is None:
                    break
                log_lines.append(msg)
                yield ("\n".join(log_lines), *_KB_NOOP)
            # Final yield — refresh KB table/dropdowns now that indexing is done
            yield ("\n".join(log_lines) + "\n\n✅ Done — KB list updated.", *_kb_refresh())

        ingest_btn.click(
            add_and_ingest,
            inputs=[kb_name_input, kb_folder_input, embed_model_box, ollama_url,
                    file_types_chk],
            outputs=[ingest_log, *_KB_OUTPUTS],
        )

        def delete_kb_fn(name):
            if not name:
                return ("⚠ Select a KB first.", *_KB_NOOP)
            import lancedb as ldb
            from config import kb_table_name, LANCEDB_DIR
            try:
                ldb.connect(LANCEDB_DIR).drop_table(kb_table_name(name))
            except Exception:
                pass
            remove_kb(name)
            return (f"✓ KB '{name}' removed.", *_kb_refresh())

        delete_btn.click(
            delete_kb_fn,
            inputs=[modify_kb_dd],
            outputs=[delete_msg, *_KB_OUTPUTS],
        )

        def rename_kb_fn(old_name, new_name):
            old_name = (old_name or "").strip()
            new_name = (new_name or "").strip()
            _noop6 = (gr.update(), gr.update(), gr.update(), gr.update(), gr.update(), gr.update())
            if not old_name:
                return ("⚠ Select a KB first.", *_noop6)
            if not new_name:
                return ("⚠ Enter a new name.", *_noop6)
            if old_name == new_name:
                return ("⚠ New name is the same as the current name.", *_noop6)
            import lancedb as ldb
            from config import kb_table_name, LANCEDB_DIR
            try:
                rename_kb(old_name, new_name)
            except (KeyError, ValueError) as exc:
                return (f"⚠ {exc}", *_noop6)
            # Rename the LanceDB table so existing vectors remain accessible
            try:
                db      = ldb.connect(LANCEDB_DIR)
                old_tbl = kb_table_name(old_name)
                new_tbl = kb_table_name(new_name)
                if old_tbl in db.table_names():
                    db.rename_table(old_tbl, new_tbl)
            except Exception as exc:
                reg = load_registry()
                return (
                    f"✓ Registry renamed, but LanceDB table rename failed: {exc}. "
                    "The KB will need to be re-indexed before use.",
                    gr.Dropdown(choices=list(reg.keys()), value=new_name),
                    gr.Textbox(value=""),
                    *_kb_refresh(),
                )
            reg = load_registry()
            return (
                f"✓ KB renamed '{old_name}' → '{new_name}'.",
                gr.Dropdown(choices=list(reg.keys()), value=new_name),
                gr.Textbox(value=""),
                *_kb_refresh(),
            )

        rename_btn.click(
            rename_kb_fn,
            inputs=[modify_kb_dd, rename_input],
            outputs=[rename_msg, modify_kb_dd, rename_input, *_KB_OUTPUTS],
        )

        def reindex_kb_fn(name, embed_model, ollama_base, force_full):
            if not name:
                yield ("⚠ Select a KB first.", *_KB_NOOP)
                return
            registry = load_registry()
            if name not in registry:
                yield (f"⚠ KB '{name}' not found in registry.", *_KB_NOOP)
                return
            folder = registry[name]["folder"]
            mode   = "full rebuild" if force_full else "incremental"
            yield (f"Starting {mode} re-index of '{name}'…\n", *_KB_NOOP)

            log_q: queue.Queue[str | None] = queue.Queue()
            threading.Thread(
                target=_ingest_streaming,
                args=(name, folder, embed_model, ollama_base, log_q, force_full),
                daemon=True,
            ).start()

            log_lines: list[str] = []
            while True:
                try:
                    msg = log_q.get(timeout=2)
                except queue.Empty:
                    yield ("\n".join(log_lines) + "\n⏳ working…", *_KB_NOOP)
                    continue
                if msg is None:
                    break
                log_lines.append(msg)
                yield ("\n".join(log_lines), *_KB_NOOP)
            # Final yield — refresh KB table now that re-index is complete
            yield ("\n".join(log_lines) + "\n\n✅ Done — KB list updated.", *_kb_refresh())

        reindex_btn.click(
            reindex_kb_fn,
            inputs=[modify_kb_dd, embed_model_box, ollama_url, force_full_chk],
            outputs=[reindex_log, *_KB_OUTPUTS],
        )

        def view_log():
            from config import DATA_DIR as _D
            p = _D / "ingestion.log"
            if not p.exists():
                return gr.Textbox(value="(log file not yet created)", visible=True)
            tail = "\n".join(p.read_text(errors="replace").splitlines()[-100:])
            return gr.Textbox(value=tail, visible=True)

        view_log_btn.click(view_log, outputs=[log_viewer])

        # Manual refresh button on the Chat tab
        chat_kb_refresh_btn.click(_kb_refresh, outputs=_KB_OUTPUTS)

        # Populate KB list once when the page loads
        demo.load(_kb_refresh, outputs=_KB_OUTPUTS)

        # ── Tab 3: CourtListener ──────────────────────────────────────────────

        def cl_generate_params(description, chat_model, ollama_base):
            """
            Call the local LLM to extract structured CourtListener search parameters
            from a plain-English research description.
            Uses whichever chat model is currently selected on the Chat tab.
            """
            description = description.strip()
            if not description:
                return "", "", "", "", True, "⚠ Enter a description first."
            try:
                from langchain_ollama import ChatOllama
                llm = ChatOllama(model=chat_model, base_url=ollama_base, temperature=0)
                prompt = (
                    "You are a legal research assistant helping a lawyer search the "
                    "CourtListener case-law database.\n"
                    "Extract structured search parameters from the description below.\n"
                    "Return ONLY a single valid JSON object — no explanation, no markdown "
                    "code fences, no extra text whatsoever.\n\n"
                    "Required JSON fields:\n"
                    '  "query"        — concise search string for CourtListener\n'
                    '  "court"        — CourtListener court slug (scotus, ca9, nyed, …) '
                    'or "" for all courts\n'
                    '  "filed_after"  — YYYY-MM-DD or "" (date the opinion was issued)\n'
                    '  "filed_before" — YYYY-MM-DD or "" (date the opinion was issued)\n'
                    '  "semantic"     — true for conceptual/semantic search, '
                    'false for exact keyword matching\n\n'
                    f"Description: {description}\n\nJSON:"
                )
                response = llm.invoke(prompt)
                text  = response.content if hasattr(response, "content") else str(response)
                start = text.find("{")
                end   = text.rfind("}")
                if start == -1 or end <= start:
                    return (
                        "", "", "", "", True,
                        "⚠ The model did not return valid JSON. "
                        "Please fill in the search parameters manually.",
                    )
                params   = json.loads(text[start : end + 1])
                query    = str(params.get("query", ""))
                court    = str(params.get("court", ""))
                after    = str(params.get("filed_after", ""))
                before   = str(params.get("filed_before", ""))
                semantic = bool(params.get("semantic", True))
                status = (
                    "✓ Parameters extracted — review and adjust if needed, "
                    "then click **🔍 Search CourtListener**."
                )
                return query, court, after, before, semantic, status
            except Exception as exc:
                return (
                    "", "", "", "", True,
                    f"⚠ Could not reach Ollama ({chat_model} @ {ollama_base}): {exc}",
                )

        # cl_ai_btn uses chat_model_dd (defined in Tab 4) — Gradio allows
        # cross-tab component references within the same Blocks context.
        cl_ai_btn.click(
            cl_generate_params,
            inputs=[cl_natural, chat_model_dd, ollama_url],
            outputs=[cl_query, cl_court, cl_after, cl_before, cl_semantic, cl_ai_status],
        )

        def cl_do_search(query, token, semantic, court, after, before, page_size):
            from agents.courtlistener_agent import (
                search_opinions, format_results_table, make_checkbox_choices,
                CL_SEARCH, CL_CLUSTERS, CL_DOCKETS,
            )
            import urllib.parse

            query = query.strip()
            if not query and not court.strip() and not after.strip() and not before.strip():
                return (
                    [], [],
                    gr.CheckboxGroup(choices=[], value=[]),
                    "⚠ Enter a search query or at least one filter (court, date range).",
                    "",
                )

            # ── Build a human-readable representation of what will be sent ───
            has_query = bool(query)
            if has_query:
                display_params: dict = {
                    "q":         query,
                    "type":      "o",
                    "order_by":  "score desc",
                    "highlight": "on",
                    "page_size": 50,
                }
                if semantic:
                    display_params["semantic"] = "true"
                if court.strip():
                    display_params["court"] = court.strip()
                if after.strip():
                    display_params["filed_after"] = after.strip()
                if before.strip():
                    display_params["filed_before"] = before.strip()
                base_url = CL_SEARCH
                query_sent = base_url + "?" + urllib.parse.urlencode(
                    display_params, quote_via=urllib.parse.quote
                )
            else:
                display_params = {"page_size": 50}
                if after.strip():
                    display_params["date_filed__gte"] = after.strip()
                if before.strip():
                    display_params["date_filed__lte"] = before.strip()
                base_url = CL_CLUSTERS
                query_sent = base_url + "?" + urllib.parse.urlencode(
                    display_params, quote_via=urllib.parse.quote
                )
                if court.strip():
                    query_sent += (
                        f"\n(Court '{court.strip()}' applied client-side via "
                        f"{CL_DOCKETS}?court={urllib.parse.quote(court.strip())})"
                    )

            try:
                data    = search_opinions(
                    query, token, bool(semantic),
                    court, after, before, int(page_size),
                )
                results = data.get("results", [])
                raw_count = data.get("count", len(results))
                if isinstance(raw_count, int):
                    total = raw_count
                elif isinstance(raw_count, str) and raw_count.startswith("http"):
                    try:
                        import httpx as _httpx
                        _s = load_settings()
                        _h = {}
                        if _s.get("cl_api_token", "").strip():
                            _h["Authorization"] = f"Token {_s['cl_api_token'].strip()}"
                        _cr = _httpx.get(raw_count, headers=_h, timeout=10)
                        total = int(_cr.json().get("count", len(results)))
                    except Exception:
                        total = len(results)
                else:
                    total = int(raw_count or len(results))
                table   = format_results_table(results)
                choices = make_checkbox_choices(results)
                mode    = "semantic" if semantic else "keyword"
                status  = (
                    f"✓ **{total:,}** opinion(s) matched ({mode} search) — "
                    f"showing top **{len(results)}**."
                )
                return (results, table,
                        gr.CheckboxGroup(choices=choices, value=[]),
                        status, query_sent)
            except Exception as exc:
                return (
                    [],
                    [["", f"Search error: {exc}", "", "", "", ""]],
                    gr.CheckboxGroup(choices=[], value=[]),
                    f"✗ {exc}",
                    query_sent,
                )

        cl_search_btn.click(
            cl_do_search,
            inputs=[cl_query, cl_token, cl_semantic, cl_court,
                    cl_after, cl_before, cl_page_size],
            outputs=[_cl_results_state, cl_results_table, cl_checkboxes,
                     cl_search_status, cl_query_sent],
        )

        def cl_select_all_fn(results):
            from agents.courtlistener_agent import make_checkbox_choices
            c = make_checkbox_choices(results)
            return gr.CheckboxGroup(choices=c, value=c)

        def cl_clear_sel_fn(results):
            from agents.courtlistener_agent import make_checkbox_choices
            c = make_checkbox_choices(results)
            return gr.CheckboxGroup(choices=c, value=[])

        cl_select_all_btn.click(
            cl_select_all_fn, inputs=[_cl_results_state], outputs=[cl_checkboxes]
        )
        cl_clear_sel_btn.click(
            cl_clear_sel_fn, inputs=[_cl_results_state], outputs=[cl_checkboxes]
        )

        def cl_download_and_ingest(
            selected, results, dest_kb, new_kb_name,
            token, embed_model, ollama_base,
        ):
            from agents.courtlistener_agent import download_opinions
            from config import DATA_DIR as _DD

            if not selected:
                yield "⚠ Select at least one opinion to download."
                return

            registry = load_registry()
            is_existing_kb = dest_kb and dest_kb != "— New KB —" and dest_kb in registry
            if is_existing_kb:
                kb_name    = dest_kb
                kb_folder  = registry[dest_kb]["folder"]   # full KB root (for re-index)
                dest_path  = Path(kb_folder) / "courtlistener"  # download sub-folder
            else:
                kb_name = new_kb_name.strip()
                if not kb_name:
                    yield "⚠ Enter a name for the new Knowledge Base."
                    return
                kb_folder  = str(_DD / "courtlistener_downloads" / kb_name)
                dest_path  = Path(kb_folder)

            log_q: queue.Queue[str | None] = queue.Queue()

            def _thread():
                def cb(m: str): log_q.put(m)
                try:
                    cb(
                        f"── Phase 1: Downloading {len(selected)} opinion(s) "
                        f"→ {dest_path} …"
                    )
                    files = download_opinions(results, selected, dest_path, token, cb)
                    if not files:
                        cb(
                            "✗ No files downloaded — check URLs, token, "
                            "or network connection."
                        )
                        log_q.put(None)
                        return
                    if is_existing_kb:
                        cb(
                            f"\n── Phase 2: Adding {len(files)} file(s) to existing "
                            f"KB '{kb_name}' and re-indexing from {kb_folder} …"
                        )
                        # Re-index the FULL KB folder so existing docs stay intact
                        # and only the new files are added (incremental indexing).
                        _ingest_streaming(
                            kb_name, kb_folder, embed_model, ollama_base, log_q
                        )
                    else:
                        cb(f"\n── Phase 2: Registering new KB '{kb_name}'…")
                        register_kb(kb_name, kb_folder)
                        cb(
                            f"── Phase 3: Ingesting {len(files)} file(s) "
                            f"into KB '{kb_name}'…"
                        )
                        _ingest_streaming(
                            kb_name, kb_folder, embed_model, ollama_base, log_q
                        )
                except Exception as exc:
                    log_q.put(f"✗ Error: {exc}")
                    log_q.put(None)

            threading.Thread(target=_thread, daemon=True).start()

            yield (f"Starting download of {len(selected)} opinion(s)…\n", *_KB_NOOP)
            log_lines: list[str] = []
            while True:
                try:
                    msg = log_q.get(timeout=2)
                except queue.Empty:
                    yield ("\n".join(log_lines) + "\n⏳ working…", *_KB_NOOP)
                    continue
                if msg is None:
                    break
                log_lines.append(msg)
                yield ("\n".join(log_lines), *_KB_NOOP)
            # Final yield — refresh KB table now that download + ingest is complete
            yield ("\n".join(log_lines) + "\n\n✅ Done — KB list updated.", *_kb_refresh())

        cl_download_btn.click(
            cl_download_and_ingest,
            inputs=[
                cl_checkboxes, _cl_results_state,
                cl_dest_dd, cl_new_kb_name,
                cl_token, embed_model_box, ollama_url,
            ],
            outputs=[cl_log, *_KB_OUTPUTS],
        )

        # ── Tab 4: Chat ───────────────────────────────────────────────────────

        def refresh_models(ollama_base, current_model):
            """
            Re-query Ollama for installed models, update the dropdown choices,
            and fix the selected value if the previously-chosen model is gone.
            Uses the Settings-tab Ollama URL as the authoritative source.
            """
            models    = _get_ollama_models(ollama_base)
            new_value = _validated_model(current_model, models)
            if not models:
                status = "⚠ Could not reach Ollama — is it running?"
            elif new_value != current_model:
                status = (
                    f"✓ {len(models)} model(s) found.  "
                    f"'{current_model}' no longer exists — switched to '{new_value}'."
                )
            else:
                status = f"✓ {len(models)} model(s) available."
            # Persist the (possibly corrected) model choice
            save_settings({**load_settings(), "chat_model": new_value})
            return gr.Dropdown(choices=models, value=new_value), status

        refresh_models_btn.click(
            refresh_models,
            inputs=[ollama_url, chat_model_dd],
            outputs=[chat_model_dd, refresh_models_status],
        )

        _btn_running = (gr.update(visible=False), gr.update(visible=True))
        _btn_idle    = (gr.update(visible=True),  gr.update(visible=False))

        def chat(user_msg, history, kb_names, chat_model, temperature, ollama_base,
                 graph_focus):
            if not user_msg.strip():
                yield history, "", *_btn_idle
                return
            history = history or []
            # The newest "Send to Chat" research context, if any
            context = next(
                (_message_text(m.get("content")) for m in reversed(history)
                 if m.get("role") == "system"),
                "",
            )
            history.append({"role": "user",     "content": user_msg})
            history.append({"role": "assistant", "content": "_⏳ Thinking…_"})
            yield history, "", *_btn_running
            response = ""
            try:
                for chunk in run_agent(
                    user_msg, chat_model, temperature,
                    kb_names or [], DEFAULT_EMBED_MODEL, ollama_base,
                    context=context,
                    allowed_provisions=_allowed_provisions(context, graph_focus),
                ):
                    response += chunk
                    history[-1]["content"] = response
                    yield history, "", *_btn_running
            except Exception as exc:
                history[-1]["content"] = f"⚠ Error: {exc}"
            yield history, "", *_btn_idle

        _chat_inputs  = [msg_input, chatbot, kb_checkboxes,
                         chat_model_dd, temperature_sl, chat_ollama_url,
                         _graph_focus]
        _chat_outputs = [chatbot, msg_input, send_btn, stop_btn]

        chat_run = send_btn.click(chat, inputs=_chat_inputs, outputs=_chat_outputs)
        submit_run = msg_input.submit(chat, inputs=_chat_inputs, outputs=_chat_outputs)
        stop_btn.click(fn=None, cancels=[chat_run, submit_run])
        clear_btn.click(lambda: ([], ""), outputs=[chatbot, msg_input])

        # ── Legal Sources ─────────────────────────────────────────────────────

        def usc_download_fn(titles_text):
            try:
                titles = _parse_numbers(titles_text)
            except ValueError as exc:
                yield f"⚠ {exc}"
                return
            if not titles:
                yield "⚠ Enter at least one title number."
                return

            def job(log):
                from graph.usc_ingestion import download_usc_title
                for title in titles:
                    try:
                        download_usc_title(title, KUZU_DIR, log)
                    except Exception as exc:
                        log(f"✗ Title {title} failed: {exc}")

            yield from _stream_job(job)

        def cfr_download_fn(title_text, parts_text):
            try:
                titles = _parse_numbers(title_text)
                parts = _parse_numbers(parts_text)
            except ValueError as exc:
                yield f"⚠ {exc}"
                return
            if len(titles) != 1:
                yield "⚠ Enter exactly one title number."
                return

            def job(log):
                from graph.cfr_ingestion import download_cfr_parts
                download_cfr_parts(titles[0], parts or None, KUZU_DIR, log)

            yield from _stream_job(job)

        def cfr_phmsa_fn():
            from graph.cfr_ingestion import PHMSA_PARTS
            title, parts = next(iter(PHMSA_PARTS.items()))
            return str(title), ", ".join(str(p) for p in parts)

        def graph_refresh_fn():
            return (
                _graph_status_rows(),
                gr.Dropdown(choices=list(load_registry().keys())),
            )

        _graph_outputs = [graph_status_table, link_doc_dd]

        usc_download_btn.click(
            usc_download_fn, inputs=[usc_title_input], outputs=[usc_log],
        ).then(graph_refresh_fn, outputs=_graph_outputs).then(
            fn=None, js=_REDRAW_TABLES_JS,
        )
        cfr_phmsa_btn.click(cfr_phmsa_fn, outputs=[cfr_title_input, cfr_parts_input])
        cfr_download_btn.click(
            cfr_download_fn, inputs=[cfr_title_input, cfr_parts_input],
            outputs=[cfr_log],
        ).then(graph_refresh_fn, outputs=_graph_outputs).then(
            fn=None, js=_REDRAW_TABLES_JS,
        )
        for trigger in (graph_refresh_btn.click, legal_tab.select, demo.load):
            trigger(graph_refresh_fn, outputs=_graph_outputs).then(
                fn=None, js=_REDRAW_TABLES_JS,
            )

        def graph_select_fn(evt: gr.SelectData):
            row = evt.row_value or []
            key = str(row[0]) if row else ""
            if key not in load_graph_registry():
                return "", "Click a row to select a source."
            return key, f"Selected: **{key}**"

        graph_status_table.select(
            graph_select_fn, outputs=[_graph_selected, graph_selected_msg],
        )

        def graph_delete_fn(key):
            if not key:
                return "", "⚠ Click a row to select a source first.", _graph_status_rows()
            try:
                from graph.store import delete_source
                count = delete_source(key, KUZU_DIR)
                message = f"✓ Deleted **{key}** ({count:,} provision(s))."
            except Exception as exc:
                message = f"⚠ Could not delete {key}: {exc}"
            return "", message, _graph_status_rows()

        graph_delete_btn.click(
            graph_delete_fn, inputs=[_graph_selected],
            outputs=[_graph_selected, graph_selected_msg, graph_status_table],
        ).then(fn=None, js=_REDRAW_TABLES_JS)

        def link_citations_fn(kb_name):
            registry = load_registry()
            if not kb_name or kb_name not in registry:
                yield "⚠ Select a knowledge base."
                return
            if not load_graph_registry():
                yield "⚠ The graph is empty — download a USC title or CFR part first."
                return
            folder = Path(registry[kb_name]["folder"])
            if not folder.is_dir():
                yield f"⚠ Folder not found: {folder}"
                return

            def job(log):
                from rag.ingestion import SUPPORTED_EXTENSIONS
                from graph.doc_citations import extract_and_link_citations
                allowed = set(registry[kb_name].get("extensions") or SUPPORTED_EXTENSIONS)
                files = sorted(
                    f for f in folder.rglob("*")
                    if f.is_file() and f.suffix.lower() in allowed & SUPPORTED_EXTENSIONS
                )
                log(f"Scanning {len(files)} document(s) in '{kb_name}'…")
                total = 0
                for i, path in enumerate(files, 1):
                    rel = path.relative_to(folder)
                    log(f"[{i}/{len(files)}] {rel}")
                    try:
                        total += extract_and_link_citations(
                            path, f"{kb_name}/{rel}", KUZU_DIR, log,
                        )
                    except Exception as exc:
                        log(f"    ✗ {exc}")
                log(f"✓ {total:,} citation link(s) created.")

            yield from _stream_job(job)

        link_doc_btn.click(link_citations_fn, inputs=[link_doc_dd], outputs=[link_log])

        # ── Research Planner ──────────────────────────────────────────────────

        def generate_plan_fn(prompt, model, depth, ollama_base):
            prompt = (prompt or "").strip()
            if not prompt:
                yield gr.update(), gr.update(), "⚠ Describe your research task first.", gr.update()
                return
            yield gr.update(), gr.update(), "⏳ Generating plan…", gr.update()
            try:
                mind_map = generate_mind_map(prompt, model, ollama_base, int(depth))
            except PlanError as exc:
                yield gr.update(), gr.update(), f"⚠ {exc}", gr.update()
                return
            tasks = [{**t, "include": True} for t in mind_map_to_task_list(mind_map)]
            plan = {
                "prompt": prompt, "root": mind_map["root"],
                "mind_map": mind_map, "tasks": tasks,
            }
            name = save_plan(plan)
            if mind_map.get("fallback"):
                status = ("⚠ The model's reply was not a usable plan, so a single "
                          "“General Research” task was created. Edit it or try "
                          "another model.")
            else:
                status = f"✓ **{mind_map['root']}** — {len(tasks)} task(s)."
            yield (
                _plan_frame(tasks), plan, status,
                gr.Dropdown(choices=list_plans(), value=name),
            )

        generate_plan_btn.click(
            generate_plan_fn,
            inputs=[plan_prompt, plan_model_dd, traversal_depth_sl, ollama_url],
            outputs=[plan_tree, _plan_state, plan_status, plan_history_dd],
        ).then(fn=None, js=_REDRAW_TABLES_JS)

        def load_plan_fn(name):
            if not name:
                return gr.update(), gr.update(), gr.update(), gr.update()
            try:
                plan = load_plan(name)
                frame = _plan_frame(plan["tasks"])
            except Exception as exc:
                return gr.update(), gr.update(), gr.update(), f"⚠ Could not load plan: {exc}"
            return (
                frame, plan, plan.get("prompt", ""),
                f"✓ Loaded: **{plan.get('root', name)}**",
            )

        plan_history_dd.input(
            load_plan_fn, inputs=[plan_history_dd],
            outputs=[plan_tree, _plan_state, plan_prompt, plan_status],
        ).then(fn=None, js=_REDRAW_TABLES_JS)

        def planner_refresh_fn(base_url, current):
            models = _get_ollama_models(base_url)
            return (
                gr.Dropdown(choices=models, value=_validated_model(current, models)),
                gr.Dropdown(choices=list_plans()),
            )

        planner_tab.select(
            planner_refresh_fn, inputs=[ollama_url, plan_model_dd],
            outputs=[plan_model_dd, plan_history_dd],
        )

        def run_plan_fn(frame, plan, model, default_depth, temperature,
                        kb_names, embed_model, ollama_base):
            rows = _plan_rows(frame, default_depth)
            tasks = [t for t in rows if t["include"]]
            if not tasks:
                yield "⚠ No tasks are marked Include.", [], gr.update(), gr.update()
                return

            # Keep a record of the plan as the attorney approved it
            plan = dict(plan or {})
            root = plan.get("root") or tasks[0]["label"]
            def approved(items):
                keys = ("id", "label", "depth", "include")
                return [tuple(t.get(k) for k in keys) for t in items]

            if approved(plan.get("tasks", [])) != approved(rows):
                parents = {t["id"]: t.get("parent_id") for t in plan.get("tasks", [])}
                plan.update(root=root, tasks=[
                    {**t, "parent_id": parents.get(t["id"])} for t in rows
                ])
                save_plan(plan)
            labels = {t["id"]: t["label"] for t in rows}
            parents = {t["id"]: t.get("parent_id") for t in plan.get("tasks", [])}
            history_update = gr.Dropdown(choices=list_plans())

            log_lines = [f"Executing {len(tasks)} task(s) with {model}…"]
            history: list[dict] = []
            yield "\n".join(log_lines), history, plan, history_update

            for number, task in enumerate(tasks, 1):
                log_lines.append(
                    f"[{number}/{len(tasks)}] {task['id']}: {task['label']} "
                    f"(depth {task['depth']})"
                )
                history.append({
                    "role": "user",
                    "content": f"**{task['id']}** — {task['label']}",
                })
                history.append({"role": "assistant", "content": "_⏳ Researching…_"})
                yield "\n".join(log_lines), history, plan, gr.update()

                parent = labels.get(parents.get(task["id"]))
                query = (
                    f"{task['label']}\n\n"
                    "This is one step of a research plan approved by the attorney.\n"
                    f"Overall objective: {root}\n"
                    + (f"Parent topic: {parent}\n" if parent else "")
                    + "Research only this step; do not take up other topics."
                )
                response = ""
                try:
                    for chunk in run_agent(
                        query, model, temperature, kb_names or [], embed_model,
                        ollama_base, graph_hops=task["depth"],
                    ):
                        response += chunk
                        history[-1]["content"] = response
                        yield "\n".join(log_lines), history, plan, gr.update()
                    log_lines.append("    ✓ done")
                except Exception as exc:
                    history[-1]["content"] = f"{response}\n\n⚠ Error: {exc}"
                    log_lines.append(f"    ✗ {exc}")
                yield "\n".join(log_lines), history, plan, gr.update()

            log_lines.append("✅ Plan complete.")
            yield "\n".join(log_lines), history, plan, gr.update()

        plan_run = run_plan_btn.click(
            run_plan_fn,
            inputs=[plan_tree, _plan_state, plan_model_dd, traversal_depth_sl,
                    temperature_sl, kb_checkboxes, embed_model_box, ollama_url],
            outputs=[plan_log, plan_results, _plan_state, plan_history_dd],
        )
        stop_plan_btn.click(fn=None, cancels=[plan_run])

        def add_to_chat_fn(results, plan, frame, depth, chat_history):
            chat_history = list(chat_history or [])
            root = (plan or {}).get("root", "")
            blocks = []
            for m in results or []:
                text = _message_text(m.get("content"))
                blocks.append(f"### {text}" if m.get("role") == "user" else text)
            if not blocks:  # not yet executed: send the plan itself
                blocks = [
                    f"- {t['id']}: {t['label']}"
                    for t in _plan_rows(frame, depth) if t["include"]
                ]
            if not blocks:
                return chat_history, "⚠ There is no plan to send."
            context = "📋 Research plan context"
            if root:
                context += f"\nObjective: {root}"
            context += "\n\n" + "\n\n".join(blocks)
            note = ""
            if len(context) > _MAX_CHAT_CONTEXT:
                context = context[:_MAX_CHAT_CONTEXT] + "\n\n[…truncated]"
                note = f" (truncated to {_MAX_CHAT_CONTEXT:,} characters)"
            chat_history.append({"role": "system", "content": context})
            # The chat window does not display system messages, so say it is there
            chat_history.append({
                "role": "assistant",
                "content": (
                    f"_📋 Research plan context attached"
                    f"{' — ' + root.rstrip('.') if root else ''}. It will inform your next "
                    "questions until you clear the conversation._"
                ),
            })
            return chat_history, f"✓ Sent to the 💬 Chat tab{note}."

        add_to_chat_btn.click(
            add_to_chat_fn,
            inputs=[plan_results, _plan_state, plan_tree, traversal_depth_sl, chatbot],
            outputs=[chatbot, plan_status],
        )

        # ── Graph Explorer ────────────────────────────────────────────────────

        def gx_sources_fn(ticked, known):
            """Refresh the source list, ticking newly loaded sources."""
            sources = available_sources(KUZU_DIR)
            value = [s for s in sources if s in (ticked or []) or s not in (known or [])]
            return gr.CheckboxGroup(choices=sources, value=value), sources

        def gx_search_fn(query, chosen):
            from graph.query import search_provisions
            chosen = chosen or []
            found = search_provisions(query, KUZU_DIR, limit=25)
            choices = {i: short_label(i) for i in chosen}
            for item in found:
                choices[item["id"]] = long_label(item["id"], item["title"])
            if found:
                message = f"{len(found)} match(es). Pick starting provisions from the list."
            elif (query or "").strip():
                message = "⚠ Nothing found. Load sources on the ⚖ Legal Sources tab."
            else:
                message = "⚠ Enter a citation or keywords to search for."
            return (
                gr.Dropdown(choices=[(t, i) for i, t in choices.items()], value=chosen),
                message,
            )

        def gx_view(graph, excluded, sources):
            """Diagram and size summary for the current selection."""
            selected = [n for n in graph["nodes"] if n["id"] not in set(excluded)]
            diagram = render_svg(graph, {n["id"] for n in selected}, sources)
            if not graph["nodes"]:
                return diagram, ""
            if not selected:
                return diagram, "⚠ No provisions are selected."
            text, left_out, shortened = selection_text(selected, KUZU_DIR, _MAX_GRAPH_TEXT)
            summary = (
                f"**{len(selected)}** provision(s) selected · "
                f"**{len(text):,}** of {_MAX_GRAPH_TEXT:,} characters used."
            )
            titles = {n["id"]: short_label(n["id"], n["title"]) for n in selected}
            if shortened:
                summary += "\n\n⚠ Shortened to fit: " + ", ".join(titles[i] for i in shortened)
            if left_out:
                named = ", ".join(titles[i] for i in left_out[:8])
                if len(left_out) > 8:
                    named += f" and {len(left_out) - 8} more"
                summary += (
                    f"\n\n⚠ The text of {len(left_out)} provision(s) will **not** fit: "
                    f"{named}. Untick others to make room."
                )
            return diagram, summary

        def gx_build_fn(start, sources, depth, excluded, known):
            graph = neighbourhood(start or [], sources or [], int(depth), KUZU_DIR)
            ids = [n["id"] for n in graph["nodes"]]
            # Picking a provision as a start brings it back into the selection
            excluded = [i for i in excluded or [] if i not in set(start or [])]
            choices = [
                (long_label(n["id"], n["title"]), n["id"]) for n in graph["nodes"]
            ]
            status = ""
            if graph["omitted"]:
                status = (
                    f"⚠ Showing the nearest {len(ids)} provisions; at least "
                    f"{graph['omitted']} more are not shown. Reduce the links or sources."
                )
            diagram, size = gx_view(graph, excluded, known)
            return (
                graph, excluded,
                gr.CheckboxGroup(
                    choices=choices, value=[i for i in ids if i not in set(excluded)],
                ),
                diagram, size, status, "",
            )

        def gx_tick_fn(ticked, graph, excluded, known):
            shown = {n["id"] for n in graph["nodes"]}
            excluded = sorted((set(excluded or []) - shown) | (shown - set(ticked or [])))
            return (excluded, *gx_view(graph, excluded, known), "")

        def gx_set_all_fn(select, graph, excluded, known):
            ids = [n["id"] for n in graph["nodes"]]
            ticked = ids if select else []
            return (gr.CheckboxGroup(value=ticked),
                    *gx_tick_fn(ticked, graph, excluded, known))

        def gx_send_fn(graph, excluded, strict, focus, chat_history):
            chat_history = list(chat_history or [])
            selected = [n for n in graph["nodes"] if n["id"] not in set(excluded or [])]
            if not selected:
                return chat_history, focus, "⚠ Select at least one provision first."
            text, left_out, _ = selection_text(selected, KUZU_DIR, _MAX_GRAPH_TEXT)
            selection_id = uuid.uuid4().hex[:8]
            header = f"⚖ Legal graph selection #{selection_id}"
            if strict:
                header += (
                    " (restricted)\nThe attorney has limited legal research to the "
                    "provisions listed here. Do not rely on other statutes or "
                    "regulations; say so if these do not answer the question."
                )
            context = f"{header}\n\n{text}"
            if left_out:
                listing = "\n".join(
                    f"- {n['title']}  [{n['id']}]" for n in selected if n["id"] in left_out
                )
                context += (
                    "\n\nAlso selected, but too long to include here (use "
                    f"search_legal_graph to read them):\n{listing}"
                )
            names = ", ".join(short_label(n["id"], n["title"]) for n in selected[:8])
            if len(selected) > 8:
                names += f" and {len(selected) - 8} more"
            chat_history.append({"role": "system", "content": context})
            chat_history.append({
                "role": "assistant",
                "content": (
                    f"_⚖ Legal graph selection attached: {names}."
                    + (" Legal graph searches are limited to this selection." if strict else "")
                    + " It applies until you send another selection or research plan, "
                    "or clear the conversation._"
                ),
            })
            focus = {**(focus or {}), selection_id: [n["id"] for n in selected]}
            return chat_history, focus, "✓ Sent to the 💬 Chat tab."

        _gx_source_io = dict(
            inputs=[gx_sources, _gx_known_sources],
            outputs=[gx_sources, _gx_known_sources],
        )
        demo.load(gx_sources_fn, **_gx_source_io)
        for trigger in (gx_search_btn.click, gx_query.submit):
            trigger(gx_search_fn, inputs=[gx_query, gx_start], outputs=[gx_start, gx_status])

        _gx_build_inputs = [gx_start, gx_sources, gx_depth, _gx_excluded, _gx_known_sources]
        _gx_build_outputs = [_gx_graph, _gx_excluded, gx_nodes, gx_diagram, gx_size,
                             gx_status, gx_send_status]
        for trigger in (gx_start.input, gx_sources.input, gx_depth.release):
            trigger(gx_build_fn, inputs=_gx_build_inputs, outputs=_gx_build_outputs)
        # Reopening the tab picks up sources added or deleted since last time
        explorer_tab.select(gx_sources_fn, **_gx_source_io).then(
            gx_build_fn, inputs=_gx_build_inputs, outputs=_gx_build_outputs,
        )

        _gx_tick_outputs = [_gx_excluded, gx_diagram, gx_size, gx_send_status]
        gx_nodes.input(
            gx_tick_fn, inputs=[gx_nodes, _gx_graph, _gx_excluded, _gx_known_sources],
            outputs=_gx_tick_outputs,
        )
        for button, select in ((gx_all_btn, True), (gx_none_btn, False)):
            button.click(
                functools.partial(gx_set_all_fn, select),
                inputs=[_gx_graph, _gx_excluded, _gx_known_sources],
                outputs=[gx_nodes, *_gx_tick_outputs],
            )
        gx_send_btn.click(
            gx_send_fn,
            inputs=[_gx_graph, _gx_excluded, gx_strict, _graph_focus, chatbot],
            outputs=[chatbot, _graph_focus, gx_send_status],
        )

        # ================================================================
        # Tab 5 — Summarizer
        # ================================================================
        with gr.Tab("📝 Summarizer"):

            gr.Markdown(
                "## 📝 Document Summarizer\n"
                "Select any document on your filesystem, review or adjust the "
                "summarization prompt, then click **Summarize**. "
                "The result is rendered as Markdown and can be copied to the clipboard."
            )

            with gr.Row():
                # ── Left column: controls ────────────────────────────────
                with gr.Column(scale=1):
                    gr.Markdown("### 📄 Document")
                    with gr.Row():
                        sum_file_input = gr.Textbox(
                            label="File Path",
                            placeholder="/Users/you/Documents/complaint.pdf",
                            scale=4,
                        )
                        sum_browse_btn = gr.Button("📄 Browse…", scale=1, min_width=110)

                    sum_file_info = gr.Markdown("")   # shows word count / warnings

                    gr.Markdown("### 🤖 Model")
                    sum_model_dd = gr.Dropdown(
                        choices=_ollama_models,
                        value=_active_sum_model,
                        label="Ollama Model",
                        allow_custom_value=True,
                        info="Uses the Ollama URL from the ⚙ Settings tab.",
                    )
                    sum_temperature_sl = gr.Slider(
                        minimum=0.0, maximum=2.0, value=_sum_temperature, step=0.05,
                        label="Temperature",
                        info="Lower = more deterministic; higher = more creative. "
                             "Saved separately from the Chat tab temperature.",
                    )

                    gr.Markdown("### 📋 Summarization Prompt")
                    gr.Markdown(
                        "This prompt is sent to the model along with the document "
                        "text. Edit it to change the style or focus of the summary. "
                        "Changes are **saved automatically** for future sessions."
                    )
                    sum_prompt = gr.Textbox(
                        label="Prompt",
                        value=_settings["summarize_prompt"],
                        lines=16,
                        max_lines=40,
                    )
                    sum_reset_btn = gr.Button(
                        "↺ Reset to Default Prompt", size="sm", variant="secondary"
                    )

                    with gr.Row():
                        sum_btn      = gr.Button("📝 Summarize", variant="primary",  scale=3)
                        sum_stop_btn = gr.Button("⏹ Stop",       variant="stop",     scale=1,
                                                 visible=False)
                        sum_clear    = gr.Button("🗑 Clear",     variant="secondary", scale=1)

                # ── Right column: output ─────────────────────────────────
                with gr.Column(scale=2):
                    sum_chatbot = gr.Chatbot(
                        label="Summary",
                        height=680,
                        buttons=["copy", "copy_all"],
                        render_markdown=True,
                        show_label=True,
                    )

        # ================================================================
        # Summarizer event handlers
        # ================================================================

        sum_browse_btn.click(
            lambda: (
                (lambda p: gr.Textbox(value=p) if p else gr.Textbox())(_pick_file())
            ),
            outputs=[sum_file_input],
        )

        def _sum_save_prompt(prompt_text):
            """Auto-save the summarization prompt whenever the user edits it."""
            save_settings({**load_settings(), "summarize_prompt": prompt_text})

        sum_prompt.change(_sum_save_prompt, inputs=[sum_prompt])

        def _sum_reset_prompt():
            save_settings({**load_settings(), "summarize_prompt": DEFAULT_SUMMARIZE_PROMPT})
            return gr.Textbox(value=DEFAULT_SUMMARIZE_PROMPT)

        sum_reset_btn.click(_sum_reset_prompt, outputs=[sum_prompt])

        def _sum_save_model(model_name):
            save_settings({**load_settings(), "sum_model": model_name})

        sum_model_dd.change(_sum_save_model, inputs=[sum_model_dd])

        def _save_chat_temperature(val):
            save_settings({**load_settings(), "chat_temperature": val})

        temperature_sl.change(_save_chat_temperature, inputs=[temperature_sl])

        def _save_sum_temperature(val):
            save_settings({**load_settings(), "sum_temperature": val})

        sum_temperature_sl.change(_save_sum_temperature, inputs=[sum_temperature_sl])

        def summarize(file_path_str, prompt, model, temperature, ollama_base, history):
            """
            Extract text from the selected file and stream a summary from the LLM.
            Yields updated history on every token so the output appears live.
            """
            from langchain_ollama import ChatOllama

            _sbn_run  = (gr.update(visible=False), gr.update(visible=True))
            _sbn_idle = (gr.update(visible=True),  gr.update(visible=False))

            file_path_str = (file_path_str or "").strip()
            if not file_path_str:
                yield history or [], "⚠ Select a file first.", *_sbn_idle
                return

            file_path = Path(file_path_str)
            if not file_path.exists():
                yield history or [], f"⚠ File not found: {file_path_str}", *_sbn_idle
                return

            history = list(history or [])

            # ── Extract text ──────────────────────────────────────────────
            yield (
                history + [
                    {"role": "user",      "content": f"📄 Summarize: `{file_path.name}`"},
                    {"role": "assistant", "content": "_⏳ Extracting text…_"},
                ],
                "",
                *_sbn_run,
            )

            text, info = _extract_file_text(file_path)
            if not text:
                history.append({"role": "user",      "content": f"📄 Summarize: `{file_path.name}`"})
                history.append({"role": "assistant",  "content": info or "⚠ No text extracted."})
                yield history, info, *_sbn_idle
                return

            word_count = len(text.split())
            char_count = len(text)
            file_info  = f"✓ `{file_path.name}` — {word_count:,} words  ({char_count:,} chars)"
            if info:
                file_info += f"\n\n{info}"

            history.append({"role": "user", "content": f"📄 Summarize: `{file_path.name}`"})
            history.append({"role": "assistant", "content": "_⏳ Sending to model…_"})
            yield history, file_info, *_sbn_run

            # ── Stream summary from LLM ───────────────────────────────────
            import datetime
            now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            metadata_block = (
                f"[Session metadata — use these exact values if asked:\n"
                f"  Model       : {model}\n"
                f"  Temperature : {temperature}\n"
                f"  Generated   : {now_str}]\n"
            )
            full_prompt = f"{metadata_block}\n{prompt.strip()}\n\n---\n\n{text}"

            try:
                llm = ChatOllama(model=model, base_url=ollama_base, temperature=temperature)
                response = ""
                for chunk in llm.stream(full_prompt):
                    token = chunk.content if hasattr(chunk, "content") else str(chunk)
                    response += token
                    history[-1]["content"] = response
                    yield history, file_info, *_sbn_run
            except Exception as exc:
                history[-1]["content"] = f"⚠ Error communicating with Ollama: {exc}"
            yield history, file_info, *_sbn_idle

        _sum_inputs  = [sum_file_input, sum_prompt, sum_model_dd,
                        sum_temperature_sl, ollama_url, sum_chatbot]
        _sum_outputs = [sum_chatbot, sum_file_info, sum_btn, sum_stop_btn]

        sum_run = sum_btn.click(summarize, inputs=_sum_inputs, outputs=_sum_outputs)
        sum_stop_btn.click(fn=None, cancels=[sum_run])

        sum_clear.click(
            lambda: ([], ""),
            outputs=[sum_chatbot, sum_file_info],
        )

        # ================================================================
        # Tab 6 — Automatic Updates
        # ================================================================
        with gr.Tab("⏰ Automatic Updates"):

            gr.Markdown(
                "## ⏰ Automatic Updates\n"
                "Schedule recurring **CourtListener searches** (to pull new opinions "
                "into a knowledge base) or **KB re-indexing** jobs "
                "(to pick up files added or changed outside the app).  "
                "Jobs run in the background while the app is open; "
                "the scheduler checks every minute."
            )

            with gr.Row():
                # ── Left: job list + controls ────────────────────────────
                with gr.Column(scale=3):
                    gr.Markdown("### 📋 Scheduled Jobs")
                    sched_table = gr.Dataframe(
                        headers=["ID", "Name", "Type", "KB", "Schedule",
                                 "Last Run", "Next Run", "Status", "Enabled"],
                        value=[],
                        interactive=False,
                        wrap=True,
                        label="",
                    )
                    sched_refresh_btn = gr.Button("↺ Refresh", size="sm",
                                                  variant="secondary")

                    gr.Markdown("### ▶ Job Actions")
                    with gr.Row():
                        sched_job_dd = gr.Dropdown(
                            choices=[],
                            label="Select job",
                            allow_custom_value=False,
                            scale=3,
                        )
                    with gr.Row():
                        sched_run_btn      = gr.Button("▶ Run Now",
                                                       variant="primary",   scale=1)
                        sched_enable_btn   = gr.Button("✓ Enable",
                                                       variant="secondary", scale=1)
                        sched_disable_btn  = gr.Button("✗ Disable",
                                                       variant="secondary", scale=1)
                        sched_delete_btn   = gr.Button("🗑 Delete",
                                                       variant="stop",      scale=1)
                    sched_action_status = gr.Markdown("")

                    gr.Markdown("### 📄 Job Log  (last 60 lines)")
                    sched_log_box = gr.Textbox(
                        label="",
                        lines=12,
                        interactive=False,
                        elem_classes=["log-box"],
                    )
                    sched_view_log_btn = gr.Button(
                        "↺ Refresh Log", size="sm", variant="secondary"
                    )

                # ── Right: add job form ──────────────────────────────────
                with gr.Column(scale=2):
                    gr.Markdown("### ➕ Add New Job")

                    sched_name = gr.Textbox(
                        label="Job Name",
                        placeholder="e.g.  Daily txca15 opinions",
                    )
                    sched_type = gr.Dropdown(
                        choices=[
                            ("Re-index Knowledge Base", "reindex_kb"),
                            ("CourtListener Search + Ingest", "cl_fetch_ingest"),
                        ],
                        label="Job Type",
                        value="reindex_kb",
                    )

                    # ── Re-index KB fields ───────────────────────────────
                    with gr.Group() as grp_reindex:
                        gr.Markdown("#### KB Settings")
                        sched_kb_dd = gr.Dropdown(
                            choices=list(load_registry().keys()),
                            label="Knowledge Base to re-index",
                            allow_custom_value=False,
                        )
                        sched_force_full = gr.Checkbox(
                            label="Force full re-index",
                            value=False,
                            info="Uncheck = incremental (recommended for daily runs).",
                        )

                    # ── CourtListener fetch fields ───────────────────────
                    with gr.Group(visible=False) as grp_cl:
                        gr.Markdown("#### CourtListener Search Parameters")
                        sched_cl_query = gr.Textbox(
                            label="Search Query",
                            placeholder="Leave blank to browse by court / date only",
                        )
                        with gr.Row():
                            sched_cl_court = gr.Textbox(
                                label="Court filter",
                                placeholder="txca15  scotus  ca9 …",
                                scale=2,
                            )
                            sched_cl_lookback = gr.Slider(
                                minimum=1, maximum=90, value=7, step=1,
                                label="Lookback (days)",
                                info="Fetch opinions issued in the last N days",
                                scale=2,
                            )
                        with gr.Row():
                            sched_cl_size = gr.Slider(
                                minimum=5, maximum=200, value=50, step=5,
                                label="Max results per run",
                                scale=2,
                            )
                            sched_cl_semantic = gr.Checkbox(
                                label="Semantic search",
                                value=False,
                                info="Uncheck for exact keyword matching",
                                scale=1,
                            )
                        gr.Markdown("#### Destination Knowledge Base")
                        sched_cl_kb_dd = gr.Dropdown(
                            choices=list(load_registry().keys()),
                            label="Add downloaded opinions to this KB",
                            allow_custom_value=False,
                        )

                    # ── Schedule definition ──────────────────────────────
                    gr.Markdown("#### Schedule")
                    sched_freq = gr.Dropdown(
                        choices=[
                            ("Every N hours",  "interval"),
                            ("Daily at …",     "daily"),
                            ("Weekly on …",    "weekly"),
                        ],
                        label="Frequency",
                        value="daily",
                    )
                    with gr.Row(visible=False) as row_interval:
                        sched_hours = gr.Slider(
                            minimum=1, maximum=168, value=24, step=1,
                            label="Interval (hours)",
                        )
                    with gr.Row(visible=True) as row_time:
                        sched_hour = gr.Dropdown(
                            choices=[f"{h:02d}" for h in range(24)],
                            value="02",
                            label="Hour  (24-hr)",
                            scale=1,
                        )
                        sched_minute = gr.Dropdown(
                            choices=["00", "15", "30", "45"],
                            value="00",
                            label="Minute",
                            scale=1,
                        )
                    with gr.Row(visible=False) as row_day:
                        sched_day = gr.Dropdown(
                            choices=["Monday", "Tuesday", "Wednesday",
                                     "Thursday", "Friday", "Saturday", "Sunday"],
                            value="Monday",
                            label="Day of week",
                        )

                    sched_add_btn    = gr.Button("➕ Add Job", variant="primary")
                    sched_add_status = gr.Markdown("")

        # ================================================================
        # Automatic Updates event handlers
        # ================================================================
        from rag.scheduler import (
            load_jobs, add_job, remove_job, set_job_enabled,
            run_job, next_run_str, DAYS_OF_WEEK,
        )

        def _jobs_to_table():
            jobs = load_jobs()
            reg  = load_registry()
            rows = []
            for j in jobs:
                sched  = j.get("schedule", {})
                stype  = sched.get("type", "daily")
                if stype == "interval":
                    sched_str = f"Every {sched.get('hours', 24)}h"
                elif stype == "daily":
                    sched_str = f"Daily {sched.get('hour','00')}:{sched.get('minute','00')}"
                else:
                    sched_str = (
                        f"Weekly {sched.get('day','Mon')} "
                        f"{sched.get('hour','00')}:{sched.get('minute','00')}"
                    )
                jtype_label = {
                    "reindex_kb":      "Re-index KB",
                    "cl_fetch_ingest": "CL Fetch+Ingest",
                }.get(j.get("type", ""), j.get("type", ""))
                rows.append([
                    j.get("id", ""),
                    j.get("name", ""),
                    jtype_label,
                    j.get("kb_name", ""),
                    sched_str,
                    (j.get("last_run") or "—")[:16],
                    next_run_str(j),
                    j.get("last_status") or "—",
                    "✓" if j.get("enabled", True) else "✗",
                ])
            return rows

        def _job_choices():
            return [
                f"{j.get('id','')} — {j.get('name','')}"
                for j in load_jobs()
            ]

        def _refresh_sched():
            choices = _job_choices()
            return (
                _jobs_to_table(),
                gr.Dropdown(choices=choices),
                gr.Dropdown(choices=list(load_registry().keys())),   # sched_kb_dd
                gr.Dropdown(choices=list(load_registry().keys())),   # sched_cl_kb_dd
            )

        sched_refresh_btn.click(
            _refresh_sched,
            outputs=[sched_table, sched_job_dd, sched_kb_dd, sched_cl_kb_dd],
        )

        # Refresh the jobs table every 60 s (status/last-run updates from background jobs).
        # The scheduler log is manual-only — click View Scheduler Log to refresh.
        sched_timer = gr.Timer(value=60)
        sched_timer.tick(
            lambda: _jobs_to_table(),
            outputs=[sched_table],
        )

        # ── Show/hide form sections based on job type ────────────────────
        def _on_type_change(jtype):
            is_cl = jtype == "cl_fetch_ingest"
            return gr.update(visible=not is_cl), gr.update(visible=is_cl)

        sched_type.change(
            _on_type_change,
            inputs=[sched_type],
            outputs=[grp_reindex, grp_cl],
        )

        # ── Show/hide schedule rows based on frequency ───────────────────
        def _on_freq_change(freq):
            return (
                gr.update(visible=(freq == "interval")),
                gr.update(visible=(freq in ("daily", "weekly"))),
                gr.update(visible=(freq == "weekly")),
            )

        sched_freq.change(
            _on_freq_change,
            inputs=[sched_freq],
            outputs=[row_interval, row_time, row_day],
        )

        # ── Add job ──────────────────────────────────────────────────────
        def _add_job(name, jtype, kb_name, force_full,
                     cl_query, cl_court, cl_lookback, cl_size, cl_semantic, cl_kb,
                     freq, hours, hour, minute, day):
            name = name.strip()
            if not name:
                return "⚠ Job name is required.", *_refresh_sched()

            # Schedule dict
            schedule: dict = {"type": freq}
            if freq == "interval":
                schedule["hours"] = int(hours)
            else:
                schedule["hour"]   = hour
                schedule["minute"] = minute
                if freq == "weekly":
                    schedule["day"] = day

            if jtype == "reindex_kb":
                if not kb_name:
                    return "⚠ Select a KB to re-index.", *_refresh_sched()
                job = {
                    "name":       name,
                    "type":       "reindex_kb",
                    "kb_name":    kb_name,
                    "force_full": force_full,
                    "schedule":   schedule,
                }
            else:  # cl_fetch_ingest
                if not cl_kb:
                    return "⚠ Select a destination KB.", *_refresh_sched()
                job = {
                    "name":    name,
                    "type":    "cl_fetch_ingest",
                    "kb_name": cl_kb,
                    "cl_params": {
                        "query":        cl_query.strip(),
                        "court":        cl_court.strip(),
                        "semantic":     cl_semantic,
                        "page_size":    int(cl_size),
                        "lookback_days": int(cl_lookback),
                    },
                    "schedule": schedule,
                }

            add_job(job)
            tbl, dd, kb1, kb2 = _refresh_sched()
            freq_label = (
                f"every {int(hours)}h" if freq == "interval"
                else f"daily at {hour}:{minute}" if freq == "daily"
                else f"weekly {day} {hour}:{minute}"
            )
            return f"✓ Job '{name}' added ({freq_label}).", tbl, dd, kb1, kb2

        sched_add_btn.click(
            _add_job,
            inputs=[
                sched_name, sched_type, sched_kb_dd, sched_force_full,
                sched_cl_query, sched_cl_court, sched_cl_lookback,
                sched_cl_size, sched_cl_semantic, sched_cl_kb_dd,
                sched_freq, sched_hours, sched_hour, sched_minute, sched_day,
            ],
            outputs=[sched_add_status, sched_table, sched_job_dd,
                     sched_kb_dd, sched_cl_kb_dd],
        )

        # ── Job actions ──────────────────────────────────────────────────
        def _parse_job_id(choice: str) -> str:
            return (choice or "").split(" — ")[0].strip()

        def _run_now(choice):
            job_id = _parse_job_id(choice)
            if not job_id:
                return "⚠ Select a job first.", _jobs_to_table()
            jobs = load_jobs()
            job  = next((j for j in jobs if j.get("id") == job_id), None)
            if not job:
                return "⚠ Job not found.", _jobs_to_table()
            import threading as _t
            import datetime as _dt
            result_box = []

            def _run():
                ran_at = _dt.datetime.now().isoformat(timespec="seconds")
                status = run_job(job)
                from rag.scheduler import _update_status
                _update_status(job_id, status, ran_at)

            _t.Thread(target=_run, daemon=True).start()
            return (
                f"▶ Job '{job.get('name','')}' started in background — "
                f"check the log for progress.",
                _jobs_to_table(),
            )

        def _enable_job(choice):
            job_id = _parse_job_id(choice)
            if not job_id:
                return "⚠ Select a job first.", _jobs_to_table()
            set_job_enabled(job_id, True)
            return "✓ Job enabled.", _jobs_to_table()

        def _disable_job(choice):
            job_id = _parse_job_id(choice)
            if not job_id:
                return "⚠ Select a job first.", _jobs_to_table()
            set_job_enabled(job_id, False)
            return "✓ Job disabled.", _jobs_to_table()

        def _delete_job(choice):
            job_id = _parse_job_id(choice)
            if not job_id:
                return "⚠ Select a job first.", _jobs_to_table()
            jobs = load_jobs()
            name = next((j.get("name","") for j in jobs if j.get("id") == job_id), job_id)
            remove_job(job_id)
            choices = _job_choices()
            return (
                f"✓ Job '{name}' deleted.",
                _jobs_to_table(),
                gr.Dropdown(choices=choices, value=None),
            )

        sched_run_btn.click(
            _run_now,
            inputs=[sched_job_dd],
            outputs=[sched_action_status, sched_table],
        )
        sched_enable_btn.click(
            _enable_job,
            inputs=[sched_job_dd],
            outputs=[sched_action_status, sched_table],
        )
        sched_disable_btn.click(
            _disable_job,
            inputs=[sched_job_dd],
            outputs=[sched_action_status, sched_table],
        )
        sched_delete_btn.click(
            _delete_job,
            inputs=[sched_job_dd],
            outputs=[sched_action_status, sched_table, sched_job_dd],
        )

        def _refresh_log():
            p = Path(__file__).parent / "data" / "scheduler.log"
            if not p.exists():
                return "(No log entries yet.)"
            lines = p.read_text(errors="replace").splitlines()
            return "\n".join(lines[-60:])

        sched_view_log_btn.click(_refresh_log, outputs=[sched_log_box])

    return demo


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="LexLocal Legal AI")
    parser.add_argument("--host", default=None,
                        help="Bind address (default: 127.0.0.1; use --lan for 0.0.0.0)")
    parser.add_argument("--lan", action="store_true",
                        help="Bind to 0.0.0.0 so other devices on the LAN can connect")
    parser.add_argument("--port", type=int, default=7860)
    parser.add_argument("--share", action="store_true", help="Create a public Gradio link")
    args = parser.parse_args()

    if args.host:
        host = args.host
    elif args.lan:
        host = "0.0.0.0"
        print(f"\n  LAN mode — open http://<this-machine-IP>:{args.port} on other devices\n")
    else:
        host = "127.0.0.1"

    # Start the background scheduler before launching the UI
    from rag.scheduler import start as _start_scheduler
    _start_scheduler()

    demo = build_ui(lan_mode=args.lan)
    demo.launch(
        server_name=host,
        server_port=args.port,
        share=args.share,
        show_error=True,
        theme=gr.themes.Soft(primary_hue="slate", neutral_hue="gray"),
        css="""
            .log-box textarea { font-family: monospace; font-size: 12px; }
            .gx-nodes { max-height: 280px; overflow-y: auto !important; }
            footer { display: none !important; }
        """,
    )

    # Make the live demo object available to URL-display handlers after launch.
    import app as _self
    _self._demo_ref = demo
