"""Store character roles from Prydwen's tier list in ``character_roles``."""

from __future__ import annotations

from typing import Any, Callable, Iterable, Optional

from kb.utils import norm_key


def persist_character_roles(
    entries: Iterable[dict[str, Any]],
    source_url: str,
    connect: Optional[Callable[[], Any]] = None,
) -> dict[str, Any]:
    """Replace ``character_roles`` with the parsed tier list in one transaction.

    Names are matched to ``characters`` case-insensitively. Names that are not in
    the catalog (e.g. "Traveler Pyro") are skipped and returned in ``unmatched``.
    """
    from kb.db import get_connection

    entries = list(entries)
    with (connect or get_connection)() as conn:
        rows = conn.execute("SELECT character_id, name FROM characters").fetchall()
        ids = {norm_key(row["name"]): row["character_id"] for row in rows}
        matched, unmatched = [], []
        for entry in entries:
            character_id = ids.get(norm_key(entry["name"]))
            if character_id is None:
                unmatched.append(entry["name"])
            else:
                matched.append((character_id, entry["role"], entry["tier"], list(entry["tags"]), source_url))
        if not matched:
            raise ValueError("Tidak ada karakter tier list yang cocok dengan katalog; data lama tidak ditimpa.")
        with conn.transaction():
            conn.execute("DELETE FROM character_roles")
            with conn.cursor() as cur:
                cur.executemany(
                    """INSERT INTO character_roles (character_id, role, tier, tags, source_url)
                       VALUES (%s, %s, %s, %s, %s)""",
                    matched,
                )
    return {
        "rows_saved": len(matched),
        "characters_saved": len({row[0] for row in matched}),
        "unmatched": sorted(set(unmatched)),
    }
