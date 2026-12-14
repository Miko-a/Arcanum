from __future__ import annotations

import os
from typing import Any, Iterable

import psycopg
from dotenv import load_dotenv
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from kb.paths import ROOT

ENV_PATH = ROOT / ".env"
DB_SETTINGS = ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD")


class DatabaseConfigurationError(RuntimeError):
    pass


def database_conninfo(dbname: str | None = None) -> str | None:
    """Build a psycopg connection string from backend_db_parser/.env.

    Reads DB_HOST, DB_PORT, DB_NAME, DB_USER and DB_PASSWORD. Values already set in
    the shell take precedence over the file. Pass `dbname` to connect to another
    database on the same server (e.g. "postgres" for admin tasks).
    Returns None when the settings are incomplete.
    """
    load_dotenv(ENV_PATH, override=False)
    settings = {name: os.getenv(name) for name in DB_SETTINGS}
    settings["DB_PORT"] = settings["DB_PORT"] or "5432"
    if not all(settings.values()):
        return None
    # make_conninfo quotes values, so special characters in the password are safe.
    return make_conninfo(
        host=settings["DB_HOST"],
        port=settings["DB_PORT"],
        dbname=dbname or settings["DB_NAME"],
        user=settings["DB_USER"],
        password=settings["DB_PASSWORD"],
    )


def require_conninfo(dbname: str | None = None) -> str:
    conninfo = database_conninfo(dbname)
    if conninfo is None:
        missing = [name for name in DB_SETTINGS if name != "DB_PORT" and not os.getenv(name)]
        raise DatabaseConfigurationError(
            f"Database settings missing: {', '.join(missing)}. "
            f"Copy .env.example to {ENV_PATH} and fill in DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD."
        )
    return conninfo


def get_connection() -> psycopg.Connection:
    """Open a PostgreSQL connection using the DB_* settings from .env."""
    return psycopg.connect(require_conninfo(), row_factory=dict_row)


def _execute_many(conn: psycopg.Connection, query: str, rows: Iterable[tuple[Any, ...]]) -> None:
    """Run a multi-row statement using Psycopg 3's cursor API."""
    with conn.cursor() as cursor:
        cursor.executemany(query, rows)


def _fetch_one(query: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
    with get_connection() as conn:
        return conn.execute(query, params).fetchone()


def _fetch_all(query: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    with get_connection() as conn:
        return list(conn.execute(query, params).fetchall())


# ---------------------------------------------------------------------------
# Character CRUD
# ---------------------------------------------------------------------------


def get_character_by_name(name: str) -> dict[str, Any] | None:
    return _fetch_one("SELECT * FROM characters WHERE LOWER(name)=LOWER(%s)", (name,))


def list_characters(*, limit: int | None = 100, offset: int = 0) -> list[dict[str, Any]]:
    _validate_pagination(limit, offset, allow_unlimited=True)
    return _fetch_all(
        "SELECT * FROM characters ORDER BY name, character_id LIMIT %s OFFSET %s", (limit, offset)
    )


def search_characters(query: str, *, limit: int = 20) -> list[dict[str, Any]]:
    _validate_pagination(limit, 0)
    return _fetch_all(
        "SELECT * FROM characters WHERE name ILIKE %s OR fullname ILIKE %s OR title ILIKE %s ORDER BY name LIMIT %s",
        (f"%{query}%", f"%{query}%", f"%{query}%", limit),
    )


def create_character(
    *, name: str, rarity: int, element: str, weapon_type: str,
    fullname: str | None = None, title: str | None = None, description: str | None = None,
    element_code: str | None = None, weapon_type_code: str | None = None,
) -> dict[str, Any]:
    with get_connection() as conn:
        return conn.execute(
            """INSERT INTO characters (name, fullname, title, description, rarity, element, weapon_type,
                                       element_code, weapon_type_code)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            (name, fullname, title, description, rarity, element, weapon_type, element_code, weapon_type_code),
        ).fetchone()


def update_character(character_id: int, **fields: Any) -> dict[str, Any] | None:
    allowed = {"name", "fullname", "title", "description", "rarity", "element", "element_code", "weapon_type", "weapon_type_code"}
    return _update_row("characters", "character_id", character_id, fields, allowed)


def delete_character(character_id: int) -> bool:
    return _delete_row("characters", "character_id", character_id)


# ---------------------------------------------------------------------------
# Artifact CRUD. Piece names are stored separately from artifact set identity.
# ---------------------------------------------------------------------------


def get_artifact_by_name(name: str) -> dict[str, Any] | None:
    with get_connection() as conn:
        artifact = conn.execute(
            "SELECT * FROM artifacts WHERE LOWER(name)=LOWER(%s)", (name,)
        ).fetchone()
        if artifact is None:
            return None
        artifact_id = artifact["artifact_id"]
        artifact["rarities"] = [
            row["rarity"] for row in conn.execute(
                "SELECT rarity FROM artifact_rarities WHERE artifact_id=%s ORDER BY rarity",
                (artifact_id,),
            ).fetchall()
        ]
        artifact["pieces"] = {
            row["slot"]: row["piece_name"] for row in conn.execute(
                "SELECT slot, piece_name FROM artifact_pieces WHERE artifact_id=%s ORDER BY slot",
                (artifact_id,),
            ).fetchall()
        }
        return artifact


def list_artifacts(*, limit: int | None = 100, offset: int = 0) -> list[dict[str, Any]]:
    _validate_pagination(limit, offset, allow_unlimited=True)
    return _fetch_all(
        "SELECT * FROM artifacts ORDER BY name, artifact_id LIMIT %s OFFSET %s", (limit, offset)
    )


def create_artifact(
    *, name: str, rarities: Iterable[int], pieces: dict[str, str] | None = None,
    effect_1pc: str | None = None, effect_2pc: str | None = None,
    effect_4pc: str | None = None, game_version: str | None = None,
) -> dict[str, Any]:
    with get_connection() as conn:
        artifact = conn.execute(
            """INSERT INTO artifacts (name, effect_1pc, effect_2pc, effect_4pc, game_version)
               VALUES (%s,%s,%s,%s,%s) RETURNING *""",
            (name, effect_1pc, effect_2pc, effect_4pc, game_version),
        ).fetchone()
        artifact_id = artifact["artifact_id"]
        rarity_rows = [(artifact_id, int(rarity)) for rarity in sorted(set(rarities))]
        if rarity_rows:
            _execute_many(conn, 
                "INSERT INTO artifact_rarities (artifact_id, rarity) VALUES (%s,%s)", rarity_rows
            )
        piece_rows = [
            (artifact_id, slot, piece_name)
            for slot, piece_name in (pieces or {}).items()
            if piece_name
        ]
        if piece_rows:
            _execute_many(conn, 
                "INSERT INTO artifact_pieces (artifact_id, slot, piece_name) VALUES (%s,%s,%s)",
                piece_rows,
            )
        artifact["rarities"] = [
            row["rarity"] for row in conn.execute(
                "SELECT rarity FROM artifact_rarities WHERE artifact_id=%s ORDER BY rarity",
                (artifact_id,),
            ).fetchall()
        ]
        artifact["pieces"] = {
            row["slot"]: row["piece_name"] for row in conn.execute(
                "SELECT slot, piece_name FROM artifact_pieces WHERE artifact_id=%s ORDER BY slot",
                (artifact_id,),
            ).fetchall()
        }
        return artifact


def update_artifact(artifact_id: int, **fields: Any) -> dict[str, Any] | None:
    allowed_base = {"name", "effect_1pc", "effect_2pc", "effect_4pc", "game_version"}
    allowed_related = {"rarities", "pieces"}
    unknown = set(fields) - allowed_base - allowed_related
    if unknown:
        raise ValueError(f"Unsupported fields for artifacts: {sorted(unknown)}")
    base_fields = {key: fields.pop(key) for key in list(fields) if key in allowed_base}
    with get_connection() as conn:
        if base_fields:
            assignments = sql.SQL(", ").join(
                sql.SQL("{}=%s").format(sql.Identifier(key)) for key in base_fields
            )
            conn.execute(
                sql.SQL("UPDATE artifacts SET {}, updated_at=NOW() WHERE artifact_id=%s").format(assignments),
                (*base_fields.values(), artifact_id),
            )
        if "rarities" in fields:
            conn.execute("DELETE FROM artifact_rarities WHERE artifact_id=%s", (artifact_id,))
            rows = [(artifact_id, int(r)) for r in sorted(set(fields["rarities"]))]
            if rows:
                _execute_many(conn, 
                    "INSERT INTO artifact_rarities (artifact_id, rarity) VALUES (%s,%s)", rows
                )
        if "pieces" in fields:
            conn.execute("DELETE FROM artifact_pieces WHERE artifact_id=%s", (artifact_id,))
            rows = [(artifact_id, slot, name) for slot, name in fields["pieces"].items() if name]
            if rows:
                _execute_many(conn, 
                    "INSERT INTO artifact_pieces (artifact_id, slot, piece_name) VALUES (%s,%s,%s)", rows
                )
        artifact = conn.execute("SELECT * FROM artifacts WHERE artifact_id=%s", (artifact_id,)).fetchone()
        if artifact is None:
            return None
        artifact["rarities"] = [
            row["rarity"] for row in conn.execute(
                "SELECT rarity FROM artifact_rarities WHERE artifact_id=%s ORDER BY rarity",
                (artifact_id,),
            ).fetchall()
        ]
        artifact["pieces"] = {
            row["slot"]: row["piece_name"] for row in conn.execute(
                "SELECT slot, piece_name FROM artifact_pieces WHERE artifact_id=%s ORDER BY slot",
                (artifact_id,),
            ).fetchall()
        }
        return artifact


def delete_artifact(artifact_id: int) -> bool:
    return _delete_row("artifacts", "artifact_id", artifact_id)


# ---------------------------------------------------------------------------
# Weapon CRUD
# ---------------------------------------------------------------------------


def get_weapons_by_name(name: str) -> list[dict[str, Any]]:
    """Return all source variants when GenshinDB has duplicate display names."""
    return _fetch_all("SELECT * FROM weapons WHERE LOWER(name)=LOWER(%s) ORDER BY source_id", (name,))


def get_weapon_by_name(name: str) -> dict[str, Any] | None:
    """Return one matching weapon; use get_weapons_by_name for duplicate-name variants."""
    return _fetch_one("SELECT * FROM weapons WHERE LOWER(name)=LOWER(%s) ORDER BY source_id LIMIT 1", (name,))


def search_weapons(query: str, *, limit: int = 20) -> list[dict[str, Any]]:
    _validate_pagination(limit, 0)
    return _fetch_all(
        """SELECT * FROM weapons
           WHERE name ILIKE %s OR dupe_alias ILIKE %s
           ORDER BY name LIMIT %s""",
        (f"%{query}%", f"%{query}%", limit),
    )


def list_weapons(*, limit: int | None = 100, offset: int = 0) -> list[dict[str, Any]]:
    _validate_pagination(limit, offset, allow_unlimited=True)
    return _fetch_all("SELECT * FROM weapons ORDER BY name, weapon_id LIMIT %s OFFSET %s", (limit, offset))


def create_weapon(
    *, name: str, weapon_type: str, rarity: int, dupe_alias: str | None = None,
    best_refinement: str | None = None, subvalue: str | None = None,
    effect_name: str | None = None, effect: str | None = None,
    stats: Any = None, game_version: str | None = None,
    source_id: int | None = None, refinements: dict[str, Any] | None = None,
    description: str | None = None, weapon_type_code: str | None = None,
) -> dict[str, Any]:
    with get_connection() as conn:
        return conn.execute(
            """INSERT INTO weapons
               (name, dupe_alias, weapon_type, rarity, best_refinement, subvalue,
                             effect_name, effect, stats, game_version, source_id, refinements,
                             description, weapon_type_code)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            (name, dupe_alias, weapon_type, rarity, best_refinement, subvalue,
             effect_name, effect, Jsonb(stats) if stats is not None else None, game_version,
             source_id, Jsonb(refinements or {}), description, weapon_type_code),
        ).fetchone()


def update_weapon(weapon_id: int, **fields: Any) -> dict[str, Any] | None:
    allowed = {
        "name", "dupe_alias", "weapon_type", "rarity", "best_refinement", "subvalue",
        "effect_name", "effect", "stats", "game_version", "source_id", "source_file",
        "weapon_type_code", "effect_template_raw", "description", "description_raw",
        "base_attack_value", "main_stat_type", "base_stat_text", "refinements",
    }
    for json_field in ("stats", "refinements"):
        if json_field in fields and fields[json_field] is not None:
            fields[json_field] = Jsonb(fields[json_field])
    return _update_row("weapons", "weapon_id", weapon_id, fields, allowed)


def delete_weapon(weapon_id: int) -> bool:
    return _delete_row("weapons", "weapon_id", weapon_id)


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def _validate_pagination(limit: int | None, offset: int, *, allow_unlimited: bool = False) -> None:
    if not (allow_unlimited and limit is None) and (not isinstance(limit, int) or not 1 <= limit <= 1000):
        raise ValueError("limit must be an integer between 1 and 1000")
    if not isinstance(offset, int) or offset < 0:
        raise ValueError("offset must be a non-negative integer")


def _update_row(
    table: str, id_column: str, row_id: int, fields: dict[str, Any], allowed: set[str]
) -> dict[str, Any] | None:
    unknown = set(fields) - allowed
    if unknown:
        raise ValueError(f"Unsupported fields for {table}: {sorted(unknown)}")
    if not fields:
        with get_connection() as conn:
            return conn.execute(
                sql.SQL("SELECT * FROM {} WHERE {}=%s").format(
                    sql.Identifier(table), sql.Identifier(id_column)
                ), (row_id,),
            ).fetchone()
    assignments = sql.SQL(", ").join(
        sql.SQL("{}=%s").format(sql.Identifier(key)) for key in fields
    )
    query = sql.SQL("UPDATE {} SET {}, updated_at=NOW() WHERE {}=%s RETURNING *").format(
        sql.Identifier(table), assignments, sql.Identifier(id_column)
    )
    with get_connection() as conn:
        return conn.execute(query, (*fields.values(), row_id)).fetchone()


def _delete_row(table: str, id_column: str, row_id: int) -> bool:
    query = sql.SQL("DELETE FROM {} WHERE {}=%s RETURNING {}").format(
        sql.Identifier(table), sql.Identifier(id_column), sql.Identifier(id_column)
    )
    with get_connection() as conn:
        return conn.execute(query, (row_id,)).fetchone() is not None
