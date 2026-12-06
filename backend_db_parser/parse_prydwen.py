from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup, Tag

ROOT = Path(__file__).resolve().parent
CHARACTERS_PATH = ROOT / "data" / "characters.json"
CATALOG_PATH = ROOT / "data" / "item_catalog.json"
SAMPLE_CATALOG_PATH = ROOT / "data" / "item_catalog.sample.json"
SAMPLE_HTML_PATH = ROOT / "data" / "sample_raiden_prydwen.html"
OUTPUT_DIR = ROOT / "output"
PARSER_VERSION = "0.2.6"
USER_AGENT = "Mozilla/5.0 (compatible; GenshinBuildAdvisorEducationalPrototype/0.1)"


def norm(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def norm_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.casefold())


def load_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def load_catalog(use_sample: bool = False) -> tuple[dict[str, Any], bool]:
    path = SAMPLE_CATALOG_PATH if use_sample or not CATALOG_PATH.exists() else CATALOG_PATH
    catalog = load_json(path, {})
    is_sample = path == SAMPLE_CATALOG_PATH
    catalog.setdefault("characters", [])
    catalog.setdefault("artifact_sets", [])
    catalog.setdefault("weapons", [])
    return catalog, is_sample


def resolve_character(name: str) -> tuple[str, dict[str, Any]]:
    records = load_json(CHARACTERS_PATH, {})
    query = norm_key(name)
    for canonical, record in records.items():
        values = [canonical, *record.get("aliases", [])]
        if any(norm_key(value) == query for value in values):
            return canonical, record
    # Do not guess a Prydwen URL from the typed name. Dynamic URL resolution is
    # handled by acquire_character.py using links from Prydwen's own directory.
    return name, {"slug": None, "aliases": [], "prydwen_url": None}


def visible_lines(html: str) -> tuple[BeautifulSoup, list[str], str]:
    """Read the whole visible document body, not only the first <main> element.

    Some Prydwen pages place tab/Build content outside the first main container
    or expose it in a sibling section. Restricting extraction to soup.find('main')
    can therefore hide the Build block even when it exists in the response HTML.
    """
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    root = soup.body or soup
    raw = root.get_text("\n", strip=True)
    lines = [norm(line) for line in raw.splitlines()]
    lines = [line for line in lines if line]
    return soup, lines, norm(root.get_text(" ", strip=True))


def diagnose_build_markup(html: str, character: str) -> dict[str, Any]:
    """Return diagnostic evidence when the requested Build heading is not found."""
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    body = soup.body or soup
    main = soup.find("main")
    body_text = norm(body.get_text(" ", strip=True))
    main_text = norm(main.get_text(" ", strip=True)) if main else ""
    headings = [
        norm(tag.get_text(" ", strip=True))
        for tag in body.find_all(re.compile(r"^h[1-6]$"))
    ]
    candidates = [
        line for line in [norm(x) for x in body.get_text("\n", strip=True).splitlines()]
        if line and any(word in line.casefold() for word in ("build", "artifact", "weapon", "raiden"))
    ]
    title = soup.find("h1") or soup.title
    return {
        "requested_character": character,
        "document_title": norm(title.get_text(" ", strip=True)) if title else None,
        "has_main": main is not None,
        "main_text_characters": len(main_text),
        "body_text_characters": len(body_text),
        "body_contains_character_build_phrase": norm_key(character + " Build") in norm_key(body_text),
        "headings": headings[:80],
        "candidate_lines": candidates[:100],
    }


def locate_build_start(lines: list[str], character: str) -> int | None:
    """Find the character Build block with tolerant matching."""
    target = norm_key(f"{character} Build")
    exact = find_exact(lines, f"{character} Build")
    if exact is not None:
        return exact
    # Allow extra words such as 'Build Guide' or labels appended by the page.
    for index, line in enumerate(lines):
        key = norm_key(line)
        if target in key and "build" in key:
            return index
    # Last-resort heading pattern: the character name and a standalone Build
    # heading can occasionally be split across adjacent nodes by the site.
    for index, line in enumerate(lines):
        if norm_key(line) == norm_key(character):
            for next_index in range(index + 1, min(index + 4, len(lines))):
                if norm_key(lines[next_index]) == "build":
                    return next_index
    return None


def find_line(lines: list[str], predicate, start: int = 0) -> int | None:
    for i in range(start, len(lines)):
        if predicate(lines[i]):
            return i
    return None


def find_exact(lines: list[str], value: str, start: int = 0) -> int | None:
    target = norm_key(value)
    return find_line(lines, lambda line: norm_key(line) == target, start)


def find_heading(lines: list[str], candidates: list[str], start: int = 0) -> int | None:
    targets = {norm_key(item) for item in candidates}
    return find_line(lines, lambda line: norm_key(line) in targets, start)


def slice_lines(lines: list[str], start: int | None, end: int | None) -> list[str]:
    if start is None:
        return []
    return lines[start + 1 : end] if end is not None else lines[start + 1 :]


def get_last_updated(lines: list[str] | str) -> str | None:
    """Read Prydwen's page-level guide date, including dates embedded in a text node."""
    text = lines if isinstance(lines, str) else " ".join(lines)
    match = re.search(
        r"\bLast\s+updated\s*:?\s*([A-Za-z]+\s+\d{1,2},\s+\d{4})\b",
        text,
        flags=re.I,
    )
    return norm(match.group(1)) if match else None


def _single_catalog_name_pattern(name: str) -> str:
    """Build a flexible pattern for source spellings of a canonical catalog name.

    Prydwen prose occasionally omits an article ("Staff of Scarlet Sands") or
    changes a hyphen to a space ("Primordial Jade Winged Spear"). Keep the
    canonical catalog value as the returned entity name while matching these
    harmless source variants.
    """
    # The Genshin DB snapshot can include literal surrounding quotation marks
    # in canonical names (e.g. the polearm "The Catch"). Match the bare name and
    # allow either straight or curly quotes around the source occurrence.
    bare_name = name.strip().strip('"“”')
    variants = [bare_name]
    without_article = re.sub(r"\bof\s+the\b", "of", bare_name, flags=re.I)
    if without_article.casefold() != name.casefold():
        variants.append(without_article)
    patterns = []
    for variant in variants:
        tokens = re.split(r"[\s\-–—]+", variant.strip())
        token_patterns = []
        for token in tokens:
            token_pattern = re.escape(token)
            token_pattern = token_pattern.replace("'", "['’]")
            token_patterns.append(token_pattern)
        patterns.append(r"[\s\-–—]+".join(token_patterns))
    return r"(?:[\"“”]?(?:" + "|".join(patterns) + r")[\"“”]?)"


def item_occurrences(text: str, names: list[str]) -> list[tuple[int, int, str]]:
    """Find catalog names in source text, longest names first to avoid partial overlaps."""
    matches: list[tuple[int, int, str]] = []
    for name in sorted(names, key=len, reverse=True):
        pattern = re.compile(r"(?<![A-Za-z0-9])" + _single_catalog_name_pattern(name) + r"(?![A-Za-z0-9])", re.I)
        for match in pattern.finditer(text):
            matches.append((match.start(), match.end(), name))
    matches.sort(key=lambda x: (x[0], -(x[1] - x[0])))
    chosen: list[tuple[int, int, str]] = []
    occupied_until = -1
    seen_at: set[tuple[int, str]] = set()
    for start, end, name in matches:
        if start < occupied_until or (start, norm_key(name)) in seen_at:
            continue
        chosen.append((start, end, name))
        occupied_until = end
        seen_at.add((start, norm_key(name)))
    return chosen


def extract_artifact_conditions(reason: str | None) -> list[str]:
    """Extract explicit condition-bearing sentences without rewriting the rationale.

    This is intentionally conservative: it surfaces source sentences that contain
    conditional language or a recognizable team/build context. It does not turn
    free text into executable rules by itself.
    """
    if not reason:
        return []
    sentences = [norm(part) for part in re.split(r"(?<=[.!?])\s+", reason) if norm(part)]
    condition_pattern = re.compile(
        r"\b(?:if|unless|provided that|only applicable|only when|when|depending on|"
        r"assuming|pre-c\d+|combined with)\b|"
        r"\b(?:in|on|for|within)\s+[^.!?]{1,100}\b(?:teams?|team comps?)\b",
        flags=re.I,
    )
    found: list[str] = []
    for sentence in sentences:
        if condition_pattern.search(sentence) and sentence not in found:
            found.append(sentence)
    return found


def classify_artifact(reason: str) -> str:
    low = reason.casefold()
    if "placeholder" in low or "2pc" in low:
        return "placeholder"
    has_best_signal = any(term in low for term in ("best option", "best set", "best for", "usual best", "best-in-slot", "bis", "default best"))
    explicit_condition = any(term in low for term in (
        "if ", "provided that", "only applicable", "only when", "sole ", "when ",
        "depending on", "unless", "assuming", "pre-c", "combined with",
    ))
    team_context = bool(re.search(
        r"\b(?:in|on|for|within)\s+[^.!?]{1,100}\b(?:teams?|team comps?)\b",
        low,
    ))
    has_condition = explicit_condition or team_context
    if has_best_signal and has_condition:
        return "conditional_primary"
    if has_best_signal:
        return "primary"
    if has_condition:
        return "conditional"
    return "listed_unranked"


def extract_entity_records(text: str, names: list[str], entity_type: str, catalog_set: set[str], max_reason_chars: int = 650) -> list[dict[str, Any]]:
    occurrences = item_occurrences(text, names)
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, (start, end, name) in enumerate(occurrences):
        key = norm_key(name)
        if key in seen:
            continue
        seen.add(key)
        # A later catalog name can appear inside the current item's explanation
        # (e.g. Instructor is recommended if another teammate carries Deepwood
        # Memories). Only treat it as the next record boundary when the preceding
        # text has reached a sentence end.
        next_start = len(text)
        for candidate_start, _candidate_end, _candidate_name in occurrences[index + 1:]:
            between = text[end:candidate_start]
            if re.search(r"[.!?][\"'’”)]?\s*$", between):
                next_start = candidate_start
                break
        snippet = norm(text[end:next_start])
        snippet = re.sub(r"^(?:R\d+\s*)", "", snippet)
        snippet = snippet[:max_reason_chars].strip(" -–—:;|\n")
        reason = snippet or None
        is_valid = key in catalog_set
        record: dict[str, Any] = {
            "name": name,
            "item_type": entity_type,
            "reason": reason,
            "catalog_match": is_valid,
            "catalog_status": "matched" if is_valid else "not_found_or_not_synced",
            "review_required": reason is None or not is_valid or len(snippet) >= max_reason_chars,
        }
        if entity_type == "artifact_set":
            record["source_classification"] = classify_artifact(reason or "")
            record["conditions"] = extract_artifact_conditions(reason)
            record["conditions_extraction_method"] = "source_sentence_heuristic"
            if record["source_classification"] in {"conditional", "conditional_primary"} and not record["conditions"]:
                record["review_required"] = True
        records.append(record)
    return records


def extract_table_rows(section_soup: Tag | BeautifulSoup | None) -> list[dict[str, Any]]:
    if section_soup is None:
        return []
    rows: list[dict[str, Any]] = []
    tables = [section_soup] if isinstance(section_soup, Tag) and section_soup.name == "table" else section_soup.find_all("table")
    for table in tables:
        for tr in table.find_all("tr"):
            cells = [norm(cell.get_text(" ", strip=True)) for cell in tr.find_all(["th", "td"], recursive=False)]
            if not cells:
                cells = [norm(cell.get_text(" ", strip=True)) for cell in tr.find_all(["th", "td"])]
            if cells:
                rows.append({"cells": cells})
    return rows


def extract_weapon_rankings_from_tables(soup: BeautifulSoup, weapon_names: list[str], weapon_catalog: set[str]) -> list[dict[str, Any]]:
    """Use real table headers/cells when Prydwen exposes ranking data as HTML tables."""
    groups: list[dict[str, Any]] = []
    name_pattern = _catalog_name_pattern(weapon_names)
    row_name_pattern = re.compile(r"^\s*" + name_pattern + r"\s+R(?P<refinement>[1-5])\b", re.I)
    for table in soup.find_all("table"):
        table_rows = extract_table_rows(table)
        if len(table_rows) < 2:
            continue
        headers = [norm(x) for x in table_rows[0]["cells"]]
        if not headers or norm_key(headers[0]) not in {"weapon", "weapons"}:
            continue
        if not any("team" in value.casefold() or "solo" in value.casefold() for value in headers[1:]):
            continue
        header_team_names = []
        for header in headers[1:]:
            if re.search(r"-\s*Team\b", header, re.I):
                team_name = re.sub(r"\s*-\s*Team\b", "", header, flags=re.I).strip()
                if team_name and team_name not in header_team_names:
                    header_team_names.append(team_name)
        team_view = header_team_names[0] if header_team_names else None
        rows: list[dict[str, Any]] = []
        for source_row in table_rows[1:]:
            cells = source_row["cells"]
            if not cells:
                continue
            match = row_name_pattern.match(cells[0])
            if not match:
                continue
            source_name = norm(match.group("weapon")).strip('"“”')
            canonical = next((item for item in weapon_names if norm_key(item) == norm_key(source_name)), source_name)
            team_percent = None
            solo_percent = None
            notes = None
            for index, cell in enumerate(cells[1:], start=1):
                value_match = re.search(r"(\d+(?:\.\d+)?)\s*%", cell)
                header = headers[index] if index < len(headers) else ""
                if value_match and re.search(r"-\s*Team\b", header, re.I):
                    team_percent = float(value_match.group(1))
                elif value_match and re.search(r"-\s*Solo\b", header, re.I):
                    solo_percent = float(value_match.group(1))
                elif "note" in header.casefold():
                    notes = cell or None
            values = [v for v in (team_percent, solo_percent) if v is not None]
            rows.append({
                "weapon": canonical,
                "refinement": int(match.group("refinement")),
                "team_percent": team_percent,
                "solo_percent": solo_percent,
                "relative_values_percent": values,
                "notes": notes,
                "catalog_match": norm_key(canonical) in weapon_catalog,
                "source_row_excerpt": " | ".join(cells),
                "row_parse_method": "html_table_cells_with_header_labels",
            })
        if rows:
            groups.append({
                "team_view": team_view,
                "ranking_method": "html_table",
                "rows": rows,
                "raw_text": " | ".join(" / ".join(item["cells"]) for item in table_rows)[:9000],
                "review_required": not any(row.get("team_percent") is not None for row in rows),
            })
    return groups


def _catalog_name_pattern(names: list[str]) -> str:
    """Build a tolerant name regex: whitespace and hyphen variants are equivalent."""
    patterns = []
    for name in sorted(set(names), key=len, reverse=True):
        escaped = re.escape(name)
        escaped = re.sub(r"\\ ", lambda _: r"[\s\-–—]+", escaped)
        # Prydwen sometimes wraps The Catch in quotation marks.
        if norm_key(name) == norm_key("The Catch"):
            escaped = r'[\"“”]?' + escaped + r'[\"“”]?'
        patterns.append(escaped)
    return "(?P<weapon>" + "|".join(patterns) + ")" if patterns else r"(?P<weapon>)(?!.)"


def _clean_weapon_note(value: str) -> str | None:
    text = norm(value)
    text = re.sub(r"^(?:[-–—|]+\s*)+", "", text)
    text = re.sub(r"\s+(?:[A-Za-z][A-Za-z &'’.-]*?\s+-\s+(?:Team|Solo))\b", " ", text)
    text = text.strip(" -–—:;|\n")
    return text or None


def _parse_weapon_rows(text: str, weapon_names: list[str], weapon_catalog: set[str], *, require_percent: bool) -> list[dict[str, Any]]:
    if not weapon_names:
        return []
    name_pattern = _catalog_name_pattern(weapon_names)
    if require_percent:
        row_pattern = re.compile(
            name_pattern + r"\s+R(?P<refinement>[1-5])\s+(?P<team_percent>\d+(?:\.\d+)?)\s*%",
            flags=re.I,
        )
    else:
        row_pattern = re.compile(
            name_pattern + r"\s+R(?P<refinement>[1-5])\b",
            flags=re.I,
        )

    matches = list(row_pattern.finditer(text))
    rows: list[dict[str, Any]] = []
    for index, match in enumerate(matches):
        next_start = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        row_text = norm(text[match.start():next_start])
        name = norm(match.group("weapon")).strip('"“”')
        # Map source punctuation/spacing back to the canonical catalog spelling.
        canonical = next((item for item in weapon_names if norm_key(item) == norm_key(name)), name)
        team_percent = float(match.group("team_percent")) if require_percent else None
        solo_percent = None
        if require_percent:
            # Only accept a second percentage when it is explicitly labelled Solo.
            solo_match = re.search(
                r"(\d+(?:\.\d+)?)\s*%\s*[A-Za-z][A-Za-z &'’.-]{0,60}?\s*-\s*Solo\b",
                row_text[match.end() - match.start():],
                flags=re.I,
            )
            if solo_match:
                solo_percent = float(solo_match.group(1))
        note_text = row_text[match.end() - match.start():]
        note_text = re.sub(r"^\s*[A-Za-z][A-Za-z &'’.-]{0,60}?\s*-\s*Team\b", " ", note_text, flags=re.I)
        note_text = re.sub(r"^\s*\d+(?:\.\d+)?\s*%\s*[A-Za-z][A-Za-z &'’.-]{0,60}?\s*-\s*Solo\b", " ", note_text, flags=re.I)
        note_text = _clean_weapon_note(note_text)
        row = {
            "weapon": canonical,
            "refinement": int(match.group("refinement")),
            "team_percent": team_percent,
            "solo_percent": solo_percent,
            "relative_values_percent": ([team_percent, solo_percent] if solo_percent is not None else ([team_percent] if team_percent is not None else [])),
            "notes": note_text,
            "catalog_match": norm_key(canonical) in weapon_catalog,
            "source_row_excerpt": row_text[:600],
            "row_parse_method": "catalog_name_refinement_and_percentage" if require_percent else "catalog_name_and_refinement",
        }
        rows.append(row)
    return rows


def extract_ranking_sections(text: str, weapon_names: list[str], weapon_catalog: set[str]) -> dict[str, Any]:
    """Extract weapon rows only when a source row has a weapon + refinement marker.

    This intentionally avoids scanning arbitrary notes for weapon names: prose such as
    'Serpent Spine R5 performs similarly...' must not become an additional ranking row.
    """
    header_pattern = re.compile(r"\bWeapon\s+([A-Za-z0-9][A-Za-z0-9 &'’.-]*?\s+Team)\s+-\s+Team\b", re.I)
    headers = list(header_pattern.finditer(text))
    groups: list[dict[str, Any]] = []
    if headers:
        for index, header in enumerate(headers):
            start = header.start()
            end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
            group_text = text[start:end]
            team_name = norm(header.group(1))
            # header.end() is an absolute offset in the original string, while
            # group_text starts at header.start(). Convert it to a local offset;
            # otherwise later Team view groups are sliced past their contents.
            local_header_end = header.end() - start
            rows = _parse_weapon_rows(group_text[local_header_end:], weapon_names, weapon_catalog, require_percent=True)
            groups.append({
                "team_view": team_name,
                "ranking_method": "percentage_table_text_rows",
                "rows": rows,
                "raw_text": group_text[:9000],
                "review_required": not bool(rows),
            })
    else:
        # Character pages such as Nahida use Weapon Notes rather than numeric rankings.
        rows = _parse_weapon_rows(text, weapon_names, weapon_catalog, require_percent=True)
        if rows:
            groups.append({
                "team_view": None,
                "ranking_method": "percentage_rows_without_team_view",
                "rows": rows,
                "raw_text": text[:9000],
                "review_required": False,
            })
        else:
            note_rows = _parse_weapon_rows(text, weapon_names, weapon_catalog, require_percent=False)
            groups.append({
                "team_view": None,
                "ranking_method": "weapon_notes",
                "rows": note_rows,
                "raw_text": text[:9000],
                "review_required": not bool(note_rows),
            })
    return {
        "groups": groups,
        "raw_text": text[:12000],
        "row_count": sum(len(group["rows"]) for group in groups),
        "extraction_method": "refinement_anchored_rows",
    }


def extract_weapon_overview_records(text: str, weapon_names: list[str], weapon_catalog: set[str]) -> list[dict[str, Any]]:
    """Attach the full source sentence to every weapon mentioned in that sentence.

    A sentence can compare several weapons; sharing the sentence is safer than
    assigning the comma-separated tail of one name as the next weapon's rationale.
    """
    if not text:
        return []
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    sentences = re.split(r"(?<=[.!?])\s+", norm(text))
    for sentence in sentences:
        for _, _, name in item_occurrences(sentence, weapon_names):
            key = norm_key(name)
            if key in seen:
                continue
            seen.add(key)
            records.append({
                "name": name,
                "item_type": "weapon",
                "reason": sentence,
                "source_sentence": sentence,
                "catalog_match": key in weapon_catalog,
                "catalog_status": "matched" if key in weapon_catalog else "not_found_or_not_synced",
                "review_required": key not in weapon_catalog,
            })
    return records


def find_cross_category_mentions(text: str, expected_section: str, other_category_names: list[str]) -> list[dict[str, str]]:
    """Flag catalog entities from the opposite type when they appear in a section."""
    result: list[dict[str, str]] = []
    for _, _, name in item_occurrences(text, other_category_names):
        entry = {"name": name, "actual_catalog_category": "weapon" if expected_section == "artifact" else "artifact_set",
                 "found_in_section": expected_section, "status": "cross_category_mention_review"}
        if not any(norm_key(existing["name"]) == norm_key(name) for existing in result):
            result.append(entry)
    return result


def extract_artifact_profile_labels(lines: list[str] | str) -> list[str]:
    """Read labels belonging to the Team view tabs preceding Artifact Notes."""
    text = lines if isinstance(lines, str) else " ".join(lines)
    match = re.search(r"Team\s+view\s*(.*?)(?=Artifact\s+Notes|$)", text, flags=re.I)
    if not match:
        return []
    region = match.group(1)
    known = [
        "Main DPS", "Reaction DPS", "On-Field DPS", "Off-Field DPS",
        "Shield Support", "Sub DPS", "Support", "Hyperbloom",
        "Physical DPS", "Healer", "Driver",
    ]
    hits: list[tuple[int, int, str]] = []
    for label in known:
        pattern = re.compile(r"(?<![A-Za-z])" + re.escape(label) + r"(?![A-Za-z])", re.I)
        hits.extend((m.start(), m.end(), label) for m in pattern.finditer(region))
    hits.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    result: list[str] = []
    occupied: list[tuple[int, int]] = []
    for start, end, label in hits:
        if any(start < prior_end and end > prior_start for prior_start, prior_end in occupied):
            continue
        if label.casefold() not in {item.casefold() for item in result}:
            result.append(label)
            occupied.append((start, end))
    return result


def _stat_alias_patterns() -> list[tuple[str, str]]:
    """Canonical stat names and common source aliases, longest pattern first."""
    pairs = [
        ("Energy Recharge", r"Energy\s+Recharge|ER%?|ER"),
        ("Elemental Mastery", r"Elemental\s+Mastery|EM"),
        ("Pyro DMG%", r"Pyro\s+DMG(?:\s+Bonus|%)?"),
        ("Electro DMG%", r"Electro\s+DMG(?:\s+Bonus|%)?"),
        ("Dendro DMG%", r"Dendro\s+DMG(?:\s+Bonus|%)?"),
        ("Hydro DMG%", r"Hydro\s+DMG(?:\s+Bonus|%)?"),
        ("Anemo DMG%", r"Anemo\s+DMG(?:\s+Bonus|%)?"),
        ("Geo DMG%", r"Geo\s+DMG(?:\s+Bonus|%)?"),
        ("Cryo DMG%", r"Cryo\s+DMG(?:\s+Bonus|%)?"),
        ("Physical DMG%", r"Physical\s+DMG(?:\s+Bonus|%)?"),
        ("CRIT Rate", r"CRIT\s+Rate"),
        ("CRIT DMG", r"CRIT\s+DMG"),
        ("Healing Bonus", r"Healing\s+Bonus"),
        ("ATK%", r"ATK%"),
        ("HP%", r"HP%"),
        ("DEF%", r"DEF%"),
        ("ATK", r"ATK"),
        ("HP", r"HP"),
        ("DEF", r"DEF"),
    ]
    return sorted(pairs, key=lambda pair: len(pair[1]), reverse=True)


def _stat_matches(text: str) -> list[tuple[int, int, str]]:
    patterns = _stat_alias_patterns()
    alternation = "|".join(f"(?:{pattern})" for _, pattern in patterns)
    alias_to_canonical = {
        "er": "Energy Recharge", "er%": "Energy Recharge",
        "em": "Elemental Mastery",
    }
    matches: list[tuple[int, int, str]] = []
    pattern = re.compile(r"(?<![A-Za-z])(" + alternation + r")(?![A-Za-z%])", re.I)
    for match in pattern.finditer(text):
        token = norm(match.group(1))
        canonical = alias_to_canonical.get(token.casefold())
        if canonical is None:
            canonical = next((name for name, expr in patterns if re.fullmatch(expr, token, flags=re.I)), token)
        matches.append((match.start(), match.end(), canonical))
    # Resolve any overlap defensively: the longest matching source token wins.
    chosen: list[tuple[int, int, str]] = []
    for item in sorted(matches, key=lambda value: (value[0], -(value[1] - value[0]))):
        if chosen and item[0] < chosen[-1][1]:
            continue
        chosen.append(item)
    return chosen


def _sentences(text: str) -> list[str]:
    return [norm(part) for part in re.split(r"(?<=[.!?])\s+", norm(text)) if norm(part)]


def _sentence_mentions_options(sentence: str, options: list[str]) -> list[str]:
    """Return options explicitly mentioned by a source sentence."""
    matches = _stat_matches(sentence)
    mentioned = {name for _, _, name in matches}
    upper = sentence.upper()
    has_specific_crit_option = bool(re.search(r"\bCRIT\s+(?:Rate|DMG)\b", sentence, re.I))
    if re.search(r"\bCRIT\b", upper) and not has_specific_crit_option:
        mentioned.update(name for name in options if name in {"CRIT Rate", "CRIT DMG"})
    return [name for name in options if name in mentioned]


def _is_condition_sentence(sentence: str) -> bool:
    return bool(re.search(
        r"\b(?:if|unless|when|whenever|depending on|provided that|only when|only if|"
        r"until|pre-c\d+|at c\d+|before c\d+|after c\d+|assuming|in .*?teams?|"
        r"for .*? teams?|used in .*? teams?|sole priority|requirements?|cap of|overcap|depends on|"
        r"main dps|reaction dps|multiplicative reaction|non-multiplicative reaction|"
        r"hyperbloom|lunar(?:[- ]charged)?|burning team|vaporize|melt team)\b",
        sentence,
        flags=re.I,
    ))


def extract_main_stats_structured(text: str | None) -> dict[str, Any]:
    """Structure stat options while keeping per-option source explanations separate.

    The first occurrence of each canonical stat is treated as a source option.
    Supporting sentences are associated conservatively; this remains a heuristic
    evidence layer, not executable recommendation logic.
    """
    if not text:
        return {"slots": {}, "raw_text": text, "review_required": True}

    marker_candidates = list(re.finditer(r"\b(Sands|Goblet|Circlet)\b", text, flags=re.I))
    markers = []
    seen_slots: set[str] = set()
    for candidate in marker_candidates:
        slot_key = candidate.group(1).casefold()
        if slot_key not in seen_slots:
            markers.append(candidate)
            seen_slots.add(slot_key)

    parsed: dict[str, Any] = {}
    for index, marker in enumerate(markers):
        slot = marker.group(1).title()
        end = markers[index + 1].start() if index + 1 < len(markers) else len(text)
        segment = norm(text[marker.end():end])
        # Use the first occurrence of each canonical stat across the segment.
        # This preserves Prydwen's compact option sequence even when rationale
        # text is concatenated without punctuation between choices.
        option_positions = []
        seen_option_names: set[str] = set()
        for match in _stat_matches(segment):
            if match[2].casefold() not in seen_option_names:
                option_positions.append(match)
                seen_option_names.add(match[2].casefold())
        options = [item[2] for item in option_positions]
        details: dict[str, dict[str, Any]] = {
            option: {
                "name": option,
                "rationale": [],
                "conditions": [],
                "assignment_method": "no_explanation_detected",
                "semantic_review_status": "pending",
            }
            for option in options
        }
        shared_notes: list[str] = []

        # If Prydwen puts a short note between two options, it belongs most closely
        # to the option immediately before that note. Preserve this as heuristic.
        for opt_index, (_opt_start, opt_end, option) in enumerate(option_positions):
            next_start = option_positions[opt_index + 1][0] if opt_index + 1 < len(option_positions) else len(segment)
            adjacent = norm(segment[opt_end:next_start]).strip(" /|,;:-")
            if adjacent and len(re.sub(r"[^A-Za-z]", "", adjacent)) >= 4 and not _stat_matches(adjacent):
                details[option]["rationale"].append(adjacent)
                details[option]["assignment_method"] = "adjacent_source_text_heuristic"

        # Only inspect prose after the end of the initial list. This prevents the
        # concatenated option labels themselves from being copied into rationale.
        narrative_start = option_positions[-1][1] if option_positions else 0
        narrative = norm(segment[narrative_start:])
        for sentence in _sentences(narrative):
            mentioned = _sentence_mentions_options(sentence, options)
            generic_slot_context = bool(re.search(
                r"\b(?:choice|options?|depends on|team buffs|team composition|team receives|team provides)\b",
                sentence,
                re.I,
            ))
            if generic_slot_context and sentence not in shared_notes:
                shared_notes.append(sentence)
            if not mentioned and re.search(r"\bdepends on\b", sentence, re.I):
                mentioned = [name for name in options if name in {"CRIT Rate", "CRIT DMG"}]
            if not mentioned:
                # A sentence immediately following the last listed option most
                # closely belongs to that option unless it describes the slot as
                # a whole. Keep generic slot guidance shared as well.
                if generic_slot_context and sentence not in shared_notes:
                    shared_notes.append(sentence)
                if options:
                    mentioned = [options[-1]]
                else:
                    if sentence not in shared_notes:
                        shared_notes.append(sentence)
                    continue
            for option in mentioned:
                if sentence not in details[option]["rationale"]:
                    details[option]["rationale"].append(sentence)
                if details[option]["assignment_method"] == "no_explanation_detected":
                    details[option]["assignment_method"] = "source_sentence_option_mention_heuristic"

        option_details = []
        for option in options:
            detail = details[option]
            detail["rationale"] = list(dict.fromkeys(detail["rationale"]))
            detail["conditions"] = [sentence for sentence in detail["rationale"] if _is_condition_sentence(sentence)]
            detail["conditions_extraction_method"] = "source_sentence_heuristic"
            option_details.append(detail)

        parsed[slot] = {
            "options": options,
            "option_details": option_details,
            "notes": " ".join(dict.fromkeys(shared_notes)).strip() or None,
            "shared_notes": list(dict.fromkeys(shared_notes)),
            "raw_text": segment,
            "assignment_method": "initial_option_sequence_and_source_sentence_heuristics",
            "semantic_review_status": "pending",
            "review_required": not bool(options) or bool(shared_notes),
        }

    return {
        "slots": parsed,
        "raw_text": text,
        "review_required": not bool(parsed) or any(slot.get("review_required") for slot in parsed.values()),
        "semantic_review_status": "pending",
    }

def extract_stat_priority_structured(text: str | None) -> dict[str, Any]:
    if not text:
        return {"expression": None, "raw_text": text, "review_required": True,
                "conditional_notes": [], "semantic_review_status": "pending"}
    stat_pattern = r"(?:CRIT\s+Rate|CRIT\s+DMG|Energy\s+Recharge|ATK%|HP%|DEF%|Elemental\s+Mastery|ER|EM|ATK|HP|DEF)"
    expression_match = re.search(
        r"(?:Stats\s*)?(" + stat_pattern + r"(?:\s*(?:>|=)\s*" + stat_pattern + r")+)",
        text,
        flags=re.I,
    )
    expression = norm(expression_match.group(1)) if expression_match else None
    groups: list[list[str]] = []
    if expression:
        for group in re.split(r"\s*>\s*", expression):
            groups.append([norm(item) for item in re.split(r"\s*=\s*", group) if norm(item)])

    trailing = text[expression_match.end():] if expression_match else text
    modifier_sentences = _sentences(trailing)
    conditional_notes = [sentence for sentence in modifier_sentences if _is_condition_sentence(sentence)]
    # Contextual priority text is preserved separately so the base expression is
    # never mistaken for a complete, universal rule.
    modifiers = []
    for sentence in modifier_sentences:
        if not sentence:
            continue
        if re.search(r"\b(?:if|unless|when|until|requirements?|cap|sole priority|more valuable|better than|depending on|pre-c\d+|reaction dps|team)\b", sentence, re.I):
            modifiers.append({
                "source_text": sentence,
                "modifier_type": "conditional_or_contextual_priority_note",
                "condition_notes": [sentence] if _is_condition_sentence(sentence) else [],
                "extraction_method": "source_sentence_heuristic",
                "semantic_review_status": "pending",
            })
    return {
        "expression": expression,
        "ordered_groups": groups,
        "conditional_notes": conditional_notes,
        "priority_modifiers": modifiers,
        "raw_text": text,
        "review_required": expression is None or bool(modifiers),
        "semantic_review_status": "pending",
    }

def clean_main_stats_text(text: str | None, character: str) -> str:
    """Remove a trailing Prydwen Investment tab label from joined Main Stats text."""
    cleaned = norm(text or "")
    if not cleaned:
        return cleaned
    # The label can arrive as one text node ("Investment Gaming") or as
    # separate nodes joined by spaces ("Investment" + "Gaming").
    escaped_character = re.escape(norm(character))
    cleaned = re.sub(
        r"\s+(?:Investment\s+" + escaped_character + r"|" + escaped_character + r"\s+Investment)\s*$",
        "",
        cleaned,
        flags=re.I,
    ).strip()
    cleaned = re.sub(r"\s+Investment\s*$", "", cleaned, flags=re.I).strip()
    return cleaned


def clean_main_stats_lines(lines: list[str], character: str) -> list[str]:
    """Clean trailing Investment labels, including labels split across text nodes."""
    cleaned = list(lines)
    while cleaned and not norm(cleaned[-1]):
        cleaned.pop()
    target = norm_key(f"Investment {character}")
    reverse_target = norm_key(f"{character} Investment")
    while cleaned:
        last_key = norm_key(cleaned[-1])
        if last_key in {"investment", target, reverse_target, norm_key(character)}:
            removed_character_only = last_key == norm_key(character)
            cleaned.pop()
            if removed_character_only and cleaned and norm_key(cleaned[-1]) == "investment":
                cleaned.pop()
            continue
        break
    if cleaned:
        cleaned[-1] = clean_main_stats_text(cleaned[-1], character)
        if not cleaned[-1]:
            cleaned.pop()
    # Final pass catches cases where the visible text renderer joined multiple
    # elements into one last line, while preserving the original line structure
    # whenever no cleanup was needed.
    joined = norm(" ".join(cleaned))
    fully_cleaned = clean_main_stats_text(joined, character)
    if fully_cleaned != joined:
        return [fully_cleaned] if fully_cleaned else []
    return cleaned


def clean_weapon_overview(text: str | None, character: str) -> str | None:
    """Remove a trailing repeated section heading accidentally joined to prose."""
    cleaned = norm(text or "")
    if not cleaned:
        return None
    cleaned = re.sub(
        r"\s+Weapons\s+" + re.escape(norm(character)) + r"\s*$",
        "",
        cleaned,
        flags=re.I,
    ).strip()
    if norm_key(cleaned) in {norm_key(character), norm_key("Weapons"), norm_key("Weapon")}:
        return None
    return cleaned or None


def weapon_recommendation_descriptor(weapon_data: dict[str, Any]) -> dict[str, Any]:
    groups = weapon_data.get("groups", [])
    methods = [group.get("ranking_method") for group in groups]
    for group in groups:
        group["recommendation_type"] = "qualitative_notes" if group.get("ranking_method") in {"weapon_notes", "dom_weapon_notes"} else "numeric_ranking"
    if any(method in {"html_table", "dom_ranking_table", "percentage_table_text_rows", "percentage_rows_without_team_view"} for method in methods):
        fmt = "numeric_ranking"
        semantics = "source_numeric_values"
    elif any(method in {"weapon_notes", "dom_weapon_notes"} for method in methods) and any(group.get("rows") for group in groups):
        fmt = "qualitative_notes"
        semantics = "source_display_order_only_no_numeric_rank_inferred"
    else:
        fmt = "not_detected"
        semantics = "none"
    return {
        "format": fmt,
        "ordering_semantics": semantics,
        "groups": groups,
        "row_count": sum(len(group.get("rows", [])) for group in groups),
        "extraction_method": weapon_data.get("extraction_method"),
        "semantic_review_status": "pending",
    }


def _contains_investment_heading(value: str, character: str) -> bool:
    return bool(re.search(
        r"\b(?:Investment\s+" + re.escape(norm(character)) + r"|" + re.escape(norm(character)) + r"\s+Investment)\b",
        value,
        flags=re.I,
    ))


def _walk_strings(value: Any):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for nested in value.values():
            yield from _walk_strings(nested)
    elif isinstance(value, list):
        for nested in value:
            yield from _walk_strings(nested)



def _dom_text(node: Tag | None) -> str:
    return norm(node.get_text(" ", strip=True)) if node else ""


def _canonical_catalog_item(source_name: str, names: list[str]) -> str:
    key = norm_key(source_name)
    for candidate in names:
        if norm_key(candidate) == key:
            return candidate
    return norm(source_name)


def _dom_tab_labels(card: Tag) -> list[str]:
    return [
        _dom_text(tab)
        for tab in card.select(".build-ranking-toolbar [role='tab']")
        if _dom_text(tab)
    ]


def _header_context(header_labels: list[str]) -> str | None:
    contexts = []
    for label in header_labels:
        match = re.match(r"\s*(.+?)\s*-\s*(?:Team|Solo)\s*$", label, flags=re.I)
        if match:
            context = norm(match.group(1))
            if norm_key(context) not in {norm_key(x) for x in contexts}:
                contexts.append(context)
    return contexts[0] if len(contexts) == 1 else None


def _parse_dom_percentage(cell: Tag, fallback_header: str = "") -> dict[str, Any] | None:
    strong = cell.find("strong")
    value_text = _dom_text(strong) or _dom_text(cell)
    match = re.search(r"(\d+(?:\.\d+)?)\s*%", value_text)
    if not match:
        return None
    label = _dom_text(cell.find("em")) or fallback_header
    if re.search(r"\bSolo\b", label, re.I):
        role = "solo"
    elif re.search(r"\bTeam\b", label, re.I):
        role = "team"
    else:
        role = "unclassified"
    return {"label": label or None, "value_percent": float(match.group(1)), "role": role}


def extract_weapon_groups_from_dom(card: Tag, weapon_names: list[str], weapon_catalog: set[str]) -> dict[str, Any]:
    """Extract weapon recommendation tables using Prydwen's DOM row/cell boundaries."""
    tables = card.select(".build-ranking-browser .build-rank-table.weapon-rank-table")
    if not tables:
        tables = card.select(".build-rank-table.weapon-rank-table")
    tab_labels = _dom_tab_labels(card)
    groups: list[dict[str, Any]] = []
    source_row_total = 0
    unparsed: list[dict[str, Any]] = []

    for table_index, table in enumerate(tables):
        header = table.select_one(".build-rank-head")
        header_labels = [_dom_text(x) for x in header.find_all(["span", "div"], recursive=False)] if header else []
        if not header_labels and header:
            header_labels = [_dom_text(x) for x in header.find_all(["span", "div"]) if _dom_text(x)]
        tab_label = tab_labels[table_index] if table_index < len(tab_labels) else None
        header_context = _header_context(header_labels)
        context_label = tab_label or header_context
        has_numeric_columns = any(re.search(r"\b(?:Team|Solo)\b", label, re.I) for label in header_labels)
        source_rows = table.select(":scope > .build-rank-row")
        if not source_rows:
            source_rows = table.select(".build-rank-row")
        source_row_total += len(source_rows)
        rows: list[dict[str, Any]] = []

        for row_index, row in enumerate(source_rows):
            item_name_node = row.select_one(".build-item-name strong")
            if item_name_node is None:
                item_name_node = row.select_one(".build-item-name a")
            source_name = _dom_text(item_name_node)
            refinement_text = _dom_text(row.select_one(".build-gear-dupes"))
            refinement_match = re.search(r"\bR([1-5])\b", refinement_text, re.I)
            if not source_name or not refinement_match:
                unparsed.append({
                    "table_index": table_index,
                    "row_index": row_index,
                    "source_text": _dom_text(row),
                    "reason": "missing_item_name_or_refinement",
                })
                continue

            canonical = _canonical_catalog_item(source_name, weapon_names)
            percentage_values: list[dict[str, Any]] = []
            cells = row.select(".team-dmg-cell")
            if cells:
                has_numeric_columns = True
            for cell_index, cell in enumerate(cells):
                fallback = header_labels[cell_index + 1] if cell_index + 1 < len(header_labels) else ""
                parsed_value = _parse_dom_percentage(cell, fallback)
                if parsed_value:
                    percentage_values.append(parsed_value)
            team_values = [x["value_percent"] for x in percentage_values if x["role"] == "team"]
            solo_values = [x["value_percent"] for x in percentage_values if x["role"] == "solo"]
            note_node = row.select_one(".weapon-note")
            note = _dom_text(note_node)
            if note in {"—", "-", "–"}:
                note = None
            source_href_node = row.select_one(".build-item-name a[href]")
            row_classes = list(row.get("class", []))
            rows.append({
                "weapon": canonical,
                "source_name": source_name,
                "refinement": int(refinement_match.group(1)),
                "team_percent": team_values[0] if team_values else None,
                "solo_percent": solo_values[0] if solo_values else None,
                "percentage_values": percentage_values,
                "relative_values_percent": [x["value_percent"] for x in percentage_values],
                "notes": note,
                "catalog_match": norm_key(canonical) in weapon_catalog,
                "source_href": source_href_node.get("href") if source_href_node else None,
                "source_rank_class": "top_rank" if "top-rank" in row_classes else "listed",
                "source_row_excerpt": _dom_text(row),
                "row_parse_method": "prydwen_dom_rank_row",
                "semantic_review_status": "pending",
                "review_required": (
                    norm_key(canonical) not in weapon_catalog
                    or (has_numeric_columns and (not percentage_values or any(value["role"] == "unclassified" for value in percentage_values)))
                ),
            })

        ranking_method = "dom_ranking_table" if has_numeric_columns else "dom_weapon_notes"
        recommendation_type = "numeric_ranking" if has_numeric_columns else "qualitative_notes"
        groups.append({
            "team_view": tab_label,
            "source_context_label": context_label,
            "header_context": header_context,
            "table_index": table_index,
            "header_labels": header_labels,
            "ranking_method": ranking_method,
            "recommendation_type": recommendation_type,
            "rows": rows,
            "source_row_count": len(source_rows),
            "parsed_row_count": len(rows),
            "unparsed_row_count": len(source_rows) - len(rows),
            "unparsed_source_rows": [x for x in unparsed if x["table_index"] == table_index],
            "raw_text": _dom_text(table)[:12000],
            "review_required": (
                len(rows) != len(source_rows)
                or not rows
                or (bool(tab_labels) and len(tab_labels) != len(tables))
                or (len(tables) > 1 and not tab_labels)
                or any(not row.get("catalog_match") or row.get("review_required") for row in rows)
            ),
            "semantic_review_status": "pending",
        })

    expected_groups = len(tables)
    group_mapping_complete = (not tab_labels or len(tab_labels) == len(tables)) and not (len(tables) > 1 and not tab_labels)
    return {
        "groups": groups,
        "row_count": sum(len(g["rows"]) for g in groups),
        "source_group_count": expected_groups,
        "source_row_count": source_row_total,
        "unparsed_source_rows": unparsed,
        "unparsed_row_count": len(unparsed),
        "context_mapping_complete": group_mapping_complete,
        "review_required": not groups or any(group.get("review_required") for group in groups),
        "extraction_method": "prydwen_dom_rank_rows",
    }


def _is_artifact_combination(name: str) -> bool:
    return bool(re.search(r"\b2\s*P(?:C|iece)\b|\bcombinations?\b", name, re.I))


def extract_artifact_profiles_from_dom(card: Tag, artifact_names: list[str], artifact_catalog: set[str], local_weapon_names: list[str]) -> dict[str, Any]:
    """Extract artifact profile tables with exact table/tab and row boundaries."""
    tables = card.select(".build-ranking-browser .build-rank-table.artifact-rank-table")
    if not tables:
        tables = card.select(".build-rank-table.artifact-rank-table")
    tab_labels = _dom_tab_labels(card)
    profiles: dict[str, Any] = {}
    unparsed: list[dict[str, Any]] = []
    source_rows_total = 0

    for table_index, table in enumerate(tables):
        header = table.select_one(".build-rank-head")
        header_labels = [_dom_text(x) for x in header.find_all(["span", "div"], recursive=False)] if header else []
        tab_label = tab_labels[table_index] if table_index < len(tab_labels) else None
        source_label = tab_label or ("general" if len(tables) == 1 else f"source_profile_{table_index + 1}")
        profile_key = re.sub(r"[^a-z0-9]+", "_", source_label.casefold()).strip("_") or f"source_profile_{table_index + 1}"
        source_rows = table.select(":scope > .build-rank-row") or table.select(".build-rank-row")
        source_rows_total += len(source_rows)
        items: list[dict[str, Any]] = []
        local_unparsed: list[dict[str, Any]] = []

        for row_index, row in enumerate(source_rows):
            item_node = row.select_one(".build-item-name strong") or row.select_one(".build-item-name")
            source_name = _dom_text(item_node)
            if not source_name:
                entry = {"table_index": table_index, "row_index": row_index, "source_text": _dom_text(row), "reason": "missing_item_name"}
                unparsed.append(entry); local_unparsed.append(entry)
                continue
            canonical = _canonical_catalog_item(source_name, artifact_names)
            composite = _is_artifact_combination(source_name)
            matched = norm_key(canonical) in artifact_catalog
            note = _dom_text(row.select_one(".weapon-note")) or None
            if note in {"—", "-", "–"}:
                note = None
            row_classes = list(row.get("class", []))
            if composite:
                classification = "placeholder"
                item_type = "artifact_combination"
                catalog_status = "composite_not_single_catalog_item"
                catalog_match: bool | None = None
            else:
                classification = "primary" if "top-rank" in row_classes else "alternative"
                item_type = "artifact_set"
                catalog_status = "matched" if matched else "not_found_or_not_synced"
                catalog_match = matched

            conditions = extract_artifact_conditions(note)
            items.append({
                "name": canonical,
                "source_name": source_name,
                "item_type": item_type,
                "reason": note,
                "catalog_match": catalog_match,
                "catalog_status": catalog_status,
                "source_classification": classification,
                "classification_origin": "source_dom_rank_class" if not composite else "source_name_pattern",
                "source_rank_class": "top_rank" if "top-rank" in row_classes else "listed",
                "conditions": conditions,
                "conditions_extraction_method": "source_sentence_heuristic",
                "source_href": (row.select_one(".build-item-name a[href]").get("href") if row.select_one(".build-item-name a[href]") else None),
                "semantic_review_status": "pending",
                "review_required": (not matched and not composite),
                "source_row_excerpt": _dom_text(row),
            })

        profiles[profile_key] = {
            "items": items,
            "cross_category_mentions": find_cross_category_mentions(" ".join(x.get("reason") or "" for x in items), "artifact", local_weapon_names),
            "raw_text": _dom_text(table)[:9000],
            "profile_assignment_method": "dom_table_to_tab_order" if tab_label else ("single_dom_table_general" if len(tables) == 1 else "dom_table_order_unlabeled"),
            "source_profile_label": tab_label,
            "source_table_index": table_index,
            "source_row_count": len(source_rows),
            "parsed_row_count": len(items),
            "unparsed_row_count": len(source_rows) - len(items),
            "unparsed_source_rows": local_unparsed,
            "review_required": (
                len(items) != len(source_rows)
                or (bool(tab_labels) and len(tab_labels) != len(tables))
                or (len(tables) > 1 and not tab_labels)
                or any(item.get("review_required") for item in items)
            ),
        }

    return {
        "profiles": profiles,
        "source_profile_count": len(tables),
        "source_row_count": source_rows_total,
        "output_row_count": sum(len(profile["items"]) for profile in profiles.values()),
        "unparsed_row_count": len(unparsed),
        "unparsed_source_rows": unparsed,
        "context_mapping_complete": (not tab_labels or len(tab_labels) == len(tables)) and not (len(tables) > 1 and not tab_labels),
        "review_required": not profiles or any(profile.get("review_required") for profile in profiles.values()),
        "extraction_method": "prydwen_dom_artifact_rows",
    }


def _canonical_stat_token(value: str) -> str | None:
    cleaned = norm(value)
    aliases = {
        "pyro dmg": "Pyro DMG%", "pyro dmg bonus": "Pyro DMG%", "pyro dmg%": "Pyro DMG%",
        "hydro dmg": "Hydro DMG%", "hydro dmg bonus": "Hydro DMG%", "hydro dmg%": "Hydro DMG%",
        "electro dmg": "Electro DMG%", "electro dmg bonus": "Electro DMG%", "electro dmg%": "Electro DMG%",
        "dendro dmg": "Dendro DMG%", "dendro dmg bonus": "Dendro DMG%", "dendro dmg%": "Dendro DMG%",
        "cryo dmg": "Cryo DMG%", "cryo dmg bonus": "Cryo DMG%", "cryo dmg%": "Cryo DMG%",
        "anemo dmg": "Anemo DMG%", "anemo dmg bonus": "Anemo DMG%", "anemo dmg%": "Anemo DMG%",
        "geo dmg": "Geo DMG%", "geo dmg bonus": "Geo DMG%", "geo dmg%": "Geo DMG%",
        "physical dmg": "Physical DMG%", "physical dmg bonus": "Physical DMG%", "physical dmg%": "Physical DMG%",
        "energy recharge": "Energy Recharge", "er": "Energy Recharge", "er%": "Energy Recharge",
        "elemental mastery": "Elemental Mastery", "em": "Elemental Mastery",
        "crit rate": "CRIT Rate", "crit dmg": "CRIT DMG", "atk%": "ATK%", "hp%": "HP%", "def%": "DEF%",
        "atk": "ATK", "hp": "HP", "def": "DEF", "healing bonus": "Healing Bonus",
    }
    return aliases.get(cleaned.casefold())


def _parse_dom_stat_expression(raw_expression: str) -> dict[str, Any]:
    matches = _stat_matches(raw_expression)
    options: list[str] = []
    for _start, _end, token in matches:
        canonical = _canonical_stat_token(token) or token
        if canonical not in options:
            options.append(canonical)
    operators = []
    for index, match in enumerate(matches[:-1]):
        between = raw_expression[match[1]:matches[index + 1][0]]
        operator = next((value for value in ("/", ">", "=") if value in between), None)
        operators.append(operator)
    semantics = (
        "ordered_priority" if ">" in operators else
        "equivalent_priority" if "=" in operators else
        "alternative_or_context_dependent" if "/" in operators else
        "single_option" if options else "unparsed"
    )
    return {"options": options, "operators": operators, "semantics": semantics}


def extract_main_stats_from_dom(card: Tag) -> dict[str, Any]:
    """Extract main stats from Prydwen slot/article DOM, never from free prose mentions."""
    slots: dict[str, Any] = {}
    source_rows = card.select(".main-stat-row")
    unparsed_rows: list[dict[str, Any]] = []
    unparsed_option_groups: list[dict[str, Any]] = []
    source_option_group_count = 0
    for row_index, row in enumerate(source_rows):
        slot_node = row.select_one(".main-stat-slot")
        slot = _dom_text(slot_node.select_one("span")) if slot_node else ""
        slot = slot or (slot_node.get("aria-label", "") if slot_node else "")
        slot = norm(slot).title()
        if slot not in {"Sands", "Goblet", "Circlet"}:
            unparsed_rows.append({"row_index": row_index, "source_text": _dom_text(row), "reason": "unknown_slot_label"})
            continue
        option_articles = row.select(".main-stat-options > article")
        if not option_articles:
            option_articles = row.select(".main-stat-options article")
        option_groups: list[dict[str, Any]] = []
        options: list[str] = []
        option_details: list[dict[str, Any]] = []
        shared_notes: list[str] = []

        for group_index, article in enumerate(option_articles):
            source_option_group_count += 1
            strong = article.find("strong")
            raw_expression = _dom_text(strong)
            parsed_expression = _parse_dom_stat_expression(raw_expression)
            group_options = parsed_expression["options"]
            if not group_options:
                unparsed_option_groups.append({
                    "slot": slot,
                    "group_index": group_index,
                    "source_expression": raw_expression,
                    "source_text": _dom_text(article),
                    "reason": "no_stat_tokens_found_in_strong_element",
                })
            rationale = [_dom_text(p) for p in article.find_all("p") if _dom_text(p)]
            condition_tags: list[str] = []
            for paragraph in rationale:
                for tag in re.findall(r"\[([^\]]{1,60})\]", paragraph):
                    if tag not in condition_tags:
                        condition_tags.append(tag)
                if paragraph not in shared_notes:
                    shared_notes.append(paragraph)
            conditions = [p for p in rationale if _is_condition_sentence(p) or re.search(r"\[[^\]]+\]", p)]

            option_group = {
                "source_expression": raw_expression or None,
                "options": group_options,
                "operators": parsed_expression["operators"],
                "expression_semantics": parsed_expression["semantics"],
                "condition_tags": condition_tags,
                "rationale": rationale,
                "conditions": conditions,
                "source_group_index": group_index,
                "semantic_review_status": "pending",
            }
            option_groups.append(option_group)

            for option in group_options:
                if option not in options:
                    options.append(option)
                # Only associate a rationale with an option when that sentence names
                # the option, or the source provides one shared group-level condition.
                assigned_rationale: list[str] = []
                assigned_conditions: list[str] = []
                for paragraph in rationale:
                    explicitly_mentions = _sentence_mentions_options(paragraph, [option])
                    # A condition applying to the explicit CRIT pair can be shared by both.
                    crit_pair_shared = (
                        len(group_options) == 2
                        and set(group_options) == {"CRIT Rate", "CRIT DMG"}
                        and re.search(r"\b(?:depends on|depending on|constellations?|weapon)", paragraph, re.I)
                    )
                    if explicitly_mentions or crit_pair_shared or condition_tags:
                        # Avoid assigning a Goblet-specific rationale to a Sands option.
                        explicit_slots = {x.casefold() for x in re.findall(r"\b(Sands|Goblet|Circlet)\b", paragraph, re.I)}
                        if explicit_slots and slot.casefold() not in explicit_slots:
                            continue
                        assigned_rationale.append(paragraph)
                        if paragraph in conditions:
                            assigned_conditions.append(paragraph)
                detail = {
                    "name": option,
                    "source_expression": raw_expression,
                    "source_group_index": group_index,
                    "rationale": assigned_rationale,
                    "conditions": assigned_conditions,
                    "condition_tags": condition_tags,
                    "assignment_method": "same_dom_option_article",
                    "semantic_review_status": "pending",
                }
                option_details.append(detail)

        if not options:
            unparsed_rows.append({"row_index": row_index, "source_text": _dom_text(row), "reason": "no_stat_options_found"})
        slots[slot] = {
            "options": options,
            "option_groups": option_groups,
            "option_details": option_details,
            "notes": " ".join(shared_notes) or None,
            "shared_notes": shared_notes,
            "raw_text": _dom_text(row),
            "assignment_method": "prydwen_dom_main_stat_slot_and_option_articles",
            "semantic_review_status": "pending",
            "review_required": not bool(options) or any(item.get("slot") == slot for item in unparsed_option_groups),
        }

    output_option_group_count = sum(len(slot.get("option_groups", [])) for slot in slots.values())
    return {
        "slots": slots,
        "source_slot_count": len(source_rows),
        "output_slot_count": len(slots),
        "unparsed_slot_count": len(unparsed_rows),
        "source_option_group_count": source_option_group_count,
        "output_option_group_count": output_option_group_count,
        "unparsed_option_group_count": len(unparsed_option_groups),
        "unparsed_option_groups": unparsed_option_groups,
        "unparsed_source_rows": unparsed_rows,
        "extraction_method": "prydwen_dom_main_stats_rows",
        "raw_text": " ".join(_dom_text(row) for row in source_rows),
        "review_required": bool(unparsed_rows) or bool(unparsed_option_groups) or len(slots) != len(source_rows) or len(slots) != 3,
        "semantic_review_status": "pending",
    }


def extract_build(html: str, character: str, page_url: str, catalog: dict[str, Any], catalog_is_sample: bool) -> dict[str, Any]:
    soup, lines, all_text = visible_lines(html)
    title_tag = soup.find("h1")
    page_title = norm(title_tag.get_text(" ", strip=True)) if title_tag else (soup.title.get_text(" ", strip=True) if soup.title else None)
    if page_title and norm_key(character) not in norm_key(page_title):
        raise ValueError(f"Page title does not match requested character '{character}': {page_title}")

    build_start = locate_build_start(lines, character)
    if build_start is None:
        diagnostics = diagnose_build_markup(html, character)
        title_text = diagnostics.get("document_title") or "<no title>"
        main_chars = diagnostics.get("main_text_characters", 0)
        body_chars = diagnostics.get("body_text_characters", 0)
        heading_preview = ", ".join(diagnostics.get("headings", [])[:12]) or "<no heading tags>"
        raise ValueError(
            "Could not locate the character-specific Build section in visible HTML. "
            f"Document title={title_text!r}; main text={main_chars} chars; "
            f"body text={body_chars} chars; headings={heading_preview}. "
            "Run with --save-raw-html and inspect the generated debug report. "
            "If the Build content is client-rendered, requests alone may not receive it."
        )

    stats_end = find_line(lines, lambda line: norm_key(line) in {norm_key(f"{character} Statistics"), norm_key("Statistics")}, build_start + 1)
    build_lines = lines[build_start + 1 : stats_end] if stats_end is not None else lines[build_start + 1 :]

    local_weapon_names = catalog.get("weapons", [])
    local_artifacts = catalog.get("artifact_sets", [])
    weapon_catalog = {norm_key(x) for x in local_weapon_names}
    artifact_catalog = {norm_key(x) for x in local_artifacts}

    # Legacy text slices remain available for simplified fixtures and markup variants.
    weapon_heading = find_heading(build_lines, ["Weapons"])
    artifact_heading = find_heading(build_lines, ["Artifact Sets"])
    main_stats_heading = find_heading(build_lines, ["Main Stats", "Artifact main stats"])
    investment_heading = find_line(build_lines, lambda line: "investment priority" in line.casefold())

    weapon_rank_start = find_heading(build_lines, [f"{character} Weapon Ranking", "Weapon Ranking"])
    weapon_intro_lines = slice_lines(build_lines, weapon_heading, weapon_rank_start)
    weapon_rank_end = artifact_heading
    weapon_rank_lines = slice_lines(build_lines, weapon_rank_start, weapon_rank_end)
    weapon_overview_source_text = norm(" ".join(weapon_intro_lines)) or None
    weapon_intro = clean_weapon_overview(weapon_overview_source_text, character)
    weapon_rank_text = norm(" ".join(weapon_rank_lines))
    weapon_overview_items = extract_weapon_overview_records(weapon_intro or "", local_weapon_names, weapon_catalog)
    if not weapon_overview_items:
        weapon_intro = None

    artifact_end = main_stats_heading if main_stats_heading is not None else investment_heading
    artifact_lines = slice_lines(build_lines, artifact_heading, artifact_end)
    artifact_text = norm(" ".join(artifact_lines))
    note_matches = list(re.finditer(r"\bArtifact\s+Notes\b", artifact_text, flags=re.I))
    artifact_profiles: dict[str, Any] = {}
    profile_labels = extract_artifact_profile_labels(artifact_text)
    profile_slices: list[tuple[str, str, bool]] = []
    if len(note_matches) >= 2:
        for index, marker in enumerate(note_matches):
            end_pos = note_matches[index + 1].start() if index + 1 < len(note_matches) else len(artifact_text)
            label = profile_labels[index] if index < len(profile_labels) else None
            key_label = label or f"source_profile_{index + 1}"
            key = re.sub(r"[^a-z0-9]+", "_", key_label.casefold()).strip("_") or f"source_profile_{index + 1}"
            profile_slices.append((key, artifact_text[marker.end():end_pos], label is None))
        profile_method = "repeated_artifact_notes_with_team_view_labels" if len(profile_labels) >= len(note_matches) else "repeated_artifact_notes_source_order_review"
    elif len(note_matches) == 1:
        label = profile_labels[0] if profile_labels else None
        key = re.sub(r"[^a-z0-9]+", "_", label.casefold()).strip("_") if label else "general"
        profile_slices = [(key or "general", artifact_text[note_matches[0].end():], False)]
        profile_method = "single_artifact_notes_block_general" if not label else "single_artifact_notes_block_labeled"
    else:
        profile_slices = [("general", artifact_text, True)]
        profile_method = "artifact_notes_marker_not_detected"

    for profile, profile_text, needs_profile_review in profile_slices:
        artifacts = extract_entity_records(
            profile_text,
            [*local_artifacts, "2PC EM Combinations", "2PC HP% Combinations", "2PC Combinations", "2PC Hydro / HP% / EM Combinations"],
            "artifact_set",
            artifact_catalog,
        )
        for artifact in artifacts:
            artifact["classification_origin"] = "parser_heuristic"
            artifact["semantic_review_status"] = "pending"
            if _is_artifact_combination(artifact["name"]):
                artifact["item_type"] = "artifact_combination"
                artifact["catalog_match"] = None
                artifact["catalog_status"] = "composite_not_single_catalog_item"
                artifact["source_classification"] = "placeholder"
                artifact["review_required"] = False
        artifact_profiles[profile] = {
            "items": artifacts,
            "cross_category_mentions": find_cross_category_mentions(profile_text, "artifact", local_weapon_names),
            "raw_text": profile_text[:7000],
            "profile_assignment_method": profile_method,
            "source_profile_label": next((label for label in profile_labels if re.sub(r"[^a-z0-9]+", "_", label.casefold()).strip("_") == profile), None),
            "review_required": needs_profile_review,
        }

    weapon_rankings = extract_ranking_sections(weapon_rank_text, local_weapon_names, weapon_catalog)
    main_stats_lines = clean_main_stats_lines(
        slice_lines(build_lines, main_stats_heading, investment_heading), character
    )
    main_stats_text = clean_main_stats_text(" ".join(main_stats_lines), character) or None
    stats_priority_end = find_heading(build_lines, ["Talents", "Constellations"])
    stats_priority_lines = slice_lines(build_lines, investment_heading, stats_priority_end)

    # DOM-first extraction. Prydwen uses div-based build cards, so reading the
    # actual row/slot/tab boundaries is more reliable than interpreting a flattened
    # body-text stream. The text parser above remains a compatibility fallback for
    # fixtures and future markup variants without these cards.
    dom_completeness: dict[str, Any] = {}
    weapon_card = soup.select_one("article.build-weapons-card")
    if weapon_card:
        overview_card = soup.select_one("article.build-weapon-intro")
        overview_body = overview_card.select_one(".review-source-body") if overview_card else None
        if overview_body:
            weapon_overview_source_text = _dom_text(overview_body) or None
            weapon_intro = clean_weapon_overview(weapon_overview_source_text, character)
            weapon_overview_items = extract_weapon_overview_records(weapon_intro or "", local_weapon_names, weapon_catalog)
            if not weapon_overview_items:
                weapon_intro = None
        else:
            weapon_overview_source_text = None
            weapon_intro = None
            weapon_overview_items = []

        weapon_rankings = extract_weapon_groups_from_dom(weapon_card, local_weapon_names, weapon_catalog)
        dom_completeness["weapon"] = {
            "source_group_count": weapon_rankings["source_group_count"],
            "output_group_count": len(weapon_rankings["groups"]),
            "source_row_count": weapon_rankings["source_row_count"],
            "output_row_count": weapon_rankings["row_count"],
            "unparsed_row_count": weapon_rankings["unparsed_row_count"],
            "context_mapping_complete": weapon_rankings["context_mapping_complete"],
            "catalog_unmatched_count": sum(1 for group in weapon_rankings["groups"] for row in group["rows"] if not row.get("catalog_match")),
            "review_required": weapon_rankings["review_required"],
        }

    artifact_card = soup.select_one("article.build-artifacts-card")
    if artifact_card:
        artifact_dom = extract_artifact_profiles_from_dom(artifact_card, local_artifacts, artifact_catalog, local_weapon_names)
        artifact_profiles = artifact_dom["profiles"]
        dom_completeness["artifact"] = {
            "source_group_count": artifact_dom["source_profile_count"],
            "output_group_count": len(artifact_profiles),
            "source_row_count": artifact_dom["source_row_count"],
            "output_row_count": artifact_dom["output_row_count"],
            "unparsed_row_count": artifact_dom["unparsed_row_count"],
            "context_mapping_complete": artifact_dom["context_mapping_complete"],
            "catalog_unmatched_count": sum(1 for profile in artifact_profiles.values() for item in profile["items"] if item.get("catalog_match") is False),
            "review_required": artifact_dom["review_required"],
        }

    main_stats_card = soup.select_one("article.build-main-stats-card")
    main_stats_structured = None
    if main_stats_card:
        main_stats_structured = extract_main_stats_from_dom(main_stats_card)
        main_stats_text = main_stats_structured.get("raw_text") or None
        dom_completeness["main_stats"] = {
            "source_slot_count": main_stats_structured["source_slot_count"],
            "output_slot_count": main_stats_structured["output_slot_count"],
            "unparsed_slot_count": main_stats_structured["unparsed_slot_count"],
            "source_option_group_count": main_stats_structured["source_option_group_count"],
            "output_option_group_count": main_stats_structured["output_option_group_count"],
            "unparsed_option_group_count": main_stats_structured["unparsed_option_group_count"],
            "review_required": main_stats_structured["review_required"],
        }
    if main_stats_structured is None:
        main_stats_structured = extract_main_stats_structured(main_stats_text)

    table_groups = extract_weapon_rankings_from_tables(soup, local_weapon_names, weapon_catalog)
    if not weapon_card and table_groups:
        weapon_rankings["groups"] = table_groups
        weapon_rankings["row_count"] = sum(len(group["rows"]) for group in table_groups)
        weapon_rankings["extraction_method"] = "html_table_cells_with_header_labels"

    for record in weapon_overview_items:
        record["semantic_review_status"] = "pending"
    for group in weapon_rankings.get("groups", []):
        group["semantic_review_status"] = "pending"
        for row in group.get("rows", []):
            row["semantic_review_status"] = "pending"

    weapon_recommendations = weapon_recommendation_descriptor(weapon_rankings)
    updated = get_last_updated(all_text)
    char_names = {norm_key(x) for x in catalog.get("characters", [])}
    character_match = norm_key(character) in char_names if catalog.get("characters") else None

    selected_char_count = len(weapon_intro or "") + len(weapon_rank_text) + len(artifact_text) + len(main_stats_text or "") + len(" ".join(stats_priority_lines))
    return {
        "schema_version": "0.2.6",
        "parser_version": PARSER_VERSION,
        "character": character,
        "source": {
            "site": "Prydwen",
            "page_title": page_title,
            "url": page_url,
            "last_updated": updated,
        },
        "character_validation": {
            "catalog_match": character_match,
            "catalog_status": "matched" if character_match else ("not_found" if character_match is False else "catalog_not_available"),
        },
        "build": {
            "weapon_overview": weapon_intro,
            "weapon_overview_source_text": weapon_overview_source_text,
            "weapon_overview_items": weapon_overview_items,
            "weapon_overview_cross_category_mentions": find_cross_category_mentions(weapon_intro or "", "weapon", local_artifacts),
            "weapon_recommendations": weapon_recommendations,
            "weapon_rankings": weapon_rankings,  # compatibility alias; use weapon_recommendations in new consumers
            "artifact_profiles": artifact_profiles,
            "main_stats": main_stats_text,
            "main_stats_structured": main_stats_structured,
            "stat_priority": " ".join(stats_priority_lines).strip() or None,
            "stat_priority_structured": extract_stat_priority_structured(" ".join(stats_priority_lines).strip() or None),
        },
        "catalog": {
            "source": catalog.get("catalog_source"),
            "api_version": catalog.get("catalog_api_version"),
            "dataset_version": catalog.get("catalog_dataset_version"),
            "catalog_import_id": catalog.get("catalog_import_id"),
            "payload_sha256": catalog.get("payload_sha256"),
            "synced_at_utc": catalog.get("synced_at_utc"),
            "using_sample_catalog": catalog_is_sample,
            "counts": {
                "characters": len(catalog.get("characters", [])),
                "artifact_sets": len(local_artifacts),
                "weapons": len(local_weapon_names),
            },
        },
        "metrics": {
            "html_bytes": len(html.encode("utf-8")),
            "visible_text_characters": len(all_text),
            "build_section_characters": len(" ".join(build_lines)),
            "selected_build_characters": selected_char_count,
            "llm_calls": 0,
            "api_tokens_used": 0,
        },
        "extraction_quality": {
            "dom_completeness": dom_completeness,
            "dom_extraction_has_warnings": any(
                values.get("source_group_count", values.get("source_slot_count", 0)) != values.get("output_group_count", values.get("output_slot_count", 0))
                or values.get("source_row_count", values.get("source_slot_count", 0)) != values.get("output_row_count", values.get("output_slot_count", 0))
                or values.get("unparsed_row_count", values.get("unparsed_slot_count", 0)) > 0
                or values.get("unparsed_option_group_count", 0) > 0
                or values.get("catalog_unmatched_count", 0) > 0
                or values.get("source_group_count") == 0
                or values.get("source_slot_count") == 0
                or values.get("source_slot_count", 3) != 3
                or values.get("context_mapping_complete") is False
                or values.get("review_required") is True
                for values in dom_completeness.values()
            ),
            "last_updated_found": updated is not None,
            "weapon_overview_found": weapon_intro is not None,
            "weapon_overview_boundary_clean": not bool(re.search(r"\bWeapons\s+" + re.escape(character) + r"\s*$", weapon_intro or "", flags=re.I)),
            "weapon_recommendation_format": weapon_recommendations["format"],
            "weapon_ranking_row_count": weapon_rankings.get("row_count", 0),
            "weapon_ranking_group_count": len(weapon_rankings.get("groups", [])),
            "weapon_source_group_count": dom_completeness.get("weapon", {}).get("source_group_count"),
            "weapon_source_row_count": dom_completeness.get("weapon", {}).get("source_row_count"),
            "weapon_unparsed_source_row_count": dom_completeness.get("weapon", {}).get("unparsed_row_count"),
            "weapon_context_mapping_complete": dom_completeness.get("weapon", {}).get("context_mapping_complete"),
            "artifact_source_row_count": dom_completeness.get("artifact", {}).get("source_row_count"),
            "artifact_unparsed_source_row_count": dom_completeness.get("artifact", {}).get("unparsed_row_count"),
            "main_stats_source_slot_count": dom_completeness.get("main_stats", {}).get("source_slot_count"),
            "main_stats_unparsed_slot_count": dom_completeness.get("main_stats", {}).get("unparsed_slot_count"),
            "main_stats_source_option_group_count": dom_completeness.get("main_stats", {}).get("source_option_group_count"),
            "main_stats_output_option_group_count": dom_completeness.get("main_stats", {}).get("output_option_group_count"),
            "main_stats_unparsed_option_group_count": dom_completeness.get("main_stats", {}).get("unparsed_option_group_count"),
            "weapon_rankings_need_review": any(
                group.get("review_required") or not group.get("rows")
                for group in weapon_rankings.get("groups", [])
            ),
            "artifact_profile_count": len(artifact_profiles),
            "artifact_condition_note_count": sum(
                len(entry.get("conditions", []))
                for profile in artifact_profiles.values()
                for entry in profile.get("items", [])
            ),
            "artifact_profiles_need_review": any(
                profile.get("review_required")
                or any(
                    entry.get("review_required")
                    or (
                        entry.get("source_classification") in {"conditional", "conditional_primary"}
                        and not entry.get("conditions")
                    )
                    for entry in profile.get("items", [])
                )
                for profile in artifact_profiles.values()
            ),
            "main_stats_structured": bool(main_stats_structured.get("slots")),
            "main_stats_extraction_review_required": bool(main_stats_structured.get("review_required")),
            "main_stats_boundary_clean": not any(
                _contains_investment_heading(value, character)
                for value in _walk_strings(main_stats_structured)
            ),
            "stat_priority_structured": bool(extract_stat_priority_structured(" ".join(stats_priority_lines).strip() or None).get("expression")),
            "stat_priority_extraction_review_required": bool(extract_stat_priority_structured(" ".join(stats_priority_lines).strip() or None).get("review_required")),
            "stat_priority_context_notes_count": len(extract_stat_priority_structured(" ".join(stats_priority_lines).strip() or None).get("priority_modifiers", [])),
        },
        "review": {
            "parsing_status": "parsed_with_warnings" if any(
                values.get("source_group_count", values.get("source_slot_count", 0)) != values.get("output_group_count", values.get("output_slot_count", 0))
                or values.get("source_row_count", values.get("source_slot_count", 0)) != values.get("output_row_count", values.get("output_slot_count", 0))
                or values.get("unparsed_row_count", values.get("unparsed_slot_count", 0)) > 0
                or values.get("unparsed_option_group_count", 0) > 0
                or values.get("catalog_unmatched_count", 0) > 0
                or values.get("source_group_count") == 0
                or values.get("source_slot_count") == 0
                or values.get("source_slot_count", 3) != 3
                or values.get("context_mapping_complete") is False
                or values.get("review_required") is True
                for values in dom_completeness.values()
            ) else "parsed",
            "semantic_review_status": "pending",
            "semantic_review_required": True,
            "semantic_reviewed_at_utc": None,
            "notes": [
                "Parsing success and catalog identity matching do not establish build suitability or recommendation correctness.",
                "Artifact classifications, Main Stats option associations, conditions, and Stat Priority modifiers are heuristic source interpretations.",
                "A human semantic review is required before this record is approved for Knowledge Base rule conversion.",
            "Main Stats option associations, option-specific conditions, and Stat Priority modifiers are evidence links inferred from nearby text and must be verified against the source page.",
            ],
        },
        "review_notes": [
            "Prydwen weapon/artifact ranking tables and Main Stats are extracted from DOM card, tab, row, and slot boundaries when available; flattened-text parsing is a compatibility fallback.",
            "Artifact profile labels are mapped to DOM tables by source tab order; unparsed rows or tab/table mismatches produce structural warnings.",
            "Main Stats options are read only from source option elements; prose mentions in rationale are not treated as stat options.",
            "Weapon ranking rows require a catalog weapon name plus refinement and (for numeric rankings) an immediately following percentage; weapon mentions in notes are not ranking rows.",
            "Weapon percentages are preserved with explicit team_percent and solo_percent fields when the source labels both columns.",
            "Genshin DB validates canonical names and item types, not build suitability or recommendation quality.",
            "weapon_recommendations.format distinguishes numeric rankings from qualitative Weapon Notes; notes display order is not a numeric rank.",
            "semantic_review_status remains pending after parsing; a successful parse is not semantic approval.",
            "Prydwen Statistics and Teams sections are intentionally excluded from this Build-only extraction.",
        ],
    }


def render_summary(data: dict[str, Any]) -> str:
    lines = [
        f"CHARACTER: {data['character']}",
        f"PARSER VERSION: {data.get('parser_version', 'unknown')}",
        f"SOURCE: {data['source']['page_title']} ({data['source']['last_updated'] or 'date not found'})",
        f"URL: {data['source']['url']}",
        f"Genshin DB catalog sample: {data['catalog']['using_sample_catalog']}",
        "",
        "WEAPON OVERVIEW:",
        data['build']['weapon_overview'] or "Not extracted",
        "",
        f"WEAPON RECOMMENDATION FORMAT: {data['build'].get('weapon_recommendations', {}).get('format', 'unknown')}",
        "WEAPON RECOMMENDATION GROUPS:",
    ]
    for group in data["build"]["weapon_recommendations"]["groups"]:
        lines.append(f"- Type: {group.get('recommendation_type', 'unknown')} | Team view: {group['team_view'] or 'not identified'}")
        for row in group["rows"]:
            values = []
            if row.get("team_percent") is not None:
                values.append(f"Team {row['team_percent']:g}%")
            if row.get("solo_percent") is not None:
                values.append(f"Solo {row['solo_percent']:g}%")
            display_values = ", ".join(values) or ("notes only" if group.get("ranking_method") == "weapon_notes" else "values not parsed")
            lines.append(f"  - {row['weapon']} R{row['refinement'] or '?'}: {display_values} | GDB match={row['catalog_match']}")
            if row.get("notes"):
                lines.append(f"    Notes: {row['notes']}")
    lines.extend(["", "ARTIFACT PROFILES:"])
    for profile, info in data["build"]["artifact_profiles"].items():
        lines.append(f"\n[{profile}]")
        for item in info["items"]:
            lines.append(f"- {item['name']} [{item.get('source_classification', 'unclassified')}] | GDB={item.get('catalog_status')} | semantic={item.get('semantic_review_status', 'pending')}")
            if item.get("reason"):
                lines.append(f"  Reason: {item['reason']}")
    lines.extend([
        "", "MAIN STATS:", data["build"]["main_stats"] or "Not extracted",
        "", "STAT PRIORITY:", data["build"]["stat_priority"] or "Not extracted",
        "", "METRICS:", json.dumps(data["metrics"], ensure_ascii=False, indent=2),
        "", "REVIEW STATUS:",
        f"Parsing: {data.get('review', {}).get('parsing_status', 'unknown')}",
        f"Semantic review: {data.get('review', {}).get('semantic_review_status', 'pending')}",
        "", "Review notes:", *[f"- {note}" for note in data["review_notes"]],
    ])
    return "\n".join(lines)


def fetch_page(url: str, timeout: int = 30) -> tuple[str, int]:
    response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=timeout)
    response.raise_for_status()
    return response.text, response.status_code


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract build data from Prydwen and validate item names against Genshin DB.")
    parser.add_argument("--character", default="Raiden Shogun", help="Character name (default: Raiden Shogun)")
    parser.add_argument("--url", help="Override the Prydwen character page URL")
    parser.add_argument("--sample", action="store_true", help="Use the included offline HTML fixture")
    parser.add_argument("--save-raw-html", action="store_true", help="Save fetched HTML before parsing, including when parsing fails")
    parser.add_argument("--debug-html", action="store_true", help="Print document diagnostics when the Build section cannot be found")
    parser.add_argument("--use-sample-catalog", action="store_true", help="Use bundled small catalog instead of synced Genshin DB catalog")
    args = parser.parse_args()

    character, record = resolve_character(args.character)
    url = args.url or record.get("prydwen_url")
    if not args.sample and not url:
        print("PARSING FAILED: no verified page URL for this character. Use acquire_character.py to resolve it from Prydwen's character directory, or pass --url explicitly.", file=sys.stderr)
        return 2
    catalog, catalog_is_sample = load_catalog(use_sample=args.use_sample_catalog or args.sample)

    print("=" * 68)
    print("GENSHIN BUILD ADVISOR — PRYDWEN + GENSHIN DB PARSER")
    print("=" * 68)
    print(f"Character       : {character}")
    print(f"Prydwen URL     : {url}")
    print(f"Mode            : {'offline sample' if args.sample else 'live website'}")
    print(f"GDB catalog     : {'sample' if catalog_is_sample else 'synced local catalog' if CATALOG_PATH.exists() else 'not synced'}")

    try:
        if args.sample:
            html = SAMPLE_HTML_PATH.read_text(encoding="utf-8")
            status = "sample fixture"
        else:
            parsed = urlparse(url)
            if parsed.netloc.lower() not in {"www.prydwen.gg", "prydwen.gg"}:
                raise ValueError("Only public Prydwen character pages are accepted by this prototype.")
            html, status = fetch_page(url)
    except (OSError, requests.RequestException, ValueError) as exc:
        print(f"FETCH FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    slug = re.sub(r"[^a-z0-9]+", "_", character.casefold()).strip("_")
    if args.save_raw_html and not args.sample:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        raw = OUTPUT_DIR / f"debug_{slug}_{stamp}.html"
        raw.write_text(html, encoding="utf-8")
        print(f"Raw HTML saved : {raw.relative_to(ROOT)}")

    try:
        data = extract_build(html, character, url, catalog, catalog_is_sample)
    except ValueError as exc:
        print(f"PARSING FAILED: {exc}", file=sys.stderr)
        diagnostics = diagnose_build_markup(html, character)
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        debug_path = OUTPUT_DIR / f"debug_{slug}_{stamp}.json"
        debug_path.write_text(json.dumps(diagnostics, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Debug report saved: {debug_path.relative_to(ROOT)}", file=sys.stderr)
        if args.debug_html:
            print("Detected headings:", file=sys.stderr)
            for heading in diagnostics.get("headings", []):
                print(f"  - {heading}", file=sys.stderr)
            print("Candidate lines:", file=sys.stderr)
            for line in diagnostics.get("candidate_lines", []):
                print(f"  - {line}", file=sys.stderr)
        print("Interpretation: if body text is substantial but no Build heading appears, the response may omit the client-rendered Build tab; if Build appears in the debug report, the parser selector needs adjustment.", file=sys.stderr)
        return 3

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    slug = re.sub(r"[^a-z0-9]+", "_", character.casefold()).strip("_")
    json_path = OUTPUT_DIR / f"{slug}_{stamp}.json"
    summary_path = OUTPUT_DIR / f"{slug}_{stamp}_summary.txt"
    data["source"]["http_status"] = status
    data["extracted_at_utc"] = datetime.now(timezone.utc).isoformat()
    json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    summary_path.write_text(render_summary(data), encoding="utf-8")

    print(f"HTTP status     : {status}")
    print(f"Page title      : {data['source']['page_title']}")
    print(f"Last updated    : {data['source']['last_updated']}")
    print(f"Visible text    : {data['metrics']['visible_text_characters']:,} characters")
    print(f"Build section   : {data['metrics']['build_section_characters']:,} characters")
    print(f"Selected build  : {data['metrics']['selected_build_characters']:,} characters")
    print("LLM/API calls   : 0")
    print(f"JSON output     : {json_path.relative_to(ROOT)}")
    print(f"Text summary    : {summary_path.relative_to(ROOT)}")
    if catalog_is_sample:
        print("WARNING: sample catalog in use; sync Genshin DB for real item validation.")
    if not data["build"]["artifact_profiles"]:
        print("WARNING: no artifact profile blocks were detected.")
    print("Review rankings and source contexts before approving data.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
