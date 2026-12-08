"""Small text and JSON helpers shared by the parser, acquisition and scripts."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


def norm(value: str) -> str:
    """Collapse runs of whitespace and strip the ends."""
    return re.sub(r"\s+", " ", value or "").strip()


def norm_key(value: str) -> str:
    """Lowercase alphanumeric key used for name matching."""
    return re.sub(r"[^a-z0-9]+", "", (value or "").casefold())


def load_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_suffix(path.suffix + ".tmp")
    temp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp_path.replace(path)
