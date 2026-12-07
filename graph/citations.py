"""
Citation patterns and provision identifiers, shared by the graph ingesters,
document ingestion and retrieval.

A citation is a tuple (kind, title, section):
    ("usc", 26, "501")      →  provision id  USC-26-501
    ("cfr", 49, "192.611")  →  provision id  CFR-49-192-611
A CFR section of "192" (a whole part) resolves to that part's first section.

A subsection adds its levels to the section's id:
    35 U.S.C. § 102(a)(1)   →  USC-35-102-a-1
An id cannot say on its own whether its last piece is a subsection or part of a
hyphenated section number (USC-42-2000e-2); the legal graph records which.
"""

import functools
import re
from urllib.parse import quote

from graph import texas

_DASHES = str.maketrans({c: "-" for c in "‐‑‒–—−"})

# 26 U.S.C. § 501   /   49 U.S.C. 60101   /   26 U.S.C. §§ 501
USC_RE = re.compile(r"(\d+)\s+U\.?\s?S\.?\s?C\.?(?!\s*A)\s*(?:§+\s*)?(\d+[A-Za-z0-9\-]*)")
# One section number in a list, and the subsections written against it
_USC_ITEM = r"\d+[A-Za-z]{0,3}(?:-\d+[A-Za-z]{0,3})*"
_CFR_ITEM = r"\d+\.\d+[a-z]?(?:-\d+(?!\d|\.\d))?"
_PART_ITEM = r"\d{1,4}"
_SUBS = r"(?:\([A-Za-z0-9]{1,4}\))*"
_SEPARATOR = r"(?:\s*[,;]\s*(?:(?:and|or|&)\s+)?|\s+(?:and|or|&|through|to)\s+)"
# section 501 of title 26  /  sections 102, 103, and 112 of title 35
USC_OF_TITLE_RE = re.compile(
    rf"(?:\b[Ss](?:ECTIONS?|ections?)\s+|§§?\s*)({_USC_ITEM}{_SUBS}"
    rf"(?:{_SEPARATOR}(?:{_USC_ITEM}{_SUBS}|(?:\([A-Za-z0-9]{{1,4}}\))+))*)"
    r",?\s+of\s+[Tt](?:itle|ITLE)\s+(\d+)"
)
# 49 CFR 192.611  /  49 C.F.R. § 192.611  /  49 CFR Part 192  /  49 CFR 195
CFR_RE = re.compile(
    r"(\d+)\s+C\.?\s?F\.?\s?R\.?\s*(?:[Pp]arts?\s+|§+\s*)?(\d+(?:\.\d+[a-z]?(?:-\d+(?!\d|\.\d))?)?)"
)
# § 192.611
SHORT_CFR_RE = re.compile(r"§+\s*(\d+\.\d+[a-z]?)")
# part 195
PART_RE = re.compile(r"\b[Pp]art\s+(\d{1,4})\b(?!\.\d)")

# How far around a bare "§ 192.611" to look for confirming context
_CONTEXT_CHARS = 150
# How far back a "§§" list looks for the U.S.C. title it belongs to
_TITLE_REACH = 300

# "§§ 102, 103" with no title of its own
_BARE_LIST_RE = re.compile(rf"§§\s*(?={_USC_ITEM}(?![A-Za-z0-9]|\.\d))")
# Words before "§§" showing that it belongs to some other body of law
_OTHER_LAW_RE = re.compile(
    r"(?:Code|CODE|Stat|Ann|Laws?|Rules?|R\.|(?<![.\w])C\.|U\.C\.C\.|MPEP|"
    r"M\.P\.E\.P\.|TMEP|U\.S\.S\.G\.|Guidelines|Agreement|Contract|Lease|"
    r"(?<!Patent )Act|\btit\.\s*\d+[A-Za-z]?,|"
    r"Restatement(?:\s+\([^)]*\))?[^.;§]{0,30})\s*$"
)
# Words after a list showing the same: "§§ 3 and 4 of this Agreement"
_OTHER_DOCUMENT_RE = re.compile(
    r"(?:\([A-Za-z0-9]{1,4}\))*,?\s*(?:hereof\b|herein\b|of\s+(?:this|that|the|said)\s+"
    r"(?!Patent Act|[Tt]itle)(?:(?:[A-Z][\w'.-]*\s+){0,5}?(?:Act|Code|Agreement|"
    r"Contract|Lease|Plan|Policy|Bylaws|Rules|Constitution|Restatement)\b|"
    r"(?:act|code|agreement|contract|lease|plan|policy|bylaws)\b))"
)
# A number followed by one of these is a quantity, a date or a case volume
_NOT_A_SECTION_RE = re.compile(
    r"\s*(?:%|(?:percent|years?|days?|months?|weeks?|hours?|others?|million|billion|"
    r"times|claims?|feet|foot|inches|miles|dollars|January|February|March|April|"
    r"May|June|July|August|September|October|November|December)\b)"
    r"|\s+(?:[A-Z]\.|So\.|Fed\.|Stat\.|Cir\b|S\.\s?Ct|USC\b|CFR\b|U\.?S\.?C)"
)

# Parts that make a bare "§ x.y" recognisable even before anything is loaded
PHMSA_PARTS = {49: [191, 192, 193, 194, 195, 196, 197, 198, 199]}  # Pipeline safety

# "(a)(1)" written directly against a section number
_SUBSECTIONS_RE = re.compile(r"(?:\([A-Za-z0-9]{1,4}\))+")
_SUBSECTION_RE = re.compile(r"\(([A-Za-z0-9]{1,4})\)")
_YEAR_RE = re.compile(r"(?:1[789]|20)\d\d")

_USC_ID_RE = re.compile(r"^USC-(\d+[a-z]?)-(.+)$")
_CFR_ID_RE = re.compile(r"^CFR-(\d+)-(\d+)-(.+)$")


def normalise(text: str) -> str:
    """Fold typographic dashes and non-breaking spaces so patterns match."""
    return text.translate(_DASHES).replace(" ", " ").replace(" ", " ")


def provision_id(kind: str, title, section: str) -> str:
    if kind == "usc":
        return f"USC-{title}-{section}"
    part, _, number = section.partition(".")
    return f"CFR-{title}-{part}-{number or '1'}"


def usc_url(title, section: str) -> str:
    """The official page of a U.S.C. section."""
    return f"https://uscode.house.gov/us/usc/t{title}/s{section}"


# The address form stored by earlier loads, which the site no longer serves
_OLD_USC_URL_RE = re.compile(
    r"https://uscode\.house\.gov/view\.xhtml\?req=granuleid:USC-prelim-"
    r"title(\w+?)-section([^&]+)&.*")


def current_url(url: str) -> str:
    """A stored provision link, brought up to the address now served."""
    m = _OLD_USC_URL_RE.fullmatch(url or "")
    return usc_url(*m.groups()) if m else url or ""


@functools.lru_cache(maxsize=1)
def _uncovered_reporters() -> set[str]:
    """
    Reporters that CourtListener cannot resolve a citation in: Westlaw and
    LEXIS database numbers, BNA reporters (such as U.S.P.Q.) and the Patent
    Office's Official Gazette.  Ids in the "F3D" form.
    """
    import reporters_db

    found: set[str] = set()
    for reporters in reporters_db.REPORTERS.values():
        for reporter in reporters:
            for edition in reporter["editions"]:
                if reporter["cite_type"] in ("specialty_west", "specialty_lexis") \
                        or "(BNA)" in edition or edition == "O.G.":
                    found.add(re.sub(r"[^A-Za-z0-9]", "", edition).upper())
    return found


@functools.lru_cache(maxsize=1)
def _reporter_names() -> dict[str, str]:
    """Reporter abbreviations as printed ("F.3d"), by id form ("F3D")."""
    import reporters_db  # the reporter list eyecite reads citations with

    names: dict[str, str] = {}
    for reporters in reporters_db.REPORTERS.values():
        for reporter in reporters:
            for edition in reporter["editions"]:
                names.setdefault(re.sub(r"[^A-Za-z0-9]", "", edition).upper(), edition)
    return names


_CASE_ID_RE = re.compile(r"CASE-([A-Z0-9]+)-(\d+)-(\d+)")


def case_url(case_id: str) -> str:
    """
    The CourtListener address for a cited case, such as "CASE-US-531-98".  The
    address is built from the citation alone: nothing is looked up.  CourtListener
    opens the opinion, or lists the candidates if the citation is ambiguous.
    """
    m = _CASE_ID_RE.fullmatch(case_id or "")
    reporter = _reporter_names().get(m.group(1)) if m else None
    if not reporter:
        return ""
    return "https://www.courtlistener.com/c/{}/{}/{}/".format(
        quote(reporter, safe="."), m.group(2), m.group(3))


def case_link(case_id: str) -> str:
    """
    A link for a cited case: CourtListener for the reporters it covers, and a
    Google Scholar case-law search for the exact citation for Westlaw, LEXIS,
    BNA and Official Gazette citations, which CourtListener does not hold.
    Nothing is looked up.
    """
    m = _CASE_ID_RE.fullmatch(case_id or "")
    if not m or m.group(1) not in _uncovered_reporters():
        return case_url(case_id)
    reporter = _reporter_names().get(m.group(1), m.group(1))
    if "(BNA)" in reporter:  # written "USPQ2d" in practice
        reporter = re.sub(r"[.\s]", "", reporter.replace("(BNA)", ""))
    query = f'"{m.group(2)} {reporter} {m.group(3)}"'
    return "https://scholar.google.com/scholar?hl=en&as_sdt=2006&q=" + quote(query)


def subsection_levels(text: str) -> list[str]:
    """The levels of "(a)(1)" at the start of *text*; a year is not a level."""
    m = _SUBSECTIONS_RE.match(text or "")
    if not m:
        return []
    levels: list[str] = []
    for level in _SUBSECTION_RE.findall(m.group(0)):
        if _YEAR_RE.fullmatch(level):
            break
        levels.append(level)
    return levels


def with_subsections(section_id: str, levels: list[str]) -> str:
    return "-".join([section_id, *levels])


def subsection_cite(section_cite: str, levels: list[str]) -> str:
    """"35 U.S.C. § 102" and ["a", "1"] give "35 U.S.C. § 102(a)(1)"."""
    return section_cite + "".join(f"({level})" for level in levels)


def source_key(node_id: str) -> str:
    """The loaded source a provision belongs to, named as in the graph registry."""
    if key := texas.source_key(node_id):
        return key
    if m := _USC_ID_RE.match(node_id):
        return f"USC-{m.group(1)}"
    if m := _CFR_ID_RE.match(node_id):
        return f"CFR-{m.group(1)}-{m.group(2)}"
    return "Incorporated standards"


def cite_for(node_id: str) -> str:
    """The printed citation for a provision id."""
    if node_id.startswith("TX-") and (cite := texas.cite_for(node_id)):
        return cite
    if m := _USC_ID_RE.match(node_id):
        return f"{m.group(1)} U.S.C. § {m.group(2)}"
    if m := _CFR_ID_RE.match(node_id):
        return f"{m.group(1)} C.F.R. § {m.group(2)}.{m.group(3)}"
    return node_id.removeprefix("STD-").replace("-", " ", 1)


def known_cfr_parts() -> dict[int, set[int]]:
    """CFR parts that make a bare "§ x.y" recognisable: PHMSA plus loaded ones."""
    from config import load_graph_registry
    known = {title: set(parts) for title, parts in PHMSA_PARTS.items()}
    for entry in load_graph_registry().values():
        if entry.get("type") == "cfr" and entry.get("part") is not None:
            known.setdefault(entry["title"], set()).add(entry["part"])
    return known


def extract_citations(
    text: str,
    default_cfr_title: int | None = None,
    known_parts: dict[int, set[int]] | None = None,
    part_references: bool = False,
    whole_parts: bool = True,
) -> list[tuple[str, int, str]]:
    """
    Return the citations found in *text*, in order of first appearance.

    The arguments are those of locate_citations().
    """
    found = locate_citations(
        text, default_cfr_title, known_parts, part_references, whole_parts,
    )
    return list(dict.fromkeys(c for _, _, c in found))


def subsection_citations(text: str, **kwargs) -> list[tuple[int, str, str]]:
    """
    Return [(position, id, whole-section id)] for the statute and regulation
    citations in *text*.  The two ids are the same unless a subsection is cited.
    The keyword arguments are those of locate_citations().
    """
    text = normalise(text)
    found = []
    for start, end, citation in locate_citations(text, **kwargs):
        section_id = provision_id(*citation)
        levels: list[str] = []
        # A citation to a whole part has no subsections
        if citation[0] == "usc" or "." in str(citation[2]):
            # "section 102(a) of title 35" has the subsection inside the match
            inside = _SUBSECTIONS_RE.search(text[start:end])
            levels = subsection_levels(
                inside.group(0) if inside else text[end:end + 40])
        found.append((start, with_subsections(section_id, levels), section_id))
    for start, _, texas_id, levels in texas.locate(text.replace("’", "'")):
        found.append((start, with_subsections(texas_id, levels), texas_id))
    found.sort(key=lambda item: item[0])
    return found


def _list_items(
    text: str, position: int, item: str, first: str, plural: bool,
) -> list[tuple[int, int, str]]:
    """
    The further section numbers of a list that continues at *position*, as
    (start, end, number): the "103" and "112" of "§§ 102, 103, and 112".

    first    The number that opened the list.
    plural   The list was announced by "§§" or "sections".  Without that, a
             following number has to look more like the first one to count.
    """
    separator = rf"{_SEPARATOR}|\s*-\s*(?=\(|§|\d+\.\d)"
    # A footnote number may be stuck to a section without a decimal: "409.1 The"
    decimal = r"\.\d" if "." in item else r"\.\d(?!\d?\s+[A-Z])"
    next_re = re.compile(
        rf"(?:{separator})(?P<mark>§+\s*)?(?P<number>{item})"
        rf"(?![A-Za-z0-9]|{decimal}){_SUBS}"
    )
    # "§§ 102(a) and (b), 103": a further subsection does not end the list
    subsection_re = re.compile(rf"(?:{separator})(?:\([A-Za-z0-9]{{1,4}}\))+")
    own_subsections = re.compile(_SUBS)
    position = own_subsections.match(text, position).end()
    found: list[tuple[int, int, str]] = []
    while True:
        if skipped := subsection_re.match(text, position):
            position = skipped.end()
            continue
        m = next_re.match(text, position)
        if not m:
            break
        number, marked = m.group("number"), bool(m.group("mark"))
        if _NOT_A_SECTION_RE.match(text, m.end()):
            break
        if not (plural or marked):
            lead, first_lead = (re.match(r"\d+", n).group() for n in (number, first))
            if "." in item:
                if lead != first_lead:  # another part: "§ 192.5, 2.5 inches"
                    break
            elif len(lead) < len(first_lead) or _YEAR_RE.fullmatch(number) \
                    or re.match(r"\s*(?:through|to|;)", text[position:]):
                break
        found.append((m.start("number"), m.end("number"), number))
        position = m.end()
    return found


def range_ends(number: str, plural: bool) -> list[str]:
    """
    "§§ 102-105" names two sections, whereas "2000e-2" and "300-1" are single
    ones.  Only the ends of a range are known to be cited.  A shortened range,
    "§§ 410-11", could be either, so it is tagged both ways.
    """
    m = re.fullmatch(r"(\d+)-(\d+)", number) if plural else None
    if not m:
        return [number]
    first, last = m.groups()
    if len(first) <= len(last):
        return [first, last] if int(first) < int(last) else [number]
    if len(first) >= 3 and len(last) == 2 and int(first[:-2] + last) > int(first):
        return [number, first, first[:-2] + last]
    return [number]


def locate_citations(
    text: str,
    default_cfr_title: int | None = None,
    known_parts: dict[int, set[int]] | None = None,
    part_references: bool = False,
    whole_parts: bool = True,
    default_usc_title: int | str | None = None,
) -> list[tuple[int, int, tuple[str, int, str]]]:
    """
    Return every citation in *text* as (start, end, citation), in order of
    appearance.  Positions refer to normalise(text), which has the same length
    as *text*.

    default_cfr_title  Title that bare "§ x.y" references belong to (set when
                       the text is itself a CFR section).
    known_parts        {title: {part, …}} used to accept bare "§ x.y" in other
                       documents.
    part_references    Also treat "part 195" as a reference within
                       default_cfr_title.
    whole_parts        Include citations to a whole part ("49 CFR Part 192").
    default_usc_title  Title for a "§§" list when no title is named in it or
                       shortly before it.
    """
    text = normalise(text)
    found: list[tuple[int, int, tuple[str, int, str]]] = []

    def add_list(start: int, end: int, kind: str, title, first: str,
                 plural: bool) -> None:
        """A citation and any further sections listed after it."""
        item = _USC_ITEM if kind == "usc" else _CFR_ITEM if "." in first else _PART_ITEM
        items = [(start, end, first)]
        items += _list_items(text, end, item, first, plural)
        for item_start, item_end, number in items:
            for each in range_ends(number, plural) if kind == "usc" else [number]:
                found.append((item_start, item_end, (kind, title, each)))

    full_usc = list(USC_RE.finditer(text))
    for m in full_usc:
        add_list(m.start(), m.end(), "usc", int(m.group(1)),
                 m.group(2).rstrip("-"), "§§" in m.group(0))
    of_title = list(USC_OF_TITLE_RE.finditer(text))
    for m in of_title:
        title = int(m.group(2))
        plural = m.group(0).startswith("§§") or m.group(0)[:8].lower() == "sections"
        # Subsections standing alone, as in "102(a) or (b)", are passed over
        for item in re.finditer(
            rf"(?<![A-Za-z0-9(]){_USC_ITEM}(?![A-Za-z0-9)])", m.group(1),
        ):
            start = m.start(1) + item.start()
            for each in range_ends(item.group(), plural):
                found.append((start, start + len(item.group()), ("usc", title, each)))
    full_cfr = list(CFR_RE.finditer(text))
    for m in full_cfr:
        if whole_parts or "." in m.group(2):
            add_list(m.start(), m.end(), "cfr", int(m.group(1)), m.group(2),
                     "§§" in m.group(0) or "arts" in m.group(0))

    # "§§ 102 and 103" after "35 U.S.C. § 101" belongs to the same title
    titled = [*full_usc, *full_cfr, *of_title]
    for m in _BARE_LIST_RE.finditer(text):
        if any(f.start() <= m.start() < f.end() for f in titled) \
                or _OTHER_LAW_RE.search(text[max(0, m.start() - 60): m.start()]):
            continue
        before = [
            (named.start(), int(named.group(1)), named.group(2))
            for named in re.finditer(
                r"(\d+)\s+(U\.?\s?S\.?\s?C\b|C\.?\s?F\.?\s?R\b)",
                text[max(0, m.start() - _TITLE_REACH): m.start()])
        ]
        if before:  # a C.F.R. title nearer than any other rules out the U.S.C.
            title = before[-1][1] if before[-1][2].startswith("U") else None
        else:
            title = default_usc_title
        if not title:  # None, or "" from a KB without a default
            continue
        first = re.compile(_USC_ITEM).match(text, m.end())
        items = _list_items(text, first.end(), _USC_ITEM, first.group(), True)
        end = items[-1][1] if items else first.end()
        if _OTHER_DOCUMENT_RE.match(text, end):
            continue
        add_list(m.start(), first.end(), "usc", title, first.group(), True)
    titles_named = [
        (m.start(), int(m.group(1)))
        for m in re.finditer(r"(\d+)\s+C\.?\s?F\.?\s?R\b", text)
    ]

    for m in SHORT_CFR_RE.finditer(text):
        if any(f.start() <= m.start() < f.end() for f in full_cfr):
            continue  # already read as part of "49 C.F.R. § 192.611"
        section = m.group(1)
        part = int(section.split(".")[0])
        plural = m.group(0).startswith("§§")
        if default_cfr_title is not None:
            add_list(m.start(), m.end(), "cfr", default_cfr_title, section, plural)
            continue
        # The closest "N CFR" nearby, preferring one that comes before
        nearby = [
            (at > m.start(), abs(at - m.start()), title)
            for at, title in titles_named
            if abs(at - m.start()) <= _CONTEXT_CHARS
        ]
        if nearby:
            add_list(m.start(), m.end(), "cfr", min(nearby)[2], section, plural)
            continue
        owners = [t for t, parts in (known_parts or {}).items() if part in parts]
        # Accept a known part number only when it identifies a single title
        if len(owners) == 1:
            add_list(m.start(), m.end(), "cfr", owners[0], section, plural)

    if part_references and default_cfr_title is not None:
        for m in PART_RE.finditer(text):
            # "1 CFR part 51" is already covered by CFR_RE with its own title
            if re.search(r"C\.?F\.?R\.?\s*$", text[max(0, m.start() - 10): m.start()]):
                continue
            found.append((m.start(), m.end(), ("cfr", default_cfr_title, m.group(1))))

    found.sort(key=lambda item: item[0])
    return found
