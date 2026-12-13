"""Admin operations for imported Prydwen documents."""

from __future__ import annotations

import logging
from typing import Annotated
from urllib.parse import urlsplit

import psycopg
import requests
from fastapi import APIRouter, Depends, HTTPException, Path, Response
from pydantic import BaseModel, Field

from kb.chunking import build_chunks
from kb.db import DatabaseConfigurationError, get_connection
from kb.parser_persistence import ParserPersistenceError, persist_parser_output
from kb.utils import load_json
from prydwen import acquire

logger = logging.getLogger(__name__)
IMPORT_LOCK = 709_381_422
GUIDES = """SELECT d.document_id, ch.name AS character, d.page_title, d.source_url,
                   d.source_last_updated, d.include_in_corpus, d.last_fetched_at,
                   r.parser_run_id, r.parser_version, r.parsing_status, r.semantic_review_status,
                   (SELECT count(*) FROM document_chunks c WHERE c.parser_run_id = r.parser_run_id
                    AND c.embedding_status <> 'excluded') AS chunk_count
            FROM prydwen_documents d JOIN characters ch USING (character_id)
            LEFT JOIN parser_runs r ON r.document_id = d.document_id AND r.is_current"""


class GuideCreate(BaseModel):
    character: str = Field(min_length=1, max_length=160)


GuideId = Annotated[int, Path(ge=1, le=2**63 - 1)]


def import_guide(character: str, source_url: str | None = None) -> int:
    try:
        catalog, _ = acquire.load_catalog()
    except acquire.AcquisitionError as exc:
        raise HTTPException(503, "Katalog GenshinDB belum tersedia. Impor katalog terlebih dahulu.") from exc
    try:
        canonical = acquire.resolve_canonical_character(character, catalog)
    except acquire.AcquisitionError as exc:
        raise HTTPException(422, str(exc)) from exc

    try:
        if source_url:
            acquire.check_prydwen_url(source_url)
            parsed = urlsplit(source_url)
            if parsed.scheme != "https" or not parsed.path.startswith("/genshin-impact/characters/"):
                raise acquire.AcquisitionError("URL sumber panduan tidak valid.")
            index = {"characters": [{"name": canonical, "url": source_url}]}
        else:
            index = load_json(acquire.PRYDWEN_INDEX_PATH, {})
            if not acquire.resolve_prydwen_page(canonical, index or {}):
                html, _ = acquire.request_prydwen(acquire.INDEX_URL)
                index = acquire.sync_prydwen_index(html)
            if not acquire.resolve_prydwen_page(canonical, index):
                raise HTTPException(404, "Panduan karakter ini tidak ditemukan di direktori Prydwen.")

        _, result, mode = acquire.acquire_character(canonical, catalog, refresh=True, index_override=index)
        if (result.get("review") or {}).get("parsing_status") == "failed" or not build_chunks(result):
            raise HTTPException(422, "Hasil parser Prydwen belum menghasilkan rekomendasi build.")

        metadata = result.setdefault("catalog", {})
        for target, source in (
            ("catalog_import_id", "catalog_import_id"),
            ("dataset_version", "catalog_dataset_version"),
            ("payload_sha256", "payload_sha256"),
        ):
            if metadata.get(target) is None and catalog.get(source) is not None:
                metadata[target] = catalog[source]
        return persist_parser_output(result, retrieval_mode=mode)["document_id"]
    except (acquire.AcquisitionError, requests.RequestException, OSError, ValueError) as exc:
        logger.warning("Prydwen import failed for %s", canonical, exc_info=True)
        raise HTTPException(502, "Panduan Prydwen gagal diambil atau diparse. Coba lagi atau periksa log API.") from exc
    except ParserPersistenceError as exc:
        logger.warning("Prydwen persistence failed for %s", canonical, exc_info=True)
        raise HTTPException(503, "Hasil parser gagal disimpan ke PostgreSQL.") from exc


class KnowledgeAdmin:
    def __init__(self, connect=get_connection, importer=import_guide):
        self.connect = connect
        self.importer = importer

    def list_guides(self) -> list[dict]:
        with self.connect() as conn:
            return conn.execute(GUIDES + " ORDER BY ch.name, d.document_id").fetchall()

    def get_guide(self, document_id: int) -> dict:
        with self.connect() as conn:
            guide = self.fetch(conn, document_id)
            sections = []
            if guide["parsing_status"] in {"parsed", "parsed_with_warnings"}:
                row = conn.execute(
                    "SELECT parser_output FROM parser_runs WHERE parser_run_id = %s", (guide["parser_run_id"],)
                ).fetchone()
                if row:
                    sections = [
                        {"title": chunk["section_title"], "content": chunk["content"]}
                        for chunk in build_chunks(row["parser_output"])
                    ]
            return {**guide, "sections": sections}

    @staticmethod
    def fetch(conn, document_id: int) -> dict:
        row = conn.execute(GUIDES + " WHERE d.document_id = %s", (document_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Panduan tidak ditemukan.")
        return row

    def save(self, *, character: str | None = None, document_id: int | None = None) -> dict:
        with self.connect() as conn:
            if not conn.execute("SELECT pg_try_advisory_lock(%s) AS acquired", (IMPORT_LOCK,)).fetchone()["acquired"]:
                raise HTTPException(409, "Impor panduan lain sedang berjalan.")

            if document_id is not None:
                guide = self.fetch(conn, document_id)
                conn.commit()
                refreshed_id = self.importer(guide["character"], guide["source_url"])
                return self.fetch(conn, refreshed_id)

            guide = conn.execute(
                GUIDES + """ WHERE LOWER(ch.name) = LOWER(%s) AND r.parsing_status <> 'failed'
                             ORDER BY d.include_in_corpus DESC, d.document_id DESC LIMIT 1""",
                (character,),
            ).fetchone()
            if guide is not None and guide["include_in_corpus"]:
                return guide
            conn.commit()
            saved_id = guide["document_id"] if guide else self.importer(character)
            conn.execute(
                "UPDATE prydwen_documents SET include_in_corpus = TRUE, updated_at = NOW() WHERE document_id = %s",
                (saved_id,),
            )
            return self.fetch(conn, saved_id)

    def remove(self, document_id: int) -> None:
        with self.connect() as conn:
            found = conn.execute(
                """UPDATE prydwen_documents SET include_in_corpus = FALSE, updated_at = NOW()
                   WHERE document_id = %s RETURNING document_id""",
                (document_id,),
            ).fetchone()
            if found is None:
                raise HTTPException(404, "Panduan tidak ditemukan.")

    def activate(self, document_id: int) -> dict:
        with self.connect() as conn:
            guide = self.fetch(conn, document_id)
            if guide["parsing_status"] not in {"parsed", "parsed_with_warnings"}:
                raise HTTPException(422, "Perbarui panduan dari Prydwen sebelum mengaktifkannya.")
            conn.execute(
                "UPDATE prydwen_documents SET include_in_corpus = TRUE, updated_at = NOW() WHERE document_id = %s",
                (document_id,),
            )
            return self.fetch(conn, document_id)


def knowledge_router(service: KnowledgeAdmin | None, current_admin) -> APIRouter:
    router = APIRouter(prefix="/admin/knowledge", tags=["admin"], dependencies=[Depends(current_admin)])

    async def knowledge():
        if service is None:
            raise HTTPException(503, "Layanan panduan tidak tersedia.")
        try:
            yield service
        except (psycopg.errors.UndefinedColumn, psycopg.errors.UndefinedTable):
            raise HTTPException(503, "Jalankan scripts.init_database untuk menyiapkan panduan admin.") from None
        except (psycopg.Error, DatabaseConfigurationError):
            raise HTTPException(503, "Data panduan tidak dapat diakses.") from None

    @router.get("")
    def list_guides(admin: KnowledgeAdmin = Depends(knowledge)) -> list[dict]:
        return admin.list_guides()

    @router.post("")
    def add_guide(body: GuideCreate, admin: KnowledgeAdmin = Depends(knowledge)) -> dict:
        return admin.save(character=body.character.strip())

    @router.get("/{document_id}")
    def get_guide(document_id: GuideId, admin: KnowledgeAdmin = Depends(knowledge)) -> dict:
        return admin.get_guide(document_id)

    @router.put("/{document_id}")
    def refresh_guide(document_id: GuideId, admin: KnowledgeAdmin = Depends(knowledge)) -> dict:
        return admin.save(document_id=document_id)

    @router.put("/{document_id}/activate")
    def activate_guide(document_id: GuideId, admin: KnowledgeAdmin = Depends(knowledge)) -> dict:
        return admin.activate(document_id)

    @router.delete("/{document_id}", status_code=204)
    def remove_guide(document_id: GuideId, admin: KnowledgeAdmin = Depends(knowledge)) -> Response:
        admin.remove(document_id)
        return Response(status_code=204)

    return router
