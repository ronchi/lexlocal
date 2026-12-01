"""
Works out the subsections of a C.F.R. section.

eCFR XML marks no hierarchy: a section is a flat run of paragraphs that begin
"(a)", "(1)", "(ii)" and so on.  The levels are inferred from the order the
C.F.R. uses (1 C.F.R. § 8 and the Federal Register drafting rules):

    (a)  →  (1)  →  (i)  →  (A)  →  (1) in italics  →  (i) in italics

Older Treasury regulations use italic letters in the place of capitals.

A marker is accepted only if it continues a level already open or starts the next
one down, so a stray "(a)" inside an example is not taken for a new subsection.
"""

import re

# Italic text is handed in wrapped in these two characters
ITALIC_START, ITALIC_END = "\x02", "\x03"

_LETTER, _DIGIT, _ROMAN, _UPPER, _ITALIC_DIGIT, _ITALIC_ROMAN = range(6)
# Largest jump accepted within a level, for removed or reserved paragraphs
_MAX_GAP = 8

_MARKER_RE = re.compile(
    rf"\s*\(\s*({ITALIC_START}?)\s*([A-Za-z0-9]{{1,6}})\s*{ITALIC_END}?\s*\)"
)
# "(c)-(f) [Reserved]", "(a) through (c)"
_RANGE_RE = re.compile(
    rf"\s*(?:-|–|—|through|to)\s*\(\s*{ITALIC_START}?([A-Za-z0-9]{{1,6}}){ITALIC_END}?\s*\)"
)
# The italic heading that may stand between two markers: "(b) Heading—(1) …"
_HEADING_RE = re.compile(rf"\s*{ITALIC_START}([^{ITALIC_END}]*){ITALIC_END}")
_AFTER_HEADING_RE = re.compile(r"\s*[.:;]?\s*[-–—]*\s*(?=\()")
_ROMAN_RE = re.compile(r"x{0,3}(?:ix|iv|v?i{0,3})")
_ROMAN_VALUES = {"i": 1, "v": 5, "x": 10}


def _roman(value: str) -> int:
    if not value or not _ROMAN_RE.fullmatch(value):
        return 0
    total = 0
    for char, following in zip(value, value[1:] + " "):
        n = _ROMAN_VALUES[char]
        total += -n if _ROMAN_VALUES.get(following, 0) > n else n
    return total


def _letter(value: str) -> int:
    """a=1 … z=26, aa=27 …; 0 for anything else."""
    if not value.isalpha() or len(set(value)) != 1 or len(value) > 3:
        return 0
    return ord(value[0].lower()) - ord("a") + 1 + 26 * (len(value) - 1)


def _candidates(value: str, italic: bool) -> list[tuple[int, int]]:
    """The (level, position in sequence) a marker could stand for."""
    if value.isdigit():
        return [(_ITALIC_DIGIT if italic else _DIGIT, int(value))]
    if value.islower():
        found = []
        if italic:
            if _roman(value):
                found.append((_ITALIC_ROMAN, _roman(value)))
            if _letter(value):
                found.append((_UPPER, _letter(value)))
            return found
        if _letter(value):
            found.append((_LETTER, _letter(value)))
        if _roman(value):
            found.append((_ROMAN, _roman(value)))
        return found
    if value.isupper() and _letter(value):
        return [(_UPPER, _letter(value))]
    return []


def run_on_marker(paragraph: str, following: str) -> tuple | None:
    """
    A first item that runs on from its introduction, as in "(b) This section does
    not apply to: (1) Manifolds;", recognised when the next paragraph is "(2)".
    """
    first = {"2": "1", "ii": "i", "B": "A"}.get(following)
    if first and re.search(rf"[:—]\s*\({first}\)\s", paragraph):
        return first, False, "", ""
    return None


def leading_markers(paragraph: str) -> list[tuple[str, bool, str, str]]:
    """
    The markers a paragraph opens with, as (value, italic, range end, heading).
    "(b) Heading—(1) Text" gives two.
    """
    found: list[tuple[str, bool, str, str]] = []
    position = 0
    while m := _MARKER_RE.match(paragraph, position):
        position = m.end()
        end = ""
        if span := _RANGE_RE.match(paragraph, position):
            end, position = span.group(1), span.end()
        heading = ""
        if title := _HEADING_RE.match(paragraph, position):
            heading = title.group(1).strip(" .:;-–—")
            after = _AFTER_HEADING_RE.match(paragraph, title.end())
            position = after.end() if after else title.end()
        found.append((m.group(2), bool(m.group(1)), end, heading))
    return found


class Outline:
    """
    Reads the paragraphs of one section in order and records its subsections.
    """

    def __init__(self) -> None:
        # Open levels, outermost first: (level, position, value)
        self._open: list[tuple[int, int, str]] = []
        # True after a definition or example, whose own numbering is not part
        # of the section's outline
        self._aside = False

    def unmarked(self, paragraph: str) -> None:
        """A paragraph with no marker; a definition or example starts an aside."""
        text = paragraph.lstrip()
        if text.startswith(ITALIC_START) or text.lower().startswith("example"):
            self._aside = True

    def _fits(self, level: int, position: int) -> int:
        """
        How well a marker continues the outline: 0 not at all, 2 the very next
        in sequence or the first of a new level, 1 after a gap.
        """
        for open_level, open_position, _ in self._open:
            if open_level == level:
                gap = position - open_position
                if 0 < gap <= _MAX_GAP:
                    return 2 if gap == 1 else 1
                return 0
        if self._aside and level != _LETTER:
            return 0
        if not self._open:
            # A section starts at (a), or at (1) when it has no lettered level
            if level in (_LETTER, _DIGIT) and position <= 2:
                return 2 if position == 1 else 1
            return 0
        deepest = self._open[-1][0]
        # One level down; roman numerals may follow letters directly
        steps_down = level == deepest + 1 or (deepest == _LETTER and level == _ROMAN)
        return 2 if steps_down and position == 1 else 0

    def _choose(self, options: list, following: str) -> tuple[int, int] | None:
        scored = [(self._fits(*o), o) for o in options]
        scored = [(score, o) for score, o in scored if score]
        if not scored:
            return None
        best = max(score for score, _ in scored)
        tied = [o for score, o in scored if score == best]
        if len(tied) > 1 and following:
            # "(i)" after "(h)(1)": the next marker settles letter or numeral,
            # by being the next in the same sequence or else the first below it
            later = _candidates(following, False)
            for level, position in tied:
                if (level, position + 1) in later:
                    return level, position
            for level, position in tied:
                if (level + 1, 1) in later:
                    return level, position
        # Otherwise prefer the deeper reading
        return max(tied)

    def add(
        self, value: str, italic: bool, range_end: str = "", following: str = "",
        more: bool = False,
    ) -> list[str] | None:
        """
        Place a marker.  Returns the levels of the subsection it opens, such as
        ["a", "1"], or None if it does not fit the outline.  *more* says that
        another marker follows in the same paragraph, as in "(b)(9)", where the
        first may only repeat a level that is already open.
        """
        options = _candidates(value, italic)
        choice = self._choose(options, following)
        if choice is None:
            for index, (level, position, _) in enumerate(self._open):
                if more and (level, position) in options:
                    del self._open[index + 1:]
                    return [entry[2] for entry in self._open]
            return None
        level, position = choice
        if range_end:
            for end_level, end_position in _candidates(range_end, italic):
                if end_level == level and end_position > position:
                    position = end_position
        self._open = [entry for entry in self._open if entry[0] < level]
        levels = [entry[2] for entry in self._open] + [value]
        self._open.append((level, position, value))
        self._aside = False
        return levels
