"""Ask the full RAG pipeline a question: parser -> retrieval -> Groq answer.

Usage (from backend_db_parser/, with the database and Ollama running):
    python -m scripts.ask "raiden reaction dps lunar senjata apa"
    python -m scripts.ask "..." --show-prompt   # print the augmented prompt, do not call the LLM
    python -m scripts.ask "..." --json          # full result, including the retrieval trace
"""

from __future__ import annotations

import argparse
import json
import sys

from kb.db import DatabaseConfigurationError
from kb.embedding import EmbeddingError
from kb.generation import RAGPipeline, build_messages


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Rule-guided RAG: retrieval, augmentation and generation.")
    parser.add_argument("question")
    parser.add_argument("--parser", choices=("auto", "offline", "groq"), default="auto",
                        help="auto = Groq when GROQ_API_KEY is set, else offline.")
    parser.add_argument("--k", type=int, default=None)
    parser.add_argument("--show-prompt", action="store_true", help="Print the prompt for the LLM and stop.")
    parser.add_argument("--json", action="store_true", help="Print the whole result as JSON.")
    args = parser.parse_args()

    try:
        pipeline = RAGPipeline.from_env(parser=args.parser, k=args.k)
        if args.show_prompt:
            query = pipeline.parse(args.question)
            result = pipeline.retriever.retrieve(query)
            print("Query:", json.dumps(query.to_dict(), ensure_ascii=False))
            print(f"Retrieval status: {result.status}" + (f" ({result.message})" if result.message else ""))
            if result.status == "ok":
                for message in build_messages(result):
                    print(f"\n===== {message['role']} =====\n{message['content']}")
            return 0
        answer = pipeline.ask(args.question)
    except (DatabaseConfigurationError, EmbeddingError) as exc:
        print(f"ASK FAILED: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(answer.to_dict(), ensure_ascii=False, indent=2))
        return 0
    query = answer.retrieval.query
    print("Query:", json.dumps(query.to_dict(), ensure_ascii=False))
    print(f"Status: {answer.status} | mode: {answer.mode} | waktu: {answer.timings_ms}")
    if answer.fallback_reason:
        print(f"Fallback: {answer.fallback_reason}")
    if answer.grounding and answer.grounding.warnings:
        print("Peringatan grounding:", *answer.grounding.warnings, sep="\n  ")
    print("\n" + answer.answer)
    if answer.sources:
        print("\nSumber:")
        for source in answer.sources:
            print(f"  {source.source} · {source.title}" + (f" ({source.url})" if source.url else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
