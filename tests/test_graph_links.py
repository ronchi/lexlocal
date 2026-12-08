"""Double-clicking a node in LexGraph opens its web page."""

import html
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from graph.citations import case_url, current_url, usc_url
from graph.visualize import build_page, render_graph_html, render_kb_citation_map

GRAPH = {
    "nodes": [
        {"id": "A", "cite": "a", "url": "https://example.test/a?x=1&y=2"},
        {"id": "B", "cite": "b", "url": "javascript:alert(1)"},
        {"id": "C", "cite": "c", "url": ""},
    ],
    "edges": [],
}


class Links(unittest.TestCase):
    def test_only_web_addresses_can_be_opened(self):
        page = build_page(GRAPH, set(), "400px")
        links = page.split("window.lxUrls = ")[1].split(";</script>")[0]
        self.assertEqual(links, '{"A": "https://example.test/a?x=1&y=2"}')

    def test_links_saved_by_earlier_loads_are_brought_up_to_date(self):
        old = ("https://uscode.house.gov/view.xhtml?req=granuleid:USC-prelim-"
               "title42-section2000e-2&num=0&edition=prelim")
        self.assertEqual(current_url(old), usc_url(42, "2000e-2"))
        self.assertEqual(
            usc_url(42, "2000e-2"), "https://uscode.house.gov/us/usc/t42/s2000e-2")
        other = "https://www.ecfr.gov/current/title-49/part-192/section-192.611"
        self.assertEqual(current_url(other), other)
        self.assertEqual(current_url(None), "")

    def test_cases_link_to_courtlistener(self):
        self.assertEqual(
            case_url("CASE-US-531-98"), "https://www.courtlistener.com/c/U.S./531/98/")
        self.assertEqual(
            case_url("CASE-F3D-123-456"), "https://www.courtlistener.com/c/F.3d/123/456/")
        self.assertEqual(
            case_url("CASE-SCT-100-200"),
            "https://www.courtlistener.com/c/S.%20Ct./100/200/")
        self.assertEqual(case_url("CASE-NOSUCHREPORTER-1-2"), "")
        self.assertEqual(case_url("USC-35-102"), "")

    def test_the_citation_map_opens_cases_only(self):
        drawing = html.unescape(
            render_kb_citation_map(["CASE-US-531-98", "USC-35-102"], ["kb"]))
        self.assertIn(
            '{"CASE-US-531-98": "https://www.courtlistener.com/c/U.S./531/98/"}', drawing)
        self.assertIn("allow-popups", drawing)
        self.assertNotIn("allow-same-origin", drawing)
        plain = render_kb_citation_map(["USC-35-102"], ["kb"])
        self.assertNotIn("allow-popups", plain)

    def test_the_drawing_may_open_new_tabs(self):
        frame = html.unescape(render_graph_html(GRAPH).split("srcdoc=")[0])
        self.assertIn(
            'sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox"',
            frame)
        self.assertNotIn("allow-same-origin", frame)


if __name__ == "__main__":
    unittest.main()
