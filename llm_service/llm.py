"""Interactive chat CLI for Arcanum RAG (Groq Qwen3.8-27B + FixtureRetriever).

Usage:
    set -x GROQ_API_KEY "gsk_..."
    python3 llm.py
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from src.groq_client import DEFAULT_GROQ_MODEL, GroqLLMClient
from src.parser_retriever import OnDemandParserRetriever
from src.rag_service import ArcanumRAGService
from src.retriever_fixture import FixtureRetriever


def main() -> None:
    parser = argparse.ArgumentParser(description="Arcanum RAG Interactive Chat")
    parser.add_argument(
        "api_key",
        nargs="?",
        default=None,
        help="Opsional: Groq API key (jika tidak diisi, membaca env var GROQ_API_KEY).",
    )
    parser.add_argument(
        "--fixture-only",
        action="store_true",
        help="Gunakan fixture lokal saja tanpa memanggil parser Prydwen.",
    )
    args = parser.parse_args()

    api_key = args.api_key or os.environ.get("GROQ_API_KEY")
    if not api_key:
        print(
            "Error: GROQ_API_KEY belum diberikan.\n"
            "Jalankan: python3 llm.py <GROQ_API_KEY>\n"
            "Atau di fish shell: set -x GROQ_API_KEY \"gsk_api_key_anda\" && python3 llm.py",
            file=sys.stderr,
        )
        sys.exit(1)

    root = Path(__file__).resolve().parent
    fixture_path = root / "fixtures" / "retrieved_chunks.json"
    if args.fixture_only:
        retriever = FixtureRetriever(fixture_path)
        mode_label = "Fixture Only"
    else:
        retriever = OnDemandParserRetriever(fixture_path=fixture_path, verbose=True)
        mode_label = "Fixture + On-Demand Prydwen Parser"

    client = GroqLLMClient(api_key=api_key)
    service = ArcanumRAGService(client, retriever, top_k=3)

    print("=" * 60)
    print(f"Arcanum RAG Chat (Model: {client.model or DEFAULT_GROQ_MODEL})")
    print(f"Retriever: {mode_label}")
    print("Ketik pertanyaan build Genshin Impact Anda. Tekan Ctrl+C untuk keluar.")
    print("=" * 60)

    try:
        while True:
            user_text = input("\nAnda> ").strip()
            if not user_text:
                continue

            res = service.ask(user_text)
            print(
                f"\n[Status: {res.status} | Fallback: {res.used_fallback} | "
                f"Latency: {res.total_latency_ms:.0f}ms]"
            )
            print(f"Arcanum>\n{res.answer}")
    except (KeyboardInterrupt, EOFError):
        print("\nProgram dihentikan. Sampai jumpa!")


if __name__ == "__main__":
    main()
