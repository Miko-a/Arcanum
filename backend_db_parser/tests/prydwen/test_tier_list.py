"""Prydwen tier list: parsing, the URL allow-list, and storing roles."""

import tempfile
import unittest
from collections import defaultdict
from pathlib import Path
from unittest.mock import patch

from kb.character_roles import persist_character_roles
from kb.paths import PRYDWEN_FIXTURES_DIR
from prydwen import acquire as acq
from prydwen.tier_list import TierListError, parse_tier_list

HTML = (PRYDWEN_FIXTURES_DIR / "tier_list.html").read_text(encoding="utf-8")


def roles_by_name(entries):
    roles = defaultdict(dict)
    for entry in entries:
        roles[entry["name"]][entry["role"]] = (entry["tier"], entry["tags"])
    return roles


class ParseTierListTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.entries = parse_tier_list(HTML)
        cls.roles = roles_by_name(cls.entries)

    def test_counts(self):
        self.assertEqual(len(self.roles), 129)
        self.assertEqual(sum(len(roles) > 1 for roles in self.roles.values()), 14)
        self.assertEqual({entry["role"] for entry in self.entries}, {"on_field_dps", "damage_support", "pure_support"})

    def test_character_with_two_roles(self):
        self.assertEqual(
            self.roles["Raiden Shogun"],
            {"on_field_dps": ("T2", []), "damage_support": ("T2", ["reaction"])},
        )
        self.assertEqual(set(self.roles["Mavuika"]), {"on_field_dps", "damage_support"})

    def test_single_role_characters(self):
        self.assertEqual(self.roles["Nahida"], {"pure_support": ("T1.5", ["high app"])})
        self.assertEqual(self.roles["Furina"], {"damage_support": ("T1", [])})
        self.assertEqual(self.roles["Arlecchino"], {"on_field_dps": ("T1", ["expert (-1)"])})

    def test_tags_are_cleaned(self):
        self.assertEqual(self.roles["Neuvillette"]["on_field_dps"], ("T1.5", ["flexible", "comfort"]))
        self.assertEqual(self.roles["Sucrose"]["pure_support"], ("T0", ["flexible", "CC"]))
        # "NEW" is a marker, not a tag.
        self.assertEqual(self.roles["Mitya"]["on_field_dps"], ("T0", []))

    def test_slug_comes_from_the_link(self):
        raiden = next(entry for entry in self.entries if entry["name"] == "Raiden Shogun")
        self.assertEqual(raiden["slug"], "raiden-shogun")

    def test_page_without_tier_list_is_rejected(self):
        with self.assertRaises(TierListError):
            parse_tier_list("<html><body><p>Maintenance</p></body></html>")


class UrlAllowListTests(unittest.TestCase):
    def test_tier_list_and_character_pages_are_allowed(self):
        acq.check_prydwen_url("https://www.prydwen.gg/genshin-impact/tier-list")
        acq.check_prydwen_url("https://www.prydwen.gg/genshin-impact/characters/nahida")

    def test_other_pages_are_rejected(self):
        for url in (
            "https://www.prydwen.gg/genshin-impact/tier-list/abyss",
            "https://www.prydwen.gg/star-rail/tier-list",
            "https://example.com/genshin-impact/tier-list",
        ):
            with self.subTest(url=url), self.assertRaises(acq.AcquisitionError):
                acq.check_prydwen_url(url)


class SyncTierListTests(unittest.TestCase):
    def test_reparse_reads_saved_html_without_fetching(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            raw, processed = tmp / "raw" / "tier_list.html", tmp / "processed" / "tier_list.json"
            raw.parent.mkdir()
            raw.write_text(HTML, encoding="utf-8")
            with patch.object(acq, "TIER_LIST_RAW_PATH", raw), \
                 patch.object(acq, "TIER_LIST_PROCESSED_PATH", processed), \
                 patch.object(acq, "PROCESSED_DIR", processed.parent), \
                 patch.object(acq, "request_prydwen", side_effect=AssertionError("network must not be called")):
                result = acq.sync_tier_list(reparse=True)
            self.assertEqual(result["retrieval_mode"], "local_reparse")
            self.assertEqual(result["character_count"], 129)
            self.assertTrue(processed.is_file())

    def test_broken_page_does_not_replace_saved_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "tier_list.html"
            raw.write_text(HTML, encoding="utf-8")
            with patch.object(acq, "TIER_LIST_RAW_PATH", raw), \
                 patch.object(acq, "request_prydwen", return_value=("<html>changed</html>", 200)):
                with self.assertRaises(acq.AcquisitionError):
                    acq.sync_tier_list()
            self.assertEqual(raw.read_text(encoding="utf-8"), HTML)


class _Cursor:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def executemany(self, sql, rows):
        self.conn.inserted.extend(rows)


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows


class FakeConnection:
    def __init__(self, names):
        self.names = names
        self.statements = []
        self.inserted = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.statements.append(" ".join(sql.split()))
        if sql.startswith("SELECT"):
            return _Result([{"character_id": i, "name": name} for i, name in enumerate(self.names, start=1)])
        return _Result([])

    def transaction(self):
        return self

    def cursor(self):
        return _Cursor(self)


class PersistRolesTests(unittest.TestCase):
    def test_replaces_rows_and_reports_names_not_in_catalog(self):
        conn = FakeConnection(["Raiden Shogun", "Nahida"])
        entries = [
            {"name": "Raiden Shogun", "role": "on_field_dps", "tier": "T2", "tags": []},
            {"name": "Raiden Shogun", "role": "damage_support", "tier": "T2", "tags": ["reaction"]},
            {"name": "nahida", "role": "pure_support", "tier": "T1.5", "tags": ["high app"]},
            {"name": "Traveler Pyro", "role": "pure_support", "tier": "T1.5", "tags": []},
        ]
        saved = persist_character_roles(entries, "https://example/tier-list", connect=lambda: conn)
        self.assertEqual(saved, {"rows_saved": 3, "characters_saved": 2, "unmatched": ["Traveler Pyro"]})
        self.assertIn("DELETE FROM character_roles", conn.statements)
        self.assertIn((1, "damage_support", "T2", ["reaction"], "https://example/tier-list"), conn.inserted)

    def test_nothing_matched_keeps_old_rows(self):
        conn = FakeConnection(["Nahida"])
        entries = [{"name": "Traveler Pyro", "role": "pure_support", "tier": "T1.5", "tags": []}]
        with self.assertRaises(ValueError):
            persist_character_roles(entries, "u", connect=lambda: conn)
        self.assertNotIn("DELETE FROM character_roles", conn.statements)


if __name__ == "__main__":
    unittest.main()
