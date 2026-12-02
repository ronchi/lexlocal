"""
Download the Texas Constitution and Texas statutes from the Texas Legislature's
site (statutes.capitol.texas.gov) and populate Provision nodes and CITES edges.
The graph receives identifiers only.  The downloaded text is also saved in
data/legal_sources/ so that it can be added to a knowledge base, which is where
the assistant gets the text.

The site serves each chapter (each article, for the Constitution) as an HTML
document through the API its own pages use.  Sections are marked by anchors, a
subsection's depth by its indent, and a reference to another section by a link,
so references are read from the links rather than guessed from the words.
"""

import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlparse

import httpx
from lxml import etree
from lxml import html as lxml_html

sys.path.insert(0, str(Path(__file__).parent.parent))
from config import LEGAL_SOURCES_DIR
from graph import texas
from graph.store import record_source, store_provisions

SITE = "https://statutes.capitol.texas.gov"
API = "https://tcss.legis.texas.gov/api/QuickSearch"
RESOURCES = "https://tcss.legis.texas.gov/resources"
_HEADERS = {"User-Agent": "Mozilla/5.0 (LexLocal legal research tool)"}
# Pages fetched at once; the site is a public service
_WORKERS = 4

# "Sec. 22.01.  ASSAULT."   /   "Art. 1.01.  SHORT TITLE."   /   "Sec. 3-a.  ..."
_HEADING_RE = re.compile(
    r"^(?:Sec|Art|SEC|ART)\.\s*(?P<number>\S+?)\.?(?:\s{1,3}(?P<title>.*))?$", re.S)
# A heading written in the text that follows it: "Definition of Individual. For …"
_RUN_IN_TITLE_RE = re.compile(r"^([A-Z][^.]{2,100})\.\s")
_INDENT_RE = re.compile(r"text-indent:\s*(\d+)ex")
_MARKER_RE = re.compile(r"^\(([A-Za-z0-9]{1,4})\)")
_SUBSECTIONS_RE = re.compile(r"(?:\([A-Za-z0-9]{1,4}\))+")
_FIRST_LEVEL_INDENT = 7


def _get(client: httpx.Client, url: str) -> httpx.Response:
    """GET with a short back-off when the site is busy."""
    for attempt in range(4):
        response = client.get(url)
        if response.status_code not in (429, 502, 503, 504) or attempt == 3:
            break
        time.sleep(2 ** (attempt + 1))
    response.raise_for_status()
    return response


def list_codes(client: httpx.Client) -> dict[str, int]:
    """{code: id on the site} for every code and the Constitution."""
    codes = _get(client, f"{SITE}/assets/StatuteCodes.json").json()["StatuteCode"]
    return {c["code"]: int(c["codeID"]) for c in codes if c["code"] != "ZZ"}


def list_documents(client: httpx.Client, code: str, code_id: int) -> list[str]:
    """The paths of the documents that make up a code, such as "PE/htm/PE.22.htm"."""
    if code == "CV":  # Vernon's is listed by article; several share a document
        articles = _get(client, f"{API}/PopulateArtSecList/CV/{code_id}/AS/0").json()
        paths: dict[str, None] = {}
        for article in articles:
            link = _get(client, f"{API}/GetDocLink/CV/{article['value']}/0").json()
            path = (link.get("url") or "").split("#")[0]
            if path and path != "#":
                paths[path] = None
        return list(paths)
    kind = "AR" if code == "CN" else "CH"
    chapters = _get(client, f"{API}/PopulateChapterList/{code_id}/{kind}").json()
    return [f"{code}/htm/{c['url']}.htm" for c in chapters if c.get("url")]


def _fetch_all(paths: list[str], log: Callable[[str], None]) -> dict[str, str]:
    """{path: HTML}, fetched a few at a time.  A page that fails is left out."""
    pages: dict[str, str] = {}
    failed: list[str] = []

    def fetch(path: str) -> None:
        try:
            with httpx.Client(timeout=120, headers=_HEADERS, follow_redirects=True) as c:
                pages[path] = _get(c, f"{RESOURCES}/{path}").content.decode(
                    "utf-8-sig", errors="replace")
        except httpx.HTTPError:
            failed.append(path)

    with ThreadPoolExecutor(_WORKERS) as pool:
        list(pool.map(fetch, paths))
    if failed:
        log(f"   ⚠ {len(failed)} document(s) could not be read and were skipped: "
            + ", ".join(sorted(failed)[:5]) + (" …" if len(failed) > 5 else ""))
    return {p: pages[p] for p in paths if p in pages}


def _text(element) -> str:
    return " ".join("".join(element.itertext()).split())


def _link_refs(element, own_code: str) -> list[str]:
    """
    The provisions an element links to.  A link followed by "(b)(1)" names that
    subsection as well as its section; the section's id comes after it.
    """
    refs: list[str] = []
    for link in element.iter("a"):
        href = link.get("href") or ""
        if "GetStatute.aspx" not in href:
            continue
        query = parse_qs(urlparse(href.replace("&amp;", "&")).query)
        code = (query.get("Code") or query.get("code") or [own_code])[0].upper()
        value = (query.get("Value") or query.get("value") or [""])[0]
        if code not in texas.CODES or not value:
            continue
        section = texas.section_id(code, value)
        levels: list[str] = []
        if m := _SUBSECTIONS_RE.match(link.tail or ""):
            levels = re.findall(r"\(([A-Za-z0-9]{1,4})\)", m.group(0))
        refs.append("-".join([section, *levels]) if levels else section)
        if levels:
            refs.append(section)
    return refs


def parse_document(page: str, code: str, code_id: int) -> list[dict]:
    """The sections of one chapter (or article) document, with their subsections."""
    root = lxml_html.fromstring(page.encode("utf-8"))
    cite_abbr = texas.CODES[code][2]
    provisions: list[dict] = []
    anchor = ""
    section: dict | None = None
    stack: list[tuple[int, str]] = []  # (indent, marker) of the subsections open
    refs: dict[str, dict] = {}        # the current section's subsections, by id

    def finish() -> None:
        if section is not None:
            section["body"] = "\n".join(section.pop("_lines"))
            section["refs"] = list(dict.fromkeys(section["refs"]))
            section["subsections"] = list(refs.values())
            provisions.append(section)

    for p in root.iter("p"):
        names = [a.get("name") for a in p.iter("a") if a.get("name")]
        classes = p.get("class") or ""
        if names and not _text(p):
            anchor = names[0]  # the anchor that precedes a section's heading
            continue
        if "center" in classes:  # a title, chapter or subchapter heading
            continue
        heading_link = next(
            (a for a in p.iter("a") if "font-weight:bold" in (a.get("style") or "")
             and _HEADING_RE.match(_text(a))), None)
        is_heading = heading_link is not None and bool(anchor)
        if is_heading:
            finish()
            m = _HEADING_RE.match(_text(heading_link))
            value = anchor
            sid = texas.section_id(code, value)
            number = value.split(".", 1)[1] if code == "CN" and "." in value else value
            number = texas.canonical_value(code, number)
            section = {
                "id": sid,
                "title_num": code_id,
                "section": number,
                "title": (m.group("title") or "").strip().rstrip("."),
                "source": "TX",
                "url": texas.url_for(code, value),
                "type": "tx",
                "refs": [],
                "_lines": [],
                "_cite": texas.cite_for(sid) or f"{cite_abbr} {number}",
            }
            stack = []
            refs = {}
            anchor = ""
            # What follows the heading is the section's first paragraph
            heading_text, full = _text(heading_link), _text(p)
            line_text = full[len(heading_text):].strip() if full.startswith(heading_text) \
                else full
            indent = _FIRST_LEVEL_INDENT
            if not section["title"] and (run_in := _RUN_IN_TITLE_RE.match(line_text)):
                section["title"] = run_in.group(1)
            own = p
        elif section is not None:
            line_text = _text(p)
            if not line_text:
                continue
            m_indent = _INDENT_RE.search(p.get("style") or "")
            indent = int(m_indent.group(1)) if m_indent else 0
            own = p
        else:
            continue

        paragraph_refs = _link_refs(own, code)
        section["refs"] += paragraph_refs
        section["_lines"].append(line_text)

        marker = _MARKER_RE.match(line_text)
        if marker and indent >= _FIRST_LEVEL_INDENT:
            # A marker closes the open subsections that are as deep or deeper
            while stack and stack[-1][0] >= indent:
                stack.pop()
            stack.append((indent, marker.group(1)))
            levels = [level for _, level in stack]
            sub_id = "-".join([section["id"], *levels])
            if sub_id in refs:
                refs[sub_id]["refs"] += paragraph_refs
            else:
                parent = "-".join([section["id"], *levels[:-1]])
                shown = "".join(f"({level})" for level in levels)
                refs[sub_id] = {
                    "id": sub_id, "parent": parent,
                    "cite": f"{section['_cite']}{shown}",
                    "section": f"{section['section']}{shown}",
                    "title": "", "refs": list(paragraph_refs),
                }
        elif stack and paragraph_refs and not is_heading:
            # An unmarked paragraph continues the subsection above it
            refs["-".join([section["id"], *(level for _, level in stack)])][
                "refs"] += paragraph_refs
    finish()
    for provision in provisions:
        provision.pop("_cite", None)
        for sub in provision["subsections"]:
            sub["refs"] = [
                r for r in dict.fromkeys(sub["refs"])
                if r != sub["id"] and r != provision["id"]]
    return provisions


# Characters an XML file cannot hold
_XML_INVALID_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def save_documents(path: Path, code: str, code_id: int, pages: dict[str, str]) -> None:
    """Write a code's downloaded documents as XML, the form of the other sources."""
    root = etree.Element("texas", code=code, code_id=str(code_id))
    for name, page in pages.items():
        etree.SubElement(root, "document", path=name).text = _XML_INVALID_RE.sub("", page)
    path.write_bytes(etree.tostring(root, encoding="utf-8", xml_declaration=True))


def load_saved(source: bytes | Path) -> list[dict]:
    """The provisions in a tx_code_*.xml file saved by download_texas()."""
    data = source if isinstance(source, bytes) else Path(source).read_bytes()
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)
    root = etree.fromstring(data, parser)
    code, code_id = root.get("code"), int(root.get("code_id"))
    if code not in texas.CODES:
        raise ValueError(f"'{code}' is not a Texas code.")
    return [
        p for document in root.iter("document")
        for p in parse_document(document.text or "", code, code_id)
    ]


def download_texas(
    codes: list[str] | None,
    db_path: str,
    progress_cb: Callable[[str], None] | None = None,
) -> int:
    """
    Download the named codes ("PE", "FA", "CN" for the Constitution; every one
    when *codes* is empty) and load their sections into the graph.  Returns the
    number of provisions inserted.  Network problems are logged, not raised.
    """
    log = progress_cb or (lambda m: None)
    total = 0
    try:
        with httpx.Client(timeout=60, headers=_HEADERS, follow_redirects=True) as client:
            available = list_codes(client)
            wanted = [c.upper() for c in codes] if codes else list(available)
            for unknown in [c for c in wanted if c not in available]:
                log(f"⚠ '{unknown}' is not a Texas code: choose from "
                    + ", ".join(sorted(available)) + ".")
            wanted = [c for c in dict.fromkeys(wanted) if c in available]
            documents: dict[str, list[str]] = {}
            for code in wanted:
                log(f"── Texas {texas.CODES.get(code, (0, code))[1]} ({code})")
                log("   Reading the table of contents…")
                documents[code] = list_documents(client, code, available[code])
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        log(f"   ✗ Could not reach statutes.capitol.texas.gov — check your network "
            f"connection and try again. ({exc})")
        return 0

    for code in wanted:
        paths = documents[code]
        if not paths:
            log(f"   ✗ No documents found for {code}.")
            continue
        log(f"── Texas {texas.CODES[code][1]} ({code}): downloading "
            f"{len(paths):,} document(s)…")
        pages = _fetch_all(paths, log)
        if len(pages) < len(paths):
            log("   ✗ Not loaded, because some documents could not be read; try "
                "again later.")
            continue
        provisions: list[dict] = []
        for page in pages.values():
            provisions += parse_document(page, code, available[code])
        if not provisions:
            log(f"   ✗ No sections found for {code}.")
            continue
        log(f"   Loading {len(provisions):,} section(s) into the graph…")
        source_file = LEGAL_SOURCES_DIR / f"tx_code_{code}.xml"
        source_file.parent.mkdir(parents=True, exist_ok=True)
        save_documents(source_file, code, available[code], pages)
        count = store_provisions(provisions, f"TX-{code}-", db_path, log)
        record_source(f"TX-{code}", {"type": "tx", "code": code, "count": count})
        log(f"   Saved the statute text to {source_file}")
        log(f"   ✓ {texas.CODES[code][1]}: {count:,} provisions indexed")
        total += count
    return total
