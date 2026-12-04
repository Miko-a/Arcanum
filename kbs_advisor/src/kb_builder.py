"""Build the SQLite Knowledge Base and Knowledge Graph JSON from Prydwen + Genshin DB audit files."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Optional

from .frames import ARCHETYPE_REGISTRY, profile_to_archetype_id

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
    """Deterministically map Prydwen artifact condition/reason text into normalized rule tags."""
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
    if (
        "another teammate is running deepwood" in text
        or "no better holders" in text
        or "allies have other supportive sets" in text
    ):
        tags.append("deepwood_covered")
    if "sacrificial jade" in text:
        tags.append("sacrificial_jade")
    if "c6" in text and "overcap" in text:
        tags.append("c6_overcap")
    if classification == "placeholder" or "suboptimal" in text:
        tags.append("suboptimal_placeholder")

    return sorted(set(tags))


def is_budget_weapon(
    weapon_name: str,
    refinement: Optional[int],
    notes: Optional[str],
    overview: Optional[str],
) -> bool:
    """Return True if a weapon is F2P, craftable, 3-star, or a standard R5 4-star option."""
    norm = weapon_name.strip().lower()
    if norm in PAID_BP_WEAPONS:
        return False
    if norm in CURATED_BUDGET_WEAPONS:
        return True
    if refinement == 5:
        return True
    combined = (notes or "").lower()
    if "f2p" in combined:
        return True
    return False


def discover_character_files(audit_dir: Path) -> list[Path]:
    """Locate Prydwen character JSONs even when zip extraction preserved Windows backslashes."""
    candidates: dict[Path, Path] = {}
    for pattern in ("prydwen*.json",):
        for p in audit_dir.glob(pattern):
            candidates[p.resolve()] = p
    sub = audit_dir / "prydwen"
    if sub.is_dir():
        for p in sub.glob("*.json"):
            candidates[p.resolve()] = p
    return sorted(candidates.values(), key=lambda p: p.name)


def _init_db(conn: sqlite3.Connection) -> None:
    """Create fresh SQLite schema for catalog, build recommendations, and KG triples."""
    conn.executescript(
        """
        DROP TABLE IF EXISTS kg_triples;
        DROP TABLE IF EXISTS weapon_recommendations;
        DROP TABLE IF EXISTS artifact_recommendations;
        DROP TABLE IF EXISTS build_profiles;
        DROP TABLE IF EXISTS characters;
        DROP TABLE IF EXISTS catalog_weapons;
        DROP TABLE IF EXISTS catalog_artifacts;
        DROP TABLE IF EXISTS catalog_characters;

        CREATE TABLE catalog_characters (
            name TEXT PRIMARY KEY,
            name_lower TEXT NOT NULL
        );

        CREATE TABLE catalog_artifacts (
            name TEXT PRIMARY KEY,
            name_lower TEXT NOT NULL
        );

        CREATE TABLE catalog_weapons (
            name TEXT PRIMARY KEY,
            name_lower TEXT NOT NULL
        );

        CREATE TABLE characters (
            name TEXT PRIMARY KEY,
            name_lower TEXT NOT NULL,
            source_site TEXT,
            page_title TEXT,
            source_url TEXT,
            last_updated TEXT,
            weapon_format TEXT,
            weapon_overview TEXT,
            main_stats_json TEXT,
            stat_priority_json TEXT
        );

        CREATE TABLE build_profiles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            character_name TEXT NOT NULL,
            profile_key TEXT NOT NULL,
            source_label TEXT
        );

        CREATE TABLE artifact_recommendations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            character_name TEXT NOT NULL,
            profile_key TEXT NOT NULL,
            artifact_name TEXT NOT NULL,
            classification TEXT NOT NULL,
            rank_order INTEGER NOT NULL,
            reason TEXT,
            conditions_json TEXT,
            condition_tags_json TEXT,
            catalog_match INTEGER NOT NULL,
            catalog_status TEXT
        );

        CREATE TABLE weapon_recommendations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            character_name TEXT NOT NULL,
            team_view TEXT,
            recommendation_type TEXT,
            weapon_name TEXT NOT NULL,
            refinement INTEGER,
            rank_order INTEGER NOT NULL,
            team_percent REAL,
            solo_percent REAL,
            notes TEXT,
            is_budget_friendly INTEGER NOT NULL,
            catalog_match INTEGER NOT NULL
        );

        CREATE TABLE kg_triples (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subject TEXT NOT NULL,
            predicate TEXT NOT NULL,
            object TEXT NOT NULL,
            metadata_json TEXT
        );
        """
    )


def _add_node(nodes: dict[str, dict[str, Any]], node_id: str, entity_type: str, label: str) -> None:
    if node_id not in nodes:
        nodes[node_id] = {"id": node_id, "type": entity_type, "label": label}


def build_kb(audit_dir: Path, output_dir: Path) -> dict[str, Any]:
    """Compile Genshin DB catalog + Prydwen character JSONs into SQLite DB and KG JSON."""
    catalog_path = audit_dir / "item_catalog.json"
    if not catalog_path.is_file():
        raise FileNotFoundError(f"Missing catalog file: {catalog_path}")

    with catalog_path.open("r", encoding="utf-8") as fp:
        catalog = json.load(fp)

    char_files = discover_character_files(audit_dir)
    if not char_files:
        raise FileNotFoundError(f"No Prydwen character JSON files found in {audit_dir}")

    output_dir.mkdir(parents=True, exist_ok=True)
    db_path = output_dir / "kbs.db"
    kg_path = output_dir / "knowledge_graph.json"

    conn = sqlite3.connect(db_path)
    _init_db(conn)

    nodes: dict[str, dict[str, Any]] = {}
    triples: list[dict[str, Any]] = []

    def add_triple(
        subject: str, predicate: str, obj: str, metadata: Optional[dict[str, Any]] = None
    ) -> None:
        meta = metadata or {}
        triples.append(
            {
                "subject": subject,
                "predicate": predicate,
                "object": obj,
                "metadata": meta,
            }
        )
        conn.execute(
            "INSERT INTO kg_triples (subject, predicate, object, metadata_json) VALUES (?, ?, ?, ?)",
            (subject, predicate, obj, json.dumps(meta, ensure_ascii=False)),
        )

    for cname in catalog.get("characters", []):
        conn.execute(
            "INSERT OR IGNORE INTO catalog_characters (name, name_lower) VALUES (?, ?)",
            (cname, cname.lower()),
        )
    for aname in catalog.get("artifact_sets", []):
        conn.execute(
            "INSERT OR IGNORE INTO catalog_artifacts (name, name_lower) VALUES (?, ?)",
            (aname, aname.lower()),
        )
    for wname in catalog.get("weapons", []):
        conn.execute(
            "INSERT OR IGNORE INTO catalog_weapons (name, name_lower) VALUES (?, ?)",
            (wname, wname.lower()),
        )

    # Register Frame-based archetype hierarchy nodes and inheritance triples
    for frame in ARCHETYPE_REGISTRY.values():
        _add_node(nodes, frame.frame_id, frame.frame_type, frame.frame_id)
        if frame.parent:
            add_triple(
                frame.frame_id,
                "inheritsFrom",
                frame.parent,
                {"frame_type": frame.frame_type},
            )

    characters_loaded: list[str] = []
    for char_file in char_files:
        with char_file.open("r", encoding="utf-8") as fp:
            data = json.load(fp)

        char_name: str = data["character"]
        characters_loaded.append(char_name)
        source = data.get("source", {})
        build = data.get("build", {})
        weapon_recs = build.get("weapon_recommendations", {})
        weapon_overview = build.get("weapon_overview")

        main_stats_payload = {
            "raw_text": build.get("main_stats"),
            "slots": build.get("main_stats_structured", {}).get("slots", {}),
        }
        stat_prio_struct = build.get("stat_priority_structured", {})
        stat_priority_payload = {
            "raw_text": build.get("stat_priority"),
            "expression": stat_prio_struct.get("expression"),
            "ordered_groups": stat_prio_struct.get("ordered_groups", []),
            "conditional_notes": stat_prio_struct.get("conditional_notes", []),
        }

        conn.execute(
            """
            INSERT INTO characters (
                name, name_lower, source_site, page_title, source_url,
                last_updated, weapon_format, weapon_overview, main_stats_json, stat_priority_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                char_name,
                char_name.lower(),
                source.get("site", "Prydwen"),
                source.get("page_title"),
                source.get("url"),
                source.get("last_updated"),
                weapon_recs.get("format"),
                weapon_overview,
                json.dumps(main_stats_payload, ensure_ascii=False),
                json.dumps(stat_priority_payload, ensure_ascii=False),
            ),
        )

        _add_node(nodes, char_name, "Character", char_name)
        source_url = source.get("url") or "https://www.prydwen.gg/genshin-impact/"
        _add_node(nodes, source_url, "Source", source.get("page_title") or source_url)
        add_triple(char_name, "validatedInCatalog", "GenshinDB", {"catalog_match": True})
        add_triple(char_name, "hasSource", source_url, {"last_updated": source.get("last_updated")})

        # Profiles & Artifact Sets
        artifact_profiles: dict[str, Any] = build.get("artifact_profiles", {})
        for profile_key, profile_data in artifact_profiles.items():
            source_label = profile_data.get("source_profile_label") or profile_key
            conn.execute(
                "INSERT INTO build_profiles (character_name, profile_key, source_label) VALUES (?, ?, ?)",
                (char_name, profile_key, source_label),
            )
            profile_node = f"{char_name}:{profile_key}"
            _add_node(nodes, profile_node, "BuildProfile", f"{char_name} ({profile_key})")
            add_triple(char_name, "hasBuildProfile", profile_node, {"source_label": source_label})
            archetype_id = profile_to_archetype_id(profile_key)
            add_triple(profile_node, "inheritsFrom", archetype_id, {"character": char_name})

            for idx, item in enumerate(profile_data.get("items", []), start=1):
                art_name = item["name"]
                classification = item.get("source_classification") or "alternative"
                reason = item.get("reason")
                conditions = item.get("conditions") or []
                tags = extract_condition_tags(conditions, reason, classification)
                cat_match = 1 if item.get("catalog_match") else 0
                cat_status = item.get("catalog_status")

                conn.execute(
                    """
                    INSERT INTO artifact_recommendations (
                        character_name, profile_key, artifact_name, classification,
                        rank_order, reason, conditions_json, condition_tags_json,
                        catalog_match, catalog_status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        char_name,
                        profile_key,
                        art_name,
                        classification,
                        idx,
                        reason,
                        json.dumps(conditions, ensure_ascii=False),
                        json.dumps(tags, ensure_ascii=False),
                        cat_match,
                        cat_status,
                    ),
                )

                _add_node(nodes, art_name, "ArtifactSet", art_name)
                add_triple(
                    art_name,
                    f"recommended_{classification}_for",
                    profile_node,
                    {"rank": idx, "catalog_match": bool(cat_match)},
                )
                for tag in tags:
                    cond_node = f"condition:{tag}"
                    _add_node(nodes, cond_node, "Condition", tag)
                    add_triple(
                        art_name,
                        "requiresCondition",
                        cond_node,
                        {"character": char_name, "profile": profile_key},
                    )

        # Weapon recommendations
        for group in weapon_recs.get("groups", []):
            team_view = group.get("team_view")
            rec_type = group.get("recommendation_type") or weapon_recs.get("format")
            rows = group.get("rows") or []
            view_label = team_view or "General"
            for idx, row in enumerate(rows, start=1):
                wname = row["weapon"]
                ref = row.get("refinement")
                notes = row.get("notes")
                budget = 1 if is_budget_weapon(wname, ref, notes, weapon_overview) else 0
                cat_match = 1 if row.get("catalog_match") else 0
                conn.execute(
                    """
                    INSERT INTO weapon_recommendations (
                        character_name, team_view, recommendation_type, weapon_name,
                        refinement, rank_order, team_percent, solo_percent,
                        notes, is_budget_friendly, catalog_match
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        char_name,
                        team_view,
                        rec_type,
                        wname,
                        ref,
                        idx,
                        row.get("team_percent"),
                        row.get("solo_percent"),
                        notes,
                        budget,
                        cat_match,
                    ),
                )
                _add_node(nodes, wname, "Weapon", wname)
                add_triple(
                    wname,
                    "recommendedWeaponFor",
                    char_name,
                    {
                        "team_view": view_label,
                        "rank": idx,
                        "refinement": ref,
                        "budget_friendly": bool(budget),
                    },
                )

    conn.commit()
    conn.close()

    kg_payload = {
        "schema_version": "1.0",
        "sources": {
            "catalog": catalog.get("catalog_source"),
            "guides": "Prydwen.gg",
        },
        "stats": {
            "kb_characters": len(characters_loaded),
            "catalog_characters": len(catalog.get("characters", [])),
            "catalog_artifacts": len(catalog.get("artifact_sets", [])),
            "catalog_weapons": len(catalog.get("weapons", [])),
            "kg_nodes": len(nodes),
            "kg_triples": len(triples),
        },
        "nodes": list(nodes.values()),
        "triples": triples,
        "frames": [f.model_dump() for f in ARCHETYPE_REGISTRY.values()],
    }
    with kg_path.open("w", encoding="utf-8") as fp:
        json.dump(kg_payload, fp, indent=2, ensure_ascii=False)

    return {
        "db_path": str(db_path),
        "kg_path": str(kg_path),
        "stats": kg_payload["stats"],
    }


def main() -> None:
    project_root = Path(__file__).resolve().parents[1]
    audit_dir = project_root.parent / "audit-10-characters-v0.2.5"
    output_dir = project_root / "data"
    result = build_kb(audit_dir, output_dir)
    print("Knowledge Base built successfully:")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
