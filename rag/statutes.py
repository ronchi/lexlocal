"""
Statute and regulation source files (usc_title_*.xml, cfr_title_*.xml,
tx_code_*.xml), such as
those LexGraph saves in data/legal_sources/.  Each section becomes its own text,
tagged with its provision id.
"""

import re
from pathlib import Path

_USC_FILE_RE = re.compile(r"^usc_title_(\d+a?)(?:[_.\-].*)?\.xml$", re.IGNORECASE)
_TX_FILE_RE = re.compile(r"^tx_code_([A-Z0-9]{2})\.xml$")
_CFR_FILE_RE = re.compile(r"^cfr_title_(\d+)(?:_part_(\d+))?(?:[_.\-].*)?\.xml$", re.IGNORECASE)


def is_statute_file(path: Path) -> bool:
    return bool(
        _USC_FILE_RE.match(path.name) or _CFR_FILE_RE.match(path.name)
        or _TX_FILE_RE.match(path.name))


def _cfr_parts_in(xml_bytes: bytes) -> list[int]:
    """The part numbers that have sections in a CFR XML file."""
    from lxml import etree
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)
    root = etree.fromstring(xml_bytes, parser)
    parts: dict[int, None] = {}
    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        if element.tag == "SECTION":
            number = element.findtext("SECTNO") or ""
        elif element.get("TYPE") == "SECTION":
            number = element.get("N", "")
        else:
            continue
        if m := re.search(r"(\d+)\.\d", number):
            parts[int(m.group(1))] = None
    return list(parts)


def load_statute_sections(path: Path) -> list[tuple[str, str]]:
    """Return [(provision_id, text)] for every section in a source file."""
    from graph.citations import cite_for

    xml_bytes = path.read_bytes()
    if m := _USC_FILE_RE.match(path.name):
        from graph.usc_ingestion import parse_uslm
        provisions = parse_uslm(xml_bytes, m.group(1).lower())
    elif m := _CFR_FILE_RE.match(path.name):
        from graph.cfr_ingestion import parse_part
        title = int(m.group(1))
        parts = [int(m.group(2))] if m.group(2) else _cfr_parts_in(xml_bytes)
        provisions = [p for part in parts for p in parse_part(xml_bytes, title, part)]
    elif _TX_FILE_RE.match(path.name):
        from graph.tx_ingestion import load_saved
        provisions = load_saved(xml_bytes)
    else:
        raise ValueError(
            "Not a usc_title_*.xml, cfr_title_*.xml or tx_code_*.xml file.")

    sections: dict[str, str] = {}
    for p in provisions:
        text = f"{cite_for(p['id'])} — {p['title']}\n{p['body']}".strip()
        pid = p["id"]
        sections[pid] = f"{sections[pid]}\n\n{text}" if pid in sections else text
    return list(sections.items())
