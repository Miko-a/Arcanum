import hashlib
import json
import unittest
from collections import Counter

from kb.chunking import build_chunks, extract_condition_tags, persist_chunks
from kb.paths import PRYDWEN_FIXTURES_DIR as FIXTURES
from prydwen.parser import extract_build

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


class ChunkBuildingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        catalog = json.loads((FIXTURES / "item_catalog.json").read_text(encoding="utf-8"))
        cls.outputs = {}
        for slug, character in CHARACTERS.items():
            html = (FIXTURES / f"{slug}.html").read_text(encoding="utf-8")
            cls.outputs[slug] = extract_build(
                html,
                character,
                f"https://www.prydwen.gg/genshin-impact/characters/{slug.replace('_', '-')}",
                catalog,
                False,
            )
        cls.chunks = {slug: build_chunks(data) for slug, data in cls.outputs.items()}

    def test_raiden_chunk_types(self):
        types = Counter(chunk["chunk_type"] for chunk in self.chunks["raiden_shogun"])
        self.assertEqual(
            types,
            {"weapon_overview": 1, "weapon_ranking": 2, "artifact_recommendation": 9, "main_stats": 1},
        )

    def test_totals_match_parser_rows(self):
        all_chunks = [chunk for chunks in self.chunks.values() for chunk in chunks]
        types = Counter(chunk["chunk_type"] for chunk in all_chunks)
        self.assertEqual(types["artifact_recommendation"], 37)
        self.assertEqual(types["weapon_ranking"], 13)
        weapon_items = sum(
            len(chunk["metadata"]["items"]) for chunk in all_chunks if chunk["chunk_type"] == "weapon_ranking"
        )
        self.assertEqual(weapon_items, 128)

    def test_chunk_shape_is_consistent(self):
        for slug, chunks in self.chunks.items():
            character = CHARACTERS[slug]
            self.assertEqual([c["chunk_index"] for c in chunks], list(range(len(chunks))), slug)
            for chunk in chunks:
                self.assertTrue(chunk["content"].startswith(f"Character: {character} | Section: "), chunk["content"])
                self.assertEqual(
                    chunk["content_sha256"], hashlib.sha256(chunk["content"].encode("utf-8")).hexdigest()
                )
                self.assertEqual(chunk["metadata"]["character"], character)
                self.assertTrue(chunk["metadata"]["source_url"])

    def test_gilded_dreams_condition_tags_differ_per_profile(self):
        artifacts = {
            (c["build_profile"], c["metadata"]["items"][0]["name"]): c
            for c in self.chunks["raiden_shogun"]
            if c["chunk_type"] == "artifact_recommendation"
        }
        reaction = artifacts[("reaction_dps", "Gilded Dreams")]
        main = artifacts[("main_dps", "Gilded Dreams")]
        self.assertIn("sole_electro", reaction["metadata"]["condition_tags"])
        self.assertNotIn("sole_electro", main["metadata"]["condition_tags"])
        self.assertEqual(set(main["metadata"]["condition_tags"]), {"aggravate", "hyperbloom"})
        self.assertIn("sole Electro", reaction["content"])
        self.assertIn("Role: Reaction DPS", reaction["content"])

    def test_the_above_reference_is_resolved(self):
        silken = next(
            c for c in self.chunks["raiden_shogun"]
            if c["chunk_type"] == "artifact_recommendation"
            and c["metadata"]["items"][0]["name"] == "Silken Moon's Serenade"
        )
        self.assertIn('"The above" refers to Deepwood Memories.', silken["content"])
        self.assertEqual(silken["metadata"]["condition_tags"], ["lunar"])

    def test_plural_above_sets_lists_every_previous_set(self):
        artifacts = [c for c in self.chunks["arlecchino"] if c["chunk_type"] == "artifact_recommendation"]
        previous = [c["metadata"]["items"][0]["name"] for c in artifacts[:-1]]
        self.assertIn(f'"The above" refers to {", ".join(previous)}.', artifacts[-1]["content"])
        self.assertIn("Role: General", artifacts[-1]["content"])

    def test_arlecchino_team_views_are_separate_chunks(self):
        rankings = {
            c["build_context_value"]: c
            for c in self.chunks["arlecchino"]
            if c["chunk_type"] == "weapon_ranking"
        }
        self.assertEqual(set(rankings), {"Vape", "Overload"})
        self.assertEqual(rankings["Vape"]["build_context_type"], "team_view")
        self.assertEqual(rankings["Vape"]["metadata"]["items"][0]["name"], "Staff of the Scarlet Sands")
        self.assertEqual(rankings["Overload"]["metadata"]["items"][0]["name"], "Crimson Moon's Semblance")

    def test_budget_flags_and_rarity(self):
        chunks = build_chunks(
            self.outputs["raiden_shogun"],
            weapon_rarities={'"The Catch"': 4, "Engulfing Lightning": 5},
        )
        durincole = next(c for c in chunks if c["build_context_value"] == "Durincole Team")
        items = {item["name"]: item for item in durincole["metadata"]["items"]}
        self.assertTrue(items['"The Catch"']["is_budget_friendly"])
        self.assertEqual(items['"The Catch"']["rarity"], 4)
        self.assertFalse(items["Engulfing Lightning"]["is_budget_friendly"])
        self.assertEqual(items["Engulfing Lightning"]["rarity"], 5)
        self.assertFalse(items["Deathmatch"]["is_budget_friendly"])
        self.assertIsNone(items["Deathmatch"]["rarity"])

    def test_qualitative_weapon_notes_are_kept(self):
        ranking = next(c for c in self.chunks["furina"] if c["chunk_type"] == "weapon_ranking")
        self.assertIsNone(ranking["build_context_value"])
        self.assertIn("Favonius Sword (R5)", ranking["content"])
        self.assertIn("Energy Recharge", ranking["content"])

    def test_build_is_deterministic(self):
        self.assertEqual(build_chunks(self.outputs["mavuika"]), self.chunks["mavuika"])

    def test_missing_character_is_rejected(self):
        with self.assertRaises(ValueError):
            build_chunks({"build": {}})

    def test_condition_tag_mapping(self):
        self.assertEqual(extract_condition_tags([], "Only on Lunar teams.", "alternative"), ["lunar"])
        self.assertEqual(
            extract_condition_tags([], "A great set if Raiden is the sole Electro party member.", "alternative"),
            ["sole_electro"],
        )
        self.assertEqual(extract_condition_tags([], "", "placeholder"), ["suboptimal_placeholder"])

    def test_teammate_holder_and_no_other_holder_are_opposite_tags(self):
        covered = "In niche cases Nahida may run Instructor if another teammate is running Deepwood Memories."
        self.assertEqual(extract_condition_tags([], covered, "alternative"), ["deepwood_covered"])
        alone = "Raiden's best option if no better holders are available."
        self.assertEqual(extract_condition_tags([], alone, "alternative"), ["no_other_holder"])


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


class _FakeConnection:
    """Records statements; returns the preset rows for the first SELECT."""

    def __init__(self, existing_rows):
        self.existing_rows = existing_rows
        self.statements = []
        self.inserted = []

    def execute(self, query, params=()):
        self.statements.append(" ".join(query.split()))
        return _Result(self.existing_rows if query.lstrip().startswith("SELECT") else [])

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def executemany(self, query, rows):
        self.inserted.extend(rows)


class PersistChunksTests(unittest.TestCase):
    def setUp(self):
        self.chunks = build_chunks(
            {
                "character": "Furina",
                "source": {"url": "https://example.test/furina"},
                "build": {"weapon_overview": "Favonius Sword is a strong Energy option."},
            }
        )

    def test_writes_when_run_has_no_chunks(self):
        conn = _FakeConnection([])
        result = persist_chunks(conn, parser_run_id=7, character_id=3, chunks=self.chunks)
        self.assertFalse(result["unchanged"])
        self.assertTrue(any(s.startswith("DELETE FROM document_chunks") for s in conn.statements))
        self.assertEqual(len(conn.inserted), 1)
        self.assertEqual(conn.inserted[0][:4], (7, 3, 0, "weapon_overview"))

    def test_skips_identical_chunks(self):
        existing = [
            {"chunk_index": c["chunk_index"], "content_sha256": c["content_sha256"], "metadata": c["metadata"]}
            for c in self.chunks
        ]
        conn = _FakeConnection(existing)
        result = persist_chunks(conn, parser_run_id=7, character_id=3, chunks=self.chunks)
        self.assertTrue(result["unchanged"])
        self.assertFalse(any(s.startswith("DELETE") for s in conn.statements))
        self.assertEqual(conn.inserted, [])


if __name__ == "__main__":
    unittest.main()
