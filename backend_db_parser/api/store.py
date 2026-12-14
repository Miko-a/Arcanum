"""Accounts, sessions, conversations and messages.

``PostgresAppStore`` is used by the real server (tables in database/schema.sql).
``MemoryAppStore`` keeps everything in memory: unit tests and the frontend's
end-to-end test server use it.
"""

from __future__ import annotations

import itertools
import threading
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Callable, Optional, Protocol

DEFAULT_TITLE = "Chat baru"


class UsernameTaken(Exception):
    pass


class StoreUnavailable(Exception):
    """The database cannot be reached (HTTP 503)."""


@dataclass(frozen=True)
class User:
    id: int
    username: str
    role: str
    password_hash: str
    recovery_code_hash: str

    def identity(self) -> dict[str, Any]:
        return {"id": self.id, "username": self.username, "role": self.role}


@dataclass
class Conversation:
    id: int
    user_id: int
    title: str
    created_at: datetime
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title, "created_at": _iso(self.created_at), "updated_at": _iso(self.updated_at)}


@dataclass
class Message:
    id: int
    conversation_id: int
    role: str
    content: str
    sources: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"id": self.id, "role": self.role, "content": self.content}
        if self.role == "assistant":
            data["sources"] = self.sources
        return data


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _now() -> datetime:
    return datetime.now(timezone.utc)


class AppStore(Protocol):
    def create_user(self, username: str, password_hash: str, recovery_code_hash: str, role: str = "user") -> User: ...
    def user_by_username(self, username: str) -> Optional[User]: ...
    def set_credentials(self, user_id: int, password_hash: str, recovery_code_hash: str) -> None:
        """Replace password and recovery code and end every session of the user."""
    def create_session(self, token_hash: str, user_id: int, expires_at: datetime) -> None: ...
    def user_for_session(self, token_hash: str) -> Optional[User]: ...
    def delete_session(self, token_hash: str) -> None: ...
    def list_conversations(self, user_id: int) -> list[Conversation]: ...
    def create_conversation(self, user_id: int, title: str = DEFAULT_TITLE) -> Conversation: ...
    def get_conversation(self, user_id: int, conversation_id: int) -> Optional[Conversation]: ...
    def messages(self, conversation_id: int) -> list[Message]: ...
    def delete_conversation(self, user_id: int, conversation_id: int) -> bool: ...
    def add_exchange(self, user_id: int, conversation_id: int, question: str, answer: str,
                     sources: list[dict[str, Any]], metadata: dict[str, Any], title: str) -> bool:
        """Save a question and its answer. ``title`` replaces the title if these are the first messages.
        False if the conversation is gone or belongs to someone else."""


# ---------------------------------------------------------------------------
# In memory
# ---------------------------------------------------------------------------


class MemoryAppStore:
    def __init__(self, clock: Callable[[], datetime] = _now) -> None:
        self.clock = clock
        self._lock = threading.RLock()
        self._ids = itertools.count(1)
        self.users: dict[int, User] = {}
        self.sessions: dict[str, tuple[int, datetime]] = {}
        self.conversations: dict[int, Conversation] = {}
        self._messages: dict[int, list[Message]] = {}

    def create_user(self, username, password_hash, recovery_code_hash, role="user"):
        with self._lock:
            if self.user_by_username(username):
                raise UsernameTaken(username)
            user = User(next(self._ids), username, role, password_hash, recovery_code_hash)
            self.users[user.id] = user
            return user

    def user_by_username(self, username):
        with self._lock:
            return next((u for u in self.users.values() if u.username.lower() == username.lower()), None)

    def set_credentials(self, user_id, password_hash, recovery_code_hash):
        with self._lock:
            self.users[user_id] = replace(self.users[user_id], password_hash=password_hash,
                                          recovery_code_hash=recovery_code_hash)
            self.sessions = {t: s for t, s in self.sessions.items() if s[0] != user_id}

    def create_session(self, token_hash, user_id, expires_at):
        with self._lock:
            self.sessions[token_hash] = (user_id, expires_at)

    def user_for_session(self, token_hash):
        with self._lock:
            session = self.sessions.get(token_hash)
            if session is None or session[1] <= self.clock():
                return None
            return self.users.get(session[0])

    def delete_session(self, token_hash):
        with self._lock:
            self.sessions.pop(token_hash, None)

    def list_conversations(self, user_id):
        with self._lock:
            mine = [c for c in self.conversations.values() if c.user_id == user_id]
            return sorted(mine, key=lambda c: (c.updated_at, c.id), reverse=True)

    def create_conversation(self, user_id, title=DEFAULT_TITLE):
        with self._lock:
            now = self.clock()
            conversation = Conversation(next(self._ids), user_id, title, now, now)
            self.conversations[conversation.id] = conversation
            self._messages[conversation.id] = []
            return conversation

    def get_conversation(self, user_id, conversation_id):
        with self._lock:
            conversation = self.conversations.get(conversation_id)
            return conversation if conversation and conversation.user_id == user_id else None

    def messages(self, conversation_id):
        with self._lock:
            return list(self._messages.get(conversation_id, []))

    def delete_conversation(self, user_id, conversation_id):
        with self._lock:
            if self.get_conversation(user_id, conversation_id) is None:
                return False
            del self.conversations[conversation_id]
            del self._messages[conversation_id]
            return True

    def add_exchange(self, user_id, conversation_id, question, answer, sources, metadata, title):
        with self._lock:
            conversation = self.get_conversation(user_id, conversation_id)
            if conversation is None:
                return False
            messages = self._messages[conversation_id]
            if not messages:
                conversation.title = title
            messages.append(Message(next(self._ids), conversation_id, "user", question))
            messages.append(Message(next(self._ids), conversation_id, "assistant", answer, list(sources), dict(metadata)))
            conversation.updated_at = self.clock()
            return True


# ---------------------------------------------------------------------------
# PostgreSQL
# ---------------------------------------------------------------------------

_USER_COLUMNS = "user_id, username, role, password_hash, recovery_code_hash"


def _user(row: Optional[dict[str, Any]]) -> Optional[User]:
    if row is None:
        return None
    return User(row["user_id"], row["username"], row["role"], row["password_hash"], row["recovery_code_hash"])


def _conversation(row: Optional[dict[str, Any]]) -> Optional[Conversation]:
    if row is None:
        return None
    return Conversation(row["conversation_id"], row["user_id"], row["title"], row["created_at"], row["updated_at"])


class PostgresAppStore:
    def __init__(self, connect: Optional[Callable[[], Any]] = None) -> None:
        if connect is None:
            from kb.db import get_connection

            connect = get_connection
        self._raw_connect = connect

    def _connect(self) -> Any:
        import psycopg

        from kb.db import DatabaseConfigurationError

        try:
            return self._raw_connect()
        except (psycopg.OperationalError, DatabaseConfigurationError) as exc:
            raise StoreUnavailable(str(exc)) from exc

    def create_user(self, username, password_hash, recovery_code_hash, role="user"):
        import psycopg

        try:
            with self._connect() as conn:
                row = conn.execute(
                    f"""INSERT INTO app_users (username, password_hash, recovery_code_hash, role)
                        VALUES (%s, %s, %s, %s) RETURNING {_USER_COLUMNS}""",
                    (username, password_hash, recovery_code_hash, role),
                ).fetchone()
        except psycopg.errors.UniqueViolation as exc:
            raise UsernameTaken(username) from exc
        return _user(row)

    def user_by_username(self, username):
        with self._connect() as conn:
            return _user(conn.execute(
                f"SELECT {_USER_COLUMNS} FROM app_users WHERE LOWER(username) = LOWER(%s)", (username,)
            ).fetchone())

    def set_credentials(self, user_id, password_hash, recovery_code_hash):
        with self._connect() as conn:
            conn.execute(
                """UPDATE app_users SET password_hash = %s, recovery_code_hash = %s, updated_at = NOW()
                   WHERE user_id = %s""",
                (password_hash, recovery_code_hash, user_id),
            )
            conn.execute("DELETE FROM app_sessions WHERE user_id = %s", (user_id,))

    def create_session(self, token_hash, user_id, expires_at):
        with self._connect() as conn:
            conn.execute("DELETE FROM app_sessions WHERE expires_at <= NOW()")
            conn.execute(
                "INSERT INTO app_sessions (token_hash, user_id, expires_at) VALUES (%s, %s, %s)",
                (token_hash, user_id, expires_at),
            )

    def user_for_session(self, token_hash):
        with self._connect() as conn:
            return _user(conn.execute(
                """SELECT u.user_id, u.username, u.role, u.password_hash, u.recovery_code_hash
                   FROM app_sessions s JOIN app_users u USING (user_id)
                    WHERE s.token_hash = %s AND s.expires_at > NOW()""",
                (token_hash,),
            ).fetchone())

    def delete_session(self, token_hash):
        with self._connect() as conn:
            conn.execute("DELETE FROM app_sessions WHERE token_hash = %s", (token_hash,))

    def list_conversations(self, user_id):
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT * FROM conversations WHERE user_id = %s
                   ORDER BY updated_at DESC, conversation_id DESC""",
                (user_id,),
            ).fetchall()
        return [_conversation(row) for row in rows]

    def create_conversation(self, user_id, title=DEFAULT_TITLE):
        with self._connect() as conn:
            return _conversation(conn.execute(
                "INSERT INTO conversations (user_id, title) VALUES (%s, %s) RETURNING *", (user_id, title)
            ).fetchone())

    def get_conversation(self, user_id, conversation_id):
        with self._connect() as conn:
            return _conversation(conn.execute(
                "SELECT * FROM conversations WHERE conversation_id = %s AND user_id = %s",
                (conversation_id, user_id),
            ).fetchone())

    def messages(self, conversation_id):
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE conversation_id = %s ORDER BY message_id", (conversation_id,)
            ).fetchall()
        return [Message(r["message_id"], r["conversation_id"], r["role"], r["content"], r["sources"], r["metadata"])
                for r in rows]

    def delete_conversation(self, user_id, conversation_id):
        with self._connect() as conn:
            return conn.execute(
                "DELETE FROM conversations WHERE conversation_id = %s AND user_id = %s RETURNING conversation_id",
                (conversation_id, user_id),
            ).fetchone() is not None

    def add_exchange(self, user_id, conversation_id, question, answer, sources, metadata, title):
        from psycopg.types.json import Jsonb

        with self._connect() as conn:  # one transaction
            row = conn.execute(
                """UPDATE conversations c
                   SET updated_at = NOW(),
                       title = CASE WHEN EXISTS (SELECT 1 FROM messages m WHERE m.conversation_id = c.conversation_id)
                                    THEN c.title ELSE %s END
                   WHERE c.conversation_id = %s AND c.user_id = %s
                   RETURNING c.conversation_id""",
                (title, conversation_id, user_id),
            ).fetchone()
            if row is None:
                return False
            with conn.cursor() as cursor:
                cursor.executemany(
                    """INSERT INTO messages (conversation_id, role, content, sources, metadata)
                       VALUES (%s, %s, %s, %s, %s)""",
                    [
                        (conversation_id, "user", question, Jsonb([]), Jsonb({})),
                        (conversation_id, "assistant", answer, Jsonb(sources), Jsonb(metadata)),
                    ],
                )
            return True
