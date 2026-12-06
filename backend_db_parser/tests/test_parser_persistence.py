from __future__ import annotations

import json
from pathlib import Path

import pytest

from kb.parser_persistence import (
    ParserPersistenceError,
    build_entity_mentions,
    persist_parser_output,
)
from parse_prydwen import extract_build


ROOT = Path(__file__).resolve().parents[1]


def sample_parser_result() -> dict:
    html = (ROOT / "data" / "sample_raiden_prydwen.html").read_text(encoding="utf-8")
    catalog = json.loads((ROOT / "data" / "item_catalog.sample.json").read_text(encoding="utf-8"))
    return extract_build(
        html,
        "Raiden Shogun",
        "https://www.prydwen.gg/genshin-impact/characters/raiden-shogun",
        catalog,
        True,
    )


def test_build_entity_mentions_flattens_character_weapon_and_artifact_mentions():
    result = sample_parser_result()
    mentions = build_entity_mentions(result)

    assert any(
        item["entity_type"] == "character"
        and item["raw_name"] == "Raiden Shogun"
        and item["match_status"] == "matched"
        for item in mentions
    )
    assert any(
        item["entity_type"] == "weapon"
        and item["raw_name"] == "Engulfing Lightning"
        and item["source_section"] == "weapon_recommendation"
        for item in mentions
    )
    assert any(
        item["entity_type"] == "artifact"
        and item["raw_name"] == "Emblem of Severed Fate"
        and item["source_section"] == "artifact_profile"
        for item in mentions
    )


def test_composite_artifacts_are_not_resolved_as_catalog_items():
    result = sample_parser_result()
    mentions = build_entity_mentions(result)

    composite = [
        item for item in mentions
        if item["raw_name"] == "2PC Combinations"
    ]
    assert composite
    assert all(item["match_status"] == "composite_not_single_catalog_item" for item in composite)
    assert all(item["review_required"] is False for item in composite)


def test_cross_category_mentions_are_marked_for_review():
    result = sample_parser_result()
    result["build"]["weapon_overview_cross_category_mentions"] = [{
        "name": "Emblem of Severed Fate",
        "actual_catalog_category": "artifact_set",
        "found_in_section": "weapon",
        "status": "cross_category_mention_review",
    }]
    mentions = build_entity_mentions(result)

    cross = [
        item for item in mentions
        if item["source_section"] == "weapon_overview_cross_category"
    ]
    assert len(cross) == 1
    assert cross[0]["entity_type"] == "artifact"
    assert cross[0]["match_status"] == "cross_category_mismatch"
    assert cross[0]["review_required"] is True


def test_persistence_rejects_missing_document_identity_before_opening_database():
    with pytest.raises(ParserPersistenceError, match="character dan source.url"):
        persist_parser_output(
            {"character": "Raiden Shogun", "source": {}},
            retrieval_mode="manual",
        )
