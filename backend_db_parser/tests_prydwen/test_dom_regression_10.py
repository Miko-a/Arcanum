import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "prydwen"
sys.path.insert(0, str(ROOT))
from parse_prydwen import extract_build

CHARACTERS = {
    "raiden_shogun": "Raiden Shogun",
    "yae_miko": "Yae Miko",
    "nahida": "Nahida",
    "neuvillette": "Neuvillette",
    "furina": "Furina",
    "gaming": "Gaming",
    "arlecchino": "Arlecchino",
    "mualani": "Mualani",
    "kinich": "Kinich",
    "mavuika": "Mavuika",
}
EXPECTED_WEAPON_ROWS = {
    "raiden_shogun": 14,
    "yae_miko": 20,
    "nahida": 5,
    "neuvillette": 9,
    "furina": 5,
    "gaming": 15,
    "arlecchino": 20,
    "mualani": 15,
    "kinich": 11,
    "mavuika": 14,
}
EXPECTED_ARTIFACT_ROWS = {
    "raiden_shogun": 9,
    "yae_miko": 4,
    "nahida": 2,
    "neuvillette": 3,
    "furina": 2,
    "gaming": 6,
    "arlecchino": 3,
    "mualani": 3,
    "kinich": 2,
    "mavuika": 3,
}
EXPECTED_WEAPON_GROUPS = {
    "raiden_shogun": 2,
    "yae_miko": 1,
    "nahida": 1,
    "neuvillette": 1,
    "furina": 1,
    "gaming": 1,
    "arlecchino": 2,
    "mualani": 1,
    "kinich": 1,
    "mavuika": 2,
}
EXPECTED_ARTIFACT_PROFILES = {
    "raiden_shogun": 2,
    "yae_miko": 1,
    "nahida": 1,
    "neuvillette": 1,
    "furina": 1,
    "gaming": 1,
    "arlecchino": 1,
    "mualani": 1,
    "kinich": 1,
    "mavuika": 2,
}


class TenCharacterDomRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = json.loads((FIXTURES / "item_catalog.json").read_text(encoding="utf-8"))
        cls.results = {}
        for slug, character in CHARACTERS.items():
            html = (FIXTURES / f"{slug}.html").read_text(encoding="utf-8")
            cls.results[slug] = extract_build(
                html,
                character,
                f"https://www.prydwen.gg/genshin-impact/characters/{slug}",
                cls.catalog,
                False,
            )

    def test_total_weapon_rows_match_source_dom(self):
        total = 0
        for slug, data in self.results.items():
            build = data["build"]
            self.assertEqual(build["weapon_recommendations"]["row_count"], EXPECTED_WEAPON_ROWS[slug], slug)
            total += build["weapon_recommendations"]["row_count"]
            completeness = data["extraction_quality"]["dom_completeness"]["weapon"]
            self.assertEqual(completeness["source_row_count"], completeness["output_row_count"], slug)
            self.assertEqual(completeness["unparsed_row_count"], 0, slug)
        self.assertEqual(total, 128)

    def test_weapon_group_counts_and_mode_labels(self):
        for slug, data in self.results.items():
            groups = data["build"]["weapon_recommendations"]["groups"]
            self.assertEqual(len(groups), EXPECTED_WEAPON_GROUPS[slug], slug)
        arle = self.results["arlecchino"]["build"]["weapon_recommendations"]["groups"]
        self.assertEqual([g["team_view"] for g in arle], ["Vape", "Overload"])
        self.assertEqual([len(g["rows"]) for g in arle], [11, 9])
        mavuika = self.results["mavuika"]["build"]["weapon_recommendations"]["groups"]
        self.assertEqual([g["team_view"] for g in mavuika], ["Melt", "Overload"])
        self.assertEqual([len(g["rows"]) for g in mavuika], [7, 7])

    def test_arlecchino_solo_values_are_not_mislabelled_as_team(self):
        groups = self.results["arlecchino"]["build"]["weapon_recommendations"]["groups"]
        first = groups[0]["rows"][0]
        self.assertIsNone(first["team_percent"])
        self.assertEqual(first["solo_percent"], 132.0)
        self.assertEqual(first["percentage_values"][0]["label"], "Vape - Solo")
        second = groups[1]["rows"][0]
        self.assertEqual(second["percentage_values"][0]["label"], "Overload - Solo")

    def test_qualitative_weapon_notes_are_not_numeric_rankings(self):
        for slug in ["nahida", "furina"]:
            rec = self.results[slug]["build"]["weapon_recommendations"]
            self.assertEqual(rec["format"], "qualitative_notes", slug)
            self.assertEqual(rec["groups"][0]["ranking_method"], "dom_weapon_notes", slug)
            self.assertIsNone(rec["groups"][0]["rows"][0]["team_percent"], slug)
        self.assertEqual(self.results["neuvillette"]["build"]["weapon_recommendations"]["format"], "numeric_ranking")

    def test_artifact_rows_match_source_dom_and_combinations_are_preserved(self):
        total = 0
        for slug, data in self.results.items():
            profiles = data["build"]["artifact_profiles"]
            count = sum(len(profile["items"]) for profile in profiles.values())
            self.assertEqual(count, EXPECTED_ARTIFACT_ROWS[slug], slug)
            total += count
            completeness = data["extraction_quality"]["dom_completeness"]["artifact"]
            self.assertEqual(completeness["source_row_count"], completeness["output_row_count"], slug)
            self.assertEqual(completeness["unparsed_row_count"], 0, slug)
        self.assertEqual(total, 37)
        for slug, expected_name in [
            ("neuvillette", "2PC HP% Combinations"),
            ("arlecchino", "2PC Combinations"),
            ("mualani", "2PC Hydro / HP% / EM Combinations"),
        ]:
            items = [item for profile in self.results[slug]["build"]["artifact_profiles"].values() for item in profile["items"]]
            match = next(item for item in items if item["name"] == expected_name)
            self.assertEqual(match["item_type"], "artifact_combination")
            self.assertEqual(match["catalog_status"], "composite_not_single_catalog_item")

    def test_raiden_weapon_overview_matches_quoted_catalog_name(self):
        records = self.results["raiden_shogun"]["build"]["weapon_overview_items"]
        the_catch = [record for record in records if "thecatch" == "".join(ch.lower() for ch in record["name"] if ch.isalnum())]
        self.assertEqual(len(the_catch), 1)
        self.assertTrue(the_catch[0]["catalog_match"])

    def test_artifact_and_weapon_catalog_matching_is_complete_for_dataset(self):
        for slug, data in self.results.items():
            weapon_rows = [row for group in data["build"]["weapon_recommendations"]["groups"] for row in group["rows"]]
            self.assertTrue(all(row["catalog_match"] for row in weapon_rows), slug)
            artifact_rows = [item for profile in data["build"]["artifact_profiles"].values() for item in profile["items"]]
            self.assertTrue(all(item["catalog_match"] is True or item["item_type"] == "artifact_combination" for item in artifact_rows), slug)

    def test_artifact_profile_context_is_preserved(self):
        self.assertEqual(list(self.results["raiden_shogun"]["build"]["artifact_profiles"]), ["main_dps", "reaction_dps"])
        self.assertEqual(list(self.results["mavuika"]["build"]["artifact_profiles"]), ["main_dps", "support"])

    def test_main_stats_slots_match_source_and_no_prose_false_positives(self):
        total = 0
        for slug, data in self.results.items():
            stats = data["build"]["main_stats_structured"]
            self.assertEqual(set(stats["slots"]), {"Sands", "Goblet", "Circlet"}, slug)
            self.assertEqual(stats["source_slot_count"], 3, slug)
            self.assertEqual(stats["output_slot_count"], 3, slug)
            self.assertEqual(stats["unparsed_slot_count"], 0, slug)
            total += stats["output_slot_count"]
        self.assertEqual(total, 30)
        self.assertEqual(self.results["neuvillette"]["build"]["main_stats_structured"]["slots"]["Goblet"]["options"], ["Hydro DMG%", "HP%"])
        self.assertEqual(self.results["arlecchino"]["build"]["main_stats_structured"]["slots"]["Goblet"]["options"], ["Pyro DMG%"])
        self.assertEqual(self.results["mualani"]["build"]["main_stats_structured"]["slots"]["Circlet"]["options"], ["CRIT DMG", "HP%"])
        self.assertEqual(self.results["mavuika"]["build"]["main_stats_structured"]["slots"]["Goblet"]["options"], ["Pyro DMG%"])

    def test_mavuika_sands_keeps_mode_specific_option_groups(self):
        sands = self.results["mavuika"]["build"]["main_stats_structured"]["slots"]["Sands"]
        self.assertEqual(len(sands["option_groups"]), 2)
        self.assertEqual(sands["option_groups"][0]["condition_tags"], ["Melt/Vape"])
        self.assertEqual(sands["option_groups"][1]["condition_tags"], ["Overload"])
        self.assertEqual(sands["option_groups"][1]["options"], ["ATK%"])

    def test_every_record_remains_pending_semantic_review(self):
        for slug, data in self.results.items():
            self.assertEqual(data["review"]["semantic_review_status"], "pending", slug)

    def test_dom_completeness_metrics_are_present_for_all_characters(self):
        for slug, data in self.results.items():
            quality = data["extraction_quality"]
            self.assertIn("weapon", quality["dom_completeness"], slug)
            self.assertIn("artifact", quality["dom_completeness"], slug)
            self.assertIn("main_stats", quality["dom_completeness"], slug)
            self.assertFalse(quality["dom_extraction_has_warnings"], slug)
            self.assertEqual(data["review"]["parsing_status"], "parsed", slug)


if __name__ == "__main__":
    unittest.main()
