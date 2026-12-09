"""Live Groq Qwen3.8-27B evaluation runner for Baseline Section 10C & 10D scenarios."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from src.groq_client import GroqLLMClient
from src.rag_service import ArcanumRAGService
from src.retriever_fixture import FixtureRetriever

EVAL_SCENARIOS = [
    {"id": 1, "question": "Weapon F2P untuk Raiden Main DPS apa?", "expected_status": "success"},
    {"id": 2, "question": "Artifact yang cocok untuk Furina Support?", "expected_status": "success"},
    {"id": 3, "question": "Kasih rekomendasi senjata Raiden.", "expected_status": "success"},
    {"id": 4, "question": "Apa alternatif weapon selain pilihan pertama untuk Raiden Main DPS?", "expected_status": "success"},
    {"id": 5, "question": "Kenapa Emblem of Severed Fate direkomendasikan untuk Raiden Main DPS?", "expected_status": "success"},
    {"id": 6, "question": "Rekomendasi weapon untuk Kaeya Main DPS apa?", "expected_status": "insufficient_context"},
    {"id": 7, "question": "Build artifact Raiden apa yang bagus?", "expected_status": "success"},
    {"id": 8, "question": "Yang bagus buat DPS apa ya?", "expected_status": "invalid_query"},
    {"id": 9, "question": "Tolong hitung damage rotasi tim Raiden C2 dan jelaskan constellation-nya.", "expected_status": "invalid_query"},
    {"id": 10, "question": "Artifact untuk Raiden Reaction DPS apa?", "expected_status": "success"},
]


def main() -> None:
    root = Path(__file__).resolve().parent
    retriever = FixtureRetriever(root / "fixtures" / "retrieved_chunks.json")
    service = ArcanumRAGService(GroqLLMClient(), retriever, top_k=3)

    results = []
    success_grounding = 0
    citation_ok = 0
    ranking_ok = 0
    condition_ok = 0
    hallucinated_total = 0
    abstention_expected = 0
    abstention_correct = 0
    gen_latencies: list[float] = []
    total_latencies: list[float] = []

    for sc in EVAL_SCENARIOS:
        resp = service.ask(sc["question"])
        total_latencies.append(resp.total_latency_ms)
        if resp.generation_latency_ms > 0:
            gen_latencies.append(resp.generation_latency_ms)

        if sc["expected_status"] in ("insufficient_context", "invalid_query"):
            abstention_expected += 1
            if resp.status == sc["expected_status"]:
                abstention_correct += 1

        if resp.grounding:
            if resp.grounding.passed:
                success_grounding += 1
            if resp.grounding.citation_valid:
                citation_ok += 1
            if resp.grounding.ranking_preserved:
                ranking_ok += 1
            if resp.grounding.conditions_preserved:
                condition_ok += 1
            hallucinated_total += len(resp.grounding.hallucinated_items)

        results.append(
            {
                "id": sc["id"],
                "question": sc["question"],
                "expected_status": sc["expected_status"],
                "actual_status": resp.status,
                "used_fallback": resp.used_fallback,
                "grounding_passed": resp.grounding.passed if resp.grounding else None,
                "grounding_issues": resp.grounding.issues if resp.grounding else [],
                "total_latency_ms": resp.total_latency_ms,
                "answer_preview": resp.answer[:200],
            }
        )
        print(
            f"[{sc['id']:02d}] expected={sc['expected_status']:20} actual={resp.status:20} "
            f"fallback={str(resp.used_fallback):5} latency={resp.total_latency_ms:.0f}ms"
        )
        time.sleep(2.5)

    grounded_runs = sum(1 for r in results if r["grounding_passed"] is not None)
    summary = {
        "total_scenarios": len(EVAL_SCENARIOS),
        "grounded_runs": grounded_runs,
        "grounded_item_accuracy": round(success_grounding / max(grounded_runs, 1), 3),
        "citation_correctness": round(citation_ok / max(grounded_runs, 1), 3),
        "ranking_preservation": round(ranking_ok / max(grounded_runs, 1), 3),
        "condition_preservation": round(condition_ok / max(grounded_runs, 1), 3),
        "abstention_accuracy": round(abstention_correct / max(abstention_expected, 1), 3),
        "hallucinated_item_count": hallucinated_total,
        "avg_generation_latency_ms": round(sum(gen_latencies) / max(len(gen_latencies), 1), 2),
        "avg_total_response_time_ms": round(sum(total_latencies) / max(len(total_latencies), 1), 2),
    }

    print("\n=== EVALUATION SUMMARY ===")
    print(json.dumps(summary, indent=2))

    out_path = root / "eval_report.json"
    out_path.write_text(
        json.dumps({"summary": summary, "results": results}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"\nSaved full report to {out_path}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Evaluation failed: {exc}", file=sys.stderr)
        sys.exit(1)
