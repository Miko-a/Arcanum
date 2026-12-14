"""Rule-guided retrieval, tested with an in-memory store (no database, no Ollama)."""

import unittest

from kb.retrieval import CharacterRole, Chunk, NameResolver, RetrievalQuery, Retriever, profile_label

CHARACTERS = [
    "Arlecchino", "Furina", "Hu Tao", "Kaeya", "Kamisato Ayaka", "Kamisato Ayato",
    "Mavuika", "Nahida", "Raiden Shogun", "Yae Miko",
]
ITEMS = [
    "Deepwood Memories", "Instructor", "Gilded Dreams", "Flower of Paradise Lost",
    "Silken Moon's Serenade", "Emblem of Severed Fate", "Engulfing Lightning",
    '"The Catch"', "Favonius Lance", "Crimson Witch of Flames",
]

_ids = iter(range(1, 1000))


def _artifact(character, index, name, profile, role, classification, tags=(), sim=0.5):
    chunk = Chunk(
        chunk_id=next(_ids), character=character, chunk_index=index,
        chunk_type="artifact_recommendation", section_title=f"Artifact - {role} - {name}",
        build_profile=profile, team_view=None, content=f"{name} for {role}",
        metadata={
            "items": [{"name": name}], "classification": classification,
            "role_label": role, "condition_tags": list(tags),
        },
    )
    return chunk, sim


def _weapons(character, index, team_view=None, items=(), sim=0.5):
    title = f"Weapon ranking - {team_view}" if team_view else "Weapon ranking"
    chunk = Chunk(
        chunk_id=next(_ids), character=character, chunk_index=index, chunk_type="weapon_ranking",
        section_title=title, build_profile=None, team_view=team_view, content=title,
        metadata={"items": [dict(item) for item in items]},
    )
    return chunk, sim


def _stats(character, index, sim=0.5):
    chunk = Chunk(
        chunk_id=next(_ids), character=character, chunk_index=index, chunk_type="main_stats",
        section_title="Main stats", build_profile=None, team_view=None, content="Main stats", metadata={},
    )
    return chunk, sim


BUDGET = {"name": "Favonius Lance", "refinement": 5, "is_budget_friendly": True}
PREMIUM = {"name": "Engulfing Lightning", "refinement": 1, "is_budget_friendly": False}
BUDGET_AGAIN = {"name": "Favonius Lance", "refinement": 5, "is_budget_friendly": True, "notes": "50% Uptime"}

DATA = {
    "Nahida": [
        _artifact("Nahida", 0, "Deepwood Memories", "general", "General", "primary", sim=0.62),
        _artifact("Nahida", 1, "Instructor", "general", "General", "alternative", ["deepwood_covered"], sim=0.52),
        _weapons("Nahida", 2, sim=0.51),
        _stats("Nahida", 3, sim=0.49),
    ],
    "Raiden Shogun": [
        _weapons("Raiden Shogun", 0, "Durincole Team", [PREMIUM, BUDGET, BUDGET_AGAIN], sim=0.69),
        _weapons("Raiden Shogun", 1, "Lunar Team", [PREMIUM, BUDGET], sim=0.69),
        _artifact("Raiden Shogun", 2, "Emblem of Severed Fate", "main_dps", "Main DPS", "primary", sim=0.60),
        _artifact("Raiden Shogun", 3, "Gilded Dreams", "main_dps", "Main DPS", "alternative",
                  ["aggravate", "hyperbloom"], sim=0.66),
        _artifact("Raiden Shogun", 4, "Flower of Paradise Lost", "reaction_dps", "Reaction DPS", "primary",
                  ["deepwood_covered", "hyperbloom"], sim=0.67),
        _artifact("Raiden Shogun", 5, "Deepwood Memories", "reaction_dps", "Reaction DPS", "alternative",
                  ["no_other_holder"], sim=0.68),
        _artifact("Raiden Shogun", 6, "Silken Moon's Serenade", "reaction_dps", "Reaction DPS", "alternative",
                  ["lunar"], sim=0.72),
        _artifact("Raiden Shogun", 7, "Gilded Dreams", "reaction_dps", "Reaction DPS", "alternative",
                  ["sole_electro"], sim=0.61),
        _artifact("Raiden Shogun", 8, "2PC EM Combinations", "reaction_dps", "Reaction DPS", "placeholder",
                  ["suboptimal_placeholder"], sim=0.55),
        _stats("Raiden Shogun", 9, sim=0.40),
    ],
    "Arlecchino": [
        _weapons("Arlecchino", 0, "Vape", sim=0.54),
        _weapons("Arlecchino", 1, "Overload", sim=0.50),
        _artifact("Arlecchino", 2, "Crimson Witch of Flames", "general", "General", "primary", sim=0.45),
    ],
    "Furina": [
        _artifact("Furina", 0, "Golden Troupe", "general", "General", "primary", sim=0.5),
        _weapons("Furina", 1, sim=0.5),
    ],
    # Guide tabs "Main DPS" and "Support"; the tier list calls her support role Damage Support.
    "Mavuika": [
        _artifact("Mavuika", 0, "Obsidian Codex", "main_dps", "Main DPS", "primary", sim=0.6),
        _artifact("Mavuika", 1, "Scroll of the Hero of Cinder City", "support", "Support", "primary", sim=0.6),
        _weapons("Mavuika", 2, sim=0.5),
    ],
    # Not in the tier list (V5 falls back to the guide tabs).
    "Yae Miko": [
        _artifact("Yae Miko", 0, "Golden Troupe", "general", "General", "primary", sim=0.5),
    ],
    "Kamisato Ayato": [
        _artifact("Kamisato Ayato", 0, "Echoes of an Offering", "main_dps", "Main DPS", "primary", sim=0.5),
        _artifact("Kamisato Ayato", 1, "Heart of Depth", "source_profile_2", None, "primary", sim=0.5),
    ],
}

ROLES = {
    "Raiden Shogun": [CharacterRole("on_field_dps", "T2"), CharacterRole("damage_support", "T2", ("reaction",))],
    "Mavuika": [CharacterRole("on_field_dps", "T0", ("expert (-2)",)), CharacterRole("damage_support", "T1")],
    "Nahida": [CharacterRole("pure_support", "T1.5", ("high app",))],
    "Furina": [CharacterRole("damage_support", "T1")],
    "Arlecchino": [CharacterRole("on_field_dps", "T1", ("expert (-1)",))],
    "Kaeya": [CharacterRole("damage_support", "T3", ("high app",))],
}


class FakeStore:
    def __init__(self, data=DATA, roles=ROLES):
        self.data = data
        self.roles = roles
        self.similarity = {chunk.chunk_id: sim for rows in data.values() for chunk, sim in rows}
        self.vector_calls = 0

    def character_names(self):
        return CHARACTERS

    def item_names(self):
        return ITEMS

    def chunks_for(self, character):
        return [chunk for chunk, _ in self.data.get(character, [])]

    def roles_for(self, character):
        return list(self.roles.get(character, []))

    def similarities(self, query_vector, chunk_ids):
        self.vector_calls += 1
        return {chunk_id: self.similarity[chunk_id] for chunk_id in chunk_ids}

    def search_all(self, query_vector, k):
        self.vector_calls += 1
        rows = [row for rows in self.data.values() for row in rows]
        return sorted(rows, key=lambda row: -row[1])[:k]


class FakeEmbedder:
    def __init__(self):
        self.calls = []

    def embed_query(self, query):
        self.calls.append(query)
        return [1.0]


def _ranked(result):
    return [scored.chunk.label for scored in result.chunks]


class RetrievalTestCase(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        self.embedder = FakeEmbedder()
        self.retriever = Retriever(self.store, self.embedder)

    def retrieve(self, k=None, **fields):
        fields.setdefault("text", "question")
        fields["conditions"] = set(fields.get("conditions", ()))
        return self.retriever.retrieve(RetrievalQuery(**fields), k=k)

    def outcome(self, result, rule_id):
        return next(step.outcome for step in result.trace if step.rule_id == rule_id)


class GateTests(RetrievalTestCase):
    def assertStoppedBeforeVector(self, result, status, rule_id):
        self.assertEqual(result.status, status)
        self.assertEqual(result.trace[-1].rule_id, rule_id)
        self.assertEqual(result.trace[-1].outcome, "stopped")
        self.assertEqual(result.chunks, [])
        self.assertEqual(self.embedder.calls, [])
        self.assertEqual(self.store.vector_calls, 0)

    def test_v1_out_of_scope(self):
        result = self.retrieve(character="raiden", intent="out_of_scope")
        self.assertStoppedBeforeVector(result, "out_of_scope", "V1_SCOPE")

    def test_v2_missing_character_needs_clarification(self):
        result = self.retrieve(character=None, topic="artifact")
        self.assertStoppedBeforeVector(result, "needs_clarification", "V2_CLARIFICATION")

    def test_v3_unknown_character(self):
        result = self.retrieve(character="naruto")
        self.assertStoppedBeforeVector(result, "invalid_character", "V3_CHARACTER")

    def test_v3_corrects_typo_and_alias(self):
        typo = self.retrieve(character="arlechino")
        self.assertEqual(typo.character, "Arlecchino")
        self.assertEqual(typo.character_match["method"], "fuzzy")
        alias = self.retrieve(character="raiden")
        self.assertEqual(alias.character, "Raiden Shogun")
        self.assertEqual(self.outcome(alias, "V3_CHARACTER"), "fired")

    def test_v4_valid_character_without_guide(self):
        result = self.retrieve(character="Kaeya")
        self.assertEqual(result.character, "Kaeya")
        self.assertStoppedBeforeVector(result, "data_unavailable", "V4_DATA_AVAILABLE")

    def test_v5_role_not_in_tier_list(self):
        result = self.retrieve(character="nahida", role="on_field_dps")
        self.assertStoppedBeforeVector(result, "constraint_not_met", "V5_ROLE")
        self.assertEqual(
            result.message,
            "Di tier list Prydwen, Nahida hanya Pure Support / Sustain (T1.5, high app); bukan On-Field DPS.",
        )

    def test_v5_specific_support_role_must_match(self):
        result = self.retrieve(character="mavuika", role="pure_support")
        self.assertStoppedBeforeVector(result, "constraint_not_met", "V5_ROLE")
        self.assertIn("On-Field DPS (T0, expert (-2)) dan Damage Support (T1)", result.message)

    def test_v5_fallback_stops_when_no_guide_tab_fits(self):
        # Ayato is not in the tier list and his guide has only on-field style tabs.
        result = self.retrieve(character="ayato", role="pure_support")
        self.assertStoppedBeforeVector(result, "constraint_not_met", "V5_ROLE")
        self.assertIn("Main DPS dan Source Profile 2", result.message)


class RoleTests(RetrievalTestCase):
    def artifact_profiles(self, result):
        return {s.chunk.build_profile for s in result.chunks if s.chunk.chunk_type == "artifact_recommendation"}

    def test_role_from_tier_list_with_general_guide(self):
        # The old check rejected these: their guides have only a General tab.
        for character, role in (("arlecchino", "on_field_dps"), ("furina", "support"), ("nahida", "support")):
            with self.subTest(character=character, role=role):
                result = self.retrieve(character=character, role=role, k=20)
                self.assertEqual(result.status, "ok")
                self.assertEqual(self.outcome(result, "V5_ROLE"), "passed")
                self.assertEqual(result.build_profiles, ["general"])
                self.assertTrue(any("tidak memisahkan build per role" in note for note in result.notes))

    def test_support_tab_is_the_characters_off_field_role(self):
        result = self.retrieve(character="mavuika", role="support", k=20)
        self.assertEqual(result.build_profiles, ["support"])
        self.assertEqual(self.artifact_profiles(result), {"support"})
        self.assertIn("Damage Support (T1)", next(s.detail for s in result.trace if s.rule_id == "V5_ROLE"))

    def test_reaction_dps_tab_is_damage_support(self):
        result = self.retrieve(character="raiden", role="damage_support", k=20)
        self.assertEqual(self.artifact_profiles(result), {"reaction_dps"})
        self.assertIn("Main stats", _ranked(result))  # non-artifact chunks stay

    def test_on_field_role_keeps_main_dps_tab(self):
        result = self.retrieve(character="raiden", role="on_field_dps", k=20)
        self.assertEqual(self.artifact_profiles(result), {"main_dps"})
        self.assertEqual(self.outcome(result, "F2_ROLE_FILTER"), "fired")

    def test_fallback_without_tier_list_cannot_verify_general_guide(self):
        result = self.retrieve(character="yae", role="on_field_dps")
        self.assertEqual(result.status, "ok")
        self.assertEqual(self.outcome(result, "V5_ROLE"), "not_met")
        self.assertTrue(any("tidak bisa diverifikasi" in note for note in result.notes))

    def test_fallback_without_tier_list_uses_guide_tab(self):
        result = self.retrieve(character="ayato", role="on_field_dps", k=20)
        self.assertEqual(self.outcome(result, "V5_ROLE"), "passed")
        self.assertEqual(self.artifact_profiles(result), {"main_dps"})

    def test_role_without_a_fitting_guide_tab_keeps_all_profiles(self):
        store = FakeStore(roles={**ROLES, "Kamisato Ayato": [CharacterRole("damage_support", "T4")]})
        result = Retriever(store, FakeEmbedder()).retrieve(
            RetrievalQuery(text="q", character="ayato", role="damage_support"), k=20
        )
        self.assertEqual(self.outcome(result, "F2_ROLE_FILTER"), "not_met")
        self.assertEqual(self.artifact_profiles(result), {"main_dps", "source_profile_2"})
        self.assertTrue(any("tidak punya profil artifact untuk Damage Support" in note for note in result.notes))

    def test_unknown_profile_labels_do_not_break_sorting(self):
        result = self.retrieve(character="ayato")
        self.assertEqual(result.available_profiles, ["main_dps", "source_profile_2"])
        self.assertEqual(profile_label("source_profile_2"), "Source Profile 2")

    def test_roles_are_in_the_result(self):
        data = self.retrieve(character="raiden").to_dict()
        self.assertEqual(
            data["character_roles"],
            [{"role": "on_field_dps", "tier": "T2", "tags": []},
             {"role": "damage_support", "tier": "T2", "tags": ["reaction"]}],
        )
        self.assertIsNone(data["role"])


class FilterTests(RetrievalTestCase):
    def test_f1_only_the_characters_chunks(self):
        result = self.retrieve(character="nahida", k=10)
        self.assertEqual({scored.chunk.character for scored in result.chunks}, {"Nahida"})

    def test_f2_without_role_notes_the_profiles(self):
        result = self.retrieve(character="raiden")
        self.assertEqual(self.outcome(result, "F2_ROLE_FILTER"), "skipped")
        self.assertTrue(any("Main DPS, Reaction DPS" in note for note in result.notes))

    def test_f3_team_keeps_only_matching_weapon_table(self):
        result = self.retrieve(character="arlecchino", team="vape", k=10)
        views = [s.chunk.team_view for s in result.chunks if s.chunk.chunk_type == "weapon_ranking"]
        self.assertEqual(views, ["Vape"])
        self.assertEqual(result.team_view, "Vape")

    def test_f3_unknown_team_keeps_all_tables_with_note(self):
        result = self.retrieve(character="raiden", team="hyperbloom", k=20)
        self.assertEqual(self.outcome(result, "F3_TEAM_FILTER"), "not_met")
        views = {s.chunk.team_view for s in result.chunks if s.chunk.chunk_type == "weapon_ranking"}
        self.assertEqual(views, {"Durincole Team", "Lunar Team"})
        self.assertTrue(any("hyperbloom" in note for note in result.notes))


class RankingTests(RetrievalTestCase):
    def test_c1_promotes_set_whose_condition_is_met(self):
        # Without rules Deepwood (0.62) beats Instructor (0.52).
        result = self.retrieve(character="nahida", topic="artifact", conditions={"deepwood_covered"})
        self.assertEqual(_ranked(result)[0], "Instructor (General)")
        self.assertTrue(result.chunks[0].promoted)

    def test_f4_topic_outweighs_promotion(self):
        result = self.retrieve(character="raiden", role="damage_support", team="lunar", topic="weapon")
        self.assertEqual(_ranked(result)[0], "Weapon ranking - Lunar Team")
        promoted = [s.chunk.label for s in result.chunks if s.promoted]
        self.assertEqual(promoted, ["Silken Moon's Serenade (Reaction DPS)"])  # team lunar implies the condition

    def test_f4_mentioned_item_is_boosted(self):
        result = self.retrieve(character="raiden", mentioned_items=["gilded"])
        self.assertEqual(
            set(_ranked(result)[:2]), {"Gilded Dreams (Main DPS)", "Gilded Dreams (Reaction DPS)"}
        )

    def test_c2_reaction_tags_are_alternatives(self):
        result = self.retrieve(character="raiden", team="hyperbloom", k=20)
        gilded = next(s for s in result.chunks if s.chunk.label == "Gilded Dreams (Main DPS)")
        self.assertTrue(gilded.promoted)
        self.assertEqual(gilded.notes, [])  # no "only in Aggravate teams" warning

    def test_c2_notes_and_penalises_unstated_situation(self):
        result = self.retrieve(character="raiden", k=20)
        gilded = next(s for s in result.chunks if s.chunk.label == "Gilded Dreams (Reaction DPS)")
        self.assertIn("satu-satunya Electro", gilded.notes[0])
        self.assertAlmostEqual(gilded.score, gilded.similarity - 0.05)
        fopl = next(s for s in result.chunks if s.chunk.label == "Flower of Paradise Lost (Reaction DPS)")
        self.assertAlmostEqual(fopl.score, fopl.similarity)  # primary sets get a note, not a penalty
        self.assertIn("Hyperbloom dan rekan setim", fopl.notes[0])

    def test_no_other_holder_is_assumed_by_default(self):
        result = self.retrieve(character="raiden", k=20)
        deepwood = next(s for s in result.chunks if s.chunk.label == "Deepwood Memories (Reaction DPS)")
        self.assertEqual(deepwood.notes, [])
        self.assertAlmostEqual(deepwood.score, deepwood.similarity)

    def test_c4_demotes_set_that_contradicts_condition(self):
        result = self.retrieve(
            character="raiden", team="hyperbloom", topic="artifact", conditions={"deepwood_covered"}, k=20
        )
        ranked = _ranked(result)
        self.assertEqual(ranked[0], "Flower of Paradise Lost (Reaction DPS)")
        deepwood = next(s for s in result.chunks if s.chunk.label == "Deepwood Memories (Reaction DPS)")
        self.assertFalse(deepwood.promoted)
        self.assertTrue(deepwood.notes[0].startswith("Kurang cocok"))
        self.assertGreater(ranked.index("Deepwood Memories (Reaction DPS)"), ranked.index("Emblem of Severed Fate (Main DPS)"))

    def test_c3_marks_budget_weapons(self):
        result = self.retrieve(character="raiden", topic="weapon", conditions={"f2p"})
        tables = {s.chunk.team_view: s for s in result.chunks if s.chunk.chunk_type == "weapon_ranking"}
        self.assertEqual(tables["Durincole Team"].notes, ["Opsi ramah F2P di Weapon ranking - Durincole Team: Favonius Lance (R5)."])
        self.assertNotIn("Engulfing Lightning", tables["Lunar Team"].notes[0])

    def test_caveat_tags_become_notes(self):
        result = self.retrieve(character="raiden", k=20)
        placeholder = next(s for s in result.chunks if s.chunk.classification == "placeholder")
        self.assertIn("placeholder", placeholder.notes[0])


class RetrieverTests(RetrievalTestCase):
    def test_top_k_and_trace_order(self):
        result = self.retriever.retrieve(RetrievalQuery(text="q", character="raiden"), k=3)
        self.assertEqual(len(result.chunks), 3)
        self.assertEqual(
            [step.rule_id for step in result.trace],
            [
                "V1_SCOPE", "V2_CLARIFICATION", "V3_CHARACTER", "V4_DATA_AVAILABLE", "V5_ROLE",
                "F2_ROLE_FILTER", "F3_TEAM_FILTER", "PGVECTOR", "F4_TOPIC_PRIORITY",
                "C1_CONDITION_MET", "C2_CONDITION_UNMET", "C3_BUDGET", "C4_CONDITION_CONFLICT", "TOP_K",
            ],
        )
        self.assertEqual(self.embedder.calls, ["q"])

    def test_without_rules_is_plain_vector_search(self):
        result = self.retriever.retrieve(RetrievalQuery(text="q", character="nahida"), use_rules=False)
        self.assertFalse(result.used_rules)
        self.assertEqual(len(result.chunks), 6)
        self.assertIn("Raiden Shogun", {s.chunk.character for s in result.chunks})

    def test_result_serialises_with_allowed_items(self):
        result = self.retrieve(character="nahida", k=10)
        data = result.to_dict()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["allowed_items"], ["Deepwood Memories", "Instructor"])
        self.assertEqual(data["trace"][0]["rule_id"], "V1_SCOPE")


class NameResolverTests(unittest.TestCase):
    def setUp(self):
        self.resolver = NameResolver(CHARACTERS, {"raiden": "Raiden Shogun", "kazuha": "Kaedehara Kazuha"})

    def test_match_methods(self):
        self.assertEqual(self.resolver.resolve("RAIDEN shogun").method, "exact")
        self.assertEqual(self.resolver.resolve("raiden").method, "alias")
        self.assertEqual(self.resolver.resolve("miko").name, "Yae Miko")
        self.assertEqual(self.resolver.resolve("nahidda").method, "fuzzy")
        self.assertIsNone(self.resolver.resolve("naruto"))

    def test_shared_words_and_missing_alias_targets_are_ignored(self):
        self.assertIsNone(self.resolver.resolve("kamisato"))  # Ayaka or Ayato
        self.assertIsNone(self.resolver.resolve("kazuha"))  # alias target not in catalog

    def test_find_all_prefers_longest_phrase(self):
        matches = self.resolver.find_all("raiden shogun atau hu tao?")
        self.assertEqual([m.name for m in matches], ["Raiden Shogun", "Hu Tao"])
        self.assertEqual(matches[0].method, "exact")


if __name__ == "__main__":
    unittest.main()
