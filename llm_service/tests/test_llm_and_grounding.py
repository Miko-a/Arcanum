"""Deterministic unit tests for Anggota 1: LLM RAG Service, Grounding Validator & Fallback."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from src.groq_client import GroqAPIError, GroqLLMClient, clean_json_text
from src.grounding import build_deterministic_fallback, validate_grounding
from src.parser_retriever import OnDemandParserRetriever, parser_output_to_chunks
from src.rag_service import ArcanumRAGService
from src.retriever_fixture import FixtureRetriever
from src.schemas import RetrievedChunk, StructuredRetrievalQuery


class FakeLLMClient(GroqLLMClient):
    """Deterministic fake LLM for testing without calling Groq API."""

    def __init__(
        self,
        parsed_query: StructuredRetrievalQuery | None = None,
        answer_text: str | None = None,
        fail_interpret: bool = False,
        fail_generate: bool = False,
    ) -> None:
        super().__init__(api_key="fake-key")
        self._parsed_query = parsed_query
        self._answer_text = answer_text
        self._fail_interpret = fail_interpret
        self._fail_generate = fail_generate

    def interpret_query(self, user_text: str) -> StructuredRetrievalQuery:
        if self._fail_interpret:
            raise GroqAPIError("Simulated Groq API timeout")
        assert self._parsed_query is not None
        return self._parsed_query

    def generate_answer(
        self,
        user_text: str,
        query: StructuredRetrievalQuery,
        chunks: list[RetrievedChunk],
    ) -> str:
        if self._fail_generate:
            raise GroqAPIError("Simulated Groq 503 error")
        assert self._answer_text is not None
        return self._answer_text


class TestArcanumLLMAndGrounding(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        fixture_path = Path(__file__).resolve().parents[1] / "fixtures" / "retrieved_chunks.json"
        cls.retriever = FixtureRetriever(fixture_path)

    def test_01_clean_json_strips_think_and_fences(self) -> None:
        raw = '<think>reasoning...</think>\n```json\n{"character": "Raiden Shogun", "category": "weapon"}\n```'
        data = json.loads(clean_json_text(raw))
        self.assertEqual(data["character"], "Raiden Shogun")

    def test_02_metadata_first_retrieval_f2p_filter(self) -> None:
        q = StructuredRetrievalQuery(
            character="Raiden Shogun",
            build_profile="Main DPS",
            category="weapon",
            budget="F2P",
            semantic_query="recommended free-to-play weapon",
        )
        chunks = self.retriever.retrieve(q, top_k=3)
        self.assertGreaterEqual(len(chunks), 1)
        self.assertEqual(chunks[0].chunk_id, 102)
        names = [r.canonical_name for r in chunks[0].metadata.recommendations]
        self.assertIn("The Catch", names)
        self.assertIn("Favonius Lance", names)

    def test_03_grounding_passes_on_valid_grounded_answer(self) -> None:
        q = StructuredRetrievalQuery(
            character="Raiden Shogun", build_profile="Main DPS", category="weapon"
        )
        chunks = self.retriever.retrieve(q, top_k=2)
        valid_answer = (
            "Untuk Raiden Shogun Main DPS, urutan senjata sesuai Prydwen:\n"
            "1. Engulfing Lightning (Rank 1)\n"
            "2. Staff of Homa (Rank 2)\n"
            "3. The Catch (Rank 3, kondisi F2P via fishing)\n"
            "Sumber: https://www.prydwen.gg/genshin-impact/characters/raiden-shogun"
        )
        report = validate_grounding(valid_answer, q, chunks)
        self.assertTrue(report.passed, report.issues)
        self.assertEqual(report.hallucinated_items, [])
        self.assertTrue(report.citation_valid)
        self.assertTrue(report.ranking_preserved)
        self.assertTrue(report.conditions_preserved)
        self.assertFalse(report.cross_character_leak)

    def test_04_grounding_catches_hallucinated_item(self) -> None:
        q = StructuredRetrievalQuery(
            character="Raiden Shogun", build_profile="Main DPS", category="weapon", budget="F2P"
        )
        chunks = self.retriever.retrieve(q, top_k=1)  # Only chunk 102 (The Catch, Favonius Lance)
        bad_answer = (
            "Gunakan Dragon's Bane atau The Catch (kondisi F2P via fishing). "
            "Sumber: https://www.prydwen.gg/genshin-impact/characters/raiden-shogun"
        )
        report = validate_grounding(bad_answer, q, chunks)
        self.assertFalse(report.passed)
        self.assertIn("Dragon's Bane", report.hallucinated_items)

    def test_05_grounding_catches_inverted_prydwen_ranking(self) -> None:
        q = StructuredRetrievalQuery(
            character="Raiden Shogun", build_profile="Main DPS", category="weapon"
        )
        chunks = self.retriever.retrieve(q, top_k=2)
        # Chunk 102 (The Catch rank 3) has higher similarity (0.96) than Chunk 101 (Engulfing rank 1, sim 0.84)
        inverted_answer = (
            "Rekomendasi terbaik adalah The Catch (kondisi F2P), diikuti Engulfing Lightning. "
            "Sumber: https://www.prydwen.gg/genshin-impact/characters/raiden-shogun"
        )
        report = validate_grounding(inverted_answer, q, chunks)
        self.assertFalse(report.passed)
        self.assertFalse(report.ranking_preserved)

    def test_06_grounding_catches_missing_citation_and_cross_character_leak(self) -> None:
        q = StructuredRetrievalQuery(
            character="Furina", build_profile="Support", category="artifact"
        )
        chunks = self.retriever.retrieve(q, top_k=1)
        bad_answer = "Furina dan Raiden Shogun cocok memakai Golden Troupe apabila butuh damage off-field."
        report = validate_grounding(bad_answer, q, chunks)
        self.assertFalse(report.passed)
        self.assertFalse(report.citation_valid)
        self.assertTrue(report.cross_character_leak)

    def test_07_rag_service_uses_deterministic_fallback_when_ungrounded(self) -> None:
        q = StructuredRetrievalQuery(
            character="Raiden Shogun", build_profile="Main DPS", category="weapon"
        )
        fake_llm = FakeLLMClient(
            parsed_query=q,
            answer_text="Pakai Skyward Spine saja untuk Raiden.",  # Hallucinated & no citation
        )
        service = ArcanumRAGService(fake_llm, self.retriever, top_k=2)
        resp = service.ask("Raiden DPS pakai senjata apa?")
        self.assertEqual(resp.status, "ungrounded")
        self.assertTrue(resp.used_fallback)
        # Fallback must preserve Prydwen rank order: Engulfing Lightning (rank 1) before The Catch (rank 3)
        self.assertLess(resp.answer.find("Engulfing Lightning"), resp.answer.find("The Catch"))
        self.assertIn("https://www.prydwen.gg/genshin-impact/characters/raiden-shogun", resp.answer)

    def test_08_rag_service_abstains_on_unknown_character(self) -> None:
        q = StructuredRetrievalQuery(character="Kaeya", category="weapon")
        fake_llm = FakeLLMClient(parsed_query=q, answer_text="should not be called")
        service = ArcanumRAGService(fake_llm, self.retriever)
        resp = service.ask("Weapon untuk Kaeya apa?")
        self.assertEqual(resp.status, "insufficient_context")
        self.assertEqual(resp.retrieved_chunks, [])

    def test_09_rag_service_rejects_out_of_scope_query(self) -> None:
        q = StructuredRetrievalQuery(intent="out_of_scope")
        fake_llm = FakeLLMClient(parsed_query=q)
        service = ArcanumRAGService(fake_llm, self.retriever)
        resp = service.ask("Hitung damage rotasi tim Raiden National C2")
        self.assertEqual(resp.status, "invalid_query")

    def test_10_rag_service_handles_groq_api_failure_gracefully(self) -> None:
        # Failure on Stage 1
        service_1 = ArcanumRAGService(FakeLLMClient(fail_interpret=True), self.retriever)
        resp_1 = service_1.ask("Senjata Raiden?")
        self.assertEqual(resp_1.status, "generation_failed")

        # Failure on Stage 2 -> deterministic fallback
        q = StructuredRetrievalQuery(character="Furina", build_profile="Support", category="artifact")
        service_2 = ArcanumRAGService(FakeLLMClient(parsed_query=q, fail_generate=True), self.retriever)
        resp_2 = service_2.ask("Artifact Furina Support?")
        self.assertEqual(resp_2.status, "generation_failed")
        self.assertTrue(resp_2.used_fallback)
        self.assertIn("Golden Troupe", resp_2.answer)

    def test_11_deterministic_fallback_passes_grounding(self) -> None:
        q = StructuredRetrievalQuery(
            character="Raiden Shogun", build_profile="Main DPS", category="weapon"
        )
        chunks = self.retriever.retrieve(q, top_k=2)
        fb = build_deterministic_fallback(q, chunks)
        report = validate_grounding(fb, q, chunks)
        self.assertTrue(report.passed, report.issues)

    def test_12_parser_output_to_chunks_converts_prydwen_json(self) -> None:
        sample_parsed = {
            "character": "Nahida",
            "source": {"url": "https://www.prydwen.gg/genshin-impact/characters/nahida"},
            "build": {
                "artifact_profiles": {
                    "general": {
                        "items": [
                            {
                                "name": "Deepwood Memories",
                                "source_classification": "primary",
                                "reason": "Best Dendro RES shred set.",
                                "conditions": [],
                            }
                        ]
                    }
                },
                "weapon_recommendations": {
                    "groups": [
                        {
                            "team_view": None,
                            "rows": [
                                {"weapon": "A Thousand Floating Dreams", "refinement": 1, "notes": "Signature."},
                                {"weapon": "Magic Guide", "refinement": 5, "notes": "Strong F2P EM option."},
                            ],
                        }
                    ]
                },
            },
        }
        chunks = parser_output_to_chunks(sample_parsed)
        self.assertEqual(len(chunks), 3)  # artifact + weapon(any) + weapon(F2P)
        f2p_chunk = next(c for c in chunks if c.build_context_value == "F2P")
        self.assertEqual(f2p_chunk.metadata.recommendations[0].canonical_name, "Magic Guide")

    def test_13_on_demand_parser_missing_character_abstains_without_calling_stage2(self) -> None:
        class MissingParserRetriever(OnDemandParserRetriever):
            def _acquire_from_parser(self, character: str) -> list[RetrievedChunk]:
                return []

        retriever = MissingParserRetriever(fixture_path=None, verbose=False)
        q = StructuredRetrievalQuery(character="Kaeya", category="weapon")
        # If Stage 2 were called, FakeLLMClient would raise AssertionError because answer_text is None
        service = ArcanumRAGService(FakeLLMClient(parsed_query=q, answer_text=None), retriever)
        resp = service.ask("Weapon untuk Kaeya apa?")
        self.assertEqual(resp.status, "insufficient_context")
        self.assertEqual(resp.retrieved_chunks, [])


if __name__ == "__main__":
    unittest.main()
