"""App-wide configuration and knowledge-base registry."""

import json
import re
from pathlib import Path

APP_VERSION = "1.3"

APP_DIR = Path(__file__).parent
DATA_DIR = APP_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

KB_REGISTRY_FILE = DATA_DIR / "kb_registry.json"
SETTINGS_FILE     = DATA_DIR / "settings.json"
# BACKUP TARGET: copy this entire directory to back up all knowledge bases
LANCEDB_DIR = str(DATA_DIR / "lancedb")
Path(LANCEDB_DIR).mkdir(exist_ok=True)

# BACKUP: copy data/lancedb/ for the vector store; copy data/ladybug_graph/ for
# the legal graph.  LexGraph writes the graph; LexLocal only reads it.
LADYBUG_DIR = str(DATA_DIR / "ladybug_graph")
Path(LADYBUG_DIR).mkdir(exist_ok=True)

GRAPH_REGISTRY_FILE = DATA_DIR / "graph_registry.json"

# Saved research plans (mind maps) and exported research scopes
PLANS_DIR = DATA_DIR / "plans"
PLANS_DIR.mkdir(exist_ok=True)

# Statute and regulation XML saved by LexGraph.  Add this folder as a knowledge
# base to give the assistant the text of the provisions in the graph.
LEGAL_SOURCES_DIR = DATA_DIR / "legal_sources"

# Replace this file to show your own logo in the upper-left corner
LOGO_FILE = APP_DIR / "assets" / "Logo.png"

DEFAULT_OLLAMA_BASE = "http://localhost:11434"
DEFAULT_EMBED_MODEL = "nomic-embed-text"
DEFAULT_CHAT_MODEL  = "llama3.3:70b"

CHUNK_SIZE = 512
CHUNK_OVERLAP = 64

LEGAL_SYSTEM_PROMPT = """\
You are an expert legal assistant helping attorneys and pro se litigants analyze \
documents, conduct research, and draft legal materials. You reason carefully, cite \
sources from the provided context, and flag when you are uncertain. Always ground \
your answers in the retrieved documents; when context is insufficient, say so \
explicitly rather than speculating. Use plain language unless legal precision is \
required, and offer to clarify technical terms."""


def kb_table_name(kb_name: str) -> str:
    """Convert a KB name to a valid LanceDB table identifier."""
    return "kb_" + re.sub(r"[^a-z0-9]", "_", kb_name.lower())


def load_registry() -> dict:
    if KB_REGISTRY_FILE.exists():
        try:
            return json.loads(KB_REGISTRY_FILE.read_text())
        except json.JSONDecodeError:
            return {}
    return {}


def save_registry(registry: dict) -> None:
    KB_REGISTRY_FILE.write_text(json.dumps(registry, indent=2))


def register_kb(name: str, folder: str) -> None:
    registry = load_registry()
    entry = {"folder": folder, "indexed": False, "doc_count": 0}
    if title := registry.get(name, {}).get("usc_title"):
        entry["usc_title"] = title
    registry[name] = entry
    save_registry(registry)


def parse_usc_title(value) -> str:
    """
    A U.S. Code title as typed ("35", "5a" for an appendix), or "" for none.
    Raises ValueError for anything else.
    """
    text = str(value or "").strip().lower()
    if not text:
        return ""
    m = re.fullmatch(r"0*([1-9]\d?)(a?)", text)
    if not m or int(m.group(1)) > 54:
        raise ValueError(
            f"'{value}' is not a U.S. Code title. Enter a number from 1 to 54.")
    return m.group(1) + m.group(2)


def kb_usc_title(name: str) -> str:
    """The title given to "§§" lists in a KB that name none, or ""."""
    return load_registry().get(name, {}).get("usc_title", "")


def set_kb_usc_title(name: str, value) -> str:
    """Save a KB's default U.S.C. title (blank removes it) and return it."""
    title = parse_usc_title(value)
    registry = load_registry()
    if name not in registry:
        raise KeyError(f"KB '{name}' not found in registry.")
    if title:
        registry[name]["usc_title"] = title
    else:
        registry[name].pop("usc_title", None)
    save_registry(registry)
    return title


def set_kb_extensions(name: str, extensions: list[str]) -> None:
    """Remember the file-type filter chosen for a KB so re-indexing honours it."""
    registry = load_registry()
    if name in registry:
        registry[name]["extensions"] = sorted(extensions)
        save_registry(registry)


def load_graph_registry() -> dict:
    if GRAPH_REGISTRY_FILE.exists():
        try:
            return json.loads(GRAPH_REGISTRY_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}


def save_graph_registry(registry: dict) -> None:
    GRAPH_REGISTRY_FILE.write_text(json.dumps(registry, indent=2), encoding="utf-8")


def mark_kb_indexed(name: str, doc_count: int) -> None:
    registry = load_registry()
    if name in registry:
        registry[name]["indexed"] = True
        registry[name]["doc_count"] = doc_count
        save_registry(registry)


def remove_kb(name: str) -> None:
    registry = load_registry()
    registry.pop(name, None)
    save_registry(registry)


def rename_kb(old_name: str, new_name: str) -> None:
    """Rename a KB in the registry (does not touch LanceDB — caller must rename the table)."""
    registry = load_registry()
    if old_name not in registry:
        raise KeyError(f"KB '{old_name}' not found in registry.")
    if new_name in registry:
        raise ValueError(f"A KB named '{new_name}' already exists.")
    registry[new_name] = registry.pop(old_name)
    save_registry(registry)


# ---------------------------------------------------------------------------
# Persisted user settings
# ---------------------------------------------------------------------------

# Default prompt shown in the Summarizer tab.  Stored here so it is available
# to both the UI (for pre-filling) and the settings persistence helpers.
DEFAULT_SUMMARIZE_PROMPT = """\
You are a skilled legal analyst. Summarize the following document in \
well-structured Markdown.

Include these sections where applicable:

## Document Overview
Brief description of the document type, jurisdiction, and overall purpose.

## Parties Involved
List the principal parties and their roles.

## Key Facts
The most important factual elements of the document.

## Legal Issues or Claims
The legal questions raised, causes of action, or claims asserted.

## Arguments, Holdings, or Conclusions
The main arguments made, legal holdings, or conclusions reached.

## Important Dates & Deadlines
Any significant dates, filing deadlines, or time-sensitive provisions.

## Relief Sought or Outcome
What outcome is requested or was reached.

## Notable Provisions, Risks, or Action Items
Flag unusual clauses, potential risks, or items requiring immediate attention.\
"""

# Keys stored in settings.json and their built-in defaults.
_SETTINGS_DEFAULTS: dict = {
    "ollama_base":        DEFAULT_OLLAMA_BASE,
    "embed_model":        DEFAULT_EMBED_MODEL,
    "chat_model":         DEFAULT_CHAT_MODEL,
    "sum_model":          DEFAULT_CHAT_MODEL,  # Summarizer model (independent of Chat)
    "cl_api_token":       "",   # CourtListener API token — sensitive but local-only
    "summarize_prompt":   DEFAULT_SUMMARIZE_PROMPT,
    "chat_temperature":   0.1,  # Temperature for the Chat tab
    "sum_temperature":    0.1,  # Temperature for the Summarizer tab (independent)
}


def load_settings() -> dict:
    """
    Return persisted user settings, falling back to defaults for any missing key.
    Safe to call at import time; returns defaults if the file doesn't exist yet.
    """
    saved: dict = {}
    if SETTINGS_FILE.exists():
        try:
            saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            saved = {}
    # Merge: saved values win; missing keys get their default
    return {k: saved.get(k, v) for k, v in _SETTINGS_DEFAULTS.items()}


def save_settings(settings: dict) -> None:
    """
    Persist *settings* to disk, merging with defaults so unknown keys are
    never lost and missing keys are filled in.
    """
    merged = {k: settings.get(k, v) for k, v in _SETTINGS_DEFAULTS.items()}
    SETTINGS_FILE.write_text(
        json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8"
    )
