"""
Download United States Code titles (USLM XML) and populate Provision nodes and
CITES edges.  The graph receives identifiers only.  The XML file is also saved in
data/legal_sources/ so that it can be added to a knowledge base, which is where
the assistant gets the text.
"""

import io
import re
import sys
import zipfile
from pathlib import Path
from typing import Callable
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup
from lxml import etree

sys.path.insert(0, str(Path(__file__).parent.parent))
from config import LEGAL_SOURCES_DIR
from graph.citations import normalise, provision_id
from graph.store import record_source, store_provisions

USC_BASE = "https://uscode.house.gov/"
# The Office of the Law Revision Counsel has moved this page before
DOWNLOAD_PAGES = ("download.html", "download/download.shtml")
_NS = "{http://xml.house.gov/schemas/uslm/1.0}"
_HEADERS = {"User-Agent": "Mozilla/5.0 (LexLocal legal research tool)"}

# Elements that are editorial apparatus rather than statutory text
_SKIP = {"sourceCredit", "notes", "note", "toc"}
# Elements that start a new line in the plain-text body
_BLOCK = {
    "subsection", "paragraph", "subparagraph", "clause", "subclause", "item",
    "subitem", "chapeau", "content", "continuation", "p", "tr", "quotedContent",
}
_STRUCTURAL = {
    "subsection", "paragraph", "subparagraph", "clause", "subclause", "item",
    "subitem",
}


_SECTION_NO = r"\d+[A-Za-z]{0,3}(?:-\d+[A-Za-z]?)?(?:\([A-Za-z0-9]+\))*"
# "section 151", "sections 102 and 103", "section 122(b) or 111(a)"
_SECTION_LIST_RE = re.compile(
    rf"\bsections?\s+({_SECTION_NO}(?:(?:\s*,\s*|\s+)(?:(?:and|or|through|to)\s+)?{_SECTION_NO})*)"
)


def same_title_references(body: str) -> list[str]:
    """
    Section numbers a title refers to without naming a title.  References into
    another title or into a named Act ("section 5 of the … Act") are excluded.
    """
    found: list[str] = []
    for m in _SECTION_LIST_RE.finditer(body):
        following = body[m.end(): m.end() + 40]
        if re.match(r"\s+of\s+(?!this title)", following):
            continue
        numbers = re.sub(r"\([A-Za-z0-9]+\)", "", m.group(1))
        found += re.findall(r"\d+[A-Za-z]{0,3}(?:-\d+[A-Za-z]?)?", numbers)
    return list(dict.fromkeys(found))


def find_title_zip(title_num: int, client: httpx.Client) -> str:
    """Return the URL of the current USLM XML ZIP for *title_num*."""
    wanted = re.compile(rf"xml_usc{title_num:02d}@[\w\-]+\.zip$")
    last_error: Exception | None = None
    page_loaded = False
    for page in DOWNLOAD_PAGES:
        url = urljoin(USC_BASE, page)
        try:
            response = client.get(url)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            last_error = exc
            continue
        page_loaded = True
        soup = BeautifulSoup(response.text, "lxml")
        for link in soup.find_all("a", href=True):
            if wanted.search(link["href"]):
                return urljoin(str(response.url), link["href"])
    if last_error and not page_loaded:
        raise last_error
    raise LookupError(f"No XML download for Title {title_num} on the OLRC site.")


def _plain_text(element) -> str:
    """Collapse a USLM element to readable text, one subdivision per line."""
    out: list[str] = []

    def walk(node) -> None:
        if not isinstance(node.tag, str):
            return
        name = etree.QName(node).localname
        if name in _SKIP:
            return
        if name in _BLOCK:
            # Keep "(a)" on the same line as the text that follows it
            parent = node.getparent()
            first_text = name in ("chapeau", "content") and parent is not None \
                and etree.QName(parent).localname in _STRUCTURAL
            if not first_text:
                out.append("\n")
        if node.text:
            out.append(re.sub(r"\s+", " ", node.text))
        for child in node:
            walk(child)
            if child.tail:
                out.append(re.sub(r"\s+", " ", child.tail))
        if name in ("num", "heading"):
            out.append(" ")

    walk(element)
    lines = (re.sub(r"[ \t]+", " ", l).strip() for l in "".join(out).split("\n"))
    return "\n".join(l for l in lines if l)


def parse_uslm(xml_bytes: bytes, title_num: int) -> list[dict]:
    """Return provision dicts for every codified section in a USLM title."""
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)
    root = etree.fromstring(xml_bytes, parser)
    prefix = f"/us/usc/t{title_num}/s"
    provisions = []
    for section in root.iter(f"{_NS}section"):
        identifier = section.get("identifier")
        if not identifier:
            continue
        identifier = normalise(identifier)
        if not identifier.startswith(prefix):
            continue
        if any(a.tag == f"{_NS}quotedContent" for a in section.iterancestors()):
            continue
        heading = section.find(f"{_NS}heading")
        title = " ".join("".join(heading.itertext()).split()) if heading is not None else ""

        body_parts = []
        refs = []
        for child in section:
            if not isinstance(child.tag, str):
                continue
            name = etree.QName(child).localname
            if name in ("num", "heading") or name in _SKIP:
                continue
            body_parts.append(_plain_text(child))
            for ref in child.iter(f"{_NS}ref"):
                m = re.match(r"(/us/usc/t\w+/s[^/]+)", normalise(ref.get("href", "")))
                if m:
                    target = re.match(r"/us/usc/t(\w+)/s(.+)", m.group(1))
                    refs.append(provision_id("usc", *target.groups()))

        number = identifier[len(prefix):]
        body = "\n".join(p for p in body_parts if p)
        refs += [
            provision_id("usc", title_num, n)
            for n in same_title_references(normalise(body))
        ]
        provisions.append({
            "id": provision_id("usc", title_num, number),
            "title_num": int(re.sub(r"\D", "", str(title_num))),
            "section": number,
            "title": title or f"Section {number}",
            "body": body,
            "source": "USC",
            "url": (
                f"{USC_BASE}view.xhtml?req=granuleid:USC-prelim-title{title_num}"
                f"-section{number}&num=0&edition=prelim"
            ),
            "type": "usc",
            "refs": refs,
        })
    return provisions


def download_usc_title(
    title_num: int,
    db_path: str,
    progress_cb: Callable[[str], None] | None = None,
) -> int:
    """
    Download one title of the United States Code and load its sections into the
    graph.  Returns the number of provisions inserted (0 if the download or
    parse failed; the reason is reported through *progress_cb*).
    """
    log = progress_cb or (lambda m: None)
    log(f"── USC Title {title_num}")
    try:
        with httpx.Client(headers=_HEADERS, timeout=180, follow_redirects=True) as client:
            log("   Locating the current release on uscode.house.gov…")
            url = find_title_zip(title_num, client)
            log(f"   Downloading {url.rsplit('/', 1)[-1]}…")
            response = client.get(url)
            response.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            names = [n for n in archive.namelist() if n.lower().endswith(".xml")]
            if not names:
                raise LookupError("The ZIP file contains no XML.")
            xml_bytes = archive.read(names[0])
        log(f"   Parsing {len(xml_bytes) / 1e6:.1f} MB of XML…")
        provisions = parse_uslm(xml_bytes, title_num)
        if not provisions:
            raise LookupError("No sections found in the XML.")
    except httpx.HTTPError as exc:
        log(f"   ✗ Could not download from uscode.house.gov — check your network "
            f"connection and try again. ({exc})")
        return 0
    except (LookupError, zipfile.BadZipFile, etree.XMLSyntaxError) as exc:
        log(f"   ✗ {exc}")
        return 0

    log(f"   Loading {len(provisions):,} section(s) into the graph…")
    source_file = LEGAL_SOURCES_DIR / f"usc_title_{title_num}.xml"
    source_file.parent.mkdir(parents=True, exist_ok=True)
    source_file.write_bytes(xml_bytes)
    count = store_provisions(provisions, f"USC-{title_num}-", db_path, log)
    record_source(f"USC-{title_num}", {"type": "usc", "title": title_num, "count": count})
    log(f"   Saved the statute text to {source_file}")
    log(f"   ✓ USC Title {title_num}: {count:,} provisions indexed")
    return count
