"""Rule-guided retrieval over the RAG chunks (pgvector plus validation rules).

Input is a structured ``RetrievalQuery`` (see ``kb.query_parser``); output is a
``RetrievalResult`` with the chunks for the LLM, notes, and a rule trace.

  Gates      V1 scope, V2 clarification, V3 character validation,
             V4 data available, V5 the character has the requested role
             (Prydwen tier list; guide tabs when the character is not listed).
             Any gate can stop retrieval before pgvector is used.
  Filters    F1 character (in SQL), F2 artifact profiles (guide tabs) for the
             role, F3 team weapon table.
  Ranking    pgvector cosine similarity, then F4 topic and item priority.
  Conditions C1 promote chunks whose condition the user meets,
             C2 note conditions the user did not mention,
             C3 point out budget-friendly weapons for F2P / early game,
             C4 demote chunks that contradict a stated condition.

Each rule is a small function in ``RULES`` and writes one ``RuleStep`` to the
trace. ``Retriever.retrieve(query, use_rules=False)`` is the plain pgvector
top-k baseline, for comparing retrieval with and without the rules.
"""

from __future__ import annotations

import difflib
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional, Protocol, Sequence

from kb.utils import norm_key
from prydwen.tier_list import ROLE_LABELS as TIER_ROLE_LABELS
from prydwen.tier_list import ROLES as TIER_ROLES

DEFAULT_K = 6

# Artifact profiles are the guide's tab labels (chunk build_profile). Known ones
# are listed for ordering and labels; any other tab label still works.
PROFILES = ("main_dps", "reaction_dps", "support", "general")
PROFILE_LABELS = {
    "main_dps": "Main DPS",
    "reaction_dps": "Reaction DPS",
    "support": "Support",
    "general": "General",
}
# Guide tab words for on-field and off-field builds. Other tab labels
# (e.g. "source_profile_2") are not tied to a role.
ON_FIELD_TAB = re.compile(r"main|on_field|carry|driver")
OFF_FIELD_TAB = re.compile(r"support|sub|off_field|reaction|enabler")

# Roles come from Prydwen's tier list. "support" is the user's word for either
# support role ("furina support" = Damage Support, "nahida support" = Pure Support).
ROLES = (*TIER_ROLES, "support")
ROLE_LABELS = {**TIER_ROLE_LABELS, "support": "Support (Damage Support atau Pure Support / Sustain)"}
ROLE_MEMBERS = {role: {role} for role in TIER_ROLES} | {"support": {"damage_support", "pure_support"}}
OFF_FIELD_ROLES = {"damage_support", "pure_support"}
TOPICS = ("weapon", "artifact", "main_stats")
TOPIC_CHUNK_TYPES = {
    "weapon": {"weapon_overview", "weapon_ranking"},
    "artifact": {"artifact_recommendation"},
    "main_stats": {"main_stats", "stat_priority"},
}
INTENTS = ("build_recommendation", "check_item_eligibility", "compare_profiles", "out_of_scope")
TEAMS = ("lunar", "durincole", "hyperbloom", "aggravate", "burning", "overload", "vape", "melt")

# Conditions a user can state. Chunk condition_tags (kb.chunking) use the same names.
CONDITION_LABELS = {
    "lunar": "tim Lunar",
    "hyperbloom": "tim Hyperbloom",
    "aggravate": "tim Aggravate",
    "burning": "tim Burning",
    "vape_melt": "tim Vape/Melt",
    "non_multiplicative": "tim reaksi non-multiplikatif (mis. Overload)",
    "sole_electro": "karakter ini satu-satunya Electro di tim",
    "deepwood_covered": "rekan setim sudah memakai Deepwood Memories / set pendukung",
    "sacrificial_jade": "memakai Sacrificial Jade",
    "f2p": "F2P / budget",
    "early_game": "early game",
}
CONDITIONS = tuple(CONDITION_LABELS)

# Chunk tags that limit when an item applies, and their labels for notes.
# A chunk's reaction tags are alternatives ("Hyperbloom or Aggravate teams");
# its situation tags must all hold ("Hyperbloom, provided allies cover Deepwood").
REACTION_TAGS = {"lunar", "hyperbloom", "aggravate", "burning", "vape_melt", "non_multiplicative"}
REQUIREMENT_LABELS = {
    **{tag: CONDITION_LABELS[tag] for tag in (*sorted(REACTION_TAGS), "sole_electro", "deepwood_covered", "sacrificial_jade")},
    "no_other_holder": "tidak ada rekan setim yang lebih cocok memegang set ini",
}
# Chunk tags that only warn.
CAVEAT_LABELS = {
    "suboptimal_placeholder": "opsi sementara (placeholder), bukan pilihan optimal",
    "c6_overcap": "nilainya turun di C6 karena CRIT Rate mudah overcap",
}
# Chunk tag -> user condition that contradicts it. These tags describe the usual
# situation, so they hold unless the user states the contradicting condition.
CONFLICTS = {"no_other_holder": "deepwood_covered"}
# A team in the query implies these conditions.
TEAM_CONDITIONS = {
    "lunar": {"lunar"},
    "hyperbloom": {"hyperbloom"},
    "aggravate": {"aggravate"},
    "burning": {"burning"},
    "vape": {"vape_melt"},
    "melt": {"vape_melt"},
    "overload": {"non_multiplicative"},
}
BUDGET_CONDITIONS = {"f2p", "early_game"}

# Score adjustments on top of cosine similarity (qwen3 similarities are ~0.3-0.8).
# The topic outweighs a promotion, so "which weapon" questions keep weapon chunks first.
TOPIC_BOOST = 0.25
ITEM_BOOST = 0.15
PROMOTE_BOOST = 0.15
CONFLICT_PENALTY = 0.20
UNMET_PENALTY = 0.05

CHARACTER_ALIASES = {
    "raiden": "Raiden Shogun",
    "ei": "Raiden Shogun",
    "shogun": "Raiden Shogun",
    "yae": "Yae Miko",
    "neuvi": "Neuvillette",
    "arle": "Arlecchino",
    "father": "Arlecchino",
    "kazuha": "Kaedehara Kazuha",
    "kokomi": "Sangonomiya Kokomi",
    "ayaka": "Kamisato Ayaka",
    "ayato": "Kamisato Ayato",
    "sara": "Kujou Sara",
    "kuki": "Kuki Shinobu",
    "itto": "Arataki Itto",
    "heizou": "Shikanoin Heizou",
    "childe": "Tartaglia",
    "mavu": "Mavuika",
    "hutao": "Hu Tao",
    "tao": "Hu Tao",
    "ifa": "Ifa",
}
# Items are matched by full name or these aliases only: single words of item
# names ("sands", "point", "dream") are too common in questions.
ITEM_ALIASES = {
    "fopl": "Flower of Paradise Lost",
    "emblem": "Emblem of Severed Fate",
    "esf": "Emblem of Severed Fate",
    "cw": "Crimson Witch of Flames",
    "cwof": "Crimson Witch of Flames",
    "crimson witch": "Crimson Witch of Flames",
    "gilded": "Gilded Dreams",
    "deepwood": "Deepwood Memories",
    "silken moon": "Silken Moon's Serenade",
    "nighttime whispers": "Nighttime Whispers in the Echoing Woods",
    "obsidian": "Obsidian Codex",
    "codex": "Obsidian Codex",
    "marechaussee": "Marechaussee Hunter",
    "noblesse": "Noblesse Oblige",
    "engulfing": "Engulfing Lightning",
    "homa": "Staff of Homa",
    "catch": '"The Catch"',
    "the catch": '"The Catch"',
}


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------


@dataclass
class RetrievalQuery:
    """Structured question. Only ``text`` is required; the rest narrows retrieval."""

    text: str
    character: Optional[str] = None
    role: Optional[str] = None  # one of ROLES
    team: Optional[str] = None
    topic: Optional[str] = None
    conditions: set[str] = field(default_factory=set)
    mentioned_items: list[str] = field(default_factory=list)
    intent: str = "build_recommendation"
    parser: str = "manual"
    parser_note: Optional[str] = None

    def active_conditions(self) -> set[str]:
        """Stated conditions plus those implied by the team."""
        return set(self.conditions) | TEAM_CONDITIONS.get((self.team or "").lower(), set())

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "character": self.character,
            "role": self.role,
            "team": self.team,
            "topic": self.topic,
            "conditions": sorted(self.conditions),
            "mentioned_items": list(self.mentioned_items),
            "intent": self.intent,
            "parser": self.parser,
            "parser_note": self.parser_note,
        }


def profile_label(profile: str) -> str:
    """Label of a guide tab: "main_dps" -> "Main DPS", unknown keys -> "Off Field"."""
    return PROFILE_LABELS.get(profile) or profile.replace("_", " ").title()


def _profile_order(profile: str) -> tuple[int, str]:
    return (PROFILES.index(profile) if profile in PROFILES else len(PROFILES), profile)


def _join(labels: Iterable[str]) -> str:
    labels = list(labels)
    return labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " dan " + labels[-1]


@dataclass(frozen=True)
class CharacterRole:
    """One role of a character in Prydwen's tier list."""

    role: str
    tier: str
    tags: tuple[str, ...] = ()

    @property
    def label(self) -> str:
        """For messages, e.g. "Damage Support (T2, reaction)"."""
        return f"{ROLE_LABELS.get(self.role, self.role)} ({', '.join((self.tier, *self.tags))})"

    def to_dict(self) -> dict[str, Any]:
        return {"role": self.role, "tier": self.tier, "tags": list(self.tags)}


@dataclass
class Chunk:
    chunk_id: int
    character: str
    chunk_index: int
    chunk_type: str
    section_title: Optional[str]
    build_profile: Optional[str]
    team_view: Optional[str]
    content: str
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def condition_tags(self) -> list[str]:
        return list(self.metadata.get("condition_tags") or [])

    @property
    def classification(self) -> Optional[str]:
        return self.metadata.get("classification")

    @property
    def item_names(self) -> list[str]:
        return [item["name"] for item in self.metadata.get("items") or [] if item.get("name")]

    @property
    def label(self) -> str:
        """Short name for notes: "Gilded Dreams (Main DPS)", else the section title."""
        if self.chunk_type == "artifact_recommendation" and self.item_names:
            role = self.metadata.get("role_label")
            return f"{self.item_names[0]} ({role})" if role else self.item_names[0]
        return self.section_title or self.chunk_type


@dataclass
class ScoredChunk:
    chunk: Chunk
    similarity: float = 0.0
    score: float = 0.0
    promoted: bool = False
    reasons: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def adjust(self, delta: float, reason: str) -> None:
        self.score += delta
        self.reasons.append(f"{reason} ({delta:+.2f})")

    def to_dict(self) -> dict[str, Any]:
        chunk = self.chunk
        return {
            "chunk_id": chunk.chunk_id,
            "character": chunk.character,
            "chunk_type": chunk.chunk_type,
            "section_title": chunk.section_title,
            "build_profile": chunk.build_profile,
            "team_view": chunk.team_view,
            "content": chunk.content,
            "similarity": round(self.similarity, 4),
            "score": round(self.score, 4),
            "promoted": self.promoted,
            "reasons": list(self.reasons),
            "notes": list(self.notes),
            "items": chunk.item_names,
            "source_url": chunk.metadata.get("source_url"),
        }


@dataclass
class RuleStep:
    rule_id: str
    outcome: str  # passed | fired | skipped | not_met | stopped
    detail: str

    def __str__(self) -> str:
        return f"[{self.outcome.upper()}] {self.rule_id}: {self.detail}"


@dataclass
class RetrievalResult:
    status: str  # ok | out_of_scope | needs_clarification | invalid_character | data_unavailable | constraint_not_met
    query: RetrievalQuery
    message: Optional[str] = None
    character: Optional[str] = None
    character_match: Optional[dict[str, Any]] = None
    role: Optional[str] = None  # requested role, once V5 accepted it
    character_roles: list[CharacterRole] = field(default_factory=list)  # from the tier list
    build_profiles: list[str] = field(default_factory=list)  # artifact profiles kept by F2
    team_view: Optional[str] = None
    available_profiles: list[str] = field(default_factory=list)
    available_team_views: list[str] = field(default_factory=list)
    chunks: list[ScoredChunk] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    trace: list[RuleStep] = field(default_factory=list)
    used_rules: bool = True

    @property
    def allowed_items(self) -> list[str]:
        """Weapon and artifact names present in the retrieved chunks (for grounding checks)."""
        return sorted({name for scored in self.chunks for name in scored.chunk.item_names})

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "message": self.message,
            "query": self.query.to_dict(),
            "character": self.character,
            "character_match": self.character_match,
            "role": self.role,
            "character_roles": [role.to_dict() for role in self.character_roles],
            "build_profiles": self.build_profiles,
            "team_view": self.team_view,
            "available_profiles": self.available_profiles,
            "available_team_views": self.available_team_views,
            "chunks": [scored.to_dict() for scored in self.chunks],
            "notes": list(self.notes),
            "allowed_items": self.allowed_items,
            "trace": [vars(step) for step in self.trace],
            "used_rules": self.used_rules,
        }


# ---------------------------------------------------------------------------
# Name matching (characters and items)
# ---------------------------------------------------------------------------


def name_words(value: str) -> str:
    """Lowercase words separated by single spaces: "Sky's Unveiling" -> "sky s unveiling"."""
    return " ".join(re.findall(r"[a-z0-9]+", (value or "").casefold()))


@dataclass(frozen=True)
class NameMatch:
    name: str
    method: str  # exact | alias | word | fuzzy
    score: float
    raw: str

    def to_dict(self) -> dict[str, Any]:
        return {"raw": self.raw, "name": self.name, "method": self.method, "score": round(self.score, 3)}


class NameResolver:
    """Match user spellings to catalog names: exact, alias, unique word, or fuzzy."""

    def __init__(
        self,
        names: Iterable[str],
        aliases: Optional[dict[str, str]] = None,
        *,
        min_word_length: Optional[int] = 4,
        fuzzy_cutoff: float = 0.8,
    ) -> None:
        """``min_word_length=None`` turns off matching single words of names."""
        self.names = sorted(set(names))
        self.by_key = {norm_key(name): name for name in self.names if norm_key(name)}
        self.aliases = {
            norm_key(alias): target
            for alias, target in (aliases or {}).items()
            if norm_key(target) in self.by_key
        }
        owners: dict[str, set[str]] = defaultdict(set)
        for name in self.names if min_word_length else ():
            for word in name_words(name).split():
                if len(word) >= min_word_length:
                    owners[word].add(name)
        # Only words that point at exactly one name, e.g. "raiden" but not "kamisato".
        self.words = {word: next(iter(found)) for word, found in owners.items() if len(found) == 1}
        self.fuzzy_cutoff = fuzzy_cutoff
        # Phrases searched in free text, longest first so "raiden shogun" beats "raiden".
        phrases: dict[str, tuple[str, str]] = {}
        for word, name in self.words.items():
            phrases[word] = (name, "word")
        for alias, name in (aliases or {}).items():
            if norm_key(name) in self.by_key and name_words(alias):
                phrases[name_words(alias)] = (name, "alias")
        for name in self.names:
            if name_words(name):
                phrases[name_words(name)] = (name, "exact")
        self._phrases = sorted(phrases.items(), key=lambda item: len(item[0]), reverse=True)

    def resolve(self, raw: Optional[str]) -> Optional[NameMatch]:
        key = norm_key(raw or "")
        if not key:
            return None
        if key in self.by_key:
            return NameMatch(self.by_key[key], "exact", 1.0, raw)
        if key in self.aliases:
            return NameMatch(self.aliases[key], "alias", 1.0, raw)
        if key in self.words:
            return NameMatch(self.words[key], "word", 1.0, raw)
        return self._fuzzy(key, raw)

    def _fuzzy(self, key: str, raw: str, cutoff: Optional[float] = None) -> Optional[NameMatch]:
        targets = {**self.words, **self.aliases, **self.by_key}
        close = difflib.get_close_matches(key, list(targets), n=1, cutoff=cutoff or self.fuzzy_cutoff)
        if not close:
            return None
        ratio = difflib.SequenceMatcher(None, key, close[0]).ratio()
        return NameMatch(targets[close[0]], "fuzzy", ratio, raw)

    def find_all(self, text: str) -> list[NameMatch]:
        """All names mentioned in ``text`` as whole words, in order of appearance."""
        haystack = f" {name_words(text)} "
        found: list[tuple[int, NameMatch]] = []
        seen: set[str] = set()
        for phrase, (name, method) in self._phrases:
            needle = f" {phrase} "
            position = haystack.find(needle)
            if position < 0:
                continue
            # Blank out the match so a shorter phrase inside it is not matched again.
            haystack = haystack[:position] + " " * len(needle) + haystack[position + len(needle):]
            if name not in seen:
                seen.add(name)
                found.append((position, NameMatch(name, method, 1.0, phrase)))
        return [match for _, match in sorted(found, key=lambda pair: pair[0])]

    def find_fuzzy_token(self, tokens: Iterable[str], cutoff: float = 0.85) -> Optional[NameMatch]:
        """First token that is a likely typo of a name, e.g. "arlechino"."""
        for token in tokens:
            if len(token) >= 5:
                match = self._fuzzy(norm_key(token), token, cutoff)
                if match:
                    return match
        return None


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------


class ChunkStore(Protocol):
    def character_names(self) -> list[str]: ...

    def item_names(self) -> list[str]: ...

    def chunks_for(self, character: str) -> list[Chunk]: ...

    def roles_for(self, character: str) -> list[CharacterRole]: ...

    def similarities(self, query_vector: Sequence[float], chunk_ids: Sequence[int]) -> dict[int, float]: ...

    def search_all(self, query_vector: Sequence[float], k: int) -> list[tuple[Chunk, float]]: ...


class Embedder(Protocol):
    def embed_query(self, query: str) -> list[float]: ...


_CHUNK_COLUMNS = """c.chunk_id, ch.name AS character, c.chunk_index, c.chunk_type, c.section_title,
                    c.build_profile, c.build_context_value AS team_view, c.content, c.metadata"""


def _chunk_from_row(row: dict[str, Any]) -> Chunk:
    return Chunk(
        chunk_id=row["chunk_id"],
        character=row["character"],
        chunk_index=row["chunk_index"],
        chunk_type=row["chunk_type"],
        section_title=row["section_title"],
        build_profile=row["build_profile"],
        team_view=row["team_view"],
        content=row["content"],
        metadata=row["metadata"] or {},
    )


class PostgresChunkStore:
    """Chunks of current parser runs that have an embedding for ``model``."""

    def __init__(self, model: Optional[str] = None, connect: Optional[Callable[[], Any]] = None) -> None:
        from kb.db import get_connection
        from kb.embedding import embedding_settings

        self.model = model or embedding_settings()[1]
        self._connect = connect or get_connection
        self._character_names: Optional[list[str]] = None
        self._item_names: Optional[list[str]] = None

    def character_names(self) -> list[str]:
        if self._character_names is None:
            with self._connect() as conn:
                rows = conn.execute("SELECT name FROM characters ORDER BY name").fetchall()
            self._character_names = [row["name"] for row in rows]
        return self._character_names

    def item_names(self) -> list[str]:
        if self._item_names is None:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT name FROM artifacts UNION SELECT name FROM weapons ORDER BY name"
                ).fetchall()
            self._item_names = [row["name"] for row in rows]
        return self._item_names

    def chunks_for(self, character: str) -> list[Chunk]:
        with self._connect() as conn:
            rows = conn.execute(
                f"""SELECT {_CHUNK_COLUMNS}
                    FROM document_chunks c
                    JOIN parser_runs r ON r.parser_run_id = c.parser_run_id AND r.is_current
                    JOIN prydwen_documents d ON d.document_id = r.document_id AND d.include_in_corpus
                    JOIN characters ch ON ch.character_id = c.character_id
                    WHERE ch.name = %s
                      AND EXISTS (SELECT 1 FROM chunk_embeddings e
                                  WHERE e.chunk_id = c.chunk_id AND e.embedding_model = %s)
                    ORDER BY c.chunk_index""",
                (character, self.model),
            ).fetchall()
        return [_chunk_from_row(row) for row in rows]

    def roles_for(self, character: str) -> list[CharacterRole]:
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT cr.role, cr.tier, cr.tags
                   FROM character_roles cr
                   JOIN characters ch ON ch.character_id = cr.character_id
                   WHERE ch.name = %s""",
                (character,),
            ).fetchall()
        roles = [CharacterRole(row["role"], row["tier"], tuple(row["tags"] or ())) for row in rows]
        return sorted(roles, key=lambda r: TIER_ROLES.index(r.role) if r.role in TIER_ROLES else len(TIER_ROLES))

    def similarities(self, query_vector: Sequence[float], chunk_ids: Sequence[int]) -> dict[int, float]:
        from kb.embedding import to_pgvector

        if not chunk_ids:
            return {}
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT chunk_id, 1 - (embedding <=> %s::vector) AS similarity
                   FROM chunk_embeddings
                   WHERE embedding_model = %s AND chunk_id = ANY(%s)""",
                (to_pgvector(query_vector), self.model, list(chunk_ids)),
            ).fetchall()
        return {row["chunk_id"]: float(row["similarity"]) for row in rows}

    def search_all(self, query_vector: Sequence[float], k: int) -> list[tuple[Chunk, float]]:
        from kb.embedding import to_pgvector

        vector = to_pgvector(query_vector)
        with self._connect() as conn:
            rows = conn.execute(
                f"""SELECT {_CHUNK_COLUMNS}, 1 - (e.embedding <=> %s::vector) AS similarity
                    FROM document_chunks c
                    JOIN parser_runs r ON r.parser_run_id = c.parser_run_id AND r.is_current
                    JOIN prydwen_documents d ON d.document_id = r.document_id AND d.include_in_corpus
                    JOIN characters ch ON ch.character_id = c.character_id
                    JOIN chunk_embeddings e ON e.chunk_id = c.chunk_id AND e.embedding_model = %s
                    ORDER BY e.embedding <=> %s::vector
                    LIMIT %s""",
                (vector, self.model, vector, k),
            ).fetchall()
        return [(_chunk_from_row(row), float(row["similarity"])) for row in rows]


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------


@dataclass
class _Context:
    query: RetrievalQuery
    result: RetrievalResult
    store: ChunkStore
    embedder: Embedder
    resolver: NameResolver
    item_resolver: NameResolver
    active: set[str]
    candidates: list[ScoredChunk] = field(default_factory=list)

    def stop(self, status: str, message: str) -> tuple[str, str]:
        self.result.status = status
        self.result.message = message
        return "stopped", message


Outcome = tuple[str, str]


def _labels(tags: Iterable[str], labels: dict[str, str]) -> str:
    return "; ".join(labels.get(tag, tag) for tag in sorted(tags))


def v1_scope(ctx: _Context) -> Outcome:
    if ctx.query.intent == "out_of_scope":
        return ctx.stop(
            "out_of_scope",
            "Di luar cakupan: sistem hanya merekomendasikan build (weapon, artifact, main stat) "
            "dari guide Prydwen; tidak menghitung damage atau menganalisis akun.",
        )
    return "passed", f"Intent: {ctx.query.intent}."


def v2_clarification(ctx: _Context) -> Outcome:
    if not (ctx.query.character or "").strip():
        return ctx.stop("needs_clarification", "Pertanyaan tidak menyebut karakter. Karakter mana yang dimaksud?")
    return "passed", f"Karakter disebut: '{ctx.query.character}'."


def v3_character(ctx: _Context) -> Outcome:
    match = ctx.resolver.resolve(ctx.query.character)
    if match is None:
        return ctx.stop(
            "invalid_character",
            f"Karakter '{ctx.query.character}' tidak ditemukan di katalog Genshin Impact.",
        )
    ctx.result.character = match.name
    ctx.result.character_match = match.to_dict()
    if match.method == "exact":
        return "passed", f"'{match.raw}' -> {match.name} (persis)."
    return "fired", f"'{match.raw}' -> {match.name} ({match.method}, skor {match.score:.2f})."


def v4_data_available(ctx: _Context) -> Outcome:
    chunks = ctx.store.chunks_for(ctx.result.character)
    if not chunks:
        return ctx.stop(
            "data_unavailable",
            f"{ctx.result.character} ada di katalog, tetapi guide build-nya belum ada di basis pengetahuan.",
        )
    ctx.candidates = [ScoredChunk(chunk) for chunk in chunks]
    ctx.result.available_profiles = sorted(
        {c.build_profile for c in chunks if c.chunk_type == "artifact_recommendation" and c.build_profile},
        key=_profile_order,
    )
    ctx.result.build_profiles = list(ctx.result.available_profiles)
    ctx.result.available_team_views = sorted(
        {c.team_view for c in chunks if c.chunk_type == "weapon_ranking" and c.team_view}
    )
    ctx.result.character_roles = ctx.store.roles_for(ctx.result.character)
    return "passed", f"{len(chunks)} chunk tersedia untuk {ctx.result.character} (F1: filter karakter)."


def _tab_roles(profile: str, character_roles: set[str]) -> set[str]:
    """Roles a guide tab is written for.

    "general" covers every role. An on-field tab ("main_dps") is On-Field DPS.
    An off-field tab ("support", "reaction_dps") is the off-field role the
    character has in the tier list: Mavuika's "Support" tab is Damage Support.
    Unknown tab labels get no role.
    """
    if profile == "general":
        return set(TIER_ROLES)
    if ON_FIELD_TAB.search(profile):
        return {"on_field_dps"}
    if OFF_FIELD_TAB.search(profile):
        return (OFF_FIELD_ROLES & character_roles) or set(OFF_FIELD_ROLES)
    return set()


def v5_role(ctx: _Context) -> Outcome:
    wanted = ctx.query.role
    if not wanted:
        return "skipped", "Role tidak disebut."
    members = ROLE_MEMBERS.get(wanted, {wanted})
    label = ROLE_LABELS.get(wanted, wanted)
    character = ctx.result.character
    known = ctx.result.character_roles

    if known:
        matched = [role for role in known if role.role in members]
        if not matched:
            return ctx.stop(
                "constraint_not_met",
                f"Di tier list Prydwen, {character} hanya {_join(r.label for r in known)}; bukan {label}.",
            )
        ctx.result.role = wanted
        return "passed", f"Tier list Prydwen: {character} adalah {_join(r.label for r in matched)}."

    # Not in the tier list (new character, or tier list not synced): use the guide tabs.
    profiles = ctx.result.available_profiles
    specific = [p for p in profiles if p != "general" and _tab_roles(p, set()) & members]
    if specific:
        ctx.result.role = wanted
        return "passed", f"{character} tidak ada di tier list; guide punya profil {_join(map(profile_label, specific))}."
    if not profiles or "general" in profiles:
        ctx.result.role = wanted
        ctx.result.notes.append(
            f"Role {label} untuk {character} tidak bisa diverifikasi: karakter tidak ada di tier list Prydwen "
            "dan guide-nya tidak memisahkan build per role."
        )
        return "not_met", f"{character} tidak ada di tier list; role {label} tidak bisa diverifikasi."
    return ctx.stop(
        "constraint_not_met",
        f"Guide {character} tidak punya profil untuk {label}; "
        f"profil yang tersedia: {_join(map(profile_label, profiles))}.",
    )


def f2_role(ctx: _Context) -> Outcome:
    wanted = ctx.result.role
    profiles = ctx.result.available_profiles
    character = ctx.result.character
    if not wanted:
        if len(profiles) > 1:
            ctx.result.notes.append(
                f"{character} punya beberapa profil artifact ({', '.join(map(profile_label, profiles))}); "
                "role tidak disebut, jadi semuanya dipakai."
            )
        return "skipped", "Role tidak disebut; semua profil artifact dipakai."
    if not profiles:
        return "skipped", "Guide tidak punya profil artifact."

    members = ROLE_MEMBERS.get(wanted, {wanted})
    have = {role.role for role in ctx.result.character_roles}
    target = (members & have) or members
    # "furina support" -> "Damage Support", the role she actually has.
    label = ROLE_LABELS[next(iter(target))] if len(target) == 1 else ROLE_LABELS.get(wanted, wanted)
    keep = [p for p in profiles if _tab_roles(p, have) & target]
    if not keep:
        ctx.result.notes.append(
            f"Guide {character} tidak punya profil artifact untuk {label}; "
            f"semua profil ({', '.join(map(profile_label, profiles))}) dipakai."
        )
        return "not_met", f"Tidak ada profil artifact untuk {label}; semua profil dipakai."

    ctx.result.build_profiles = keep
    if keep == ["general"]:
        ctx.result.notes.append(
            f"Guide {character} tidak memisahkan build per role; profil General dipakai untuk {label}."
        )
    before = len(ctx.candidates)
    ctx.candidates = [
        scored for scored in ctx.candidates
        if scored.chunk.chunk_type != "artifact_recommendation"
        or not scored.chunk.build_profile
        or scored.chunk.build_profile in keep
    ]
    dropped = before - len(ctx.candidates)
    kept = _join(map(profile_label, keep))
    if not dropped:
        return "passed", f"Profil {kept} dipakai untuk {label}; tidak ada profil lain."
    return "fired", f"Profil {kept} dipakai untuk {label}; {dropped} chunk artifact profil lain dibuang."


def _team_matches(team: str, view: str) -> bool:
    team_key = norm_key(team).removesuffix("team")
    view_key = norm_key(view).removesuffix("team")
    return bool(team_key) and (team_key in view_key or view_key in team_key)


def f3_team(ctx: _Context) -> Outcome:
    views = ctx.result.available_team_views
    if not views:
        return "skipped", "Tabel weapon tidak dibedakan per tim."
    team = ctx.query.team
    if not team:
        ctx.result.notes.append(f"Ranking weapon dibedakan per tim: {', '.join(views)}. Tim tidak disebut, jadi semua tabel dipakai.")
        return "skipped", "Tim tidak disebut; semua tabel weapon dipakai."
    matching = [view for view in views if _team_matches(team, view)]
    if not matching:
        ctx.result.notes.append(
            f"Tidak ada tabel weapon khusus tim {team}; tabel yang tersedia: {', '.join(views)}."
        )
        return "not_met", f"Tidak ada tabel weapon untuk tim '{team}'; semua tabel dipakai."
    ctx.result.team_view = matching[0]
    before = len(ctx.candidates)
    ctx.candidates = [
        scored for scored in ctx.candidates
        if scored.chunk.chunk_type != "weapon_ranking"
        or not scored.chunk.team_view
        or scored.chunk.team_view in matching
    ]
    return "fired", f"Tabel weapon '{matching[0]}' dipakai; {before - len(ctx.candidates)} tabel tim lain dibuang."


def rank_by_vector(ctx: _Context) -> Outcome:
    vector = ctx.embedder.embed_query(ctx.query.text)
    similarities = ctx.store.similarities(vector, [s.chunk.chunk_id for s in ctx.candidates])
    for scored in ctx.candidates:
        scored.similarity = similarities.get(scored.chunk.chunk_id, 0.0)
        scored.score = scored.similarity
    return "passed", f"{len(ctx.candidates)} kandidat diberi skor cosine similarity dari pgvector."


def f4_topic(ctx: _Context) -> Outcome:
    fired = []
    topic = ctx.query.topic
    if topic in TOPIC_CHUNK_TYPES:
        boosted = [s for s in ctx.candidates if s.chunk.chunk_type in TOPIC_CHUNK_TYPES[topic]]
        for scored in boosted:
            scored.adjust(TOPIC_BOOST, f"F4 topik {topic}")
        fired.append(f"{len(boosted)} chunk bertopik {topic} dinaikkan")
    items = {match.name for name in ctx.query.mentioned_items if (match := ctx.item_resolver.resolve(name))}
    if items:
        boosted = [s for s in ctx.candidates if items & set(s.chunk.item_names)]
        for scored in boosted:
            scored.adjust(ITEM_BOOST, f"F4 menyebut {', '.join(sorted(items & set(scored.chunk.item_names)))}")
        fired.append(f"{len(boosted)} chunk yang memuat {', '.join(sorted(items))} dinaikkan")
    if not fired:
        return "skipped", "Topik dan item tidak disebut."
    return "fired", "; ".join(fired) + "."


def _requirements(scored: ScoredChunk) -> set[str]:
    return set(scored.chunk.condition_tags) & set(REQUIREMENT_LABELS)


def _conflicts(scored: ScoredChunk, active: set[str]) -> set[str]:
    return {tag for tag in _requirements(scored) if CONFLICTS.get(tag) in active}


def c1_promote(ctx: _Context) -> Outcome:
    if not ctx.active:
        return "skipped", "Pengguna tidak menyebut kondisi."
    promoted = []
    for scored in ctx.candidates:
        met = _requirements(scored) & ctx.active
        if met and not _conflicts(scored, ctx.active):
            scored.promoted = True
            scored.adjust(PROMOTE_BOOST, f"C1 syarat terpenuhi: {', '.join(sorted(met))}")
            promoted.append(f"{scored.chunk.label} ({', '.join(sorted(met))})")
    if not promoted:
        return "passed", f"Tidak ada chunk dengan syarat {', '.join(sorted(ctx.active))}."
    return "fired", f"Dipromosikan: {'; '.join(promoted)}."


def _unmet(scored: ScoredChunk, active: set[str]) -> tuple[set[str], set[str]]:
    """(reaction tags, situation tags) the user has not stated.

    Reaction tags are alternatives, so they count as unmet only when none is met.
    Default-true tags (CONFLICTS keys) are never unmet; C4 handles their contradiction.
    """
    requirements = _requirements(scored)
    reactions = requirements & REACTION_TAGS
    situations = requirements - REACTION_TAGS - set(CONFLICTS)
    return (set() if reactions & active else reactions), situations - active


def c2_unmet(ctx: _Context) -> Outcome:
    noted = []
    for scored in ctx.candidates:
        reactions, situations = _unmet(scored, ctx.active)
        caveats = set(scored.chunk.condition_tags) & set(CAVEAT_LABELS)
        if reactions or situations:
            parts = [" atau ".join(REQUIREMENT_LABELS[tag] for tag in sorted(reactions))] if reactions else []
            parts += [REQUIREMENT_LABELS[tag] for tag in sorted(situations)]
            scored.notes.append(f"{scored.chunk.label}: hanya jika {' dan '.join(parts)}.")
            noted.append(scored.chunk.label)
            if not scored.promoted and scored.chunk.classification != "primary":
                scored.adjust(-UNMET_PENALTY, "C2 syarat tidak disebut")
        if caveats:
            scored.notes.append(f"{scored.chunk.label}: {_labels(caveats, CAVEAT_LABELS)}.")
    if not noted:
        return "skipped", "Tidak ada syarat yang belum terpenuhi."
    return "fired", f"Catatan syarat ditambahkan untuk: {', '.join(noted)}."


def c3_budget(ctx: _Context) -> Outcome:
    if not ctx.active & BUDGET_CONDITIONS:
        return "skipped", "F2P / early game tidak disebut."
    listed = []
    for scored in ctx.candidates:
        if scored.chunk.chunk_type != "weapon_ranking":
            continue
        budget = list(dict.fromkeys(  # a weapon can be listed twice (e.g. 100% and 50% uptime)
            f"{item['name']}" + (f" (R{item['refinement']})" if item.get("refinement") else "")
            for item in scored.chunk.metadata.get("items") or []
            if item.get("is_budget_friendly")
        ))
        if budget:
            scored.notes.append(f"Opsi ramah F2P di {scored.chunk.label}: {', '.join(budget)}.")
            listed.append(scored.chunk.label)
    if not listed:
        ctx.result.notes.append("Tidak ada weapon yang ditandai ramah F2P di guide ini.")
        return "not_met", "Tidak ada weapon ramah F2P di tabel weapon."
    return "fired", f"Weapon ramah F2P ditandai di: {', '.join(listed)}."


def c4_conflict(ctx: _Context) -> Outcome:
    demoted = []
    for scored in ctx.candidates:
        conflicts = _conflicts(scored, ctx.active)
        if conflicts:
            stated = {CONFLICTS[tag] for tag in conflicts}
            scored.adjust(-CONFLICT_PENALTY, "C4 bertentangan dengan kondisi pengguna")
            scored.notes.append(
                f"Kurang cocok: {scored.chunk.label} disarankan hanya jika {_labels(conflicts, REQUIREMENT_LABELS)}, "
                f"sedangkan pengguna menyebut {_labels(stated, CONDITION_LABELS)}."
            )
            demoted.append(scored.chunk.label)
    if not demoted:
        return "skipped", "Tidak ada chunk yang bertentangan dengan kondisi pengguna."
    return "fired", f"Diturunkan: {', '.join(demoted)}."


@dataclass(frozen=True)
class Rule:
    rule_id: str
    apply: Callable[[_Context], Outcome]


RULES: tuple[Rule, ...] = (
    Rule("V1_SCOPE", v1_scope),
    Rule("V2_CLARIFICATION", v2_clarification),
    Rule("V3_CHARACTER", v3_character),
    Rule("V4_DATA_AVAILABLE", v4_data_available),
    Rule("V5_ROLE", v5_role),
    Rule("F2_ROLE_FILTER", f2_role),
    Rule("F3_TEAM_FILTER", f3_team),
    Rule("PGVECTOR", rank_by_vector),
    Rule("F4_TOPIC_PRIORITY", f4_topic),
    Rule("C1_CONDITION_MET", c1_promote),
    Rule("C2_CONDITION_UNMET", c2_unmet),
    Rule("C3_BUDGET", c3_budget),
    Rule("C4_CONDITION_CONFLICT", c4_conflict),
)


# ---------------------------------------------------------------------------
# Retriever
# ---------------------------------------------------------------------------


class Retriever:
    def __init__(self, store: ChunkStore, embedder: Embedder, *, k: int = DEFAULT_K) -> None:
        self.store = store
        self.embedder = embedder
        self.k = k
        self._resolver: Optional[NameResolver] = None
        self._item_resolver: Optional[NameResolver] = None

    @property
    def resolver(self) -> NameResolver:
        if self._resolver is None:
            self._resolver = NameResolver(self.store.character_names(), CHARACTER_ALIASES)
        return self._resolver

    @property
    def item_resolver(self) -> NameResolver:
        if self._item_resolver is None:
            self._item_resolver = NameResolver(self.store.item_names(), ITEM_ALIASES, min_word_length=None)
        return self._item_resolver

    def retrieve(self, query: RetrievalQuery, *, use_rules: bool = True, k: Optional[int] = None) -> RetrievalResult:
        k = k or self.k
        if not use_rules:
            return self._plain(query, k)
        ctx = _Context(
            query=query,
            result=RetrievalResult(status="ok", query=query),
            store=self.store,
            embedder=self.embedder,
            resolver=self.resolver,
            item_resolver=self.item_resolver,
            active=query.active_conditions(),
        )
        for rule in RULES:
            outcome, detail = rule.apply(ctx)
            ctx.result.trace.append(RuleStep(rule.rule_id, outcome, detail))
            if outcome == "stopped":
                return ctx.result
        ranked = sorted(ctx.candidates, key=lambda s: (-s.score, s.chunk.chunk_index))
        ctx.result.chunks = ranked[:k]
        ctx.result.trace.append(
            RuleStep("TOP_K", "passed", f"{len(ctx.result.chunks)} dari {len(ranked)} chunk dipilih (k={k}).")
        )
        return ctx.result

    def _plain(self, query: RetrievalQuery, k: int) -> RetrievalResult:
        """Baseline: pgvector top-k over every chunk, no rules."""
        vector = self.embedder.embed_query(query.text)
        hits = self.store.search_all(vector, k)
        result = RetrievalResult(status="ok", query=query, used_rules=False)
        result.chunks = [ScoredChunk(chunk, similarity, similarity) for chunk, similarity in hits]
        result.trace.append(RuleStep("PGVECTOR", "passed", f"Top-{k} cosine similarity tanpa aturan."))
        return result
