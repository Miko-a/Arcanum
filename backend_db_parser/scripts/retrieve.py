"""Try rule-guided retrieval from the command line.

Usage (from backend_db_parser/, with the database and Ollama running):
    python -m scripts.retrieve "nahida pakai artifact apa kalau teman sudah pakai deepwood"
    python -m scripts.retrieve "raiden lunar senjata apa" --compare     # with vs without rules
    python -m scripts.retrieve "..." --parser groq                        # needs GROQ_API_KEY
    python -m scripts.retrieve "..." --json
"""

from __future__ import annotations

import argparse
import json
import sys

from kb.db import DatabaseConfigurationError
from kb.embedding import EmbeddingError, OllamaEmbedder
from kb.query_parser import GroqQueryParser, parse_query_offline
from kb.retrieval import DEFAULT_K, PostgresChunkStore, RetrievalResult, Retriever


def _print_result(title: str, result: RetrievalResult) -> None:
    print(f"\n=== {title} ===")
    print(f"Status: {result.status}" + (f" ({result.message})" if result.message else ""))
    if result.character_roles:
        print(f"Role di tier list: {', '.join(role.label for role in result.character_roles)}")
    if result.used_rules:
        print("Trace:")
        for step in result.trace:
            print(f"  {step}")
    for note in result.notes:
        print(f"Catatan: {note}")
    for rank, scored in enumerate(result.chunks, start=1):
        chunk = scored.chunk
        flag = " *promoted*" if scored.promoted else ""
        print(
            f"{rank}. [{scored.score:.3f} | sim {scored.similarity:.3f}] "
            f"{chunk.character} - {chunk.section_title}{flag}"
        )
        for reason in scored.reasons:
            print(f"     + {reason}")
        for note in scored.notes:
            print(f"     ! {note}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Rule-guided RAG retrieval.")
    parser.add_argument("question")
    parser.add_argument("--parser", choices=("auto", "offline", "groq"), default="auto",
                        help="auto = Groq when GROQ_API_KEY is set, else offline.")
    parser.add_argument("--k", type=int, default=DEFAULT_K)
    parser.add_argument("--no-rules", action="store_true", help="Plain pgvector top-k (baseline).")
    parser.add_argument("--compare", action="store_true", help="Show results with and without rules.")
    parser.add_argument("--json", action="store_true", help="Print the result as JSON.")
    args = parser.parse_args()

    try:
        store = PostgresChunkStore()
        retriever = Retriever(store, OllamaEmbedder(), k=args.k)
        groq = GroqQueryParser(retriever.resolver, retriever.item_resolver)
        use_groq = args.parser == "groq" or (args.parser == "auto" and groq.api_key)
        if use_groq:
            query = groq.parse(args.question)
        else:
            query = parse_query_offline(args.question, retriever.resolver, retriever.item_resolver)

        results = []
        if args.compare or not args.no_rules:
            results.append(("Dengan aturan", retriever.retrieve(query)))
        if args.compare or args.no_rules:
            results.append(("Tanpa aturan (pgvector saja)", retriever.retrieve(query, use_rules=False)))
    except (DatabaseConfigurationError, EmbeddingError) as exc:
        print(f"RETRIEVE FAILED: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps([result.to_dict() for _, result in results], ensure_ascii=False, indent=2))
        return 0
    print("Query:", json.dumps(query.to_dict(), ensure_ascii=False))
    for title, result in results:
        _print_result(title, result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
