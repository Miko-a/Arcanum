"""Build RAG chunks in document_chunks from the current parser runs.

Usage (from backend_db_parser/):
    python -m scripts.build_chunks                 # all current parser runs
    python -m scripts.build_chunks --character "Raiden Shogun"
    python -m scripts.build_chunks --dry-run       # print chunks, write nothing
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter

from kb.chunking import CHUNKER_VERSION, build_chunks, persist_chunks
from kb.corpus import CURRENT_RUNS
from kb.db import DatabaseConfigurationError, get_connection


def main() -> int:
    parser = argparse.ArgumentParser(description="Build RAG chunks from current Prydwen parser runs.")
    parser.add_argument("--character", help="Only chunk this character (case-insensitive).")
    parser.add_argument("--dry-run", action="store_true", help="Print the chunks without writing them.")
    parser.add_argument(
        "--keep-stale",
        action="store_true",
        help="Keep chunks that belong to parser runs that are no longer current.",
    )
    args = parser.parse_args()

    query = f"""SELECT r.parser_run_id, d.character_id, ch.name, r.parser_output
               FROM parser_runs r
               JOIN prydwen_documents d USING (document_id)
               JOIN characters ch USING (character_id)
               WHERE {CURRENT_RUNS}"""
    params: tuple = ()
    if args.character:
        query += " AND LOWER(ch.name) = LOWER(%s)"
        params = (args.character,)
    query += " ORDER BY ch.name"

    try:
        with get_connection() as conn:
            rarities = {
                row["key"]: row["rarity"]
                for row in conn.execute(
                    "SELECT LOWER(name) AS key, MIN(rarity) AS rarity FROM weapons GROUP BY LOWER(name)"
                ).fetchall()
            }
            runs = conn.execute(query, params).fetchall()
            if not runs:
                print("No current parser runs found. Persist parser output first.", file=sys.stderr)
                return 1

            print(f"Chunker version {CHUNKER_VERSION}; {len(runs)} current parser run(s).")
            total = 0
            for run in runs:
                chunks = build_chunks(run["parser_output"], weapon_rarities=rarities)
                total += len(chunks)
                types = Counter(chunk["chunk_type"] for chunk in chunks)
                summary = ", ".join(f"{name}={count}" for name, count in sorted(types.items()))
                if args.dry_run:
                    print(f"\n=== {run['name']} (run {run['parser_run_id']}): {len(chunks)} chunks [{summary}]")
                    for chunk in chunks:
                        print(f"--- #{chunk['chunk_index']} {chunk['chunk_type']}")
                        print(chunk["content"])
                    continue
                result = persist_chunks(
                    conn,
                    parser_run_id=run["parser_run_id"],
                    character_id=run["character_id"],
                    chunks=chunks,
                )
                state = "unchanged" if result["unchanged"] else "written"
                print(f"{run['name']:<16} run {run['parser_run_id']:>3}: {len(chunks):>3} chunks {state} [{summary}]")

            if not args.dry_run and not args.keep_stale:
                stale = conn.execute(
                    """DELETE FROM document_chunks c USING parser_runs r
                       WHERE c.parser_run_id = r.parser_run_id AND NOT r.is_current"""
                ).rowcount
                if stale:
                    print(f"Removed {stale} chunk(s) of parser runs that are no longer current.")
            print(f"Total: {total} chunk(s){' (dry run, nothing written)' if args.dry_run else ''}.")
    except DatabaseConfigurationError as exc:
        print(f"BUILD CHUNKS FAILED: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
