"""Turn a user question into a ``RetrievalQuery``.

Two parsers with the same output:
- ``parse_query_offline``: keyword matching, no network. Used by tests and
  evaluation, and as the fallback when Groq fails.
- ``GroqQueryParser``: asks Groq (default ``openai/gpt-oss-120b``) for JSON.
  Its answer is cleaned against the same vocabulary. The character name is
  still validated by retrieval rule V3, never trusted as-is.

Settings (backend_db_parser/.env or the shell):
    GROQ_API_KEY   required for GroqQueryParser
    GROQ_MODEL     default openai/gpt-oss-120b
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Optional

import requests
from dotenv import load_dotenv

from kb.paths import ROOT
from kb.retrieval import (
    CONDITIONS,
    INTENTS,
    ROLES,
    TEAMS,
    TOPICS,
    NameResolver,
    RetrievalQuery,
    name_words,
)

GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"


class QueryParserError(RuntimeError):
    """Raised when the LLM parser cannot produce a usable query."""


# ---------------------------------------------------------------------------
# Offline keyword parser
# ---------------------------------------------------------------------------

# Roles as in Prydwen's tier list. Prydwen's "Reaction DPS" builds (Raiden) are
# Damage Support in the tier list. A bare "support" means either support role.
ROLE_PATTERNS = (
    ("pure_support", r"pure[ _-]?support|\bhealer\b|\bshielder\b|\bsustain\b|\bpenyembuh\b"),
    ("damage_support", r"damage[ _-]?support|sub[ -]?dps|off[ -]?field|reaction[ _-]?dps|dps reaksi"),
    ("on_field_dps", r"main[ _-]?dps|on[ -]?field|hyper ?carry"),
    ("support", r"\bsupport\b|\bsupp?\b"),
)
TEAM_PATTERNS = (
    ("durincole", r"durincole"),
    ("lunar", r"\blunar"),
    ("hyperbloom", r"hyperbloom"),
    ("aggravate", r"aggravate"),
    ("burning", r"\bburning\b"),
    ("overload", r"overload"),
    ("vape", r"\bvape\b|vaporize"),
    ("melt", r"\bmelt\b"),
)
TOPIC_PATTERNS = (
    ("weapon", r"\bsenjata\b|\bweapon|\bwep\b|\bsignature\b"),
    ("artifact", r"\bartifa|\bartefak|\bset artifact|\b[24] ?pc\b"),
    ("main_stats", r"main ?stat|stat utama|\bsands\b|\bgoblet\b|\bcirclet\b|stat priority|prioritas stat|substat"),
)
CONDITION_PATTERNS = (
    ("sole_electro", r"(satu[ -]?satunya|cuma satu|hanya satu|sole|tunggal)\W+(\w+\W+)?electro|electro (sendiri|tunggal)"),
    ("f2p", r"\bf2p\b|gratis|budget|murah|bintang ?4|4[ -]?star|\bb4\b"),
    ("early_game", r"early[ -]?game|pemula|baru main|\bar rendah|\bar kecil"),
    ("non_multiplicative", r"non[ -]?multiplicative"),
)
# "a teammate already uses Deepwood": a teammate word AND a use verb next to "deepwood".
# A bare "tim" is not enough ("raiden pakai deepwood di tim hyperbloom" is about Raiden).
_TEAMMATE = r"(teman|rekan|teammate|karakter lain|orang lain|support lain)"
DEEPWOOD_TEAMMATE = (
    rf"{_TEAMMATE}\b.{{0,30}}?\b(pakai|pake|memakai|punya|bawa|pegang|megang)\W+(\w+\W+){{0,2}}?deepwood"
    rf"|deepwood\b.{{0,20}}?\b(dipakai|dipake|dipegang|dibawa)\b.{{0,15}}?{_TEAMMATE}"
)
OUT_OF_SCOPE = r"hitung damage|kalkulasi|damage calc|rasio crit|crit ratio|inventory|inventori|akun (saya|aku|ku)|simulasi rotasi|\buid\b"
ELIGIBILITY = r"\bboleh|\bcocok|\bbisa (pakai|pake)|\blayak|\bworth|\bbagus (gak|nggak|tidak|ga)\b"
COMPARE = r"banding|perbedaan|\bbeda\b|\bvs\b"
UNKNOWN_NAME_AFTER = r"\b(?:build|untuk|buat|karakter|char)\s+([a-z][a-z'-]{2,})"
STOPWORDS = {
    "apa", "yang", "dan", "atau", "untuk", "buat", "build", "pakai", "pake", "dengan", "kalau",
    "kalo", "jika", "tim", "team", "main", "dps", "support", "artifact", "artefak", "weapon",
    "senjata", "terbaik", "bagus", "paling", "sudah", "udah", "saya", "aku", "gimana", "bagaimana",
    "rekomendasi", "karakter", "char", "set", "stat", "early", "game", "pemula", "f2p", "reaction",
    "baru", "ini", "itu", "lain", "murah", "gratis", "bintang", "lunar", "vape", "melt", "overload",
    "healer", "shielder", "sustain", "damage", "field", "carry",
}


def _first(patterns: tuple[tuple[str, str], ...], text: str) -> Optional[str]:
    for value, pattern in patterns:
        if re.search(pattern, text):
            return value
    return None


def _role(text: str) -> Optional[str]:
    """The one role named in ``text``; None if none or several ("main dps vs support")."""
    found = {value for value, pattern in ROLE_PATTERNS if re.search(pattern, text)}
    if found & {"damage_support", "pure_support"}:
        found.discard("support")  # "damage support" also contains the word "support"
    return found.pop() if len(found) == 1 else None


def parse_query_offline(
    text: str,
    characters: NameResolver,
    items: Optional[NameResolver] = None,
) -> RetrievalQuery:
    """Keyword-based parser; good enough for tests, evaluation and fallback."""
    lower = " ".join(text.casefold().split())
    query = RetrievalQuery(text=text, parser="offline")

    found = characters.find_all(text)
    if found:
        query.character = found[0].raw
    else:
        tokens = [t for t in name_words(text).split() if t not in STOPWORDS]
        typo = characters.find_fuzzy_token(tokens)
        if typo:
            query.character = typo.raw
        else:
            # Keep an unknown name so V3 can report it instead of asking for one.
            named = re.search(UNKNOWN_NAME_AFTER, lower)
            if named and named.group(1) not in STOPWORDS:
                query.character = named.group(1)

    query.role = _role(lower)
    query.team = _first(TEAM_PATTERNS, lower)
    query.conditions = {value for value, pattern in CONDITION_PATTERNS if re.search(pattern, lower)}
    teammate_deepwood = bool(re.search(DEEPWOOD_TEAMMATE, lower))
    if teammate_deepwood:
        query.conditions.add("deepwood_covered")

    if items is not None:
        mentioned = [match.name for match in items.find_all(text)]
        if teammate_deepwood:
            # Deepwood held by a teammate is a condition, not the item being asked about.
            mentioned = [name for name in mentioned if name != "Deepwood Memories"]
        query.mentioned_items = mentioned
        if "Sacrificial Jade" in mentioned:
            query.conditions.add("sacrificial_jade")

    topics = [value for value, pattern in TOPIC_PATTERNS if re.search(pattern, lower)]
    query.topic = topics[0] if len(topics) == 1 else None

    if re.search(OUT_OF_SCOPE, lower):
        query.intent = "out_of_scope"
    elif query.mentioned_items and re.search(ELIGIBILITY, lower):
        query.intent = "check_item_eligibility"
    elif re.search(COMPARE, lower):
        query.intent = "compare_profiles"
    return query


# ---------------------------------------------------------------------------
# Groq parser
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = f"""You extract search parameters from questions about Genshin Impact character builds.
Questions are usually in Indonesian. Do not answer the question and do not recommend any item.
Only report what the question says. Never fill a field from your own knowledge of the game.

Return one JSON object with exactly these keys:
- "character": the character name exactly as the user wrote it (the full official name if you are sure), or null if no character is named.
  Copy the name even if you do not know the character (new characters exist) or it is not from Genshin Impact; it is checked later.
  Never guess a character that is not named.
- "role": one of {list(ROLES)} or null. Fill it only when the user names a role in the question:
  "main dps"/"on-field"/"hypercarry" = on_field_dps; "sub-dps"/"off-field"/"damage support"/"reaction dps" = damage_support;
  "healer"/"shielder"/"sustain"/"pure support" = pure_support; a bare "support" = support.
  null if the question names no role (do not use the role the character usually plays) or names several roles.
- "team": one of {list(TEAMS)} or null.
- "topic": "weapon" if the question is only about weapons, "artifact" if only about artifact sets, "main_stats" if only about main stats or stat priority; null if about several parts or the whole build.
  An artifact set name (Gilded Dreams, Emblem of Severed Fate, Deepwood Memories, ...) makes the topic "artifact", not "weapon".
- "conditions": list with zero or more of {list(CONDITIONS)}.
  lunar/hyperbloom/aggravate/burning/vape_melt/non_multiplicative = the team plays that reaction (overload counts as non_multiplicative).
  sole_electro = the character is the only Electro unit in the team.
  deepwood_covered = a teammate already uses Deepwood Memories or the team's support artifact set.
  sacrificial_jade = the user uses Sacrificial Jade.
  f2p = free-to-play, budget, cheap, or 4-star/3-star items only.
  early_game = beginner or low Adventure Rank.
- "mentioned_items": weapon or artifact set names the user mentions, as written. Do not add a set that only describes a teammate (for example a teammate's Deepwood Memories).
- "intent": "out_of_scope" for damage calculations, account or inventory analysis, or anything that is not about a character build; "check_item_eligibility" when asking whether a specific item fits; "compare_profiles" when comparing roles; otherwise "build_recommendation".
  A damage calculation is out_of_scope even when it names a character and an item (e.g. "hitung damage raiden pakai engulfing").
  A build question without a character (e.g. "artifact apa yang bagus?") or about an unknown character is not out_of_scope: use "build_recommendation".
"""


def _clean_json(raw: str) -> dict[str, Any]:
    cleaned = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.DOTALL).strip()
    fence = re.search(r"```(?:json)?\s*(.*?)\s*```", cleaned, flags=re.DOTALL)
    if fence:
        cleaned = fence.group(1)
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise QueryParserError("LLM did not return a JSON object.")
    return data


def query_from_llm_json(text: str, data: dict[str, Any], items: Optional[NameResolver] = None) -> RetrievalQuery:
    """Build a RetrievalQuery from LLM JSON, dropping values outside the vocabulary."""

    def pick(key: str, allowed: tuple[str, ...]) -> Optional[str]:
        value = data.get(key)
        value = value.strip().lower() if isinstance(value, str) else None
        return value if value in allowed else None

    character = data.get("character")
    conditions = data.get("conditions") or []
    mentioned = data.get("mentioned_items") or []
    query = RetrievalQuery(
        text=text,
        character=character.strip() if isinstance(character, str) and character.strip() else None,
        role=pick("role", ROLES),
        team=pick("team", TEAMS),
        topic=pick("topic", TOPICS),
        conditions={c for c in conditions if isinstance(c, str) and c in CONDITIONS},
        intent=pick("intent", INTENTS) or "build_recommendation",
        parser="groq",
    )
    names = [m for m in mentioned if isinstance(m, str) and m.strip()]
    if items is not None:
        resolved = [items.resolve(name) for name in names]
        names = list(dict.fromkeys(match.name for match in resolved if match))
    query.mentioned_items = names
    return query


class GroqQueryParser:
    """Parse questions with Groq; fall back to the offline parser on any failure."""

    def __init__(
        self,
        characters: NameResolver,
        items: Optional[NameResolver] = None,
        *,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout: int = 30,
        fallback: bool = True,
    ) -> None:
        load_dotenv(ROOT / ".env", override=False)
        self.characters = characters
        self.items = items
        self.api_key = api_key or os.getenv("GROQ_API_KEY")
        self.model = model or os.getenv("GROQ_MODEL") or DEFAULT_GROQ_MODEL
        self.timeout = timeout
        self.fallback = fallback

    def _call(self, text: str) -> dict[str, Any]:
        if not self.api_key:
            raise QueryParserError("GROQ_API_KEY belum diisi di backend_db_parser/.env.")
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": text},
            ],
            "temperature": 0,
            "response_format": {"type": "json_object"},
        }
        if "gpt-oss" in self.model:
            payload["reasoning_effort"] = "low"
        try:
            response = requests.post(
                GROQ_CHAT_URL,
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=payload,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise QueryParserError(f"Groq tidak dapat dihubungi ({type(exc).__name__}).") from exc
        if response.status_code >= 400:
            raise QueryParserError(f"Groq error {response.status_code}: {response.text[:300]}")
        try:
            return _clean_json(response.json()["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise QueryParserError(f"Jawaban Groq bukan JSON yang valid: {exc}") from exc

    def parse(self, text: str) -> RetrievalQuery:
        try:
            query = query_from_llm_json(text, self._call(text), self.items)
        except QueryParserError as exc:
            if not self.fallback:
                raise
            query = parse_query_offline(text, self.characters, self.items)
            query.parser = "offline_fallback"
            query.parser_note = str(exc)
            return query
        return self._guard(query, parse_query_offline(text, self.characters, self.items))

    @staticmethod
    def _guard(query: RetrievalQuery, offline: RetrievalQuery) -> RetrievalQuery:
        """Correct the model where the keyword parser is certain."""
        notes = []
        if not query.character and offline.character:
            # The model sometimes drops names it does not know (new characters).
            query.character = offline.character
            notes.append(f"karakter '{offline.character}' diambil dari parser kata kunci")
        if offline.intent == "out_of_scope" and query.intent != "out_of_scope":
            # OUT_OF_SCOPE only lists unambiguous phrases ("hitung damage", "inventory", "uid").
            query.intent = "out_of_scope"
            notes.append("intent out_of_scope dari kata kunci")
        if notes:
            query.parser_note = "Koreksi: " + "; ".join(notes) + "."
        return query
