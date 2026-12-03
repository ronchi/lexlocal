"""
Texas statutes and the Texas Constitution: provision ids, printed citations and
citation recognition.  Used by the loader (graph/tx_ingestion.py), by the shared
citation code (graph/citations.py) and by document ingestion.

Id formats:
    Statute       TX-{CODE}-{SECTION}[-{SUB}...]   TX-PE-22.01   TX-PE-22.01-a-1
    Constitution  TX-CN-{ARTICLE}-{SECTION}        TX-CN-1-13
{CODE} is the two-letter code the Texas Legislature's site uses.  A section such
as 49-a of the Constitution is written "49a", and 49-d-1 "49d-1".
"""

import re

# code -> (id on the Legislature's site, name, abbreviation used in citations,
#          names a document may call it)
CODES: dict[str, tuple[int, str, str, tuple[str, ...]]] = {
    "CN": (5, "The Texas Constitution", "Tex. Const.", ()),
    "AG": (1, "Agriculture Code", "Tex. Agric. Code", ("Agriculture Code", "Agric. Code")),
    "AL": (2, "Alcoholic Beverage Code", "Tex. Alco. Bev. Code",
           ("Alcoholic Beverage Code", "Alco. Bev. Code")),
    "WL": (31, "Auxiliary Water Laws", "Tex. Aux. Water Laws", ("Auxiliary Water Laws",)),
    "BC": (4, "Business & Commerce Code", "Tex. Bus. & Com. Code",
           ("Business & Commerce Code", "Business and Commerce Code", "Bus. & Com. Code")),
    "BO": (32, "Business Organizations Code", "Tex. Bus. Orgs. Code",
           ("Business Organizations Code", "Bus. Orgs. Code")),
    "CP": (6, "Civil Practice and Remedies Code", "Tex. Civ. Prac. & Rem. Code",
           ("Civil Practice and Remedies Code", "Civil Practice & Remedies Code",
            "Civ. Prac. & Rem. Code")),
    "CR": (7, "Code of Criminal Procedure", "Tex. Code Crim. Proc.",
           ("Code of Criminal Procedure", "Code Crim. Proc.")),
    "ED": (9, "Education Code", "Tex. Educ. Code", ("Education Code", "Educ. Code")),
    "EL": (10, "Election Code", "Tex. Elec. Code", ("Election Code", "Elec. Code")),
    "ES": (35, "Estates Code", "Tex. Est. Code", ("Estates Code", "Est. Code")),
    "FA": (11, "Family Code", "Tex. Fam. Code", ("Family Code", "Fam. Code")),
    "FI": (12, "Finance Code", "Tex. Fin. Code", ("Finance Code", "Fin. Code")),
    "GV": (13, "Government Code", "Tex. Gov't Code", ("Government Code", "Gov't Code", "Gov. Code")),
    "HS": (15, "Health and Safety Code", "Tex. Health & Safety Code",
           ("Health and Safety Code", "Health & Safety Code")),
    "HR": (14, "Human Resources Code", "Tex. Hum. Res. Code",
           ("Human Resources Code", "Hum. Res. Code")),
    "IN": (17, "Insurance Code", "Tex. Ins. Code", ("Insurance Code", "Ins. Code")),
    "I1": (16, "Insurance Code - Not Codified", "Tex. Ins. Code (not codified)", ()),
    "LA": (18, "Labor Code", "Tex. Lab. Code", ("Labor Code", "Lab. Code")),
    "LG": (19, "Local Government Code", "Tex. Loc. Gov't Code",
           ("Local Government Code", "Loc. Gov't Code")),
    "NR": (21, "Natural Resources Code", "Tex. Nat. Res. Code",
           ("Natural Resources Code", "Nat. Res. Code")),
    "OC": (22, "Occupations Code", "Tex. Occ. Code", ("Occupations Code", "Occ. Code")),
    "PW": (26, "Parks and Wildlife Code", "Tex. Parks & Wild. Code",
           ("Parks and Wildlife Code", "Parks & Wildlife Code", "Parks & Wild. Code")),
    "PE": (24, "Penal Code", "Tex. Penal Code", ("Penal Code", "Pen. Code")),
    "PR": (25, "Property Code", "Tex. Prop. Code", ("Property Code", "Prop. Code")),
    "SD": (33, "Special District Local Laws Code", "Tex. Spec. Dist. Code",
           ("Special District Local Laws Code",)),
    "TX": (28, "Tax Code", "Tex. Tax Code", ("Tax Code",)),
    "TN": (27, "Transportation Code", "Tex. Transp. Code",
           ("Transportation Code", "Transp. Code")),
    "UT": (29, "Utilities Code", "Tex. Util. Code", ("Utilities Code", "Util. Code")),
    "WA": (30, "Water Code", "Tex. Water Code", ("Water Code",)),
    "CV": (8, "Vernon's Civil Statutes", "Tex. Rev. Civ. Stat. art.",
           ("Revised Civil Statutes", "Rev. Civ. Stat.")),
}

_ROMAN = {
    1: "I", 2: "II", 3: "III", 4: "IV", 5: "V", 6: "VI", 7: "VII", 8: "VIII",
    9: "IX", 10: "X", 11: "XI", 12: "XII", 13: "XIII", 14: "XIV", 15: "XV",
    16: "XVI", 17: "XVII",
}
_ROMAN_TO_INT = {v: k for k, v in _ROMAN.items()}

TX_ID_RE = re.compile(r"^TX-([A-Z0-9]{2})-(.+)$")

# 3.49-d, 8.1-b: the same section as 3.49d, 8.1b
_LETTER_HYPHEN_RE = re.compile(r"(?<=\d)-(?=[a-z](?:-|$))")


def canonical_value(code: str, value: str) -> str:
    """A section's key on the Legislature's site, as written in this program's ids."""
    value = (value or "").strip()
    return _LETTER_HYPHEN_RE.sub("", value) if code == "CN" else value


def section_id(code: str, value: str) -> str:
    """TX-PE-22.01 for ("PE", "22.01"); TX-CN-1-13 for ("CN", "1.13")."""
    value = canonical_value(code, value)
    if code == "CN":
        value = value.replace(".", "-", 1)
    return f"TX-{code}-{value}"


def url_for(code: str, value: str) -> str:
    """The Legislature's own page for a section."""
    return f"https://statutes.capitol.texas.gov/GetStatute.aspx?Code={code}&Value={value}"


def source_key(node_id: str) -> str | None:
    """The loaded source ("TX-PE") that a Texas provision id belongs to."""
    m = TX_ID_RE.match(node_id)
    return f"TX-{m.group(1)}" if m else None


def cite_for(node_id: str) -> str | None:
    """The printed citation for a Texas provision id, or None for another id."""
    m = TX_ID_RE.match(node_id)
    if not m or m.group(1) not in CODES:
        return None
    code, rest = m.groups()
    if code == "CN":
        article, _, number = rest.partition("-")
        if article == "PR":
            return "Tex. Const. pmbl."
        if article == "AP":
            return f"Tex. Const. app. {number}"
        roman = _ROMAN.get(int(article), article) if article.isdigit() else article
        return f"Tex. Const. art. {roman}, § {number}"
    cite = CODES[code][2]
    return f"{cite} {rest}" if code == "CV" else f"{cite} § {rest}"


# ── Recognising citations in text ─────────────────────────────────────────────

_SUBS = r"(?:\([A-Za-z0-9]{1,4}\))*"
_NUMBER = r"\d+[A-Za-z]?(?:\.\d+[A-Za-z]?(?:-\d+)?)?"
_MARK = r"(?:§+|[Ss]ec(?:tions?|s?\.)|[Aa]rt(?:icles?|s?\.))"

# Name -> code, longest names first so that the whole name is matched
_NAMES: dict[str, str] = {}
for _code, (_, _name, _abbr, _others) in CODES.items():
    if _code in ("CN", "CV", "I1"):
        continue
    for _n in (_name, *_others):
        _NAMES[_n] = _code
_NAME_ALTERNATIVES = "|".join(
    re.escape(n).replace(r"\ ", r"\s+")
    for n in sorted(_NAMES, key=len, reverse=True)
)

# Tex. Penal Code § 22.01(a)   /   Texas Penal Code section 22.01   /
# Tex. Gov't Code Ann. § 552.001
_CODE_FIRST_RE = re.compile(
    rf"\bTex(?:as|\.)\s+(?P<name>{_NAME_ALTERNATIVES})(?:\s+Ann\.?)?,?\s*"
    rf"(?:{_MARK}\s*(?P<marked>{_NUMBER})|(?P<bare>\d+[A-Za-z]?\.\d+[A-Za-z]?(?:-\d+)?))"
)
# Section 71.003, Family Code   /   Article 38.23, Code of Criminal Procedure
# Texas writes a section's number before its code; a dotted number is required
# so that "section 187, Penal Code" is not read as a Texas section
_SECTION_FIRST_RE = re.compile(
    rf"\b(?:[Ss]ections?|[Aa]rticles?)\s+(?P<number>\d+[A-Za-z]?\.\d+[A-Za-z]?(?:-\d+)?)"
    rf"{_SUBS}(?:\s+of)?,?\s+(?:the\s+)?(?:Texas\s+)?(?P<name>{_NAME_ALTERNATIVES})\b"
)
# Tex. Rev. Civ. Stat. art. 4590i, § 1.01   /   Tex. Rev. Civ. Stat. Ann. art. 179e
_VERNON_RE = re.compile(
    r"\bTex(?:as|\.)\s+(?:Rev\.\s+Civ\.\s+Stat\.|Revised\s+Civil\s+Statutes)"
    r"(?:\s+Ann\.?)?,?\s*(?:[Aa]rt(?:icles?|s?\.))\s*(?P<number>\d+[A-Za-z]{0,3}(?:-\d+)?)"
)
# Tex. Const. art. I, § 13   /   Texas Constitution, Article I, Section 13   /
# Article I, Section 13 of the Texas Constitution
_ARTICLE = r"(?:[Aa]rt(?:icle|s?\.)\s*(?P<{a}>[IVX]+|\d{{1,2}}))"
_SECTION = r"(?:§+|[Ss]ec(?:tion|s?\.))\s*(?P<{s}>\d+(?:-?[a-z])?(?:-\d+)?)"
_CONST_FIRST_RE = re.compile(
    r"\bTex(?:as|\.)\s+Const(?:itution|\.)\s*,?\s*"
    + _ARTICLE.format(a="art") + r"\s*,?\s*" + _SECTION.format(s="sec")
)
_CONST_LAST_RE = re.compile(
    _ARTICLE.format(a="art") + r"\s*,?\s*" + _SECTION.format(s="sec")
    + r"\s*,?\s*(?:of|to)\s+the\s+Texas\s+Constitution"
)
_SUBSECTIONS_RE = re.compile(r"(?:\([A-Za-z0-9]{1,4}\))+")
_YEAR_RE = re.compile(r"(?:1[789]|20)\d\d")


def _levels(text: str, end: int) -> list[str]:
    m = _SUBSECTIONS_RE.match(text, end)
    if not m:
        return []
    levels = []
    for level in re.findall(r"\(([A-Za-z0-9]{1,4})\)", m.group(0)):
        if _YEAR_RE.fullmatch(level):
            break
        levels.append(level)
    return levels


def locate(text: str) -> list[tuple[int, int, str, list[str]]]:
    """
    Texas citations in *text*, as (start, end, section id, subsection levels), in
    order of appearance.  Positions refer to the text as given.
    """
    found: list[tuple[int, int, str, list[str]]] = []

    def add(start: int, end: int, code: str, value: str, levels_at: int) -> None:
        found.append((start, end, section_id(code, value), _levels(text, levels_at)))

    for m in _CODE_FIRST_RE.finditer(text):
        add(m.start(), m.end(), _NAMES[_canonical_name(m.group("name"))],
            m.group("marked") or m.group("bare"), m.end())
    for m in _SECTION_FIRST_RE.finditer(text):
        add(m.start(), m.end(), _NAMES[_canonical_name(m.group("name"))],
            m.group("number"), m.start("number") + len(m.group("number")))
    for m in _VERNON_RE.finditer(text):
        add(m.start(), m.end(), "CV", m.group("number"), m.end())
    for pattern in (_CONST_FIRST_RE, _CONST_LAST_RE):
        for m in pattern.finditer(text):
            article = m.group("art").upper()
            number = int(article) if article.isdigit() else _ROMAN_TO_INT.get(article)
            if number is None:
                continue
            add(m.start(), m.end(), "CN", f"{number}.{m.group('sec')}", m.end())
    found.sort(key=lambda item: item[0])
    return found


def _canonical_name(written: str) -> str:
    """The key of _NAMES that *written* spells, whatever its spacing."""
    written = " ".join(written.split())
    for name in _NAMES:
        if name == written:
            return name
    return written
