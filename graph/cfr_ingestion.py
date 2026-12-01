"""
Download eCFR XML for CFR parts and populate Provision nodes and relationship
edges.  The graph receives identifiers only.  Each part's XML is also saved in
data/legal_sources/ so that it can be added to a knowledge base, which is where
the assistant gets the text.
"""

import re
import sys
import time
from datetime import date
from pathlib import Path
from typing import Callable

import httpx
from lxml import etree

sys.path.insert(0, str(Path(__file__).parent.parent))
from config import LEGAL_SOURCES_DIR
from graph.cfr_outline import (
    ITALIC_END, ITALIC_START, Outline, leading_markers, run_on_marker,
)
from graph.citations import (  # noqa: F401
    PHMSA_PARTS, normalise, provision_id, subsection_citations, subsection_cite,
    with_subsections,
)
from graph.store import record_source, store_provisions

API = "https://www.ecfr.gov/api/versioner/v1"

_STANDARD_RE = re.compile(
    r"\b(ASME/ANSI|ANSI/ASME|ANSI/API|API|ASME|ASTM|ANSI|NFPA|MSS|PPI|NACE|AGA|GTI|IEEE|ISO|ASCE|AWS)"
    r"[\s\-]+(?:(?:RP|Spec(?:ification)?|Std\.?|Standard|Recommended Practice|Publication|MPMS|SP|TR)[\s\-]+)?"
    r"([A-Z]{0,3}\.?\d+[A-Za-z]{0,3}(?:[.\-/][A-Za-z0-9]+)*)"
)
# Edition suffix such as -2019, -20ae2 or -19A: one node per standard, not per year
_EDITION_RE = re.compile(r"-(?:(?:19|20)\d{2}|\d{2}[A-Za-z]{0,2}(?:e\d)?)$")
# <I>Term</I> means …
_ITALIC_DEF_VERBS = re.compile(r"^[\s,]*(?:\([^)]*\)\s*)?[^.;:]{0,100}?\b(?:means?|includes?|is defined)\b|^[\s,]*(?:is|are)\b")


def _get(client: httpx.Client, url: str, **kwargs) -> httpx.Response:
    """GET with a short back-off when eCFR rate-limits."""
    for attempt in range(4):
        response = client.get(url, **kwargs)
        if response.status_code not in (429, 503) or attempt == 3:
            break
        time.sleep(2 ** (attempt + 1))
    response.raise_for_status()
    return response


def current_date(title: int, client: httpx.Client) -> str:
    """
    The latest date eCFR can serve for *title*.  eCFR rejects dates newer than a
    title's last update, which usually trails today by a few days.
    """
    for info in _get(client, f"{API}/titles.json").json().get("titles", []):
        if info.get("number") == title and info.get("up_to_date_as_of"):
            return info["up_to_date_as_of"]
    return date.today().isoformat()


def list_parts(structure: dict) -> list[int]:
    """Walk a title structure tree and return its non-reserved part numbers."""
    found: list[int] = []

    def walk(node: dict) -> None:
        if node.get("type") == "part":
            identifier = str(node.get("identifier", ""))
            if identifier.isdigit() and not node.get("reserved"):
                found.append(int(identifier))
            return
        for child in node.get("children") or []:
            walk(child)

    walk(structure)
    return found


def _text(element) -> str:
    return " ".join("".join(element.itertext()).split())


def _marked_text(element) -> str:
    """The element's text with its italic runs marked, for reading its markers."""
    out = [element.text or ""]
    for child in element:
        inner = "".join(child.itertext()) if isinstance(child.tag, str) else ""
        if child.tag == "I" or (child.tag == "E" and child.get("T") in ("03", "04")):
            inner = f"{ITALIC_START}{inner}{ITALIC_END}"
        out.append(inner + (child.tail or ""))
    return " ".join("".join(out).split())


def _subsections(section, title: int, part: int, number: str) -> list[dict]:
    """
    One dict for every subsection of a section, at every level, with the
    citations made in its own paragraph.
    """
    paragraphs = [
        _marked_text(e) for e in section.iterchildren()
        if e.tag in ("P", "PSPACE")
    ]
    markers = [leading_markers(p) for p in paragraphs]
    for index in range(len(paragraphs) - 1):
        if markers[index] and markers[index + 1]:
            item = run_on_marker(paragraphs[index], markers[index + 1][0][0])
            if item and item[0] not in (m[0] for m in markers[index]):
                markers[index].append(item)
    section_id = provision_id("cfr", title, f"{part}.{number}")
    outline = Outline()
    found: dict[str, dict] = {}

    for index, paragraph in enumerate(paragraphs):
        if not markers[index]:
            outline.unmarked(paragraph)
            continue
        deepest = None
        for place, (value, italic, range_end, heading) in enumerate(markers[index]):
            # The next marker in the section helps tell letters from numerals
            later = markers[index][place + 1:] or next(
                (m for m in markers[index + 1:] if m), [])
            levels = outline.add(
                value, italic, range_end, later[0][0] if later else "",
                more=place + 1 < len(markers[index]))
            if not levels:
                break
            node_id = with_subsections(section_id, levels)
            if node_id not in found:
                shown = subsection_cite(f"{part}.{number}", levels)
                found[node_id] = {
                    "id": node_id,
                    "parent": with_subsections(section_id, levels[:-1]),
                    "cite": f"{title} C.F.R. § {shown}",
                    "section": shown,
                    "title": heading,
                    "refs": [],
                }
            deepest = found[node_id]
        if deepest is not None:
            text = paragraph.replace(ITALIC_START, "").replace(ITALIC_END, "")
            cited = subsection_citations(
                text, default_cfr_title=title, part_references=True)
            deepest["refs"] = list(dict.fromkeys([
                *deepest["refs"],
                *(i for _, full, whole in cited for i in (whole, full)),
            ]))
    return list(found.values())


def parse_part(xml_bytes: bytes, title: int, part: int) -> list[dict]:
    """
    Return provision dicts for every section in one part's XML.  Each section's
    "subsections" lists its subdivisions.
    """
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)
    root = etree.fromstring(xml_bytes, parser)
    sections = [
        e for e in root.iter()
        if isinstance(e.tag, str) and (e.get("TYPE") == "SECTION" or e.tag == "SECTION")
    ]
    provisions = []
    for section in sections:
        if section.tag == "SECTION":  # govinfo-style XML
            number_text = _text(section.find("SECTNO")) if section.find("SECTNO") is not None else ""
            heading = _text(section.find("SUBJECT")) if section.find("SUBJECT") is not None else ""
        else:                         # eCFR API: <DIV8 N="192.611"><HEAD>…
            number_text = section.get("N", "")
            head = section.find("HEAD")
            heading = _text(head) if head is not None else ""
            heading = re.sub(r"^§+\s*[\d.\-–]+[a-z]?\s*", "", heading)
        number_text = normalise(number_text)
        if re.search(rf"-\s*{part}\.\d", number_text):
            continue  # a "[Reserved]" range such as 192.117-192.119
        m = re.search(rf"\b{part}\.(\d+[a-z]?(?:-\d+)?)", number_text)
        if not m:
            continue
        number = m.group(1)
        # "301.6103(a)-1" is filed under its leading number, so its paragraphs
        # cannot be given ids of their own
        compound = number_text[m.end(): m.end() + 1] == "("

        paragraphs: list[str] = []
        definitions: list[tuple[str, str]] = []
        for child in section.iterdescendants():
            if not isinstance(child.tag, str):
                continue
            # Paragraphs, flush paragraphs and table rows, in document order
            if child.tag == "TR":
                paragraphs.append(" | ".join(_text(c) for c in child))
            elif child.tag in ("P", "PSPACE") or child.tag.startswith("FP"):
                paragraph = _text(child)
                if not paragraph:
                    continue
                paragraphs.append(paragraph)
                if "definition" in heading.lower() and len(child) \
                        and child[0].tag == "I" and not (child.text or "").strip():
                    term = _text(child[0])
                    if _ITALIC_DEF_VERBS.search(child[0].tail or ""):
                        definitions.append((term, paragraph))

        body = "\n".join(paragraphs)
        # Standards are named in NOTE/XREF elements and in "incorporated by
        # reference" text throughout the body.
        scan = [_text(e) for e in section.iter("NOTE", "XREF")]
        if re.search(r"incorporated\s+by\s+reference|\bibr\b", body, re.IGNORECASE):
            scan.append(body)
        standards = [
            f"{org} {_EDITION_RE.sub('', designation.rstrip('.-/'))}"
            for text in scan
            for org, designation in _STANDARD_RE.findall(normalise(text))
        ]

        provisions.append({
            "id": provision_id("cfr", title, f"{part}.{number}"),
            "title_num": title,
            "part_num": part,
            "section": f"{part}.{number}",
            "title": heading or f"§ {part}.{number}",
            "body": body,
            "source": "CFR",
            "url": f"https://www.ecfr.gov/current/title-{title}/part-{part}/section-{part}.{number}",
            "type": "cfr",
            "definitions": definitions,
            "standards": list(dict.fromkeys(standards)),
            "subsections": [] if compound
            else _subsections(section, title, part, number),
        })
    return provisions


def download_cfr_parts(
    title: int,
    parts: list[int] | None,
    db_path: str,
    progress_cb: Callable[[str], None] | None = None,
) -> int:
    """
    Download the requested parts (all parts when *parts* is empty) of a CFR
    title and load their sections into the graph.  Returns the number of
    provisions inserted.  Network problems are logged, not raised.
    """
    log = progress_cb or (lambda m: None)
    total = 0
    log(f"── CFR Title {title}")
    with httpx.Client(timeout=180, follow_redirects=True) as client:
        try:
            as_of = current_date(title, client)
            log(f"   Reading the title structure as of {as_of}…")
            structure = _get(client, f"{API}/structure/{as_of}/title-{title}.json").json()
        except (httpx.HTTPError, ValueError) as exc:
            log(f"   ✗ Could not reach eCFR — check the title number and your "
                f"network connection. ({exc})")
            return 0

        available = list_parts(structure)
        wanted = list(dict.fromkeys(parts)) if parts else available
        for missing in [p for p in wanted if p not in available]:
            log(f"   ⚠ Part {missing} does not exist or is reserved — skipped.")
        wanted = [p for p in wanted if p in available]

        for index, part in enumerate(wanted, 1):
            log(f"   [{index}/{len(wanted)}] Part {part}: downloading…")
            try:
                response = _get(
                    client, f"{API}/full/{as_of}/title-{title}.xml",
                    params={"part": part},
                )
                provisions = parse_part(response.content, title, part)
            except httpx.HTTPError as exc:
                log(f"   ✗ Part {part} could not be downloaded. ({exc})")
                continue
            except etree.XMLSyntaxError as exc:
                log(f"   ✗ Part {part} returned unreadable XML. ({exc})")
                continue
            if not provisions:
                log(f"   ⚠ Part {part} has no sections — skipped.")
                continue
            source_file = LEGAL_SOURCES_DIR / f"cfr_title_{title}_part_{part}.xml"
            source_file.parent.mkdir(parents=True, exist_ok=True)
            source_file.write_bytes(response.content)
            count = store_provisions(provisions, f"CFR-{title}-{part}-", db_path, log)
            record_source(
                f"CFR-{title}-{part}",
                {"type": "cfr", "title": title, "part": part, "count": count},
            )
            total += count
    if total:
        log(f"   Saved the regulation text to {LEGAL_SOURCES_DIR}")
    log(f"   ✓ CFR Title {title}: {total:,} provisions indexed")
    return total
