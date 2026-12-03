"""Turn an agreement exhibit into labelled clauses."""

from __future__ import annotations

import html as _html
import re
from dataclasses import dataclass

from bs4 import BeautifulSoup

MIN_CLAUSE_CHARS = 150
MAX_CLAUSE_CHARS = 8000

# clause type -> patterns tried against the heading (then, for a few, the body)
TAXONOMY: dict[str, list[str]] = {
    "Governing Law": [r"governing law", r"choice of law", r"applicable law"],
    "Jurisdiction and Venue": [r"jurisdiction", r"venue", r"consent to (?:service|jurisdiction)", r"submission to"],
    "Waiver of Jury Trial": [r"jury"],
    "Dispute Resolution": [r"arbitration", r"dispute resolution", r"resolution of disputes", r"mediation"],
    "Indemnification": [r"indemnif", r"hold harmless"],
    "Limitation of Liability": [r"limitation of liability", r"limitations? on liability",
                                r"consequential damages", r"exclusion of damages", r"liability cap"],
    "Confidentiality": [r"confidential", r"non-?disclosure"],
    "Termination": [r"terminat", r"expiration"],
    "Term": [r"^term(?: and renewal)?$", r"^term of (?:this )?agreement$", r"renewal"],
    "Assignment": [r"assign", r"successors and assigns", r"transfer of rights"],
    "Change of Control": [r"change (?:of|in) control", r"change-in-control"],
    "Force Majeure": [r"force majeure", r"excusable delay"],
    "Entire Agreement": [r"entire agreement", r"integration", r"complete agreement"],
    "Amendment": [r"amendment", r"modification"],
    "Waiver": [r"^waivers?$", r"no waiver", r"waiver of (?:rights|breach)", r"waivers? and"],
    "Severability": [r"severab", r"invalidity", r"partial invalidity"],
    "Notices": [r"notice"],
    "Counterparts": [r"counterpart", r"electronic signature", r"facsimile"],
    "Further Assurances": [r"further assurance"],
    "Third-Party Beneficiaries": [r"third[- ]party beneficiar", r"no third"],
    "Survival": [r"surviv"],
    "Specific Performance": [r"specific performance", r"injunctive relief", r"equitable relief"],
    "Expenses": [r"expenses", r"costs and fees", r"attorneys?['’]? fees"],
    "Representations and Warranties": [r"representations? and warrant", r"^representations", r"^warrant"],
    "Covenants": [r"^covenants?", r"negative covenants", r"affirmative covenants"],
    "Conditions to Closing": [r"conditions? (?:to|precedent)", r"closing conditions"],
    "Non-Competition": [r"non-?compet", r"restrictive covenant"],
    "Non-Solicitation": [r"non-?solicit", r"no[- ]hire"],
    "Intellectual Property": [r"intellectual property", r"ownership of", r"work (?:product|made)", r"inventions"],
    "License Grant": [r"license grant", r"grant of (?:a )?licen[sc]e", r"^licen[sc]es?$"],
    "Payment Terms": [r"^payments?$", r"payment terms", r"fees and payment", r"^compensation$", r"purchase price"],
    "Insurance": [r"^insurance"],
    "Material Adverse Effect": [r"material adverse"],
    "Events of Default": [r"events? of default", r"^default"],
    "Exclusivity": [r"exclusiv", r"no[- ]shop"],
    "Compliance with Laws": [r"compliance with laws", r"anti-?corruption", r"export control"],
    "Data Protection": [r"data protection", r"privacy", r"data security"],
    "Independent Contractor": [r"independent contractor"],
    "Interpretation": [r"interpretation", r"construction", r"headings"],
}
_BODY_FALLBACK = {
    "Governing Law": r"shall be governed by[^.]{0,120}\blaws? of",
    "Waiver of Jury Trial": r"waives?[^.]{0,80}trial by jury",
    "Counterparts": r"may be executed in (?:two or more )?counterparts",
}
_COMPILED = {t: [re.compile(p, re.I) for p in ps] for t, ps in TAXONOMY.items()}
_BODY = {t: re.compile(p, re.I) for t, p in _BODY_FALLBACK.items()}

_HEAD = re.compile(
    r"^(?:(?:SECTION|Section|Sec\.|ARTICLE|Article)\s+)?"
    r"(?P<num>\d{1,2}(?:\.\d{1,3}){0,3})\.?\s+"
    r"(?P<title>[A-Z][^\n]{1,100}?)(?:\.|:)?(?:\s*[—–-]\s*|\s+)?(?P<rest>(?<=[.:])\s.*|)$",
    re.S,
)
_NUMBERED = re.compile(r"^(?:(?:SECTION|Section|Sec\.)\s+)?\d{1,2}\.\d{1,3}\.?\s")
_SMALL = {"and", "or", "of", "the", "to", "for", "in", "on", "by", "a", "an", "with", "from", "as", "at", "under"}


@dataclass
class Clause:
    clause_type: str
    heading: str
    number: str
    text: str
    truncated: bool = False


def html_to_paragraphs(raw: bytes | str) -> list[str]:
    """Visible text of an exhibit as a list of paragraphs."""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    if "<html" not in raw[:2000].lower() and "<p" not in raw[:5000].lower() and "<div" not in raw[:5000].lower():
        text = _html.unescape(raw)               # a plain-text exhibit
        parts = re.split(r"\n\s*\n", text)
    else:
        soup = BeautifulSoup(raw, "lxml")
        for t in soup(["script", "style", "head"]):
            t.decompose()
        for br in soup.find_all("br"):
            br.replace_with("\n")
        for td in soup.find_all(["td", "th"]):
            td.append(" ")
        for blk in soup.find_all(["p", "div", "tr", "li", "h1", "h2", "h3", "h4", "table"]):
            blk.insert_before("\n\n")
            blk.append("\n\n")
        parts = re.split(r"\n\s*\n", soup.get_text())
    out = []
    for p in parts:
        p = re.sub(r"[ \t  ​]+", " ", p.replace("\r", ""))
        p = re.sub(r"\s*\n\s*", " ", p).strip()
        if p and not re.fullmatch(r"(?:page )?[\divxl\- ]{1,6}|table of contents", p, re.I):
            out.append(p)
    return out


def _is_title(title: str) -> bool:
    words = re.findall(r"[A-Za-z][A-Za-z'’\-]*", title)
    if not words or len(words) > 12:
        return False
    caps = sum(1 for w in words if w[0].isupper() or w.lower() in _SMALL)
    return caps / len(words) >= 0.75 and not re.search(r"\b(shall|will|must|may)\b", title)


def _heading(par: str) -> tuple[str, str, str] | None:
    """If the paragraph opens a numbered section: (number, title, rest of paragraph)."""
    m = _HEAD.match(par)
    if not m:
        return None
    title = m.group("title").strip(" .:")
    rest = m.group("rest").strip()
    if not rest:                 # the heading may run on without a stop: "Section 5 Notices. Any notice…"
        sm = re.match(r"^([A-Z][^.]{1,80}?)\.\s+(\S.*)$", m.group("title") + (m.group("rest") or ""))
        if sm and _is_title(sm.group(1)):
            title, rest = sm.group(1).strip(), sm.group(2)
    if not _is_title(title):
        return None
    return m.group("num"), title, rest


def classify(heading: str, body: str = "") -> str | None:
    h = heading.strip().lower()
    for ctype, pats in _COMPILED.items():
        if any(p.search(h) for p in pats):
            return ctype
    head = body[:600]
    for ctype, pat in _BODY.items():
        if pat.search(head):
            return ctype
    return None


def split_clauses(paragraphs: list[str], keep_types: set[str] | None = None) -> list[Clause]:
    sections: list[tuple[str, str, list[str]]] = []
    for par in paragraphs:
        h = _heading(par)
        if h:
            num, title, rest = h
            sections.append((num, title, [rest] if rest else []))
        elif _NUMBERED.match(par):      # a numbered paragraph with no heading ends the section before it
            sections.append(("", "", []))
        elif sections:
            sections[-1][2].append(par)
    clauses = []
    for num, title, body in sections:
        if not title:
            continue
        text = "\n\n".join(body).strip()
        if len(text) < MIN_CLAUSE_CHARS:
            continue
        ctype = classify(title, text)
        if not ctype or (keep_types and ctype not in keep_types):
            continue
        trunc = len(text) > MAX_CLAUSE_CHARS
        if trunc:
            text = text[:MAX_CLAUSE_CHARS].rsplit(" ", 1)[0] + " …"
        clauses.append(Clause(ctype, title, num, text, trunc))
    return clauses


_STATES = [
    "Alabama", "Alaska", "Arizona", "Arkansas", "California", "Colorado", "Connecticut", "Delaware",
    "Florida", "Georgia", "Hawaii", "Idaho", "Illinois", "Indiana", "Iowa", "Kansas", "Kentucky",
    "Louisiana", "Maine", "Maryland", "Massachusetts", "Michigan", "Minnesota", "Mississippi",
    "Missouri", "Montana", "Nebraska", "Nevada", "New Hampshire", "New Jersey", "New Mexico",
    "New York", "North Carolina", "North Dakota", "Ohio", "Oklahoma", "Oregon", "Pennsylvania",
    "Rhode Island", "South Carolina", "South Dakota", "Tennessee", "Texas", "Utah", "Vermont",
    "Virginia", "Washington", "West Virginia", "Wisconsin", "Wyoming", "District of Columbia",
]
_STATE_NAMES = sorted(_STATES, key=len, reverse=True)
_GOV = re.compile(
    r"governed\s+by(?:,?\s+and\s+(?:construed|interpreted)[^.]{0,60}?)?[^.]{0,80}?laws?\s+of\s+"
    r"(?:the\s+)?(?:State\s+of\s+|Commonwealth\s+of\s+)?(" + "|".join(map(re.escape, _STATE_NAMES)) + r")\b",
    re.I,
)


def governing_law(paragraphs: list[str]) -> str:
    """The state whose law the agreement says governs it, or ''."""
    for p in paragraphs:
        m = _GOV.search(p)
        if m:
            return next(s for s in _STATE_NAMES if s.lower() == m.group(1).lower())
    return ""


def agreement_title(paragraphs: list[str]) -> str:
    """The agreement's title: the first short, mostly upper-case line."""
    for p in paragraphs[:15]:
        if 8 <= len(p) <= 120 and re.search(r"\b(AGREEMENT|PLAN|NOTE|INDENTURE|LEASE|CONTRACT)\b", p, re.I) \
                and sum(c.isupper() for c in p) / max(1, sum(c.isalpha() for c in p)) > 0.6:
            return p.title()
    return ""
