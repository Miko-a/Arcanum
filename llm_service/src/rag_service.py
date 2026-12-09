"""End-to-end Arcanum RAG Service orchestrator (Baseline Section 4, 8, 9)."""

from __future__ import annotations

import time
from typing import Optional

from .groq_client import GroqAPIError, GroqLLMClient
from .grounding import build_deterministic_fallback, validate_grounding
from .retriever_fixture import BaseRetriever
from .schemas import RAGResponse, StructuredRetrievalQuery


class ArcanumRAGService:
    """Orchestrates Query Interpretation -> Metadata-First Retrieval -> Grounded Generation."""

    def __init__(
        self,
        llm_client: GroqLLMClient,
        retriever: BaseRetriever,
        top_k: int = 3,
        use_deterministic_fallback_on_ungrounded: bool = True,
    ) -> None:
        self.llm = llm_client
        self.retriever = retriever
        self.top_k = top_k
        self.use_deterministic_fallback_on_ungrounded = use_deterministic_fallback_on_ungrounded

    def ask(self, user_text: str) -> RAGResponse:
        t_start = time.perf_counter()

        if not user_text or not user_text.strip():
            return RAGResponse(
                status="invalid_query",
                answer="Pertanyaan tidak boleh kosong. Silakan sebutkan karakter Genshin Impact yang ingin dicari.",
                total_latency_ms=round((time.perf_counter() - t_start) * 1000, 2),
            )

        # Stage 1: Query Interpretation via Qwen3.8-27B
        t_interp = time.perf_counter()
        try:
            parsed_query: StructuredRetrievalQuery = self.llm.interpret_query(user_text)
        except GroqAPIError as exc:
            return RAGResponse(
                status="generation_failed",
                answer=f"Gagal menghubungi layanan LLM saat memahami pertanyaan: {exc}",
                interpretation_latency_ms=round((time.perf_counter() - t_interp) * 1000, 2),
                total_latency_ms=round((time.perf_counter() - t_start) * 1000, 2),
            )
        interp_ms = round((time.perf_counter() - t_interp) * 1000, 2)

        # Scope & clarification validation
        if parsed_query.intent == "out_of_scope":
            return RAGResponse(
                status="invalid_query",
                query=parsed_query,
                answer=(
                    "Permintaan berada di luar cakupan Arcanum. Saat ini sistem hanya melayani "
                    "rekomendasi artifact dan weapon berdasarkan data Prydwen.gg."
                ),
                interpretation_latency_ms=interp_ms,
                total_latency_ms=round((time.perf_counter() - t_start) * 1000, 2),
            )

        if parsed_query.needs_clarification or not parsed_query.character:
            return RAGResponse(
                status="invalid_query",
                query=parsed_query,
                answer=(
                    parsed_query.clarification_reason
                    or "Mohon sebutkan nama karakter Genshin Impact yang ingin Anda cari rekomendasinya."
                ),
                interpretation_latency_ms=interp_ms,
                total_latency_ms=round((time.perf_counter() - t_start) * 1000, 2),
            )

        # Stage 2: Metadata-first Retrieval
        t_ret = time.perf_counter()
        try:
            chunks = self.retriever.retrieve(parsed_query, top_k=self.top_k)
        except Exception as exc:
            return RAGResponse(
                status="retrieval_failed",
                query=parsed_query,
                answer=f"Terjadi kesalahan saat mengambil data dari retrieval index: {exc}",
                interpretation_latency_ms=interp_ms,
                retrieval_latency_ms=round((time.perf_counter() - t_ret) * 1000, 2),
                total_latency_ms=round((time.perf_counter() - t_start) * 1000, 2),
            )
        ret_ms = round((time.perf_counter() - t_ret) * 1000, 2)

        if not chunks:
            return RAGResponse(
                status="insufficient_context",
                query=parsed_query,
                retrieved_chunks=[],
                answer=(
                    f"Informasi rekomendasi untuk '{parsed_query.character}' "
                    f"(role: {parsed_query.build_profile or 'umum'}) tidak ditemukan pada basis pengetahuan saat ini."
                ),
                interpretation_latency_ms=interp_ms,
                retrieval_latency_ms=ret_ms,
                total_latency_ms=round((time.perf_counter() - t_start) * 1000, 2),
            )

        citations = sorted({c.metadata.source_url for c in chunks if c.metadata.source_url})

        # Stage 3: Answer Generation via Qwen3.8-27B
        t_gen = time.perf_counter()
        try:
            answer = self.llm.generate_answer(user_text, parsed_query, chunks)
        except GroqAPIError:
            # Deterministic fallback if generation API fails after successful retrieval
            fallback = build_deterministic_fallback(parsed_query, chunks)
            return RAGResponse(
                status="generation_failed",
                query=parsed_query,
                retrieved_chunks=chunks,
                answer=fallback,
                citations=citations,
                used_fallback=True,
                interpretation_latency_ms=interp_ms,
                retrieval_latency_ms=ret_ms,
                generation_latency_ms=round((time.perf_counter() - t_gen) * 1000, 2),
                total_latency_ms=round((time.perf_counter() - t_start) * 1000, 2),
            )
        gen_ms = round((time.perf_counter() - t_gen) * 1000, 2)

        # Stage 4: Post-generation Grounding Validation
        grounding = validate_grounding(answer, parsed_query, chunks)
        if not grounding.passed:
            if self.use_deterministic_fallback_on_ungrounded:
                fallback = build_deterministic_fallback(parsed_query, chunks)
                return RAGResponse(
                    status="ungrounded",
                    query=parsed_query,
                    retrieved_chunks=chunks,
                    answer=fallback,
                    citations=citations,
                    used_fallback=True,
                    grounding=grounding,
                    interpretation_latency_ms=interp_ms,
                    retrieval_latency_ms=ret_ms,
                    generation_latency_ms=gen_ms,
                    total_latency_ms=round((time.perf_counter() - t_start) * 1000, 2),
                )
            return RAGResponse(
                status="ungrounded",
                query=parsed_query,
                retrieved_chunks=chunks,
                answer="Jawaban ditolak karena tidak lolos validasi grounding terhadap basis pengetahuan.",
                citations=citations,
                used_fallback=False,
                grounding=grounding,
                interpretation_latency_ms=interp_ms,
                retrieval_latency_ms=ret_ms,
                generation_latency_ms=gen_ms,
                total_latency_ms=round((time.perf_counter() - t_start) * 1000, 2),
            )

        return RAGResponse(
            status="success",
            query=parsed_query,
            retrieved_chunks=chunks,
            answer=answer,
            citations=citations,
            used_fallback=False,
            grounding=grounding,
            interpretation_latency_ms=interp_ms,
            retrieval_latency_ms=ret_ms,
            generation_latency_ms=gen_ms,
            total_latency_ms=round((time.perf_counter() - t_start) * 1000, 2),
        )
