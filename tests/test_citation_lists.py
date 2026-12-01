"""Every section named in a list of citations is tagged."""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from config import parse_usc_title
from graph.citations import extract_citations
from rag.citations import chunk_tags, extract_provision_ids


class Lists(unittest.TestCase):
    def assertTags(self, text, *expected, **kwargs):
        self.assertEqual(extract_provision_ids(text, **kwargs), list(expected), text)

    def usc35(self, text, *sections):
        self.assertTags(text, *(f"USC-35-{s}" for s in sections))

    def test_usc_lists(self):
        for text in (
            "35 U.S.C. §§ 102, 103, and 112",
            "35 U.S.C. §§ 102, 103 and 112",
            "35 U.S.C. §§ 102, 103, & 112 require more.",
            "35 USC 102, 103, 112",
            "35 U.S.C. § 102, § 103, or § 112",
            "sections 102, 103, and 112 of title 35",
            "Sections 102, 103, and 112 of Title 35, United States Code",
            "35 U.S.C. §§\n102,\n103, and\n112",
        ):
            self.usc35(text, "102", "103", "112")

    def test_subsections_in_a_list(self):
        self.usc35("35 U.S.C. §§ 102(a)(1), 103, and 112(b)", "102-a-1", "103", "112-b")
        self.usc35("35 U.S.C. §§ 102(a) and (b), 103", "102-a", "103")
        self.assertEqual(
            json.loads(chunk_tags("35 U.S.C. §§ 102(a), 112(b)")),
            ["USC-35-102", "USC-35-102-a", "USC-35-112", "USC-35-112-b"])
        self.assertTags(
            "15 U.S.C. §§ 78j(b), 78m, and 78t(a)",
            "USC-15-78j-b", "USC-15-78m", "USC-15-78t-a")

    def test_a_later_list_takes_the_title_named_before_it(self):
        self.usc35(
            "Under 35 U.S.C. § 101 and under §§ 102, 103, and 112, the claims fail.",
            "101", "102", "103", "112")

    def test_a_list_with_no_title_is_left_alone(self):
        self.assertTags("rejected under §§ 102, 103, and 112")
        self.assertTags("35 U.S.C. § 101. See Cal. Civ. Code §§ 1750, 1770.", "USC-35-101")
        self.assertTags("35 U.S.C. § 101; MPEP §§ 706, 2143.", "USC-35-101")

    def test_ranges_and_hyphenated_sections(self):
        self.usc35("35 U.S.C. §§ 102–105", "102", "105")
        self.usc35("sections 102–105 and 112 of title 35", "102", "105", "112")
        self.assertTags(
            "42 U.S.C. §§ 2000e-2 and 2000e-3", "USC-42-2000e-2", "USC-42-2000e-3")
        self.assertTags("42 U.S.C. § 300-1", "USC-42-300-1")
        self.assertLessEqual(
            {"USC-17-205", "USC-17-410", "USC-17-411", "USC-17-705"},
            set(extract_provision_ids("17 U.S.C. §§ 205, 410–11, 705.")))

    def test_regulations(self):
        three = ("CFR-49-192-5", "CFR-49-192-609", "CFR-49-192-611")
        self.assertTags("49 C.F.R. §§ 192.5, 192.609, and 192.611", *three)
        self.assertTags(
            "under §§ 192.5, 192.609 and 192.611", *three,
            known_parts={49: {192}})
        self.assertTags(
            "37 C.F.R. §§ 1.56, 41.37", "CFR-37-1-56", "CFR-37-41-37")
        self.assertTags(
            "49 CFR §§ 192.5(a) through (c), 192.611(b)",
            "CFR-49-192-5-a", "CFR-49-192-611-b")

    def test_both_kinds_in_one_sentence(self):
        self.assertTags(
            "35 U.S.C. §§ 102, 103; 37 C.F.R. §§ 1.56, 1.97",
            "USC-35-102", "USC-35-103", "CFR-37-1-56", "CFR-37-1-97")

    def test_numbers_that_are_not_sections(self):
        for tail in (
            "and 3 other grounds", ", 2 years later", ", 12 claims", ", 2011",
            ", January 5", ", 100 percent", "and 12 months",
        ):
            self.usc35(f"35 U.S.C. § 102{' ' if tail[0] != ',' else ''}{tail}", "102")
        self.assertIn(
            "CASE-F3D-103-1538",
            extract_provision_ids("35 U.S.C. § 102, 103 F.3d 1538"))
        self.assertNotIn(
            "USC-35-103", extract_provision_ids("35 U.S.C. §§ 102, 103 F.3d 1538"))
        self.assertTags("49 CFR 192.5, 2.5 inches", "CFR-49-192-5")

    def test_default_title_for_a_list_that_names_none(self):
        def tags(text, title="35"):
            return extract_provision_ids(text, default_usc_title=title)

        three = ["USC-35-102", "USC-35-103", "USC-35-112"]
        self.assertEqual(tags("rejected under §§ 102, 103, and 112."), three)
        self.assertEqual(
            tags("rejected under §§ 102(a) and 103 of the Patent Act."),
            ["USC-35-102-a", "USC-35-103"])
        self.assertEqual(
            json.loads(chunk_tags("see §§ 102(a), 103", default_usc_title="35")),
            ["USC-35-102", "USC-35-102-a", "USC-35-103"])
        self.assertEqual(tags("§§ 5, 7", "5a"), ["USC-5a-5", "USC-5a-7"])

    def test_a_blank_default_tags_nothing(self):
        self.assertEqual(chunk_tags("under §§ 102 and 103", default_usc_title=""), "[]")

    def test_a_named_title_comes_before_the_default(self):
        for text in (
            "29 U.S.C. § 201 and §§ 206, 207",
            "§§ 206 and 207 of title 29",
            "29 U.S.C. §§ 206, 207",
        ):
            found = extract_provision_ids(text, default_usc_title="35")
            self.assertTrue(
                found and all(i.startswith("USC-29-") for i in found), (text, found))

    def test_the_default_leaves_other_law_alone(self):
        for text in (
            "Cal. Civ. Code §§ 1750, 1770",
            "Del. Code tit. 8, §§ 141, 142",
            "6 Del. C. §§ 141, 142",
            "MPEP §§ 706, 2143",
            "the Lanham Act §§ 32 and 43",
            "§§ 32 and 43 of the Lanham Act",
            "§§ 3 and 4 of this Agreement",
            "§§ 3(a) and 4 hereof",
            "§§ 17.45, 17.46",
            "see § 102",
            "49 C.F.R. part 192; see §§ 5, 7",
        ):
            self.assertEqual(
                [i for i in extract_provision_ids(text, default_usc_title="35")
                 if i.startswith("USC-")], [], text)

    def test_title_setting(self):
        self.assertEqual(
            [parse_usc_title(v) for v in (" 35 ", "035", "5A", "", None)],
            ["35", "35", "5a", "", ""])
        for bad in ("0", "55", "thirty-five", "35 U.S.C."):
            with self.assertRaises(ValueError):
                parse_usc_title(bad)

    def test_lists_of_parts_for_the_graph(self):
        self.assertEqual(
            extract_citations("49 CFR Parts 192, 193, and 195"),
            [("cfr", 49, "192"), ("cfr", 49, "193"), ("cfr", 49, "195")])


if __name__ == "__main__":
    unittest.main()
