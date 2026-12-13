"""Augmentation and generation: a ``RetrievalResult`` becomes a grounded answer.

  build_messages(result)   Augmentation: system rules, the question as parsed,
                           and the retrieved chunks with their rule notes.
  check_grounding(...)     After generation: every weapon, artifact set,
                           character and link in the answer must come from
                           the context; rank order and stated conditions are
                           enforced strictly by default (configurable).
  fallback_answer(result)  An answer built from the chunks without the LLM,
                           ordered strictly by Prydwen rank, used when Groq
                           fails or the answer is not grounded.
  AnswerGenerator          Groq call + grounding check + fallback.
  RAGPipeline              question -> query parser -> retrieval -> answer.

Retrieval statuses other than "ok" (out of scope, unknown character, role
not in the tier list, ...) are answered with the rule's message; the LLM is
not called for them.
"""

from __future__ import annotations

import re
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

from kb.groq import GroqClient, GroqError
from kb.retrieval import (
    CONDITION_LABELS,
    ROLE_LABELS,
    RetrievalQuery,
    RetrievalResult,
    ScoredChunk,
    profile_label,
)

SOURCE_NAME = "Prydwen"
TOPIC_LABELS = {"weapon": "senjata", "artifact": "set artefak", "main_stats": "main stat dan prioritas stat"}
INTENT_HINTS = {
    "check_item_eligibility": (
        "Pengguna bertanya apakah item tertentu cocok. Jawab ya atau tidak menurut konteks, "
        "beserta syaratnya. Kalau item itu tidak ada di konteks, katakan guide tidak merekomendasikannya."
    ),
    "compare_profiles": "Pengguna membandingkan role/profil build. Bandingkan profil yang ada di konteks.",
}
# Words that show a chunk's condition is stated in the answer (see check_grounding).
CONDITION_KEYWORDS = {
    "lunar": ("lunar",),
    "hyperbloom": ("hyperbloom",),
    "aggravate": ("aggravate",),
    "burning": ("burning",),
    "vape_melt": ("vape", "melt"),
    "non_multiplicative": ("overload", "multiplicative", "multiplikatif"),
    "sole_electro": ("electro",),
    "deepwood_covered": ("deepwood",),
    "no_other_holder": ("deepwood", "pemegang", "rekan", "teman"),
    "sacrificial_jade": ("sacrificial jade",),
}

SYSTEM_PROMPT = """Kamu adalah Arcanum, asisten rekomendasi build karakter Genshin Impact.
Kamu menjawab HANYA dari KONTEKS: potongan guide Prydwen yang sudah dipilih oleh sistem retrieval.

Aturan:
1. Sebut hanya senjata, set artefak, stat, dan karakter yang tertulis di KONTEKS. Jangan memakai pengetahuanmu sendiri tentang game, walaupun kamu yakin.
2. Untuk pertanyaan rekomendasi, sebutkan beberapa pilihan (paling banyak 5 per tabel atau profil) sesuai urutan peringkat guide, peringkat 1 lebih dulu. Tulis refinement persis seperti di konteks (R1, R5).
   Alasan, efek, dan syarat hanya boleh diambil dari teks konteks. Kalau konteks tidak memberi alasan untuk suatu item, sebut item itu tanpa alasan dan tanpa keterangan bahwa alasannya tidak ada; jangan menjelaskan efek senjata atau set dari pengetahuanmu.
   Kalau pengguna menyebut F2P atau budget, utamakan item yang ditandai "ramah F2P" di catatan dan katakan bahwa itu opsi F2P menurut guide.
3. Baris "Catatan" berasal dari aturan sistem. Kalau kamu menyebut item yang punya catatan, sampaikan syaratnya ("hanya jika ...") atau peringatannya ("kurang cocok ...").
4. Fokus pada yang ditanyakan. Kalau topiknya senjata, bahas senjata; jangan menjabarkan seluruh build.
5. Kalau konteks tidak menjawab pertanyaan, katakan bahwa guide tidak membahasnya. Jangan menebak.
6. Jangan menulis URL atau daftar sumber; sumber ditampilkan terpisah oleh aplikasi.
7. Jawab dalam Bahasa Indonesia yang ringkas, langsung ke inti tanpa basa-basi, sebagai teks biasa: tanpa Markdown (tanpa **, #, atau tabel). Daftar boleh memakai "- " di awal baris. Nama item tetap dalam bahasa Inggris seperti di konteks."""


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Source:
    title: str
    source: str
    url: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {"title": self.title, "source": self.source, "url": self.url}


@dataclass
class GroundingReport:
    unknown_items: list[str] = field(default_factory=list)
    unknown_characters: list[str] = field(default_factory=list)
    unknown_urls: list[str] = field(default_factory=list)
    rank_violations: list[str] = field(default_factory=list)
    missing_conditions: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    strict_rank: bool = True
    strict_conditions: bool = True

    @property
    def passed(self) -> bool:
        if self.unknown_items or self.unknown_characters or self.unknown_urls:
            return False
        if self.strict_rank and self.rank_violations:
            return False
        if self.strict_conditions and self.missing_conditions:
            return False
        return True

    @property
    def issues(self) -> list[str]:
        issues = []
        if self.unknown_items:
            issues.append(f"item di luar konteks: {', '.join(self.unknown_items)}")
        if self.unknown_characters:
            issues.append(f"karakter di luar konteks: {', '.join(self.unknown_characters)}")
        if self.unknown_urls:
            issues.append(f"URL di luar sumber: {', '.join(self.unknown_urls)}")
        if self.strict_rank and self.rank_violations:
            issues.append(f"urutan ranking Prydwen tidak terjaga: {'; '.join(self.rank_violations)}")
        if self.strict_conditions and self.missing_conditions:
            issues.append(f"syarat penggunaan tidak disampaikan: {'; '.join(self.missing_conditions)}")
        return issues

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "unknown_items": self.unknown_items,
            "unknown_characters": self.unknown_characters,
            "unknown_urls": self.unknown_urls,
            "rank_violations": self.rank_violations,
            "missing_conditions": self.missing_conditions,
            "warnings": self.warnings,
        }


@dataclass
class Answer:
    answer: str
    sources: list[Source]
    retrieval: RetrievalResult
    mode: str  # llm | fallback | rule
    fallback_reason: Optional[str] = None
    grounding: Optional[GroundingReport] = None
    timings_ms: dict[str, float] = field(default_factory=dict)

    @property
    def status(self) -> str:
        return self.retrieval.status

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "answer": self.answer,
            "sources": [source.to_dict() for source in self.sources],
            "mode": self.mode,
            "fallback_reason": self.fallback_reason,
            "grounding": self.grounding.to_dict() if self.grounding else None,
            "timings_ms": self.timings_ms,
            "retrieval": self.retrieval.to_dict(),
        }


# ---------------------------------------------------------------------------
# Augmentation
# ---------------------------------------------------------------------------


def _body(content: str) -> str:
    """Chunk text without its "Character: ... | Section: ..." header line."""
    lines = content.strip().splitlines()
    if lines and lines[0].startswith("Character:"):
        lines = lines[1:]
    return "\n".join(lines).strip()


def _question_info(result: RetrievalResult) -> list[str]:
    query = result.query
    info = [f"- Karakter: {result.character}"]
    info.append(f"- Role yang ditanyakan: {ROLE_LABELS.get(result.role, result.role) if result.role else 'tidak disebut'}")
    if result.character_roles:
        info.append(f"- Role di tier list Prydwen: {', '.join(role.label for role in result.character_roles)}")
    if result.build_profiles:
        info.append(f"- Profil artefak di konteks: {', '.join(map(profile_label, result.build_profiles))}")
    if result.team_view:
        info.append(f"- Tim: {result.team_view} (tabel senjata khusus tim ini)")
    elif query.team:
        info.append(f"- Tim: {query.team}")
    conditions = sorted(query.active_conditions())
    if conditions:
        info.append(f"- Kondisi pengguna: {'; '.join(CONDITION_LABELS.get(c, c) for c in conditions)}")
    if query.topic:
        info.append(f"- Topik: {TOPIC_LABELS.get(query.topic, query.topic)}")
    if query.mentioned_items:
        info.append(f"- Item yang disebut pengguna: {', '.join(query.mentioned_items)}")
    if query.intent in INTENT_HINTS:
        info.append(f"- Jenis pertanyaan: {INTENT_HINTS[query.intent]}")
    return info


def _context_block(number: int, scored: ScoredChunk) -> str:
    chunk = scored.chunk
    lines = [f"[{number}] {chunk.section_title or chunk.chunk_type}", _body(chunk.content)]
    lines += [f"Catatan: {note}" for note in scored.notes]
    return "\n".join(lines)


def build_context(result: RetrievalResult) -> str:
    """The user message: question, what was understood, notes, and numbered chunks."""
    parts = [f"PERTANYAAN:\n{result.query.text}", "INFO PERTANYAAN:\n" + "\n".join(_question_info(result))]
    if result.notes:
        parts.append("CATATAN UMUM:\n" + "\n".join(f"- {note}" for note in result.notes))
    blocks = [_context_block(number, scored) for number, scored in enumerate(result.chunks, start=1)]
    parts.append("KONTEKS (urut dari yang paling relevan):\n\n" + "\n\n".join(blocks))
    return "\n\n".join(parts)


def build_messages(result: RetrievalResult) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": build_context(result)},
    ]


def sources_for(result: RetrievalResult) -> list[Source]:
    """One source per retrieved chunk, in rank order, without duplicates."""
    seen: dict[tuple[str, Optional[str]], Source] = {}
    for scored in result.chunks:
        chunk = scored.chunk
        title = f"{chunk.character} - {chunk.section_title or chunk.chunk_type}"
        source = Source(title, SOURCE_NAME, chunk.metadata.get("source_url"))
        seen.setdefault((source.title, source.url), source)
    return list(seen.values())


def plain_text(text: str) -> str:
    """Remove Markdown the frontend would show literally: **bold**, __bold__, # headings, "* " bullets."""
    text = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), text)
    text = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", text)
    text = re.sub(r"(?m)^(\s*)[*•]\s+", r"\1- ", text)
    text = re.sub(r"[ \t]+$", "", text, flags=re.M)
    return text.strip()


# ---------------------------------------------------------------------------
# Grounding check
# ---------------------------------------------------------------------------


def _pattern(name: str) -> re.Pattern[str]:
    """Whole-name match. Single words and character names must match case too ("Rust", "Mona")."""
    clean = name.strip().strip('"')
    flags = re.IGNORECASE if " " in clean else 0
    return re.compile(rf"(?<![\w'-]){re.escape(clean)}(?![\w'-])", flags)


def _spans(text: str, name: str) -> list[tuple[int, int]]:
    return [match.span() for match in _pattern(name).finditer(text)]


def mentions(text: str, name: str) -> bool:
    """``name`` appears in ``text`` as a whole name (same matching as the grounding check)."""
    return bool(_spans(text, name))


def _mask(text: str, spans: Iterable[tuple[int, int]]) -> str:
    chars = list(text)
    for start, end in spans:
        chars[start:end] = " " * (end - start)
    return "".join(chars)


def _first_position(text: str, name: str) -> Optional[int]:
    spans = _spans(text, name)
    return spans[0][0] if spans else None


def check_grounding(
    answer: str,
    result: RetrievalResult,
    item_names: Iterable[str] = (),
    character_names: Iterable[str] = (),
    *,
    strict_rank: bool = True,
    strict_conditions: bool = True,
) -> GroundingReport:
    """Verify names, links, Prydwen rank order, and conditions against the retrieved context.

    An item counts as grounded when it is in a chunk's metadata or written in
    a chunk's text or notes. Items are searched longest name first, and names
    already found are masked, so "Deathmatch" inside a longer name is not
    counted twice.

    By default ``strict_rank`` and ``strict_conditions`` are enabled so that
    Prydwen rank inversions (weapons and artifacts) or omitted artifact
    conditions fail grounding and trigger deterministic fallback.
    """
    report = GroundingReport(strict_rank=strict_rank, strict_conditions=strict_conditions)
    context = "\n".join(
        [scored.chunk.content for scored in result.chunks]
        + [note for scored in result.chunks for note in scored.notes]
        + list(result.notes)
    )
    item_names = sorted(set(item_names) | set(result.allowed_items), key=len, reverse=True)
    grounded = set(result.allowed_items) | {name for name in item_names if _spans(context, name)}

    masked = answer
    for name in item_names:
        spans = _spans(masked, name)
        if not spans:
            continue
        if name not in grounded:
            report.unknown_items.append(name.strip('"'))
        masked = _mask(masked, spans)

    for name in sorted(set(character_names), key=len, reverse=True):
        spans = _spans(masked, name)
        if spans and name != result.character and not _spans(context, name):
            report.unknown_characters.append(name)
        masked = _mask(masked, spans)

    allowed_urls = {scored.chunk.metadata.get("source_url") for scored in result.chunks}
    for url in re.findall(r"https?://[^\s)\]>\"']+", answer):
        url = url.rstrip(".,;:")
        if url not in allowed_urls:
            report.unknown_urls.append(url)

    rank_issues = _rank_warnings(answer, result) + _artifact_rank_warnings(answer, result)
    condition_issues = _condition_warnings(answer, result)

    if strict_rank:
        report.rank_violations = rank_issues
    else:
        report.warnings.extend(rank_issues)

    if strict_conditions:
        report.missing_conditions = condition_issues
    else:
        report.warnings.extend(condition_issues)

    report.unknown_items.sort()
    report.unknown_characters.sort()
    return report


def _rank_warnings(answer: str, result: RetrievalResult) -> list[str]:
    warnings = []
    for scored in result.chunks:
        if scored.chunk.chunk_type != "weapon_ranking":
            continue
        best: dict[str, int] = {}
        for item in scored.chunk.metadata.get("items") or []:
            if item.get("name") and item.get("rank") is not None:
                best[item["name"]] = min(item["rank"], best.get(item["name"], item["rank"]))
        mentioned = sorted(
            (position, rank, name.strip('"'))
            for name, rank in best.items()
            if (position := _first_position(answer, name)) is not None
        )
        for (_, rank_a, name_a), (_, rank_b, name_b) in zip(mentioned, mentioned[1:]):
            if rank_a > rank_b:
                warnings.append(
                    f"Urutan {scored.chunk.section_title}: {name_a} (#{rank_a}) disebut sebelum {name_b} (#{rank_b})."
                )
    return warnings


def _artifact_rank_warnings(answer: str, result: RetrievalResult) -> list[str]:
    """Check Prydwen artifact priority order within each build_profile (unless a chunk was C1-promoted)."""
    by_profile: dict[str, list[ScoredChunk]] = defaultdict(list)
    for scored in result.chunks:
        if scored.chunk.chunk_type == "artifact_recommendation":
            profile = scored.chunk.build_profile or "general"
            by_profile[profile].append(scored)

    warnings = []
    for profile, group in by_profile.items():
        if len(group) < 2 or any(s.promoted for s in group):
            continue
        best: dict[str, int] = {}
        for scored in group:
            rank = scored.chunk.metadata.get("rank")
            if rank is None or not scored.chunk.item_names:
                continue
            name = scored.chunk.item_names[0]
            best[name] = min(int(rank), best.get(name, int(rank)))
        mentioned = sorted(
            (position, rank, name.strip('"'))
            for name, rank in best.items()
            if (position := _first_position(answer, name)) is not None
        )
        for (_, rank_a, name_a), (_, rank_b, name_b) in zip(mentioned, mentioned[1:]):
            if rank_a > rank_b:
                warnings.append(
                    f"Urutan Artifact ({profile_label(profile)}): {name_a} (#{rank_a}) disebut sebelum {name_b} (#{rank_b})."
                )
    return warnings


def _condition_warnings(answer: str, result: RetrievalResult) -> list[str]:
    lower = answer.casefold()
    warnings = []
    for scored in result.chunks:
        chunk = scored.chunk
        tags = [tag for tag in chunk.condition_tags if tag in CONDITION_KEYWORDS]
        if not scored.notes or not tags or chunk.chunk_type != "artifact_recommendation":
            continue
        if not any(_spans(answer, name) for name in chunk.item_names):
            continue
        keywords = [word for tag in tags for word in CONDITION_KEYWORDS[tag]]
        if not any(word in lower for word in keywords):
            warnings.append(f"Syarat untuk {chunk.label} tidak disebut ({', '.join(tags)}).")
    return warnings


# ---------------------------------------------------------------------------
# Fallback answer (no LLM)
# ---------------------------------------------------------------------------


def _order_chunks_by_prydwen_rank(chunks: list[ScoredChunk]) -> list[ScoredChunk]:
    """Keep chunk-type/profile grouping while sorting artifacts strictly by Prydwen rank."""
    artifact_groups: dict[str, list[ScoredChunk]] = defaultdict(list)
    for scored in chunks:
        if scored.chunk.chunk_type == "artifact_recommendation":
            key = scored.chunk.build_profile or "general"
            artifact_groups[key].append(scored)

    for key, group in artifact_groups.items():
        group.sort(
            key=lambda s: (
                0 if s.promoted else 1,
                int(s.chunk.metadata["rank"]) if s.chunk.metadata.get("rank") is not None else 999,
                s.chunk.chunk_index,
            )
        )

    ordered: list[ScoredChunk] = []
    emitted_profiles: set[str] = set()
    for scored in chunks:
        if scored.chunk.chunk_type == "artifact_recommendation":
            key = scored.chunk.build_profile or "general"
            if key not in emitted_profiles:
                ordered.extend(artifact_groups[key])
                emitted_profiles.add(key)
        else:
            ordered.append(scored)
    return ordered


def fallback_answer(result: RetrievalResult) -> str:
    """The retrieved chunks as a plain list, quoting the guide text in Prydwen rank order."""
    role = f" sebagai {ROLE_LABELS.get(result.role, result.role)}" if result.role else ""
    lines = [f"Ringkasan guide Prydwen untuk {result.character}{role} (teks asli guide):"]
    for scored in _order_chunks_by_prydwen_rank(result.chunks):
        chunk = scored.chunk
        title = f"Set artefak {chunk.label}" if chunk.chunk_type == "artifact_recommendation" else chunk.section_title
        lines.append("")
        lines.append(f"- {title}:")
        body = _body(chunk.content)
        if chunk.chunk_type == "artifact_recommendation":
            body = "\n".join(body.splitlines()[1:]) or body  # drop "X - option #n of m" line
        lines += [f"  {line}" for line in body.splitlines() if line.strip()]
        lines += [f"  Catatan: {note}" for note in scored.notes]
    if result.notes:
        lines.append("")
        lines += [f"Catatan: {note}" for note in result.notes]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------


class AnswerGenerator:
    """Write the answer with Groq, check it, and fall back to the chunks if needed."""

    def __init__(
        self,
        client: Optional[GroqClient] = None,
        *,
        item_names: Iterable[str] = (),
        character_names: Iterable[str] = (),
        temperature: float = 0.2,
        max_tokens: int = 2048,
        strict_rank: bool = True,
        strict_conditions: bool = True,
    ) -> None:
        self.client = client or GroqClient(timeout=60)
        self.item_names = list(item_names)
        self.character_names = list(character_names)
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.strict_rank = strict_rank
        self.strict_conditions = strict_conditions

    def generate(self, result: RetrievalResult) -> Answer:
        if result.status != "ok":
            return Answer(result.message or "Pertanyaan tidak dapat diproses.", [], result, mode="rule")
        if not result.chunks:
            return Answer(f"Guide {result.character} tidak memuat informasi untuk pertanyaan ini.", [], result, mode="rule")

        sources = sources_for(result)
        started = time.perf_counter()
        try:
            text = plain_text(
                self.client.chat(build_messages(result), temperature=self.temperature, max_tokens=self.max_tokens)
            )
        except GroqError as exc:
            answer = Answer(fallback_answer(result), sources, result, mode="fallback", fallback_reason=str(exc))
        else:
            grounding = check_grounding(
                text,
                result,
                self.item_names,
                self.character_names,
                strict_rank=self.strict_rank,
                strict_conditions=self.strict_conditions,
            )
            if grounding.passed:
                answer = Answer(text, sources, result, mode="llm", grounding=grounding)
            else:
                answer = Answer(
                    fallback_answer(result), sources, result, mode="fallback",
                    fallback_reason="Jawaban LLM tidak lolos cek grounding: " + "; ".join(grounding.issues) + ".",
                    grounding=grounding,
                )
        answer.timings_ms["generation"] = round((time.perf_counter() - started) * 1000, 1)
        return answer


class RAGPipeline:
    """Question -> RetrievalQuery -> RetrievalResult -> Answer. This is what /chat calls."""

    def __init__(self, parse: Callable[[str], RetrievalQuery], retriever: Any, generator: AnswerGenerator) -> None:
        self.parse = parse
        self.retriever = retriever
        self.generator = generator

    @classmethod
    def from_env(cls, *, parser: str = "auto", k: Optional[int] = None) -> "RAGPipeline":
        """PostgreSQL + Ollama retrieval and Groq generation, configured from .env.

        ``parser``: "groq", "offline", or "auto" (Groq when GROQ_API_KEY is set).
        """
        from kb.embedding import OllamaEmbedder
        from kb.query_parser import GroqQueryParser, parse_query_offline
        from kb.retrieval import DEFAULT_K, PostgresChunkStore, Retriever

        store = PostgresChunkStore()
        retriever = Retriever(store, OllamaEmbedder(), k=k or DEFAULT_K)
        groq = GroqQueryParser(retriever.resolver, retriever.item_resolver)
        if parser == "groq" or (parser == "auto" and groq.api_key):
            parse = groq.parse
        else:
            def parse(text: str) -> RetrievalQuery:
                return parse_query_offline(text, retriever.resolver, retriever.item_resolver)
        generator = AnswerGenerator(item_names=store.item_names(), character_names=store.character_names())
        return cls(parse, retriever, generator)

    def ask(self, text: str) -> Answer:
        started = time.perf_counter()
        query = self.parse(text)
        parsed = time.perf_counter()
        result = self.retriever.retrieve(query)
        retrieved = time.perf_counter()
        answer = self.generator.generate(result)
        answer.timings_ms.update({
            "parse": round((parsed - started) * 1000, 1),
            "retrieval": round((retrieved - parsed) * 1000, 1),
            "total": round((time.perf_counter() - started) * 1000, 1),
        })
        return answer
