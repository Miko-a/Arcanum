"""Frame-based knowledge representation with archetype -> character slot inheritance."""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field


class KnowledgeFrame(BaseModel):
    """Represents a semantic Frame node with optional parent inheritance and named slots."""

    frame_id: str
    frame_type: str
    parent: Optional[str] = None
    slots: dict[str, Any] = Field(default_factory=dict)


ARCHETYPE_REGISTRY: dict[str, KnowledgeFrame] = {
    "BaseBuildFrame": KnowledgeFrame(
        frame_id="BaseBuildFrame",
        frame_type="RootFrame",
        parent=None,
        slots={
            "equipment_scope": ["artifact", "weapon"],
            "requires_source_attribution": True,
            "allow_llm_invention": False,
        },
    ),
    "MainDPSFrame": KnowledgeFrame(
        frame_id="MainDPSFrame",
        frame_type="ArchetypeFrame",
        parent="BaseBuildFrame",
        slots={
            "role_label": "Main DPS (On-Field Damage Dealer)",
            "gameplay_focus": "Memaksimalkan personal damage di lapangan",
            "default_stat_focus": [
                "CRIT Rate",
                "CRIT DMG",
                "Primary Scaling Stat (ATK%/HP%)",
            ],
            "energy_priority": "Secukupnya agar rotasi Burst lancar",
        },
    ),
    "ReactionDPSFrame": KnowledgeFrame(
        frame_id="ReactionDPSFrame",
        frame_type="ArchetypeFrame",
        parent="BaseBuildFrame",
        slots={
            "role_label": "Reaction DPS (Transformative Reaction Trigger)",
            "gameplay_focus": "Memicu reaksi elemental (seperti Hyperbloom) sebagai sumber damage utama",
            "default_stat_focus": ["Elemental Mastery", "Level Karakter 90"],
            "energy_priority": "Rendah kecuali dibutuhkan untuk aplikasi elemen",
        },
    ),
    "SupportFrame": KnowledgeFrame(
        frame_id="SupportFrame",
        frame_type="ArchetypeFrame",
        parent="BaseBuildFrame",
        slots={
            "role_label": "Support / Off-Field Sub-DPS",
            "gameplay_focus": "Memberikan buff tim, aplikasi elemen off-field, atau utilitas energi",
            "default_stat_focus": ["Energy Recharge", "Stat Utilitas / Buff Tim"],
            "energy_priority": "Tinggi agar Burst/Skill selalu siap setiap rotasi",
        },
    ),
    "GeneralFrame": KnowledgeFrame(
        frame_id="GeneralFrame",
        frame_type="ArchetypeFrame",
        parent="BaseBuildFrame",
        slots={
            "role_label": "General Build Profile",
            "gameplay_focus": "Rekomendasi build utama standar karakter berdasarkan panduan Prydwen",
            "default_stat_focus": ["Mengikuti stat priority spesifik karakter"],
            "energy_priority": "Menyesuaikan kebutuhan rotasi tim",
        },
    ),
}


def profile_to_archetype_id(profile_key: str) -> str:
    """Map a normalized build profile key to its parent ArchetypeFrame ID."""
    mapping = {
        "main_dps": "MainDPSFrame",
        "reaction_dps": "ReactionDPSFrame",
        "support": "SupportFrame",
        "general": "GeneralFrame",
    }
    return mapping.get(profile_key, "GeneralFrame")


def build_character_frame(
    character: str,
    profile_key: str,
    character_slots: dict[str, Any],
) -> dict[str, Any]:
    """Resolve slot inheritance along CharacterFrame -> ArchetypeFrame -> BaseBuildFrame."""
    archetype_id = profile_to_archetype_id(profile_key)
    char_frame_id = f"{character}::{profile_key}"

    chain: list[str] = [char_frame_id]
    ancestors: list[KnowledgeFrame] = []
    cur_id: Optional[str] = archetype_id
    while cur_id and cur_id in ARCHETYPE_REGISTRY:
        frame = ARCHETYPE_REGISTRY[cur_id]
        chain.append(frame.frame_id)
        ancestors.append(frame)
        cur_id = frame.parent

    # Merge ancestor slots from root downward
    ancestor_merged: dict[str, Any] = {}
    for frame in reversed(ancestors):
        ancestor_merged.update(frame.slots)

    overridden = dict(character_slots)
    inherited = {k: v for k, v in ancestor_merged.items() if k not in overridden}
    resolved = {**ancestor_merged, **overridden}

    return {
        "frame_id": char_frame_id,
        "archetype_frame": archetype_id,
        "inheritance_chain": chain,
        "inherited_slots": inherited,
        "overridden_slots": overridden,
        "resolved_slots": resolved,
    }
