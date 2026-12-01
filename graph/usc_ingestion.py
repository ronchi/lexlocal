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
from graph.citations import normalise, provision_id, subsection_cite, with_subsections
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
_ONE_SECTION_RE = re.compile(
    r"(\d+[A-Za-z]{0,3}(?:-\d+[A-Za-z]?)?)((?:\([A-Za-z0-9]+\))*)")
# A section, and any subsection of it, that a <ref> points to
_REF_RE = re.compile(r"/us/usc/t(\w+)/s([^/]+)((?:/[^/]+)*)$")
_SECTION_LIST_RE = re.compile(
    rf"\bsections?\s+({_SECTION_NO}(?:(?:\s*,\s*|\s+)(?:(?:and|or|through|to)\s+)?{_SECTION_NO})*)"
)


def same_title_references(body: str) -> list[tuple[str, list[str]]]:
    """
    (section number, subsection levels) for the sections a title refers to without
    naming a title.  References into another title or into a named Act ("section 5
    of the … Act") are excluded.
    """
    found: dict[tuple, None] = {}
    for m in _SECTION_LIST_RE.finditer(body):
        following = body[m.end(): m.end() + 40]
        if re.match(r"\s+of\s+(?!this title)", following):
            continue
        for number, levels in _ONE_SECTION_RE.findall(m.group(1)):
            found[number, tuple(re.findall(r"[A-Za-z0-9]+", levels))] = None
    return [(number, list(levels)) for number, levels in found]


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


def _references(elements: list, title_num) -> list[str]:
    """
    The ids referred to in these elements.  A reference to a subsection gives both
    its id and the id of its whole section.
    """
    found: dict[str, None] = {}

    def add(title, number: str, levels: list[str]) -> None:
        section_id = provision_id("usc", title, number)
        found[section_id] = None
        found[with_subsections(section_id, levels)] = None

    for element in elements:
        for ref in element.iter(f"{_NS}ref"):
            if m := _REF_RE.match(normalise(ref.get("href", ""))):
                add(m.group(1), m.group(2), [p for p in m.group(3).split("/") if p])
        for number, levels in same_title_references(normalise(_plain_text(element))):
            add(title_num, number, levels)
    return list(found)


def _subsections(section, identifier: str, number: str, title_num) -> list[dict]:
    """
    One dict for every subdivision of a section, at every level, with the
    references made in its own text (not in the subdivisions below it).
    """
    found: dict[str, dict] = {}
    prefix = identifier + "/"
    section_id = provision_id("usc", title_num, number)

    def walk(element, parent_id: str) -> None:
        for child in element:
            if not isinstance(child.tag, str):
                continue
            name = etree.QName(child).localname
            if name in _SKIP or name == "quotedContent":
                continue
            own_id = parent_id
            path = normalise(child.get("identifier") or "")
            if name in _STRUCTURAL and path.startswith(prefix):
                levels = path[len(prefix):].split("/")
                own_id = with_subsections(section_id, levels)
                heading = child.find(f"{_NS}heading")
                own_text = [
                    c for c in child if isinstance(c.tag, str)
                    and etree.QName(c).localname
                    not in _STRUCTURAL | _SKIP | {"num", "heading"}
                ]
                refs = _references(own_text, title_num)
                if own_id in found:  # the same number printed twice
                    found[own_id]["refs"] = list(
                        dict.fromkeys([*found[own_id]["refs"], *refs]))
                else:
                    shown = subsection_cite(number, levels)
                    found[own_id] = {
                        "id": own_id,
                        "parent": parent_id,
                        "cite": f"{title_num} U.S.C. § {shown}",
                        "section": shown,
                        "title": " ".join("".join(heading.itertext()).split())
                        .rstrip(" .—-") if heading is not None else "",
                        "refs": refs,
                    }
            walk(child, own_id)

    walk(section, section_id)
    return list(found.values())


def parse_uslm(xml_bytes: bytes, title_num: int) -> list[dict]:
    """
    Return provision dicts for every codified section in a USLM title.  Each
    section's "subsections" lists its subdivisions.
    """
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

        content = [
            child for child in section
            if isinstance(child.tag, str)
            and etree.QName(child).localname not in _SKIP | {"num", "heading"}
        ]
        number = identifier[len(prefix):]
        body = "\n".join(p for p in map(_plain_text, content) if p)
        refs = _references(content, title_num)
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
            "subsections": _subsections(section, identifier, number, title_num),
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
