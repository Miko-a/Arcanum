"""Answering a chat message: the RAG pipeline behind POST /chat."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Protocol


class ChatUnavailable(Exception):
    """The RAG service is not configured or not reachable (HTTP 503)."""


class ChatFailed(Exception):
    """The question could not be answered (HTTP 500)."""


class ChatTimeout(Exception):
    """Answering took too long (HTTP 504)."""


@dataclass
class ChatReply:
    answer: str
    sources: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


class ChatService(Protocol):
    def answer(self, message: str) -> ChatReply: ...


class RAGChat:
    """Rule-guided RAG (kb.generation.RAGPipeline), created on the first question.

    Creating it loads the character and item names from the database, so a
    database that is down at start-up does not stop the server: the next
    question tries again.
    """

    def __init__(self, factory: Optional[Callable[[], Any]] = None, *, require_groq: bool = True) -> None:
        self._factory = factory or self._from_env
        self.require_groq = require_groq
        self._pipeline: Any = None
        self._lock = threading.Lock()

    @staticmethod
    def _from_env() -> Any:
        from kb.generation import RAGPipeline

        return RAGPipeline.from_env(parser="auto")

    def _unavailable_errors(self) -> tuple[type[BaseException], ...]:
        import psycopg

        from kb.db import DatabaseConfigurationError
        from kb.embedding import EmbeddingError

        return DatabaseConfigurationError, EmbeddingError, psycopg.OperationalError

    def pipeline(self) -> Any:
        with self._lock:
            if self._pipeline is None:
                if self.require_groq:
                    from kb.groq import GroqClient

                    if not GroqClient().api_key:
                        raise ChatUnavailable("GROQ_API_KEY belum diisi di .env.")
                try:
                    pipeline = self._factory()
                    # Build the name resolvers now, not in parallel requests.
                    pipeline.retriever.resolver
                    pipeline.retriever.item_resolver
                except self._unavailable_errors() as exc:
                    raise ChatUnavailable(str(exc)) from exc
                self._pipeline = pipeline
            return self._pipeline

    def answer(self, message: str) -> ChatReply:
        pipeline = self.pipeline()
        try:
            answer = pipeline.ask(message)
        except self._unavailable_errors() as exc:
            raise ChatUnavailable(str(exc)) from exc
        if not answer.answer.strip():
            raise ChatFailed("Jawaban kosong.")
        return ChatReply(
            answer=answer.answer,
            sources=[source.to_dict() for source in answer.sources],
            metadata={
                "status": answer.status,
                "mode": answer.mode,
                "fallback_reason": answer.fallback_reason,
                "grounding_issues": answer.grounding.issues if answer.grounding else [],
                "timings_ms": answer.timings_ms,
            },
        )
