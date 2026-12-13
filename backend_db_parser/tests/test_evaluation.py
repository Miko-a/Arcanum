"""Evaluation metrics (no database, no Groq)."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from kb.evaluation import (
    EvalQuestion,
    check_labels,
    evaluate_answers,
    evaluate_llm_only_baseline,
    evaluate_retrieval,
    load_questions,
    score_answer,
    score_retrieval,
)
from kb.generation import Answer, GroundingReport
from kb.retrieval import Chunk, RetrievalQuery, RetrievalResult, ScoredChunk

RAIDEN = "Raiden Shogun"


def chunk(character, title, items=()):
    return Chunk(
        hash((character, title)) % 10_000,
        character,
        0,
        "weapon_ranking",
        title,
        None,
        None,
        title,
        {"items": list(items)},
    )


def result(status="ok", chunks=()):
    res = RetrievalResult(status=status, query=RetrievalQuery(text="q"), character=RAIDEN if status == "ok" else None)
    res.chunks = [ScoredChunk(chunk(character, title), 0.5, 0.5) for character, title in chunks]
    return res


QUESTION = EvalQuestion(
    id="q1", category="team", question="raiden lunar", expected_status="ok", character=RAIDEN,
    relevant=("Weapon ranking - Lunar Team", "Weapon overview"),
    excluded=("Weapon ranking - Durincole Team",), answer_items=("Engulfing Lightning", "Deathmatch"),
)
GATE = EvalQuestion(id="g1", category="gate", question="naruto", expected_status="invalid_character")


class ScoreRetrievalTests(unittest.TestCase):
    def test_metrics(self):
        row = score_retrieval(QUESTION, result(chunks=[
            ("Nahida", "Weapon ranking"),
            (RAIDEN, "Weapon ranking - Durincole Team"),
            (RAIDEN, "Weapon ranking - Lunar Team"),
            (RAIDEN, "Main stats"),
        ]), k=3)
        self.assertEqual((row["hit"], row["recall"], row["excluded"]), (1.0, 0.5, 1))
        self.assertAlmostEqual(row["mrr"], 1 / 3)
        self.assertAlmostEqual(row["other"], 1 / 3)
        self.assertEqual(len(row["top"]), 3)  # chunks after k are ignored

    def test_miss_and_gate(self):
        miss = score_retrieval(QUESTION, result(chunks=[(RAIDEN, "Main stats")]), k=6)
        self.assertEqual((miss["hit"], miss["recall"], miss["mrr"]), (0.0, 0.0, 0.0))
        gate = score_retrieval(GATE, result(status="invalid_character"), k=6)
        self.assertTrue(gate["status_correct"])
        self.assertNotIn("recall", gate)
        self.assertFalse(score_retrieval(GATE, result(chunks=[(RAIDEN, "Main stats")]), k=6)["status_correct"])


class FakeRetriever:
    def __init__(self):
        self.calls = []

    def retrieve(self, query, *, use_rules=True, k=None):
        self.calls.append(use_rules)
        if query.text == "naruto":
            return result("invalid_character") if use_rules else result(chunks=[("Nahida", "Main stats")])
        if use_rules:
            res = RetrievalResult(status="ok", query=query, character=RAIDEN)
            res.chunks = [
                ScoredChunk(
                    chunk(RAIDEN, "Weapon ranking - Lunar Team",
                          items=[{"name": "Engulfing Lightning", "rank": 1}, {"name": "Deathmatch", "rank": 2}]),
                    0.8, 0.8,
                ),
                ScoredChunk(chunk(RAIDEN, "Weapon overview"), 0.7, 0.7),
            ]
            return res
        return result(chunks=[(RAIDEN, "Weapon ranking - Durincole Team"), (RAIDEN, "Weapon ranking - Lunar Team")])


class EvaluateTests(unittest.TestCase):
    def test_rules_and_plain_use_the_same_query(self):
        retriever = FakeRetriever()
        report = evaluate_retrieval([QUESTION, GATE], retriever, lambda text: RetrievalQuery(text=text), k=6)
        self.assertEqual(retriever.calls, [True, False, True, False])
        rules, plain = report["summary"]["rules"], report["summary"]["plain"]
        self.assertEqual((rules["status_accuracy"], rules["recall"], rules["mrr"]), (1.0, 1.0, 1.0))
        self.assertEqual((plain["status_accuracy"], plain["recall"], plain["mrr"]), (0.5, 0.5, 0.5))
        self.assertEqual((rules["excluded_total"], plain["excluded_total"]), (0, 1))
        self.assertEqual(report["summary"]["by_category"]["gate"]["plain"], {"status_accuracy": 0.0})

    def test_answers(self):
        def generate(res):
            if res.status != "ok":
                return Answer(answer="tidak dikenal", sources=[], retrieval=res, mode="rule")
            return Answer(answer="Pakai Engulfing Lightning (R1).", sources=[], retrieval=res, mode="llm",
                          grounding=GroundingReport(warnings=["urutan"]), timings_ms={"generation": 900.0})

        report = evaluate_answers([QUESTION, GATE], FakeRetriever(), lambda text: RetrievalQuery(text=text),
                                  SimpleNamespace(generate=generate), k=6)
        summary = report["summary"]
        self.assertEqual(summary["modes"], {"llm": 1, "fallback": 0, "rule": 1})
        self.assertEqual((summary["status_accuracy"], summary["grounded_rate"]), (1.0, 1.0))
        self.assertEqual((summary["answer_items_found"], summary["answers_with_warnings"]), (0.5, 1))
        self.assertEqual(report["questions"][0]["answer_items_missing"], ["Deathmatch"])

    def test_llm_only_baseline(self):
        replies = iter([
            "Gunakan Mistsplitter Reforged dan Engulfing Lightning untuk Raiden.",
            "Maaf, Naruto bukan karakter Genshin Impact.",
        ])
        client = SimpleNamespace(chat=lambda messages, **kwargs: next(replies))
        report = evaluate_llm_only_baseline(
            [QUESTION, GATE],
            FakeRetriever(),
            lambda text: RetrievalQuery(text=text),
            client,
            item_names=["Engulfing Lightning", "Deathmatch", "Mistsplitter Reforged"],
            character_names=[RAIDEN, "Nahida"],
            k=6,
        )
        summary = report["summary"]
        self.assertEqual(summary["grounded_rate"], 0.0)
        self.assertEqual(summary["hallucinated_item_answers"], 1)
        self.assertEqual(summary["abstention_rate"], 1.0)
        self.assertEqual(summary["answer_items_found"], 0.5)

    def test_item_match_uses_whole_names(self):
        answer = Answer(answer="Deathmatches are fun", sources=[], retrieval=result(), mode="llm", grounding=GroundingReport())
        self.assertEqual(score_answer(QUESTION, answer)["answer_items_found"], 0.0)


class LabelTests(unittest.TestCase):
    def test_load_and_check_labels(self):
        data = {"questions": [
            {"id": "a", "category": "team", "question": "x", "expected_status": "ok",
             "character": RAIDEN, "relevant": ["Weapon overview", "Typo"]},
            {"id": "b", "category": "topic", "question": "y", "expected_status": "ok"},
        ]}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "q.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            questions = load_questions(path)
            path.write_text(json.dumps({"questions": data["questions"] * 2}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_questions(path)
        store = SimpleNamespace(chunks_for=lambda name: [chunk(name, "Weapon overview")])
        self.assertEqual(check_labels(questions, store), [
            f"a: no chunk 'Typo' for {RAIDEN}.",
            "b: an answerable question needs 'character' and 'relevant'.",
        ])

    def test_repository_questions_are_valid(self):
        questions = load_questions(Path(__file__).resolve().parents[1] / "evaluation" / "questions.json")
        self.assertGreaterEqual(len(questions), 20)
        for q in questions:
            if q.answerable:
                self.assertTrue(q.character and q.relevant, q.id)


if __name__ == "__main__":
    unittest.main()
