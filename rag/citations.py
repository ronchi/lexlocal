"""
Extracts legal citations from document text and turns them into provision ids.
Called at ingestion time to tag each chunk with the provisions it cites.

Two extractors are combined:

* eyecite (Free Law Project) supplies case citations, and any statute and
  regulation citations it recognises.
* LexLocal's own patterns (graph/citations.py) supply the statute and regulation
  forms eyecite misses, such as "35 U.S.C. 102", "42 U.S.C. § 2000e-2" and every
  section of a list such as "35 U.S.C. §§ 102, 103, and 112".

Id formats (statute and regulation ids match the legal graph):
    Case        CASE-{REPORTER}-{VOLUME}-{PAGE}       CASE-US-531-98
    Statute     USC-{TITLE}-{SECTION}[-{SUB}...]      USC-35-102-a-1
    Regulation  CFR-{TITLE}-{PART}-{SECTION}[-{SUB}]  CFR-49-192-611-a

A citation to a subsection is tagged with both ids: USC-35-102 (the whole section)
and USC-35-102-a.  The legal graph holds both, as separate provisions.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from pathlib import Path
from typing import Iterable, Optional

from eyecite import get_citations
from eyecite.models import FullCaseCitation, FullLawCitation

sys.path.insert(0, str(Path(__file__).parent.parent))
from graph.citations import (
    normalise, provision_id, range_ends, subsection_citations, subsection_levels,
    with_subsections,
)

logger = logging.getLogger("lexlocal.citations")
# eyecite warns about every overlapping citation it resolves
logging.getLogger("eyecite").setLevel(logging.ERROR)

def _from_eyecite(citation) -> Optional[tuple[str, str]]:
    """
    (id, whole-section id) for an eyecite citation object, or None for the
    kinds of citation that are not mapped.
    """
    try:
        if isinstance(citation, FullCaseCitation):
            reporter = citation.corrected_reporter() or citation.groups.get("reporter", "")
            reporter = re.sub(r"[^A-Za-z0-9]", "", reporter).upper()
            volume = str(citation.groups.get("volume") or "")
            page = str(citation.groups.get("page") or "")
            # A slip opinion cited as "600 U.S. ___" has no page to identify it
            if not (reporter and volume.isdigit() and page.isdigit()):
                return None
            case_id = f"CASE-{reporter}-{volume}-{page}"
            return case_id, case_id

        if isinstance(citation, FullLawCitation):
            reporter = re.sub(
                r"[^A-Z]", "", (citation.corrected_reporter() or "").upper())
            groups = citation.groups
            # eyecite calls the title of a C.F.R. citation its "chapter"
            title = str(groups.get("title") or groups.get("chapter") or "")
            section = str(groups.get("section") or "").rstrip(".-")
            if not title.isdigit() or not section:
                return None
            # "§§ 102-105" is a range, which the patterns read as two sections
            listed = "§§" in citation.matched_text()
            if reporter.startswith("USC") and len(range_ends(section, listed)) > 1:
                return None
            if reporter.startswith("USC"):
                section_id = provision_id("usc", int(title), section)
            elif reporter == "CFR" and re.fullmatch(r"\d+\.\d+[a-z]?(-\d+)?", section):
                section_id = provision_id("cfr", int(title), section)
            else:
                return None
            pin = citation.metadata.pin_cite or ""
            return with_subsections(section_id, subsection_levels(pin)), section_id
    except Exception:
        return None
    return None


def _eyecite_citations(text: str) -> list[tuple[int, str, str]]:
    try:
        citations = get_citations(text)
    except Exception as exc:
        logger.warning("eyecite could not read a passage: %s", exc)
        return []
    found = []
    for citation in citations:
        if ids := _from_eyecite(citation):
            found.append((citation.span()[0], *ids))
    return found


def find_citations(
    text: str, known_parts: dict[int, set[int]] | None = None,
    default_usc_title: str | None = None,
) -> list[tuple[str, str]]:
    """
    Return [(id, whole-section id)] for the citations in *text*, in order of
    first appearance.  The two are the same unless a subsection is cited.

    known_parts        {title: {part, …}} used to accept a bare "§ x.y".
    default_usc_title  Title for a "§§" list that names none, such as the knowledge
                       base's own setting.

    Returns an empty list (never raises) if nothing is found or extraction fails.
    """
    try:
        # PDF text breaks lines inside citations
        cleaned = normalise(" ".join((text or "").split()))
        if not cleaned:
            return []
        found = _eyecite_citations(cleaned)
        found += subsection_citations(
            cleaned, known_parts=known_parts, whole_parts=False,
            default_usc_title=default_usc_title)
    except Exception as exc:
        logger.warning("Citation extraction failed: %s", exc)
        return []
    found.sort(key=lambda item: item[0])
    return list(dict.fromkeys((full, section) for _, full, section in found))


def extract_provision_ids(
    text: str, known_parts: dict[int, set[int]] | None = None,
    default_usc_title: str | None = None,
) -> list[str]:
    """The provision ids cited in *text*, without repeats, as written."""
    found = find_citations(text, known_parts, default_usc_title)
    return list(dict.fromkeys(full for full, _ in found))


def chunk_tags(
    text: str, known_parts: dict[int, set[int]] | None = None,
    default_usc_title: str | None = None,
) -> str:
    """
    The value stored in a chunk's "provision_ids" metadata: a JSON list of the
    ids cited, each subsection preceded by the id of its whole section.
    """
    ids: dict[str, None] = {}
    for full, section in find_citations(text, known_parts, default_usc_title):
        ids[section] = None
        ids[full] = None
    return json.dumps(list(ids))


def parse_ids(value) -> list[str]:
    """
    Read a stored "provision_ids" value: a JSON list, or the "; " separated text
    written by version 0.1.
    """
    if isinstance(value, str):
        value = value.strip()
        if value.startswith("["):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                return []
        else:
            value = value.split(";")
    if not isinstance(value, Iterable):
        return []
    return [v.strip() for v in value if isinstance(v, str) and v.strip()]


def drop_subsections(ids: Iterable[str], keep: Iterable[str] = ()) -> list[str]:
    """
    Leave out subsection ids whose whole section is also in *ids*.  Ids in *keep*
    (those the legal graph holds) are never dropped: "USC-42-2000e-2" is a
    section of its own, not part of "USC-42-2000e".
    """
    ids = list(dict.fromkeys(ids))
    present, kept = set(ids), set(keep)

    def is_subsection(node_id: str) -> bool:
        if node_id in kept or not node_id.startswith(("USC-", "CFR-")):
            return False
        pieces = node_id.split("-")
        shortest = 3 if pieces[0] == "USC" else 4
        return any(
            "-".join(pieces[:n]) in present for n in range(shortest, len(pieces))
        )

    return [i for i in ids if not is_subsection(i)]
