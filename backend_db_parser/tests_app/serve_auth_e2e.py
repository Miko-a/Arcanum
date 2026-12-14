"""API server for the frontend's Playwright tests (frontend/playwright.config.ts).

Runs the real API on http://localhost:8100 with an in-memory store and a fixed
chat answer, so no database, Ollama or Groq is needed. Every start is empty.

Accounts (password e2e-only-password-123): user, reader (role user), admin.
Chat messages:
    fixture error        -> 500
    fixture timeout      -> 504
    fixture no sources   -> answer without sources
    anything else        -> "[Fixture test] ..." with the source "Test fixture · Guide fixture"

Run from the frontend folder (as Playwright does):
    ..\\.venv\\Scripts\\python.exe ..\\backend_db_parser\\tests_app\\serve_auth_e2e.py
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from api.app import Settings, create_app  # noqa: E402
from api.chat import ChatFailed, ChatReply, ChatTimeout  # noqa: E402
from api.security import hash_password, new_token, token_hash  # noqa: E402
from api.store import MemoryAppStore  # noqa: E402

PORT = 8100
PASSWORD = "e2e-only-password-123"
ACCOUNTS = (("user", "user"), ("reader", "user"), ("admin", "admin"))
FIXTURE_SOURCE = {"title": "Guide fixture", "source": "Test fixture", "url": "https://example.com/guide"}


class FixtureChat:
    def answer(self, message: str) -> ChatReply:
        text = message.strip().lower()
        if text == "fixture error":
            raise ChatFailed("fixture error")
        if text == "fixture timeout":
            raise ChatTimeout("fixture timeout")
        answer = f"[Fixture test] Jawaban untuk: {message}\nTeks ini harus tampil apa adanya: <script>alert(1)</script>"
        return ChatReply(answer=answer, sources=[] if text == "fixture no sources" else [dict(FIXTURE_SOURCE)])


def build_app():
    store = MemoryAppStore()
    password_hash = hash_password(PASSWORD)
    for username, role in ACCOUNTS:
        store.create_user(username, password_hash, token_hash(new_token()), role)
    settings = Settings(cors_origins=["http://localhost:3100", "http://127.0.0.1:3100"], chat_timeout=10)
    schema = os.getenv("ARCANUM_E2E_CATALOG_SCHEMA", "")
    if schema:
        if not re.fullmatch(r"test_catalog_[0-9a-f]{32}", schema):
            raise ValueError("Expected an isolated catalog test schema.")
        os.environ["PGOPTIONS"] = f"-c search_path={schema}"
        from kb.db import get_connection

        with get_connection() as conn:
            current = conn.execute("SELECT current_schema() AS name").fetchone()
            if current["name"] != schema:
                raise ValueError("The isolated catalog test schema does not exist.")
    return create_app(store, FixtureChat(), settings, enable_catalog=bool(schema))


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(build_app(), host="127.0.0.1", port=PORT)
