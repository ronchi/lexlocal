"""The list of what is already loaded, and the notices before a reload."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from graph.loaded import loaded_sources, loaded_summary, reload_notices

REGISTRY = {
    "USC-35": {"count": 1200, "ingested_at": "2026-12-01T10:00:00"},
    "USC-5a": {},
    "CFR-49-191": {}, "CFR-49-192": {}, "CFR-49-193": {}, "CFR-49-195": {},
    "CFR-37-1": {},
    "TX-PE": {"count": 6000},
    "TX-CN": {},
    "TX-ZZ": {},  # not a Texas code
    "Incorporated standards": {},
}


class Loaded(unittest.TestCase):
    def test_sources_are_read_from_the_registry_keys(self):
        self.assertEqual(loaded_sources(REGISTRY), {
            "usc": ["5A", "35"],
            "cfr": {37: [1], 49: [191, 192, 193, 195]},
            "tx": ["CN", "PE"],
        })

    def test_summary(self):
        text = loaded_summary(REGISTRY)
        self.assertIn("**U.S. Code titles:** 5A, 35", text)
        self.assertIn("title 37 (part 1); title 49 (parts 191–193, 195)", text)
        self.assertIn("Penal Code (PE)", text)
        self.assertEqual(loaded_summary({}), "**Already loaded:** nothing yet.")

    def test_a_pair_of_parts_is_not_a_range(self):
        text = loaded_summary({"CFR-1-1": {}, "CFR-1-2": {}})
        self.assertIn("parts 1, 2", text)

    def test_reload_notices(self):
        notices = reload_notices(
            REGISTRY, usc_titles=[35, 11], cfr_title=49, cfr_parts=[192, 199],
            tx_codes=["PE", "FA"])
        self.assertEqual(len(notices), 3)
        self.assertIn("title 35 is already loaded (1,200 provisions, 2026-12-01)", notices[0])
        self.assertIn("part 192", notices[1])
        self.assertIn("Penal Code", notices[2])

    def test_a_whole_title_names_its_loaded_parts(self):
        notices = reload_notices(REGISTRY, cfr_title=49)
        self.assertEqual(len(notices), 4)
        self.assertEqual(reload_notices(REGISTRY, cfr_title=26), [])


if __name__ == "__main__":
    unittest.main()
