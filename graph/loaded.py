"""
What has been loaded into the graph, for LexGraph's Load Legal Sources panel.
Read from the graph registry, whose keys are USC-35, CFR-49-192 and TX-PE.
"""

import re

from graph import texas

_USC_RE = re.compile(r"^USC-(\d+)(a?)$")
_CFR_RE = re.compile(r"^CFR-(\d+)-(\d+)$")
_TX_RE = re.compile(r"^TX-([A-Z0-9]{2})$")


def _ranges(numbers: list[int]) -> str:
    """[191, 192, 193, 195] as "191–193, 195"."""
    pieces: list[str] = []
    numbers = sorted(set(numbers))
    start = 0
    for i, n in enumerate(numbers):
        if i + 1 < len(numbers) and numbers[i + 1] == n + 1:
            continue
        first = numbers[start]
        pieces.append(str(first) if first == n else f"{first}–{n}" if n - first > 1
                      else f"{first}, {n}")
        start = i + 1
    return ", ".join(pieces)


def loaded_sources(registry: dict) -> dict:
    """{"usc": [titles], "cfr": {title: [parts]}, "tx": [codes]} from the registry."""
    usc: list[tuple[int, str]] = []
    cfr: dict[int, list[int]] = {}
    tx: list[str] = []
    for key in registry:
        if m := _USC_RE.match(key):
            usc.append((int(m.group(1)), m.group(2)))
        elif m := _CFR_RE.match(key):
            cfr.setdefault(int(m.group(1)), []).append(int(m.group(2)))
        elif (m := _TX_RE.match(key)) and m.group(1) in texas.CODES:
            tx.append(m.group(1))
    return {
        "usc": [f"{n}{a.upper()}" for n, a in sorted(usc)],
        "cfr": {t: sorted(parts) for t, parts in sorted(cfr.items())},
        "tx": sorted(tx),
    }


def loaded_summary(registry: dict) -> str:
    """Markdown listing what is loaded."""
    found = loaded_sources(registry)
    if not (found["usc"] or found["cfr"] or found["tx"]):
        return "**Already loaded:** nothing yet."
    lines = ["**Already loaded** (loading one again replaces it):"]
    if found["usc"]:
        lines.append("- **U.S. Code titles:** " + ", ".join(found["usc"]))
    if found["cfr"]:
        lines.append("- **C.F.R.:** " + "; ".join(
            f"title {t} (part{'s' if len(parts) > 1 else ''} {_ranges(parts)})"
            for t, parts in found["cfr"].items()))
    if found["tx"]:
        lines.append("- **Texas:** " + ", ".join(
            f"{texas.CODES[c][1].removeprefix('The ')} ({c})" for c in found["tx"]))
    return "\n".join(lines)


def _when(entry: dict) -> str:
    count = entry.get("count")
    day = str(entry.get("ingested_at", ""))[:10]
    return ", ".join(x for x in (f"{count:,} provisions" if count else "", day) if x)


def reload_notices(
    registry: dict, *, usc_titles=(), cfr_title=None, cfr_parts=(), tx_codes=(),
) -> list[str]:
    """Lines for the log naming what a load is about to replace."""
    notices = []

    def note(label: str, entry: dict) -> None:
        detail = _when(entry)
        notices.append(
            f"ℹ {label} is already loaded{f' ({detail})' if detail else ''}; "
            "loading it again replaces it.")

    for title in usc_titles:
        key = f"USC-{title}"
        if key in registry:
            note(f"U.S. Code title {title}", registry[key])
    if cfr_title is not None:
        wanted = list(cfr_parts) or sorted(
            int(m.group(2)) for k in registry if (m := _CFR_RE.match(k))
            and int(m.group(1)) == cfr_title)
        for part in wanted:
            key = f"CFR-{cfr_title}-{part}"
            if key in registry:
                note(f"{cfr_title} C.F.R. part {part}", registry[key])
    for code in tx_codes:
        key = f"TX-{code}"
        if key in registry and code in texas.CODES:
            note(texas.CODES[code][1], registry[key])
    return notices
