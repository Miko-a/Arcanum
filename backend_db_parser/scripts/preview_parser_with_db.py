from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kb.catalog_provider import CatalogProviderError, load_catalog_from_database  # noqa: E402
from kb.parser_persistence import ParserPersistenceError, persist_parser_output  # noqa: E402
from parse_prydwen import extract_build, render_summary  # noqa: E402


def safe_stem(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.casefold()).strip("_") or "character"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the existing Prydwen parser on a local HTML fixture using the PostgreSQL GenshinDB catalog."
    )
    parser.add_argument("--character", default="Raiden Shogun")
    parser.add_argument("--html", type=Path, default=ROOT / "data" / "sample_raiden_prydwen.html")
    parser.add_argument("--url", default="https://www.prydwen.gg/genshin-impact/characters/raiden-shogun")
    parser.add_argument(
        "--persist",
        action="store_true",
        help="Also save this fixture parser result to PostgreSQL as a manual parser run.",
    )
    args = parser.parse_args()

    try:
        catalog = load_catalog_from_database()
    except CatalogProviderError as exc:
        print(f"PARSER PREVIEW FAILED: {exc}", file=sys.stderr)
        return 1

    if not args.html.is_file():
        print(f"HTML fixture not found: {args.html}", file=sys.stderr)
        return 2

    html = args.html.read_text(encoding="utf-8")
    try:
        result: dict[str, Any] = extract_build(
            html=html,
            character=args.character,
            page_url=args.url,
            catalog=catalog,
            catalog_is_sample=False,
        )
    except Exception as exc:
        print(f"PARSER PREVIEW FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3

    result.setdefault("extracted_at_utc", datetime.now(timezone.utc).isoformat())
    result.setdefault("source", {})["content_sha256"] = hashlib.sha256(html.encode("utf-8")).hexdigest()

    output_dir = ROOT / "data" / "processed" / "prydwen"
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f"{safe_stem(args.character)}_db_preview.json"
    summary_path = output_dir / f"{safe_stem(args.character)}_db_preview_summary.txt"
    output_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    summary_path.write_text(render_summary(result), encoding="utf-8")

    build = result.get("build", {})
    weapon_groups = build.get("weapon_recommendations", {}).get("groups", [])
    artifact_profiles = build.get("artifact_profiles", {})
    unmatched_weapons = sum(
        1 for group in weapon_groups for row in group.get("rows", [])
        if row.get("catalog_match") is False
    )
    unmatched_artifacts = sum(
        1 for profile in artifact_profiles.values() for row in profile.get("items", [])
        if row.get("catalog_match") is False
    )

    print("PostgreSQL-backed parser preview completed.")
    print(f"Character          : {result.get('character')}")
    print(f"Catalog source     : {result.get('catalog', {}).get('source')}")
    print(f"Catalog import ID  : {catalog.get('catalog_import_id')}")
    print(f"Character match    : {result.get('character_validation', {}).get('catalog_status')}")
    print(f"Weapon groups      : {len(weapon_groups)}")
    print(f"Weapon rows        : {sum(len(g.get('rows', [])) for g in weapon_groups)}")
    print(f"Unmatched weapons  : {unmatched_weapons}")
    print(f"Artifact profiles  : {len(artifact_profiles)}")
    print(f"Artifact rows      : {sum(len(p.get('items', [])) for p in artifact_profiles.values())}")
    print(f"Unmatched artifacts: {unmatched_artifacts}")
    print(f"Parsing status     : {result.get('review', {}).get('parsing_status')}")
    print(f"Semantic review    : {result.get('review', {}).get('semantic_review_status')}")
    print(f"JSON output        : {output_path.relative_to(ROOT)}")
    print(f"Summary output     : {summary_path.relative_to(ROOT)}")
    if args.persist:
        try:
            persisted = persist_parser_output(
                result,
                retrieval_mode="manual",
                raw_html_path=str(args.html),
                raw_html_sha256=result["source"]["content_sha256"],
            )
        except ParserPersistenceError as exc:
            print(f"PostgreSQL persistence failed: {exc}", file=sys.stderr)
            return 4
        print("PostgreSQL persistence: completed")
        print(f"Document ID        : {persisted['document_id']}")
        print(f"Parser Run ID      : {persisted['parser_run_id']}")
        print(f"Entity mentions    : {persisted['entity_mentions_saved']}")
    print("Note: this is a local fixture test; no HTTP request was made and no recommendation was semantically approved.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
