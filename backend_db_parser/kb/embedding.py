"""Text embeddings through a local Ollama server (default: qwen3-embedding:0.6b).

Qwen3-Embedding is asymmetric: documents are embedded as-is, while queries get a
one-line task instruction ("Instruct: ...\\nQuery:..."), as recommended by the
model authors. Always use ``embed_documents`` for chunks and ``embed_query`` for
user questions, otherwise retrieval quality drops.

Settings (backend_db_parser/.env or the shell):
    OLLAMA_URL       default http://localhost:11434
    EMBEDDING_MODEL  default qwen3-embedding:0.6b
"""

from __future__ import annotations

import os
from typing import Sequence

import requests
from dotenv import load_dotenv

from kb.paths import ROOT

DEFAULT_OLLAMA_URL = "http://localhost:11434"
DEFAULT_EMBEDDING_MODEL = "qwen3-embedding:0.6b"
QUERY_TASK = (
    "Given a question about a Genshin Impact character build, "
    "retrieve the build guide passages that answer it"
)


class EmbeddingError(RuntimeError):
    """Raised when the embedding server is unreachable or returns bad data."""


def embedding_settings() -> tuple[str, str]:
    """Return (ollama_url, model) from .env / environment."""
    load_dotenv(ROOT / ".env", override=False)
    url = (os.getenv("OLLAMA_URL") or DEFAULT_OLLAMA_URL).rstrip("/")
    model = os.getenv("EMBEDDING_MODEL") or DEFAULT_EMBEDDING_MODEL
    return url, model


def format_query(query: str, task: str = QUERY_TASK) -> str:
    """Wrap a user question in the Qwen3-Embedding query instruction."""
    return f"Instruct: {task}\nQuery:{query.strip()}"


def to_pgvector(vector: Sequence[float]) -> str:
    """Render a vector as a pgvector text literal, e.g. '[0.1,0.2]'."""
    return "[" + ",".join(repr(float(value)) for value in vector) + "]"


class OllamaEmbedder:
    """Minimal client for Ollama's /api/embed endpoint."""

    def __init__(self, url: str | None = None, model: str | None = None, timeout: int = 120) -> None:
        default_url, default_model = embedding_settings()
        self.url = (url or default_url).rstrip("/")
        self.model = model or default_model
        self.timeout = timeout

    def _embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        try:
            response = requests.post(
                f"{self.url}/api/embed",
                # truncate=False: fail loudly instead of silently cutting a long chunk.
                json={"model": self.model, "input": texts, "truncate": False},
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise EmbeddingError(
                f"Ollama tidak dapat dihubungi di {self.url}. Pastikan Ollama berjalan "
                f"dan model '{self.model}' sudah di-pull ({type(exc).__name__})."
            ) from exc
        if response.status_code >= 400:
            raise EmbeddingError(f"Ollama error {response.status_code}: {response.text[:300]}")
        vectors = response.json().get("embeddings") or []
        if len(vectors) != len(texts) or any(not vector for vector in vectors):
            raise EmbeddingError(
                f"Ollama mengembalikan {len(vectors)} embedding untuk {len(texts)} teks."
            )
        if len({len(vector) for vector in vectors}) != 1:
            raise EmbeddingError("Ollama mengembalikan embedding dengan dimensi berbeda-beda.")
        return vectors

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return self._embed([text.strip() for text in texts])

    def embed_query(self, query: str) -> list[float]:
        return self._embed([format_query(query)])[0]
