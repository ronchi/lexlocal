"""
Search terms for finding the cases that cite a statute or regulation.

Courts write the same provision many ways ("35 U.S.C. § 102(b)", "35 USC 102(b)",
"Tex. Penal Code § 22.01", "Penal Code section 22.01"), so a search uses several
spellings of the printed citation.  Only the citation is ever sent out, never
any client text.
"""

import re
from urllib.parse import quote_plus

from graph.texas import CODES as TEXAS_CODES

COURTLISTENER = "https://www.courtlistener.com"
# Supreme Court, Court of Criminal Appeals, the fifteen courts of appeals, and the
# older "texapp" and "texcrimapp" records
TEXAS_STATE_COURTS = "tex texcrimapp texapp " + " ".join(f"txctapp{n}" for n in range(1, 16))
NEWEST_FIRST = "dateFiled desc"
MAX_VARIANTS = 8

_USC = re.compile(r"^(\d+) U\.S\.C\. § (\S+)$")
_CFR = re.compile(r"^(\d+) C\.F\.R\. § (\S+)$")
_TX_CONST = re.compile(r"^Tex\. Const\. art\. ([IVXL]+), § (\S+)$")
_TX_CODE = re.compile(r"^(Tex\. .+?) § (\S+)$")
_SUBS = re.compile(r"^(.*?)((?:\([A-Za-z0-9]{1,4}\))*)$")
_ABBR_TO_NAMES = {abbr: (name, *aliases) for _, name, abbr, aliases in TEXAS_CODES.values()}


def split_cite(cite: str) -> tuple[str, str]:
    """"35 U.S.C. § 102(b)(1)" -> ("35 U.S.C. § 102", "(b)(1)")."""
    cite = (cite or "").strip()
    m = _SUBS.match(cite)
    return (m.group(1), m.group(2)) if m else (cite, "")


def is_texas(cite: str) -> bool:
    return (cite or "").startswith("Tex. ")


def spellings(cite: str, include_subsection: bool = True) -> list[str]:
    """The ways courts are likely to print this citation; [] if it is not recognised."""
    base, subs = split_cite(cite)
    sub = subs if include_subsection else ""
    out: list[str] = []
    if m := _USC.match(base):
        t, s = m.groups()
        out = [f"{t} U.S.C. § {s}{sub}", f"{t} U.S.C. {s}{sub}", f"{t} USC § {s}{sub}", f"{t} USC {s}{sub}"]
    elif m := _CFR.match(base):
        t, s = m.groups()
        out = [f"{t} C.F.R. § {s}{sub}", f"{t} C.F.R. {s}{sub}", f"{t} CFR § {s}{sub}", f"{t} CFR {s}{sub}"]
    elif m := _TX_CONST.match(base):
        art, s = m.groups()
        out = [f"Tex. Const. art. {art}, § {s}", f"Tex. Const. art. {art} § {s}",
               f"Texas Constitution article {art}, section {s}", f"Tex. Const. art. {art}, sec. {s}"]
    elif (m := _TX_CODE.match(base)) and m.group(1) in _ABBR_TO_NAMES:
        abbr, s = m.groups()
        names = _ABBR_TO_NAMES[abbr]
        out = [f"{abbr} § {s}{sub}", f"{abbr} Ann. § {s}{sub}"]
        for name in names[:3]:
            out += [f"Texas {name} § {s}{sub}", f"{name} § {s}{sub}", f"{name} section {s}{sub}"]
    return list(dict.fromkeys(out))[:MAX_VARIANTS]


def query_for(cite: str, include_subsection: bool = True) -> str:
    """A CourtListener query: every spelling as an exact phrase, joined by OR."""
    return " OR ".join(f'"{s}"' for s in spellings(cite, include_subsection))


def web_url(cite: str, include_subsection: bool = True, texas_state_only: bool = False) -> str:
    """A CourtListener opinion search on the web, newest first; "" if the citation is not recognised."""
    q = query_for(cite, include_subsection)
    if not q:
        return ""
    url = f"{COURTLISTENER}/?q={quote_plus(q)}&type=o&order_by={quote_plus(NEWEST_FIRST)}"
    if texas_state_only:
        url += f"&court={quote_plus(TEXAS_STATE_COURTS)}"
    return url
