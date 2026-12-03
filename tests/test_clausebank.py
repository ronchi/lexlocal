import json

from clausebank.bank import Bank
from clausebank.sec import (Exhibit, SecClient, SecError, exhibit_from_hit, parse_filing_index,
                            valid_user_agent)
from clausebank.segment import (classify, governing_law, html_to_paragraphs, split_clauses)

AGREEMENT = """<html><body>
<p><b>CONSULTING AGREEMENT</b></p>
<p>This Consulting Agreement is entered into by Alpha Corp and Beta LLC.</p>
<p>ARTICLE VIII MISCELLANEOUS</p>
<p><b>Section 8.1. Governing Law.</b> This Agreement shall be governed by and construed in accordance
with the laws of the State of Texas, without regard to its conflict of laws principles, and the parties consent to it.</p>
<p>8.2 Indemnification. Each party shall indemnify and hold harmless the other party from all losses,
damages and expenses arising out of its breach of this Agreement or its negligence or willful misconduct.</p>
<p>The indemnifying party shall control the defense of any third-party claim.</p>
<p>8.3 The Company shall pay all fees promptly when due under this agreement and no later than thirty days after the invoice date.</p>
<p>8.4 Notices. Short.</p>
<p>8.5 Severability. If any provision of this Agreement is held invalid or unenforceable, the remaining provisions
shall continue in full force and effect and the parties shall negotiate a valid replacement provision.</p>
</body></html>"""

INDEX = """<table class="tableFile"><tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th><th>Size</th></tr>
<tr><td>1</td><td>8-K</td><td><a href="/ix?doc=/Archives/edgar/data/1/2/a.htm">a.htm</a></td><td>8-K</td><td>1</td></tr>
<tr><td>2</td><td>Credit Agreement</td><td><a href="/Archives/edgar/data/1/2/ex101.htm">ex101.htm</a></td><td>EX-10.1</td><td>9</td></tr>
<tr><td>3</td><td>Press</td><td><a href="/Archives/edgar/data/1/2/ex991.htm">ex991.htm</a></td><td>EX-99.1</td><td>9</td></tr>
<tr><td>4</td><td>Logo</td><td><a href="/Archives/edgar/data/1/2/logo.jpg">logo.jpg</a></td><td>EX-10.2</td><td>9</td></tr></table>"""


def test_segmentation_types_and_bodies():
    paras = html_to_paragraphs(AGREEMENT)
    clauses = split_clauses(paras)
    by_type = {c.clause_type: c for c in clauses}
    assert set(by_type) == {"Governing Law", "Indemnification", "Severability"}
    assert "third-party claim" in by_type["Indemnification"].text      # continuation paragraph kept
    assert by_type["Governing Law"].number == "8.1"
    assert not any("pay all fees" in c.text for c in clauses)          # sentence is not a heading


def test_governing_law_and_filter():
    paras = html_to_paragraphs(AGREEMENT)
    assert governing_law(paras) == "Texas"
    assert [c.clause_type for c in split_clauses(paras, {"Severability"})] == ["Severability"]


def test_classify_fallback_to_body():
    assert classify("Miscellaneous", "This Agreement shall be governed by the laws of Delaware") == "Governing Law"
    assert classify("Definitions", "Terms used herein") is None


def test_filing_index_keeps_only_agreement_html_exhibits():
    ex = parse_filing_index(INDEX, 1, "Alpha", {"accession": "0000000001-24-000002", "form": "8-K",
                                                "filed": "2024-01-02"}, ("EX-10",))
    assert [e.filename for e in ex] == ["ex101.htm"]
    assert ex[0].url.endswith("/1/000000000124000002/ex101.htm")


def test_fulltext_hit():
    hit = {"_id": "0001-24-000002:ex10-1.htm", "_source": {
        "ciks": ["0000012345"], "file_type": "EX-10.1", "form": "8-K", "file_date": "2024-02-02",
        "display_names": ["Westlake Partners LP  (WLKP)  (CIK 0000012345)"]}}
    ex = exhibit_from_hit(hit)
    assert ex.company == "Westlake Partners LP" and ex.cik == 12345
    assert exhibit_from_hit({**hit, "_source": {**hit["_source"], "file_type": "EX-99.1"}}) is None


def test_user_agent_required(tmp_path):
    assert not valid_user_agent("") and not valid_user_agent("python-requests")
    assert valid_user_agent("Jane Smith Law jane@example.com")
    try:
        SecClient("anonymous", tmp_path)
    except SecError:
        pass
    else:
        raise AssertionError("an anonymous client must be refused")


def test_bank_dedupes_and_searches(tmp_path):
    ex = Exhibit(1, "Alpha", "0000000001-24-000002", "8-K", "2024-01-02", "EX-10.1", "a.htm")
    bank = Bank(tmp_path)
    clauses = split_clauses(html_to_paragraphs(AGREEMENT))
    assert all(bank.add(ex, c, "Texas", "Consulting Agreement") for c in clauses)
    assert not bank.add(ex, clauses[0], "Texas", "")                  # identical text is skipped
    again = Bank(tmp_path)                                             # reloads from disk
    assert len(again.records) == 3
    assert [r["clause_type"] for r in again.search(gov_law="Texas", text="hold harmless")] == ["Indemnification"]
    md = again.text(again.records[0])
    assert md.startswith("---\n") and "Source: https://www.sec.gov/" in md
    json.loads((tmp_path / "clauses.jsonl").read_text().splitlines()[0])
