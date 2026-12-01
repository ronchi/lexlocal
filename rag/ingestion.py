"""Document ingestion: Docling for PDFs, LlamaIndex readers for Office docs."""

import json
import re
import statistics
import sys
import threading
import hashlib
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

import lancedb

from llama_index.core import VectorStoreIndex, Document, Settings
from llama_index.core.llms import MockLLM
from llama_index.core.node_parser import SentenceSplitter
from llama_index.core.storage.storage_context import StorageContext
from llama_index.vector_stores.lancedb import LanceDBVectorStore
from llama_index.embeddings.ollama import OllamaEmbedding

sys.path.insert(0, str(Path(__file__).parent.parent))
from config import (
    LANCEDB_DIR, DEFAULT_OLLAMA_BASE, DEFAULT_EMBED_MODEL,
    CHUNK_SIZE, CHUNK_OVERLAP, DATA_DIR, kb_table_name, mark_kb_indexed,
    kb_usc_title,
)
from graph.citations import known_cfr_parts
from rag.citations import chunk_tags
from rag.statutes import is_statute_file, load_statute_sections

# .xml covers only statute source files (see rag/statutes.py)
SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".xlsx", ".odt", ".txt", ".md", ".xml"}

# nomic-embed-text supports up to 8 192 tokens; at ~4 chars/token that is
# ~32 000 chars.  We stay well inside that with a conservative 6 000-char
# ceiling so truncation is only ever triggered by truly pathological chunks
# (e.g. PDFs with base64-encoded blobs or tables with no whitespace).
MAX_EMBED_CHARS = 6_000

# Ollama's default num_ctx for embedding models is 2 048.  We explicitly
# request the full 8 192-token window so normal-sized chunks never hit the
# 400 "input length exceeds content length" error.
EMBED_NUM_CTX = 8_192

# File logger — always writes to data/ingestion.log regardless of UI state
_log_file = DATA_DIR / "ingestion.log"
_file_handler = logging.FileHandler(_log_file, encoding="utf-8")
_file_handler.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%Y-%m-%d %H:%M:%S"))
logger = logging.getLogger("atj.ingestion")
logger.setLevel(logging.DEBUG)
logger.addHandler(_file_handler)
# Also echo to stderr so `uv run app.py` terminal shows progress
_stderr_handler = logging.StreamHandler()
_stderr_handler.setFormatter(logging.Formatter("%(message)s"))
logger.addHandler(_stderr_handler)


def _file_hash(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


# Minimum character yield from PyMuPDF before we consider a page "text-bearing"
_PYMUPDF_MIN_CHARS_PER_PAGE = 50


def _extract_pdf_native(path: Path) -> str:
    """
    Use PyMuPDF (fitz) to extract the embedded text layer from a PDF.
    Returns empty string if the PDF has no usable text layer (i.e. it is a scan).
    This is instantaneous and lossless for native-text PDFs.
    """
    import fitz  # PyMuPDF
    doc = fitz.open(str(path))
    pages_text: list[str] = []
    for page in doc:
        pages_text.append(page.get_text())
    doc.close()
    full_text = "\n".join(pages_text)
    # Heuristic: if the average chars-per-page is below threshold, treat as scan
    avg = len(full_text) / max(len(pages_text), 1)
    return full_text if avg >= _PYMUPDF_MIN_CHARS_PER_PAGE else ""


def _extract_pdf_easyocr(path: Path, log: callable) -> str:
    """
    OCR a scanned PDF using EasyOCR (better accuracy than RapidOCR for legal docs).
    Converts each page to an image then passes it to EasyOCR.
    """
    import fitz
    import easyocr
    import numpy as np

    log("    Using EasyOCR (scanned PDF detected) — this is slower, please wait…")
    reader = easyocr.Reader(["en"], gpu=False, verbose=False)

    doc = fitz.open(str(path))
    all_text: list[str] = []
    for page_num, page in enumerate(doc, 1):
        # Render at 200 DPI for a good OCR resolution without huge memory use
        mat = fitz.Matrix(200 / 72, 200 / 72)
        pix = page.get_pixmap(matrix=mat, colorspace=fitz.csRGB)
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w, 3)
        results = reader.readtext(img, detail=0, paragraph=True)
        page_text = "\n".join(results)
        if page_text.strip():
            all_text.append(f"[Page {page_num}]\n{page_text}")
        else:
            log(f"    ⚠ Page {page_num}: EasyOCR also returned no text.")
    doc.close()
    return "\n\n".join(all_text)


# ── Footnote-aware extraction (pdfplumber) ────────────────────────────────────

# A word is footnote text when it starts in the bottom 20 % of the page AND its
# font is no more than 80 % of the page's median font size.
_FOOTNOTE_ZONE = 0.80
_FOOTNOTE_SIZE_RATIO = 0.80
# Re-extract with pdfplumber when at least this share of pages has footnotes
_FOOTNOTE_PAGE_SHARE = 0.10


def _has_footnote_candidates(path: Path) -> bool:
    """
    Cheap PyMuPDF pre-check using the same position/size rule.  pdfplumber is
    many times slower, so it only runs on PDFs that could plausibly qualify.
    """
    import fitz
    with fitz.open(str(path)) as doc:
        hits, total = 0, len(doc)
        for page in doc:
            spans = [
                s
                for block in page.get_text("dict")["blocks"]
                for line in block.get("lines", [])
                for s in line["spans"]
                if s["text"].strip()
            ]
            if not spans:
                continue
            sizes = [s["size"] for s in spans for _ in s["text"].split()]
            limit = statistics.median(sizes) * _FOOTNOTE_SIZE_RATIO
            zone = page.rect.height * _FOOTNOTE_ZONE
            if any(s["bbox"][1] >= zone and s["size"] <= limit for s in spans):
                hits += 1
    return total > 0 and hits / total >= _FOOTNOTE_PAGE_SHARE


def _split_page_words(page) -> tuple[list[dict], list[dict]]:
    """Return (body_words, footnote_words) for one pdfplumber page."""
    words = page.extract_words(
        keep_blank_chars=False, use_text_flow=True, extra_attrs=["size"],
    )
    sizes = [w["size"] for w in words if w.get("size")]
    if not sizes:
        return words, []
    average = sum(sizes) / len(sizes)
    limit = statistics.median(sizes) * _FOOTNOTE_SIZE_RATIO
    zone = page.height * _FOOTNOTE_ZONE
    body, notes = [], []
    for w in words:
        is_note = w["top"] >= zone and (w.get("size") or average) <= limit
        (notes if is_note else body).append(w)
    return body, notes


def _words_to_text(words: list[dict]) -> str:
    """Join words in reading order, breaking lines where the baseline moves."""
    lines: list[list[str]] = []
    last = None
    for w in words:
        # Vertical overlap keeps superscript footnote markers on their line
        if last is None or w["top"] >= last["bottom"] - 1 or w["bottom"] <= last["top"] + 1:
            lines.append([])
        lines[-1].append(w["text"])
        last = w
    return "\n".join(" ".join(line) for line in lines)


def _count_footnote_pages(path: Path) -> tuple[int, int]:
    """Return (pages_with_footnotes, total_pages) as seen by pdfplumber."""
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        hits = 0
        for page in pdf.pages:
            if _split_page_words(page)[1]:
                hits += 1
            page.close()  # release the per-page cache on long documents
        return hits, len(pdf.pages)


def _extract_pdf_pdfplumber(path: Path) -> str:
    """
    Page-by-page extraction that separates footnotes from the main body and
    appends them under a "--- Footnotes ---" separator on each page.
    """
    import pdfplumber
    pages: list[str] = []
    with pdfplumber.open(path) as pdf:
        for page_num, page in enumerate(pdf.pages, 1):
            body, notes = _split_page_words(page)
            parts = [f"[Page {page_num}]", _words_to_text(body)]
            if notes:
                parts += ["--- Footnotes ---", _words_to_text(notes)]
            pages.append("\n".join(parts))
            page.close()
    return "\n\n".join(pages)


def _extract_pdf_docling(path: Path) -> str:
    """
    Use Docling as the primary structured-extraction path (handles tables,
    headings, multi-column layouts). Falls back gracefully if OCR returns empty.
    """
    from docling.document_converter import DocumentConverter
    converter = DocumentConverter()
    result = converter.convert(str(path))
    return result.document.export_to_markdown()


def _load_pdf(path: Path, log: callable) -> str:
    """
    Staged PDF extraction:
      1. PyMuPDF  — instant; works for any PDF with an embedded text layer.
         If footnotes appear on ≥10 % of pages, pdfplumber re-extracts the
         file so footnotes are separated and labelled.
      2. Docling   — structured extraction with RapidOCR for scans.
      3. EasyOCR  — higher-accuracy OCR fallback when Docling yields nothing.

    Pre-flight: if the file header looks like JSON (CourtListener opinion API
    response saved with a .pdf extension), extract plain_text from it directly.
    """
    import json as _json

    # Pre-flight: detect JSON-disguised-as-PDF (CourtListener API responses)
    try:
        head = path.read_bytes()[:20]
        if head.lstrip()[:1] == b"{":
            raw = _json.loads(path.read_text(encoding="utf-8", errors="replace"))
            text = (raw.get("plain_text") or "").strip()
            if not text:
                # Try HTML fields
                html = (
                    raw.get("html_with_citations")
                    or raw.get("html_lawbox")
                    or raw.get("html")
                    or ""
                ).strip()
                if html:
                    import re as _re
                    text = _re.sub(r"<[^>]+>", " ", html).strip()
            if text:
                log("    ✓ Extracted plain text from CourtListener JSON response.")
                return text
            log("    ⚠ File is a CourtListener JSON response with no usable text.")
            return ""
    except Exception:
        pass  # Not JSON — proceed with normal PDF extraction

    # Stage 1: native text layer
    text = _extract_pdf_native(path)
    if text.strip():
        try:
            if _has_footnote_candidates(path):
                hits, total = _count_footnote_pages(path)
                if total and hits / total >= _FOOTNOTE_PAGE_SHARE:
                    log(f"    Footnotes on {hits}/{total} page(s) — using pdfplumber…")
                    detailed = _extract_pdf_pdfplumber(path)
                    if detailed.strip():
                        log("    ✓ Footnote-aware extraction succeeded.")
                        return detailed
        except Exception as exc:
            log(f"    ⚠ Footnote extraction failed ({exc}); using PyMuPDF text.")
        log(f"    ✓ Native text layer found (PyMuPDF).")
        return text

    # Stage 2: Docling (handles tables/structure; uses RapidOCR internally)
    log("    No native text layer — trying Docling structured extraction…")
    try:
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            text = _extract_pdf_docling(path)
        if text.strip():
            log("    ✓ Docling extraction succeeded.")
            return text
        log("    ⚠ Docling returned empty (RapidOCR likely failed).")
    except Exception as exc:
        log(f"    ⚠ Docling error: {exc}")

    # Stage 3: EasyOCR — better accuracy for low-quality / unusual scans
    log("    Falling back to EasyOCR…")
    try:
        text = _extract_pdf_easyocr(path, log)
        if text.strip():
            log("    ✓ EasyOCR extraction succeeded.")
            return text
        log("    ✗ EasyOCR also returned empty — document may be unreadable.")
    except Exception as exc:
        log(f"    ✗ EasyOCR error: {exc}")

    return ""


# ── Word documents ────────────────────────────────────────────────────────────

def _docx_paragraph_text(p_element) -> str:
    """
    Text of one <w:p>, as it reads with all tracked changes accepted: runs
    inside <w:ins> are included; deleted and moved-away runs are skipped.
    Footnote and endnote references become [^n] / [^en] markers.
    """
    from docx.oxml.ns import qn
    skip = {
        qn("w:del"), qn("w:moveFrom"),
        "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback",
    }
    out: list[str] = []

    def walk(element) -> None:
        for child in element:
            tag = child.tag
            if tag in skip:
                continue
            if tag == qn("w:t"):
                out.append(child.text or "")
            elif tag == qn("w:tab") and element.tag == qn("w:r"):
                out.append("\t")
            elif tag in (qn("w:br"), qn("w:cr")):
                out.append("\n")
            elif tag == qn("w:noBreakHyphen"):
                out.append("-")
            elif tag == qn("w:footnoteReference"):
                out.append(f"[^{child.get(qn('w:id'))}]")
            elif tag == qn("w:endnoteReference"):
                out.append(f"[^e{child.get(qn('w:id'))}]")
            else:
                walk(child)

    walk(p_element)
    return "".join(out)


def _docx_notes(doc, kind: str) -> list[str]:
    """Return formatted footnotes or endnotes (*kind* is 'footnote'/'endnote')."""
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.oxml import parse_xml
    from docx.oxml.ns import qn

    reltype = RT.FOOTNOTES if kind == "footnote" else RT.ENDNOTES
    prefix = "" if kind == "footnote" else "e"
    notes: list[str] = []
    for rel in doc.part.rels.values():
        if rel.reltype != reltype or rel.is_external:
            continue
        root = parse_xml(rel.target_part.blob)
        for note in root.findall(qn(f"w:{kind}")):
            # Word stores separator lines as typed pseudo-notes; skip them
            if note.get(qn("w:type")) not in (None, "normal"):
                continue
            text = " ".join(
                t for t in (
                    _docx_paragraph_text(p).strip()
                    for p in note.iter(qn("w:p"))
                ) if t
            )
            if text:
                notes.append(f"[^{prefix}{note.get(qn('w:id'))}] {text}")
    return notes


def _load_docx(path: Path) -> str:
    from docx import Document as DocxDoc
    doc = DocxDoc(str(path))
    lines: list[str] = []
    for p in doc.paragraphs:
        text = _docx_paragraph_text(p._p)
        if not text.strip():
            continue
        style = (p.style.name if p.style is not None else "") or ""
        heading = re.match(r"Heading (\d)", style)
        if heading:
            text = "#" * min(int(heading.group(1)), 3) + " " + text.strip()
        elif style == "Title":
            text = "# " + text.strip()
        lines.append(text)
    for kind, label in (("footnote", "Footnotes"), ("endnote", "Endnotes")):
        notes = _docx_notes(doc, kind)
        if notes:
            lines += [f"\n--- {label} ---", *notes]
    return "\n".join(lines)


# ── Markdown ──────────────────────────────────────────────────────────────────

# Metadata keys added to Markdown chunks
MD_METADATA_KEYS = ("section_heading", "internal_links", "external_links")
# provision_id: the section a statute chunk is the text of.  provision_ids: the
# provisions any other chunk cites, as a JSON list (see rag/citations.py).
PROVISION_METADATA_KEYS = ("provision_id", "provision_ids")
CHUNK_METADATA_KEYS = MD_METADATA_KEYS + PROVISION_METADATA_KEYS

_WIKILINK_RE = re.compile(r"\[\[([^\[\]\n|]+)(?:\|[^\[\]\n]*)?\]\]")


def _load_markdown_sections(path: Path) -> list[tuple[str, str]]:
    """
    Split a Markdown file at its headings.  Returns [(section_heading, text)].
    Fenced code blocks are removed.  A heading with no body of its own is kept
    with the section that follows it.
    """
    from markdown_it import MarkdownIt

    source = path.read_text(encoding="utf-8", errors="replace")
    lines = source.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    tokens = MarkdownIt("commonmark").parse("\n".join(lines))

    # Blank the lines rather than delete them so heading positions still match
    for tok in tokens:
        if tok.type == "fence" and tok.map:
            start, end = tok.map
            for i in range(start, min(end, len(lines))):
                lines[i] = ""

    headings = [
        (tok.map[0], tok.map[1], tokens[i + 1].content.strip())
        for i, tok in enumerate(tokens)
        if tok.type == "heading_open" and tok.map and tok.level == 0
    ]

    sections: list[tuple[str, str]] = []
    first = headings[0][0] if headings else len(lines)
    pending = "\n".join(lines[:first]).strip()
    if headings:
        for n, (start, body_start, title) in enumerate(headings):
            end = headings[n + 1][0] if n + 1 < len(headings) else len(lines)
            if pending and not sections and not pending.startswith("#"):
                sections.append(("", pending))
                pending = ""
            chunk = "\n".join(lines[start:end]).strip()
            text = f"{pending}\n\n{chunk}".strip()
            has_body = any(l.strip() for l in lines[body_start:end])
            if has_body or n + 1 == len(headings):
                sections.append((title, text))
                pending = ""
            else:
                pending = text
    elif pending:
        sections.append(("", pending))
    return sections


def _markdown_links(text: str) -> tuple[list[str], list[str]]:
    """Return (internal_links, external_links) found in a piece of Markdown."""
    from markdown_it import MarkdownIt

    internal: list[str] = []
    external: list[str] = []
    for tok in MarkdownIt("commonmark").parse(text):
        if tok.type != "inline":
            continue
        for child in tok.children or []:
            if child.type == "link_open":
                href = str(child.attrGet("href") or "")
                if re.match(r"(?i)^([a-z][a-z0-9+.\-]*:|//)", href):
                    external.append(href)
                elif href:
                    internal.append(href)
        # Wikilinks are not CommonMark; scan text with code spans excluded
        plain = "".join(
            c.content for c in tok.children or [] if c.type == "text"
        )
        internal.extend(m.strip() for m in _WIKILINK_RE.findall(plain))
    return list(dict.fromkeys(internal)), list(dict.fromkeys(external))


def _load_office_doc(path: Path) -> str:
    """Extract text from DOCX, XLSX, ODT, TXT and Markdown."""
    suffix = path.suffix.lower()
    if suffix == ".docx":
        return _load_docx(path)
    if suffix == ".xlsx":
        import openpyxl
        wb = openpyxl.load_workbook(str(path), data_only=True)
        lines = []
        for sheet in wb.worksheets:
            lines.append(f"# Sheet: {sheet.title}")
            for row in sheet.iter_rows(values_only=True):
                row_text = "\t".join(str(c) if c is not None else "" for c in row)
                if row_text.strip():
                    lines.append(row_text)
        return "\n".join(lines)
    if suffix == ".odt":
        from odf.opendocument import load as odf_load
        from odf.text import P
        from odf import teletype
        doc = odf_load(str(path))
        texts = [teletype.extractText(p) for p in doc.getElementsByType(P)]
        return "\n".join(t for t in texts if t.strip())
    if suffix == ".md":
        return "\n\n".join(text for _, text in _load_markdown_sections(path))
    if suffix == ".txt":
        return path.read_text(errors="replace")
    if suffix == ".xml" and is_statute_file(path):
        return "\n\n".join(text for _, text in load_statute_sections(path))
    return ""


# ── Delta-indexing helpers ────────────────────────────────────────────────────

def _read_existing_index(db, table_name: str) -> dict[str, tuple[str, list[str]]]:
    """
    Read the existing LanceDB table and return a map:
        { filename: (file_hash, [node_id, ...]) }

    This is used to decide which files are new, changed, or unchanged.
    Returns an empty dict when the table does not exist or cannot be read.
    """
    try:
        if table_name not in db.table_names():
            return {}
        tbl = db.open_table(table_name)
        df = tbl.to_pandas()
        if df.empty:
            return {}

        result: dict[str, tuple[str, list[str]]] = {}
        for _, row in df.iterrows():
            raw = row.get("metadata", {})
            if isinstance(raw, str):
                try:
                    meta = json.loads(raw)
                except Exception:
                    continue
            elif isinstance(raw, dict):
                meta = raw
            else:
                continue

            fname = meta.get("filename")
            fhash = meta.get("file_hash", "")
            node_id = str(row.get("id", ""))
            if fname:
                if fname not in result:
                    result[fname] = (fhash, [])
                result[fname][1].append(node_id)
        return result
    except Exception as exc:
        logger.warning(f"Could not read existing index for delta check: {exc}")
        return {}


def _delete_nodes_for_files(
    db,
    table_name: str,
    filenames: set[str],
    log: Callable[[str], None],
) -> int:
    """
    Delete all LanceDB rows whose metadata.filename is in *filenames*.
    Deletion is done by collecting the node IDs first, then issuing a single
    SQL-style DELETE on the `id` column — which is always a plain string column
    regardless of how metadata is stored (struct vs JSON string).

    Returns the count of rows removed.
    """
    if not filenames or table_name not in db.table_names():
        return 0
    try:
        tbl = db.open_table(table_name)
        df = tbl.to_pandas()
        if df.empty:
            return 0

        ids_to_delete: list[str] = []
        for _, row in df.iterrows():
            raw = row.get("metadata", {})
            if isinstance(raw, str):
                try:
                    meta = json.loads(raw)
                except Exception:
                    continue
            elif isinstance(raw, dict):
                meta = raw
            else:
                continue
            if meta.get("filename") in filenames:
                ids_to_delete.append(str(row.get("id", "")))

        if not ids_to_delete:
            return 0

        id_csv = ", ".join(f"'{i}'" for i in ids_to_delete)
        tbl.delete(f"id IN ({id_csv})")
        log(
            f"   Pruned {len(ids_to_delete)} old vector(s) "
            f"for {len(filenames)} file(s)."
        )
        return len(ids_to_delete)
    except Exception as exc:
        log(f"   ⚠ Could not prune old vectors (will continue): {exc}")
        logger.exception("Vector deletion failed:")
        return 0


def _apply_chunk_metadata(
    db, table_name: str, nodes: list, log, default_usc_title: str = "",
) -> None:
    """
    Give every chunk the same Markdown and provision metadata fields.

    LanceDB fixes the metadata schema when a table is created.  New tables get
    all the fields on every row (empty where they do not apply).  Tables built
    by earlier versions lack some, and appending extra fields would fail, so
    those are left off until the KB is fully re-indexed.
    """
    fields = None
    if table_name in db.table_names():
        schema = db.open_table(table_name).schema
        fields = {f.name for f in schema.field("metadata").type}
    markdown_ok = fields is None or set(MD_METADATA_KEYS) <= fields
    provisions_ok = fields is None or set(PROVISION_METADATA_KEYS) <= fields
    known = known_cfr_parts() if provisions_ok else {}

    skipped_markdown = False
    for node in nodes:
        is_markdown = node.metadata.get("filename", "").lower().endswith(".md")
        text = node.get_content(metadata_mode="none")
        if markdown_ok:
            internal, external = _markdown_links(text) if is_markdown else ([], [])
            node.metadata.setdefault("section_heading", "")
            node.metadata["internal_links"] = "; ".join(internal)
            node.metadata["external_links"] = "; ".join(external)
        else:
            skipped_markdown = skipped_markdown or is_markdown
            for key in MD_METADATA_KEYS:
                node.metadata.pop(key, None)
        if provisions_ok:
            own = node.metadata.setdefault("provision_id", "")
            # A statute chunk counts only as its own provision, not as those it cites
            node.metadata["provision_ids"] = (
                "[]" if own else chunk_tags(text, known, default_usc_title))
        else:
            for key in PROVISION_METADATA_KEYS:
                node.metadata.pop(key, None)
        node.excluded_embed_metadata_keys = list(CHUNK_METADATA_KEYS)
        node.excluded_llm_metadata_keys = list(CHUNK_METADATA_KEYS)

    if skipped_markdown:
        log("   ⚠ This KB was indexed by an earlier version: Markdown heading/link "
            "metadata is not stored until you run a full re-index.")
    if not provisions_ok:
        log("   ⚠ This KB was indexed by an earlier version: its chunks are not "
            "tagged with provision ids, so a research scope will not match them "
            "until you use Re-index Citations on the Chat tab.")


# ── Citation re-tagging ───────────────────────────────────────────────────────

# Held while a knowledge base's table is being written, so that re-tagging never
# overwrites chunks that an ingestion (manual or scheduled) is adding
_table_locks: dict[str, threading.Lock] = {}
_table_locks_guard = threading.Lock()


def _table_lock(kb_name: str) -> threading.Lock:
    with _table_locks_guard:
        return _table_locks.setdefault(kb_table_name(kb_name), threading.Lock())


def _retag_node_content(raw: str, own: str, tags: str) -> str:
    """
    Update the copy of the metadata that LlamaIndex rebuilds retrieved chunks
    from, keeping the tags out of what is embedded or shown to the model.
    """
    if not raw:
        return raw
    node = json.loads(raw)
    node.setdefault("metadata", {}).update(provision_id=own, provision_ids=tags)
    for key in ("excluded_embed_metadata_keys", "excluded_llm_metadata_keys"):
        node[key] = list(dict.fromkeys(
            [*(node.get(key) or []), *PROVISION_METADATA_KEYS]))
    return json.dumps(node)


def retag_citations(
    kb_name: str, progress_cb: Callable[[str], None] | None = None,
) -> int:
    """
    Re-run citation extraction over every chunk of a knowledge base and store the
    result, adding the tag fields to tables built by earlier versions.  Text and
    vectors are copied unchanged; nothing is re-embedded.  The table is replaced
    in one step, and LanceDB keeps the previous version.

    Returns the number of chunks tagged.
    """
    import pyarrow as pa

    def log(msg: str) -> None:
        logger.info(msg)
        if progress_cb:
            progress_cb(msg)

    lock = _table_lock(kb_name)
    if not lock.acquire(blocking=False):
        raise RuntimeError(f"'{kb_name}' is being indexed. Try again when it finishes.")
    try:
        db = lancedb.connect(LANCEDB_DIR)
        table_name = kb_table_name(kb_name)
        if table_name not in db.table_names():
            raise ValueError(f"'{kb_name}' has not been indexed yet.")
        table = db.open_table(table_name)
        version = table.version
        data = table.to_arrow()
        if not data.num_rows:
            return 0

        meta_at = data.schema.get_field_index("metadata")
        known = known_cfr_parts()
        default_title = kb_usc_title(kb_name)
        if default_title:
            log(f"{kb_name}: lists with no title are read as Title {default_title}")
        batches = []
        done = 0
        for batch in data.to_batches(max_chunksize=2_000):
            struct = batch.column(meta_at)
            columns = dict(zip([f.name for f in struct.type], struct.flatten()))
            texts = batch.column(data.schema.get_field_index("text")).to_pylist()
            empty = [""] * batch.num_rows
            owns = (
                columns["provision_id"].to_pylist()
                if "provision_id" in columns else empty
            )
            owns = [own or "" for own in owns]
            tags = [
                "[]" if own else chunk_tags(text or "", known, default_title)
                for own, text in zip(owns, texts)
            ]
            updated = {
                "provision_id": pa.array(owns, pa.string()),
                "provision_ids": pa.array(tags, pa.string()),
            }
            if "_node_content" in columns:
                updated["_node_content"] = pa.array([
                    _retag_node_content(raw, own, tag) for raw, own, tag in
                    zip(columns["_node_content"].to_pylist(), owns, tags)
                ], columns["_node_content"].type)

            # New fields go where ingestion puts them: before LlamaIndex's own
            names = list(columns)
            at = names.index("_node_content") if "_node_content" in names else len(names)
            added = [n for n in PROVISION_METADATA_KEYS if n not in columns]
            names[at:at] = added
            columns.update(updated)
            new_struct = pa.StructArray.from_arrays(
                [columns[n] for n in names], names=names, mask=struct.is_null(),
            )
            arrays = list(batch.columns)
            arrays[meta_at] = new_struct
            batches.append(pa.RecordBatch.from_arrays(arrays, names=batch.schema.names))
            done += batch.num_rows
            log(f"{kb_name}: read citations from {done:,} of {data.num_rows:,} chunks")

        new_data = pa.Table.from_batches(batches)
        new_data = new_data.replace_schema_metadata(data.schema.metadata)
        if db.open_table(table_name).version != version:
            raise RuntimeError(
                f"'{kb_name}' changed while its citations were being read; "
                "nothing was written. Try again."
            )
        log(f"{kb_name}: saving…")
        db.create_table(table_name, new_data, mode="overwrite")
        return new_data.num_rows
    finally:
        lock.release()


# ── Main entry point ──────────────────────────────────────────────────────────

def ingest_folder(
    kb_name: str,
    folder: str,
    embed_model: str = DEFAULT_EMBED_MODEL,
    ollama_base: str = DEFAULT_OLLAMA_BASE,
    progress_cb: Callable[[str], None] | None = None,
    force_full: bool = False,
    extensions: set[str] | None = None,
) -> int:
    """Run _ingest_folder() while holding the knowledge base's write lock."""
    with _table_lock(kb_name):
        return _ingest_folder(
            kb_name, folder, embed_model, ollama_base, progress_cb,
            force_full, extensions,
        )


def _ingest_folder(
    kb_name: str,
    folder: str,
    embed_model: str = DEFAULT_EMBED_MODEL,
    ollama_base: str = DEFAULT_OLLAMA_BASE,
    progress_cb: Callable[[str], None] | None = None,
    force_full: bool = False,
    extensions: set[str] | None = None,
) -> int:
    """
    Ingest all supported documents in *folder* into a LanceDB table for *kb_name*.

    Delta / incremental mode (default, force_full=False)
    ────────────────────────────────────────────────────
    • Unchanged files (SHA-256 hash identical to stored value) are skipped.
    • Changed files have their old vectors pruned and are re-embedded.
    • New files are embedded and appended to the existing table.
    • Files present in the index but removed from the folder are pruned.
    • If nothing changed the function returns immediately — no embedding work.

    Full rebuild mode (force_full=True)
    ────────────────────────────────────
    Drops the LanceDB table and re-indexes every file from scratch.
    Use this when you switch embedding models or need a guaranteed clean state.

    File-type filter
    ────────────────
    *extensions* limits which file types are (re-)indexed; None means all
    supported types.  Already-indexed files of an unselected type are left in
    the index as they are; only files gone from the folder are pruned.

    Returns the total number of documents now indexed in the KB
    (unchanged + newly indexed).
    """
    start_time = time.monotonic()

    def log(msg: str) -> None:
        logger.info(msg)
        if progress_cb:
            progress_cb(msg)

    mode_label = "FULL REBUILD" if force_full else "incremental"
    log(f"=== Ingestion started [{mode_label}]: KB='{kb_name}' folder='{folder}' ===")

    folder_path = Path(folder)
    if not folder_path.exists():
        msg = f"✗ Folder not found: {folder}"
        log(msg)
        raise FileNotFoundError(msg)

    selected = (
        SUPPORTED_EXTENSIONS if extensions is None
        else SUPPORTED_EXTENSIONS & {e.lower() for e in extensions}
    )
    supported_files = sorted(
        f for f in folder_path.rglob("*")
        if f.is_file() and f.suffix.lower() in SUPPORTED_EXTENSIONS
        and (f.suffix.lower() != ".xml" or is_statute_file(f))
    )
    all_files = [f for f in supported_files if f.suffix.lower() in selected]
    if selected != SUPPORTED_EXTENSIONS:
        log(f"File-type filter: {', '.join(sorted(selected)) or '(none)'}")
    if not all_files:
        msg = f"✗ No supported documents found in {folder}"
        log(msg)
        raise ValueError(msg)

    log(f"Found {len(all_files)} file(s) in folder.")

    # ── Connect to LanceDB and inspect the existing index ─────────────────────
    db = lancedb.connect(LANCEDB_DIR)
    table_name = kb_table_name(kb_name)

    if force_full:
        try:
            db.drop_table(table_name)
            log(f"Force-full: dropped existing table '{table_name}'.")
        except Exception:
            pass
        existing_index: dict[str, tuple[str, list[str]]] = {}
    else:
        existing_index = _read_existing_index(db, table_name)
        if existing_index:
            log(f"Existing index: {len(existing_index)} document(s) already indexed.")

    # ── Delta analysis ─────────────────────────────────────────────────────────
    # Keys are *relative paths* from the KB folder root (e.g. "exhibits/cover.pdf")
    # rather than bare filenames.  This avoids false cache-hits when two files in
    # different sub-folders share the same name (e.g. motions/cover.pdf and
    # exhibits/cover.pdf would both have been keyed as "cover.pdf" before).
    # Built from every supported file, so that filtering a type out never counts
    # as deleting it.
    folder_rel_paths = {
        str(f.relative_to(folder_path)) for f in supported_files
    }
    file_hashes = {
        str(f.relative_to(folder_path)): _file_hash(f) for f in all_files
    }

    unchanged_names: set[str] = set()
    changed_files:   list[Path] = []
    new_files:       list[Path] = []

    for fp in all_files:
        rel   = str(fp.relative_to(folder_path))
        fhash = file_hashes[rel]
        if rel in existing_index:
            stored_hash, _ = existing_index[rel]
            if stored_hash == fhash:
                unchanged_names.add(rel)
            else:
                changed_files.append(fp)
        else:
            new_files.append(fp)

    # Files that were previously indexed but are no longer in the folder
    deleted_names: set[str] = {
        rel for rel in existing_index if rel not in folder_rel_paths
    }

    files_to_process = new_files + changed_files

    # Indexed files still on disk but excluded by the filter stay in the KB
    kept_names: set[str] = {
        rel for rel in existing_index
        if rel in folder_rel_paths and rel not in file_hashes
    }

    log(
        f"Delta: {len(new_files)} new  |  {len(changed_files)} changed  |  "
        f"{len(unchanged_names)} unchanged  |  {len(deleted_names)} removed"
    )

    # ── Early exit when nothing has changed ───────────────────────────────────
    if not files_to_process and not deleted_names:
        total_docs = len(unchanged_names) + len(kept_names)
        log(f"\n✓ Nothing to do — all {total_docs} document(s) are already up to date.")
        mark_kb_indexed(kb_name, total_docs)
        log("=== Ingestion complete (no changes) ===")
        return total_docs

    # ── Prune vectors for changed + deleted files ──────────────────────────────
    to_prune = {str(f.relative_to(folder_path)) for f in changed_files} | deleted_names
    if to_prune:
        log(f"\n── Pruning old vectors for {len(to_prune)} file(s)…")
        _delete_nodes_for_files(db, table_name, to_prune, log)

    if not files_to_process:
        # Only deletions — nothing left to embed
        total_docs = len(unchanged_names) + len(kept_names)
        log(f"\n✓ Done — pruned {len(deleted_names)} removed file(s). "
            f"{total_docs} document(s) remain in KB.")
        mark_kb_indexed(kb_name, total_docs)
        log("=== Ingestion complete ===")
        return total_docs

    # ── Initialise embedding model ─────────────────────────────────────────────
    log("\nInitialising embedding model…")
    try:
        embedding = OllamaEmbedding(
            model_name=embed_model,
            base_url=ollama_base,
            # Explicitly request the full context window so Ollama doesn't
            # fall back to its default 2 048-token limit and return HTTP 400.
            ollama_additional_kwargs={"options": {"num_ctx": EMBED_NUM_CTX}},
        )
        Settings.embed_model = embedding
        Settings.llm = MockLLM()  # silences "LLM explicitly disabled" warning; never called
    except Exception as exc:
        log(f"✗ Could not initialise embedding model '{embed_model}': {exc}")
        raise

    splitter = SentenceSplitter(chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP)

    # Choose the LanceDB write mode based on whether the table already exists
    # at this point in execution (i.e. after any pruning has been done):
    #
    #   "overwrite" — table does not exist yet (new KB, or force_full dropped it).
    #                 LanceDB creates the table from scratch.
    #   "append"    — table exists with unchanged vectors still in it; we are
    #                 adding new/updated chunks alongside them.
    #
    # Using "append" on a non-existent table is what caused the
    # "Table … doesn't exist, mode must be 'create' or 'overwrite'" error.
    lancedb_mode = "append" if table_name in db.table_names() else "overwrite"
    log(f"   LanceDB write mode: {lancedb_mode}")

    vector_store = LanceDBVectorStore(
        uri=LANCEDB_DIR, table_name=table_name, mode=lancedb_mode,
    )
    storage_ctx = StorageContext.from_defaults(vector_store=vector_store)

    # ── Phase 1: Extract text ──────────────────────────────────────────────────
    log(f"\n── Phase 1: Extracting text from {len(files_to_process)} file(s)…")
    documents: list[Document] = []
    errors:    list[str]      = []
    extracted_files = 0

    for i, file_path in enumerate(files_to_process, 1):
        rel  = str(file_path.relative_to(folder_path))
        tag  = "NEW" if file_path in new_files else "CHANGED"
        pct  = int(i / len(files_to_process) * 100)
        elapsed   = time.monotonic() - start_time
        rate      = i / elapsed if elapsed > 0 else 0
        remaining = (len(files_to_process) - i) / rate if rate > 0 else 0
        eta = f"~{int(remaining)}s remaining" if rate > 0 and remaining > 5 else ""
        log(f"[{i}/{len(files_to_process)} {pct}%] [{tag}] {rel}  {eta}")

        file_start = time.monotonic()
        try:
            suffix = file_path.suffix.lower()
            sections: list[tuple[str, str]] | None = None
            statutes: list[tuple[str, str]] | None = None
            if suffix == ".xml":
                statutes = load_statute_sections(file_path)
                text = "\n\n".join(t for _, t in statutes)
            elif suffix == ".pdf":
                text = _load_pdf(file_path, log)
            elif suffix == ".md":
                sections = _load_markdown_sections(file_path)
                text = "\n\n".join(t for _, t in sections)
            else:
                text = _load_office_doc(file_path)

            file_secs = time.monotonic() - file_start
            if not text.strip():
                msg = f"  ⚠ No text extracted from {rel} — skipping."
                log(msg)
                errors.append(msg)
                continue

            log(f"  ✓ Extracted {len(text.split()):,} words in {file_secs:.1f}s")

            base_meta = {
                "source":    str(file_path),
                "filename":  rel,            # relative path — unambiguous across sub-folders
                "kb_name":   kb_name,
                "file_hash": file_hashes[rel],
            }
            # Markdown becomes one Document per section so each chunk can carry
            # its heading, and a statute file one per provision so each chunk can
            # carry its id; every other type is a single Document.
            if statutes is not None:
                pieces = [({"provision_id": pid}, t) for pid, t in statutes]
            elif sections is not None:
                pieces = [({"section_heading": h}, t) for h, t in sections]
            else:
                pieces = [({}, text)]
            for extra, part in pieces:
                documents.append(Document(
                    text=part,
                    metadata={**base_meta, **extra},
                    excluded_embed_metadata_keys=list(CHUNK_METADATA_KEYS),
                    excluded_llm_metadata_keys=list(CHUNK_METADATA_KEYS),
                ))
            extracted_files += 1
        except Exception as exc:
            file_secs = time.monotonic() - file_start
            msg = f"  ✗ Error on {rel} ({file_secs:.1f}s): {exc}"
            log(msg)
            errors.append(msg)
            logger.exception(f"Full traceback for {rel}:")

    if not documents:
        msg = "✗ No documents could be extracted. Check the log file for details."
        log(msg)
        log(f"Log file: {_log_file}")
        raise ValueError(msg)

    # ── Phase 2: Chunk ─────────────────────────────────────────────────────────
    log(f"\n── Phase 2: Chunking {extracted_files} document(s)…")
    nodes = splitter.get_nodes_from_documents(documents, show_progress=False)
    _apply_chunk_metadata(
        db, table_name, nodes, log, kb_usc_title(kb_name))
    total_chunks = len(nodes)
    log(f"   {total_chunks} chunks created (chunk_size={CHUNK_SIZE}, overlap={CHUNK_OVERLAP})")

    # ── Phase 3: Embed ─────────────────────────────────────────────────────────
    log(f"\n── Phase 3: Embedding {total_chunks} chunks via '{embed_model}'…")
    log("   (progress updates every batch; pace depends on your hardware)")

    EMBED_BATCH   = 8
    embed_start   = time.monotonic()
    embedded_count = 0
    BAR_WIDTH     = 30

    for batch_start in range(0, total_chunks, EMBED_BATCH):
        batch = nodes[batch_start : batch_start + EMBED_BATCH]

        texts = []
        for n in batch:
            raw = n.get_content(metadata_mode="none")
            if len(raw) > MAX_EMBED_CHARS:
                log(f"   ⚠ Chunk too long ({len(raw):,} chars) — truncating to {MAX_EMBED_CHARS:,}.")
                raw = raw[:MAX_EMBED_CHARS]
            texts.append(raw)

        try:
            embeddings = embedding.get_text_embedding_batch(texts, show_progress=False)
        except Exception as exc:
            err_str = str(exc).lower()
            if "400" in str(exc) or "input length" in err_str or "content length" in err_str:
                log(f"   ⚠ Batch {batch_start}–{batch_start+len(batch)} hit Ollama 400: {exc}")
                log(f"   ↳ Retrying individually with {MAX_EMBED_CHARS // 2:,}-char limit…")
                embeddings = []
                for ci, text in enumerate(texts):
                    try:
                        emb = embedding.get_text_embedding(text[:MAX_EMBED_CHARS // 2])
                        embeddings.append(emb)
                    except Exception as e2:
                        log(f"   ✗ Single-chunk embed failed (chunk {batch_start+ci}): {e2}")
                        logger.exception(f"Single-chunk embed failed at {batch_start+ci}:")
                        embeddings.append(None)
            else:
                log(f"   ✗ Embedding error on batch {batch_start}–{batch_start+len(batch)}: {exc}")
                logger.exception("Embedding batch failed:")
                continue

        for node, vec in zip(batch, embeddings):
            if vec is not None:
                node.embedding = vec

        embedded_count += len(batch)
        pct = embedded_count / total_chunks
        filled = int(BAR_WIDTH * pct)
        bar = "█" * filled + "░" * (BAR_WIDTH - filled)
        elapsed_e = time.monotonic() - embed_start
        rate_e    = embedded_count / elapsed_e if elapsed_e > 0 else 0
        eta_e     = int((total_chunks - embedded_count) / rate_e) if rate_e > 0 else 0
        eta_str   = f"  ~{eta_e}s left" if eta_e > 5 else ""
        log(f"   [{bar}] {embedded_count}/{total_chunks} ({pct:.0%}){eta_str}")

    # ── Phase 4: Store ─────────────────────────────────────────────────────────
    log(f"\n── Phase 4: Writing {embedded_count} vectors to LanceDB…")
    store_start = time.monotonic()
    VectorStoreIndex(nodes, storage_context=storage_ctx)
    log(f"   ✓ Stored in {time.monotonic() - store_start:.1f}s")

    total_secs  = time.monotonic() - start_time
    # A changed file that failed extraction was pruned above, so it is not counted
    total_docs  = len(unchanged_names) + len(kept_names) + extracted_files
    mark_kb_indexed(kb_name, total_docs)

    summary = (
        f"\n✓ Done!  {extracted_files} new/updated document(s) indexed"
        f"  ({len(unchanged_names)} unchanged, skipped)."
        f"\n   KB '{kb_name}' now contains {total_docs} document(s)."
        f"\n   Total time: {total_secs:.0f}s ({total_secs/60:.1f} min)."
    )
    if errors:
        summary += f"\n⚠ {len(errors)} file(s) had errors — see details above or in {_log_file}"
    log(summary)
    log("=== Ingestion complete ===")
    return total_docs
