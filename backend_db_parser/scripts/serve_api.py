"""Run the API for the frontend.

Usage (from backend_db_parser/, with the database and Ollama running):
    python -m scripts.serve_api                 # http://localhost:8000, docs at /docs
    python -m scripts.serve_api --port 8000 --reload

Settings in .env (all optional):
    API_CORS_ORIGINS   frontend origins, comma separated (default http://localhost:3000)
    API_COOKIE_SECURE  true behind HTTPS
    API_SESSION_DAYS   session length (default 7)
    API_CHAT_TIMEOUT   seconds before /chat answers 504 (default 70)
"""

from __future__ import annotations

import argparse

import uvicorn


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the Arcanum API.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true", help="Restart when the code changes (development).")
    args = parser.parse_args()
    uvicorn.run("api.app:create_default_app", factory=True, host=args.host, port=args.port, reload=args.reload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
