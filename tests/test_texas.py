"""Texas statutes: ids, citations and reading the Legislature's chapter documents."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from graph import texas
from graph.citations import cite_for, source_key, subsection_citations
from graph.tx_ingestion import load_saved, parse_document, save_documents

LINK = "https://statutes.capitol.texas.gov/GetStatute.aspx?Code={}&amp;Value={}"


def _page(*paragraphs: str) -> str:
    return "<html><body><pre>" + "".join(paragraphs) + "</pre></body></html>"


def _anchor(name: str) -> str:
    return f'<p class="left"><a name="{name}"></a><a name="1.2"></a></p>'


def _heading(text: str, rest: str, indent: int = 7) -> str:
    return (f'<p style="text-indent:{indent}ex;" class="left">'
            f'<a href="x" style="color:inherit;font-weight:bold;">{text}</a>{rest}</p>')


def _para(text: str, indent: int) -> str:
    return f'<p style="text-indent:{indent}ex;" class="left">{text}</p>'


PENAL = _page(
    '<p class="center" style="font-weight:bold;">CHAPTER 22. ASSAULTIVE OFFENSES</p>',
    _anchor("22.01"),
    _heading("Sec. 22.01.  ASSAULT.", "  (a)  A person commits an offense if the person:"),
    _para("(1)  causes bodily injury; or", 13),
    _para("(2)  threatens, as described by Section "
          f'<a href="{LINK.format("FA", "71.003")}">71.003</a>(b), Family Code:', 13),
    _para("(A)  a spouse;  or", 19),
    _para("(B)  a child.", 19),
    _para("(b)  An offense under Subsection (a)(1) is a misdemeanor.", 7),
    '<p class="left">Acts 1973, 63rd Leg., p. 883.</p>',
    _anchor("22.011"),
    _heading("Sec. 22.011.", "  Sexual Assault. A person commits an offense if the person acts."),
)

CONSTITUTION = _page(
    _anchor("3.49-a"),
    _heading("Sec. 49-a.  FINANCIAL STATEMENTS.", "  The comptroller shall certify."),
    _anchor("3.49-d-1"),
    _heading("Sec. 49-d-1.  WATER.", "  See Section "
             f'<a href="{LINK.format("CN", "3.49-a")}">49-a</a>, Article III.'),
)


class Ids(unittest.TestCase):
    def test_section_ids_and_citations(self):
        self.assertEqual(texas.section_id("PE", "22.01"), "TX-PE-22.01")
        self.assertEqual(texas.section_id("CN", "1.13"), "TX-CN-1-13")
        self.assertEqual(texas.section_id("CN", "3.49-d-1"), "TX-CN-3-49d-1")
        self.assertEqual(cite_for("TX-PE-22.01"), "Tex. Penal Code § 22.01")
        self.assertEqual(cite_for("TX-GV-552.001"), "Tex. Gov't Code § 552.001")
        self.assertEqual(cite_for("TX-CN-1-13"), "Tex. Const. art. I, § 13")
        self.assertEqual(cite_for("TX-CV-4590i"), "Tex. Rev. Civ. Stat. art. 4590i")
        self.assertEqual(source_key("TX-PE-22.01-a"), "TX-PE")
        self.assertEqual(source_key("USC-35-102"), "USC-35")


class Citations(unittest.TestCase):
    def found(self, text):
        return [(full, section) for _, full, section in subsection_citations(text)]

    def test_code_first(self):
        self.assertEqual(
            self.found("Tex. Penal Code § 22.01(a)(1) and Texas Penal Code section 22.02"),
            [("TX-PE-22.01-a-1", "TX-PE-22.01"), ("TX-PE-22.02", "TX-PE-22.02")])
        self.assertEqual(
            self.found("Tex. Gov’t Code Ann. § 552.001"),
            [("TX-GV-552.001", "TX-GV-552.001")])
        self.assertEqual(
            self.found("Tex. Penal Code 22.01(a) but not Tex. Penal Code ch. 22 or Tex. Penal Code 22"),
            [("TX-PE-22.01-a", "TX-PE-22.01")])
        self.assertEqual(
            self.found("Tex. Bus. & Com. Code § 17.46(b)"),
            [("TX-BC-17.46-b", "TX-BC-17.46")])

    def test_section_first(self):
        self.assertEqual(
            self.found("Section 71.003, Family Code, and Article 38.23, Code of Criminal Procedure"),
            [("TX-FA-71.003", "TX-FA-71.003"), ("TX-CR-38.23", "TX-CR-38.23")])

    def test_another_states_code_is_not_read_as_texas(self):
        self.assertEqual(self.found("California Penal Code section 187"), [])
        self.assertEqual(self.found("Section 187, Penal Code"), [])

    def test_constitution(self):
        self.assertEqual(
            self.found("Tex. Const. art. I, § 13; Article III, Section 49-a of the Texas Constitution"),
            [("TX-CN-1-13", "TX-CN-1-13"), ("TX-CN-3-49a", "TX-CN-3-49a")])

    def test_federal_and_texas_together(self):
        self.assertEqual(
            self.found("35 U.S.C. § 102 and Tex. Civ. Prac. & Rem. Code § 16.003"),
            [("USC-35-102", "USC-35-102"), ("TX-CP-16.003", "TX-CP-16.003")])


class Parsing(unittest.TestCase):
    def setUp(self):
        self.sections = {p["id"]: p for p in parse_document(PENAL, "PE", 24)}

    def test_sections(self):
        self.assertEqual(list(self.sections), ["TX-PE-22.01", "TX-PE-22.011"])
        first = self.sections["TX-PE-22.01"]
        self.assertEqual(first["title"], "ASSAULT")
        self.assertEqual(first["source"], "TX")
        self.assertEqual(first["url"], texas.url_for("PE", "22.01"))
        self.assertIn("(2) threatens", first["body"])
        self.assertNotIn("Acts 1973", first["body"].split("\n")[0])

    def test_title_written_into_the_text(self):
        self.assertEqual(self.sections["TX-PE-22.011"]["title"], "Sexual Assault")

    def test_subsections_follow_the_indents(self):
        subs = {s["id"]: s["parent"] for s in self.sections["TX-PE-22.01"]["subsections"]}
        self.assertEqual(subs, {
            "TX-PE-22.01-a": "TX-PE-22.01",
            "TX-PE-22.01-a-1": "TX-PE-22.01-a",
            "TX-PE-22.01-a-2": "TX-PE-22.01-a",
            "TX-PE-22.01-a-2-A": "TX-PE-22.01-a-2",
            "TX-PE-22.01-a-2-B": "TX-PE-22.01-a-2",
            "TX-PE-22.01-b": "TX-PE-22.01",
        })
        cites = {s["id"]: s["cite"] for s in self.sections["TX-PE-22.01"]["subsections"]}
        self.assertEqual(cites["TX-PE-22.01-a-2-A"], "Tex. Penal Code § 22.01(a)(2)(A)")

    def test_references_come_from_links_with_their_subsections(self):
        first = self.sections["TX-PE-22.01"]
        self.assertEqual(first["refs"], ["TX-FA-71.003-b", "TX-FA-71.003"])
        sub = {s["id"]: s for s in first["subsections"]}
        self.assertEqual(sub["TX-PE-22.01-a-2"]["refs"], ["TX-FA-71.003-b", "TX-FA-71.003"])
        self.assertEqual(sub["TX-PE-22.01-a-1"]["refs"], [])

    def test_constitution_sections(self):
        found = {p["id"]: p for p in parse_document(CONSTITUTION, "CN", 5)}
        self.assertEqual(list(found), ["TX-CN-3-49a", "TX-CN-3-49d-1"])
        self.assertEqual(found["TX-CN-3-49a"]["section"], "49a")
        self.assertEqual(found["TX-CN-3-49d-1"]["refs"], ["TX-CN-3-49a"])


class Saving(unittest.TestCase):
    def test_a_saved_code_reads_back_the_same(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tx_code_PE.xml"
            save_documents(path, "PE", 24, {"PE/htm/PE.22.htm": PENAL + "\x0b"})
            ids = [p["id"] for p in load_saved(path)]
        self.assertEqual(ids, ["TX-PE-22.01", "TX-PE-22.011"])

    def test_knowledge_bases_accept_the_file(self):
        from rag.statutes import is_statute_file
        self.assertTrue(is_statute_file(Path("tx_code_PE.xml")))
        self.assertFalse(is_statute_file(Path("tx_code_penal.xml")))


if __name__ == "__main__":
    unittest.main()
