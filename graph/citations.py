"""
Citation patterns and provision identifiers, shared by the graph ingesters,
document ingestion and retrieval.

A citation is a tuple (kind, title, section):
    ("usc", 26, "501")      →  provision id  USC-26-501
    ("cfr", 49, "192.611")  →  provision id  CFR-49-192-611
A CFR section of "192" (a whole part) resolves to that part's first section.
"""

import re

_DASHES = str.maketrans({c: "-" for c in "‐‑‒–—−"})

# 26 U.S.C. § 501   /   49 U.S.C. 60101   /   26 U.S.C. §§ 501
USC_RE = re.compile(r"(\d+)\s+U\.?\s?S\.?\s?C\.?(?!\s*A)\s*(?:§+\s*)?(\d+[A-Za-z0-9\-]*)")
# section 501 of title 26
USC_OF_TITLE_RE = re.compile(
    r"\bsections?\s+(\d+[A-Za-z0-9\-]*)(?:\([A-Za-z0-9]+\))*\s+of\s+title\s+(\d+)",
    re.IGNORECASE,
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

# Parts that make a bare "§ x.y" recognisable even before anything is loaded
PHMSA_PARTS = {49: [191, 192, 193, 194, 195, 196, 197, 198, 199]}  # Pipeline safety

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


def source_key(node_id: str) -> str:
    """The loaded source a provision belongs to, named as in the graph registry."""
    if m := _USC_ID_RE.match(node_id):
        return f"USC-{m.group(1)}"
    if m := _CFR_ID_RE.match(node_id):
        return f"CFR-{m.group(1)}-{m.group(2)}"
    return "Incorporated standards"


def cite_for(node_id: str) -> str:
    """The printed citation for a provision id."""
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

    default_cfr_title  Title that bare "§ x.y" references belong to (set when
                       the text is itself a CFR section).
    known_parts        {title: {part, …}} used to accept bare "§ x.y" in other
                       documents.
    part_references    Also treat "part 195" as a reference within
                       default_cfr_title.
    whole_parts        Include citations to a whole part ("49 CFR Part 192").
    """
    text = normalise(text)
    found: list[tuple[int, tuple[str, int, str]]] = []

    for m in USC_RE.finditer(text):
        found.append((m.start(), ("usc", int(m.group(1)), m.group(2).rstrip("-"))))
    for m in USC_OF_TITLE_RE.finditer(text):
        found.append((m.start(), ("usc", int(m.group(2)), m.group(1).rstrip("-"))))
    full_cfr = list(CFR_RE.finditer(text))
    for m in full_cfr:
        if whole_parts or "." in m.group(2):
            found.append((m.start(), ("cfr", int(m.group(1)), m.group(2))))
    titles_named = [
        (m.start(), int(m.group(1)))
        for m in re.finditer(r"(\d+)\s+C\.?\s?F\.?\s?R\b", text)
    ]

    for m in SHORT_CFR_RE.finditer(text):
        if any(f.start() <= m.start() < f.end() for f in full_cfr):
            continue  # already read as part of "49 C.F.R. § 192.611"
        section = m.group(1)
        part = int(section.split(".")[0])
        if default_cfr_title is not None:
            found.append((m.start(), ("cfr", default_cfr_title, section)))
            continue
        # The closest "N CFR" nearby, preferring one that comes before
        nearby = [
            (at > m.start(), abs(at - m.start()), title)
            for at, title in titles_named
            if abs(at - m.start()) <= _CONTEXT_CHARS
        ]
        if nearby:
            found.append((m.start(), ("cfr", min(nearby)[2], section)))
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
