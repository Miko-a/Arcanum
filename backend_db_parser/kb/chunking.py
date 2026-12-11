"""Build RAG retrieval chunks from persisted Prydwen parser output.

A chunk is a small, self-contained piece of build-guide text plus metadata that
retrieval rules filter on (character, build profile, team context, condition
tags, budget-friendly weapons). The parser output in ``parser_runs`` remains the
source of truth; chunks are derived data and can be rebuilt at any time.

Chunk types:
- ``weapon_overview``          one per character (free-text weapon summary)
- ``weapon_ranking``           one per weapon table / team view
- ``artifact_recommendation``  one per artifact set per build profile
- ``main_stats``               one per character
- ``stat_priority``            one per character, only when the parser found it

``build_chunks`` is pure (no database access) so it can be unit tested offline.
``persist_chunks`` writes the result for one parser run inside the caller's
transaction.
"""

from __future__ import annotations

import hashlib
from typing import Any, Mapping, Optional

from kb.utils import norm

CHUNKER_VERSION = "0.1.1"

# Copied from kbs_advisor/src/kb_builder.py so backend_db_parser stays
# self-contained; keep both copies in sync until the prototype is retired.
PAID_BP_WEAPONS = {
    "deathmatch",
    "serpent spine",
    "sacrificial jade",
    "ballad of the fjords",
    "wolf-fang",
    "talking stick",
    "scion of the blazing sun",
}

CURATED_BUDGET_WEAPONS = {
    "white tassel",
    '"the catch"',
    "the catch",
    "favonius lance",
    "favonius sword",
    "favonius codex",
    "prototype amber",
    "tidal shadow",
    "ring of yaxche",
    "magic guide",
    "rainslasher",
    "blackcliff agate",
    "missive windspear",
    "ash-graven drinking horn",
    "serenity's call",
    "sacrificial fragments",
    "sacrificer's staff",
    "blade of atonement",
    "wandering evenstar",
    "waveriding whirl",
    "fleuve cendre ferryman",
    "amenoma kageuchi",
    "harbinger of dawn",
    "thrilling tales of dragon slayers",
}


def extract_condition_tags(
    conditions: list[str], reason: Optional[str], classification: str
) -> list[str]:
    """Map Prydwen artifact condition/reason text to normalized rule tags.

    Based on kbs_advisor's kb_builder, except that "no better holders" maps to
    ``no_other_holder`` instead of ``deepwood_covered`` (it means the opposite).
    """
    text = " ".join([*(conditions or []), reason or ""]).lower()
    tags: list[str] = []

    if "lunar" in text:
        tags.append("lunar")
    if "hyperbloom" in text:
        tags.append("hyperbloom")
    if "aggravate" in text:
        tags.append("aggravate")
    if "burning" in text:
        tags.append("burning")
    if "non-multiplicative" in text:
        tags.append("non_multiplicative")
    elif "multiplicative reaction" in text or "vape" in text or "melt" in text:
        tags.append("vape_melt")
    if "sole electro" in text:
        tags.append("sole_electro")
    # Two opposite situations, kept apart on purpose (kbs_advisor merges them):
    # "a teammate already runs the support set" vs "nobody else can hold it".
    if "another teammate is running deepwood" in text or "allies have other supportive sets" in text:
        tags.append("deepwood_covered")
    if "no better holders" in text:
        tags.append("no_other_holder")
    if "sacrificial jade" in text:
        tags.append("sacrificial_jade")
    if "c6" in text and "overcap" in text:
        tags.append("c6_overcap")
    if classification == "placeholder" or "suboptimal" in text:
        tags.append("suboptimal_placeholder")

    return sorted(set(tags))


def is_budget_weapon(weapon_name: str, refinement: Optional[int], notes: Optional[str]) -> bool:
    """Return True for F2P, craftable, 3-star, or standard R5 4-star options."""
    key = weapon_name.strip().lower()
    if key in PAID_BP_WEAPONS:
        return False
    if key in CURATED_BUDGET_WEAPONS:
        return True
    if refinement == 5:
        return True
    return "f2p" in (notes or "").lower()


def _format_percent(value: Any) -> str:
    number = float(value)
    return f"{number:g}%"


def _header(character: str, section: str, **context: Optional[str]) -> str:
    parts = [f"Character: {character}", f"Section: {section}"]
    parts.extend(f"{label}: {value}" for label, value in context.items() if value)
    return " | ".join(parts)


def _weapon_row_line(rank: int, row: Mapping[str, Any]) -> str:
    name = row.get("weapon") or row.get("name") or "?"
    line = f"{rank}. {name}"
    if row.get("refinement"):
        line += f" (R{row['refinement']})"
    details = []
    if row.get("team_percent") is not None:
        details.append(f"team {_format_percent(row['team_percent'])}")
    if row.get("solo_percent") is not None:
        details.append(f"solo {_format_percent(row['solo_percent'])}")
    if details:
        line += " - relative value " + ", ".join(details)
    if row.get("notes"):
        line += f". Notes: {norm(row['notes'])}"
    return line


def _main_stats_lines(build: Mapping[str, Any]) -> list[str]:
    slots = (build.get("main_stats_structured") or {}).get("slots") or {}
    lines = []
    for slot_name, slot in slots.items():
        options = " / ".join(slot.get("options") or [])
        line = f"{slot_name}: {options}" if options else f"{slot_name}:"
        if slot.get("notes"):
            line += f". {norm(slot['notes'])}"
        lines.append(line)
    if not lines and build.get("main_stats"):
        lines.append(norm(build["main_stats"]))
    return lines


def build_chunks(
    data: Mapping[str, Any],
    *,
    weapon_rarities: Optional[Mapping[str, int]] = None,
) -> list[dict[str, Any]]:
    """Turn one parser output into an ordered list of chunk dicts.

    ``weapon_rarities`` maps lowercase weapon names to catalog rarity; when given,
    each weapon item records its rarity for budget-related retrieval rules.
    Each returned dict has the ``document_chunks`` column values except the
    run/character foreign keys, which ``persist_chunks`` adds.
    """
    character = str(data.get("character") or "").strip()
    if not character:
        raise ValueError("Parser output has no character name.")
    build = data.get("build") or {}
    source = data.get("source") or {}
    rarities = {key.lower(): value for key, value in (weapon_rarities or {}).items()}

    base_metadata = {
        "character": character,
        "source_url": source.get("url"),
        "page_title": source.get("page_title"),
        "source_last_updated": source.get("last_updated"),
        "parser_version": data.get("parser_version"),
        "chunker_version": CHUNKER_VERSION,
    }
    chunks: list[dict[str, Any]] = []

    def add(
        chunk_type: str,
        section_title: str,
        content: str,
        metadata: dict[str, Any],
        *,
        build_profile: Optional[str] = None,
        build_context_type: Optional[str] = None,
        build_context_value: Optional[str] = None,
    ) -> None:
        content = content.strip()
        chunks.append(
            {
                "chunk_index": len(chunks),
                "chunk_type": chunk_type,
                "section_title": section_title,
                "build_profile": build_profile,
                "build_context_type": build_context_type,
                "build_context_value": build_context_value,
                "content": content,
                "content_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
                "metadata": {**base_metadata, **metadata},
            }
        )

    # Weapon overview ---------------------------------------------------------
    overview = norm(build.get("weapon_overview") or "")
    if overview:
        items = [
            {
                "name": record.get("name"),
                "catalog_match": record.get("catalog_match"),
                "review_required": bool(record.get("review_required")),
            }
            for record in build.get("weapon_overview_items") or []
            if record.get("name")
        ]
        add(
            "weapon_overview",
            "Weapon overview",
            f"{_header(character, 'Weapon overview')}\n{overview}",
            {"items": items},
        )

    # Weapon rankings: one chunk per table / team view -------------------------
    weapon_recs = build.get("weapon_recommendations") or {}
    for group_index, group in enumerate(weapon_recs.get("groups") or []):
        rows = [row for row in group.get("rows") or [] if row.get("weapon") or row.get("name")]
        if not rows:
            continue
        team_view = group.get("team_view")
        items = []
        lines = []
        for rank, row in enumerate(rows, start=1):
            name = row.get("weapon") or row.get("name")
            items.append(
                {
                    "name": name,
                    "rank": rank,
                    "refinement": row.get("refinement"),
                    "team_percent": row.get("team_percent"),
                    "solo_percent": row.get("solo_percent"),
                    "notes": row.get("notes"),
                    "rarity": rarities.get(name.lower()),
                    "is_budget_friendly": is_budget_weapon(name, row.get("refinement"), row.get("notes")),
                    "catalog_match": row.get("catalog_match"),
                    "review_required": bool(row.get("review_required")),
                }
            )
            lines.append(_weapon_row_line(rank, row))
        add(
            "weapon_ranking",
            f"Weapon ranking - {team_view}" if team_view else "Weapon ranking",
            "\n".join([_header(character, "Weapon ranking", Team=team_view), *lines]),
            {
                "items": items,
                "group_index": group_index,
                "recommendation_format": group.get("recommendation_type") or weapon_recs.get("format"),
            },
            build_context_type="team_view" if team_view else None,
            build_context_value=team_view,
        )

    # Artifact sets: one chunk per set per profile ------------------------------
    for profile_key, profile in (build.get("artifact_profiles") or {}).items():
        role_label = profile.get("source_profile_label") or profile_key.replace("_", " ").title()
        items = [item for item in profile.get("items") or [] if item.get("name")]
        for rank, item in enumerate(items, start=1):
            classification = item.get("source_classification") or "alternative"
            conditions = item.get("conditions") or []
            reason = norm(item.get("reason") or "")
            tags = extract_condition_tags(conditions, reason, classification)
            body = f"{item['name']} - {classification} option #{rank} of {len(items)} for {role_label}."
            if reason:
                body += f"\n{reason}"
                # A chunk is retrieved on its own, so resolve "the above" to the
                # set it points at (e.g. "Similar to the above, but only on Lunar teams").
                lowered = reason.lower()
                if rank > 1 and "the above" in lowered:
                    if "above sets" in lowered:
                        above = ", ".join(previous["name"] for previous in items[: rank - 1])
                    else:
                        above = items[rank - 2]["name"]
                    body += f" (\"The above\" refers to {above}.)"
            add(
                "artifact_recommendation",
                f"Artifact - {role_label} - {item['name']}",
                f"{_header(character, 'Artifact set', Role=role_label)}\n{body}",
                {
                    "items": [
                        {
                            "name": item["name"],
                            "item_type": item.get("item_type"),
                            "catalog_match": item.get("catalog_match"),
                            "catalog_status": item.get("catalog_status"),
                            "review_required": bool(item.get("review_required")),
                        }
                    ],
                    "classification": classification,
                    "rank": rank,
                    "profile_size": len(items),
                    "role_label": role_label,
                    "conditions": conditions,
                    "condition_tags": tags,
                },
                build_profile=profile_key,
            )

    # Main stats --------------------------------------------------------------
    stat_lines = _main_stats_lines(build)
    if stat_lines:
        slots = (build.get("main_stats_structured") or {}).get("slots") or {}
        add(
            "main_stats",
            "Main stats",
            "\n".join([_header(character, "Main stats"), *stat_lines]),
            {"slots": {name: slot.get("options") or [] for name, slot in slots.items()}},
        )

    # Stat priority (often missing in the current parser output) --------------
    stat_priority = norm(build.get("stat_priority") or "")
    if stat_priority:
        structured = build.get("stat_priority_structured") or {}
        add(
            "stat_priority",
            "Stat priority",
            f"{_header(character, 'Stat priority')}\n{stat_priority}",
            {"expression": structured.get("expression")},
        )

    return chunks


def persist_chunks(
    conn: Any,
    *,
    parser_run_id: int,
    character_id: int,
    chunks: list[dict[str, Any]],
) -> dict[str, Any]:
    """Replace the chunks of one parser run, inside the caller's transaction.

    Unchanged chunks (same index, content hash and metadata) are left in place so
    their embeddings survive a rerun; otherwise all chunks of the run are
    replaced, which also drops their embeddings through ON DELETE CASCADE.
    """
    from psycopg.types.json import Jsonb

    existing = conn.execute(
        """SELECT chunk_index, content_sha256, metadata FROM document_chunks
           WHERE parser_run_id=%s ORDER BY chunk_index""",
        (parser_run_id,),
    ).fetchall()
    current = [(row["chunk_index"], row["content_sha256"], row["metadata"]) for row in existing]
    wanted = [(chunk["chunk_index"], chunk["content_sha256"], chunk["metadata"]) for chunk in chunks]
    if current == wanted:
        return {"parser_run_id": parser_run_id, "chunks": len(chunks), "unchanged": True}

    conn.execute("DELETE FROM document_chunks WHERE parser_run_id=%s", (parser_run_id,))
    with conn.cursor() as cursor:
        cursor.executemany(
            """INSERT INTO document_chunks
                   (parser_run_id, character_id, chunk_index, chunk_type, section_title,
                    build_profile, build_context_type, build_context_value,
                    content, content_sha256, metadata)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            [
                (
                    parser_run_id,
                    character_id,
                    chunk["chunk_index"],
                    chunk["chunk_type"],
                    chunk["section_title"],
                    chunk["build_profile"],
                    chunk["build_context_type"],
                    chunk["build_context_value"],
                    chunk["content"],
                    chunk["content_sha256"],
                    Jsonb(chunk["metadata"]),
                )
                for chunk in chunks
            ],
        )
    return {"parser_run_id": parser_run_id, "chunks": len(chunks), "unchanged": False}
