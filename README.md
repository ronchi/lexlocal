# ⚖️ LexLocal

**Version 1.3**

**A private, AI-powered legal research and document drafting assistant for solo attorneys, small firms, and pro-bono practitioners.**

LexLocal runs entirely on your own computer or office server. Your clients' confidential documents are never uploaded to the internet, never stored on a third-party server, and never processed by a commercial AI cloud service. Everything — the AI models, the document index, the search engine — runs locally on your own hardware.

---

## Who Is This For?

This application is built for:

- **Solo and small-firm attorneys** who need research and drafting assistance without the cost of large AI subscriptions or the compliance risk of uploading client files to third-party services.
- **Pro-bono practitioners** who work with limited resources and need to deliver high-quality legal work efficiently.
- **Legal aid organizations** looking for a self-hosted, privacy-preserving alternative to commercial legal AI tools.

---

## What It Does

LexLocal gives attorneys a private research assistant that can:

| Capability | Description |
|---|---|
| **Understand your documents** | Reads PDFs, Word files, Excel spreadsheets, and plain text, including scanned documents via OCR. Builds a searchable knowledge base that can be queried in plain English. |
| **Answer legal questions** | Finds the most relevant passages across all your loaded documents and reasons over them to answer questions, identify issues, or compare provisions — grounded in what you actually uploaded. |
| **Draft legal documents** | Generates motions, letters, memos, contract clauses, demand letters, interrogatories, and other documents based on the facts it has read from your files. |
| **Research case law** | Searches CourtListener's database of millions of federal and state judicial opinions by topic, court, or date range — and imports selected cases directly into your knowledge base. |
| **Summarize documents** | Produces structured legal summaries of individual documents covering parties, key facts, legal issues, holdings, deadlines, and action items. |
| **Stay current automatically** | Scheduled jobs can re-index your document folders or pull fresh opinions from CourtListener on a daily, weekly, or interval basis — no manual intervention required. |

---

## Features

### 📚 Knowledge Bases
- Create named, searchable collections from any folder of documents.
- Supports PDF (native and scanned), `.docx`, `.xlsx`, `.odt`, `.txt`, `.md`, and statute XML.
- Incremental re-indexing: only new or changed files are processed on subsequent runs.
- Rename knowledge bases without re-indexing — existing embeddings are preserved.
- Delete knowledge bases without affecting the original documents.
- **Trusted websites.** Under **🌐 Trusted Websites** (Knowledge Bases tab, below Modify), add a website to the selected knowledge base: a start address, an optional path to stay under (by default the start page's folder), a page limit and whether to include linked PDFs. LexLocal follows links on the same site and under that path only, honours the site's `robots.txt`, waits a second between requests, and saves each page as Markdown (menus, headers and footers removed) and each PDF as itself in `websites/<host>/` inside the KB's folder. The pages are then indexed like any other document, so questions are answered from the local copy and nothing about them leaves your machine; answers cite each page's web address. **↻ Refresh Saved Websites** fetches them again, and only changed pages are re-indexed. Sites that build their pages with JavaScript or need a login cannot be fetched this way, and you should check that a site's terms allow copying.

### 💬 Chat (RAG Agent)
- Conversational interface with full session memory — follow-up questions build naturally on prior context.
- Select one or multiple knowledge bases per session to blend research across matters.
- Streaming responses appear token-by-token; a **⏹ Stop** button cancels any in-progress response.
- Configurable model and temperature, saved independently from the Summarizer.
- Grounded responses: if the answer isn't in your documents, the application says so.

### 🗺 LexGraph (companion app)
- A second application for loading and browsing the statute and regulation graph: `uv run lexgraph/app.py`, then open **http://localhost:7861**.
- Load United States Code titles and CFR parts (with a one-click PHMSA preset for 49 CFR 191–199), and the Texas Constitution and Texas statutes from statutes.capitol.texas.gov.
- **What is already loaded** is listed at the top of the **Load Legal Sources** panel (U.S. Code titles, C.F.R. titles with their parts, Texas codes). Loading one again replaces it: the provisions, subsections and links of that title, part or code are rebuilt from the new download and its saved text file is overwritten, and the log says so first. Citations into it from other sources are kept.
- **Texas.** Enter code letters in **Texas codes**: `CN` is the Constitution, and `PE`, `FA`, `GV`, `CR`, `TX` and so on are the codes (an unknown letter lists the valid ones); `ALL` loads every code, about 5,000 documents (several hundred megabytes), so allow ten minutes or more; the Government Code alone is about 30 MB. Ids look like `TX-PE-22.01-a-1` and `TX-CN-1-13`, and citations such as `Tex. Penal Code § 22.01(a)(1)`, `Section 71.003, Family Code` and `Tex. Const. art. I, § 13` are recognised in LexGraph, in document ingestion and in the citation maps. A link between sections comes from the links on the Legislature's page, so references into another Texas code are drawn too; Texas text that cites the U.S. Code or a C.F.R. section is linked when that source is loaded. Delete a code with `TX-PE`. Double-click a Texas node to open that section on the Legislature's site.
- Search by citation or keyword, expand a provision's links, and tick the provisions that make up a **research scope**. Export it as a file for LexLocal.
- The graph holds each section **and each of its subsections**, at every level, under ids such as `USC-35-102` and `USC-35-102-b-1`. A citation to a subsection links to both the section and the subsection. Search for `35 U.S.C. 102(b)(1)` to find one, and use **Expand Node** to open the subsections below a provision. The box beside that button takes a citation (`49 CFR 192.611(a)`) or an ID (`CFR-49-192-611-a`); keywords go in **Search & Filter**, where **Sources** takes any combination of USC, CFR and TX (empty searches all). A new search replaces what the graph view shows (provisions in the research scope stay, in red); **Expand Node** adds to the view, and **Clear Graph View** empties it. Each chosen source has its own boxes to limit it to one or more titles (**USC titles**, **CFR titles**, **Texas codes** such as `PE, FA`) or CFR parts, and a source with its boxes blank is searched whole: USC title 35 with CFR title 49, part 192 finds only those two. **Double-click a node** to open its page on uscode.house.gov or ecfr.gov in a new browser tab (a subsection opens its section's page; incorporated standards have no link). Dashed lines in a drawing join a provision to its subsections; following them does not count as a hop.
- Sources loaded before subsections were added hold whole sections only. **Load them again** to add the subsections.
- **Case law for a provision.** Right-click a node. **Search CourtListener, newest first** opens a CourtListener search in a new tab, using several spellings of the citation (`35 U.S.C. § 102(b)`, `35 USC 102(b)`, `Tex. Penal Code § 22.01`, `Penal Code section 22.01`). For Texas provisions, **Texas state courts only** limits it to the Supreme Court, the Court of Criminal Appeals and the courts of appeals. **List cases in the table below** runs the same search through your CourtListener API token (set on LexLocal's Settings tab; CourtListener's search requires one) and lists the cases, newest first, with an excerpt; tick some and **Download selected opinions** to save them in `data/courtlistener_downloads/` for use as a LexLocal knowledge base. Only the provision's citation is sent, never any document text. A match is a lead: the case may cite the provision in passing.
- The graph holds **citations, headings and links only, never statutory text**. LexGraph saves each download in `data/legal_sources/` (`usc_title_*.xml`, `cfr_title_*.xml`, `tx_code_*.xml`). For the assistant to read the law, add that folder as a knowledge base in LexLocal with the **Statute XML** file type.
- Keyword search looks at citations, headings and defined terms, not the body of a section.
- LexGraph writes the graph; LexLocal only reads it. They share `data/ladybug_graph/`, so both can run at once.

### 📑 ClauseBank (companion app)
- A third application that builds a **contract clause bank** from public SEC filings: `uv run clausebank/app.py`, then open **http://localhost:7862** (or use the command line, `uv run python -m clausebank.cli build --company TSLA --forms 8-K --max-exhibits 25`).
- Name companies (ticker, CIK or name): ClauseBank lists their filings through the SEC's `data.sec.gov` submissions API and reads the agreement exhibits (EX-10 material contracts, EX-2 purchase and merger agreements, EX-1 underwriting agreements, EX-4 instruments). Or give a phrase, and EDGAR full-text search finds the exhibits.
- Each agreement is split at its numbered sections and each clause is labelled by type (governing law, indemnification, limitation of liability, termination, assignment, force majeure, non-compete and about 35 others). Identical clauses are stored once. The state named in the agreement's governing-law clause is recorded, so you can pull, for example, only Texas-law indemnities.
- Every clause is one Markdown file with its company, exhibit, filing date, accession number and source URL. Add the bank's `clauses/` folder (under `data/clausebank/banks/`) to LexLocal as an ordinary knowledge base.
- The SEC requires every automated client to identify itself. Enter your name and e-mail on the **Build** tab (or pass `--user-agent "Name email"`); it is sent only to the SEC. Requests are limited to under 10 per second and cached.
- Clauses are found by heading patterns, so some will be missed or mislabelled, and exhibits are often redacted. A clause in a public filing is an example of what one deal did, not evidence of what is market or enforceable.

### ⚖ Research Scope
- On the **Knowledge Bases** tab, open **Research Scope** and load a file exported by LexGraph, or pick provisions on the **Graph Explorer** tab.
- Retrieval keeps only passages that are the text of, or cite, a provision in the scope or one it links to (1–3 hops). Your own documents are included only where a passage cites such a provision.
- A scope may name a subsection. Documents then match if they cite it or anything below it. Statute text is stored by whole section, so the passages of the section that contains it are included too, as a whole.
- When the assistant's knowledge-base search cites a provision (for example `49 C.F.R. § 192.611`), its text is looked up directly in your knowledge bases. With a scope active, only provisions within the scope are looked up this way, and a warning says if one falls outside it.
- **A scope is not a hard limit.** If fewer than half the usual number of passages match, LexLocal searches everything and shows a warning above the answer. A legal graph search that finds nothing in the scope widens the same way. The model may also draw on its general training, so check its citations.
- Knowledge bases indexed by an earlier version need **Re-index Citations** (Chat tab) before a scope can match them.

### 📊 Citation Maps and Response Provenance
- Each chunk is tagged with the cases, statutes and regulations it cites, using [eyecite](https://github.com/freelawproject/eyecite) together with LexLocal's own statute and regulation patterns. A cited subsection is tagged as written (`USC-35-102-a`) and as its whole section (`USC-35-102`). The legal graph holds both.
- **Re-index Citations** on the Chat tab tags knowledge bases that are already indexed, without re-embedding. A large knowledge base takes a minute or two. LanceDB keeps the previous version of each table, so expect its folder to grow.
- Open **Authorities Cited in the Selected KBs** on the Chat tab after selecting knowledge bases. It lists, alphabetically, every constitutional provision, statute, regulation and case that the citation tagger (eyecite and LexLocal's own patterns) found in their documents, grouped by kind. Subsections are folded into their section and shown beside it, and each entry gives the number of passages that cite it. It does not need LexGraph.
  - Statutes and regulations link to the official text. Cases link to CourtListener; the link is built from the citation and nothing is looked up, so a citation CourtListener cannot match opens its candidate page instead. Westlaw (WL), LEXIS, BNA (such as USPQ) and Official Gazette citations, which CourtListener does not hold, open a Google Scholar case-law search for the exact citation instead. Cases are listed by reporter, volume and page, since the tagger records no case names.
- After a chat answer, **Response Provenance** shows in red the provisions that the retrieved passages are the text of or cite, plus any found by searching the legal graph. It lists them in a table and can save the statutes and regulations as a scope file for LexGraph. "Consulted" does not mean the answer relied on each one.
- A drawing shows at most 200 provisions: the most cited first.
- **Limits of subsection reading.** C.F.R. subsections are inferred from paragraph numbering, because eCFR does not mark them; irregular numbering (examples, question-and-answer sections, definition lists) is left under the section or the nearest subsection read. References such as "paragraph (b) of this section" in regulations are not linked. Where a subsection would be written like a hyphenated section number (42 U.S.C. § 300g(1) and § 300g-1), the id belongs to the section. Texas subsections are read from the indentation of the Legislature's pages. A Texas citation to a whole chapter, and a list such as "§§ 22.01, 22.02", tag only the first section; the Probate Code, which the site no longer lists, is not available.
- Every section in a list is tagged: "35 U.S.C. §§ 102, 103, and 112" gives three tags, as does "sections 102, 103, and 112 of title 35". A "§§" list with no title of its own takes the U.S.C. title named shortly before it in the same passage. If none is named, it takes the knowledge base's **Default U.S.C. Title** (for example 35 for patent files), and is not tagged if the knowledge base has none. In a range such as "§§ 102–105", only the two ends are tagged. After a change to these rules, use **Re-index Citations** on existing knowledge bases and reload sources in LexGraph.
- Set the default when adding a knowledge base, or later under **Modify a Knowledge Base** → **Save & Re-tag**. It applies only to "§§", not to a single "§" or the word "sections". Lists marked as another body of law (a state code, the MPEP, an Act, "this Agreement") are left alone, but one that gives no such sign, such as a contract's own "§§ 3 and 4", will be tagged. Set a default only where the documents mostly cite that title.
- Citations are found automatically and some will be missed or misread. An orange provision is a lead to check, not proof of a gap.

### 🕸 Graph Explorer
- Draws loaded provisions and how they cite and incorporate one another, starting from one or more provisions you choose.
- Links lead to whole sections. To draw from a subsection, search for it and choose it as a starting provision.
- Narrow the view by source, by the number of links out from the start (1–4), and by unticking individual provisions. A diagram shows at most 60, nearest first.
- **Use as Research Scope** makes the ticked provisions the current scope.

### 🖼 Your own logo
- Replace `assets/Logo.png` with your image (same file name, PNG) and reload the page. It appears in the upper-left corner of both apps.

### 🏛 CourtListener Integration
- Search by natural-language description (AI extracts structured parameters) or fill in fields manually.
- Filter by court (federal circuits, district courts, state courts), opinion issue date range, and keyword.
- Browse by court or date with no keyword required.
- Results include case name, court, date, and excerpt. Select any subset for download.
- Downloaded opinions are ingested directly into a new or existing knowledge base.
- Displays the exact API query sent to CourtListener for transparency.
- Retrieves up to 1,000 opinions per search.

### 📝 Document Summarizer
- Summarizes any single document into a structured Markdown report.
- Default sections: Document Overview, Parties, Key Facts, Legal Issues, Arguments/Holdings, Dates & Deadlines, Relief/Outcome, Notable Provisions and Risks.
- Fully editable prompt — customize focus and output format.
- Separate model and temperature from the Chat tab.
- Summary output includes model name, temperature, and generation timestamp for auditability.

### ⏰ Automatic Updates
- Schedule recurring **KB re-index** jobs to pick up new documents added to a folder.
- Schedule recurring **CourtListener fetch + ingest** jobs to pull the latest opinions on a topic or from a court.
- Schedule recurring **Refresh Websites + Re-index KB** jobs to keep a knowledge base's trusted websites current.
- Dynamic date windows for CourtListener jobs (e.g., "last 7 days") — the job stays accurate indefinitely without manual updates.
- Three schedule types: daily at a time, weekly on a day/time, or every N hours.
- Run any job immediately on demand.
- Persistent scheduler log at `data/scheduler.log`.

### ⚙️ Settings
- Configurable Ollama server URL and embedding model.
- Separate model and temperature selectors for Chat and Summarizer, both persisted across sessions.
- CourtListener API token storage.
- **LAN mode indicator**: clearly shows whether the application is accessible to the office network, with instructions for enabling it if not.

### 🌐 LAN / Shared Office Use
- Start with `--lan` to serve the full application to any device on the local network — no installation required on client machines.
- The Settings tab displays the shareable URL and confirms LAN mode is active.
- All traffic stays on your private network.

---

## Technology Stack

| Component | Role |
|---|---|
| [Ollama](https://ollama.com) | Local LLM inference — runs AI models entirely on your hardware |
| [LlamaIndex](https://www.llamaindex.ai) | RAG pipeline, document chunking, and retrieval |
| [LanceDB](https://lancedb.com) | Embedded vector database (no separate server required) |
| [LangChain / LangGraph](https://langchain.com) | Agent orchestration and tool use |
| [Gradio](https://gradio.app) | Web UI |
| [LadybugDB](https://ladybugdb.com) | Embedded graph database for the legal knowledge graph |
| [eyecite](https://github.com/freelawproject/eyecite) | Legal citation extraction |
| [pdfplumber](https://github.com/jsvine/pdfplumber) | Footnote-aware PDF extraction |
| [PyMuPDF](https://pymupdf.readthedocs.io) | Fast native-text PDF extraction |
| [Docling](https://github.com/DS4SD/docling) + [EasyOCR](https://github.com/JaidedAI/EasyOCR) | OCR fallback for scanned documents |
| [CourtListener API](https://www.courtlistener.com/api/) | Judicial opinion search and download |

---

## Requirements

- **Python 3.12, 3.13 or 3.14** (uv downloads one if none is installed)
- **[uv](https://docs.astral.sh/uv/)** to install and run the application
- **[Ollama](https://ollama.com/download)** installed and running
- Two Ollama models pulled (see Quick Start below):
  - `nomic-embed-text` — for document embedding
  - `gpt-oss:latest` — for chat and summarization (or any other supported model)
- **Hardware**: 16 GB RAM minimum; 32 GB recommended. Apple Silicon (M1/M2/M3) or an NVIDIA GPU significantly improves response times. The `llama3.3:70b` model requires approximately 43 GB of disk space.

---

## Quick Start

### 0. For Linux users

Ensure that Python's Tkinter module is installed.

```bash
sudo apt install python3-tk
```

### 1. Install Ollama and pull the required models

Download Ollama from [https://ollama.com/download](https://ollama.com/download), install it, then run:

```bash
ollama pull nomic-embed-text
ollama pull gpt-oss:latest
```

> **Tip:** If disk space is limited, `mistral` (4.1 GB) or `llama3.2:3b` (2 GB) can be substituted for `llama3.3:70b`. They are less capable for complex legal work but run on modest hardware.

---

### 2. Clone the repository

```bash
git clone https://github.com/your-org/lexlocal.git
cd lexlocal
```

---

### 3. Install uv

LexLocal uses [uv](https://docs.astral.sh/uv/) to create its Python environment and install its dependencies.

**macOS / Linux:**
```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

**Windows (PowerShell):**
```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Open a new terminal afterwards so that the `uv` command is found.

---

### 4. Install dependencies

From the `lexlocal` folder:

```bash
uv sync
```

This creates the environment in `.venv/` and installs the exact versions recorded in `uv.lock`. It takes several minutes the first time. There is no environment to activate. On macOS and Linux, `./setup.sh` does the same thing.

uv uses a suitable Python already on your machine and downloads one if there is none. If the **Browse** button does not open a folder picker with a downloaded Python, type the folder path instead, or install Python from your operating system or [python.org](https://www.python.org/downloads/), delete `.venv`, and run `uv sync` again.

> **Linux without an NVIDIA GPU:** to replace the default PyTorch with the much smaller CPU-only build:
> ```bash
> uv pip install --reinstall torch==2.12.0 torchvision==0.27.0 --index-url https://download.pytorch.org/whl/cpu
> ```
> Then start the app with `uv run --no-sync app.py`, so that uv leaves the replacement in place.

> **Using pip instead:** `requirements.txt` lists the same locked versions, for `python -m pip install -r requirements.txt` inside a virtual environment you create yourself.

> **Intel Macs:** the locked version of PyTorch is not published for Intel Macs, so this installation requires Apple Silicon.

---

### 5. Run the application

**For personal use (this machine only):**
```bash
uv run app.py
```

**To share with colleagues on the same office network:**
```bash
uv run app.py --lan
```

Then open your browser and go to: **http://localhost:7860**

**To load and browse statutes and regulations**, run the companion app in a second terminal and open **http://localhost:7861**:
```bash
uv run lexgraph/app.py
```

> When running with `--lan`, share your machine's IP address with colleagues. They open `http://<your-ip>:7860` in any browser — no installation required on their end.

---

### 6. First-time setup in the browser

1. Click the **⚙️ Settings** tab and click **Test Connection** to confirm Ollama is reachable.
2. Click the **📚 Knowledge Bases** tab.
3. Enter a name and the path to a folder of documents, then click **Add + Ingest Now**.
4. Once indexing is complete, click the **💬 Chat** tab, check your new knowledge base, and start asking questions.

---

## Optional: CourtListener API Token

A free CourtListener API token significantly raises the number of search results you can retrieve per hour. Register at [https://www.courtlistener.com/register/](https://www.courtlistener.com/register/), then enter your token in the **⚙️ Settings** tab.

---

## Optional: Run as a Service (Auto-Start on Boot)

For a shared office server you want running continuously, configure your OS to manage the application as a service:

**Linux (systemd):**
```ini
# /etc/systemd/system/lexlocal.service
[Unit]
Description=LexLocal Legal AI
After=network.target ollama.service
Wants=ollama.service

[Service]
Type=simple
User=youruser
WorkingDirectory=/path/to/lexlocal
# Run `uv sync` in the folder first, and again after each update
ExecStart=/path/to/lexlocal/.venv/bin/python app.py --lan --port 7860
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable lexlocal
sudo systemctl start lexlocal
```

**macOS (launchd):** See the full Installation Guide in `docs/LexLocal_Installation_Guide.docx`.

**Windows (Task Scheduler):** See the full Installation Guide in `docs/LexLocal_Installation_Guide.docx`.

---

## Documentation

Full documentation is in the `docs/` folder:

| Document | Contents |
|---|---|
| `LexLocal_Installation_Guide.docx` | Step-by-step installation for Windows 11, macOS, and Linux; LAN mode setup; auto-restart configuration; troubleshooting. |
| `LexLocal_User_Guide.docx` | Complete guide to all six application tabs; prompting techniques; CourtListener search; scheduling; tips for legal workflows; glossary. |

---

## Supported Document Types

| Format | Extension |
|---|---|
| PDF (native or scanned) | `.pdf` |
| Microsoft Word | `.docx` |
| Microsoft Excel | `.xlsx` |
| OpenDocument Text | `.odt` |
| Plain Text | `.txt` |
| Markdown | `.md` |
| Statute and regulation XML | `usc_title_*.xml`, `cfr_title_*_part_*.xml` |

---

## Privacy and Data Handling

- **No data leaves your machine.** All AI inference runs through Ollama on your local hardware.
- **No cloud accounts required.** The only optional external service is the CourtListener API, which is a public legal database — no client document content is sent to it.
- **No telemetry.** The application does not call home or collect usage data.
- Documents, embeddings, settings, and knowledge bases are stored in the `data/` directory within the application folder.
- Double-clicking a case in a citation map opens `courtlistener.com` in your browser; LexLocal itself sends nothing to it.
- LexGraph contacts `uscode.house.gov`, `ecfr.gov`, `statutes.capitol.texas.gov` and `tcss.legis.texas.gov` only when you load sources. Double-clicking a node opens that provision's page there in your browser.
- To back up, copy `data/lancedb/` (document index) and `data/ladybug_graph/` (legal graph).

---

## License

This project is licensed under the **MIT License** — see `LICENSE` for details.

> **Note:** [PyMuPDF](https://pymupdf.readthedocs.io/en/latest/about.html#license-and-copyright) is licensed under AGPL-3.0. For internal use within an organization (all users on the same private network), this is generally compatible with typical legal practice deployments. Organizations with specific compliance requirements may wish to obtain a PyMuPDF commercial license or substitute an alternative PDF library.

---

## Contributing

Pull requests are welcome. For significant changes, please open an issue first to discuss what you would like to change.

---

*Built for the attorneys who do the hardest work for the people who need it most.*
