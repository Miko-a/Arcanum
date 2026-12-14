"""HTTP API (api/app.py) with the in-memory store and a fake chat service."""

import time
import unittest
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from api.app import COOKIE_NAME, Settings, conversation_title, create_app
from api.chat import ChatFailed, ChatReply, ChatTimeout, ChatUnavailable, RAGChat
from api.security import AttemptLimiter, hash_password, new_token, token_hash, verify_password
from api.store import MemoryAppStore, StoreUnavailable

PASSWORD = "correct-horse-battery"
HEADERS = {"X-Arcanum-Request": "1"}
SOURCE = {"title": "Furina - Weapon ranking", "source": "Prydwen", "url": "https://example.com/furina"}


class FakeChat:
    def __init__(self):
        self.error = None
        self.delay = 0.0
        self.questions = []

    def answer(self, message):
        self.questions.append(message)
        if self.delay:
            time.sleep(self.delay)
        if self.error:
            raise self.error
        return ChatReply(f"Jawaban: {message}", [dict(SOURCE)], {"mode": "llm"})


class ApiTestCase(unittest.TestCase):
    def setUp(self):
        self.store = MemoryAppStore()
        self.chat = FakeChat()
        self.limiter = AttemptLimiter(limit=3)
        settings = Settings(cors_origins=["http://localhost:3000"], chat_timeout=0.5)
        self.app = create_app(self.store, self.chat, settings, limiter=self.limiter)
        self.client = TestClient(self.app, headers=HEADERS)
        self.codes = {}
        for name, role in (("alice", "user"), ("bob", "user"), ("root", "admin")):
            code = new_token()
            self.store.create_user(name, hash_password(PASSWORD), token_hash(code), role)
            self.codes[name] = code

    def login(self, username="alice", client=None):
        client = client or self.client
        response = client.post("/auth/login", json={"username": username, "password": PASSWORD})
        self.assertEqual(response.status_code, 200, response.text)
        return response

    def other_client(self):
        return TestClient(self.app, headers=HEADERS)


class AuthTests(ApiTestCase):
    def test_login_sets_an_http_only_cookie_and_me_reads_it(self):
        response = self.login()
        self.assertEqual(response.json(), {"id": 1, "username": "alice", "role": "user"})
        cookie = response.headers["set-cookie"]
        self.assertIn(f"{COOKIE_NAME}=", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=lax", cookie)
        token = self.client.cookies[COOKIE_NAME]
        self.assertEqual(len(token), 43)
        self.assertNotIn(token, self.store.sessions)  # only the hash is stored
        self.assertEqual(self.client.get("/auth/me").json()["username"], "alice")

    def test_username_is_case_insensitive(self):
        self.assertEqual(self.login("ALICE").json()["username"], "alice")

    def test_wrong_password_unknown_user_and_no_session(self):
        for username in ("alice", "nobody"):
            response = self.client.post("/auth/login", json={"username": username, "password": "wrong"})
            self.assertEqual(response.status_code, 401)
        self.assertEqual(self.client.get("/auth/me").status_code, 401)
        self.client.cookies.set(COOKIE_NAME, "forged")
        self.assertEqual(self.client.get("/auth/me").status_code, 401)

    def test_too_many_failures_return_429_until_the_window_passes(self):
        for _ in range(3):
            self.client.post("/auth/login", json={"username": "alice", "password": "wrong"})
        blocked = self.client.post("/auth/login", json={"username": "alice", "password": PASSWORD})
        self.assertEqual(blocked.status_code, 429)
        self.limiter.window = 0  # expire the failures
        self.login()

    def test_expired_session(self):
        self.login()
        token = self.client.cookies[COOKIE_NAME]
        user_id, _ = self.store.sessions[token_hash(token)]
        self.store.sessions[token_hash(token)] = (user_id, datetime.now(timezone.utc) - timedelta(seconds=1))
        self.assertEqual(self.client.get("/auth/me").status_code, 401)

    def test_logout_ends_the_session(self):
        self.login()
        token = self.client.cookies[COOKIE_NAME]
        self.assertEqual(self.client.post("/auth/logout").status_code, 204)
        self.assertEqual(self.store.sessions, {})
        self.client.cookies.set(COOKIE_NAME, token)  # an old copy of the cookie no longer works
        self.assertEqual(self.client.get("/auth/me").status_code, 401)
        self.assertEqual(self.client.post("/auth/logout").status_code, 204)  # without a session

    def test_register(self):
        response = self.client.post("/auth/register", json={"username": "mobile.signup", "password": "fixture-password-123"})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["username"], "mobile.signup")
        self.assertEqual(len(response.json()["recovery_code"]), 43)
        user = self.store.user_by_username("mobile.signup")
        self.assertEqual(user.role, "user")
        self.assertTrue(verify_password("fixture-password-123", user.password_hash))
        self.assertEqual(user.recovery_code_hash, token_hash(response.json()["recovery_code"]))

    def test_register_errors(self):
        taken = self.client.post("/auth/register", json={"username": "Alice", "password": "long-enough-password"})
        self.assertEqual(taken.status_code, 409)
        for body in (
            {"username": "ab", "password": "long-enough-password"},
            {"username": ".dot-first", "password": "long-enough-password"},
            {"username": "spaces here", "password": "long-enough-password"},
            {"username": "x" * 41, "password": "long-enough-password"},
            {"username": "fine.name", "password": "short"},
            {"username": "fine.name", "password": "p" * 257},
        ):
            self.assertEqual(self.client.post("/auth/register", json=body).status_code, 422, body)

    def test_reset_password(self):
        self.login()
        old_code = self.codes["alice"]
        body = {"username": "alice", "password": "a-brand-new-password", "recovery_code": old_code}
        response = self.client.post("/auth/reset-password", json=body)
        self.assertEqual(response.status_code, 200)
        new_code = response.json()["recovery_code"]
        self.assertNotEqual(new_code, old_code)
        self.assertEqual(self.client.get("/auth/me").status_code, 401)  # old sessions end
        self.assertEqual(self.client.post("/auth/reset-password", json=body).status_code, 401)  # old code is spent
        ok = self.client.post("/auth/login", json={"username": "alice", "password": "a-brand-new-password"})
        self.assertEqual(ok.status_code, 200)

    def test_reset_password_errors(self):
        wrong = {"username": "alice", "password": "a-brand-new-password", "recovery_code": "nope"}
        self.assertEqual(self.client.post("/auth/reset-password", json=wrong).status_code, 401)
        missing = {"username": "nobody", "password": "a-brand-new-password", "recovery_code": self.codes["alice"]}
        self.assertEqual(self.client.post("/auth/reset-password", json=missing).status_code, 401)
        for _ in range(2):
            self.client.post("/auth/reset-password", json=wrong)
        good = {**wrong, "recovery_code": self.codes["alice"]}
        self.assertEqual(self.client.post("/auth/reset-password", json=good).status_code, 429)

    def test_admin_me(self):
        self.assertEqual(self.client.get("/admin/me").status_code, 401)
        self.login("alice")
        self.assertEqual(self.client.get("/admin/me").status_code, 403)
        admin = self.other_client()
        self.login("root", admin)
        self.assertEqual(admin.get("/admin/me").json()["role"], "admin")


class RequestRuleTests(ApiTestCase):
    def test_changes_need_the_arcanum_header(self):
        bare = TestClient(self.app)
        response = bare.post("/auth/login", json={"username": "alice", "password": PASSWORD})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(bare.get("/docs").status_code, 200)  # reads do not

    def test_cors_allows_the_frontend_with_credentials(self):
        preflight = self.client.options("/chat", headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-arcanum-request",
        })
        self.assertEqual(preflight.status_code, 200)
        self.assertEqual(preflight.headers["access-control-allow-origin"], "http://localhost:3000")
        self.assertEqual(preflight.headers["access-control-allow-credentials"], "true")
        error = self.client.get("/auth/me", headers={"Origin": "http://localhost:3000"})
        self.assertEqual(error.status_code, 401)
        self.assertEqual(error.headers["access-control-allow-origin"], "http://localhost:3000")
        other = self.client.get("/auth/me", headers={"Origin": "http://evil.example"})
        self.assertNotIn("access-control-allow-origin", other.headers)

    def test_database_down_is_503(self):
        def broken(*args, **kwargs):
            raise StoreUnavailable("down")

        self.store.user_by_username = broken
        response = self.client.post("/auth/login", json={"username": "alice", "password": PASSWORD})
        self.assertEqual(response.status_code, 503)


class ConversationTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.login()

    def new_conversation(self, client=None):
        response = (client or self.client).post("/conversations")
        self.assertEqual(response.status_code, 201)
        return response.json()

    def test_needs_a_session(self):
        guest = TestClient(self.app, headers=HEADERS)
        self.assertEqual(guest.get("/conversations").status_code, 401)
        self.assertEqual(guest.post("/conversations").status_code, 401)
        self.assertEqual(guest.post("/chat", json={"message": "hi", "conversation_id": 1}).status_code, 401)

    def test_create_chat_reopen_and_list(self):
        conversation = self.new_conversation()
        self.assertEqual(conversation["title"], "Chat baru")
        self.assertTrue(conversation["created_at"].endswith("Z"))
        self.assertEqual(self.client.get("/conversations").json(), [conversation])

        reply = self.client.post("/chat", json={"message": "Panduan build Mualani?", "conversation_id": conversation["id"]})
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.json(), {"answer": "Jawaban: Panduan build Mualani?", "sources": [SOURCE]})
        self.client.post("/chat", json={"message": "Senjata alternatif?", "conversation_id": conversation["id"]})

        detail = self.client.get(f"/conversations/{conversation['id']}").json()
        self.assertEqual(detail["title"], "Panduan build Mualani?")  # first message, not the second
        self.assertGreaterEqual(detail["updated_at"], conversation["updated_at"])
        self.assertEqual([(m["role"], m["content"]) for m in detail["messages"]], [
            ("user", "Panduan build Mualani?"), ("assistant", "Jawaban: Panduan build Mualani?"),
            ("user", "Senjata alternatif?"), ("assistant", "Jawaban: Senjata alternatif?"),
        ])
        self.assertNotIn("sources", detail["messages"][0])
        self.assertEqual(detail["messages"][1]["sources"], [SOURCE])
        self.assertNotIn("metadata", detail["messages"][1])  # stored, not sent

    def test_list_is_newest_first(self):
        first, second = self.new_conversation(), self.new_conversation()
        self.client.post("/chat", json={"message": "halo", "conversation_id": first["id"]})
        ids = [c["id"] for c in self.client.get("/conversations").json()]
        self.assertEqual(ids, [first["id"], second["id"]])

    def test_other_users_get_404(self):
        conversation = self.new_conversation()
        bob = self.other_client()
        self.login("bob", bob)
        self.assertEqual(bob.get("/conversations").json(), [])
        self.assertEqual(bob.get(f"/conversations/{conversation['id']}").status_code, 404)
        self.assertEqual(bob.delete(f"/conversations/{conversation['id']}").status_code, 404)
        self.assertEqual(bob.post("/chat", json={"message": "x", "conversation_id": conversation["id"]}).status_code, 404)
        self.assertEqual(self.chat.questions, [])  # the RAG is not run for someone else's conversation
        self.assertEqual(self.client.get(f"/conversations/{conversation['id']}").status_code, 200)

    def test_delete(self):
        conversation = self.new_conversation()
        self.client.post("/chat", json={"message": "halo", "conversation_id": conversation["id"]})
        self.assertEqual(self.client.delete(f"/conversations/{conversation['id']}").status_code, 204)
        self.assertEqual(self.client.get(f"/conversations/{conversation['id']}").status_code, 404)
        self.assertEqual(self.client.delete(f"/conversations/{conversation['id']}").status_code, 404)
        self.assertEqual(self.client.get("/conversations").json(), [])

    def test_bad_ids(self):
        for bad in ("0", "abc", str(2**63)):
            self.assertEqual(self.client.get(f"/conversations/{bad}").status_code, 422, bad)


class ChatTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.login()
        self.conversation_id = self.client.post("/conversations").json()["id"]

    def send(self, message):
        return self.client.post("/chat", json={"message": message, "conversation_id": self.conversation_id})

    def test_multiline_message_is_kept(self):
        self.assertEqual(self.send("Furina\nsupport?").json()["answer"], "Jawaban: Furina\nsupport?")
        self.assertEqual(self.chat.questions, ["Furina\nsupport?"])

    def test_invalid_messages(self):
        for message in ("", "   \n ", "x" * 4001):
            self.assertEqual(self.send(message).status_code, 422)
        self.assertEqual(self.client.post("/chat", json={"message": "hi"}).status_code, 422)
        self.assertEqual(self.client.post("/chat", json={"message": "hi", "conversation_id": 999}).status_code, 404)

    def test_service_errors(self):
        for error, expected in (
            (ChatUnavailable("no key"), 503),
            (ChatFailed("empty"), 500),
            (ChatTimeout("slow"), 504),
        ):
            self.chat.error = error
            self.assertEqual(self.send("halo").status_code, expected)
        self.chat.error = None
        self.chat.delay = 1.0  # longer than chat_timeout
        self.assertEqual(self.send("halo").status_code, 504)
        detail = self.client.get(f"/conversations/{self.conversation_id}").json()
        self.assertEqual((detail["messages"], detail["title"]), ([], "Chat baru"))  # failures save nothing

    def test_long_first_message_title(self):
        self.send("a " * 100)
        title = self.client.get("/conversations").json()[0]["title"]
        self.assertEqual(len(title), 80)
        self.assertTrue(title.endswith("…"))
        self.assertEqual(conversation_title("  Furina\n\nsupport?  "), "Furina support?")


class FakeAnswer:
    def __init__(self, text):
        self.answer, self.status, self.mode, self.fallback_reason = text, "ok", "llm", None
        self.grounding, self.timings_ms = None, {"total": 10.0}
        self.sources = []


class FakePipeline:
    def __init__(self, text="jawaban", error=None):
        self.text, self.error = text, error
        self.retriever = type("R", (), {"resolver": None, "item_resolver": None})()

    def ask(self, message):
        if self.error:
            raise self.error
        return FakeAnswer(self.text)


class RAGChatTests(unittest.TestCase):
    def test_answer_and_metadata(self):
        reply = RAGChat(lambda: FakePipeline(), require_groq=False).answer("halo")
        self.assertEqual((reply.answer, reply.sources), ("jawaban", []))
        self.assertEqual(reply.metadata["mode"], "llm")

    def test_pipeline_is_created_once(self):
        made = []
        chat = RAGChat(lambda: made.append(1) or FakePipeline(), require_groq=False)
        chat.answer("a")
        chat.answer("b")
        self.assertEqual(made, [1])

    def test_failures(self):
        from kb.embedding import EmbeddingError

        with self.assertRaises(ChatFailed):
            RAGChat(lambda: FakePipeline(text="  "), require_groq=False).answer("halo")
        with self.assertRaises(ChatUnavailable):
            RAGChat(lambda: FakePipeline(error=EmbeddingError("Ollama mati")), require_groq=False).answer("halo")

        def broken_factory():
            raise EmbeddingError("Ollama mati")

        chat = RAGChat(broken_factory, require_groq=False)
        with self.assertRaises(ChatUnavailable):
            chat.answer("halo")
        chat._factory = lambda: FakePipeline()  # tried again on the next question
        self.assertEqual(chat.answer("halo").answer, "jawaban")


class SecurityTests(unittest.TestCase):
    def test_password_hash(self):
        stored = hash_password("secret-password", n=2**10)
        self.assertTrue(stored.startswith("scrypt$1024$"))
        self.assertTrue(verify_password("secret-password", stored))
        self.assertFalse(verify_password("Secret-password", stored))
        self.assertNotEqual(stored, hash_password("secret-password", n=2**10))  # salted
        self.assertFalse(verify_password("x", "not-a-hash"))

    def test_limiter_window(self):
        now = [0.0]
        limiter = AttemptLimiter(limit=2, window=60, clock=lambda: now[0])
        limiter.fail("k")
        limiter.fail("k")
        self.assertTrue(limiter.blocked("k"))
        self.assertFalse(limiter.blocked("other"))
        now[0] = 61
        self.assertFalse(limiter.blocked("k"))


if __name__ == "__main__":
    unittest.main()
