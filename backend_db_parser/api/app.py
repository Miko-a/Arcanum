"""HTTP API for the frontend (contract: docs/API.md).

Run:  python -m scripts.serve_api           (http://localhost:8000, docs at /docs)

Implemented: /auth/*, /conversations, /chat, the admin dashboard, Prydwen guides and the reference catalog.
"""

from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Annotated, Optional

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Path, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, field_validator

from api.catalog import catalog_router
from api.chat import ChatFailed, ChatService, ChatTimeout, ChatUnavailable
from api.corpus import CorpusAdmin
from api.knowledge import KnowledgeAdmin, knowledge_router
from api.security import AttemptLimiter, hash_password, new_token, same_hash, token_hash, verify_password_or_dummy
from api.store import DEFAULT_TITLE, AppStore, StoreUnavailable, User, UsernameTaken
from kb.db import DatabaseConfigurationError

COOKIE_NAME = "arcanum_session"
CSRF_HEADER = "X-Arcanum-Request"
USERNAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{2,39}$"
TITLE_LENGTH = 80
MAX_ID = 2**63 - 1


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    return default if value is None else value.strip().lower() in {"1", "true", "yes"}


@dataclass
class Settings:
    cors_origins: list[str] = field(default_factory=lambda: ["http://localhost:3000"])
    cookie_secure: bool = False
    session_days: int = 7
    chat_timeout: float = 70.0  # the frontend gives up after 75 s

    @classmethod
    def from_env(cls) -> "Settings":
        from dotenv import load_dotenv

        from kb.paths import ROOT

        load_dotenv(ROOT / ".env", override=False)
        origins = os.getenv("API_CORS_ORIGINS", "http://localhost:3000")
        return cls(
            cors_origins=[o.strip() for o in origins.split(",") if o.strip()],
            cookie_secure=_env_bool("API_COOKIE_SECURE", False),
            session_days=int(os.getenv("API_SESSION_DAYS", "7")),
            chat_timeout=float(os.getenv("API_CHAT_TIMEOUT", "70")),
        )


# ---------------------------------------------------------------------------
# Request bodies
# ---------------------------------------------------------------------------


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=256)


class RegisterBody(BaseModel):
    username: str = Field(pattern=USERNAME_PATTERN)
    password: str = Field(min_length=12, max_length=256)


class ResetBody(RegisterBody):
    recovery_code: str = Field(min_length=1, max_length=256)


class ChatBody(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    conversation_id: int = Field(ge=1, le=MAX_ID)

    @field_validator("message")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message is empty")
        return value


ConversationId = Annotated[int, Path(ge=1, le=MAX_ID)]


def conversation_title(message: str) -> str:
    title = re.sub(r"\s+", " ", message).strip()
    return title if len(title) <= TITLE_LENGTH else title[: TITLE_LENGTH - 1].rstrip() + "…"


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------


def create_app(
    store: AppStore,
    chat: ChatService,
    settings: Optional[Settings] = None,
    *,
    limiter: Optional[AttemptLimiter] = None,
    corpus: Optional[CorpusAdmin] = None,
    knowledge: Optional[KnowledgeAdmin] = None,
    enable_catalog: bool = False,
) -> FastAPI:
    settings = settings or Settings()
    limiter = limiter or AttemptLimiter()
    app = FastAPI(
        title="Arcanum API", version="1.0", description="Backend for the Genshin Build Advisor frontend.",
        lifespan=corpus.lifespan if corpus is not None else None,
    )

    @app.middleware("http")
    async def require_csrf_header(request: Request, call_next):
        # A cross-site form cannot set custom headers, and the CORS preflight limits other origins.
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.headers.get(CSRF_HEADER) != "1":
            return JSONResponse({"detail": f"Missing {CSRF_HEADER} header."}, status_code=403)
        return await call_next(request)

    # Added last, so it is the outermost layer: error responses keep their CORS headers.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Content-Type", CSRF_HEADER],
    )

    @app.exception_handler(StoreUnavailable)
    async def store_unavailable(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"detail": "Database tidak dapat dihubungi."}, status_code=503)

    # -- sessions -----------------------------------------------------------

    def start_session(response: Response, user: User) -> None:
        token = new_token()
        expires = datetime.now(timezone.utc) + timedelta(days=settings.session_days)
        store.create_session(token_hash(token), user.id, expires)
        response.set_cookie(
            COOKIE_NAME, token, max_age=settings.session_days * 86400, httponly=True,
            samesite="lax", secure=settings.cookie_secure, path="/",
        )

    def current_user(request: Request) -> User:
        token = request.cookies.get(COOKIE_NAME)
        user = store.user_for_session(token_hash(token)) if token else None
        if user is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Belum login atau sesi sudah habis.")
        return user

    def current_admin(user: User = Depends(current_user)) -> User:
        if user.role != "admin":
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Khusus admin.")
        return user

    app.include_router(knowledge_router(knowledge, current_admin))
    if enable_catalog:
        app.include_router(catalog_router(current_admin))

    def attempt_key(kind: str, request: Request, username: str) -> str:
        client = request.client.host if request.client else "?"
        return f"{kind}:{client}:{username.lower()}"

    # -- auth ---------------------------------------------------------------

    @app.post("/auth/login", tags=["auth"])
    def login(body: LoginBody, request: Request, response: Response) -> dict:
        key = attempt_key("login", request, body.username)
        if limiter.blocked(key):
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Terlalu banyak percobaan. Coba lagi dalam 15 menit.")
        user = store.user_by_username(body.username)
        if not verify_password_or_dummy(body.password, user.password_hash if user else None):
            limiter.fail(key)
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Username atau password salah.")
        limiter.reset(key)
        start_session(response, user)
        return user.identity()

    @app.post("/auth/register", status_code=status.HTTP_201_CREATED, tags=["auth"])
    def register(body: RegisterBody) -> dict:
        code = new_token()
        try:
            user = store.create_user(body.username, hash_password(body.password), token_hash(code))
        except UsernameTaken:
            raise HTTPException(status.HTTP_409_CONFLICT, "Username sudah dipakai.") from None
        return {"username": user.username, "recovery_code": code}

    @app.post("/auth/reset-password", tags=["auth"])
    def reset_password(body: ResetBody, request: Request) -> dict:
        key = attempt_key("reset", request, body.username)
        if limiter.blocked(key):
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Terlalu banyak percobaan. Coba lagi dalam 15 menit.")
        user = store.user_by_username(body.username)
        if user is None or not same_hash(body.recovery_code, user.recovery_code_hash):
            limiter.fail(key)
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Username atau kode pemulihan salah.")
        limiter.reset(key)
        code = new_token()
        store.set_credentials(user.id, hash_password(body.password), token_hash(code))  # also ends old sessions
        return {"username": user.username, "recovery_code": code}

    @app.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT, tags=["auth"])
    def logout(request: Request) -> Response:
        token = request.cookies.get(COOKIE_NAME)
        if token:
            store.delete_session(token_hash(token))
        response = Response(status_code=status.HTTP_204_NO_CONTENT)
        response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="lax", secure=settings.cookie_secure)
        return response

    @app.get("/auth/me", tags=["auth"])
    def me(user: User = Depends(current_user)) -> dict:
        return user.identity()

    @app.get("/admin/me", tags=["admin"])
    def admin_me(user: User = Depends(current_admin)) -> dict:
        return user.identity()

    async def admin_corpus(_user: User = Depends(current_admin)):
        if corpus is None:
            raise HTTPException(503, "Layanan corpus tidak tersedia.")
        try:
            yield corpus
        except (psycopg.errors.UndefinedColumn, psycopg.errors.UndefinedTable):
            raise HTTPException(503, "Jalankan scripts.init_database untuk menyiapkan dashboard corpus.") from None
        except (psycopg.Error, DatabaseConfigurationError):
            raise HTTPException(503, "Data corpus tidak dapat diakses. Periksa database dan log API.") from None

    @app.get("/admin/dashboard", tags=["admin"])
    def admin_dashboard(service: CorpusAdmin = Depends(admin_corpus)) -> dict:
        return service.dashboard()

    @app.post("/admin/corpus/rebuild", tags=["admin"], status_code=status.HTTP_202_ACCEPTED)
    def rebuild_corpus(
        user: User = Depends(current_admin), service: CorpusAdmin = Depends(admin_corpus),
    ) -> dict:
        return service.enqueue(user.id)

    @app.get("/admin/corpus/rebuild/{job_id}", tags=["admin"])
    def corpus_job(job_id: ConversationId, service: CorpusAdmin = Depends(admin_corpus)) -> dict:
        return service.get_job(job_id)

    # -- conversations ------------------------------------------------------

    @app.get("/conversations", tags=["conversations"])
    def list_conversations(user: User = Depends(current_user)) -> list[dict]:
        return [c.to_dict() for c in store.list_conversations(user.id)]

    @app.post("/conversations", status_code=status.HTTP_201_CREATED, tags=["conversations"])
    def create_conversation(user: User = Depends(current_user)) -> dict:
        return store.create_conversation(user.id, DEFAULT_TITLE).to_dict()

    @app.get("/conversations/{conversation_id}", tags=["conversations"])
    def get_conversation(conversation_id: ConversationId, user: User = Depends(current_user)) -> dict:
        conversation = store.get_conversation(user.id, conversation_id)
        if conversation is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Percakapan tidak ditemukan.")
        return {**conversation.to_dict(), "messages": [m.to_dict() for m in store.messages(conversation.id)]}

    @app.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["conversations"])
    def delete_conversation(conversation_id: ConversationId, user: User = Depends(current_user)) -> Response:
        if not store.delete_conversation(user.id, conversation_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Percakapan tidak ditemukan.")
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    # -- chat ---------------------------------------------------------------

    @app.post("/chat", tags=["chat"])
    async def post_chat(body: ChatBody, user: User = Depends(current_user)) -> dict:
        if await run_in_threadpool(store.get_conversation, user.id, body.conversation_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Percakapan tidak ditemukan.")
        try:
            reply = await asyncio.wait_for(run_in_threadpool(chat.answer, body.message), settings.chat_timeout)
        except (asyncio.TimeoutError, ChatTimeout):
            raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, "Jawaban terlalu lama diproses.") from None
        except ChatUnavailable as exc:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, f"Layanan RAG belum siap: {exc}") from None
        except ChatFailed:
            raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Jawaban gagal dibuat.") from None
        saved = await run_in_threadpool(
            store.add_exchange, user.id, body.conversation_id, body.message, reply.answer,
            reply.sources, reply.metadata, conversation_title(body.message),
        )
        if not saved:  # deleted while the answer was being made
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Percakapan tidak ditemukan.")
        return {"answer": reply.answer, "sources": reply.sources}

    return app


def create_default_app() -> FastAPI:
    """PostgreSQL store + RAG pipeline, configured from backend_db_parser/.env."""
    from api.chat import RAGChat
    from api.store import PostgresAppStore

    return create_app(
        PostgresAppStore(), RAGChat(), Settings.from_env(),
        corpus=CorpusAdmin(), knowledge=KnowledgeAdmin(), enable_catalog=True,
    )
