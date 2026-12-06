from __future__ import annotations
import os, sys
from pathlib import Path
import psycopg
ROOT=Path(__file__).resolve().parents[1]
MIGRATION=ROOT/"database/migrations/001_actual_genshindb_source.sql"
def main():
    url=os.getenv("PG_APP_URL")
    if not url:
        print("Set PG_APP_URL to postgresql://.../genshin_build_advisor",file=sys.stderr); return 1
    sql=MIGRATION.read_text(encoding="utf-8")
    try:
        with psycopg.connect(url) as conn:
            conn.execute(sql, prepare=False)
        print("Database migration completed successfully.")
        return 0
    except Exception as exc:
        print(f"MIGRATION FAILED: {type(exc).__name__}: {exc}",file=sys.stderr); return 1
if __name__=="__main__": raise SystemExit(main())
