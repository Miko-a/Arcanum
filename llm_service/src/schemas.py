"""Pydantic v2 schemas for Arcanum RAG query interpretation, retrieved chunks, and grounding."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

RAGStatus = Literal[
    "success",
    "insufficient_context",
    "invalid_query",
    "retrieval_failed",
    "generation_failed",
    "ungrounded",
]


class StructuredRetrievalQuery(BaseModel):
    """Output of Stage 1 LLM (Query Interpretation)."""

    intent: Literal[
        "build_recommendation",
        "explain_recommendation",
        "alternative_recommendation",
        "out_of_scope",
    ] = "build_recommendation"
    character: Optional[str] = None
    build_profile: Optional[str] = None
    category: Optional[Literal["artifact", "weapon", "both"]] = "both"
    budget: Optional[Literal["F2P", "low_spender", "any"]] = "any"
    semantic_query: str = ""
    needs_clarification: bool = False
    clarification_reason: Optional[str] = None


class RecommendationItem(BaseModel):
    """Single authoritative recommendation item stored inside document_chunks.metadata."""

    entity_type: Literal["artifact", "weapon"]
    canonical_id: Optional[int] = None
    canonical_name: str
    rank: Optional[int] = None
    classification: Optional[str] = None  # primary, alternative, f2p, placeholder
    reason: Optional[str] = None
    condition: Optional[str] = None


class ChunkMetadata(BaseModel):
    """Versioned JSONB metadata schema for document_chunks (Baseline Section 5J)."""

    schema_version: str = "1.0"
    category: Literal["artifact", "weapon"]
    recommendations: list[RecommendationItem] = Field(default_factory=list)
    source_section: str = "Build"
    source_url: str


class RetrievedChunk(BaseModel):
    """Authoritative chunk hydrated from PostgreSQL document_chunks + ChromaDB similarity."""

    chunk_id: int
    parser_run_id: int
    character_id: int
    character_name: str
    chunk_index: int = 0
    chunk_type: str
    section_title: Optional[str] = None
    build_profile: Optional[str] = None
    build_context_type: Optional[str] = None
    build_context_value: Optional[str] = None
    content: str
    similarity_score: float = Field(default=0.0, ge=0.0, le=1.0)
    metadata: ChunkMetadata


class GroundingReport(BaseModel):
    """Post-generation grounding verification report (Baseline Section 9)."""

    passed: bool
    hallucinated_items: list[str] = Field(default_factory=list)
    citation_valid: bool = True
    ranking_preserved: bool = True
    conditions_preserved: bool = True
    cross_character_leak: bool = False
    issues: list[str] = Field(default_factory=list)


class RAGResponse(BaseModel):
    """Final response returned by ArcanumRAGService."""

    status: RAGStatus
    query: Optional[StructuredRetrievalQuery] = None
    retrieved_chunks: list[RetrievedChunk] = Field(default_factory=list)
    answer: str
    citations: list[str] = Field(default_factory=list)
    used_fallback: bool = False
    grounding: Optional[GroundingReport] = None
    interpretation_latency_ms: float = 0.0
    retrieval_latency_ms: float = 0.0
    generation_latency_ms: float = 0.0
    total_latency_ms: float = 0.0
