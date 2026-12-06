from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class ParserPersistenceError(RuntimeError):
    """Raised when parser output cannot be persisted to PostgreSQL."""


def _parse_timestamp(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return None


def _entity_status(record: dict[str, Any], *, cross_category: bool = False) -> str:
    catalog_status = str(record.get("catalog_status") or "").casefold()
    item_type = str(record.get("item_type") or "").casefold()

    if cross_category or catalog_status == "cross_category_mention_review":
        return "cross_category_mismatch"
    if catalog_status == "composite_not_single_catalog_item" or item_type == "artifact_combination":
        return "composite_not_single_catalog_item"
    if record.get("catalog_match") is True or catalog_status == "matched":
        return "matched"
    if record.get("catalog_match") is None or catalog_status in {
        "catalog_not_available", "unresolved", "not_checked"
    }:
        return "unresolved"
    return "not_found_or_not_synced"


def _mention(
    entity_type: str,
    raw_name: Any,
    record: dict[str, Any],
    *,
    source_section: str,
    source_evidence: str | None = None,
    cross_category: bool = False,
    context: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    name = str(raw_name or "").strip()
    if not name:
        return None
    status = _entity_status(record, cross_category=cross_category)
    details = dict(context or {})
    # Keep source-level classification, conditions, percentages, refinement,
    # and the parser's own match decision for later review/debugging.
    details["parser_record"] = record
    return {
        "entity_type": entity_type,
        "raw_name": name,
        "match_status": status,
        "source_section": source_section,
        "source_evidence": source_evidence,
        "review_required": bool(record.get("review_required")) or status in {
            "not_found_or_not_synced", "cross_category_mismatch", "unresolved"
        },
        "details": details,
    }


def build_entity_mentions(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten parser output into mention rows without resolving database IDs."""
    mentions: list[dict[str, Any]] = []
    character = str(data.get("character") or "").strip()
    character_validation = data.get("character_validation") or {}
    if character:
        char_record = {
            "catalog_match": character_validation.get("catalog_match"),
            "catalog_status": character_validation.get("catalog_status"),
            "item_type": "character",
        }
        item = _mention(
            "character", character, char_record,
            source_section="character_identity",
            source_evidence=(data.get("source") or {}).get("page_title"),
            context={"character_validation": character_validation},
        )
        if item:
            mentions.append(item)

    build = data.get("build") or {}

    for record in build.get("weapon_overview_items") or []:
        item = _mention(
            "weapon", record.get("name"), record,
            source_section="weapon_overview",
            source_evidence=record.get("source_sentence") or record.get("reason"),
        )
        if item:
            mentions.append(item)

    weapon_recommendations = build.get("weapon_recommendations") or build.get("weapon_rankings") or {}
    for group_index, group in enumerate(weapon_recommendations.get("groups") or []):
        for row_index, record in enumerate(group.get("rows") or []):
            item = _mention(
                "weapon", record.get("weapon") or record.get("name"), record,
                source_section="weapon_recommendation",
                source_evidence=record.get("source_row_excerpt") or record.get("notes"),
                context={
                    "group_index": group_index,
                    "row_index": row_index,
                    "team_view": group.get("team_view"),
                    "ranking_method": group.get("ranking_method"),
                    "recommendation_type": group.get("recommendation_type"),
                },
            )
            if item:
                mentions.append(item)

    for profile_key, profile in (build.get("artifact_profiles") or {}).items():
        for item_index, record in enumerate(profile.get("items") or []):
            mention = _mention(
                "artifact", record.get("name"), record,
                source_section="artifact_profile",
                source_evidence=record.get("reason"),
                context={
                    "profile_key": profile_key,
                    "source_profile_label": profile.get("source_profile_label"),
                    "item_index": item_index,
                },
            )
            if mention:
                mentions.append(mention)

        for record in profile.get("cross_category_mentions") or []:
            actual = str(record.get("actual_catalog_category") or "").casefold()
            entity_type = "weapon" if actual == "weapon" else "artifact"
            mention = _mention(
                entity_type, record.get("name"), record,
                source_section="artifact_profile_cross_category",
                source_evidence=profile.get("raw_text"),
                cross_category=True,
                context={"profile_key": profile_key, "cross_category": record},
            )
            if mention:
                mentions.append(mention)

    for record in build.get("weapon_overview_cross_category_mentions") or []:
        actual = str(record.get("actual_catalog_category") or "").casefold()
        entity_type = "weapon" if actual == "weapon" else "artifact"
        mention = _mention(
            entity_type, record.get("name"), record,
            source_section="weapon_overview_cross_category",
            source_evidence=build.get("weapon_overview_source_text") or build.get("weapon_overview"),
            cross_category=True,
            context={"cross_category": record},
        )
        if mention:
            mentions.append(mention)

    return mentions


def _resolve_target(conn: Any, mention: dict[str, Any]) -> tuple[str | None, int | None, dict[str, Any]]:
    """Resolve the FK target while respecting the parser's catalog decision."""
    entity_type = mention["entity_type"]
    status = mention["match_status"]
    details = dict(mention.get("details") or {})
    raw_name = mention["raw_name"]

    if status != "matched":
        return None, None, details

    if entity_type == "character":
        row = conn.execute(
            "SELECT character_id, name FROM characters WHERE LOWER(name)=LOWER(%s) ORDER BY character_id LIMIT 1",
            (raw_name,),
        ).fetchone()
        if row:
            return row["name"], row["character_id"], details
    elif entity_type == "artifact":
        row = conn.execute(
            "SELECT artifact_id, name FROM artifacts WHERE LOWER(name)=LOWER(%s) ORDER BY artifact_id LIMIT 1",
            (raw_name,),
        ).fetchone()
        if row:
            return row["name"], row["artifact_id"], details
    elif entity_type == "weapon":
        rows = conn.execute(
            "SELECT weapon_id, name, dupe_alias, source_id FROM weapons WHERE LOWER(name)=LOWER(%s) ORDER BY weapon_id, source_id",
            (raw_name,),
        ).fetchall()
        if rows:
            # The mention table supports one weapon FK. Resolve to a stable
            # representative and retain all duplicate variants in JSONB.
            details["weapon_catalog_variants"] = [
                {
                    "weapon_id": row["weapon_id"],
                    "dupe_alias": row.get("dupe_alias"),
                    "source_id": row.get("source_id"),
                }
                for row in rows
            ]
            return rows[0]["name"], rows[0]["weapon_id"], details

    # The parser matched against the catalog snapshot, but the live reference
    # row cannot be found anymore. Do not violate the mention FK constraints.
    return None, None, details


def persist_parser_output(
    data: dict[str, Any],
    *,
    retrieval_mode: str,
    raw_html_path: str | None = None,
    raw_html_sha256: str | None = None,
) -> dict[str, Any]:
    """Persist a parser result, its document provenance, and entity mentions.

    The entire write is transactional. Re-running the same parser version with
    an identical current JSON output is idempotent and will not create a second
    parser_run.
    """
    if retrieval_mode not in {"live_fetch", "cache", "local_reparse", "manual"}:
        raise ParserPersistenceError(f"retrieval_mode tidak valid: {retrieval_mode!r}")

    character_name = str(data.get("character") or "").strip()
    source = data.get("source") or {}
    source_url = str(source.get("url") or "").strip()
    if not character_name or not source_url:
        raise ParserPersistenceError("Parser output wajib memiliki character dan source.url.")

    # Import the PostgreSQL driver only when a write is actually requested.
    # This keeps parser/entity-mapping unit tests and offline parsing independent
    # from the optional database runtime dependency.
    try:
        from psycopg.types.json import Jsonb
        from .db import get_connection
    except ModuleNotFoundError as exc:
        raise ParserPersistenceError(
            "Driver PostgreSQL belum terpasang. Jalankan `pip install -r requirements.txt`."
        ) from exc

    acquisition = data.get("acquisition") or {}
    raw_html_path = raw_html_path or acquisition.get("raw_html_file")
    raw_html_sha256 = raw_html_sha256 or source.get("content_sha256")
    if not raw_html_sha256 and raw_html_path:
        path = Path(raw_html_path)
        if path.is_file():
            raw_html_sha256 = hashlib.sha256(path.read_bytes()).hexdigest()

    fetched_at = _parse_timestamp(data.get("extracted_at_utc"))
    semantic_review_status = str(
        (data.get("review") or {}).get("semantic_review_status") or "pending"
    ).casefold()
    if semantic_review_status == "needs_correction":
        semantic_review_status = "needs_revision"
    if semantic_review_status not in {"pending", "approved", "rejected", "needs_revision"}:
        semantic_review_status = "pending"

    parsing_status = str((data.get("review") or {}).get("parsing_status") or "parsed")
    if parsing_status not in {"parsed", "parsed_with_warnings", "failed"}:
        parsing_status = "parsed_with_warnings"

    warnings: list[str] = []
    for value in [*((data.get("review") or {}).get("notes") or []), *(data.get("review_notes") or [])]:
        text = str(value).strip()
        if text and text not in warnings:
            warnings.append(text)

    catalog_import_id = (data.get("catalog") or {}).get("catalog_import_id")
    mentions = build_entity_mentions(data)

    try:
        with get_connection() as conn:
            character_row = conn.execute(
                "SELECT character_id, name FROM characters WHERE LOWER(name)=LOWER(%s) ORDER BY character_id LIMIT 1",
                (character_name,),
            ).fetchone()
            if character_row is None:
                raise ParserPersistenceError(
                    f"Karakter '{character_name}' tidak ditemukan di tabel characters. Pastikan katalog GenshinDB sudah diimpor."
                )

            document = conn.execute(
                """INSERT INTO prydwen_documents
                       (character_id, source_name, source_url, page_title,
                        source_last_updated, raw_html_path, raw_html_sha256,
                        first_fetched_at, last_fetched_at)
                   VALUES (%s, 'Prydwen', %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (source_url) DO UPDATE SET
                       character_id = EXCLUDED.character_id,
                       page_title = EXCLUDED.page_title,
                       source_last_updated = EXCLUDED.source_last_updated,
                       raw_html_path = COALESCE(EXCLUDED.raw_html_path, prydwen_documents.raw_html_path),
                       raw_html_sha256 = COALESCE(EXCLUDED.raw_html_sha256, prydwen_documents.raw_html_sha256),
                       first_fetched_at = COALESCE(prydwen_documents.first_fetched_at, EXCLUDED.first_fetched_at),
                       last_fetched_at = COALESCE(EXCLUDED.last_fetched_at, prydwen_documents.last_fetched_at),
                       updated_at = NOW()
                   RETURNING document_id""",
                (
                    character_row["character_id"], source_url, source.get("page_title"),
                    source.get("last_updated"), raw_html_path, raw_html_sha256,
                    fetched_at if retrieval_mode == "live_fetch" else None,
                    fetched_at if retrieval_mode == "live_fetch" else None,
                ),
            ).fetchone()
            document_id = document["document_id"]

            # A cached invocation should not duplicate an unchanged current run.
            existing = conn.execute(
                """SELECT parser_run_id FROM parser_runs
                   WHERE document_id=%s AND parser_version=%s
                     AND parser_output=%s AND is_current=TRUE
                   ORDER BY started_at DESC LIMIT 1""",
                (document_id, data.get("parser_version") or "unknown", Jsonb(data)),
            ).fetchone()
            if existing:
                return {
                    "document_id": document_id,
                    "parser_run_id": existing["parser_run_id"],
                    "entity_mentions_saved": 0,
                    "already_current": True,
                }

            conn.execute(
                "UPDATE parser_runs SET is_current=FALSE WHERE document_id=%s AND is_current=TRUE",
                (document_id,),
            )
            parser_run = conn.execute(
                """INSERT INTO parser_runs
                       (document_id, catalog_import_id, parser_version, schema_version,
                        retrieval_mode, parsing_status, semantic_review_status,
                        semantic_review_required, extraction_quality, metrics,
                        parser_output, warnings, is_current, completed_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, TRUE, NOW())
                   RETURNING parser_run_id""",
                (
                    document_id,
                    catalog_import_id,
                    data.get("parser_version") or "unknown",
                    data.get("schema_version"),
                    retrieval_mode,
                    parsing_status,
                    semantic_review_status,
                    bool((data.get("review") or {}).get("semantic_review_required", True)),
                    Jsonb(data.get("extraction_quality") or {}),
                    Jsonb(data.get("metrics") or {}),
                    Jsonb(data),
                    Jsonb(warnings),
                ),
            ).fetchone()
            parser_run_id = parser_run["parser_run_id"]

            saved_mentions = 0
            for mention in mentions:
                canonical_name, target_id, details = _resolve_target(conn, mention)
                status = mention["match_status"]
                if status == "matched" and target_id is None:
                    status = "not_found_or_not_synced"
                review_required = bool(mention["review_required"]) or status in {
                    "not_found_or_not_synced", "cross_category_mismatch", "unresolved"
                }

                matched_character_id = target_id if mention["entity_type"] == "character" and status == "matched" else None
                matched_artifact_id = target_id if mention["entity_type"] == "artifact" and status == "matched" else None
                matched_weapon_id = target_id if mention["entity_type"] == "weapon" and status == "matched" else None

                conn.execute(
                    """INSERT INTO parser_entity_mentions
                           (parser_run_id, entity_type, raw_name, canonical_name,
                            match_status, match_method, matched_character_id,
                            matched_artifact_id, matched_weapon_id, source_section,
                            source_evidence, review_required, details)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (
                        parser_run_id, mention["entity_type"], mention["raw_name"],
                        canonical_name, status,
                        "case_insensitive_exact_name" if status == "matched" else None,
                        matched_character_id, matched_artifact_id, matched_weapon_id,
                        mention.get("source_section"), mention.get("source_evidence"),
                        review_required, Jsonb(details),
                    ),
                )
                saved_mentions += 1

        return {
            "document_id": document_id,
            "parser_run_id": parser_run_id,
            "entity_mentions_saved": saved_mentions,
            "already_current": False,
        }
    except ParserPersistenceError:
        raise
    except Exception as exc:
        raise ParserPersistenceError(
            f"Gagal menyimpan hasil parser ke PostgreSQL: {type(exc).__name__}: {exc}"
        ) from exc
