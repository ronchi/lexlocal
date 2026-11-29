"""
Citation patterns shared by the ingesters, the document linker and retrieval.

A citation is a tuple (kind, title, section):
    ("usc", 26, "501")      →  provision id  /us/usc/t26/s501
    ("cfr", 49, "192.611")  →  provision id  cfr-49-192-611
A CFR section of "192" (a whole part) resolves to that part's first section.
"""

import re

_DASHES = str.maketrans({c: "-" for c in "‐‑‒–—−"})

# 26 U.S.C. § 501   /   49 U.S.C. 60101
USC_RE = re.compile(r"(\d+)\s+U\.?\s?S\.?\s?C\.?(?!\s*A)\s*(?:§+\s*)?(\d+[A-Za-z0-9\-]*)")
# section 501 of title 26
USC_OF_TITLE_RE = re.compile(
    r"\bsections?\s+(\d+[A-Za-z0-9\-]*)(?:\([A-Za-z0-9]+\))*\s+of\s+title\s+(\d+)",
    re.IGNORECASE,
)
# 49 CFR 192.611  /  49 C.F.R. § 192.611  /  49 CFR Part 192  /  49 CFR 195
CFR_RE = re.compile(
    r"(\d+)\s+C\.?\s?F\.?\s?R\.?\s*(?:[Pp]arts?\s+|§+\s*)?(\d+(?:\.\d+[a-z]?)?)"
)
# § 192.611
SHORT_CFR_RE = re.compile(r"§+\s*(\d+\.\d+[a-z]?)")
# part 195
PART_RE = re.compile(r"\b[Pp]art\s+(\d{1,4})\b(?!\.\d)")

# How far around a bare "§ 192.611" to look for confirming context
_CONTEXT_CHARS = 150


def normalise(text: str) -> str:
    """Fold typographic dashes and non-breaking spaces so patterns match."""
    return text.translate(_DASHES).replace(" ", " ").replace(" ", " ")


def provision_id(kind: str, title: int, section: str) -> str:
    if kind == "usc":
        return f"/us/usc/t{title}/s{section}"
    part, _, number = section.partition(".")
    return f"cfr-{title}-{part}-{number or '1'}"


def extract_citations(
    text: str,
    default_cfr_title: int | None = None,
    known_parts: dict[int, set[int]] | None = None,
    part_references: bool = False,
) -> list[tuple[str, int, str]]:
    """
    Return the citations found in *text*, in order of first appearance.

    default_cfr_title  Title that bare "§ x.y" references belong to (set when
                       the text is itself a CFR section).
    known_parts        {title: {part, …}} used to accept bare "§ x.y" in other
                       documents.
    part_references    Also treat "part 195" as a reference within
                       default_cfr_title.
    """
    text = normalise(text)
    found: list[tuple[int, tuple[str, int, str]]] = []

    for m in USC_RE.finditer(text):
        found.append((m.start(), ("usc", int(m.group(1)), m.group(2).rstrip("-"))))
    for m in USC_OF_TITLE_RE.finditer(text):
        found.append((m.start(), ("usc", int(m.group(2)), m.group(1).rstrip("-"))))
    for m in CFR_RE.finditer(text):
        found.append((m.start(), ("cfr", int(m.group(1)), m.group(2))))

    for m in SHORT_CFR_RE.finditer(text):
        section = m.group(1)
        part = int(section.split(".")[0])
        if default_cfr_title is not None:
            found.append((m.start(), ("cfr", default_cfr_title, section)))
            continue
        context = text[max(0, m.start() - _CONTEXT_CHARS): m.end() + _CONTEXT_CHARS]
        titles = re.findall(r"(\d+)\s+C\.?\s?F\.?\s?R\b", context)
        if titles:
            found.append((m.start(), ("cfr", int(titles[0]), section)))
            continue
        owners = [t for t, parts in (known_parts or {}).items() if part in parts]
        # Accept a known part number only when it identifies a single title
        if len(owners) == 1:
            found.append((m.start(), ("cfr", owners[0], section)))

    if part_references and default_cfr_title is not None:
        for m in PART_RE.finditer(text):
            # "1 CFR part 51" is already covered by CFR_RE with its own title
            if re.search(r"C\.?F\.?R\.?\s*$", text[max(0, m.start() - 10): m.start()]):
                continue
            found.append((m.start(), ("cfr", default_cfr_title, m.group(1))))

    found.sort(key=lambda item: item[0])
    return list(dict.fromkeys(c for _, c in found))
