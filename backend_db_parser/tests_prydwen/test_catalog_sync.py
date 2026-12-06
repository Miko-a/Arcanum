import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sync_genshin_db_catalog import collect_names


class CatalogSyncTests(unittest.TestCase):
    def test_collects_direct_name_list(self):
        self.assertEqual(collect_names(["Engulfing Lightning", "Deathmatch"]), ["Engulfing Lightning", "Deathmatch"])

    def test_collects_nested_names(self):
        self.assertEqual(collect_names({"result": {"names": ["Raiden Shogun", "Nahida"]}}), ["Raiden Shogun", "Nahida"])

    def test_deduplicates_case_insensitively(self):
        self.assertEqual(collect_names(["Nahida", "nahida", "Furina"]), ["Nahida", "Furina"])


if __name__ == "__main__":
    unittest.main()
