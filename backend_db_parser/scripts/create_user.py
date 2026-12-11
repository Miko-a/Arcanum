"""Create an account in app_users. The only way to create an admin (POST /auth/register makes users).

Usage (from backend_db_parser/):
    python -m scripts.create_user admin --admin     # asks for the password
The recovery code is printed once; keep it to reset the password later.
"""

from __future__ import annotations

import argparse
import getpass
import re
import sys

from api.app import USERNAME_PATTERN
from api.security import hash_password, new_token, token_hash
from api.store import PostgresAppStore, StoreUnavailable, UsernameTaken


def main() -> int:
    parser = argparse.ArgumentParser(description="Create an Arcanum account.")
    parser.add_argument("username")
    parser.add_argument("--admin", action="store_true", help="Give the account the admin role.")
    args = parser.parse_args()

    if not re.fullmatch(USERNAME_PATTERN, args.username):
        print("Username: 3-40 characters, starts with a letter or digit; letters, digits, . _ - only.", file=sys.stderr)
        return 1
    password = getpass.getpass("Password (12-256 characters): ")
    if not 12 <= len(password) <= 256:
        print("The password must be 12-256 characters long.", file=sys.stderr)
        return 1
    if getpass.getpass("Repeat password: ") != password:
        print("The passwords do not match.", file=sys.stderr)
        return 1

    code = new_token()
    role = "admin" if args.admin else "user"
    try:
        user = PostgresAppStore().create_user(args.username, hash_password(password), token_hash(code), role)
    except UsernameTaken:
        print(f"Username '{args.username}' is already taken.", file=sys.stderr)
        return 1
    except StoreUnavailable as exc:
        print(f"CREATE USER FAILED: {exc}", file=sys.stderr)
        return 1
    print(f"Created {role} '{user.username}' (id {user.id}).")
    print(f"Recovery code (shown once): {code}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
