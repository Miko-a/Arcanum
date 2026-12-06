from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kb.catalog_provider import CatalogProviderError, load_catalog_from_database  # noqa: E402


def main() -> int:
    try:
        catalog = load_catalog_from_database()
    except CatalogProviderError as exc:
        print(f"CATALOG CHECK FAILED: {exc}", file=sys.stderr)
        return 1

    print("PostgreSQL → Prydwen parser catalog check")
    print(f"Source             : {catalog['catalog_source']}")
    print(f"Catalog import ID  : {catalog.get('catalog_import_id')}")
    print(f"Imported at        : {catalog.get('synced_at_utc')}")
    print(f"Characters         : {len(catalog['characters'])}")
    print(f"Artifact sets      : {len(catalog['artifact_sets'])}")
    print(f"Unique weapon names: {len(catalog['weapons'])}")
    print(f"Weapon records     : {catalog['counts']['weapon_records']}")

    checks = {
        "Raiden Shogun": "characters",
        "Emblem of Severed Fate": "artifact_sets",
        "Engulfing Lightning": "weapons",
    }
    failed = []
    for name, field in checks.items():
        present = name.casefold() in {item.casefold() for item in catalog[field]}
        print(f"Reference check    : {name} -> {'FOUND' if present else 'MISSING'}")
        if not present:
            failed.append(name)

    if failed:
        print("Catalog is incomplete for the expected smoke-test records: " + ", ".join(failed))
        return 2
    print("Catalog is ready for Prydwen parser use.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
