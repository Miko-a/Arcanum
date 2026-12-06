import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import acquire_character as acq
from parse_prydwen import extract_artifact_profile_labels


class PrydwenIndexTests(unittest.TestCase):
    def test_extracts_only_character_page_links(self):
        html = """
        <html><body>
          <a href='/genshin-impact/characters/raiden-shogun'>Raiden Shogun</a>
          <a href='/genshin-impact/characters/gaming'><img alt='Image: Gaming'></a>
          <a href='/genshin-impact/tier-list'>Tier List</a>
          <a href='https://example.com/genshin-impact/characters/nahida'>Nahida</a>
        </body></html>
        """
        rows = acq.parse_prydwen_character_index(html)
        self.assertEqual(len(rows), 2)
        by_slug = {row["slug"]: row for row in rows}
        self.assertEqual(by_slug["raiden-shogun"]["name"], "Raiden Shogun")
        self.assertEqual(by_slug["gaming"]["name"], "Gaming")
        self.assertEqual(by_slug["gaming"]["url"], "https://www.prydwen.gg/genshin-impact/characters/gaming")

    def test_rejects_index_without_character_links(self):
        with self.assertRaisesRegex(acq.AcquisitionError, "Tidak menemukan tautan"):
            acq.parse_prydwen_character_index("<html><body><a href='/genshin-impact/tier-list'>Tier List</a></body></html>")

    def test_resolves_actual_directory_slug_not_guessed_slug(self):
        index = {"characters": [{"name": "Gaming", "slug": "gaming", "url": "https://www.prydwen.gg/genshin-impact/characters/gaming"}]}
        self.assertEqual(acq.resolve_prydwen_page("Gaming", index)["slug"], "gaming")
        self.assertIsNone(acq.resolve_prydwen_page("Raiden Shogun", index))


class CanonicalResolutionTests(unittest.TestCase):
    def test_resolves_canonical_name_from_gdb_catalog(self):
        catalog = {"characters": ["Raiden Shogun", "Gaming"]}
        self.assertEqual(acq.resolve_canonical_character("gaming", catalog), "Gaming")

    def test_resolves_registered_alias(self):
        catalog = {"characters": ["Raiden Shogun"]}
        with patch.object(acq, "load_json", side_effect=lambda path, default=None: {
            "Raiden Shogun": {"aliases": ["Raiden", "Shogun"]}
        } if path == acq.CHARACTERS_PATH else default):
            self.assertEqual(acq.resolve_canonical_character("Raiden", catalog), "Raiden Shogun")

    def test_unknown_character_is_not_slugified(self):
        with self.assertRaisesRegex(acq.AcquisitionError, "tidak ditemukan"):
            acq.resolve_canonical_character("Imaginary Hero", {"characters": ["Raiden Shogun"]})


class CacheAndRegistryTests(unittest.TestCase):
    def test_successful_acquisition_is_cached_on_second_run(self):
        fixture_html = (ROOT / "data" / "sample_raiden_prydwen.html").read_text(encoding="utf-8")
        catalog = json.loads((ROOT / "data" / "item_catalog.sample.json").read_text(encoding="utf-8"))
        index = {
            "synced_at_utc": "2026-11-29T00:00:00+00:00",
            "characters": [{
                "name": "Raiden Shogun",
                "slug": "raiden-shogun",
                "url": "https://www.prydwen.gg/genshin-impact/characters/raiden-shogun",
            }],
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            with patch.object(acq, "ROOT", temp), \
                 patch.object(acq, "REGISTRY_PATH", temp / "data" / "acquisition_index.json"), \
                 patch.object(acq, "RAW_DIR", temp / "data" / "raw" / "prydwen"), \
                 patch.object(acq, "PROCESSED_DIR", temp / "data" / "processed" / "prydwen"):
                name, first, first_mode = acq.acquire_character(
                    "Raiden Shogun", catalog, html_override=fixture_html, index_override=index
                )
                self.assertEqual(name, "Raiden Shogun")
                self.assertEqual(first_mode, "live_fetch")
                registry = json.loads((temp / "data" / "acquisition_index.json").read_text(encoding="utf-8"))
                entry = registry["entries"]["raidenshogun"]
                self.assertEqual(entry["status"], "completed")
                self.assertTrue((temp / entry["processed_file"]).is_file())

                second_name, second, second_mode = acq.acquire_character("Raiden Shogun", catalog)
                self.assertEqual(second_name, "Raiden Shogun")
                self.assertEqual(second_mode, "cache")
                self.assertEqual(second["character"], "Raiden Shogun")

    def test_reparse_uses_saved_raw_html_without_fetching(self):
        fixture_html = (ROOT / "data" / "sample_raiden_prydwen.html").read_text(encoding="utf-8")
        catalog = json.loads((ROOT / "data" / "item_catalog.sample.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            raw_path = temp / "data" / "raw" / "prydwen" / "raiden_shogun.html"
            raw_path.parent.mkdir(parents=True)
            raw_path.write_text(fixture_html, encoding="utf-8")
            rel_raw = str(raw_path.relative_to(temp))
            registry_path = temp / "data" / "acquisition_index.json"
            registry_path.parent.mkdir(parents=True, exist_ok=True)
            registry_path.write_text(json.dumps({
                "registry_version": "1.0",
                "entries": {"raidenshogun": {
                    "character_name": "Raiden Shogun",
                    "status": "completed",
                    "page_url": "https://www.prydwen.gg/genshin-impact/characters/raiden-shogun",
                    "raw_html_file": rel_raw,
                    "last_fetched_utc": "2026-11-29T06:00:00+00:00",
                    "http_status": 200,
                }},
            }), encoding="utf-8")
            with patch.object(acq, "ROOT", temp), \
                 patch.object(acq, "REGISTRY_PATH", registry_path), \
                 patch.object(acq, "RAW_DIR", temp / "data" / "raw" / "prydwen"), \
                 patch.object(acq, "PROCESSED_DIR", temp / "data" / "processed" / "prydwen"), \
                 patch.object(acq, "request_prydwen", side_effect=AssertionError("network must not be called")):
                name, parsed, mode = acq.reparse_character("Raiden Shogun", catalog)
                self.assertEqual(name, "Raiden Shogun")
                self.assertEqual(mode, "local_reparse")
                self.assertEqual(parsed["parser_version"], acq.PARSER_VERSION if hasattr(acq, "PARSER_VERSION") else "0.2.3")
                saved = temp / "data" / "processed" / "prydwen" / "raiden_shogun.json"
                self.assertTrue(saved.is_file())
                updated_registry = json.loads(registry_path.read_text(encoding="utf-8"))
                self.assertEqual(updated_registry["entries"]["raidenshogun"]["parser_version"], "0.2.6")
                self.assertEqual(updated_registry["entries"]["raidenshogun"]["last_fetched_utc"], "2026-11-29T06:00:00+00:00")

    def test_missing_source_page_does_not_create_completed_record(self):
        catalog = {"characters": ["Raiden Shogun"], "artifact_sets": [], "weapons": []}
        empty_index = {"synced_at_utc": "2026-11-29", "characters": []}
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            with patch.object(acq, "ROOT", temp), patch.object(acq, "REGISTRY_PATH", temp / "registry.json"):
                with self.assertRaisesRegex(acq.AcquisitionError, "tidak ditemukan di index Prydwen"):
                    acq.acquire_character("Raiden Shogun", catalog, index_override=empty_index)
                registry = json.loads((temp / "registry.json").read_text(encoding="utf-8"))
                self.assertEqual(registry["entries"]["raidenshogun"]["status"], "source_unavailable")


class ProfileLabelTests(unittest.TestCase):
    def test_detects_tab_labels_from_source(self):
        labels = extract_artifact_profile_labels([
            "Raiden Shogun Artifact Ranking",
            "Team view Main DPS",
            "Main DPS Reaction DPS",
            "Artifact Notes",
        ])
        self.assertEqual(labels, ["Main DPS", "Reaction DPS"])

    def test_unknown_tab_layout_is_not_guessed(self):
        self.assertEqual(extract_artifact_profile_labels(["Team view Special Build", "Artifact Notes"]), [])


if __name__ == "__main__":
    unittest.main()
