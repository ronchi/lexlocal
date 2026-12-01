"""Subsections in the legal graph: parsing, storing and querying."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from graph.cfr_ingestion import parse_part
from graph.explore import neighbourhood
from graph.lexlocal_query import get_neighborhood
from graph.query import (
    get_neighbors, get_provisions, resolve_provisions, scope_text_sections,
    scope_to_lancedb_filter, search_provisions,
)
from graph.store import delete_source, store_provisions
from graph.usc_ingestion import parse_uslm, same_title_references

CFR_XML = b"""<DIV5 TYPE="PART">
<DIV8 N="9.1" TYPE="SECTION"><HEAD>\xc2\xa7 9.1 Filing.</HEAD>
<P>(a) <I>General.</I> See \xc2\xa7 9.2(b)(1).</P>
<P>(b)-(g) [Reserved]</P>
<P>(h) <I>Fees</I>\xe2\x80\x94(1) <I>Amount.</I> Set by 35 U.S.C. 41(a).</P>
<P>(2) Payment includes:</P>
<P>(i) Cash; or</P>
<P>(ii) Check, if:</P>
<P>(A) Certified; and</P>
<P>(<I>1</I>) Drawn on a bank.</P>
<P>(i) <I>Refunds.</I> (1) A refund is made on request.</P>
<P>(j) This does not apply to: (1) Gifts;</P>
<P>(2) Loans.</P>
</DIV8>
<DIV8 N="9.2" TYPE="SECTION"><HEAD>\xc2\xa7 9.2 Definitions.</HEAD>
<P>(a) Words have their usual meaning.</P>
<P>(b) As used here:</P>
<P><I>Fee</I> means a charge for:</P>
<P>(1) Filing.</P>
</DIV8>
</DIV5>"""

USC_XML = b"""<uscDoc xmlns="http://xml.house.gov/schemas/uslm/1.0">
<section identifier="/us/usc/t99/s1"><num>1</num><heading>Rules</heading>
 <subsection identifier="/us/usc/t99/s1/a"><num value="a">(a)</num>
  <heading>Scope.\xe2\x80\x94</heading>
  <content>See <ref href="/us/usc/t99/s2/b/1">section 2(b)(1)</ref>.</content>
 </subsection>
 <subsection identifier="/us/usc/t99/s1/b"><num value="b">(b)</num>
  <chapeau>Except under <ref href="/us/usc/t99/s1/a">subsection (a)</ref>:</chapeau>
  <paragraph identifier="/us/usc/t99/s1/b/1"><num value="1">(1)</num>
   <content>a thing.</content></paragraph>
 </subsection>
</section>
<section identifier="/us/usc/t99/s2"><num>2</num><heading>More</heading>
 <subsection identifier="/us/usc/t99/s2/b"><num value="b">(b)</num>
  <paragraph identifier="/us/usc/t99/s2/b/1"><num value="1">(1)</num>
   <content>text under section 3 of this title.</content></paragraph>
 </subsection>
</section>
<section identifier="/us/usc/t99/s3"><num>3</num><heading>Last</heading>
 <paragraph identifier="/us/usc/t99/s3/1"><num value="1">(1)</num><content>x</content>
  <subparagraph identifier="/us/usc/t99/s3/1/A"><num value="A">(A)</num>
   <content>y</content></subparagraph></paragraph>
</section>
<section identifier="/us/usc/t99/s3\xe2\x80\x931"><num>3-1</num><heading>Other</heading>
 <content>Separate section.</content></section>
</uscDoc>"""


def subsections(provision):
    return {s["id"]: s for s in provision["subsections"]}


class CfrOutline(unittest.TestCase):
    def setUp(self):
        self.first, self.second = parse_part(CFR_XML, 99, 9)

    def test_levels_are_inferred(self):
        self.assertEqual(
            [i.removeprefix("CFR-99-9-1-") for i in subsections(self.first)],
            ["a", "b", "h", "h-1", "h-2", "h-2-i", "h-2-ii", "h-2-ii-A",
             "h-2-ii-A-1", "i", "i-1", "j", "j-1", "j-2"],
        )

    def test_cite_parent_and_references(self):
        found = subsections(self.first)
        deep = found["CFR-99-9-1-h-2-ii-A-1"]
        self.assertEqual(deep["cite"], "99 C.F.R. § 9.1(h)(2)(ii)(A)(1)")
        self.assertEqual(deep["parent"], "CFR-99-9-1-h-2-ii-A")
        self.assertEqual(
            found["CFR-99-9-1-a"]["refs"], ["CFR-99-9-2", "CFR-99-9-2-b-1"])
        self.assertEqual(
            found["CFR-99-9-1-h-1"]["refs"], ["USC-35-41", "USC-35-41-a"])

    def test_numbering_inside_a_definition_is_left_out(self):
        self.assertEqual(
            list(subsections(self.second)), ["CFR-99-9-2-a", "CFR-99-9-2-b"])


class UslmSubsections(unittest.TestCase):
    def test_every_level_and_both_ids(self):
        first = parse_uslm(USC_XML, 99)[0]
        found = subsections(first)
        self.assertEqual(
            list(found), ["USC-99-1-a", "USC-99-1-b", "USC-99-1-b-1"])
        self.assertEqual(found["USC-99-1-a"]["title"], "Scope")
        self.assertEqual(found["USC-99-1-b-1"]["cite"], "99 U.S.C. § 1(b)(1)")
        self.assertLessEqual(
            {"USC-99-2", "USC-99-2-b-1"}, set(found["USC-99-1-a"]["refs"]))

    def test_same_title_references_keep_subsections(self):
        self.assertEqual(
            same_title_references("sections 102(a)(1) and 111 of this title"),
            [("102", ["a", "1"]), ("111", [])],
        )


class Graph(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.db = cls.folder.name
        store_provisions(parse_uslm(USC_XML, 99), "USC-99-", cls.db, lambda m: None)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def links(self, node_id):
        graph = get_neighbors([node_id], self.db, hops=1)
        return {(e["label"], e["to"]) for e in graph["edges"] if e["from"] == node_id}

    def test_citations_link_the_section_and_the_subsection(self):
        for source in ("USC-99-1", "USC-99-1-a"):
            self.assertLessEqual(
                {("CITES", "USC-99-2"), ("CITES", "USC-99-2-b-1")}, self.links(source))

    def test_links_within_a_section(self):
        self.assertIn(("CITES", "USC-99-1-a"), self.links("USC-99-1-b"))
        self.assertNotIn(("CITES", "USC-99-1-a"), self.links("USC-99-1"))
        self.assertNotIn(("CITES", "USC-99-1"), self.links("USC-99-1-b"))

    def test_a_section_number_wins_over_a_subsection_written_the_same(self):
        [found] = get_provisions(["USC-99-3-1"], self.db)
        self.assertEqual(found["title"], "Other")
        parts = get_neighbors(["USC-99-3"], self.db, hops=0, parts=True)
        self.assertNotIn(
            ("USC-99-3", "USC-99-3-1"),
            {(e["from"], e["to"]) for e in parts["edges"] if e["label"] == "CONTAINS"},
        )
        # Its own part hangs from the section instead
        parts = get_neighbors(["USC-99-3-1-A"], self.db, hops=0, parts=True)
        self.assertIn(
            ("USC-99-3", "USC-99-3-1-A"),
            {(e["from"], e["to"]) for e in parts["edges"]},
        )

    def test_scope_on_a_subsection(self):
        allowed = set(scope_to_lancedb_filter(["USC-99-1-b"], 0, self.db))
        self.assertEqual(allowed, {"USC-99-1-b", "USC-99-1-b-1"})
        self.assertEqual(
            scope_text_sections(list(allowed), self.db), ["USC-99-1"])
        self.assertEqual(scope_text_sections(["USC-99-1"], self.db), [])

    def test_containment_is_not_a_hop(self):
        allowed = set(scope_to_lancedb_filter(["USC-99-2-b"], 1, self.db))
        self.assertEqual(
            allowed, {"USC-99-2-b", "USC-99-2-b-1", "USC-99-3"})
        graph = get_neighbors(["USC-99-3"], self.db, hops=1)
        self.assertEqual([n["id"] for n in graph["nodes"]], ["USC-99-3"])

    def test_search_finds_a_cited_subsection_first(self):
        found = search_provisions("99 U.S.C. 1(b)(1)", self.db)
        self.assertEqual(
            [p["id"] for p in found[:2]], ["USC-99-1-b-1", "USC-99-1"])

    def test_expand_accepts_ids_and_citations(self):
        def resolve(text):
            return resolve_provisions(text, self.db)

        self.assertEqual(resolve(" USC-99-1-b "), (["USC-99-1-b"], []))
        self.assertEqual(resolve("99 U.S.C. § 1(b)(1)"), (["USC-99-1-b-1"], []))
        self.assertEqual(
            resolve("99 USC 1, 2"), (["USC-99-1", "USC-99-2"], []))
        # A missing subsection gives its section; a missing section is reported
        self.assertEqual(
            resolve("99 U.S.C. 1(z)"), (["USC-99-1"], ["USC-99-1-z"]))
        self.assertEqual(resolve("99 U.S.C. 77"), ([], ["USC-99-77"]))
        for text in ("underground", "USC-99", ""):
            self.assertEqual(resolve(text), ([], []))

    def test_gaps_and_explorer_neighbours_are_sections(self):
        overlay = get_neighborhood(["USC-99-1"], self.db, hops=1)
        self.assertEqual([n["id"] for n in overlay["neighbor_nodes"]], ["USC-99-2"])
        explored = neighbourhood(["USC-99-1-a"], ["USC-99"], 1, self.db)
        self.assertEqual(
            [n["id"] for n in explored["nodes"]], ["USC-99-1-a", "USC-99-2"])

    def test_reload_and_delete(self):
        with tempfile.TemporaryDirectory() as db:
            sections = parse_uslm(USC_XML, 99)
            first = store_provisions(sections, "USC-99-", db, lambda m: None)
            again = store_provisions(
                parse_uslm(USC_XML, 99), "USC-99-", db, lambda m: None)
            self.assertEqual(first, again)
            parts = get_neighbors(["USC-99-1"], db, hops=0, parts=True)
            contains = [e for e in parts["edges"] if e["label"] == "CONTAINS"]
            self.assertEqual(len(contains), 2)  # no repeated links
            self.assertTrue(delete_source("USC-99", db))
            self.assertEqual(get_provisions(["USC-99-1-b-1"], db), [])


if __name__ == "__main__":
    unittest.main()
