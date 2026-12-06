from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parent
API_ROOT = "https://genshin-db-api.vercel.app/api/v5"
USER_AGENT = "GenshinBuildAdvisor-GDBSync/0.1 (educational prototype)"


def collect_names(payload: Any) -> list[str]:
    """Normalize the Genshin DB API's names response to a unique string list."""
    found: list[str] = []

    def walk(value: Any) -> None:
        if isinstance(value, str):
            value = value.strip()
            if value:
                found.append(value)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, dict):
            preferred = [k for k in ("names", "result", "data", "match", "matches") if k in value]
            if preferred:
                for key in preferred:
                    walk(value[key])

    walk(payload)
    output: list[str] = []
    seen: set[str] = set()
    for name in found:
        key = name.casefold()
        if key not in seen:
            seen.add(key)
            output.append(name)
    return output


def fetch_names(folder: str, timeout: int = 30) -> list[str]:
    response = requests.get(
        f"{API_ROOT}/{folder}",
        params={
            "query": "names",
            "matchCategories": "true",
            "queryLanguages": "english",
            "resultLanguage": "english",
        },
        headers={"User-Agent": USER_AGENT},
        timeout=timeout,
    )
    response.raise_for_status()
    names = collect_names(response.json())
    if not names:
        raise RuntimeError(f"No names returned for folder '{folder}'.")
    return names


def main() -> int:
    print("Genshin DB catalog synchronization")
    print(f"API: {API_ROOT}")
    print("Fetching character, artifact, and weapon names...")
    try:
        characters = fetch_names("characters")
        artifacts = fetch_names("artifacts")
        weapons = fetch_names("weapons")
    except (requests.RequestException, ValueError, RuntimeError) as exc:
        print(f"SYNC FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        print("Existing catalog was not modified.", file=sys.stderr)
        return 2

    catalog = {
        "catalog_source": "theBowja/genshin-db via genshin-db-api",
        "catalog_api_version": "v5",
        "synced_at_utc": datetime.now(timezone.utc).isoformat(),
        "characters": characters,
        "artifact_sets": artifacts,
        "weapons": weapons,
    }
    path = ROOT / "data" / "item_catalog.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)

    print(f"Characters : {len(characters)}")
    print(f"Artifacts  : {len(artifacts)}")
    print(f"Weapons    : {len(weapons)}")
    print(f"Saved      : {path.relative_to(ROOT)}")
    print("This catalog validates canonical names and item types, not build suitability.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
