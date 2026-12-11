"""Deterministic unit & competency test suite for the RSBP Opsi A KBS."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from src.certainty_factor import combine_cf
from src.kb_builder import build_kb
from src.llm_groq import _clean_json_text, verify_grounding
from src.rule_engine import KBSRuleEngine
from src.schemas import ParsedQuery, UserConditions


class TestGenshinBuildKBS(unittest.TestCase):
    """Covers KB construction, competency questions, inference scenarios, and grounding."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory()
        cls.project_root = Path(__file__).resolve().parents[1]
        cls.audit_dir = cls.project_root.parent / "audit-10-characters-v0.2.5"
        if cls.audit_dir.is_dir():
            cls.output_dir = Path(cls._tmpdir.name)
            cls.build_result = build_kb(cls.audit_dir, cls.output_dir)
            db_path = cls.output_dir / "kbs.db"
        else:
            data_dir = cls.project_root / "data"
            db_path = data_dir / "kbs.db"
            kg_path = data_dir / "knowledge_graph.json"
            kg = json.loads(kg_path.read_text(encoding="utf-8"))
            cls.build_result = {
                "db_path": str(db_path),
                "kg_path": str(kg_path),
                "stats": kg["stats"],
            }
        cls.engine = KBSRuleEngine(db_path)
        cls.catalog = cls.engine.get_catalog_snapshot()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpdir.cleanup()

    def test_01_kb_build_completeness_and_kg_facts(self) -> None:
        stats = self.build_result["stats"]
        self.assertEqual(stats["kb_characters"], 10)
        self.assertEqual(stats["catalog_characters"], 124)
        self.assertEqual(stats["catalog_artifacts"], 63)
        self.assertEqual(stats["catalog_weapons"], 253)
        self.assertGreaterEqual(stats["kg_triples"], 50)
        kg_path = Path(self.build_result["kg_path"])
        self.assertTrue(kg_path.is_file())
        kg = json.loads(kg_path.read_text(encoding="utf-8"))
        self.assertEqual(len(kg["triples"]), stats["kg_triples"])

    def test_02_cq1_raiden_main_dps(self) -> None:
        res = self.engine.evaluate(
            ParsedQuery(character="Raiden Shogun", build_profile="main_dps")
        )
        self.assertEqual(res.status, "matched")
        self.assertEqual(res.resolved_profile, "main_dps")
        self.assertEqual(res.primary_artifacts[0]["name"], "Emblem of Severed Fate")
        self.assertEqual(res.primary_weapons[0]["name"], "Engulfing Lightning")
        self.assertIn("prydwen.gg", res.source["url"])

    def test_03_cq2_raiden_reaction_dps(self) -> None:
        res = self.engine.evaluate(
            ParsedQuery(character="Raiden", build_profile="reaction_dps")
        )
        self.assertEqual(res.status, "matched")
        self.assertEqual(res.resolved_profile, "reaction_dps")
        self.assertEqual(res.primary_artifacts[0]["name"], "Flower of Paradise Lost")
        placeholders = [a["name"] for a in res.placeholder_artifacts]
        self.assertIn("2PC EM Combinations", placeholders)

    def test_04_conditional_lunar_team_promotes_artifact_and_selects_weapon_view(self) -> None:
        res = self.engine.evaluate(
            ParsedQuery(
                character="Raiden Shogun",
                build_profile="main_dps",
                conditions=UserConditions(team_archetype="lunar"),
            )
        )
        self.assertEqual(res.status, "matched")
        self.assertEqual(res.selected_team_view, "Lunar Team")
        self.assertEqual(res.primary_artifacts[0]["name"], "Night of the Sky's Unveiling")
        self.assertTrue(res.primary_artifacts[0]["promoted_by_condition"])

    def test_05_early_game_prioritizes_f2p_weapons(self) -> None:
        res = self.engine.evaluate(
            ParsedQuery(
                character="Raiden Shogun",
                conditions=UserConditions(game_stage="early_game"),
            )
        )
        self.assertEqual(res.status, "matched")
        primary_names = [w["name"] for w in res.primary_weapons]
        self.assertIn('"The Catch"', primary_names)
        self.assertIn("Favonius Lance", primary_names)
        self.assertNotIn("Engulfing Lightning", primary_names)
        self.assertTrue(any("early-game" in n.lower() for n in res.notes))

    def test_06_kaeya_early_game_returns_data_unavailable(self) -> None:
        res = self.engine.evaluate(
            ParsedQuery(
                character="Kaeya",
                conditions=UserConditions(game_stage="early_game"),
            )
        )
        self.assertEqual(res.status, "data_unavailable")
        self.assertEqual(res.character, "Kaeya")
        trace_map = {step.rule_id: step.outcome for step in res.rule_trace}
        self.assertEqual(trace_map["R02_CATALOG_VALIDATION"], "passed")
        self.assertEqual(trace_map["R03_KB_COVERAGE"], "not_found")
        self.assertEqual(res.allowed_item_names, [])

    def test_07_unknown_character_returns_invalid_character(self) -> None:
        res = self.engine.evaluate(ParsedQuery(character="Naruto"))
        self.assertEqual(res.status, "invalid_character")
        self.assertEqual(res.rule_trace[-1].rule_id, "R02_CATALOG_VALIDATION")
        self.assertEqual(res.rule_trace[-1].outcome, "not_found")

    def test_08_eligibility_constraint_not_met_missing_lunar(self) -> None:
        res = self.engine.evaluate(
            ParsedQuery(
                character="Raiden Shogun",
                build_profile="main_dps",
                intent="check_item_eligibility",
                conditions=UserConditions(specific_artifact_query="Night of the Sky's Unveiling"),
            )
        )
        self.assertEqual(res.status, "constraint_not_met")
        self.assertIsNotNone(res.eligibility_verdict)
        self.assertFalse(res.eligibility_verdict["eligible"])
        self.assertIn("lunar", res.eligibility_verdict["missing_conditions"])

    def test_09_eligibility_constraint_met_with_lunar(self) -> None:
        res = self.engine.evaluate(
            ParsedQuery(
                character="Raiden Shogun",
                build_profile="main_dps",
                intent="check_item_eligibility",
                conditions=UserConditions(
                    team_archetype="lunar",
                    specific_artifact_query="Night of the Sky's Unveiling",
                ),
            )
        )
        self.assertEqual(res.status, "matched")
        self.assertTrue(res.eligibility_verdict["eligible"])

    def test_10_eligibility_wrong_profile_flower_of_paradise_lost_on_main_dps(self) -> None:
        res = self.engine.evaluate(
            ParsedQuery(
                character="Raiden Shogun",
                build_profile="main_dps",
                intent="check_item_eligibility",
                conditions=UserConditions(specific_artifact_query="Flower of Paradise Lost"),
            )
        )
        self.assertEqual(res.status, "constraint_not_met")
        self.assertFalse(res.eligibility_verdict["eligible"])
        self.assertIn("reaction_dps", res.eligibility_verdict["reason"])

    def test_11_nonexistent_profile_returns_constraint_not_met(self) -> None:
        res = self.engine.evaluate(
            ParsedQuery(character="Raiden Shogun", build_profile="support")
        )
        self.assertEqual(res.status, "constraint_not_met")
        self.assertEqual(res.available_profiles, ["main_dps", "reaction_dps"])

    def test_12_arlecchino_vape_vs_overload_weapon_tables(self) -> None:
        vape = self.engine.evaluate(
            ParsedQuery(character="Arlecchino", conditions=UserConditions(team_archetype="vape"))
        )
        overload = self.engine.evaluate(
            ParsedQuery(character="Arlecchino", conditions=UserConditions(team_archetype="overload"))
        )
        self.assertEqual(vape.selected_team_view, "Vape")
        self.assertEqual(overload.selected_team_view, "Overload")
        self.assertEqual(vape.primary_weapons[0]["name"], "Staff of the Scarlet Sands")
        self.assertEqual(overload.primary_weapons[0]["name"], "Crimson Moon's Semblance")

    def test_13_mavuika_main_dps_vs_support(self) -> None:
        dps = self.engine.evaluate(ParsedQuery(character="Mavuika", build_profile="main_dps"))
        sup = self.engine.evaluate(ParsedQuery(character="Mavuika", build_profile="support"))
        self.assertEqual(dps.resolved_profile, "main_dps")
        self.assertEqual(sup.resolved_profile, "support")
        sup_names = [a["name"] for a in (*sup.primary_artifacts, *sup.alternative_artifacts)]
        self.assertIn("Scroll of the Hero of Cinder City", sup_names)

    def test_14_qualitative_weapon_format_furina(self) -> None:
        res = self.engine.evaluate(ParsedQuery(character="Furina"))
        self.assertEqual(res.status, "matched")
        self.assertEqual(res.resolved_profile, "general")
        self.assertEqual(res.primary_artifacts[0]["name"], "Golden Troupe")
        self.assertTrue(len(res.primary_weapons) >= 3)

    def test_15_nahida_conditional_deepwood_covered_promotes_instructor(self) -> None:
        res = self.engine.evaluate(
            ParsedQuery(
                character="Nahida",
                conditions=UserConditions(other_holder_has_deepwood=True),
            )
        )
        self.assertEqual(res.status, "matched")
        self.assertEqual(res.primary_artifacts[0]["name"], "Instructor")
        self.assertTrue(res.primary_artifacts[0]["promoted_by_condition"])

    def test_16_out_of_scope_intent(self) -> None:
        res = self.engine.evaluate(ParsedQuery(intent="out_of_scope"))
        self.assertEqual(res.status, "out_of_scope")
        self.assertEqual(res.rule_trace[0].rule_id, "R01_SCOPE_CHECK")

    def test_17_grounding_verifier_catches_hallucinations(self) -> None:
        kaeya_inf = self.engine.evaluate(ParsedQuery(character="Kaeya"))
        bad_text = "Untuk Kaeya, Anda bisa memakai Engulfing Lightning atau Crimson Witch of Flames."
        check_bad = verify_grounding(
            bad_text, kaeya_inf, self.catalog["weapons"], self.catalog["artifacts"]
        )
        self.assertFalse(check_bad["grounded"])
        self.assertIn("Engulfing Lightning", check_bad["hallucinated_items"])
        self.assertIn("Crimson Witch of Flames", check_bad["hallucinated_items"])

        good_text = "Kaeya terdaftar di Genshin DB, namun data build-nya belum tersedia di Knowledge Base."
        check_good = verify_grounding(
            good_text, kaeya_inf, self.catalog["weapons"], self.catalog["artifacts"]
        )
        self.assertTrue(check_good["grounded"])

    def test_18_clean_json_text_strips_think_and_fences(self) -> None:
        raw = '<think>Analyzing query...</think>\n```json\n{"character": "Kaeya", "intent": "build_recommendation"}\n```'
        cleaned = _clean_json_text(raw)
        data = json.loads(cleaned)
        self.assertEqual(data["character"], "Kaeya")

    def test_19_cf_math_and_monotonicity(self) -> None:
        self.assertAlmostEqual(combine_cf(0.85, 0.15), 0.8725, places=4)
        self.assertAlmostEqual(combine_cf(-0.5, -0.4), -0.7, places=4)
        self.assertAlmostEqual(combine_cf(0.6, -0.35), 0.3846, places=4)

        lunar = self.engine.evaluate(
            ParsedQuery(
                character="Raiden Shogun",
                build_profile="main_dps",
                conditions=UserConditions(team_archetype="lunar"),
            )
        )
        promoted = lunar.primary_artifacts[0]
        base_primary = next(
            a for a in lunar.primary_artifacts if a["name"] == "Emblem of Severed Fate"
        )
        self.assertEqual(promoted["name"], "Night of the Sky's Unveiling")
        self.assertGreater(promoted["certainty_factor"], base_primary["certainty_factor"])

    def test_20_frame_inheritance_chain_and_slots(self) -> None:
        dps = self.engine.evaluate(
            ParsedQuery(character="Raiden Shogun", build_profile="main_dps")
        )
        self.assertIsNotNone(dps.frame_context)
        self.assertEqual(
            dps.frame_context["inheritance_chain"],
            ["Raiden Shogun::main_dps", "MainDPSFrame", "BaseBuildFrame"],
        )
        self.assertIn("equipment_scope", dps.frame_context["inherited_slots"])
        self.assertEqual(
            dps.frame_context["overridden_slots"]["recommended_primary_artifact"],
            "Emblem of Severed Fate",
        )

        react = self.engine.evaluate(
            ParsedQuery(character="Raiden Shogun", build_profile="reaction_dps")
        )
        self.assertEqual(
            react.frame_context["inheritance_chain"],
            ["Raiden Shogun::reaction_dps", "ReactionDPSFrame", "BaseBuildFrame"],
        )

    def test_21_fuzzy_matching_character_typos(self) -> None:
        arle = self.engine.evaluate(ParsedQuery(character="Arlechino"))
        self.assertEqual(arle.status, "matched")
        self.assertEqual(arle.character, "Arlecchino")
        self.assertIsNotNone(arle.fuzzy_match)
        self.assertEqual(arle.fuzzy_match["matched"], "Arlecchino")

        neuvi = self.engine.evaluate(ParsedQuery(character="Neuvilete"))
        self.assertEqual(neuvi.status, "matched")
        self.assertEqual(neuvi.character, "Neuvillette")

        kaeya = self.engine.evaluate(ParsedQuery(character="Kaeyaa"))
        self.assertEqual(kaeya.status, "data_unavailable")
        self.assertEqual(kaeya.character, "Kaeya")
        self.assertIsNotNone(kaeya.fuzzy_match)

        goku = self.engine.evaluate(ParsedQuery(character="Goku"))
        self.assertEqual(goku.status, "invalid_character")

    def test_22_fuzzy_matching_artifact_eligibility(self) -> None:
        res = self.engine.evaluate(
            ParsedQuery(
                character="Raiden Shogun",
                build_profile="main_dps",
                intent="check_item_eligibility",
                conditions=UserConditions(specific_artifact_query="Flower of Paradis Lost"),
            )
        )
        self.assertEqual(res.status, "constraint_not_met")
        self.assertEqual(res.eligibility_verdict["item"], "Flower of Paradise Lost")
        self.assertFalse(res.eligibility_verdict["eligible"])

    def test_23_multi_role_summary_when_role_omitted(self) -> None:
        raiden = self.engine.evaluate(ParsedQuery(character="Raiden Shogun"))
        self.assertEqual([r["profile_key"] for r in raiden.all_roles_summary], ["main_dps", "reaction_dps"])
        self.assertIn("Flower of Paradise Lost", raiden.allowed_item_names)
        self.assertIn("Emblem of Severed Fate", raiden.allowed_item_names)

        mavuika = self.engine.evaluate(ParsedQuery(character="Mavuika"))
        self.assertEqual([r["profile_key"] for r in mavuika.all_roles_summary], ["main_dps", "support"])
        self.assertIn("Scroll of the Hero of Cinder City", mavuika.allowed_item_names)

        summary_text = (
            "Raiden Shogun punya 2 role: main_dps memakai Emblem of Severed Fate "
            "dan reaction_dps memakai Flower of Paradise Lost."
        )
        grounding = verify_grounding(
            summary_text, raiden, self.catalog["weapons"], self.catalog["artifacts"]
        )
        self.assertTrue(grounding["grounded"])

    def test_24_kg_contains_frame_inheritance_triples(self) -> None:
        kg = json.loads(Path(self.build_result["kg_path"]).read_text(encoding="utf-8"))
        inherits_triples = [t for t in kg["triples"] if t["predicate"] == "inheritsFrom"]
        self.assertGreaterEqual(len(inherits_triples), 10)
        self.assertIn("frames", kg)
        self.assertGreaterEqual(len(kg["frames"]), 5)


if __name__ == "__main__":
    unittest.main()
