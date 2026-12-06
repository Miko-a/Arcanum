import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from parse_prydwen import extract_build, extract_entity_records, item_occurrences, classify_artifact, diagnose_build_markup, extract_ranking_sections, extract_main_stats_structured, clean_main_stats_lines, clean_main_stats_text, extract_artifact_conditions, extract_stat_priority_structured, clean_weapon_overview, weapon_recommendation_descriptor


class ParserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (ROOT / "data" / "sample_raiden_prydwen.html").read_text(encoding="utf-8")
        cls.catalog = json.loads((ROOT / "data" / "item_catalog.sample.json").read_text(encoding="utf-8"))
        cls.data = extract_build(
            cls.html,
            "Raiden Shogun",
            "https://www.prydwen.gg/genshin-impact/characters/raiden-shogun",
            cls.catalog,
            True,
        )

    def test_extracts_character_and_metadata(self):
        self.assertEqual(self.data["character"], "Raiden Shogun")
        self.assertEqual(self.data["source"]["last_updated"], "October 25, 2026")

    def test_splits_main_and_reaction_artifact_profiles(self):
        profiles = self.data["build"]["artifact_profiles"]
        self.assertIn("main_dps", profiles)
        self.assertIn("reaction_dps", profiles)
        self.assertEqual(profiles["main_dps"]["items"][0]["name"], "Emblem of Severed Fate")
        self.assertEqual(profiles["reaction_dps"]["items"][0]["name"], "Flower of Paradise Lost")

    def test_artifact_reasons_are_retained(self):
        item = self.data["build"]["artifact_profiles"]["main_dps"]["items"][0]
        self.assertIn("Energy Recharge", item["reason"])

    def test_extracts_main_stats(self):
        self.assertIn("Elemental Mastery", self.data["build"]["main_stats"])

    def test_weapon_overview_contains_signature_weapon(self):
        self.assertIn("Engulfing Lightning", self.data["build"]["weapon_overview"])

    def test_weapon_ranking_groups_are_separated(self):
        groups = self.data["build"]["weapon_rankings"]["groups"]
        names = {g["team_view"] for g in groups}
        self.assertIn("Durincole Team", names)
        self.assertIn("Lunar Team", names)

    def test_weapon_rows_capture_percentages(self):
        groups = self.data["build"]["weapon_rankings"]["groups"]
        first = groups[0]["rows"][0]
        self.assertEqual(first["weapon"], "Engulfing Lightning")
        self.assertEqual(first["relative_values_percent"], [110.0, 126.0])

    def test_artifact_classification(self):
        self.assertEqual(classify_artifact("Raiden's best option."), "primary")
        self.assertEqual(classify_artifact("A placeholder option."), "placeholder")
        self.assertEqual(classify_artifact("Best if allies use supportive sets."), "conditional")
        self.assertEqual(classify_artifact("The default best set in Multiplicative Reaction teams."), "conditional_primary")
        self.assertEqual(classify_artifact("This can still be his best option in Lunar-Charged teams."), "conditional_primary")

    def test_catalog_validation(self):
        main_items = self.data["build"]["artifact_profiles"]["main_dps"]["items"]
        self.assertTrue(main_items[0]["catalog_match"])

    def test_does_not_extract_statistics_section(self):
        self.assertNotIn("Observed Raiden", json.dumps(self.data))

    def test_rejects_mismatched_page_title(self):
        with self.assertRaisesRegex(ValueError, "does not match requested character"):
            extract_build(
                self.html,
                "Nahida",
                "https://www.prydwen.gg/genshin-impact/characters/raiden-shogun",
                self.catalog,
                True,
            )

    def test_finds_build_outside_first_main_container(self):
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(self.html, "lxml")
        main = soup.find("main")
        build_heading = next(
            tag for tag in main.find_all(["h2", "h3", "h4"])
            if tag.get_text(" ", strip=True) == "Raiden Shogun Build"
        )
        moved = []
        node = build_heading
        while node is not None:
            next_node = node.next_sibling
            moved.append(node.extract())
            node = next_node
        external_section = soup.new_tag("section", id="build-tab-content")
        for node in moved:
            external_section.append(node)
        main.insert_after(external_section)

        parsed = extract_build(
            str(soup),
            "Raiden Shogun",
            "https://www.prydwen.gg/genshin-impact/characters/raiden-shogun",
            self.catalog,
            True,
        )
        self.assertIn("main_dps", parsed["build"]["artifact_profiles"])
        self.assertIn("Engulfing Lightning", parsed["build"]["weapon_overview"])

    def test_parser_is_not_locked_to_raiden_character_name(self):
        from parse_prydwen import resolve_character
        gaming_html = self.html.replace("Raiden Shogun", "Gaming")
        gaming_catalog = dict(self.catalog)
        gaming_catalog["characters"] = ["Gaming"]
        parsed = extract_build(
            gaming_html,
            "Gaming",
            "https://www.prydwen.gg/genshin-impact/characters/gaming",
            gaming_catalog,
            True,
        )
        self.assertEqual(parsed["character"], "Gaming")
        self.assertIn("Engulfing Lightning", parsed["build"]["weapon_overview"])
        self.assertIn("main_dps", parsed["build"]["artifact_profiles"])
        _, unknown_record = resolve_character("Gaming")
        self.assertIsNone(unknown_record["prydwen_url"])

    def test_diagnostics_report_body_and_headings(self):
        result = diagnose_build_markup(self.html, "Raiden Shogun")
        self.assertTrue(result["has_main"])
        self.assertGreater(result["body_text_characters"], 1000)
        self.assertTrue(any("Raiden Shogun Build" in item for item in result["headings"]))


class RegressionParserTests(unittest.TestCase):
    def test_nahida_weapon_notes_keep_refinements_and_are_not_empty_overview(self):
        catalog = {
            "characters": ["Nahida"],
            "artifact_sets": ["Deepwood Memories", "Instructor"],
            "weapons": ["A Thousand Floating Dreams", "Sacrificial Fragments", "Favonius Codex", "Wandering Evenstar", "Magic Guide"],
        }
        html = """<!doctype html><html><head><title>Nahida Build and Guide</title></head><body>
        <h1>Nahida Build and Guide</h1><p>Last updated: October 25, 2026</p>
        <h2>Nahida Build</h2><h3>Weapons</h3><h4>Nahida Weapon Ranking</h4>
        <p>Weapon Notes</p>
        <p>A Thousand Floating Dreams R1 Nahida's signature weapon.</p>
        <p>Sacrificial Fragments R5 A strong EM stat stick.</p>
        <p>Favonius Codex R5 Provides Energy Recharge for the team.</p>
        <p>Wandering Evenstar R5 Great in ATK-scaling teams.</p>
        <p>Magic Guide R5 A direct downgrade to Sacrificial Fragments.</p>
        <h3>Artifact Sets</h3><h4>Nahida Artifact Ranking</h4><p>Artifact Notes</p>
        <p>Deepwood Memories Her usual best in slot.</p><p>Instructor In niche cases Nahida may run Instructor if another teammate has Deepwood.</p>
        <h3>Main Stats</h3><p>Sands: Elemental Mastery Goblet: Elemental Mastery Dendro DMG% Circlet: Elemental Mastery CRIT Rate / CRIT DMG</p>
        <h3>Nahida Investment Priority</h3><p>ER &gt; EM &gt; CRIT Rate = CRIT DMG</p>
        <h3>Nahida Statistics</h3><p>Statistics are not part of Build.</p></body></html>"""
        parsed = extract_build(html, "Nahida", "https://www.prydwen.gg/genshin-impact/characters/nahida", catalog, False)
        self.assertEqual(parsed["source"]["last_updated"], "October 25, 2026")
        self.assertIsNone(parsed["build"]["weapon_overview"])
        self.assertEqual(parsed["build"]["weapon_rankings"]["groups"][0]["ranking_method"], "weapon_notes")
        self.assertEqual(parsed["build"]["weapon_recommendations"]["format"], "qualitative_notes")
        self.assertEqual(parsed["build"]["weapon_recommendations"]["groups"][0]["recommendation_type"], "qualitative_notes")
        rows = parsed["build"]["weapon_rankings"]["groups"][0]["rows"]
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[0]["weapon"], "A Thousand Floating Dreams")
        self.assertEqual(rows[0]["refinement"], 1)
        self.assertEqual(list(parsed["build"]["artifact_profiles"]), ["general"])
        self.assertFalse(parsed["build"]["artifact_profiles"]["general"]["review_required"])

    def test_gaming_notes_that_mention_weapons_are_not_duplicate_rows(self):
        weapons = ["Serpent Spine", "Gest of the Mighty Wolf", "Fruitful Hook", "Beacon of the Reed Sea"]
        catalog = {"characters": ["Gaming"], "artifact_sets": ["Crimson Witch of Flames"], "weapons": weapons}
        text = (
            "Weapon Melt Team - Team Notes "
            "Serpent Spine R5 121.9% Melt Team - Team 5 Stacks assumed in this calculation. "
            "Gest of the Mighty Wolf R1 121.8% Melt Team - Team Competitive with both Serpent Spine and Fruitful Hook at high refinements. "
            "Fruitful Hook R5 121.0% Melt Team - Team Provides the same benefits as Serpent Spine. "
            "Serpent Spine R5 114.6% Melt Team - Team 3 Stacks assumed. Serpent Spine R5 performs about the same as R1; its DMG bonus at 3 stacks (10% x 3) matches R1 at full stacks (6% x 5). "
            "Beacon of the Reed Sea R1 114.1% Melt Team - Team —"
        )
        result = extract_ranking_sections(text, weapons, {re.sub(r"[^a-z0-9]+", "", w.casefold()) for w in weapons})
        rows = result["groups"][0]["rows"]
        self.assertEqual(len(rows), 5)
        self.assertEqual([row["weapon"] for row in rows].count("Serpent Spine"), 2)
        self.assertEqual(rows[0]["team_percent"], 121.9)
        self.assertIn("5 Stacks assumed", rows[0]["notes"])
        self.assertNotIn("Melt Team", rows[0]["notes"] or "")
        self.assertEqual(rows[3]["team_percent"], 114.6)


    def test_multiple_weapon_team_views_keep_all_rows(self):
        weapons = ["Engulfing Lightning", "Fractured Halo", "Staff of Homa", "Deathmatch", "Favonius Lance"]
        catalog = {re.sub(r"[^a-z0-9]+", "", item.casefold()) for item in weapons}
        source = (
            "Team view Durincole Team Lunar Team "
            "Weapon Durincole Team - Team Durincole Team - Solo Notes "
            "Engulfing Lightning R1 110% Durincole Team - Team 126% Durincole Team - Solo — "
            "Fractured Halo R1 110% Durincole Team - Team 126% Durincole Team - Solo — "
            "Weapon Lunar Team - Team Lunar Team - Solo Notes "
            "Engulfing Lightning R1 104% Lunar Team - Team 135% Lunar Team - Solo — "
            "Staff of Homa R1 102% Lunar Team - Team 120% Lunar Team - Solo —"
        )
        parsed = extract_ranking_sections(source, weapons, catalog)
        self.assertEqual([group["team_view"] for group in parsed["groups"]], ["Durincole Team", "Lunar Team"])
        self.assertEqual([len(group["rows"]) for group in parsed["groups"]], [2, 2])
        self.assertEqual(parsed["row_count"], 4)
        self.assertEqual(parsed["groups"][1]["rows"][0]["team_percent"], 104.0)
        self.assertEqual(parsed["groups"][1]["rows"][0]["solo_percent"], 135.0)

    def test_artifact_reason_keeps_other_set_mentioned_inside_sentence(self):
        text = (
            "Deepwood Memories Her usual best in slot. "
            "Instructor In niche cases Nahida may run Instructor if another teammate is running Deepwood Memories."
        )
        records = extract_entity_records(
            text,
            ["Deepwood Memories", "Instructor"],
            "artifact_set",
            {"deepwoodmemories", "instructor"},
        )
        instructor = next(record for record in records if record["name"] == "Instructor")
        self.assertEqual(
            instructor["reason"],
            "In niche cases Nahida may run Instructor if another teammate is running Deepwood Memories.",
        )
        self.assertFalse(instructor["review_required"])

    def test_catalog_item_matching_accepts_source_spelling_variants(self):
        text = "Staff of Scarlet Sands and Primordial Jade Winged Spear are listed."
        occurrences = item_occurrences(
            text,
            ["Staff of the Scarlet Sands", "Primordial Jade Winged-Spear"],
        )
        self.assertEqual([item[2] for item in occurrences], ["Staff of the Scarlet Sands", "Primordial Jade Winged-Spear"])

    def test_main_stats_removes_trailing_investment_tab_label(self):
        cleaned = clean_main_stats_lines(
            ["Sands Energy Recharge", "Goblet Electro DMG%", "Circlet CRIT Rate", "Investment Nahida"],
            "Nahida",
        )
        self.assertEqual(cleaned, ["Sands Energy Recharge", "Goblet Electro DMG%", "Circlet CRIT Rate"])

    def test_artifact_conditions_are_exposed_as_source_sentence_notes(self):
        reason = (
            "This set can still be her best option in Lunar-Charged teams. "
            "It provides useful stats to the character."
        )
        self.assertEqual(
            extract_artifact_conditions(reason),
            ["This set can still be her best option in Lunar-Charged teams."],
        )
        records = extract_entity_records(
            "Night of the Sky's Unveiling " + reason,
            ["Night of the Sky's Unveiling"],
            "artifact_set",
            {"nightoftheskysunveiling"},
        )
        self.assertEqual(records[0]["source_classification"], "conditional_primary")
        self.assertEqual(records[0]["conditions"], ["This set can still be her best option in Lunar-Charged teams."])
        self.assertEqual(records[0]["conditions_extraction_method"], "source_sentence_heuristic")

    def test_main_stats_cleaner_handles_tab_label_as_joined_or_split_nodes(self):
        cases = [
            ["Sands Energy Recharge", "Circlet CRIT Rate", "Investment Gaming"],
            ["Sands Energy Recharge", "Circlet CRIT Rate", "Investment", "Gaming"],
            ["Sands Energy Recharge", "Circlet CRIT Rate Investment Gaming"],
            ["Sands Energy Recharge", "Circlet CRIT Rate", "Investment", "Gaming", ""],
        ]
        for lines in cases:
            cleaned_lines = clean_main_stats_lines(lines, "Gaming")
            cleaned_text = clean_main_stats_text(" ".join(cleaned_lines), "Gaming")
            self.assertNotRegex(cleaned_text, r"Investment\s+Gaming$")
            self.assertNotRegex(cleaned_text, r"Investment$")

    def test_extract_build_reports_main_stats_boundary_clean_after_tab_cleanup(self):
        fixture_html = (ROOT / "data" / "sample_raiden_prydwen.html").read_text(encoding="utf-8")
        fixture_catalog = json.loads((ROOT / "data" / "item_catalog.sample.json").read_text(encoding="utf-8"))
        html = fixture_html.replace(
            "<p>Circlet: CRIT Rate / CRIT DMG / Elemental Mastery</p>",
            "<p>Circlet: CRIT Rate / CRIT DMG / Elemental Mastery</p>\n<p>Investment</p>\n<p>Raiden Shogun</p>",
        )
        parsed = extract_build(
            html,
            "Raiden Shogun",
            "https://www.prydwen.gg/genshin-impact/characters/raiden-shogun",
            fixture_catalog,
            True,
        )
        stats = parsed["build"]["main_stats_structured"]
        self.assertTrue(parsed["extraction_quality"]["main_stats_boundary_clean"])
        self.assertNotRegex(stats["raw_text"], r"Investment\s+Raiden Shogun$")
        self.assertNotRegex(stats["slots"]["Circlet"]["raw_text"], r"Investment")

    def test_main_stats_does_not_overwrite_sands_when_notes_repeat_word(self):
        parsed = extract_main_stats_structured(
            "Sands: Energy Recharge / ATK% / Elemental Mastery ATK% is better than ER% Sands if requirements are met. "
            "Goblet: ATK% / Electro DMG% / Elemental Mastery Circlet: CRIT Rate / CRIT DMG / Elemental Mastery"
        )
        self.assertIn("ATK%", parsed["slots"]["Sands"]["options"])
        self.assertIn("Energy Recharge", parsed["slots"]["Sands"]["options"])
        self.assertIn("Elemental Mastery", parsed["slots"]["Goblet"]["options"])
        self.assertEqual(len(parsed["slots"]), 3)

    def test_gaming_main_stats_options_keep_their_own_team_conditions(self):
        parsed = extract_main_stats_structured(
            "Sands Elemental Mastery Used in Multiplicative Reaction teams. "
            "ATK% Used in Non-Multiplicative Reaction teams. "
            "Energy Recharge Used pre-C4 as his Energy requirements are quite large."
        )
        sands = parsed["slots"]["Sands"]
        self.assertEqual(sands["options"], ["Elemental Mastery", "ATK%", "Energy Recharge"])
        details = {item["name"]: item for item in sands["option_details"]}
        self.assertIn("Multiplicative Reaction teams", details["Elemental Mastery"]["conditions"][0])
        self.assertIn("Non-Multiplicative Reaction teams", details["ATK%"]["conditions"][0])
        self.assertIn("pre-C4", details["Energy Recharge"]["conditions"][0])
        self.assertTrue(all(item["semantic_review_status"] == "pending" for item in details.values()))
        self.assertIsNone(sands["notes"])

    def test_nahida_main_stats_conditions_are_attached_to_mentioned_options(self):
        parsed = extract_main_stats_structured(
            "Goblet Elemental Mastery Dendro DMG% Most teams will want her on full EM, "
            "but she can build Dendro DMG% if another unit uses a full EM build already."
        )
        details = {item["name"]: item for item in parsed["slots"]["Goblet"]["option_details"]}
        self.assertEqual(set(details), {"Elemental Mastery", "Dendro DMG%"})
        for detail in details.values():
            self.assertTrue(detail["rationale"])
            self.assertIn("if another unit", detail["conditions"][0])

    def test_raiden_reaction_dps_main_stat_condition_is_preserved(self):
        parsed = extract_main_stats_structured(
            "Circlet CRIT Rate / CRIT DMG / Elemental Mastery "
            "CRIT for Main DPS, Elemental Mastery for Reaction DPS."
        )
        details = {item["name"]: item for item in parsed["slots"]["Circlet"]["option_details"]}
        self.assertEqual(set(details), {"CRIT Rate", "CRIT DMG", "Elemental Mastery"})
        self.assertTrue(all(any("Reaction DPS" in x for x in item["conditions"]) for item in details.values()))

    def test_stat_priority_keeps_conditional_context_separate_from_base_order(self):
        parsed = extract_stat_priority_structured(
            "Stats CRIT Rate = CRIT DMG > ER > ATK% "
            "ATK% is better than ER% if Raiden and her team has already met their Energy Recharge requirements. "
            "If running Reaction DPS, EM is her sole priority."
        )
        self.assertEqual(parsed["expression"], "CRIT Rate = CRIT DMG > ER > ATK%")
        self.assertEqual(len(parsed["priority_modifiers"]), 2)
        self.assertTrue(parsed["review_required"])
        self.assertEqual(parsed["semantic_review_status"], "pending")

    def test_weapon_overview_removes_joined_next_section_heading(self):
        raw = "Raiden's signature is Engulfing Lightning. Other options are Favonius Lance. Weapons Raiden Shogun"
        self.assertEqual(
            clean_weapon_overview(raw, "Raiden Shogun"),
            "Raiden's signature is Engulfing Lightning. Other options are Favonius Lance.",
        )

    def test_weapon_notes_and_numeric_ranking_have_distinct_formats(self):
        notes = {"groups": [{"ranking_method": "weapon_notes", "rows": [{"weapon": "Magic Guide"}]}], "row_count": 1, "extraction_method": "refinement_anchored_rows"}
        numeric = {"groups": [{"ranking_method": "percentage_table_text_rows", "rows": [{"weapon": "Engulfing Lightning"}]}], "row_count": 1, "extraction_method": "refinement_anchored_rows"}
        self.assertEqual(weapon_recommendation_descriptor(notes)["format"], "qualitative_notes")
        self.assertEqual(weapon_recommendation_descriptor(notes)["ordering_semantics"], "source_display_order_only_no_numeric_rank_inferred")
        self.assertEqual(weapon_recommendation_descriptor(numeric)["format"], "numeric_ranking")


    def test_gaming_circlet_depends_on_constellations_applies_to_crit_pair(self):
        parsed = extract_main_stats_structured(
            "Circlet CRIT Rate / CRIT DMG Depends on Constellations and currently equipped weapon on Gaming."
        )
        details = {item["name"]: item for item in parsed["slots"]["Circlet"]["option_details"]}
        self.assertIn("Depends on Constellations", details["CRIT Rate"]["conditions"][0])
        self.assertIn("Depends on Constellations", details["CRIT DMG"]["conditions"][0])

    def test_nahida_favonius_codex_note_is_specific_to_crit_rate(self):
        parsed = extract_main_stats_structured(
            "Circlet Elemental Mastery CRIT Rate / CRIT DMG You can also use a CRIT Rate circlet if equipped with a Favonius Codex."
        )
        details = {item["name"]: item for item in parsed["slots"]["Circlet"]["option_details"]}
        self.assertTrue(any("Favonius Codex" in item for item in details["CRIT Rate"]["rationale"]))
        self.assertFalse(any("Favonius Codex" in item for item in details["CRIT DMG"]["rationale"]))

    def test_weapon_overview_cleanup_is_applied_and_raw_source_is_retained(self):
        fixture_html = (ROOT / "data" / "sample_raiden_prydwen.html").read_text(encoding="utf-8")
        fixture_catalog = json.loads((ROOT / "data" / "item_catalog.sample.json").read_text(encoding="utf-8"))
        html = fixture_html.replace(
            "Favonius Lance is behind for personal damage but provides team energy.</p>",
            "Favonius Lance is behind for personal damage but provides team energy. Weapons Raiden Shogun</p>",
        )
        parsed = extract_build(
            html,
            "Raiden Shogun",
            "https://www.prydwen.gg/genshin-impact/characters/raiden-shogun",
            fixture_catalog,
            True,
        )
        self.assertIn("Weapons Raiden Shogun", parsed["build"]["weapon_overview_source_text"])
        self.assertNotRegex(parsed["build"]["weapon_overview"], r"Weapons\s+Raiden Shogun$")
        self.assertTrue(parsed["extraction_quality"]["weapon_overview_boundary_clean"])

    def test_weapon_recommendation_groups_are_explicitly_typed(self):
        fixture_html = (ROOT / "data" / "sample_raiden_prydwen.html").read_text(encoding="utf-8")
        fixture_catalog = json.loads((ROOT / "data" / "item_catalog.sample.json").read_text(encoding="utf-8"))
        parsed = extract_build(
            fixture_html,
            "Raiden Shogun",
            "https://www.prydwen.gg/genshin-impact/characters/raiden-shogun",
            fixture_catalog,
            True,
        )
        data = parsed["build"]["weapon_recommendations"]
        self.assertEqual(data["format"], "numeric_ranking")
        self.assertTrue(all(group["recommendation_type"] == "numeric_ranking" for group in data["groups"]))

    def test_extracted_record_has_separate_semantic_review_status(self):
        fixture_html = (ROOT / "data" / "sample_raiden_prydwen.html").read_text(encoding="utf-8")
        fixture_catalog = json.loads((ROOT / "data" / "item_catalog.sample.json").read_text(encoding="utf-8"))
        parsed = extract_build(
            fixture_html,
            "Raiden Shogun",
            "https://www.prydwen.gg/genshin-impact/characters/raiden-shogun",
            fixture_catalog,
            True,
        )
        self.assertEqual(parsed["schema_version"], "0.2.6")
        self.assertEqual(parsed["review"]["parsing_status"], "parsed")
        self.assertEqual(parsed["review"]["semantic_review_status"], "pending")
        self.assertTrue(parsed["review"]["semantic_review_required"])
        artifact = parsed["build"]["artifact_profiles"]["main_dps"]["items"][0]
        self.assertEqual(artifact["classification_origin"], "parser_heuristic")
        self.assertEqual(artifact["semantic_review_status"], "pending")
        self.assertIn("weapon_recommendations", parsed["build"])



if __name__ == "__main__":
    unittest.main()
