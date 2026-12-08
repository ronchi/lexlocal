"""The alphabetical list of authorities cited in knowledge bases."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from rag.citation_list import build_table, render_table


class Table(unittest.TestCase):
    def setUp(self):
        self.rows = build_table({
            "USC-35-102-a-1": ["1"], "USC-35-102": ["2", "1"], "USC-9-2": ["3"],
            "USC-42-1395w-4": ["4"], "CFR-49-192-611-a": ["5"],
            "TX-PE-22.01-a-1": ["6"], "TX-CN-1-13": ["7"],
            "CASE-F3D-12-34": ["8"], "CASE-US-531-98": ["9"],
        })

    def test_order_and_grouping(self):
        self.assertEqual([r["cite"] for r in self.rows], [
            "Tex. Const. art. I, § 13", "9 U.S.C. § 2", "35 U.S.C. § 102",
            "42 U.S.C. § 1395w-4", "Tex. Penal Code § 22.01",
            "49 C.F.R. § 192.611", "12 F.3d 34", "531 U.S. 98",
        ])

    def test_subsections_fold_into_their_section(self):
        row = next(r for r in self.rows if r["cite"] == "35 U.S.C. § 102")
        self.assertEqual(row["subsections"], ["(a)(1)"])
        self.assertEqual(row["mentions"], 2)

    def test_links(self):
        urls = {r["cite"]: r["url"] for r in self.rows}
        self.assertEqual(urls["531 U.S. 98"], "https://www.courtlistener.com/c/U.S./531/98/")
        self.assertIn("ecfr.gov/current/title-49/part-192/section-192.611",
                      urls["49 C.F.R. § 192.611"])
        self.assertIn("Code=PE&Value=22.01", urls["Tex. Penal Code § 22.01"])

    def test_citations_courtlistener_lacks_go_to_scholar(self):
        from graph.citations import case_link
        scholar = "https://scholar.google.com/scholar?hl=en&as_sdt=2006&q="
        self.assertEqual(case_link("CASE-WL-1996-383927"), scholar + "%221996%20WL%20383927%22")
        self.assertEqual(case_link("CASE-USPQ2DBNA-2023-1057"),
                         scholar + "%222023%20USPQ2d%201057%22")
        self.assertEqual(case_link("CASE-OG-116-1185"), scholar + "%22116%20O.G.%201185%22")
        self.assertTrue(case_link("CASE-US-531-98").startswith("https://www.courtlistener.com/c/"))

    def test_html(self):
        page = render_table(self.rows)
        self.assertIn("Statutes (4)", page)
        self.assertIn("No citations found", render_table([]))


if __name__ == "__main__":
    unittest.main()
