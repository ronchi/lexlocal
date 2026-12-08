# Claude Code Prompt: LexLocal — Graph Database, Mind Map, and Document Ingestion Expansion

## Project Overview

LexLocal (`~/opt/lexlocal`) is a locally-running legal AI assistant built in Python with a Gradio web UI. Its current stack:

- **Vector store:** LanceDB (via LlamaIndex)
- **Document ingestion:** `rag/ingestion.py` — PDF (PyMuPDF + EasyOCR + Docling), DOCX, XLSX, ODT, TXT, MD
- **Retrieval:** `rag/retrieval.py` — LlamaIndex vector retrieval over LanceDB
- **Agent:** `agents/legal_agent.py` — LangGraph ReAct agent with `search_knowledge_base` and `draft_legal_document` tools
- **UI:** `app.py` — Gradio Blocks with tabs: Settings, Knowledge Bases, CourtListener, Chat
- **Config:** `config.py` — registry (JSON), settings (JSON), paths

Your task is to extend LexLocal in four areas without breaking any existing functionality. Read all existing source files thoroughly before writing any new code.

---

## Area 1 — Retain LanceDB as the RAG Vector Store

### Why Keep LanceDB
LanceDB is the right choice for a solo-attorney local tool. Its entire vector store is a single self-contained directory (`data/lancedb/`) that can be backed up with a simple folder copy — no special tooling, no consistency concerns, no server state. LanceDB stores data in the Lance columnar format (similar to Parquet), which is append-friendly and natively versioned.

**Do not replace LanceDB with any other vector store.** The existing LanceDB integration in `rag/ingestion.py` and `rag/retrieval.py` must be preserved as-is.

### What to do in Area 1

1. In `config.py`, add an explicit backup-hint comment next to `LANCEDB_DIR`:
   ```python
   # BACKUP TARGET: copy this entire directory to back up all knowledge bases
   LANCEDB_DIR = str(DATA_DIR / "lancedb")
   ```

2. In the Knowledge Bases tab of `app.py`, add a one-line informational label below the KB list:
   ```
   💾 Backup tip: copy the entire data/lancedb/ folder to back up all knowledge bases.
   ```
   Use a `gr.Markdown` component; no functionality changes.

3. No changes to `requirements.txt` for the vector store. LanceDB and its LlamaIndex integration remain.

---

## Area 2 — Improved Document Ingestion (PDF Footnotes, Word, Markdown)

### What to do

Extend `rag/ingestion.py` with better handling of three document types. Keep all existing loaders; add or improve as described.

### 2a — PDF with Footnote Preservation

The current PDF path uses PyMuPDF for native text, then EasyOCR for scans. Add a third, higher-fidelity path using **pdfplumber** for PDFs with footnotes and complex layouts (legal briefs, law review articles, regulatory documents).

Install: add `pdfplumber>=0.10.0` to `requirements.txt`.

Create `_extract_pdf_pdfplumber(path: Path) -> str`:
- Open with `pdfplumber.open(path)`.
- For each page, extract words with `page.extract_words(keep_blank_chars=False, use_text_flow=True)`.
- Use bounding-box heuristics to separate the main body from footnotes: words whose `top` coordinate is in the bottom 20% of the page height AND whose font size (from `word["size"]` if available, else average) is ≤ 80% of the median font size on that page are classified as footnote text.
- Reconstruct main body text in reading order. Append footnotes at the end of each page under a `--- Footnotes ---` separator with their footnote markers preserved.
- Return the full page-by-page text with footnotes labeled.

Update `_load_pdf(path, log)` routing logic:
1. Try PyMuPDF native — if avg chars/page ≥ 50 AND the PDF has fewer than 3 detected footnote regions per page, use it (fast path for simple PDFs).
2. If PyMuPDF succeeds but pdfplumber detects footnote regions on ≥ 10% of pages, re-extract with `_extract_pdf_pdfplumber` (accuracy path for legal documents).
3. If PyMuPDF yields < 50 chars/page, it is a scan — fall through to EasyOCR (unchanged).

### 2b — Word Document Improvements

The current path uses `python-docx`. Extend it to:
- Extract tracked-changes text (via `docx.Document` XML at `CT_P` level, checking `w:ins` and `w:del` runs). Include inserted text; skip deleted text.
- Extract footnotes from `document.part.footnotes` if present, appending them under `--- Footnotes ---` at the end of the extracted text.
- Extract endnotes similarly.
- Preserve heading hierarchy by prepending `#`, `##`, `###` to heading paragraphs based on `paragraph.style.name`.

### 2c — Markdown Document Handling

The current path treats `.md` as plain text (read and pass). Improve it:
- Use `markdown-it-py>=3.0.0` (add to `requirements.txt`) to parse the Markdown AST.
- Strip HTML tags from fenced code blocks before embedding (code is not useful for legal RAG).
- Preserve heading structure as metadata tags on each chunk: when a chunk falls under a `## Section` heading, add `section_heading` as a LlamaIndex `Document` metadata field.
- Preserve wikilinks (`[[Link]]`) and standard links (`[text](url)`) as metadata tags `internal_links` and `external_links` on each chunk.

### 2d — Folder Selection UI

Add a second "Browse…" button in the Knowledge Bases tab that opens the existing `_pick_folder()` dialog — no change needed there. Add a **file type filter** checkbox group above the ingestion button:

```
☑ PDF   ☑ Word (.docx)   ☑ Markdown (.md)   ☐ Excel (.xlsx)   ☐ OpenDocument (.odt)   ☑ Text (.txt)
```

Pass the selected extensions to `ingest_folder()` as an `extensions: set[str]` parameter (default: all supported). Update `SUPPORTED_EXTENSIONS` filtering inside the ingest loop to respect this parameter.

---

## Area 3 — Statutory & Regulatory Source Ingestion (Graph Database)

### Overview

Create a new module `graph/` and a new Gradio tab **"⚖ Legal Sources"** for ingesting statutory and regulatory corpora into a **Kuzu** graph database (embedded, file-based, no server). This is separate from LanceDB/RAG — the graph captures *structural relationships* between legal provisions, not vector embeddings.

### Dependencies

Add to `requirements.txt`:
```
kuzu>=0.4.0
httpx>=0.25.0          # already present
beautifulsoup4>=4.12.0
lxml>=5.0.0
```

### 3a — Graph Schema (`graph/schema.py`)

Define the Kuzu graph schema:

**Node tables:**
- `Provision(id STRING, title STRING, body TEXT, source STRING, url STRING, type STRING)` — a statute section, CFR section, or other provision. `type` = `"usc"` | `"cfr"` | `"document"`.
- `Definition(id STRING, term STRING, definition TEXT, source STRING)` — defined terms extracted from provisions.
- `Document(id STRING, title STRING, path STRING, source STRING)` — user-uploaded documents (links to Provisions they cite).

**Relationship tables:**
- `CITES(from Provision, to Provision)` — a provision cross-references another.
- `AMENDS(from Provision, to Provision)` — a provision amends another.
- `DEFINES(from Provision, to Definition)` — a provision contains a definition.
- `INCORPORATES(from Provision, to Provision)` — a provision incorporates by reference.
- `DOCUMENT_CITES(from Document, to Provision)` — a user document cites a provision.

Create `graph/schema.py` with a `initialize_graph(db_path: str) -> kuzu.Database` function that opens or creates the Kuzu database and creates all tables if they do not already exist.

### 3b — USC Ingestion (`graph/usc_ingestion.py`)

The United States Code is available as XHTML at `https://uscode.house.gov/download/download.shtml`. The user will specify which Titles to download.

Create `download_usc_title(title_num: int, db_path: str, progress_cb: callable) -> int`:
1. Fetch the ZIP package for that Title from the Office of the Law Revision Counsel's bulk download endpoint: `https://uscode.house.gov/download/releasepoints/us/pl/{congress}/{bill}/USLM-{title}.zip` — but since the exact URL structure changes with each release point, prefer the **USLM XML** format available at `https://uscode.house.gov/download/`. Parse the download page (or use the known direct URL pattern for the current release) to find the ZIP for the requested title.
   - Practical approach: fetch `https://uscode.house.gov/download/download.shtml`, parse the page for links containing `usc{title_num:02d}.zip` or `USLM` for that title, download the ZIP, extract the XML.
2. Parse the USLM XML (the Office of Law Revision Counsel's structured XML format). Each `<section>` element has `identifier` (e.g., `/us/usc/t26/s501`) and `<heading>` and `<content>` children.
3. For each section, create a `Provision` node: `id = identifier`, `title = heading text`, `body = content text` (collapsed to plain text, stripping XML tags), `source = "USC"`, `url = f"https://uscode.house.gov{identifier}"`, `type = "usc"`.
4. Parse cross-references in the body text (patterns like `section 501 of title 26` or `26 U.S.C. § 501`) and create `CITES` edges where both provisions exist in the graph.
5. Parse definition sections (sections titled "Definitions" or containing `"means"` patterns) and extract term/definition pairs into `Definition` nodes with `DEFINES` edges.
6. Return count of provisions inserted.

### 3c — CFR Ingestion (`graph/cfr_ingestion.py`)

The eCFR (Electronic Code of Federal Regulations) provides a JSON API at `https://www.ecfr.gov/api/versioner/v1/`.

Create `download_cfr_parts(title: int, parts: list[int] | None, db_path: str, progress_cb: callable) -> int`:
1. Fetch the title structure: `GET https://www.ecfr.gov/api/versioner/v1/structure/{date}/title-{title}.json` where `date` = today's date in `YYYY-MM-DD` format.
2. Walk the structure tree to find all parts (or only the requested `parts` list).
3. For each part, fetch the full XML: `GET https://www.ecfr.gov/api/versioner/v1/full/{date}/title-{title}.xml?part={part}`.
4. Parse the XML: each `<SECTION>` element has `<SECTNO>` (section number, e.g., `§ 192.611`) and `<SUBJECT>` (heading) and `<P>` (body paragraphs).
5. Create `Provision` nodes: `id = f"cfr-{title}-{part}-{section_num}"`, `title = subject`, `body = paragraphs joined`, `source = "CFR"`, `url = f"https://www.ecfr.gov/current/title-{title}/part-{part}/section-{title}.{section_num}"`, `type = "cfr"`.
6. Parse cross-references in body text (patterns like `§ 192.611`, `49 CFR 195`, `part 195`) and create `CITES` edges.
7. Parse `DEFINITIONS` sections: create `Definition` nodes and `DEFINES` edges.
8. Parse `NOTE` and `XREF` elements for `INCORPORATES` edges (references to ASME, ASTM, API, and other incorporated standards).
9. Return count of provisions inserted.

**Pre-configured PHMSA titles and parts:**

Provide a constant `PHMSA_PARTS`:
```python
PHMSA_PARTS = {
    49: [191, 192, 193, 194, 195, 196, 197, 198, 199],  # Pipeline safety
}
```

### 3d — User Document Citation Extraction (`graph/doc_citations.py`)

After a document is ingested into LanceDB (RAG), optionally extract its CFR and USC citations and link it into the graph.

Create `extract_and_link_citations(doc_path: Path, doc_id: str, db_path: str) -> int`:
1. Load the document text using the existing `_load_pdf` / `_load_office_doc` loaders.
2. Run citation extraction regexes:
   - USC: `r'(\d+)\s+U\.?S\.?C\.?\s*§+\s*([\d\w\-]+)'`
   - CFR: `r'(\d+)\s+C\.?F\.?R\.?\s*(?:Part\s+|§+\s*)([\d\.]+)'`
   - Short-form CFR: `r'§\s*([\d]+\.[\d]+)'` (require context — only extract when adjacent text contains "CFR" or a known part number)
3. For each citation found, check whether a matching `Provision` node exists in the graph. If yes, create a `Document` node for the document (if not already present) and a `DOCUMENT_CITES` edge.
4. Return count of edges created.

### 3e — Graph Query Interface (`graph/query.py`)

Create `traverse_from_provision(provision_id: str, hops: int, db_path: str) -> dict`:
- Starting from `provision_id`, traverse up to `hops` relationship hops outward across all relationship types.
- Return a dict `{"nodes": [...], "edges": [...]}` suitable for rendering as a mind map or for passing to the agent as context.

Create `get_provision_text(provision_id: str, db_path: str) -> str`:
- Return the full `body` text of a provision, plus the text of all provisions it `CITES` and `INCORPORATES` (one hop only), formatted as a readable string.

Create `search_provisions(query_text: str, db_path: str, limit: int = 20) -> list[dict]`:
- Full-text search over `Provision.body` and `Provision.title` using Kuzu's built-in string matching (`WHERE p.body CONTAINS` or similar).
- Return list of `{"id", "title", "source", "url"}` dicts.

### 3f — Graph Config (`config.py` additions)

Add to `config.py`:
```python
KUZU_DIR = str(DATA_DIR / "kuzu_graph")
Path(KUZU_DIR).mkdir(exist_ok=True)

GRAPH_REGISTRY_FILE = DATA_DIR / "graph_registry.json"

def load_graph_registry() -> dict:
    ...  # same pattern as load_registry

def save_graph_registry(registry: dict) -> None:
    ...
```

The graph registry tracks which USC Titles and CFR Title/Parts have been ingested: `{"USC-26": {"type": "usc", "title": 26, "count": 4832, "ingested_at": "..."}, "CFR-49-192": {...}}`.

---

## Area 4 — Mind Map for Agent Task Decomposition

### Overview

Before the agent runs a research query, give the attorney a visual mind map of the proposed research plan. The attorney can edit the plan in a simple UI before execution. The mind map is used by the agent as an ordered list of research sub-tasks; the agent is bounded to those tasks.

### 4a — Mind Map Generation (`agents/mind_map.py`)

Create `generate_mind_map(user_prompt: str, model: str, ollama_base: str) -> dict`:
- Send the attorney's prompt to the local LLM with a structured system prompt instructing it to return JSON in this schema:
  ```json
  {
    "root": "Research objective (1 sentence)",
    "branches": [
      {
        "id": "b1",
        "label": "Branch topic",
        "depth": 2,
        "sub_branches": [
          {"id": "b1a", "label": "Sub-topic", "depth": 1}
        ]
      }
    ]
  }
  ```
- Parse the response JSON. If parsing fails, return a minimal valid tree with one branch labeled "General Research".
- Each branch represents a distinct research sub-task. `depth` controls how many graph hops the agent will traverse for that branch (1 = narrow, 3 = broad).

Create `mind_map_to_task_list(mind_map: dict) -> list[dict]`:
- Flatten the tree into an ordered list of `{"id", "label", "depth", "parent_id"}` dicts.
- Ordering: breadth-first so top-level branches run before their children.

### 4b — Mind Map UI (`app.py` additions)

Add a **"🗺 Research Planner"** tab between the CourtListener and Chat tabs.

**Left column — Research Planner:**
- `plan_prompt` Textbox: "Describe your research question or task"
- `generate_plan_btn` Button: "🤖 Generate Research Plan"
- `plan_model_dd` Dropdown: same Ollama model list as Chat tab
- `traversal_depth_sl` Slider: "Default graph traversal depth" 1–4, default 2
- `plan_status` Markdown: status/error display

**Right column — Plan Editor:**
- `plan_tree` Dataframe with columns: `["ID", "Task", "Depth", "Include"]`
  - `Include` column: boolean (checkbox). Attorney can uncheck branches to exclude them.
  - `Depth` column: integer (editable). Attorney can change traversal depth per branch.
- `run_plan_btn` Button: "▶ Execute Research Plan" (variant="primary")
- `add_to_chat_btn` Button: "💬 Send to Chat" — copies the plan to the Chat tab as context

**Below both columns:**
- `plan_log` Textbox: streaming execution log (same pattern as ingestion log)
- `plan_results` Chatbot: displays agent responses per branch as the plan executes

**Event wiring:**
1. `generate_plan_btn.click` → call `generate_mind_map()` → populate `plan_tree` dataframe.
2. `run_plan_btn.click` → read `plan_tree` rows where `Include == True` → for each branch in order, call `run_agent()` with the branch label as the query, appending results to `plan_results`. Use the `traversal_depth` from that row to set a `graph_hops` parameter (see Area 5).
3. `add_to_chat_btn.click` → format all `plan_results` as a single context string → inject it into the Chat tab's `chatbot` history as a system message.

### 4c — Mind Map Serialization

Save and load mind maps to `data/plans/` as JSON files named by timestamp. Add a `plan_history_dd` Dropdown in the Research Planner tab that lists saved plans (most recent first) and loads the selected one into `plan_tree`.

---

## Area 5 — Agent Integration with Graph and Mind Map

### 5a — Graph Search Tool (`agents/legal_agent.py` additions)

Add a third tool to `_make_tools()`:

```python
@tool
def search_legal_graph(query: str, hops: int = 2) -> str:
    """
    Search the structured legal knowledge graph for provisions, definitions,
    and cross-references related to the query. Use this for statutory and
    regulatory research (USC, CFR). Returns the text of matching provisions
    and their cited/incorporated provisions up to `hops` relationships away.
    Use this BEFORE search_knowledge_base when the question involves a specific
    statute, regulation, or defined term.
    """
    from graph.query import search_provisions, get_provision_text
    from config import KUZU_DIR
    matches = search_provisions(query, KUZU_DIR, limit=10)
    if not matches:
        return "No matching provisions found in the legal graph."
    results = []
    for m in matches[:5]:
        text = get_provision_text(m["id"], KUZU_DIR)
        results.append(f"**{m['title']}** ({m['source']} — {m['url']})\n{text[:2000]}")
    return "\n\n---\n\n".join(results)
```

### 5b — Graph-Aware Retrieval (`rag/retrieval.py` additions)

Add `retrieve_with_graph(query, kb_names, embed_model, ollama_base, graph_hops, top_k)`:
- Run the existing vector `retrieve()` to get LanceDB chunks.
- Extract citation patterns from each chunk using the regexes from `graph/doc_citations.py`.
- For each citation found, call `get_provision_text()` from the graph to fetch the full provision text.
- Merge: return vector chunks first, then graph-grounded provisions, deduped by provision ID.
- Cap total context at `MAX_CONTEXT_CHARS = 12_000`.

### 5c — Graph Hops in Run Agent

Update `run_agent()` signature to accept `graph_hops: int = 2` and pass it through to `search_legal_graph` via a closure variable (same pattern as `kb_names`).

---

## Area 6 — "⚖ Legal Sources" Gradio Tab

Add a new tab **"⚖ Legal Sources"** to `app.py` between Knowledge Bases and CourtListener.

### Layout

**Section A — United States Code**
- `usc_title_input` Textbox: comma-separated title numbers (e.g., `26, 49`)
- `usc_download_btn` Button: "⬇ Download & Index USC Titles"
- `usc_log` Textbox: streaming log

**Section B — Code of Federal Regulations**
- `cfr_title_input` Textbox: Title number (e.g., `49`)
- `cfr_parts_input` Textbox: Comma-separated part numbers, or leave blank for all parts in that Title
- `cfr_phmsa_btn` Button: "🔧 Load All PHMSA Parts (49 CFR 191–199)" — pre-fills `cfr_title_input = 49` and `cfr_parts_input = 191, 192, 193, 194, 195, 196, 197, 198, 199`
- `cfr_download_btn` Button: "⬇ Download & Index CFR Parts"
- `cfr_log` Textbox: streaming log

**Section C — Graph Database Status**
- `graph_status_table` Dataframe: columns `["Source", "Provisions", "Indexed At"]` — populated from `load_graph_registry()`
- `graph_refresh_btn` Button: "↺ Refresh"
- `graph_delete_btn` Button: "🗑 Delete Selected Source" — removes nodes and edges for the selected source from the Kuzu graph

**Section D — Document Citation Linking**
- `link_doc_dd` Dropdown: lists all LanceDB knowledge bases (same as KB tab)
- `link_doc_btn` Button: "🔗 Extract & Link Citations to Graph"
- `link_log` Textbox: log of citation extraction

### Event Wiring

- `usc_download_btn.click` → parse `usc_title_input` → for each title, call `download_usc_title()` in a background thread, stream `progress_cb` lines to `usc_log`. After completion, refresh `graph_status_table` and `graph_registry`.
- `cfr_phmsa_btn.click` → set `cfr_title_input.value = "49"` and `cfr_parts_input.value = "191, 192, 193, 194, 195, 196, 197, 198, 199"`.
- `cfr_download_btn.click` → parse inputs → call `download_cfr_parts()` in background thread, stream to `cfr_log`.
- `link_doc_btn.click` → for each document in the selected KB's folder, call `extract_and_link_citations()`, stream results to `link_log`.

---

## Implementation Notes

### Preserve All Existing Functionality
- The CourtListener tab, Settings tab, Summarizer tab (if present), and all existing KB ingestion flows must continue to work unchanged.
- The existing `_pick_folder()` and `_pick_file()` helpers are reused as-is.
- The existing `run_agent()` signature must remain backward-compatible (new parameters must have defaults).

### Threading Pattern
All long-running operations (ingestion, download, indexing) must follow the existing pattern in `app.py`: run in a `threading.Thread`, push log lines to a `queue.Queue`, yield lines from a Gradio generator. Never block the UI thread.

### Error Handling
- Network failures (USC, eCFR downloads): catch `httpx.HTTPError`, log a user-friendly message, do not raise.
- Kuzu schema errors: if a table already exists, `CREATE TABLE IF NOT EXISTS` — Kuzu supports this syntax.
- LanceDB table not found: log and skip, do not crash.
- Empty graph traversal: return empty list, do not raise.

### File Structure After Completion

```
lexlocal/
├── app.py                      # modified — new tabs, backup tip, mind map tab
├── config.py                   # modified — backup comment, Kuzu paths, graph registry
├── requirements.txt            # modified — add kuzu, pdfplumber, markdown-it-py; lancedb unchanged
├── rag/
│   ├── ingestion.py            # modified — footnotes, Word improvements, Markdown (LanceDB unchanged)
│   └── retrieval.py            # modified — graph-aware retrieval (LanceDB unchanged)
├── agents/
│   ├── legal_agent.py          # modified — search_legal_graph tool, graph_hops param
│   └── mind_map.py             # NEW
├── graph/
│   ├── __init__.py             # NEW (empty)
│   ├── schema.py               # NEW
│   ├── usc_ingestion.py        # NEW
│   ├── cfr_ingestion.py        # NEW
│   ├── doc_citations.py        # NEW
│   └── query.py                # NEW
└── data/
    ├── lancedb/                # UNCHANGED — backup by copying this folder
    ├── kuzu_graph/             # NEW
    └── plans/                  # NEW (mind map JSON files)
```

### Testing Checklist (verify before finishing)
1. `python app.py` launches without import errors.
2. Existing KB ingest of a PDF round-trips: add KB → ingest → chat question returns a relevant answer. LanceDB tables must still be used for all vector storage.
3. The backup tip label appears in the Knowledge Bases tab.
4. USC Title 49 downloads at least one provision into the Kuzu graph.
5. CFR PHMSA button pre-fills the form; downloading CFR 49 Part 192 creates nodes.
6. The Research Planner generates a mind map from a sample prompt; editing and running the plan produces agent output.
7. `retrieve_with_graph()` returns both LanceDB chunks and graph provisions for a query containing "§ 192.611".
8. All four existing tabs (Settings, Knowledge Bases, CourtListener, Chat) remain functional.