"""Groq LLM integration (Input Interpretation + Grounded Response Generation) & Grounding Verifier."""

from __future__ import annotations

import json
import os
import re
from typing import Any, Optional

import requests

from .schemas import InferenceResult, ParsedQuery

GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_GROQ_MODEL = "qwen/qwen3.8-27b"

INTERPRET_SYSTEM_PROMPT = """You are the Input Interpretation module of a Genshin Impact Character Build Advisor (Knowledge-Based System).
Your ONLY job is to extract structured JSON parameters from the user's natural language request.
Do NOT recommend any weapons, artifacts, or builds yourself.

Output MUST be a single valid JSON object matching this exact schema:
{
  "character": string | null,
  "build_profile": "main_dps" | "reaction_dps" | "support" | "general" | null,
  "conditions": {
    "team_archetype": string | null,
    "game_stage": "early_game" | "endgame" | null,
    "f2p_only": boolean,
    "sole_electro": boolean,
    "other_holder_has_deepwood": boolean,
    "specific_artifact_query": string | null,
    "specific_weapon_query": string | null
  },
  "intent": "build_recommendation" | "check_item_eligibility" | "compare_profiles" | "out_of_scope",
  "needs_clarification": boolean,
  "clarification_reason": string | null
}

Extraction rules:
1. Extract character name cleanly (e.g., "raiden" -> "Raiden Shogun", "kaeya" -> "Kaeya", "neuvi" -> "Neuvillette").
2. If the user asks about early game, pemula, AR rendah, atau baru main -> set conditions.game_stage = "early_game".
3. If the user asks for F2P, gratisan, atau bintang 4/3 murah -> set conditions.f2p_only = true.
4. Normalize team_archetype if mentioned: e.g., "vape", "overload", "melt", "lunar", "durincole", "hyperbloom", "aggravate", "burning", "non_multiplicative".
5. If user asks whether a specific artifact or weapon is suitable/allowed (e.g., "bolehkah pakai X?"), set intent = "check_item_eligibility" and fill specific_artifact_query or specific_weapon_query.
6. If user asks for exact damage calculation, CRIT ratio math optimization, or account inventory scanning, set intent = "out_of_scope".
7. If no character is mentioned at all, set needs_clarification = true and explain in clarification_reason.
Return JSON only."""

RESPONSE_SYSTEM_PROMPT = """You are the Response Generation module of a Genshin Impact Character Build Advisor (Knowledge-Based System).
You will receive the user's question and a deterministic KBS InferenceResult JSON produced by the Rule Engine and SQLite Knowledge Base.

STRICT RULES (ANTI-HALLUCINATION):
1. NEVER recommend, invent, or mention ANY weapon or artifact set that is NOT explicitly present in the InferenceResult JSON.
2. If InferenceResult.status == "data_unavailable":
   - Explicitly explain in clear Indonesian that the character is valid in Genshin DB, HOWEVER build recommendation data for this character is NOT yet available in the Knowledge Base.
   - Do NOT suggest any fallback build from memory.
3. If InferenceResult.status == "invalid_character":
   - Explain politely that the character name was not found in the Genshin DB catalog.
4. If InferenceResult.status == "constraint_not_met":
   - Clearly explain WHY the requested profile or item condition was not met using `eligibility_verdict` and `notes`.
5. If InferenceResult.status == "out_of_scope":
   - Explain the system boundary politely based on `notes`.
6. If InferenceResult.status == "matched":
   - Present the recommendation clearly in Indonesian:
     * Jika `fuzzy_match` terisi, sebutkan koreksi typo nama karakter secara singkat.
     * Sebutkan Profil Build, Archetype Frame (`frame_context.inheritance_chain`), & Team View yang dipilih.
     * Jika `all_roles_summary` memiliki lebih dari 1 role, sampaikan seluruh role yang dimiliki karakter tersebut beserta artifact utamanya sebelum membahas profil yang aktif.
     * Rekomendasi Artifact Utama, Alternatif, dan Placeholder (sertakan skor Certainty Factor `certainty_factor`, `cf_label`, dan alasan/kondisi).
     * Rekomendasi Weapon Utama & Alternatif (sertakan skor Certainty Factor `certainty_factor`, `cf_label`, refinement/persentase/catatan jika ada).
     * Main Stats & Stat Priority (ONLY if present in `kbs_inference_result`; omit if empty).
     * Ringkasan jejak aturan (`rule_trace`) secara singkat agar transparan.
     * Referensi sumber (`source.url`).
Keep the explanation concise, structured, and strictly grounded in the JSON facts."""


def _clean_json_text(raw: str) -> str:
    """Strip <think>...</think> blocks and markdown code fences from LLM output."""
    cleaned = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
    fence_match = re.search(r"```(?:json)?\s*(.*?)\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    return cleaned


def _strip_quotes(name: str) -> str:
    return name.strip().strip('"').strip("'").lower()


def verify_grounding(
    response_text: str,
    inference: InferenceResult,
    catalog_weapons: list[str],
    catalog_artifacts: list[str],
) -> dict[str, Any]:
    """Check whether response_text mentions any Genshin catalog item outside inference.allowed_item_names."""
    allowed_norm = {_strip_quotes(x) for x in inference.allowed_item_names}
    text_lower = response_text.lower()
    hallucinated: list[str] = []

    for item in (*catalog_weapons, *catalog_artifacts):
        norm = _strip_quotes(item)
        if len(norm) < 5 or norm in allowed_norm:
            continue
        pattern = rf"(?<![a-z0-9]){re.escape(norm)}(?![a-z0-9])"
        if re.search(pattern, text_lower):
            hallucinated.append(item)

    unique_hallucinated = sorted(set(hallucinated))
    return {
        "grounded": len(unique_hallucinated) == 0,
        "hallucinated_items": unique_hallucinated,
    }


class GroqAdvisorLLM:
    """Thin Groq REST client for structured query parsing and grounded response generation."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout: int = 60,
    ) -> None:
        self.api_key = api_key or os.environ.get("GROQ_API_KEY")
        self.model = model or os.environ.get("GROQ_MODEL", DEFAULT_GROQ_MODEL)
        self.timeout = timeout

    def _call_chat(
        self,
        messages: list[dict[str, str]],
        json_mode: bool = False,
        temperature: float = 0.0,
    ) -> str:
        if not self.api_key:
            raise RuntimeError(
                "GROQ_API_KEY is not set. In fish shell run: set -x GROQ_API_KEY 'your_key'"
            )

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        resp = requests.post(
            GROQ_CHAT_URL,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=self.timeout,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"Groq API error {resp.status_code}: {resp.text[:500]}")

        data = resp.json()
        return str(data["choices"][0]["message"]["content"])

    def interpret_query(self, user_text: str) -> ParsedQuery:
        """Convert natural language input into a Pydantic-validated ParsedQuery."""
        raw = self._call_chat(
            messages=[
                {"role": "system", "content": INTERPRET_SYSTEM_PROMPT},
                {"role": "user", "content": user_text},
            ],
            json_mode=True,
            temperature=0.0,
        )
        cleaned = _clean_json_text(raw)
        parsed_dict = json.loads(cleaned)
        return ParsedQuery.model_validate(parsed_dict)

    def generate_response(
        self,
        user_text: str,
        parsed_query: ParsedQuery,
        inference: InferenceResult,
        include_stats: bool = True,
    ) -> str:
        """Turn deterministic KBS InferenceResult into a grounded Indonesian explanation."""
        inf_dict = inference.model_dump()
        if not include_stats:
            inf_dict.pop("main_stats", None)
            inf_dict.pop("stat_priority", None)
        user_payload = {
            "user_question": user_text,
            "parsed_query": parsed_query.model_dump(),
            "kbs_inference_result": inf_dict,
        }
        raw = self._call_chat(
            messages=[
                {"role": "system", "content": RESPONSE_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": json.dumps(user_payload, ensure_ascii=False, indent=2),
                },
            ],
            json_mode=False,
            temperature=0.2,
        )
        return re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
