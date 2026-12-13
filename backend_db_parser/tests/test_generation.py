"""Augmentation, strict grounding check and answer generation (no Groq, no database)."""

import unittest

from kb.generation import (
    AnswerGenerator,
    RAGPipeline,
    build_context,
    build_messages,
    check_grounding,
    fallback_answer,
    plain_text,
    sources_for,
)
from kb.groq import GroqError
from kb.query_parser import parse_query_offline
from kb.retrieval import CharacterRole, Chunk, RetrievalQuery, RetrievalResult, Retriever, ScoredChunk
from test_retrieval import FakeEmbedder, FakeStore

URL = "https://www.prydwen.gg/genshin-impact/characters/raiden-shogun"
ITEM_NAMES = [
    "Engulfing Lightning", "Staff of Homa", "Deathmatch", "Favonius Lance", '"The Catch"',
    "Flower of Paradise Lost", "Deepwood Memories", "Gilded Dreams", "Emblem of Severed Fate",
    "Staff of the Scarlet Sands", "Scarlet Sands", "Rust", "Mistsplitter Reforged",
]
CHARACTER_NAMES = ["Raiden Shogun", "Nahida", "Kaedehara Kazuha", "Mona", "Furina"]


def _chunk(chunk_id, chunk_type, title, content, *, items=(), tags=(), profile=None, team=None, rank=None):
    metadata = {"source_url": URL, "items": [dict(item) for item in items], "condition_tags": list(tags)}
    if chunk_type == "artifact_recommendation":
        metadata.update({"role_label": "Reaction DPS", "classification": "primary", "rank": rank})
    header = f"Character: Raiden Shogun | Section: {title}"
    return Chunk(chunk_id, "Raiden Shogun", chunk_id, chunk_type, title, profile, team, f"{header}\n{content}", metadata)


def raiden_result(**query_fields):
    weapons = _chunk(
        1, "weapon_ranking", "Weapon ranking - Lunar Team",
        "1. Engulfing Lightning (R1)\n2. Staff of Homa (R1)\n3. Deathmatch (R1)\n4. Favonius Lance (R5)",
        team="Lunar Team",
        items=[{"name": "Engulfing Lightning", "rank": 1}, {"name": "Staff of Homa", "rank": 2},
               {"name": "Deathmatch", "rank": 3}, {"name": "Favonius Lance", "rank": 4}],
    )
    fopl = _chunk(
        2, "artifact_recommendation", "Artifact - Reaction DPS - Flower of Paradise Lost",
        "Flower of Paradise Lost - primary option #1 of 5 for Reaction DPS.\n"
        "Best for Hyperbloom, provided that allies cover Deepwood Memories. Kaedehara Kazuha groups enemies.",
        items=[{"name": "Flower of Paradise Lost"}], tags=["hyperbloom", "deepwood_covered"],
        profile="reaction_dps", rank=1,
    )
    query = RetrievalQuery(text="raiden reaction dps lunar senjata apa", character="raiden",
                           role="damage_support", team="lunar", topic="weapon", **query_fields)
    result = RetrievalResult(
        status="ok", query=query, character="Raiden Shogun", role="damage_support",
        character_roles=[CharacterRole("on_field_dps", "T2"), CharacterRole("damage_support", "T2", ("reaction",))],
        build_profiles=["reaction_dps"], team_view="Lunar Team",
        notes=["Ranking weapon dibedakan per tim."],
    )
    result.chunks = [
        ScoredChunk(weapons, 0.7, 0.95),
        ScoredChunk(fopl, 0.6, 0.6, notes=["Flower of Paradise Lost (Reaction DPS): hanya jika tim Hyperbloom."]),
    ]
    return result


class FakeClient:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.calls = reply, error, []

    def chat(self, messages, **kwargs):
        self.calls.append(messages)
        if self.error:
            raise self.error
        return self.reply


def generator(client, **kwargs):
    return AnswerGenerator(client, item_names=ITEM_NAMES, character_names=CHARACTER_NAMES, **kwargs)


class AugmentationTests(unittest.TestCase):
    def test_context_has_question_info_notes_and_numbered_chunks(self):
        context = build_context(raiden_result())
        for expected in (
            "PERTANYAAN:\nraiden reaction dps lunar senjata apa",
            "- Karakter: Raiden Shogun",
            "- Role yang ditanyakan: Damage Support",
            "- Role di tier list Prydwen: On-Field DPS (T2), Damage Support (T2, reaction)",
            "- Profil artefak di konteks: Reaction DPS",
            "- Tim: Lunar Team (tabel senjata khusus tim ini)",
            "- Kondisi pengguna: tim Lunar",
            "- Topik: senjata",
            "CATATAN UMUM:\n- Ranking weapon dibedakan per tim.",
            "[1] Weapon ranking - Lunar Team\n1. Engulfing Lightning (R1)",
            "[2] Artifact - Reaction DPS - Flower of Paradise Lost",
            "Catatan: Flower of Paradise Lost (Reaction DPS): hanya jika tim Hyperbloom.",
        ):
            self.assertIn(expected, context)
        self.assertNotIn("Character: Raiden Shogun |", context)  # header lines are dropped

    def test_messages_and_intent_hint(self):
        messages = build_messages(raiden_result(intent="check_item_eligibility", mentioned_items=["Gilded Dreams"]))
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        self.assertIn("HANYA dari KONTEKS", messages[0]["content"])
        self.assertIn("apakah item tertentu cocok", messages[1]["content"])
        self.assertIn("- Item yang disebut pengguna: Gilded Dreams", messages[1]["content"])

    def test_sources_follow_chunk_order(self):
        sources = sources_for(raiden_result())
        self.assertEqual(
            [s.to_dict() for s in sources],
            [{"title": "Raiden Shogun - Weapon ranking - Lunar Team", "source": "Prydwen", "url": URL},
             {"title": "Raiden Shogun - Artifact - Reaction DPS - Flower of Paradise Lost", "source": "Prydwen", "url": URL}],
        )


class GroundingTests(unittest.TestCase):
    def check(self, answer, **kwargs):
        return check_grounding(answer, raiden_result(), ITEM_NAMES, CHARACTER_NAMES, **kwargs)

    def test_grounded_answer_passes(self):
        report = self.check("Raiden Shogun: Engulfing Lightning (R1), lalu Staff of Homa dan Deathmatch.")
        self.assertTrue(report.passed)
        self.assertEqual(report.warnings, [])
        self.assertEqual(report.rank_violations, [])
        self.assertEqual(report.missing_conditions, [])

    def test_item_outside_context_fails(self):
        report = self.check("Pakai Engulfing Lightning atau Mistsplitter Reforged.")
        self.assertFalse(report.passed)
        self.assertEqual(report.unknown_items, ["Mistsplitter Reforged"])

    def test_item_written_in_chunk_text_is_grounded(self):
        # Deepwood Memories is only in the FoPL chunk's text, not in its metadata.
        self.assertTrue(self.check("FoPL butuh rekan yang memakai Deepwood Memories.").passed)

    def test_single_words_match_case(self):
        self.assertTrue(self.check("Senjata ini tidak akan rust.").passed)
        self.assertEqual(self.check("Rust juga bisa.").unknown_items, ["Rust"])

    def test_longer_names_are_matched_first(self):
        # "Scarlet Sands" is inside "Staff of the Scarlet Sands"; only the longer name counts.
        report = self.check("Staff of the Scarlet Sands juga bagus.")
        self.assertEqual(report.unknown_items, ["Staff of the Scarlet Sands"])

    def test_characters(self):
        self.assertTrue(self.check("Kaedehara Kazuha membantu Raiden Shogun.").passed)  # in context
        report = self.check("Cocok dengan Nahida dan Mona.")
        self.assertEqual(report.unknown_characters, ["Mona", "Nahida"])

    def test_urls_must_be_sources(self):
        self.assertTrue(self.check(f"Lihat {URL}.").passed)
        self.assertEqual(self.check("Lihat https://example.com/raiden").unknown_urls, ["https://example.com/raiden"])

    def test_strict_rank_and_condition_violations_fail_by_default(self):
        report = self.check("Favonius Lance dulu, lalu Engulfing Lightning. Flower of Paradise Lost juga oke.")
        self.assertFalse(report.passed)
        self.assertEqual(len(report.rank_violations), 1)
        self.assertEqual(len(report.missing_conditions), 1)
        self.assertIn("Favonius Lance (#4) disebut sebelum Engulfing Lightning (#1)", report.rank_violations[0])
        self.assertIn("Syarat untuk Flower of Paradise Lost (Reaction DPS)", report.missing_conditions[0])

    def test_non_strict_rank_and_condition_only_warn(self):
        report = self.check(
            "Favonius Lance dulu, lalu Engulfing Lightning. Flower of Paradise Lost juga oke.",
            strict_rank=False,
            strict_conditions=False,
        )
        self.assertTrue(report.passed)
        self.assertEqual(len(report.warnings), 2)

    def test_artifact_rank_violation_is_detected(self):
        res = raiden_result()
        gilded = _chunk(
            3, "artifact_recommendation", "Artifact - Reaction DPS - Gilded Dreams",
            "Gilded Dreams - alternative option #2 of 5 for Reaction DPS.",
            items=[{"name": "Gilded Dreams"}], profile="reaction_dps", rank=2,
        )
        res.chunks.append(ScoredChunk(gilded, 0.55, 0.55))
        report = check_grounding(
            "Gilded Dreams dulu, baru Flower of Paradise Lost untuk tim Hyperbloom.",
            res, ITEM_NAMES, CHARACTER_NAMES,
        )
        self.assertFalse(report.passed)
        self.assertEqual(len(report.rank_violations), 1)
        self.assertIn("Gilded Dreams (#2) disebut sebelum Flower of Paradise Lost (#1)", report.rank_violations[0])

    def test_plain_text_removes_markdown(self):
        self.assertEqual(
            plain_text("## Senjata\n* **Engulfing Lightning** (R1)  \n* __Staff of Homa__"),
            "Senjata\n- Engulfing Lightning (R1)\n- Staff of Homa",
        )


class GeneratorTests(unittest.TestCase):
    def test_gate_message_is_the_answer(self):
        client = FakeClient("unused")
        result = RetrievalResult(status="constraint_not_met", query=RetrievalQuery(text="nahida main dps"),
                                 message="Di tier list Prydwen, Nahida hanya Pure Support / Sustain.")
        answer = generator(client).generate(result)
        self.assertEqual((answer.mode, answer.answer, answer.sources), ("rule", result.message, []))
        self.assertEqual(client.calls, [])

    def test_grounded_llm_answer(self):
        client = FakeClient("**Engulfing Lightning** (R1) adalah pilihan terbaik.")
        answer = generator(client).generate(raiden_result())
        self.assertEqual(answer.mode, "llm")
        self.assertEqual(answer.answer, "Engulfing Lightning (R1) adalah pilihan terbaik.")
        self.assertTrue(answer.grounding.passed)
        self.assertEqual(len(answer.sources), 2)
        self.assertEqual(len(client.calls), 1)

    def test_ungrounded_answer_falls_back_to_chunks(self):
        answer = generator(FakeClient("Pakai Mistsplitter Reforged.")).generate(raiden_result())
        self.assertEqual(answer.mode, "fallback")
        self.assertIn("Mistsplitter Reforged", answer.fallback_reason)
        self.assertNotIn("Mistsplitter", answer.answer)
        self.assertIn("1. Engulfing Lightning (R1)", answer.answer)
        self.assertIn("Catatan: Flower of Paradise Lost (Reaction DPS): hanya jika tim Hyperbloom.", answer.answer)

    def test_rank_violation_triggers_fallback(self):
        answer = generator(FakeClient("Favonius Lance lebih bagus dari Engulfing Lightning.")).generate(raiden_result())
        self.assertEqual(answer.mode, "fallback")
        self.assertIn("urutan ranking Prydwen tidak terjaga", answer.fallback_reason)

    def test_groq_failure_falls_back(self):
        answer = generator(FakeClient(error=GroqError("Groq error 503"))).generate(raiden_result())
        self.assertEqual((answer.mode, answer.fallback_reason), ("fallback", "Groq error 503"))
        self.assertIsNone(answer.grounding)

    def test_fallback_answer_orders_artifacts_by_prydwen_rank(self):
        res = raiden_result()
        gilded = _chunk(
            3, "artifact_recommendation", "Artifact - Reaction DPS - Gilded Dreams",
            "Gilded Dreams - alternative option #2 of 5 for Reaction DPS.\nGood generalist EM set.",
            items=[{"name": "Gilded Dreams"}], profile="reaction_dps", rank=2,
        )
        # Put rank #2 before rank #1 in retrieval order to verify fallback re-sorts by Prydwen rank.
        res.chunks = [res.chunks[0], ScoredChunk(gilded, 0.8, 0.8), res.chunks[1]]
        text = fallback_answer(res)
        self.assertTrue(text.startswith("Ringkasan guide Prydwen untuk Raiden Shogun sebagai Damage Support"))
        self.assertLess(text.index("Flower of Paradise Lost"), text.index("Gilded Dreams"))
        self.assertNotIn("primary option #1 of 5", text)


class PipelineTests(unittest.TestCase):
    def test_question_to_answer(self):
        retriever = Retriever(FakeStore(), FakeEmbedder())
        client = FakeClient("Deepwood Memories untuk Nahida.")

        def parse(text):
            return parse_query_offline(text, retriever.resolver, retriever.item_resolver)

        pipeline = RAGPipeline(parse, retriever, AnswerGenerator(client, item_names=ITEM_NAMES))
        answer = pipeline.ask("nahida artifact apa")
        self.assertEqual((answer.status, answer.mode), ("ok", "llm"))
        self.assertEqual(set(answer.timings_ms), {"parse", "retrieval", "generation", "total"})
        data = answer.to_dict()
        self.assertEqual(data["retrieval"]["character"], "Nahida")
        self.assertEqual(data["answer"], "Deepwood Memories untuk Nahida.")

        rejected = pipeline.ask("nahida main dps")
        self.assertEqual((rejected.status, rejected.mode), ("constraint_not_met", "rule"))
        self.assertEqual(len(client.calls), 1)


if __name__ == "__main__":
    unittest.main()
