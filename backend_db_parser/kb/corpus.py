"""Prepare corpus replacements before writing any data used by chat."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from kb.chunking import build_chunks, persist_chunks
from kb.embedding import OllamaEmbedder, to_pgvector

CURRENT_RUNS = "r.is_current AND r.parsing_status <> 'failed' AND d.include_in_corpus"
EmbedProgress = Callable[[int, int], None]


class CorpusError(RuntimeError):
    pass


def corpus_inputs(conn):
    runs = conn.execute(
        f"""SELECT r.parser_run_id, d.character_id, r.parser_output
            FROM parser_runs r JOIN prydwen_documents d USING (document_id)
            WHERE {CURRENT_RUNS} ORDER BY r.parser_run_id"""
    ).fetchall()
    rarities = {
        row["key"]: row["rarity"]
        for row in conn.execute(
            "SELECT LOWER(name) AS key, MIN(rarity) AS rarity FROM weapons GROUP BY LOWER(name)"
        )
    }
    excluded = {
        (row["parser_run_id"], row["chunk_index"], row["content_sha256"])
        for row in conn.execute(
            f"""SELECT c.parser_run_id, c.chunk_index, c.content_sha256
                FROM document_chunks c JOIN parser_runs r USING (parser_run_id)
                JOIN prydwen_documents d USING (document_id)
                WHERE {CURRENT_RUNS} AND c.embedding_status = 'excluded'"""
        )
    }
    return runs, rarities, excluded


@dataclass
class PreparedCorpus:
    inputs: tuple
    chunks_by_run: dict[int, list[dict[str, Any]]]
    vectors: dict[str, tuple[int, str]]

    @property
    def chunk_count(self) -> int:
        return sum(map(len, self.chunks_by_run.values()))


def build_corpus(conn, model: str) -> PreparedCorpus:
    inputs = corpus_inputs(conn)
    runs, rarities, _ = inputs
    if not runs:
        raise CorpusError("Belum ada hasil parser yang aktif. Impor panduan terlebih dahulu.")
    chunks_by_run = {
        run["parser_run_id"]: build_chunks(run["parser_output"], weapon_rarities=rarities)
        for run in runs
    }
    if not any(chunks_by_run.values()):
        raise CorpusError("Hasil parser aktif tidak menghasilkan chunk yang dapat digunakan.")

    # Read once by content so unchanged text can reuse its vector even if its row is replaced.
    cached = conn.execute(
        f"""SELECT DISTINCT ON (c.content_sha256) c.content_sha256, e.embedding_dimensions,
                   e.embedding::text AS vector
            FROM document_chunks c
            JOIN parser_runs r USING (parser_run_id)
            JOIN prydwen_documents d USING (document_id)
            JOIN chunk_embeddings e USING (chunk_id)
            WHERE {CURRENT_RUNS} AND e.embedding_model = %s
              AND c.content_sha256 IS NOT NULL AND c.embedding_status <> 'excluded'
            ORDER BY c.content_sha256, c.chunk_id""",
        (model,),
    )
    vectors = {row["content_sha256"]: (row["embedding_dimensions"], row["vector"]) for row in cached}
    return PreparedCorpus(inputs, chunks_by_run, vectors)


def embed_corpus(corpus: PreparedCorpus, embedder: OllamaEmbedder, progress: EmbedProgress) -> None:
    _, _, excluded = corpus.inputs
    missing = {}
    for run_id, chunks in corpus.chunks_by_run.items():
        for chunk in chunks:
            digest = chunk["content_sha256"]
            if digest not in corpus.vectors and (run_id, chunk["chunk_index"], digest) not in excluded:
                missing[digest] = chunk["content"]
    items = list(missing.items())
    progress(0, len(items))
    for start in range(0, len(items), 16):
        batch = items[start:start + 16]
        vectors = embedder.embed_documents([content for _, content in batch])
        for (digest, _), vector in zip(batch, vectors, strict=True):
            corpus.vectors[digest] = (len(vector), to_pgvector(vector))
        progress(start + len(batch), len(items))


def publish_corpus(conn, corpus: PreparedCorpus, model: str) -> None:
    # Serialize the snapshot check and writes with parser/CLI writers while chat can still read.
    conn.execute("SET LOCAL lock_timeout = '8s'")
    conn.execute(
        """LOCK TABLE prydwen_documents, parser_runs, weapons, document_chunks, chunk_embeddings
           IN SHARE ROW EXCLUSIVE MODE"""
    )
    if corpus_inputs(conn) != corpus.inputs:
        raise CorpusError("Data parser berubah selama rebuild. Jalankan rebuild kembali.")

    runs, _, excluded = corpus.inputs
    for run in runs:
        run_id = run["parser_run_id"]
        persist_chunks(
            conn, parser_run_id=run_id, character_id=run["character_id"],
            chunks=corpus.chunks_by_run[run_id],
        )
        rows = conn.execute(
            "SELECT chunk_id, chunk_index, content_sha256 FROM document_chunks WHERE parser_run_id = %s",
            (run_id,),
        )
        embeddings = []
        excluded_ids = []
        for row in rows:
            digest = row["content_sha256"]
            if (run_id, row["chunk_index"], digest) in excluded:
                excluded_ids.append(row["chunk_id"])
                continue
            dimension, vector = corpus.vectors[digest]
            embeddings.append((row["chunk_id"], model, dimension, vector))
        with conn.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO chunk_embeddings (chunk_id, embedding_model, embedding_dimensions, embedding)
                   VALUES (%s, %s, %s, %s::vector) ON CONFLICT (chunk_id, embedding_model) DO NOTHING""",
                embeddings,
            )
        conn.execute(
            """UPDATE document_chunks SET embedding_status = 'embedded', updated_at = NOW()
               WHERE chunk_id = ANY(%s) AND embedding_status <> 'embedded'""",
            ([row[0] for row in embeddings],),
        )
        conn.execute(
            """UPDATE document_chunks SET embedding_status = 'excluded', updated_at = NOW()
               WHERE chunk_id = ANY(%s) AND embedding_status <> 'excluded'""",
            (excluded_ids,),
        )
