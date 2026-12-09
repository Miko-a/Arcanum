"""Post-generation Grounding Validator and Deterministic Fallback (Baseline Section 9)."""

from __future__ import annotations

import re
from typing import Iterable

from .schemas import GroundingReport, RecommendationItem, RetrievedChunk, StructuredRetrievalQuery

DEFAULT_KNOWN_ITEMS = [
    # Common Genshin weapons & artifacts to catch hallucinations even without external catalog
    "Engulfing Lightning",
    "Staff of Homa",
    "The Catch",
    "Favonius Lance",
    "Primordial Jade Winged-Spear",
    "Skyward Spine",
    "Deathmatch",
    "Dragon's Bane",
    "Splendor of Tranquil Waters",
    "Favonius Sword",
    "Festering Desire",
    "Key of Khaj-Nisut",
    "Crimson Moon's Semblance",
    "White Tassel",
    "Emblem of Severed Fate",
    "Gilded Dreams",
    "Flower of Paradise Lost",
    "Deepwood Memories",
    "Golden Troupe",
    "Tenacity of the Millelith",
    "Crimson Witch of Flames",
    "Viridescent Venerer",
    "Noblesse Oblige",
    "Blizzard Strayer",
    "Marechaussee Hunter",
]

DEFAULT_KNOWN_CHARACTERS = [
    "Raiden Shogun",
    "Furina",
    "Nahida",
    "Arlecchino",
    "Neuvillette",
    "Kaeya",
    "Diluc",
    "Hu Tao",
    "Zhongli",
    "Kazuha",
    "Mavuika",
]

CONDITION_MARKERS = (
    "kondisi",
    "syarat",
    "jika",
    "apabila",
    "hanya",
    "ketika",
    "bila",
    "f2p",
    "fishing",
    "memancing",
    "sole",
    "tunggal",
    "energi",
    "energy",
    "support",
    "atk",
    "hyperbloom",
    "aggravate",
    "allies",
    "rekan",
    "tim",
    "provided",
)


def _norm(text: str) -> str:
    return text.strip().strip('"').strip("'").lower()


def _find_pos(text_lower: str, item_name: str) -> int:
    pattern = rf"(?<![a-z0-9]){re.escape(_norm(item_name))}(?![a-z0-9])"
    m = re.search(pattern, text_lower)
    return m.start() if m else -1


def validate_grounding(
    answer: str,
    query: StructuredRetrievalQuery,
    chunks: list[RetrievedChunk],
    catalog_items: Iterable[str] = DEFAULT_KNOWN_ITEMS,
    catalog_characters: Iterable[str] = DEFAULT_KNOWN_CHARACTERS,
) -> GroundingReport:
    """Verify all 6 grounding rules from Baseline Section 9 against retrieved chunks."""
    issues: list[str] = []
    answer_lower = answer.lower()

    allowed_recs: list[RecommendationItem] = []
    allowed_urls: set[str] = set()
    allowed_chars: set[str] = set()
    for ch in chunks:
        allowed_recs.extend(ch.metadata.recommendations)
        if ch.metadata.source_url:
            allowed_urls.add(ch.metadata.source_url.lower())
        allowed_chars.add(_norm(ch.character_name))

    allowed_item_names = {_norm(r.canonical_name) for r in allowed_recs}

    # 1. Hallucinated item check
    hallucinated: list[str] = []
    for item in catalog_items:
        n = _norm(item)
        if len(n) < 5 or n in allowed_item_names:
            continue
        if _find_pos(answer_lower, item) >= 0:
            hallucinated.append(item)
    hallucinated = sorted(set(hallucinated))
    if hallucinated:
        issues.append(f"Hallucinated items outside retrieved context: {hallucinated}")

    # 2. Citation check
    citation_valid = any(url in answer_lower for url in allowed_urls) if allowed_urls else True
    if not citation_valid:
        issues.append("Missing valid source_url citation from retrieved chunks.")

    # Check foreign Prydwen character URLs
    cited_urls = re.findall(r"https?://www\.prydwen\.gg/genshin-impact/characters/[a-z0-9-]+", answer_lower)
    for url in cited_urls:
        if url not in allowed_urls:
            citation_valid = False
            issues.append(f"Cited source URL not present in retrieved chunks: {url}")

    # 3. Ranking preservation check (Prydwen rank order must be preserved)
    ranking_preserved = True
    ranked_recs: dict[str, int] = {}
    for rec in allowed_recs:
        if rec.rank is not None:
            key = rec.canonical_name
            if key not in ranked_recs or rec.rank < ranked_recs[key]:
                ranked_recs[key] = rec.rank

    mentioned_ranked = []
    for name, rank in ranked_recs.items():
        pos = _find_pos(answer_lower, name)
        if pos >= 0:
            mentioned_ranked.append((pos, rank, name))
    mentioned_ranked.sort(key=lambda x: x[0])
    for idx in range(len(mentioned_ranked) - 1):
        _, rank_a, name_a = mentioned_ranked[idx]
        _, rank_b, name_b = mentioned_ranked[idx + 1]
        if rank_a > rank_b:
            ranking_preserved = False
            issues.append(
                f"Ranking order inverted: '{name_a}' (rank {rank_a}) appeared before '{name_b}' (rank {rank_b})."
            )

    # 4. Condition preservation check
    conditions_preserved = True
    for rec in allowed_recs:
        if rec.condition and _find_pos(answer_lower, rec.canonical_name) >= 0:
            if not any(marker in answer_lower for marker in CONDITION_MARKERS):
                conditions_preserved = False
                issues.append(
                    f"Important condition for '{rec.canonical_name}' was omitted in the answer."
                )
                break

    # 5. Cross-character leak check
    cross_character_leak = False
    for cname in catalog_characters:
        cn = _norm(cname)
        if cn in allowed_chars or (query.character and cn == _norm(query.character)):
            continue
        if _find_pos(answer_lower, cname) >= 0:
            cross_character_leak = True
            issues.append(f"Cross-character leak detected: mentioned '{cname}' outside retrieved context.")

    passed = (
        len(hallucinated) == 0
        and citation_valid
        and ranking_preserved
        and conditions_preserved
        and not cross_character_leak
    )
    return GroundingReport(
        passed=passed,
        hallucinated_items=hallucinated,
        citation_valid=citation_valid,
        ranking_preserved=ranking_preserved,
        conditions_preserved=conditions_preserved,
        cross_character_leak=cross_character_leak,
        issues=issues,
    )


def build_deterministic_fallback(
    query: StructuredRetrievalQuery,
    chunks: list[RetrievedChunk],
) -> str:
    """Build a 100% grounded Indonesian response strictly ordered by Prydwen rank."""
    if not chunks:
        return (
            "Informasi rekomendasi yang diminta belum tersedia atau tidak mencukupi "
            "di dalam basis pengetahuan Arcanum."
        )

    char_name = chunks[0].character_name
    profiles = sorted({c.build_profile for c in chunks if c.build_profile})
    profile_str = ", ".join(profiles) if profiles else "Umum"

    # Deduplicate recommendations and sort strictly by authoritative Prydwen rank
    rec_map: dict[tuple[str, str], RecommendationItem] = {}
    urls: list[str] = []
    for ch in chunks:
        if ch.metadata.source_url not in urls:
            urls.append(ch.metadata.source_url)
        for rec in ch.metadata.recommendations:
            key = (rec.entity_type, _norm(rec.canonical_name))
            if key not in rec_map:
                rec_map[key] = rec

    recs = sorted(
        rec_map.values(),
        key=lambda r: (r.entity_type, r.rank if r.rank is not None else 999, r.canonical_name),
    )

    lines = [f"Rekomendasi Build {char_name} (Role: {profile_str}):", ""]
    for rec in recs:
        rank_str = f"Rank {rec.rank} - " if rec.rank is not None else ""
        line = f"- [{rec.entity_type.capitalize()}] {rank_str}{rec.canonical_name}"
        if rec.reason:
            line += f": {rec.reason}"
        if rec.condition:
            line += f" (Kondisi: {rec.condition})"
        lines.append(line)

    lines.append("")
    lines.append("Sumber: " + ", ".join(urls))
    return "\n".join(lines)
