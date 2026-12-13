"""Admin dashboard and PostgreSQL-backed rebuild queue."""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from threading import Event, Thread

import psycopg
import requests
from fastapi import HTTPException

from kb.corpus import CURRENT_RUNS, CorpusError, build_corpus, embed_corpus, publish_corpus
from kb.db import DatabaseConfigurationError, get_connection
from kb.embedding import EmbeddingError, OllamaEmbedder, embedding_settings

logger = logging.getLogger(__name__)
WORKER_LOCK = 709_381_421
ACTIVE = "status IN ('queued', 'chunking', 'embedding')"
JOB_FIELDS = """job_id, status, embedding_model, chunks_total, embeddings_total, embeddings_done,
                error, created_at, started_at, finished_at"""


def ollama_status(url: str, model: str) -> str:
    try:
        response = requests.get(f"{url}/api/tags", timeout=2)
        response.raise_for_status()
        models = {entry["name"] for entry in response.json()["models"]}
    except (requests.RequestException, KeyError, TypeError, ValueError):
        return "offline"
    name = model if ":" in model.rsplit("/", 1)[-1] else f"{model}:latest"
    return "ready" if model in models or name in models else "model_missing"


def vector_ready(conn) -> bool:
    return conn.execute(
        """SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')
                  AND to_regclass('chunk_embeddings') IS NOT NULL AS ready"""
    ).fetchone()["ready"]


class CorpusAdmin:
    def __init__(self, connect=get_connection, embedder=OllamaEmbedder, check_ollama=ollama_status):
        self.connect = connect
        self.embedder = embedder
        self.check_ollama = check_ollama
        self.wake = Event()

    def dashboard(self) -> dict:
        url, model = embedding_settings()
        with self.connect() as conn:
            pgvector = vector_ready(conn)
            counts = conn.execute(
                f"""SELECT (SELECT count(*) FROM characters) AS characters,
                           (SELECT count(DISTINCT r.document_id) FROM parser_runs r
                            JOIN prydwen_documents d USING (document_id)
                            WHERE {CURRENT_RUNS}) AS guides,
                           (SELECT count(*) FROM document_chunks c JOIN parser_runs r USING (parser_run_id)
                            JOIN prydwen_documents d USING (document_id)
                            WHERE {CURRENT_RUNS} AND c.embedding_status <> 'excluded') AS chunks"""
            ).fetchone()
            embedded = 0
            if pgvector:
                embedded = conn.execute(
                    f"""SELECT count(*) AS total FROM document_chunks c JOIN parser_runs r USING (parser_run_id)
                        JOIN prydwen_documents d USING (document_id)
                        JOIN chunk_embeddings e USING (chunk_id)
                        WHERE {CURRENT_RUNS} AND c.embedding_status <> 'excluded' AND e.embedding_model = %s""",
                    (model,),
                ).fetchone()["total"]
            job = conn.execute(
                f"SELECT {JOB_FIELDS} FROM corpus_rebuild_jobs ORDER BY job_id DESC LIMIT 1"
            ).fetchone()
        return {
            **counts, "embedded_chunks": embedded, "embedding_model": model, "latest_job": job,
            "postgresql": True, "pgvector": pgvector, "ollama": self.check_ollama(url, model),
            "groq_configured": bool(os.getenv("GROQ_API_KEY", "").strip()),
        }

    def enqueue(self, requested_by: int) -> dict:
        url, model = embedding_settings()
        with self.connect() as conn:
            if conn.execute(f"SELECT 1 FROM corpus_rebuild_jobs WHERE {ACTIVE}").fetchone():
                raise HTTPException(409, "Rebuild corpus sedang berjalan.")
            if not vector_ready(conn):
                raise HTTPException(503, "Aktifkan pgvector untuk menjalankan rebuild.")
            if not conn.execute(
                f"""SELECT 1 FROM parser_runs r JOIN prydwen_documents d USING (document_id)
                    WHERE {CURRENT_RUNS} LIMIT 1"""
            ).fetchone():
                raise HTTPException(422, "Belum ada panduan aktif. Impor atau aktifkan panduan terlebih dahulu.")
        if self.check_ollama(url, model) != "ready":
            raise HTTPException(503, "Jalankan Ollama dan unduh model embedding yang dikonfigurasi.")
        with self.connect() as conn:
            job = conn.execute(
                f"""INSERT INTO corpus_rebuild_jobs (requested_by, status, embedding_model)
                    VALUES (%s, 'queued', %s) ON CONFLICT DO NOTHING RETURNING {JOB_FIELDS}""",
                (requested_by, model),
            ).fetchone()
            if job is None:
                raise HTTPException(409, "Rebuild corpus sedang berjalan.")
        self.wake.set()
        return job

    def get_job(self, job_id: int) -> dict:
        with self.connect() as conn:
            job = conn.execute(
                f"SELECT {JOB_FIELDS} FROM corpus_rebuild_jobs WHERE job_id = %s", (job_id,)
            ).fetchone()
        if job is None:
            raise HTTPException(404, "Job rebuild tidak ditemukan.")
        return job

    @asynccontextmanager
    async def lifespan(self, _app):
        stop = Event()
        worker = Thread(target=self.run_worker, args=(stop,), name="corpus-rebuild", daemon=True)
        worker.start()
        try:
            yield
        finally:
            stop.set()
            self.wake.set()

    def run_worker(self, stop: Event) -> None:
        while not stop.is_set():
            self.wake.clear()
            try:
                self.run_one(stop)
            except (psycopg.Error, DatabaseConfigurationError):
                # Authentication and chat can start before the local database is configured.
                logger.debug("Corpus worker could not access its job queue.", exc_info=True)
            self.wake.wait(3)

    def run_one(self, stop: Event) -> None:
        with self.connect() as conn:
            with conn.transaction():
                if not conn.execute("SELECT pg_try_advisory_lock(%s) AS acquired", (WORKER_LOCK,)).fetchone()["acquired"]:
                    return
                # Only the worker holding the session lock can interrupt or claim a job.
                conn.execute(
                    """UPDATE corpus_rebuild_jobs SET status = 'failed', finished_at = NOW(),
                               error = 'Rebuild terputus. Jalankan rebuild kembali.'
                       WHERE status IN ('chunking', 'embedding')"""
                )
                job = conn.execute(
                    """UPDATE corpus_rebuild_jobs SET status = 'chunking', started_at = NOW()
                       WHERE job_id = (SELECT job_id FROM corpus_rebuild_jobs WHERE status = 'queued' LIMIT 1)
                       RETURNING job_id, embedding_model"""
                ).fetchone()
            if job:
                self.execute_job(conn, job, stop)

    def execute_job(self, conn, job: dict, stop: Event) -> None:
        job_id, model = job["job_id"], job["embedding_model"]
        try:
            with conn.transaction():
                corpus = build_corpus(conn, model)

            def progress(done: int, total: int) -> None:
                if stop.is_set():
                    raise CorpusError("Rebuild terputus. Jalankan rebuild kembali.")
                with conn.transaction():
                    conn.execute(
                        """UPDATE corpus_rebuild_jobs SET status = 'embedding', chunks_total = %s,
                                   embeddings_total = %s, embeddings_done = %s WHERE job_id = %s""",
                        (corpus.chunk_count, total, done, job_id),
                    )

            embed_corpus(corpus, self.embedder(model=model), progress)
            with conn.transaction():
                publish_corpus(conn, corpus, model)
                conn.execute(
                    "UPDATE corpus_rebuild_jobs SET status = 'succeeded', finished_at = NOW() WHERE job_id = %s",
                    (job_id,),
                )
        except CorpusError as exc:
            self.fail(conn, job_id, str(exc))
        except EmbeddingError:
            logger.exception("Embedding failed for corpus job %s", job_id)
            self.fail(conn, job_id, "Pembuatan embedding gagal. Periksa Ollama dan coba lagi.")
        except Exception:
            logger.exception("Corpus rebuild job %s failed", job_id)
            self.fail(conn, job_id, "Rebuild gagal. Periksa log API lalu coba lagi.")

    @staticmethod
    def fail(conn, job_id: int, message: str) -> None:
        with conn.transaction():
            conn.execute(
                """UPDATE corpus_rebuild_jobs SET status = 'failed', error = %s, finished_at = NOW()
                   WHERE job_id = %s""",
                (message, job_id),
            )
