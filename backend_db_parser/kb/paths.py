"""Single source of truth for filesystem paths used by the backend."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

DATA_DIR = ROOT / "data"
CATALOG_PATH = DATA_DIR / "item_catalog.json"
SAMPLE_CATALOG_PATH = DATA_DIR / "item_catalog.sample.json"
CHARACTERS_PATH = DATA_DIR / "characters.json"
SAMPLE_HTML_PATH = DATA_DIR / "sample_raiden_prydwen.html"
PRYDWEN_INDEX_PATH = DATA_DIR / "prydwen_character_index.json"
REGISTRY_PATH = DATA_DIR / "acquisition_index.json"
RATE_LIMIT_PATH = DATA_DIR / "prydwen_rate_limit.json"
RAW_DIR = DATA_DIR / "raw" / "prydwen"
PROCESSED_DIR = DATA_DIR / "processed" / "prydwen"
TIER_LIST_RAW_PATH = RAW_DIR / "tier_list.html"
TIER_LIST_PROCESSED_PATH = PROCESSED_DIR / "tier_list.json"
GENSHINDB_DIR = DATA_DIR / "genshindb"

DATABASE_DIR = ROOT / "database"
OUTPUT_DIR = ROOT / "output"
TESTS_DIR = ROOT / "tests"
PRYDWEN_FIXTURES_DIR = TESTS_DIR / "fixtures" / "prydwen"
