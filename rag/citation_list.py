"""
An alphabetical table of authorities for one or more knowledge bases: every
constitutional provision, statute, regulation and case that the citation tagger
(eyecite and LexLocal's own patterns) found in their documents.

Subsections are folded into their section, so "35 U.S.C. § 102" appears once
with the subsections cited beneath it.
"""

from __future__ import annotations

import html
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from graph import texas
from graph.citations import _reporter_names, case_link, cite_for, current_url, usc_url

KINDS = ("Constitutional provisions", "Statutes", "Regulations", "Cases", "Other")
_CASE_RE = re.compile(r"^CASE-([A-Z0-9]+)-(\d+)-(\d+)$")
_USC_RE = re.compile(r"^USC-(\d+[a-z]?)-(.+)$")
_CFR_RE = re.compile(r"^CFR-(\d+)-(\d+)-(.+)$")
_TX_RE = re.compile(r"^TX-([A-Z]{2})-(.+)$")


def _split_levels(rest: str) -> tuple[str, list[str]]:
    """
    "102-a-1" -> ("102", ["a", "1"]).  A hyphen that is part of the section
    number ("1395w-4") stays with it: a section ending in a letter followed by
    a number is one section.
    """
    parts = rest.split("-")
    section = parts.pop(0)
    while parts and section[-1:].isalpha() and section[:1].isdigit() \
            and parts[0].isdigit():
        section += "-" + parts.pop(0)
    return section, parts


def describe(pid: str) -> dict:
    """
    {"key", "kind", "cite", "url", "levels"} for a provision id.  "key" is the
    section the id belongs to and "levels" the subsection, if any.
    """
    if m := _CASE_RE.match(pid):
        reporter = _reporter_names().get(m.group(1), m.group(1))
        return {"key": pid, "kind": "Cases", "levels": [],
                "cite": f"{m.group(2)} {reporter} {m.group(3)}",
                "url": case_link(pid), "sort": (reporter.lower(), int(m.group(2)),
                                               int(m.group(3)))}
    if m := _USC_RE.match(pid):
        section, levels = _split_levels(m.group(2))
        key = f"USC-{m.group(1)}-{section}"
        return {"key": key, "kind": "Statutes", "levels": levels,
                "cite": cite_for(key), "url": usc_url(m.group(1), section)}
    if m := _CFR_RE.match(pid):
        section, levels = _split_levels(m.group(3))
        title, part = m.group(1), m.group(2)
        return {"key": f"CFR-{title}-{part}-{section}", "kind": "Regulations",
                "levels": levels, "cite": f"{title} C.F.R. § {part}.{section}",
                "url": f"https://www.ecfr.gov/current/title-{title}/part-{part}"
                       f"/section-{part}.{section}"}
    if (m := _TX_RE.match(pid)) and m.group(1) in texas.CODES:
        code = m.group(1)
        if code == "CN":
            return {"key": pid, "kind": "Constitutional provisions", "levels": [],
                    "cite": cite_for(pid), "url": ""}
        section, levels = _split_levels(m.group(2))
        key = f"TX-{code}-{section}"
        return {"key": key, "kind": "Statutes", "levels": levels,
                "cite": cite_for(key), "url": texas.url_for(code, section)}
    return {"key": pid, "kind": "Other", "levels": [], "cite": cite_for(pid),
            "url": ""}


def _natural(text: str) -> tuple:
    """Sort "9 U.S.C." before "35 U.S.C." and "§ 2" before "§ 10"."""
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p.lower())
                 for p in re.split(r"(\d+)", text) if p)


def build_table(index: dict[str, list[str]]) -> list[dict]:
    """
    Rows for {provision_id: [chunk ids]}: one per section or case, sorted by
    kind and then alphabetically.  Each row has "kind", "cite", "url",
    "subsections" (printed, such as "(a)(1)") and "mentions" (passages citing it).
    """
    rows: dict[str, dict] = {}
    for pid, chunks in index.items():
        info = describe(pid)
        row = rows.setdefault(info["key"], {
            "kind": info["kind"], "cite": info["cite"], "url": info["url"],
            "sort": info.get("sort"), "subsections": {}, "chunks": set(),
        })
        row["chunks"].update(chunks)
        if info["levels"]:
            row["subsections"]["".join(f"({l})" for l in info["levels"])] = None
    table = []
    for row in rows.values():
        table.append({
            "kind": row["kind"], "cite": row["cite"], "url": current_url(row["url"])
            if row["url"] else "",
            "subsections": sorted(row["subsections"], key=_natural),
            "mentions": len(row["chunks"]),
            "_sort": (KINDS.index(row["kind"]),
                      row["sort"] or _natural(row["cite"])),
        })
    table.sort(key=lambda r: r["_sort"])
    for r in table:
        del r["_sort"]
    return table


def render_table(rows: list[dict]) -> str:
    """The table as HTML, a heading for each kind."""
    if not rows:
        return ("<p style='color:#888;padding:1em'>No citations found in the "
                "selected knowledge base(s). Try Re-index Citations.</p>")
    out = ["<div style='max-height:420px;overflow-y:auto;padding:0 .5em'>"]
    kind = None
    for r in rows:
        if r["kind"] != kind:
            if kind is not None:
                out.append("</ul>")
            kind = r["kind"]
            count = sum(1 for x in rows if x["kind"] == kind)
            out.append(f"<h4 style='margin:.8em 0 .3em'>{html.escape(kind)} "
                       f"({count})</h4><ul style='margin:0;padding-left:1.2em'>")
        cite = html.escape(r["cite"])
        if r["url"]:
            cite = (f"<a href='{html.escape(r['url'])}' target='_blank' "
                    f"rel='noopener'>{cite}</a>")
        subs = (f" <span style='color:#888'>— {html.escape(', '.join(r['subsections']))}"
                "</span>" if r["subsections"] else "")
        times = "passage" if r["mentions"] == 1 else "passages"
        out.append(f"<li>{cite}{subs} <span style='color:#888;font-size:.85em'>"
                   f"({r['mentions']} {times})</span></li>")
    out.append("</ul></div>")
    return "".join(out)
