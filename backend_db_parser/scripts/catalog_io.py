from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterable


class CatalogInputError(ValueError):
    """Raised when a GenshinDB JSON input is malformed or unsupported."""


def read_json_file(path: str | Path) -> tuple[Any, bytes]:
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"JSON file not found: {file_path}")
    raw = file_path.read_bytes()
    try:
        payload = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CatalogInputError(f"Invalid UTF-8 JSON in {file_path}: {exc}") from exc
    return payload, raw


def _records_from_value(value: Any, *, source_name: str) -> list[dict[str, Any]]:
    if isinstance(value, list):
        if not all(isinstance(item, dict) for item in value):
            raise CatalogInputError(f"{source_name}: expected every list item to be an object")
        return value
    if isinstance(value, dict):
        if any(key in value for key in ("name", "Name")):
            return [value]
        records: list[dict[str, Any]] = []
        for key, item in value.items():
            if not isinstance(item, dict):
                raise CatalogInputError(f"{source_name}: keyed record {key!r} is not an object")
            record = dict(item)
            record.setdefault("name", str(key))
            records.append(record)
        return records
    raise CatalogInputError(f"{source_name}: expected a JSON array or object")


def load_records(path: str | Path, *, collection_keys: Iterable[str]) -> tuple[list[dict[str, Any]], bytes]:
    payload, raw = read_json_file(path)
    if isinstance(payload, dict):
        for key in collection_keys:
            candidate = payload.get(key)
            if isinstance(candidate, (list, dict)):
                return _records_from_value(candidate, source_name=f"{path}:{key}"), raw
        for key in ("data", "items", "results", "records"):
            candidate = payload.get(key)
            if isinstance(candidate, (list, dict)):
                return _records_from_value(candidate, source_name=f"{path}:{key}"), raw
    return _records_from_value(payload, source_name=str(path)), raw


def load_category(path: str | Path, *, collection_keys: Iterable[str]) -> tuple[list[dict[str, Any]], list[bytes]]:
    """Load either a folder of one-record-per-file GenshinDB JSON or a legacy aggregate JSON."""
    source = Path(path)
    if source.is_dir():
        files = sorted(source.glob("*.json"), key=lambda p: p.name.casefold())
        if not files:
            raise CatalogInputError(f"No .json files found in directory: {source}")
        records: list[dict[str, Any]] = []
        payloads: list[bytes] = []
        for file_path in files:
            payload, raw = read_json_file(file_path)
            if not isinstance(payload, dict):
                raise CatalogInputError(f"{file_path}: expected one JSON object per file")
            record = dict(payload)
            record["_source_file"] = file_path.name
            record["_source_id_required"] = True
            records.append(record)
            payloads.append(file_path.name.encode("utf-8") + b"\0" + raw)
        return records, payloads

    records, raw = load_records(source, collection_keys=collection_keys)
    for record in records:
        record.setdefault("_source_file", source.name)
        record.setdefault("_source_id_required", False)
    return records, [source.name.encode("utf-8") + b"\0" + raw]


def value(record: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in record:
            return record[key]
    return default


def required_text(record: dict[str, Any], label: str, *keys: str) -> str:
    raw = value(record, *keys)
    if raw is None:
        raise CatalogInputError(f"Missing required field {label!r} in record {record!r}")
    result = str(raw).strip()
    if not result:
        raise CatalogInputError(f"Required field {label!r} is empty in record {record!r}")
    return result


def optional_text(raw: Any) -> str | None:
    if raw is None:
        return None
    if isinstance(raw, (dict, list)):
        return json.dumps(raw, ensure_ascii=False, separators=(",", ":"))
    result = str(raw).strip()
    return result or None


def parse_rarity(raw: Any, *, label: str, allowed: set[int]) -> int:
    try:
        rarity = int(raw)
    except (TypeError, ValueError) as exc:
        raise CatalogInputError(f"Invalid {label}: expected integer, got {raw!r}") from exc
    if rarity not in allowed:
        raise CatalogInputError(f"Invalid {label}: {rarity}; allowed values are {sorted(allowed)}")
    return rarity


def parse_rarities(raw: Any, *, label: str, allowed: set[int] | None = None) -> list[int]:
    allowed = allowed or {1, 2, 3, 4, 5}
    values = raw if isinstance(raw, list) else [raw]
    if not values or any(item is None for item in values):
        raise CatalogInputError(f"{label} must contain at least one rarity")
    parsed = sorted({parse_rarity(item, label=label, allowed=allowed) for item in values})
    return parsed


def piece_name(raw: Any, *, slot: str, record_name: str) -> str | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        cleaned = raw.strip()
        return cleaned or None
    if isinstance(raw, dict):
        candidate = value(raw, "name", "fullname", "fullName", "displayName", "title")
        if candidate is None:
            raise CatalogInputError(f"Artifact {record_name!r} {slot!r} has no recognizable name field")
        cleaned = str(candidate).strip()
        return cleaned or None
    raise CatalogInputError(f"Artifact {record_name!r} {slot!r} has unsupported type {type(raw).__name__}")


def combined_sha256(payloads: Iterable[bytes]) -> str:
    digest = hashlib.sha256()
    for payload in payloads:
        digest.update(len(payload).to_bytes(8, "big"))
        digest.update(payload)
    return digest.hexdigest()


def source_id(record: dict[str, Any], label: str) -> int | None:
    raw = record.get("id")
    if raw is None and not record.get("_source_id_required", False):
        return None  # legacy aggregate fixtures may not contain source IDs
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise CatalogInputError(f"{label}: missing or invalid GenshinDB numeric id: {raw!r}") from exc


def validate_unique_names(datasets: dict[str, list[dict[str, Any]]]) -> None:
    for dataset_name in ("characters", "artifacts"):
        seen: dict[str, str] = {}
        for index, record in enumerate(datasets[dataset_name]):
            name = required_text(record, f"{dataset_name}[{index}].name", "name", "Name")
            key = name.casefold()
            if key in seen:
                raise CatalogInputError(f"Duplicate {dataset_name} name ignoring case: {seen[key]!r} and {name!r}")
            seen[key] = name

    # Weapons can legitimately share a display name. GenshinDB's numeric id and
    # dupealias distinguish those variant records (e.g. Prized Isshin Blade).
    seen_weapons: set[tuple[str, str]] = set()
    seen_ids: set[int] = set()
    for index, record in enumerate(datasets["weapons"]):
        name = required_text(record, f"weapons[{index}].name", "name", "Name")
        sid = source_id(record, f"weapons[{index}]")
        alias = optional_text(value(record, "dupealias", "dupe_alias", "dupeAlias")) or ""
        key = (name.casefold(), alias.casefold())
        if sid is not None and sid in seen_ids:
            raise CatalogInputError(f"Duplicate weapon GenshinDB id: {sid}")
        if key in seen_weapons:
            raise CatalogInputError(f"Duplicate weapon name/alias pair: {name!r} / {alias!r}")
        if sid is not None:
            seen_ids.add(sid)
        seen_weapons.add(key)
