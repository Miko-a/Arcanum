import os
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from api.app import COOKIE_NAME, create_app
from api.corpus import CorpusAdmin
from api.knowledge import KnowledgeAdmin
from api.security import token_hash
from api.store import MemoryAppStore
from kb.db import require_conninfo
from kb import db
from kb.embedding import EmbeddingError
from kb.paths import DATABASE_DIR
from kb.retrieval import PostgresChunkStore

HEADERS = {"X-Arcanum-Request": "1"}
REBUILD = "/admin/corpus/rebuild"


def sign_in(client, store, role):
    from datetime import datetime, timedelta, timezone

    user = store.create_user(role, "unused", "unused", role)
    token = f"{role}-test-token"
    store.create_session(token_hash(token), user.id, datetime.now(timezone.utc) + timedelta(hours=1))
    client.cookies.set(COOKIE_NAME, token)


def test_dashboard_and_job_endpoints_require_admin_and_csrf():
    store = MemoryAppStore()
    client = TestClient(create_app(store, object()))
    endpoints = [("GET", "/admin/dashboard"), ("POST", REBUILD), ("GET", f"{REBUILD}/1")]
    endpoints += [
        ("GET", "/admin/knowledge"), ("POST", "/admin/knowledge"),
        ("GET", "/admin/knowledge/1"), ("PUT", "/admin/knowledge/1"),
        ("PUT", "/admin/knowledge/1/activate"), ("DELETE", "/admin/knowledge/1"),
    ]
    for method, endpoint in endpoints:
        assert client.request(method, endpoint, headers=HEADERS).status_code == 401
    sign_in(client, store, "user")
    for method, endpoint in endpoints:
        assert client.request(method, endpoint, headers=HEADERS).status_code == 403
    sign_in(client, store, "admin")
    assert client.post(REBUILD).status_code == 403
    assert client.delete("/admin/knowledge/1").status_code == 403


@pytest.fixture
def postgres(monkeypatch):
    if os.getenv("ARCANUM_TEST_CORPUS_PG") != "1":
        pytest.skip("Set ARCANUM_TEST_CORPUS_PG=1 to test against an isolated PostgreSQL schema with pgvector.")
    dsn = require_conninfo()
    schema = f"test_corpus_{uuid4().hex}"
    identifier = sql.Identifier(schema)
    monkeypatch.setattr("api.corpus.WORKER_LOCK", int(uuid4().hex[:15], 16))
    monkeypatch.setattr("api.knowledge.IMPORT_LOCK", int(uuid4().hex[:15], 16))
    with psycopg.connect(dsn) as conn:
        assert conn.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector'").fetchone()
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(identifier))

    def connect():
        return psycopg.connect(dsn, row_factory=dict_row, options=f"-c search_path={schema},public")

    try:
        with connect() as conn:
            for file in ("schema.sql", "pgvector.sql"):
                conn.execute((DATABASE_DIR / file).read_text(encoding="utf-8"), prepare=False)
            conn.execute(
                """INSERT INTO app_users (username, password_hash, role, recovery_code_hash)
                   VALUES ('admin', 'unused', 'admin', 'unused')"""
            )
        yield connect
    finally:
        with psycopg.connect(dsn) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(identifier))


def guide(overview):
    return Jsonb({"character": "Raiden Shogun", "build": {"weapon_overview": overview}})


def test_catalog_requires_admin():
    store = MemoryAppStore()
    client = TestClient(create_app(store, object(), enable_catalog=True), headers=HEADERS)
    for resource in ("characters", "weapons", "artifacts"):
        assert client.get(f"/admin/{resource}").status_code == 401
    sign_in(client, store, "user")
    for resource in ("characters", "weapons", "artifacts"):
        target = f"/admin/{resource}"
        assert client.get(target).status_code == 403
        assert client.post(target, json={}).status_code == 403
        assert client.put(f"{target}/1", json={}).status_code == 403
        assert client.delete(f"{target}/1").status_code == 403
    sign_in(client, store, "admin")
    assert client.delete("/admin/characters/1", headers={"X-Arcanum-Request": "0"}).status_code == 403


def test_catalog_crud_lists_all_and_preserves_provenance(postgres, monkeypatch):
    monkeypatch.setattr(db, "get_connection", postgres)
    store = MemoryAppStore()
    admin = TestClient(create_app(store, object(), enable_catalog=True), headers=HEADERS)
    sign_in(admin, store, "admin")
    with postgres() as conn:
        conn.execute(
            """INSERT INTO weapons (name, rarity, weapon_type, source_id)
               SELECT 'Imported ' || n, 4, 'Sword', n FROM generate_series(1, 120) n"""
        )
    assert len(admin.get("/admin/weapons").json()) == 120

    fixtures = [
        ("characters", {"name": " Traveler ", "element": "None", "weapon_type": "Sword", "rarity": 5}),
        ("weapons", {"name": "Test Blade", "weapon_type": "Sword", "rarity": 4, "description": "A description."}),
        ("artifacts", {"name": "Test Set", "effect_2pc": "  "}),
    ]
    for resource, values in fixtures:
        endpoint = f"/admin/{resource}"
        created = admin.post(endpoint, json=values)
        assert created.status_code == 201
        saved = created.json()
        assert saved["name"] == values["name"].strip()
        assert admin.post(endpoint, json=values).status_code == 409
        target = f"{endpoint}/{saved['id']}"
        if resource == "artifacts":
            with postgres() as conn:
                conn.execute("INSERT INTO artifact_rarities VALUES (%s, 5)", (saved["id"],))
                conn.execute("INSERT INTO artifact_pieces VALUES (%s, 'flower', 'Test Flower')", (saved["id"],))
        updated = admin.put(target, json={**values, "name": "Updated " + saved["name"]})
        assert updated.json()["name"] == "Updated " + saved["name"]
        if resource == "characters":
            with postgres() as conn:
                row = conn.execute("SELECT element_code, weapon_type_code FROM characters").fetchone()
                assert row == {"element_code": "ELEMENT_NONE", "weapon_type_code": "WEAPON_SWORD_ONE_HAND"}
                conn.execute(
                    "INSERT INTO prydwen_documents (character_id, source_url) VALUES (%s, 'https://example.com/guide')",
                    (saved["id"],),
                )
            assert admin.delete(target).status_code == 409
            continue
        if resource == "weapons":
            assert updated.json()["description"] == "A description."
            assert admin.post(endpoint, json={**values, "name": updated.json()["name"], "dupe_alias": "Variant"}).status_code == 201
            assert admin.post(endpoint, json={**values, "rarity": 6}).status_code == 422
        if resource == "artifacts":
            assert updated.json()["effect_2pc"] is None
            artifact = db.get_artifact_by_name(updated.json()["name"])
            assert artifact["rarities"] == [5]
            assert artifact["pieces"] == {"flower": "Test Flower"}
        assert admin.delete(target).status_code == 204
        assert admin.put(target, json=values).status_code == 404
        assert admin.delete(target).status_code == 404

    imported = next(row for row in admin.get("/admin/weapons").json() if row["name"] == "Imported 1")
    response = admin.put(f"/admin/weapons/{imported['id']}", json={"name": "Imported 1", "weapon_type": "Polearm", "rarity": 4})
    assert response.status_code == 200
    with postgres() as conn:
        row = conn.execute("SELECT source_id, weapon_type_code FROM weapons WHERE weapon_id = %s", (imported["id"],)).fetchone()
        assert row == {"source_id": 1, "weapon_type_code": "WEAPON_POLE"}


def test_prydwen_crud_keeps_history_and_controls_chat_and_rebuild(postgres):
    class Embedder:
        def __init__(self, model):
            self.model = model

        def embed_documents(self, texts):
            return [[1.0] * 1024 for _ in texts]

    imports = []
    url = "https://www.prydwen.gg/genshin-impact/characters/raiden-shogun"

    def importer(character, source_url=None):
        imports.append((character, source_url))
        with postgres() as conn:
            document = conn.execute(
                """INSERT INTO prydwen_documents (character_id, source_url)
                   VALUES (1, %s) ON CONFLICT (source_url) DO UPDATE SET updated_at = NOW()
                   RETURNING document_id""",
                (url,),
            ).fetchone()
            conn.execute("UPDATE parser_runs SET is_current = FALSE WHERE document_id = %s", (document["document_id"],))
            conn.execute(
                """INSERT INTO parser_runs (document_id, parser_version, parsing_status, parser_output, is_current)
                   VALUES (%s, 'test', 'parsed', %s, true)""",
                (document["document_id"], guide(f"Guide revision {len(imports)}")),
            )
        return document["document_id"]

    with postgres() as conn:
        conn.execute("INSERT INTO characters (name, rarity, element, weapon_type) VALUES ('Raiden Shogun', 5, 'Electro', 'Polearm')")
    services = CorpusAdmin(postgres, Embedder, lambda *_: "ready")
    store = MemoryAppStore()
    app = create_app(store, object(), corpus=services, knowledge=KnowledgeAdmin(postgres, importer))
    admin = TestClient(app, headers=HEADERS)
    sign_in(admin, store, "admin")
    knowledge = "/admin/knowledge"
    assert admin.get(knowledge).json() == []
    created = admin.post(knowledge, json={"character": "Raiden Shogun"}).json()
    target = f"{knowledge}/{created['document_id']}"
    assert created["include_in_corpus"] is True
    assert len(admin.get(knowledge).json()) == 1
    assert "Guide revision 1" in admin.get(target).json()["sections"][0]["content"]
    job = admin.post(REBUILD).json()
    services.run_one(Event())
    search = PostgresChunkStore(model=job["embedding_model"], connect=postgres)
    assert search.chunks_for("Raiden Shogun")
    assert search.search_all([1.0] * 1024, 5)

    assert admin.delete(target).status_code == 204
    assert admin.get(target).json()["include_in_corpus"] is False
    assert not search.chunks_for("Raiden Shogun")
    assert not search.search_all([1.0] * 1024, 5)
    assert admin.get("/admin/dashboard").json()["guides"] == 0
    assert admin.post(REBUILD).status_code == 422
    with postgres() as conn:
        assert conn.execute("SELECT count(*) AS n FROM document_chunks").fetchone()["n"] == 1

    refreshed = admin.put(target).json()
    assert refreshed["document_id"] == created["document_id"] and refreshed["include_in_corpus"] is False
    assert refreshed["parser_run_id"] != created["parser_run_id"]
    assert imports == [("Raiden Shogun", None), ("Raiden Shogun", url)]
    with postgres() as conn:
        assert conn.execute("SELECT count(*) AS n FROM parser_runs").fetchone()["n"] == 2
    assert admin.put(f"{target}/activate").json()["include_in_corpus"] is True
    assert admin.post(REBUILD).status_code == 202
    services.run_one(Event())
    assert "Guide revision 2" in search.chunks_for("Raiden Shogun")[0].content


def test_rebuild_publishes_atomically_reuses_embeddings_and_recovers(postgres):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    class Embedder:
        fail = False
        calls = 0

        def __init__(self, model):
            self.model = model

        def embed_documents(self, texts):
            Embedder.calls += len(texts)
            if self.fail:
                raise EmbeddingError("offline")
            return [[1.0] * 1024 for _ in texts]

    service = CorpusAdmin(postgres, Embedder, lambda *_: "ready")
    store = MemoryAppStore()
    app = create_app(store, object(), corpus=service)
    admin = TestClient(app, headers=HEADERS)
    sign_in(admin, store, "admin")
    assert admin.post(REBUILD).status_code == 422
    with postgres() as conn:
        conn.execute("INSERT INTO characters (name, rarity, element, weapon_type) VALUES ('Raiden Shogun', 5, 'Electro', 'Polearm')")
        conn.execute("INSERT INTO prydwen_documents (character_id, source_url) VALUES (1, 'https://example.com/raiden')")
        conn.execute(
            """INSERT INTO parser_runs (document_id, parser_version, parsing_status, parser_output, is_current)
               VALUES (1, 'test', 'parsed', %s, true)""", (guide("First guide."),),
        )

    barrier = Barrier(2)

    def submit():
        client = TestClient(app, headers=HEADERS, cookies=admin.cookies)
        barrier.wait()
        return client.post(REBUILD)

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: submit(), range(2)))
    assert sorted(response.status_code for response in responses) == [202, 409]
    job = admin.get("/admin/dashboard").json()["latest_job"]
    assert job["status"] == "queued"
    service.run_one(Event())
    assert admin.get(f"{REBUILD}/{job['job_id']}").json()["status"] == "succeeded"
    chunks = PostgresChunkStore(model=job["embedding_model"], connect=postgres)
    old = chunks.chunks_for("Raiden Shogun")
    assert len(old) == 1 and "First guide." in old[0].content
    assert admin.get("/admin/dashboard").json()["embedded_chunks"] == 1
    assert admin.post(REBUILD).status_code == 202
    service.run_one(Event())
    assert Embedder.calls == 1

    with postgres() as conn:
        conn.execute("UPDATE parser_runs SET parser_output = %s", (guide("Updated guide."),))
    Embedder.fail = True
    failed = admin.post(REBUILD).json()
    service.run_one(Event())
    assert admin.get(f"{REBUILD}/{failed['job_id']}").json()["status"] == "failed"
    assert chunks.chunks_for("Raiden Shogun") == old
    Embedder.fail = False
    retry = admin.post(REBUILD).json()
    service.run_one(Event())
    assert admin.get(f"{REBUILD}/{retry['job_id']}").json()["status"] == "succeeded"
    assert "Updated guide." in chunks.chunks_for("Raiden Shogun")[0].content

    interrupted = admin.post(REBUILD).json()
    with postgres() as conn:
        conn.execute("UPDATE corpus_rebuild_jobs SET status = 'embedding' WHERE job_id = %s", (interrupted["job_id"],))
    service.run_one(Event())
    assert admin.get(f"{REBUILD}/{interrupted['job_id']}").json()["status"] == "failed"
    assert admin.get(f"{REBUILD}/999").status_code == 404

    queued = admin.post(REBUILD).json()
    with TestClient(app, cookies=admin.cookies) as restarted_api:
        deadline = monotonic() + 5
        while monotonic() < deadline:
            job = restarted_api.get(f"{REBUILD}/{queued['job_id']}").json()
            if job["status"] in ("succeeded", "failed"):
                break
            sleep(0.05)
        assert job["status"] == "succeeded"
