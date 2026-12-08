from datetime import datetime, timezone

import pytest

from kb.catalog_provider import CatalogProviderError, build_parser_catalog


def test_build_parser_catalog_deduplicates_weapon_display_names():
    imported_at = datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)
    catalog = build_parser_catalog(
        character_rows=[{"name": "Raiden Shogun"}],
        artifact_rows=[{"name": "Emblem of Severed Fate"}],
        weapon_rows=[
            {"name": "Prized Isshin Blade", "source_id": 11415},
            {"name": "Prized Isshin Blade", "source_id": 11416},
            {"name": "Engulfing Lightning", "source_id": 13509},
        ],
        import_row={
            "catalog_import_id": 2,
            "source_api_version": None,
            "source_dataset_version": None,
            "imported_at": imported_at,
            "payload_sha256": "a" * 64,
        },
    )

    assert catalog["characters"] == ["Raiden Shogun"]
    assert catalog["artifact_sets"] == ["Emblem of Severed Fate"]
    assert catalog["weapons"] == ["Engulfing Lightning", "Prized Isshin Blade"]
    assert catalog["counts"]["weapon_records"] == 3
    assert catalog["catalog_import_id"] == 2
    assert catalog["synced_at_utc"] == imported_at.isoformat()


def test_build_parser_catalog_fails_if_reference_table_is_empty():
    with pytest.raises(CatalogProviderError, match="characters kosong"):
        build_parser_catalog(
            character_rows=[],
            artifact_rows=[{"name": "Emblem of Severed Fate"}],
            weapon_rows=[{"name": "Engulfing Lightning"}],
            import_row={"catalog_import_id": 2},
        )


def test_build_parser_catalog_requires_successful_import_record():
    with pytest.raises(CatalogProviderError, match="completed"):
        build_parser_catalog(
            character_rows=[{"name": "Raiden Shogun"}],
            artifact_rows=[{"name": "Emblem of Severed Fate"}],
            weapon_rows=[{"name": "Engulfing Lightning"}],
            import_row=None,
        )
