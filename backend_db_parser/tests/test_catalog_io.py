from pathlib import Path

import pytest

from scripts.catalog_io import CatalogInputError, load_records, parse_rarities, piece_name

ROOT = Path(__file__).resolve().parents[1]


def test_load_wrapped_character_records():
    records, _ = load_records(
        ROOT / "tests" / "fixtures_characters.json",
        collection_keys=("characters",),
    )
    assert len(records) == 1
    assert records[0]["name"] == "Example Character"


def test_piece_name_accepts_string_and_named_object():
    assert piece_name("Flower Name", slot="flower", record_name="Set") == "Flower Name"
    assert piece_name({"name": "Circlet Name"}, slot="circlet", record_name="Set") == "Circlet Name"


def test_piece_name_rejects_unnamed_object():
    with pytest.raises(CatalogInputError):
        piece_name({"description": "no name"}, slot="flower", record_name="Set")


def test_rarities_are_normalized_and_deduplicated():
    assert parse_rarities(["5", 4, "5"], label="rarity") == [4, 5]
