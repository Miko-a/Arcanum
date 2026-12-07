from __future__ import annotations
import os, sys
import psycopg
from kb.db import database_conninfo
from kb.paths import DATABASE_DIR
MIGRATION=DATABASE_DIR/"migrations/001_actual_genshindb_source.sql"
def main():
    url=database_conninfo()
    if not url:
        print("Fill in DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD in .env (see .env.example).",file=sys.stderr); return 1
    sql=MIGRATION.read_text(encoding="utf-8")
    try:
        with psycopg.connect(url) as conn:
            conn.execute(sql, prepare=False)
        print("Database migration completed successfully.")
        return 0
    except Exception as exc:
        print(f"MIGRATION FAILED: {type(exc).__name__}: {exc}",file=sys.stderr); return 1
if __name__=="__main__": raise SystemExit(main())
