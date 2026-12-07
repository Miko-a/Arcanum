from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from kb.db import database_conninfo
from kb.paths import DATABASE_DIR

CORE_SCHEMA_PATH = DATABASE_DIR / "schema.sql"
PGVECTOR_SCHEMA_PATH = DATABASE_DIR / "pgvector.sql"


def read_sql(path: Path) -> str:
    if not path.is_file():
        raise FileNotFoundError(f"SQL schema file was not found: {path}")
    return path.read_text(encoding="utf-8")


def create_database_if_missing(admin_conninfo: str, database_name: str) -> bool:
    """Create the target database if it does not exist. Returns True if created."""
    with psycopg.connect(admin_conninfo, autocommit=True) as connection:
        exists = connection.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s",
            (database_name,),
        ).fetchone()

        if exists:
            print(f"Database '{database_name}' already exists; it will not be dropped.")
            return False

        connection.execute(
            sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name))
        )
        print(f"Created database '{database_name}'.")
        return True


def apply_schema(database_conninfo: str, include_pgvector: bool) -> None:
    core_schema = read_sql(CORE_SCHEMA_PATH)

    with psycopg.connect(database_conninfo) as connection:
        # psycopg uses the simple-query protocol for this multi-statement SQL file.
        connection.execute(core_schema, prepare=False)
        print("Applied core relational schema.")

        if include_pgvector:
            vector_schema = read_sql(PGVECTOR_SCHEMA_PATH)
            connection.execute(vector_schema, prepare=False)
            print("Applied pgvector schema and created chunk_embeddings.")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Create the Genshin Build Advisor PostgreSQL database and initialize its schema. "
            "The script is non-destructive: it never drops an existing database or table."
        )
    )
    parser.add_argument(
        "--admin-url",
        default=os.getenv("PG_ADMIN_URL") or database_conninfo(dbname="postgres"),
        help=(
            "Admin connection string (default: the DB_* settings from .env, connecting to the "
            "'postgres' maintenance database)."
        ),
    )
    parser.add_argument(
        "--database",
        default=os.getenv("DB_NAME", "genshin_build_advisor"),
        help="Target database name (default: genshin_build_advisor).",
    )
    parser.add_argument(
        "--with-pgvector",
        action="store_true",
        help="Also install the vector extension and create the chunk_embeddings table.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if not args.admin_url:
        print(
            "ERROR: Fill in DB_HOST, DB_PORT, DB_USER, DB_PASSWORD in .env (see .env.example), "
            "or pass --admin-url. Do not put credentials in source code.",
            file=sys.stderr,
        )
        return 2

    try:
        create_database_if_missing(args.admin_url, args.database)

        target_conninfo = make_conninfo(args.admin_url, dbname=args.database)
        apply_schema(target_conninfo, args.with_pgvector)

    except (psycopg.Error, OSError, ValueError) as exc:
        print(f"DATABASE INITIALIZATION FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        if args.with_pgvector:
            print(
                "If the error mentions extension 'vector', install pgvector on the PostgreSQL server, "
                "then rerun the command.",
                file=sys.stderr,
            )
        return 1

    print("Database initialization completed successfully.")
    print(f"Database : {args.database}")
    print(f"pgvector : {'enabled' if args.with_pgvector else 'not enabled yet'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
