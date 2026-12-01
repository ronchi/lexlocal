"""
The same provision must get the same id from document tagging (rag/citations.py)
and from LexGraph's ingestion (the parsers that write the graph).  This is the
likeliest place for the two programs to drift apart.

    uv run python -m unittest discover tests
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from graph.cfr_ingestion import parse_part
from graph.usc_ingestion import parse_uslm
from rag.citations import (
    chunk_tags, drop_subsections, extract_provision_ids, find_citations, parse_ids,
)

USLM = b"""<uscDoc xmlns="http://xml.house.gov/schemas/uslm/1.0"><main>
<title identifier="/us/usc/t35">
<section identifier="/us/usc/t35/s102"><num value="102">102.</num>
<heading>Conditions for patentability; novelty</heading>
<content>A person shall be entitled to a patent.</content></section>
</title></main></uscDoc>"""

ECFR = b"""<DIV5 N="192" TYPE="PART">
<DIV8 N="192.611" TYPE="SECTION">
<HEAD>&#167; 192.611 Change in class location.</HEAD>
<P>(a) Confirmation or revision of pressure.</P>
</DIV8></DIV5>"""


def graph_ids(text: str) -> list[str]:
    return [section for _, section in find_citations(text)]


class SameIdFromBothPaths(unittest.TestCase):
    def test_statute(self):
        ids = [p["id"] for p in parse_uslm(USLM, "35")]
        self.assertEqual(ids, ["USC-35-102"])
        for text in ("35 U.S.C. § 102", "35 U.S.C. 102", "35 USC § 102(a)",
                     "section 102 of title 35"):
            self.assertEqual(graph_ids(text), ids, text)

    def test_regulation(self):
        ids = [p["id"] for p in parse_part(ECFR, 49, 192)]
        self.assertEqual(ids, ["CFR-49-192-611"])
        for text in ("49 C.F.R. § 192.611", "49 CFR 192.611", "49 C.F.R. § 192.611(a)"):
            self.assertEqual(graph_ids(text), ids, text)


class Extraction(unittest.TestCase):
    def test_mixed_text(self):
        text = ("See 35 U.S.C. § 102(a), 49 C.F.R. § 192.611, and "
                "Bush v. Gore, 531 U.S. 98 (2000).")
        self.assertEqual(
            extract_provision_ids(text),
            ["USC-35-102-a", "CFR-49-192-611", "CASE-US-531-98"],
        )
        self.assertEqual(
            parse_ids(chunk_tags(text)),
            ["USC-35-102", "USC-35-102-a", "CFR-49-192-611", "CASE-US-531-98"],
        )

    def test_subsections(self):
        for text, expected in {
            "35 U.S.C. § 102(a)(1)": "USC-35-102-a-1",
            "49 C.F.R. § 192.611(a)": "CFR-49-192-611-a",
            "11 U.S.C. § 101(41)": "USC-11-101-41",
            "section 102(b) of title 35": "USC-35-102-b",
            "42 U.S.C. § 2000e-2(a)": "USC-42-2000e-2-a",
        }.items():
            self.assertEqual(extract_provision_ids(text), [expected], text)

    def test_a_year_is_not_a_subsection(self):
        self.assertEqual(
            extract_provision_ids("35 U.S.C. § 102(2018)"), ["USC-35-102"])

    def test_forms_eyecite_misses(self):
        self.assertEqual(
            extract_provision_ids("15 U.S.C. § 78j(b) and 37 CFR 1.56"),
            ["USC-15-78j-b", "CFR-37-1-56"],
        )

    def test_citation_broken_across_lines(self):
        self.assertEqual(
            extract_provision_ids("Bush v. Gore, 531\nU.S.\n98"), ["CASE-US-531-98"])

    def test_nothing_to_find(self):
        for text in ("", "   ", "No citations here.", None):
            self.assertEqual(extract_provision_ids(text), [])


class StoredValues(unittest.TestCase):
    def test_reads_old_and_new_formats(self):
        self.assertEqual(parse_ids("USC-1-1; USC-2-2"), ["USC-1-1", "USC-2-2"])
        self.assertEqual(parse_ids('["USC-1-1"]'), ["USC-1-1"])
        for empty in ("", "[]", None, "[broken"):
            self.assertEqual(parse_ids(empty), [])

    def test_drop_subsections_keeps_real_sections(self):
        ids = ["USC-35-102", "USC-35-102-a", "USC-42-2000e", "USC-42-2000e-2",
               "CFR-49-192-611", "CFR-49-192-611-a"]
        self.assertEqual(
            drop_subsections(ids, keep=["USC-42-2000e-2"]),
            ["USC-35-102", "USC-42-2000e", "USC-42-2000e-2", "CFR-49-192-611"],
        )


if __name__ == "__main__":
    unittest.main()
