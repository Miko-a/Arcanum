"""Embed document_chunks with the configured model and store them in chunk_embeddings.

Usage (from backend_db_parser/, with Ollama running):
    python -m scripts.embed_chunks            # only chunks without an embedding for this model
    python -m scripts.embed_chunks --force    # re-embed every current chunk
"""

from __future__ import annotations

import argparse
import sys
import time

from kb.corpus import CURRENT_RUNS
from kb.db import DatabaseConfigurationError, get_connection
from kb.embedding import EmbeddingError, OllamaEmbedder, to_pgvector


def main() -> int:
    parser = argparse.ArgumentParser(description="Embed RAG chunks into pgvector.")
    parser.add_argument("--force", action="store_true", help="Re-embed chunks that already have an embedding.")
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--model", help="Override EMBEDDING_MODEL from .env.")
    args = parser.parse_args()
    if args.batch_size < 1:
        parser.error("--batch-size must be at least 1")

    embedder = OllamaEmbedder(model=args.model)
    query = f"""SELECT c.chunk_id, c.content
               FROM document_chunks c
               JOIN parser_runs r ON r.parser_run_id = c.parser_run_id
               JOIN prydwen_documents d ON d.document_id = r.document_id
               WHERE {CURRENT_RUNS} AND c.embedding_status <> 'excluded'"""
    params: tuple = ()
    if not args.force:
        query += """ AND NOT EXISTS (SELECT 1 FROM chunk_embeddings e
                                     WHERE e.chunk_id = c.chunk_id AND e.embedding_model = %s)"""
        params = (embedder.model,)
    query += " ORDER BY c.chunk_id"

    try:
        with get_connection() as conn:
            chunks = conn.execute(query, params).fetchall()
            print(f"Model {embedder.model} via {embedder.url}: {len(chunks)} chunk(s) to embed.")
            started = time.perf_counter()
            done = 0
            dimensions = None
            for start in range(0, len(chunks), args.batch_size):
                batch = chunks[start:start + args.batch_size]
                ids = [row["chunk_id"] for row in batch]
                try:
                    vectors = embedder.embed_documents([row["content"] for row in batch])
                except EmbeddingError:
                    conn.execute(
                        "UPDATE document_chunks SET embedding_status='failed', updated_at=NOW() WHERE chunk_id = ANY(%s)",
                        (ids,),
                    )
                    conn.commit()
                    raise
                dimensions = len(vectors[0])
                with conn.cursor() as cursor:
                    cursor.executemany(
                        """INSERT INTO chunk_embeddings (chunk_id, embedding_model, embedding_dimensions, embedding)
                           VALUES (%s, %s, %s, %s::vector)
                           ON CONFLICT (chunk_id, embedding_model) DO UPDATE SET
                               embedding_dimensions = EXCLUDED.embedding_dimensions,
                               embedding = EXCLUDED.embedding,
                               created_at = NOW()""",
                        [
                            (chunk_id, embedder.model, len(vector), to_pgvector(vector))
                            for chunk_id, vector in zip(ids, vectors)
                        ],
                    )
                conn.execute(
                    "UPDATE document_chunks SET embedding_status='embedded', updated_at=NOW() WHERE chunk_id = ANY(%s)",
                    (ids,),
                )
                conn.commit()
                done += len(batch)
                print(f"  {done}/{len(chunks)} embedded")
            elapsed = time.perf_counter() - started
            suffix = f", {dimensions} dimensions" if dimensions else ""
            print(f"Done: {done} chunk(s) in {elapsed:.1f}s{suffix}.")
    except (DatabaseConfigurationError, EmbeddingError) as exc:
        print(f"EMBED CHUNKS FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
