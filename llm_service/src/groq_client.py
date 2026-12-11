"""Groq API client for Qwen3.8-27B (Stage 1: Query Interpretation, Stage 2: Answer Generation)."""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Optional

import requests

from .schemas import RetrievedChunk, StructuredRetrievalQuery

GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_GROQ_MODEL = "qwen/qwen3.8-27b"

QUERY_INTERPRETATION_PROMPT = """You are Stage 1 (Query Interpreter) of Arcanum, a Genshin Impact Character Build Advisor (RAG).
Convert the user's natural language question into a structured retrieval query JSON.
Do NOT recommend any weapon or artifact yourself.

Return ONLY a single valid JSON object matching this exact schema:
{
  "intent": "build_recommendation" | "explain_recommendation" | "alternative_recommendation" | "out_of_scope",
  "character": string | null,
  "build_profile": string | null,
  "category": "artifact" | "weapon" | "both",
  "budget": "F2P" | "low_spender" | "any",
  "semantic_query": string,
  "needs_clarification": boolean,
  "clarification_reason": string | null
}

Rules:
1. Normalize character names (e.g., "Raiden" -> "Raiden Shogun", "Furina" -> "Furina").
2. Normalize build_profile using these exact V5 role mappings:
   - "reaction dps", "dps reaksi", "hyperbloom" -> "Reaction DPS"
   - "main dps", "dps", "hypercarry", "on-field" -> "Main DPS"
   - "support", "supp", "off-field", "sub-dps" -> "Support"
   - If the user asks for a general/all-around build without a specific role, set "General" or null.
3. Set category to "weapon" if only asking about weapons/senjata, "artifact" if only asking about artifacts/artefak, else "both".
4. Set budget to "F2P" if user asks for gratis/free/F2P/pemula/murah, else "any".
5. General requests like "Build Nahida", "artifak mitya", or "Build Raiden" are ALWAYS intent = "build_recommendation". NEVER mark a query as "out_of_scope" just because you do not recognize a character name (new or unfamiliar Genshin characters MUST still be extracted as `character` with intent = "build_recommendation"; the downstream retriever validates existence). Only set intent = "out_of_scope" for talent guides, constellations, full team rotations, damage math, or artifact optimizers.
6. Set needs_clarification = true if no character is mentioned or the question is too ambiguous.
Return JSON only."""

ANSWER_GENERATION_PROMPT = """You are Stage 2 (Answer Generator) of Arcanum, a Genshin Impact Character Build Advisor (RAG).
You will receive the user's question, the structured query, and authoritative `retrieved_chunks` from PostgreSQL (sourced from Prydwen.gg).

STRICT GROUNDING RULES:
1. ONLY mention artifacts and weapons that appear in `retrieved_chunks`. NEVER invent items or use internal LLM memory.
2. STRICTLY preserve the Prydwen `rank` order (Rank 1 first, then Rank 2, Rank 3, etc.) even if chunks arrived in a different similarity_score order.
3. ALWAYS include the `reason` and `condition` (if not null) from `retrieved_chunks`. Never invent a reason or condition when null.
4. NEVER mix recommendations from another character or another build_profile not in `retrieved_chunks`.
5. ALWAYS include the exact `source_url` citation from `retrieved_chunks` at the end of your answer.
6. Write a concise, direct Indonesian answer in bullet points without filler or small talk (no yapping)."""


class GroqAPIError(RuntimeError):
    """Raised when Groq API call fails or returns an invalid payload."""


def clean_json_text(raw: str) -> str:
    """Strip <think>...</think> blocks and markdown code fences before json.loads."""
    cleaned = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
    fence = re.search(r"```(?:json)?\s*(.*?)\s*```", cleaned, flags=re.DOTALL)
    if fence:
        cleaned = fence.group(1).strip()
    return cleaned


class GroqLLMClient:
    """Thin Groq REST client for Qwen3.8-27B."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout: int = 60,
    ) -> None:
        self.api_key = api_key or os.environ.get("GROQ_API_KEY")
        self.model = model or os.environ.get("GROQ_MODEL", DEFAULT_GROQ_MODEL)
        self.timeout = timeout

    def _chat(
        self,
        messages: list[dict[str, str]],
        json_mode: bool = False,
        temperature: float = 0.0,
        max_retries: int = 3,
    ) -> str:
        if not self.api_key:
            raise GroqAPIError(
                "GROQ_API_KEY is not set. Set it via environment variable before calling Groq."
            )
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        resp = None
        for attempt in range(max_retries + 1):
            try:
                resp = requests.post(
                    GROQ_CHAT_URL,
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                raise GroqAPIError(f"Groq network error: {exc}") from exc

            if resp.status_code == 429 and attempt < max_retries:
                retry_after = resp.headers.get("retry-after")
                wait_s = float(retry_after) if retry_after and retry_after.replace(".", "", 1).isdigit() else (2.5 * (attempt + 1))
                time.sleep(min(wait_s, 15.0))
                continue
            break

        assert resp is not None
        if resp.status_code >= 400:
            raise GroqAPIError(f"Groq HTTP {resp.status_code}: {resp.text[:400]}")

        try:
            return str(resp.json()["choices"][0]["message"]["content"])
        except (KeyError, IndexError, ValueError) as exc:
            raise GroqAPIError(f"Unexpected Groq response structure: {exc}") from exc

    def interpret_query(self, user_text: str) -> StructuredRetrievalQuery:
        """Stage 1: Natural language -> StructuredRetrievalQuery."""
        raw = self._chat(
            messages=[
                {"role": "system", "content": QUERY_INTERPRETATION_PROMPT},
                {"role": "user", "content": user_text},
            ],
            json_mode=True,
            temperature=0.0,
        )
        try:
            data = json.loads(clean_json_text(raw))
            return StructuredRetrievalQuery.model_validate(data)
        except Exception as exc:
            raise GroqAPIError(f"Failed to parse query interpretation JSON: {exc}") from exc

    def generate_answer(
        self,
        user_text: str,
        query: StructuredRetrievalQuery,
        chunks: list[RetrievedChunk],
    ) -> str:
        """Stage 2: Retrieved chunks -> grounded Indonesian natural language answer."""
        payload = {
            "user_question": user_text,
            "structured_query": query.model_dump(),
            "retrieved_chunks": [c.model_dump() for c in chunks],
        }
        raw = self._chat(
            messages=[
                {"role": "system", "content": ANSWER_GENERATION_PROMPT},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False, indent=2)},
            ],
            json_mode=False,
            temperature=0.1,
        )
        return re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
