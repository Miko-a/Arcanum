"""Parse the Prydwen HTML fixtures and persist them as parser runs (offline, no HTTP).

The fixtures in tests/fixtures/prydwen/ are build-only page snapshots. Loading
them gives every team member the same starting data for chunking and embedding
without scraping Prydwen. Safe to rerun: the output is deterministic, so an
unchanged fixture reuses the current parser run instead of creating a new one.

Usage (from backend_db_parser/):
    python -m scripts.load_fixtures
"""

from __future__ import annotations

import hashlib
import sys

from kb.catalog_provider import CatalogProviderError, load_catalog_from_database
from kb.parser_persistence import ParserPersistenceError, persist_parser_output
from kb.paths import PRYDWEN_FIXTURES_DIR, ROOT
from kb.utils import norm_key
from prydwen.parser import extract_build

PRYDWEN_CHARACTER_URL = "https://www.prydwen.gg/genshin-impact/characters/{}"


def main() -> int:
    try:
        catalog = load_catalog_from_database()
    except CatalogProviderError as exc:
        print(f"LOAD FIXTURES FAILED: {exc}", file=sys.stderr)
        return 1

    names_by_key = {norm_key(name): name for name in catalog["characters"]}
    fixtures = sorted(PRYDWEN_FIXTURES_DIR.glob("*.html"))
    if not fixtures:
        print(f"No HTML fixtures found in {PRYDWEN_FIXTURES_DIR}", file=sys.stderr)
        return 1

    failures = 0
    for path in fixtures:
        slug = path.stem
        character = names_by_key.get(norm_key(slug))
        if character is None:
            print(f"{slug:<16} SKIPPED: no catalog character matches this file name", file=sys.stderr)
            failures += 1
            continue
        html = path.read_text(encoding="utf-8")
        sha256 = hashlib.sha256(html.encode("utf-8")).hexdigest()
        try:
            result = extract_build(
                html=html,
                character=character,
                page_url=PRYDWEN_CHARACTER_URL.format(slug.replace("_", "-")),
                catalog=catalog,
                catalog_is_sample=False,
            )
            # No extraction timestamp: a fixed snapshot must produce identical
            # output on every run so persistence can reuse the current run.
            result.setdefault("source", {})["content_sha256"] = sha256
            saved = persist_parser_output(
                result,
                retrieval_mode="manual",
                raw_html_path=path.relative_to(ROOT).as_posix(),
                raw_html_sha256=sha256,
            )
        except (ParserPersistenceError, ValueError) as exc:
            print(f"{slug:<16} FAILED: {exc}", file=sys.stderr)
            failures += 1
            continue
        state = "unchanged" if saved["already_current"] else f"{saved['entity_mentions_saved']} mentions saved"
        print(f"{character:<16} parser run {saved['parser_run_id']:>3}: {state}")

    print(f"Loaded {len(fixtures) - failures}/{len(fixtures)} fixture(s).")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
