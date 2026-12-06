from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any


try:
    from .catalog_io import (
        CatalogInputError, combined_sha256, load_category, optional_text,
        parse_rarity, parse_rarities, piece_name, required_text,
        source_id, validate_unique_names, value,
    )
except ImportError:  # direct script execution
    from catalog_io import (
        CatalogInputError, combined_sha256, load_category, optional_text,
        parse_rarity, parse_rarities, piece_name, required_text,
        source_id, validate_unique_names, value,
    )

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CHARACTERS = ROOT / "data" / "genshindb" / "characters"
DEFAULT_ARTIFACTS = ROOT / "data" / "genshindb" / "artifacts"
DEFAULT_WEAPONS = ROOT / "data" / "genshindb" / "weapons"
ARTIFACT_SLOTS = ("flower", "plume", "sands", "goblet", "circlet")


def load_inputs(args: argparse.Namespace) -> tuple[dict[str, list[dict[str, Any]]], list[bytes]]:
    chars, char_raw = load_category(args.characters, collection_keys=("characters", "Character", "character"))
    artifacts, artifact_raw = load_category(args.artifacts, collection_keys=("artifacts", "Artifacts", "artifact", "Artifact"))
    weapons, weapon_raw = load_category(args.weapons, collection_keys=("weapons", "Weapons", "weapon", "Weapon"))
    datasets = {"characters": chars, "artifacts": artifacts, "weapons": weapons}
    validate_unique_names(datasets)
    validate_records(datasets)
    return datasets, char_raw + artifact_raw + weapon_raw


def validate_records(datasets: dict[str, list[dict[str, Any]]]) -> None:
    seen_source_ids: dict[str, set[int]] = {"characters": set(), "artifacts": set()}
    for index, record in enumerate(datasets["characters"]):
        label = f"characters[{index}]"
        sid = source_id(record, label)
        if sid is not None and sid in seen_source_ids["characters"]:
            raise CatalogInputError(f"Duplicate character GenshinDB id: {sid}")
        if sid is not None:
            seen_source_ids["characters"].add(sid)
        required_text(record, f"{label}.name", "name", "Name")
        parse_rarity(value(record, "rarity", "Rarity"), label=f"{label}.rarity", allowed={4, 5})
        required_text(record, f"{label}.element", "elementText", "element", "Element")
        required_text(record, f"{label}.weapon_type", "weaponText", "weapontype", "weapon_type", "weaponText", "weaponType")

    for index, record in enumerate(datasets["artifacts"]):
        label = f"artifacts[{index}]"
        sid = source_id(record, label)
        if sid is not None and sid in seen_source_ids["artifacts"]:
            raise CatalogInputError(f"Duplicate artifact GenshinDB id: {sid}")
        if sid is not None:
            seen_source_ids["artifacts"].add(sid)
        name = required_text(record, f"{label}.name", "name", "Name")
        parse_rarities(value(record, "rarityList", "rarity", "rarities", "Rarity"), label=f"{label}.rarity", allowed={1, 2, 3, 4, 5})
        for slot in ARTIFACT_SLOTS:
            piece_name(value(record, slot, slot.title()), slot=slot, record_name=name)

    for index, record in enumerate(datasets["weapons"]):
        label = f"weapons[{index}]"
        source_id(record, label)
        required_text(record, f"{label}.name", "name", "Name")
        required_text(record, f"{label}.weapon_type", "weaponText", "weapontype", "weapon_type", "weaponType")
        parse_rarity(value(record, "rarity", "Rarity"), label=f"{label}.rarity", allowed={1, 2, 3, 4, 5})
        for refinement in ("r1", "r2", "r3", "r4", "r5"):
            candidate = record.get(refinement)
            if candidate is not None and not isinstance(candidate, dict):
                raise CatalogInputError(f"{label}.{refinement} must be an object when present")


def _executemany(conn: Any, query: str, params: list[tuple[Any, ...]]) -> None:
    """Execute a batch using a Psycopg 3 cursor.

    Psycopg 3 exposes executemany() on Cursor, not on Connection.
    """
    with conn.cursor() as cursor:
        cursor.executemany(query, params)


def _find_by_source_id(conn: psycopg.Connection, table: str, id_column: str, source_id_value: int) -> int | None:
    row = conn.execute(
        f"SELECT {id_column} FROM {table} WHERE source_id=%s FOR UPDATE",
        (source_id_value,),
    ).fetchone()
    return int(row[0]) if row else None


def _find_by_name(conn: psycopg.Connection, table: str, id_column: str, name: str, alias: str | None = None) -> int | None:
    if table == "weapons":
        row = conn.execute(
            "SELECT weapon_id FROM weapons WHERE LOWER(name)=LOWER(%s) AND COALESCE(LOWER(dupe_alias),'')=COALESCE(LOWER(%s),'') FOR UPDATE",
            (name, alias),
        ).fetchone()
    else:
        row = conn.execute(
            f"SELECT {id_column} FROM {table} WHERE LOWER(name)=LOWER(%s) FOR UPDATE", (name,)
        ).fetchone()
    return int(row[0]) if row else None


def upsert_character(conn: psycopg.Connection, record: dict[str, Any], import_id: int) -> None:
    name = required_text(record, "character.name", "name", "Name")
    sid = source_id(record, name)
    values = (
        sid, optional_text(record.get("_source_file")), name,
        optional_text(value(record, "fullname", "fullName")),
        optional_text(value(record, "title")),
        optional_text(value(record, "description", "Description")),
        parse_rarity(value(record, "rarity", "Rarity"), label=f"{name}.rarity", allowed={4, 5}),
        required_text(record, f"{name}.element", "elementText", "element", "Element"),
        optional_text(value(record, "elementType", "element_code")),
        required_text(record, f"{name}.weapon_type", "weaponText", "weapontype", "weapon_type", "weaponType"),
        optional_text(value(record, "weaponType", "weapon_type_code")), import_id,
    )
    existing_id = (_find_by_source_id(conn, "characters", "character_id", sid) if sid is not None else None) or _find_by_name(conn, "characters", "character_id", name)
    if existing_id:
        conn.execute(
            """UPDATE characters SET source_id=%s, source_file=%s, name=%s, fullname=%s,
               title=%s, description=%s, rarity=%s, element=%s, element_code=%s,
               weapon_type=%s, weapon_type_code=%s, catalog_import_id=%s, updated_at=NOW()
               WHERE character_id=%s""", (*values, existing_id)
        )
    else:
        conn.execute(
            """INSERT INTO characters
               (source_id, source_file, name, fullname, title, description, rarity, element,
                element_code, weapon_type, weapon_type_code, catalog_import_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", values
        )


def upsert_artifact(conn: psycopg.Connection, record: dict[str, Any], import_id: int) -> None:
    name = required_text(record, "artifact.name", "name", "Name")
    sid = source_id(record, name)
    values = (
        sid, optional_text(record.get("_source_file")), name,
        optional_text(value(record, "effect1Pc", "1pc", "1PC", "effect_1pc")),
        optional_text(value(record, "effect2Pc", "2pc", "2PC", "effect_2pc")),
        optional_text(value(record, "effect4Pc", "4pc", "4PC", "effect_4pc")),
        optional_text(value(record, "version", "game_version", "gameVersion")), import_id,
    )
    existing_id = (_find_by_source_id(conn, "artifacts", "artifact_id", sid) if sid is not None else None) or _find_by_name(conn, "artifacts", "artifact_id", name)
    if existing_id:
        artifact_id = existing_id
        conn.execute(
            """UPDATE artifacts SET source_id=%s, source_file=%s, name=%s, effect_1pc=%s,
               effect_2pc=%s, effect_4pc=%s, game_version=%s, catalog_import_id=%s,
               updated_at=NOW() WHERE artifact_id=%s""", (*values, artifact_id)
        )
    else:
        artifact_id = conn.execute(
            """INSERT INTO artifacts
               (source_id, source_file, name, effect_1pc, effect_2pc, effect_4pc, game_version, catalog_import_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING artifact_id""", values
        ).fetchone()[0]

    rarities = parse_rarities(value(record, "rarityList", "rarity", "rarities", "Rarity"), label=f"{name}.rarity", allowed={1, 2, 3, 4, 5})
    conn.execute("DELETE FROM artifact_rarities WHERE artifact_id=%s", (artifact_id,))
    _executemany(conn, "INSERT INTO artifact_rarities (artifact_id, rarity) VALUES (%s,%s)", [(artifact_id, r) for r in rarities])
    conn.execute("DELETE FROM artifact_pieces WHERE artifact_id=%s", (artifact_id,))
    pieces=[]
    for slot in ARTIFACT_SLOTS:
        item=piece_name(value(record, slot, slot.title()), slot=slot, record_name=name)
        if item: pieces.append((artifact_id,slot,item))
    if pieces: _executemany(conn, "INSERT INTO artifact_pieces (artifact_id, slot, piece_name) VALUES (%s,%s,%s)", pieces)


def upsert_weapon(conn: psycopg.Connection, record: dict[str, Any], import_id: int) -> None:
    from psycopg.types.json import Jsonb
    name = required_text(record, "weapon.name", "name", "Name")
    sid = source_id(record, name)
    refinements = {key: record[key] for key in ("r1", "r2", "r3", "r4", "r5") if isinstance(record.get(key), dict)}
    stats = {key: record[key] for key in ("baseAtkValue", "mainStatType", "mainStatText", "baseStatText") if key in record}
    r1 = record.get("r1") if isinstance(record.get("r1"), dict) else {}
    values = (
        sid, optional_text(record.get("_source_file")), name,
        optional_text(value(record, "dupealias", "dupe_alias", "dupeAlias")),
        required_text(record, f"{name}.weapon_type", "weaponText", "weapontype", "weapon_type", "weaponType"),
        optional_text(value(record, "weaponType", "weapon_type_code")),
        parse_rarity(value(record, "rarity", "Rarity"), label=f"{name}.rarity", allowed={1, 2, 3, 4, 5}),
        optional_text(value(record, "bestRefinement", "best_refinement")),
        optional_text(value(record, "baseStatText", "subvalue", "subValue")),
        optional_text(value(record, "effectName", "effectname", "effect_name")),
        optional_text(value(r1, "description") or value(record, "effect", "Effect")),
        optional_text(value(record, "effectTemplateRaw", "effect_template_raw")),
        optional_text(value(record, "description", "Description")),
        optional_text(value(record, "descriptionRaw", "description_raw")),
        float(record["baseAtkValue"]) if record.get("baseAtkValue") is not None else None,
        optional_text(value(record, "mainStatType", "main_stat_type")),
        optional_text(value(record, "baseStatText", "base_stat_text")),
        Jsonb(stats) if stats else None,
        Jsonb(refinements),
        optional_text(value(record, "version", "game_version", "gameVersion")), import_id,
    )
    existing_id = (_find_by_source_id(conn, "weapons", "weapon_id", sid) if sid is not None else None) or _find_by_name(conn, "weapons", "weapon_id", name, values[3])
    if existing_id:
        conn.execute(
            """UPDATE weapons SET source_id=%s, source_file=%s, name=%s, dupe_alias=%s,
               weapon_type=%s, weapon_type_code=%s, rarity=%s, best_refinement=%s, subvalue=%s,
               effect_name=%s, effect=%s, effect_template_raw=%s, description=%s,
               description_raw=%s, base_attack_value=%s, main_stat_type=%s, base_stat_text=%s,
               stats=%s, refinements=%s, game_version=%s, catalog_import_id=%s, updated_at=NOW()
               WHERE weapon_id=%s""", (*values, existing_id)
        )
    else:
        conn.execute(
            """INSERT INTO weapons
               (source_id, source_file, name, dupe_alias, weapon_type, weapon_type_code, rarity,
                best_refinement, subvalue, effect_name, effect, effect_template_raw, description,
                description_raw, base_attack_value, main_stat_type, base_stat_text, stats,
                refinements, game_version, catalog_import_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", values
        )


def parse_args() -> argparse.Namespace:
    parser=argparse.ArgumentParser(description="Import GenshinDB per-entity JSON folders into PostgreSQL.")
    parser.add_argument("--characters", type=Path, default=Path(os.getenv("CHARACTERS_DIR", DEFAULT_CHARACTERS)), help="Directory of character JSON files or legacy aggregate JSON.")
    parser.add_argument("--artifacts", type=Path, default=Path(os.getenv("ARTIFACTS_DIR", DEFAULT_ARTIFACTS)), help="Directory of artifact JSON files or legacy aggregate JSON.")
    parser.add_argument("--weapons", type=Path, default=Path(os.getenv("WEAPONS_DIR", DEFAULT_WEAPONS)), help="Directory of weapon JSON files or legacy aggregate JSON.")
    parser.add_argument("--dry-run", action="store_true", help="Validate source JSON without connecting to PostgreSQL.")
    parser.add_argument("--database-url", default=os.getenv("PG_APP_URL"), help="Connection URL for genshin_build_advisor.")
    parser.add_argument("--source-url", default="https://github.com/theBowja/genshin-db/tree/main/src/data/English")
    parser.add_argument("--source-version", default=None, help="Optional GenshinDB git commit/tag for reproducibility.")
    return parser.parse_args()


def main() -> int:
    args=parse_args()
    try:
        datasets,payloads=load_inputs(args)
        digest=combined_sha256(payloads)
        counts={name:len(records) for name,records in datasets.items()}
        if any(v==0 for v in counts.values()): raise CatalogInputError("All three datasets must contain at least one record.")
        print("GenshinDB source validation successful.")
        for label,key in (("Characters","characters"),("Artifacts","artifacts"),("Weapons","weapons")):
            print(f"  {label:12}: {counts[key]}")
        print(f"  Total       : {sum(counts.values())}")
        print(f"  SHA-256     : {digest}")
        print("  Source shape: one JSON object per file")
        if args.dry_run:
            print("Dry run only: no database changes were made.")
            return 0
        if not args.database_url: raise RuntimeError("Set PG_APP_URL to the genshin_build_advisor database.")

        import psycopg
        from psycopg.types.json import Jsonb
        with psycopg.connect(args.database_url) as conn:
            import_id=conn.execute(
                """INSERT INTO catalog_imports
                   (source_name, source_dataset_version, source_url, payload_sha256, import_status, record_counts, notes)
                   VALUES ('GenshinDB', %s, %s, %s, 'running', '{}'::jsonb, %s) RETURNING catalog_import_id""",
                (args.source_version,args.source_url,digest,"Directory import from individual English JSON records."),
            ).fetchone()[0]
        try:
            with psycopg.connect(args.database_url) as conn:
                for record in datasets["characters"]: upsert_character(conn,record,import_id)
                for record in datasets["artifacts"]: upsert_artifact(conn,record,import_id)
                for record in datasets["weapons"]: upsert_weapon(conn,record,import_id)
                conn.execute("UPDATE catalog_imports SET import_status='completed', record_counts=%s, notes=%s WHERE catalog_import_id=%s",
                             (Jsonb(counts), "Imported actual per-file GenshinDB source JSON.", import_id))
        except Exception as exc:
            with psycopg.connect(args.database_url) as conn:
                conn.execute("UPDATE catalog_imports SET import_status='failed', notes=%s WHERE catalog_import_id=%s",
                             (f"Import failed: {type(exc).__name__}: {exc}"[:4000],import_id))
            raise
        print("Import completed successfully.")
        print(f"  catalog_import_id: {import_id}")
        return 0
    except Exception as exc:
        print(f"IMPORT FAILED: {type(exc).__name__}: {exc}",file=sys.stderr)
        return 1

if __name__=="__main__": raise SystemExit(main())
