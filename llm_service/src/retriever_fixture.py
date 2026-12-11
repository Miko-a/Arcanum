"""Retriever interface and Metadata-First FixtureRetriever (Baseline Section 8 & 11)."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional

from .schemas import RetrievedChunk, StructuredRetrievalQuery


class BaseRetriever(ABC):
    """Contract between Anggota 1 (RAG Service) and Anggota 3 (ChromaDB + PostgreSQL Retriever)."""

    @abstractmethod
    def retrieve(self, query: StructuredRetrievalQuery, top_k: int = 3) -> list[RetrievedChunk]:
        """Return metadata-filtered, authoritative RetrievedChunks."""


def _norm_profile(value: Optional[str]) -> str:
    if not value:
        return ""
    v = value.strip().lower().replace("_", " ").replace("-", " ")
    if v in ("reaction dps", "dps reaksi"):
        return "reaction dps"
    if v in ("main dps", "hypercarry", "on field", "dps"):
        return "main dps"
    if v in ("support", "supp", "off field", "sub dps"):
        return "support"
    if v == "general":
        return "general"
    return v


class FixtureRetriever(BaseRetriever):
    """Metadata-first retriever over local JSON fixture chunks for parallel Anggota 1 development."""

    def __init__(self, fixture_path: Path) -> None:
        raw = json.loads(fixture_path.read_text(encoding="utf-8"))
        self.chunks: list[RetrievedChunk] = [RetrievedChunk.model_validate(item) for item in raw]

    def retrieve(self, query: StructuredRetrievalQuery, top_k: int = 3) -> list[RetrievedChunk]:
        if not query.character:
            return []

        target_char = query.character.strip().lower()
        candidates = [c for c in self.chunks if c.character_name.strip().lower() == target_char]
        if not candidates:
            return []

        # Filter build_profile if explicitly specified (except "general" which matches all profiles)
        if query.build_profile:
            target_prof = _norm_profile(query.build_profile)
            if target_prof and target_prof != "general":
                prof_matches = [
                    c for c in candidates if _norm_profile(c.build_profile) == target_prof
                ]
                if prof_matches:
                    candidates = prof_matches
                else:
                    return []

        # Filter category (artifact / weapon)
        if query.category in ("artifact", "weapon"):
            candidates = [c for c in candidates if c.metadata.category == query.category]

        # Filter budget context (e.g. F2P) when available — prefer dedicated F2P chunks first
        if query.budget == "F2P":
            dedicated_f2p = [
                c for c in candidates if (c.build_context_value or "").lower() == "f2p"
            ]
            if dedicated_f2p:
                candidates = dedicated_f2p
            else:
                f2p_chunks = [
                    c
                    for c in candidates
                    if any((r.classification or "").lower() == "f2p" for r in c.metadata.recommendations)
                ]
                if f2p_chunks:
                    candidates = f2p_chunks

        # Sort by similarity_score descending to simulate vector retrieval top-k
        candidates.sort(key=lambda c: c.similarity_score, reverse=True)
        return candidates[:top_k]
