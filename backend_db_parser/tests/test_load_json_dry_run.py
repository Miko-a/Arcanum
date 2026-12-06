from pathlib import Path
from argparse import Namespace

from scripts.load_json import load_inputs

ROOT = Path(__file__).resolve().parents[1]


def test_fixture_catalog_passes_input_validation():
    args = Namespace(
        characters=ROOT / "tests" / "fixtures_characters.json",
        artifacts=ROOT / "tests" / "fixtures_artifacts.json",
        weapons=ROOT / "tests" / "fixtures_weapons.json",
    )
    datasets, raw = load_inputs(args)
    assert len(datasets["characters"]) == 1
    assert len(datasets["artifacts"]) == 1
    assert len(datasets["weapons"]) == 1
    assert len(raw) == 3
