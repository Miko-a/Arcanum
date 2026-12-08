from __future__ import annotations

from datetime import date, datetime
from typing import Any, Iterable



class CatalogProviderError(RuntimeError):
    """Raised when the database-backed GenshinDB catalog is unavailable."""


def _iso_timestamp(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def build_parser_catalog(
    *,
    character_rows: Iterable[dict[str, Any]],
    artifact_rows: Iterable[dict[str, Any]],
    weapon_rows: Iterable[dict[str, Any]],
    import_row: dict[str, Any] | None,
) -> dict[str, Any]:
    """Build the legacy parser catalog shape from rows fetched from PostgreSQL.

    The parser requires canonical names only. Weapon rows are deduplicated by
    display name because the source catalog may contain multiple records with
    the same display name but different source IDs/aliases.
    """
    character_rows = list(character_rows)
    artifact_rows = list(artifact_rows)
    weapon_rows = list(weapon_rows)
    characters = sorted({str(row["name"]).strip() for row in character_rows if row.get("name")})
    artifact_sets = sorted({str(row["name"]).strip() for row in artifact_rows if row.get("name")})
    weapons = sorted({str(row["name"]).strip() for row in weapon_rows if row.get("name")})

    if not characters:
        raise CatalogProviderError(
            "Tabel characters kosong. Jalankan scripts/load_json.py terlebih dahulu."
        )
    if not artifact_sets:
        raise CatalogProviderError(
            "Tabel artifacts kosong. Jalankan scripts/load_json.py terlebih dahulu."
        )
    if not weapons:
        raise CatalogProviderError(
            "Tabel weapons kosong. Jalankan scripts/load_json.py terlebih dahulu."
        )
    if import_row is None:
        raise CatalogProviderError(
            "Tidak ditemukan catalog_import berstatus completed. Impor GenshinDB terlebih dahulu."
        )

    return {
        "catalog_source": "GenshinDB PostgreSQL reference catalog",
        "catalog_api_version": import_row.get("source_api_version"),
        "catalog_dataset_version": import_row.get("source_dataset_version"),
        "catalog_import_id": import_row.get("catalog_import_id"),
        "synced_at_utc": _iso_timestamp(import_row.get("imported_at")),
        "payload_sha256": import_row.get("payload_sha256"),
        "characters": characters,
        "artifact_sets": artifact_sets,
        "weapons": weapons,
        "counts": {
            "characters": len(characters),
            "artifact_sets": len(artifact_sets),
            "weapons": len(weapons),
            "weapon_records": len(weapon_rows),
        },
    }


def load_catalog_from_database() -> dict[str, Any]:
    """Load parser catalog names and latest successful import metadata from PostgreSQL."""
    try:
        # Lazy import keeps offline parser/unit-test use independent from the
        # PostgreSQL driver; the driver is required only when DB access is used.
        from .db import get_connection

        with get_connection() as conn:
            character_rows = conn.execute(
                "SELECT name FROM characters ORDER BY name"
            ).fetchall()
            artifact_rows = conn.execute(
                "SELECT name FROM artifacts ORDER BY name"
            ).fetchall()
            weapon_rows = conn.execute(
                "SELECT name FROM weapons ORDER BY name, source_id"
            ).fetchall()
            import_row = conn.execute(
                """SELECT catalog_import_id, source_api_version,
                          source_dataset_version, imported_at, payload_sha256
                   FROM catalog_imports
                   WHERE import_status = 'completed'
                   ORDER BY imported_at DESC, catalog_import_id DESC
                   LIMIT 1"""
            ).fetchone()
    except Exception as exc:
        # Keep database driver details in the exception chain but show a concise
        # actionable message to the acquisition CLI.
        raise CatalogProviderError(
            f"Gagal membaca GenshinDB catalog dari PostgreSQL: {type(exc).__name__}: {exc}"
        ) from exc

    return build_parser_catalog(
        character_rows=character_rows,
        artifact_rows=artifact_rows,
        weapon_rows=weapon_rows,
        import_row=import_row,
    )
