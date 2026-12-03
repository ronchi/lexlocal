"""Searching one source, several sources, or all of them."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent))
from graph.query import search_provisions
from graph.store import store_provisions
from graph.tx_ingestion import parse_document
from graph.usc_ingestion import parse_uslm
from test_subsections import USC_XML
from test_texas import PENAL


class SourceFilter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.db = cls.folder.name
        log = lambda message: None
        store_provisions(parse_uslm(USC_XML, 99), "USC-99-", cls.db, log)
        store_provisions(parse_document(PENAL, "PE", 24), "TX-PE-", cls.db, log)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def sources(self, source):
        found = search_provisions("a", self.db, source=source, limit=200)
        return {p["source"] for p in found}

    def test_every_source_when_none_is_chosen(self):
        for none in (None, [], ""):
            self.assertEqual(self.sources(none), {"USC", "TX"})

    def test_one_source(self):
        self.assertEqual(self.sources("TX"), {"TX"})
        self.assertEqual(self.sources(["USC"]), {"USC"})

    def test_several_sources(self):
        self.assertEqual(self.sources(["USC", "TX"]), {"USC", "TX"})
        self.assertEqual(self.sources(["USC", "CFR"]), {"USC"})

    def limited(self, limits, source=None):
        found = search_provisions("a", self.db, source=source, limits=limits, limit=200)
        return {p["source"] for p in found}

    def test_a_limit_narrows_only_its_own_source(self):
        # Texas Penal Code is code 24; the U.S. Code test title is 99
        self.assertEqual(self.limited({"USC": {"titles": [98]}}), {"TX"})
        self.assertEqual(self.limited({"USC": {"titles": [99]}}), {"USC", "TX"})
        self.assertEqual(self.limited({"TX": {"titles": [1]}}), {"USC"})
        self.assertEqual(self.limited({"TX": {"titles": [1, 24]}}), {"USC", "TX"})

    def test_limits_with_chosen_sources(self):
        both = ["USC", "TX"]
        self.assertEqual(self.limited({"TX": {"titles": [1]}}, both), {"USC"})
        self.assertEqual(self.limited({"USC": {"titles": [98]}, "TX": {"titles": [24]}}, both), {"TX"})
        self.assertEqual(self.limited({"USC": {"titles": [98]}, "TX": {"titles": [1]}}, both), set())

    def test_a_limit_on_a_source_not_chosen_is_ignored(self):
        self.assertEqual(self.limited({"TX": {"titles": [1]}}, ["USC"]), {"USC"})
        self.assertEqual(self.limited({"USC": {"titles": []}, "CFR": {"parts": [192]}}), {"USC", "TX"})

    def test_parts_limit_cfr_sections(self):
        self.assertEqual(self.limited({"USC": {"parts": [5]}}), {"TX"})


if __name__ == "__main__":
    unittest.main()
