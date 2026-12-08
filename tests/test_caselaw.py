import json
from urllib.parse import parse_qs, urlparse

from graph import caselaw
from graph.visualize import build_page


def test_usc_spellings_include_subsection_and_whole_section():
    s = caselaw.spellings("35 U.S.C. § 102(b)(1)")
    assert "35 U.S.C. § 102(b)(1)" in s and "35 USC 102(b)(1)" in s
    assert all(x.endswith("102") for x in caselaw.spellings("35 U.S.C. § 102(b)(1)", include_subsection=False))


def test_cfr_and_texas_spellings():
    assert "49 CFR 192.611(a)" in caselaw.spellings("49 C.F.R. § 192.611(a)")
    tx = caselaw.spellings("Tex. Penal Code § 22.01(a)(1)")
    assert "Tex. Penal Code § 22.01(a)(1)" in tx and "Penal Code section 22.01(a)(1)" in tx
    assert len(tx) <= caselaw.MAX_VARIANTS
    const = caselaw.spellings("Tex. Const. art. I, § 13")
    assert "Texas Constitution article I, section 13" in const


def test_unknown_citation_gives_nothing():
    assert caselaw.spellings("ASME B31.8") == []
    assert caselaw.web_url("ASME B31.8") == ""


def test_web_url_is_newest_first_and_quotes_phrases():
    url = caselaw.web_url("35 U.S.C. § 102(b)")
    q = parse_qs(urlparse(url).query)
    assert url.startswith("https://www.courtlistener.com/?")
    assert q["order_by"] == ["dateFiled desc"] and q["type"] == ["o"]
    assert q["q"][0].startswith('"35 U.S.C. § 102(b)" OR ')
    assert "court" not in q
    tx = parse_qs(urlparse(caselaw.web_url("Tex. Penal Code § 22.01", texas_state_only=True)).query)
    assert {"tex", "texcrimapp", "txctapp1", "txctapp14"} <= set(tx["court"][0].split())


def test_page_offers_right_click_for_searchable_nodes_only():
    graph = {"nodes": [
        {"id": "USC-35-102", "cite": "35 U.S.C. § 102", "title": "x", "source": "USC", "url": ""},
        {"id": "TX-PE-22.01", "cite": "Tex. Penal Code § 22.01", "title": "x", "source": "TX", "url": ""},
        {"id": "STD-ASME", "cite": "ASME B31.8", "title": "x", "source": "DOC", "url": ""},
    ], "edges": []}
    page = build_page(graph, set(), "400px")
    assert 'network.on("oncontext"' in page
    marker = "window.lxCase = "
    blob = page[page.index(marker) + len(marker): page.index(";</script>", page.index(marker))]
    cases = json.loads(blob)
    assert set(cases) == {"USC-35-102", "TX-PE-22.01"}
    assert cases["TX-PE-22.01"]["texasUrl"] and not cases["USC-35-102"]["texasUrl"]
