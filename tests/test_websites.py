"""Trusted websites saved into knowledge bases."""

import sys
import tempfile
import unittest
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent.parent))
from rag.websites import (
    default_prefix, fetch_site, file_name_for, in_scope, page_to_markdown, page_url,
    saved_sites,
)

FILLER = "<p>" + "Guidance text about the rule. " * 12 + "</p>"
SITE = {
    "/robots.txt": "User-agent: *\nDisallow: /guidance/private/\n",
    "/guidance/": f"""<html><head><title>Guidance | Agency</title></head><body>
        <nav><a href="/guidance/nav-only">menu</a></nav>
        <main><!-- template comment --><h1>Guidance</h1>{FILLER}
        <a href="/guidance/rule-1.html#top">Rule 1</a>
        <a href="/guidance/private/secret.html">Private</a>
        <a href="/news/">News</a>
        <a href="https://other.example/guidance/">Elsewhere</a>
        <a href="/guidance/form.pdf">Form</a></main>
        <footer>Footer text</footer></body></html>""",
    "/guidance/rule-1.html": f"""<html><body><main><h1>Rule 1</h1>{FILLER}
        <ul><li>First</li><li>Second</li></ul>
        <table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table>
        </main></body></html>""",
    "/guidance/form.pdf": b"%PDF-1.4 fake",
}


def _handler(request: httpx.Request) -> httpx.Response:
    body = SITE.get(request.url.path)
    if body is None:
        return httpx.Response(404)
    kind = "application/pdf" if request.url.path.endswith(".pdf") else "text/html"
    if request.url.path.endswith(".txt"):
        kind = "text/plain"
    content = body if isinstance(body, bytes) else body.encode()
    return httpx.Response(200, content=content, headers={"content-type": kind})


class Addresses(unittest.TestCase):
    def test_scope(self):
        self.assertEqual(default_prefix("https://a.gov/guidance/index.html"), "/guidance/")
        self.assertTrue(in_scope("https://a.gov/guidance/x", "a.gov", "/guidance/"))
        self.assertTrue(in_scope("https://a.gov/guidance", "a.gov", "/guidance/"))
        self.assertFalse(in_scope("https://a.gov/news/x", "a.gov", "/guidance/"))
        self.assertFalse(in_scope("https://b.gov/guidance/x", "a.gov", "/guidance/"))
        self.assertFalse(in_scope("https://a.gov/guidance/logo.png", "a.gov", "/guidance/"))

    def test_file_names(self):
        self.assertEqual(file_name_for("https://a.gov/guidance/rule-1.html", ".md"),
                         "guidance_rule-1.md")
        self.assertEqual(file_name_for("https://a.gov/", ".md"), "index.md")


class Markdown(unittest.TestCase):
    def test_main_content_only(self):
        title, text = page_to_markdown(SITE["/guidance/"], "https://a.gov/guidance/")
        self.assertEqual(title, "Guidance")
        self.assertTrue(text.startswith("# Guidance\n\nSource: <https://a.gov/guidance/>"))
        self.assertNotIn("menu", text)
        self.assertNotIn("Footer", text)
        self.assertNotIn("template comment", text)

    def test_lists_and_tables(self):
        _, text = page_to_markdown(SITE["/guidance/rule-1.html"], "https://a.gov/r")
        self.assertIn("- First\n- Second", text)
        self.assertIn("| A | B |\n| --- | --- |\n| 1 | 2 |", text)


class Fetching(unittest.TestCase):
    def fetch(self, folder):
        client = httpx.Client(transport=httpx.MockTransport(_handler))
        return fetch_site("https://a.gov/guidance/", folder, max_pages=10,
                          client=client, delay=0)

    def test_fetch_and_refetch(self):
        with tempfile.TemporaryDirectory() as folder:
            first = self.fetch(folder)
            site = Path(folder) / "websites" / "a.gov"
            self.assertEqual(sorted(p.name for p in site.iterdir()), [
                "_lexlocal_site.json", "guidance.md", "guidance_form.pdf",
                "guidance_rule-1.md",
            ])
            self.assertEqual(first["saved"], 3)
            self.assertEqual(first["skipped"], 2)  # robots.txt, and the 404 menu link
            self.assertEqual(self.fetch(folder)["unchanged"], 3)
            self.assertEqual(
                page_url(folder, "websites/a.gov/guidance_rule-1.md"),
                "https://a.gov/guidance/rule-1.html")
            self.assertEqual(page_url(folder, "notes/x.md"), "")
            self.assertEqual(saved_sites(folder)[0]["prefix"], "/guidance/")


if __name__ == "__main__":
    unittest.main()
