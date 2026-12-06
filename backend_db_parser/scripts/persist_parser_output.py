from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kb.parser_persistence import ParserPersistenceError, persist_parser_output  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Persist an existing Prydwen parser JSON result into PostgreSQL."
    )
    parser.add_argument("json_file", type=Path, help="Path to the processed parser JSON file")
    parser.add_argument(
        "--retrieval-mode",
        choices=("live_fetch", "cache", "local_reparse", "manual"),
        default="manual",
        help="Provenance mode for the parser run (default: manual).",
    )
    parser.add_argument("--raw-html", type=Path, help="Optional raw HTML path for document provenance")
    args = parser.parse_args()

    json_path = args.json_file if args.json_file.is_absolute() else ROOT / args.json_file
    if not json_path.is_file():
        print(f"Parser JSON tidak ditemukan: {json_path}", file=sys.stderr)
        return 2

    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
        raw_html_path = None
        if args.raw_html:
            raw_html_path = str(args.raw_html if args.raw_html.is_absolute() else ROOT / args.raw_html)
        elif isinstance(data.get("acquisition"), dict):
            raw_html_path = data["acquisition"].get("raw_html_file")

        result = persist_parser_output(
            data,
            retrieval_mode=args.retrieval_mode,
            raw_html_path=raw_html_path,
            raw_html_sha256=(data.get("source") or {}).get("content_sha256"),
        )
    except (OSError, json.JSONDecodeError, ParserPersistenceError, ValueError) as exc:
        print(f"PERSIST FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    print("Parser output successfully persisted to PostgreSQL.")
    print(f"Document ID         : {result['document_id']}")
    print(f"Parser Run ID       : {result['parser_run_id']}")
    print(f"Entity mentions     : {result['entity_mentions_saved']}")
    print(f"Already current     : {result['already_current']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
