"""Evaluate retrieval (rules vs plain pgvector), RAG answers, and optional LLM-only baseline.

Usage (from backend_db_parser/, with the database and Ollama running):
    python -m scripts.evaluate                             # retrieval, keyword parser, k=6
    python -m scripts.evaluate --parser groq --delay 8     # parse with Groq
    python -m scripts.evaluate --answers --delay 20        # also generate RAG answers with Groq
    python -m scripts.evaluate --baseline-llm --delay 20   # compare LLM-only baseline (no RAG)
    python -m scripts.evaluate --check-labels              # only check that the gold labels match chunks

Results are written as JSON to evaluation/results/.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from kb.db import DatabaseConfigurationError
from kb.embedding import EmbeddingError
from kb.evaluation import (
    MODES,
    check_labels,
    evaluate_answers,
    evaluate_llm_only_baseline,
    evaluate_retrieval,
    load_questions,
)
from kb.paths import ROOT

QUESTIONS_PATH = ROOT / "evaluation" / "questions.json"
RESULTS_DIR = ROOT / "evaluation" / "results"


def _fmt(value) -> str:
    return "-" if value is None else f"{value:.3f}" if isinstance(value, float) else str(value)


def print_retrieval(report: dict) -> None:
    summary = report["summary"]
    print(f"\nRetrieval (k={report['k']})")
    print(f"{'metric':<18}{'rules':>10}{'plain':>10}")
    for metric in ("status_accuracy", "hit", "recall", "mrr", "other", "excluded_total"):
        print(f"{metric:<18}{_fmt(summary['rules'][metric]):>10}{_fmt(summary['plain'][metric]):>10}")
    print("\nPer category (recall / status accuracy)")
    for category, data in summary["by_category"].items():
        cells = []
        for mode in MODES:
            metric, value = next(iter(data[mode].items()))
            cells.append(f"{mode} {metric}={_fmt(value)}")
        print(f"  {category:<12} n={data['questions']:<3} " + "  ".join(cells))
    misses = [row for row in report["questions"]
              if not row["rules"]["status_correct"] or row["rules"].get("recall", 1) < 1 or row["rules"].get("excluded")]
    if misses:
        print("\nQuestions where the rules missed something:")
        for row in misses:
            r = row["rules"]
            detail = f"status {r['status']} (expected {row['expected_status']})" if not r["status_correct"] \
                else f"recall {_fmt(r['recall'])}, excluded {r['excluded']}"
            print(f"  {row['id']}: {detail}")


def print_answers(report: dict) -> None:
    summary = report["summary"]
    print(f"\nAnswers — RAG + Grounding Validator (k={report['k']})")
    for key, value in summary.items():
        print(f"  {key}: {value}")
    for row in report["questions"]:
        flags = []
        if not row["status_correct"]:
            flags.append(f"status {row['status']}")
        if row["mode"] == "fallback":
            flags.append(f"fallback: {row['fallback_reason']}")
        if row.get("answer_items_missing") and row["mode"] == "llm":
            flags.append(f"missing {row['answer_items_missing']}")
        if row["warnings"]:
            flags.append(f"{len(row['warnings'])} warning(s)")
        if flags:
            print(f"  {row['id']}: " + "; ".join(flags))


def print_baseline(report: dict) -> None:
    summary = report["summary"]
    print(f"\nBaseline — LLM-only without RAG (k={report['k']})")
    for key, value in summary.items():
        print(f"  {key}: {value}")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Evaluate rule-guided retrieval, RAG answers, and LLM-only baseline.")
    parser.add_argument("--questions", type=Path, default=QUESTIONS_PATH)
    parser.add_argument("--parser", choices=("offline", "groq"), default="offline",
                        help="offline (default) isolates retrieval from the LLM parser and is free.")
    parser.add_argument("--k", type=int, default=6)
    parser.add_argument("--answers", action="store_true", help="Also generate and score RAG answers (uses Groq).")
    parser.add_argument("--baseline-llm", action="store_true",
                        help="Also evaluate LLM-only baseline without RAG context (uses Groq).")
    parser.add_argument("--delay", type=float, default=0.0, help="Seconds between questions (Groq rate limit).")
    parser.add_argument("--only", nargs="*", help="Only these question ids.")
    parser.add_argument("--check-labels", action="store_true", help="Check the gold labels and stop.")
    parser.add_argument("--out", type=Path, help="JSON output path (default: evaluation/results/<time>.json).")
    args = parser.parse_args()

    from kb.generation import RAGPipeline

    questions = load_questions(args.questions)
    if args.only:
        questions = [q for q in questions if q.id in set(args.only)]
    try:
        pipeline = RAGPipeline.from_env(parser=args.parser, k=args.k)
        problems = check_labels(questions, pipeline.retriever.store)
        if problems:
            print("Label problems:", *problems, sep="\n  ")
            return 1
        print(f"{len(questions)} questions, labels match the chunks.")
        if args.check_labels:
            return 0
        output = {
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "parser": args.parser,
            "model": pipeline.generator.client.model,
            "retrieval": evaluate_retrieval(questions, pipeline.retriever, pipeline.parse, k=args.k,
                                            delay=args.delay if args.parser == "groq" else 0.0),
        }
        print_retrieval(output["retrieval"])
        if args.answers:
            output["answers"] = evaluate_answers(questions, pipeline.retriever, pipeline.parse, pipeline.generator,
                                                 k=args.k, delay=args.delay)
            print_answers(output["answers"])
        if args.baseline_llm:
            output["baseline_llm"] = evaluate_llm_only_baseline(
                questions,
                pipeline.retriever,
                pipeline.parse,
                pipeline.generator.client,
                item_names=pipeline.generator.item_names,
                character_names=pipeline.generator.character_names,
                k=args.k,
                delay=args.delay,
            )
            print_baseline(output["baseline_llm"])
    except (DatabaseConfigurationError, EmbeddingError) as exc:
        print(f"EVALUATION FAILED: {exc}", file=sys.stderr)
        return 1

    suffix = "".join([
        "-answers" if args.answers else "",
        "-baseline" if args.baseline_llm else "",
    ])
    out = args.out or RESULTS_DIR / f"{datetime.now():%Y%m%d-%H%M%S}-{args.parser}{suffix}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSaved {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
