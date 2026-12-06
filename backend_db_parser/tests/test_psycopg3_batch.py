from pathlib import Path

from scripts.load_json import _executemany


class FakeCursor:
    def __init__(self):
        self.query = None
        self.params = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def executemany(self, query, params):
        self.query = query
        self.params = list(params)


class FakeConnection:
    def __init__(self):
        self.last_cursor = None

    def cursor(self):
        self.last_cursor = FakeCursor()
        return self.last_cursor


def test_importer_batch_execution_uses_cursor_executemany():
    conn = FakeConnection()
    rows = [(1, 4), (1, 5)]

    _executemany(conn, "INSERT INTO artifact_rarities VALUES (%s, %s)", rows)

    assert conn.last_cursor is not None
    assert conn.last_cursor.params == rows
    assert conn.last_cursor.query.startswith("INSERT INTO")


def test_crud_module_does_not_call_executemany_on_connection():
    root = Path(__file__).resolve().parents[1]
    source = (root / "kb" / "db.py").read_text(encoding="utf-8")

    assert "conn.executemany(" not in source
    assert "cursor.executemany(" in source
