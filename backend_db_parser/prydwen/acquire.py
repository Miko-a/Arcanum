from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from kb.catalog_provider import CatalogProviderError, load_catalog_from_database
from kb.parser_persistence import ParserPersistenceError, persist_parser_output
# Path constants and helpers are bound as module globals on purpose: the tests
# patch e.g. `acquire.ROOT`, `acquire.RAW_DIR` and `acquire.load_json`.
from kb.paths import (
    CATALOG_PATH,
    CHARACTERS_PATH,
    DATA_DIR,
    PROCESSED_DIR,
    PRYDWEN_INDEX_PATH,
    RATE_LIMIT_PATH,
    RAW_DIR,
    REGISTRY_PATH,
    ROOT,
    SAMPLE_CATALOG_PATH,
    TIER_LIST_PROCESSED_PATH,
    TIER_LIST_RAW_PATH,
)
from kb.utils import atomic_write_json, load_json, norm, norm_key
from prydwen.parser import PARSER_VERSION, extract_build, render_summary
from prydwen.tier_list import TIER_LIST_PARSER_VERSION, TIER_LIST_URL, TierListError, parse_tier_list

INDEX_URL = "https://www.prydwen.gg/genshin-impact/characters"
BASE_URL = "https://www.prydwen.gg"
USER_AGENT = "Mozilla/5.0 (compatible; GenshinBuildAdvisorEducationalPrototype/0.2; +https://www.prydwen.gg/)"
CRAWL_DELAY_SECONDS = 10
ACQUISITION_VERSION = "0.2.6"


class AcquisitionError(RuntimeError):
    pass


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return utc_now().isoformat()


def file_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (value or "").casefold()).strip("_")


def load_catalog(
    use_sample: bool = False,
    *,
    source: str = "database",
) -> tuple[dict[str, Any], bool]:
    """Load the parser catalog from PostgreSQL by default, or a local JSON file.

    `file` mode is retained for offline parser development and backward compatibility.
    The sample catalog is only available when explicitly requested by a caller.
    """
    if use_sample:
        path = SAMPLE_CATALOG_PATH
        catalog = load_json(path, {})
        if not isinstance(catalog, dict) or not catalog.get("characters"):
            raise AcquisitionError(f"Format sample catalog tidak valid: {path}")
        catalog.setdefault("artifact_sets", [])
        catalog.setdefault("weapons", [])
        return catalog, True

    if source == "database":
        try:
            return load_catalog_from_database(), False
        except CatalogProviderError as exc:
            raise AcquisitionError(str(exc)) from exc

    if source != "file":
        raise AcquisitionError(f"Sumber katalog tidak dikenal: {source!r}")
    if not CATALOG_PATH.exists():
        raise AcquisitionError(
            "Katalog JSON lokal belum tersedia. Jalankan `python -m scripts.sync_genshin_db_catalog` "
            "atau gunakan --catalog-source database."
        )
    catalog = load_json(CATALOG_PATH, {})
    if not isinstance(catalog, dict) or not catalog.get("characters"):
        raise AcquisitionError(f"Format katalog tidak valid atau daftar karakter kosong: {CATALOG_PATH}")
    catalog.setdefault("artifact_sets", [])
    catalog.setdefault("weapons", [])
    return catalog, False


def resolve_canonical_character(user_input: str, catalog: dict[str, Any]) -> str:
    query = norm_key(user_input)
    if not query:
        raise AcquisitionError("Nama karakter tidak boleh kosong.")

    canonical_names = catalog.get("characters", [])
    for canonical in canonical_names:
        if norm_key(canonical) == query:
            return canonical

    alias_records = load_json(CHARACTERS_PATH, {}) or {}
    for canonical, record in alias_records.items():
        candidates = [canonical, *(record.get("aliases", []) if isinstance(record, dict) else [])]
        if any(norm_key(candidate) == query for candidate in candidates):
            if any(norm_key(name) == norm_key(canonical) for name in canonical_names):
                return canonical
            raise AcquisitionError(
                f"'{canonical}' dikenal sebagai alias, tetapi tidak ditemukan dalam katalog Genshin DB saat ini. Sinkronkan ulang katalog."
            )

    raise AcquisitionError(
        f"Karakter '{user_input}' tidak ditemukan dalam katalog Genshin DB. "
        "Periksa ejaan atau sinkronkan ulang katalog."
    )


def parse_prydwen_character_index(html: str, page_url: str = INDEX_URL) -> list[dict[str, str]]:
    """Extract authoritative character-page URLs from Prydwen's character directory."""
    soup = BeautifulSoup(html, "lxml")
    records: list[dict[str, str]] = []
    seen_urls: set[str] = set()

    for anchor in soup.find_all("a", href=True):
        href = norm(anchor.get("href", ""))
        absolute_url = urljoin(page_url, href)
        parsed = urlparse(absolute_url)
        match = re.fullmatch(r"/genshin-impact/characters/([^/]+)/?", parsed.path)
        if parsed.netloc.lower() not in {"www.prydwen.gg", "prydwen.gg"} or not match:
            continue
        slug = match.group(1)
        clean_url = f"https://www.prydwen.gg/genshin-impact/characters/{slug}"
        if clean_url in seen_urls:
            continue

        name = norm(anchor.get_text(" ", strip=True))
        if not name:
            name = norm(anchor.get("aria-label", "") or anchor.get("title", ""))
        if not name:
            image = anchor.find("img", alt=True)
            if image:
                name = norm(re.sub(r"^Image\s*:\s*", "", image.get("alt", ""), flags=re.I))
        if not name:
            # The slug comes from an actual Prydwen directory link, not from
            # guessing a URL based on the user's input.
            name = slug.replace("-", " ").title()

        records.append({"name": name, "slug": slug, "url": clean_url})
        seen_urls.add(clean_url)

    if not records:
        raise AcquisitionError(
            "Tidak menemukan tautan halaman karakter di direktori Prydwen. "
            "Struktur halaman mungkin berubah; index lama tidak ditimpa."
        )
    return sorted(records, key=lambda item: item["name"].casefold())


def sync_prydwen_index(html: str, page_url: str = INDEX_URL) -> dict[str, Any]:
    records = parse_prydwen_character_index(html, page_url)
    payload = {
        "index_version": "1.0",
        "source": "Prydwen Genshin Impact Characters directory",
        "source_url": page_url,
        "synced_at_utc": iso_now(),
        "character_count": len(records),
        "characters": records,
    }
    atomic_write_json(PRYDWEN_INDEX_PATH, payload)
    return payload


def resolve_prydwen_page(canonical_name: str, index_data: dict[str, Any]) -> dict[str, str] | None:
    records = index_data.get("characters", [])
    target = norm_key(canonical_name)
    for record in records:
        if norm_key(record.get("name", "")) == target:
            return record
    # Some directory cards expose only an image alt/slug. A slug is still a
    # source-provided identifier because it was read from an actual Prydwen link.
    for record in records:
        if norm_key(record.get("slug", "")) == target:
            return record
    return None


def load_registry() -> dict[str, Any]:
    data = load_json(REGISTRY_PATH, {"registry_version": "1.0", "entries": {}})
    if not isinstance(data, dict):
        data = {"registry_version": "1.0", "entries": {}}
    data.setdefault("registry_version", "1.0")
    data.setdefault("entries", {})
    return data


def save_registry(registry: dict[str, Any]) -> None:
    atomic_write_json(REGISTRY_PATH, registry)


def registry_key(canonical_name: str) -> str:
    return norm_key(canonical_name)


def check_prydwen_url(url: str) -> None:
    """Allow only the character directory, character pages and the tier list."""
    parsed = urlparse(url)
    if parsed.netloc.lower() not in {"www.prydwen.gg", "prydwen.gg"}:
        raise AcquisitionError("Hanya URL publik Prydwen yang diizinkan.")
    allowed = (
        parsed.path == "/genshin-impact/characters"
        or parsed.path.startswith("/genshin-impact/characters/")
        or parsed.path == urlparse(TIER_LIST_URL).path
    )
    if not allowed:
        raise AcquisitionError("URL berada di luar direktori karakter, halaman karakter, atau tier list Genshin Impact Prydwen.")


def request_prydwen(url: str, timeout: int = 30) -> tuple[str, int]:
    check_prydwen_url(url)

    # Persist the last request timestamp so repeated executions respect the
    # Crawl-delay previously observed in Prydwen's robots.txt.
    previous = load_json(RATE_LIMIT_PATH, {}) or {}
    previous_time = previous.get("last_request_utc")
    if previous_time:
        try:
            previous_dt = datetime.fromisoformat(previous_time)
            wait_seconds = CRAWL_DELAY_SECONDS - (utc_now() - previous_dt).total_seconds()
            if wait_seconds > 0:
                wait_seconds = min(wait_seconds, CRAWL_DELAY_SECONDS)
                print(f"Respecting Prydwen crawl delay: waiting {wait_seconds:.1f}s...")
                time.sleep(wait_seconds)
        except (TypeError, ValueError):
            pass

    # Record the attempt before making the request, including failed attempts.
    atomic_write_json(RATE_LIMIT_PATH, {"last_request_utc": iso_now(), "crawl_delay_seconds": CRAWL_DELAY_SECONDS})
    response = requests.get(
        url,
        headers={"User-Agent": USER_AGENT},
        timeout=timeout,
    )
    response.raise_for_status()
    return response.text, response.status_code


def acquire_character(
    user_input: str,
    catalog: dict[str, Any],
    *,
    refresh: bool = False,
    html_override: str | None = None,
    http_status_override: int | str | None = None,
    index_override: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any], str]:
    canonical = resolve_canonical_character(user_input, catalog)
    key = registry_key(canonical)
    file_name = file_key(canonical)
    registry = load_registry()
    existing = registry["entries"].get(key, {})

    same_catalog = existing.get("catalog_synced_at_utc") == catalog.get("synced_at_utc")
    same_parser = existing.get("parser_version") == PARSER_VERSION
    if not refresh and html_override is None and existing.get("status") == "completed" and same_catalog and same_parser:
        cached_path = ROOT / existing.get("processed_file", "")
        if cached_path.is_file():
            cached = load_json(cached_path)
            if cached.get("character") == canonical:
                return canonical, cached, "cache"

    index_data = index_override or load_json(PRYDWEN_INDEX_PATH)
    if not index_data:
        raise AcquisitionError(
            "Index karakter Prydwen belum tersedia. Jalankan `python -m prydwen.acquire --sync-prydwen-index` "
            "terlebih dahulu. Perintah sinkronisasi index hanya melakukan satu request."
        )

    page_record = resolve_prydwen_page(canonical, index_data)
    if not page_record:
        # Keep the failure visible for diagnostics, but do not mark it completed.
        registry["entries"][key] = {
            "character_name": canonical,
            "source": "Prydwen",
            "status": "source_unavailable",
            "checked_at_utc": iso_now(),
            "reason": "No exact character-page link found in the latest saved Prydwen directory index.",
            "index_synced_at_utc": index_data.get("synced_at_utc"),
        }
        save_registry(registry)
        raise AcquisitionError(
            f"Karakter '{canonical}' ada di katalog Genshin DB, tetapi halaman build tidak ditemukan di index Prydwen. "
            "Tidak ada URL yang ditebak dan tidak ada rekomendasi yang dibuat. Coba perbarui index Prydwen."
        )

    page_url = page_record["url"]
    if html_override is None:
        html, http_status = request_prydwen(page_url)
    else:
        html = html_override
        http_status = http_status_override if http_status_override is not None else "fixture"

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    raw_path = RAW_DIR / f"{file_name}.html"
    raw_path.write_text(html, encoding="utf-8")
    content_hash = hashlib.sha256(html.encode("utf-8")).hexdigest()

    try:
        data = extract_build(html, canonical, page_url, catalog, False)
    except Exception as exc:
        debug_path = RAW_DIR / f"{file_name}_parse_error.json"
        atomic_write_json(debug_path, {
            "character": canonical,
            "url": page_url,
            "error_type": type(exc).__name__,
            "error": str(exc),
            "raw_html_file": str(raw_path.relative_to(ROOT)),
            "attempted_at_utc": iso_now(),
        })
        registry["entries"][key] = {
            "character_name": canonical,
            "source": "Prydwen",
            "status": "parse_failed",
            "page_url": page_url,
            "last_attempted_utc": iso_now(),
            "raw_html_file": str(raw_path.relative_to(ROOT)),
            "debug_file": str(debug_path.relative_to(ROOT)),
            "error": str(exc),
        }
        save_registry(registry)
        raise AcquisitionError(
            f"Halaman Prydwen berhasil diambil, tetapi parser gagal: {type(exc).__name__}: {exc}. "
            f"HTML mentah tersimpan di {raw_path.relative_to(ROOT)} untuk pemeriksaan."
        ) from exc

    fetched_at = iso_now()
    data["source"]["http_status"] = http_status
    data["source"]["directory_name"] = page_record.get("name")
    data["source"]["directory_synced_at_utc"] = index_data.get("synced_at_utc")
    data["source"]["content_sha256"] = content_hash
    data["extracted_at_utc"] = fetched_at
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    processed_path = PROCESSED_DIR / f"{file_name}.json"
    summary_path = PROCESSED_DIR / f"{file_name}_summary.txt"
    data["acquisition"] = {
        "acquisition_version": ACQUISITION_VERSION,
        "retrieval_mode": "live_fetch",
        "raw_html_file": str(raw_path.relative_to(ROOT)),
        "processed_file": str(processed_path.relative_to(ROOT)),
        "summary_file": str(summary_path.relative_to(ROOT)),
        "parser_version": PARSER_VERSION,
        "catalog_synced_at_utc": catalog.get("synced_at_utc"),
    }
    atomic_write_json(processed_path, data)
    summary_path.write_text(render_summary(data), encoding="utf-8")

    registry["entries"][key] = {
        "character_name": canonical,
        "source": "Prydwen",
        "status": "completed",
        "page_url": page_url,
        "last_fetched_utc": fetched_at,
        "guide_last_updated": data["source"].get("last_updated"),
        "http_status": http_status,
        "content_sha256": content_hash,
        "parser_version": PARSER_VERSION,
        "catalog_synced_at_utc": catalog.get("synced_at_utc"),
        "processed_file": str(processed_path.relative_to(ROOT)),
        "summary_file": str(summary_path.relative_to(ROOT)),
        "raw_html_file": str(raw_path.relative_to(ROOT)),
    }
    save_registry(registry)
    return canonical, data, "live_fetch"



def reparse_character(user_input: str, catalog: dict[str, Any]) -> tuple[str, dict[str, Any], str]:
    """Re-run the current parser against previously stored raw HTML without HTTP."""
    canonical = resolve_canonical_character(user_input, catalog)
    key = registry_key(canonical)
    file_name = file_key(canonical)
    registry = load_registry()
    entry = registry.get("entries", {}).get(key)
    if not isinstance(entry, dict):
        raise AcquisitionError(
            f"Belum ada registry untuk '{canonical}'. Jalankan akuisisi normal terlebih dahulu."
        )

    raw_rel = entry.get("raw_html_file")
    raw_path = (ROOT / raw_rel) if raw_rel else (RAW_DIR / f"{file_name}.html")
    if not raw_path.is_file():
        raise AcquisitionError(
            f"HTML mentah untuk '{canonical}' tidak ditemukan: {raw_path}. "
            "Reparse membutuhkan raw HTML yang tersimpan dan tidak akan mengunduh ulang halaman."
        )

    page_url = entry.get("page_url")
    if not page_url:
        raise AcquisitionError(f"Registry '{canonical}' tidak memiliki page_url; tidak dapat memverifikasi sumber data.")
    html = raw_path.read_text(encoding="utf-8")
    content_hash = hashlib.sha256(html.encode("utf-8")).hexdigest()

    try:
        data = extract_build(html, canonical, page_url, catalog, False)
    except Exception as exc:
        debug_path = RAW_DIR / f"{file_name}_parse_error.json"
        atomic_write_json(debug_path, {
            "character": canonical,
            "url": page_url,
            "error_type": type(exc).__name__,
            "error": str(exc),
            "raw_html_file": str(raw_path.relative_to(ROOT)),
            "attempted_at_utc": iso_now(),
            "reparse": True,
        })
        raise AcquisitionError(
            f"Reparse lokal gagal: {type(exc).__name__}: {exc}. Raw HTML tetap dipertahankan di {raw_path.relative_to(ROOT)}."
        ) from exc

    fetched_at = entry.get("last_fetched_utc")
    processed_path = PROCESSED_DIR / f"{file_name}.json"
    summary_path = PROCESSED_DIR / f"{file_name}_summary.txt"
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    data["source"]["http_status"] = entry.get("http_status", 200)
    data["source"]["directory_name"] = entry.get("directory_name") or entry.get("character_name")
    data["source"]["content_sha256"] = content_hash
    data["extracted_at_utc"] = iso_now()
    data["acquisition"] = {
        "acquisition_version": ACQUISITION_VERSION,
        "retrieval_mode": "local_reparse",
        "raw_html_file": str(raw_path.relative_to(ROOT)),
        "processed_file": str(processed_path.relative_to(ROOT)),
        "summary_file": str(summary_path.relative_to(ROOT)),
        "parser_version": PARSER_VERSION,
        "catalog_synced_at_utc": catalog.get("synced_at_utc"),
        "original_last_fetched_utc": fetched_at,
    }
    atomic_write_json(processed_path, data)
    summary_path.write_text(render_summary(data), encoding="utf-8")

    entry.update({
        "status": "completed",
        "last_reparsed_utc": iso_now(),
        "content_sha256": content_hash,
        "parser_version": PARSER_VERSION,
        "catalog_synced_at_utc": catalog.get("synced_at_utc"),
        "guide_last_updated": data["source"].get("last_updated"),
        "processed_file": str(processed_path.relative_to(ROOT)),
        "summary_file": str(summary_path.relative_to(ROOT)),
        "raw_html_file": str(raw_path.relative_to(ROOT)),
    })
    registry["entries"][key] = entry
    save_registry(registry)
    return canonical, data, "local_reparse"

def sync_tier_list(*, reparse: bool = False) -> dict[str, Any]:
    """Fetch (or, with ``reparse``, reread) the tier list and save the parsed roles as JSON.

    The raw HTML is written only after it parses, so a changed page layout
    never replaces the last good copy.
    """
    if reparse:
        if not TIER_LIST_RAW_PATH.is_file():
            raise AcquisitionError(
                f"HTML tier list belum tersimpan di {TIER_LIST_RAW_PATH.relative_to(ROOT)}. "
                "Jalankan --sync-tier-list tanpa --reparse terlebih dahulu."
            )
        html, http_status, mode = TIER_LIST_RAW_PATH.read_text(encoding="utf-8"), None, "local_reparse"
    else:
        html, http_status = request_prydwen(TIER_LIST_URL)
        mode = "live_fetch"

    try:
        entries = parse_tier_list(html)
    except TierListError as exc:
        raise AcquisitionError(str(exc)) from exc

    if not reparse:
        RAW_DIR.mkdir(parents=True, exist_ok=True)
        TIER_LIST_RAW_PATH.write_text(html, encoding="utf-8")
    payload = {
        "source": "Prydwen Genshin Impact Tier List",
        "source_url": TIER_LIST_URL,
        "parser_version": TIER_LIST_PARSER_VERSION,
        "retrieval_mode": mode,
        "http_status": http_status,
        "content_sha256": hashlib.sha256(html.encode("utf-8")).hexdigest(),
        "parsed_at_utc": iso_now(),
        "character_count": len({entry["name"] for entry in entries}),
        "entries": entries,
    }
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    atomic_write_json(TIER_LIST_PROCESSED_PATH, payload)
    return payload


def print_result(character: str, data: dict[str, Any], mode: str) -> None:
    source = data.get("source", {})
    metrics = data.get("metrics", {})
    print("=" * 68)
    print("GENSHIN BUILD ADVISOR — DYNAMIC PRYDWEN ACQUISITION")
    print("=" * 68)
    print(f"Character       : {character}")
    print(f"Retrieval mode  : {mode}")
    print(f"Prydwen URL     : {source.get('url')}")
    print(f"Guide updated   : {source.get('last_updated') or 'not found'}")
    print(f"Visible text    : {metrics.get('visible_text_characters', 0):,} characters")
    print(f"Build section   : {metrics.get('build_section_characters', 0):,} characters")
    print(f"LLM/API calls   : 0")
    print(f"Weapon groups   : {len(data.get('build', {}).get('weapon_rankings', {}).get('groups', []))}")
    print(f"Artifact profiles: {len(data.get('build', {}).get('artifact_profiles', {}))}")
    if mode == "cache":
        print("Status          : loaded from local cache")
    elif mode == "local_reparse":
        print("Status          : reparsed from stored raw HTML (no HTTP request)")
    else:
        print("Status          : acquired and saved locally")
    print("Review notes    : extracted recommendations must still pass semantic review before KB approval.")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Check the acquisition registry, load cached Prydwen data, or acquire a new character page."
    )
    parser.add_argument("--character", help="Canonical Genshin character name or a registered alias")
    parser.add_argument("--refresh", action="store_true", help="Bypass local cache and fetch the Prydwen page again")
    parser.add_argument("--reparse", action="store_true", help="Re-run the parser against stored raw HTML without an HTTP request")
    parser.add_argument("--sync-prydwen-index", action="store_true", help="Fetch only the Prydwen character directory and save its verified page links")
    parser.add_argument(
        "--sync-tier-list",
        action="store_true",
        help="Fetch the Prydwen tier list (one request) and store character roles; with --reparse, reread the saved HTML",
    )
    parser.add_argument(
        "--catalog-source",
        choices=("database", "file"),
        default=os.getenv("PRYDWEN_CATALOG_SOURCE", "database"),
        help="Reference catalog source. Default: PostgreSQL database; use 'file' for legacy local JSON.",
    )
    parser.add_argument(
        "--no-db-persist",
        action="store_true",
        help="Do not persist the parser result to PostgreSQL (the default is to persist when catalog-source=database).",
    )
    args = parser.parse_args()

    try:
        if args.sync_prydwen_index:
            html, status = request_prydwen(INDEX_URL)
            result = sync_prydwen_index(html)
            print(f"Prydwen index synchronized: {result['character_count']} character pages")
            print(f"HTTP status : {status}")
            print(f"Saved       : {PRYDWEN_INDEX_PATH.relative_to(ROOT)}")
            print("No character page was fetched in this command; run acquisition as a separate command.")
            return 0

        if args.sync_tier_list:
            if args.character or args.refresh:
                parser.error("--sync-tier-list tidak dipakai bersama --character atau --refresh.")
            result = sync_tier_list(reparse=args.reparse)
            entries = result["entries"]
            print(f"Tier list parsed : {result['character_count']} characters, {len(entries)} role entries")
            print(f"Retrieval mode   : {result['retrieval_mode']}")
            if result["http_status"] is not None:
                print(f"HTTP status      : {result['http_status']}")
            print(f"JSON saved       : {TIER_LIST_PROCESSED_PATH.relative_to(ROOT)}")
            if args.no_db_persist:
                print("PostgreSQL persistence: skipped")
                return 0
            import psycopg

            from kb.character_roles import persist_character_roles
            from kb.db import DatabaseConfigurationError

            try:
                saved = persist_character_roles(entries, result["source_url"])
            except (psycopg.Error, DatabaseConfigurationError) as exc:
                print(f"TIER LIST PERSISTENCE FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
                print("If character_roles is missing, run `python -m scripts.init_database` (non-destructive).", file=sys.stderr)
                return 2
            print(f"PostgreSQL persistence: {saved['rows_saved']} rows for {saved['characters_saved']} characters")
            if saved["unmatched"]:
                print(f"Not in catalog (skipped): {', '.join(saved['unmatched'])}")
            return 0

        if not args.character:
            parser.error("--character wajib diisi, kecuali ketika memakai --sync-prydwen-index atau --sync-tier-list.")

        if args.refresh and args.reparse:
            parser.error("--refresh dan --reparse tidak bisa digunakan bersamaan.")
        catalog, _ = load_catalog(use_sample=False, source=args.catalog_source)
        if args.reparse:
            canonical, data, mode = reparse_character(args.character, catalog)
        else:
            canonical, data, mode = acquire_character(args.character, catalog, refresh=args.refresh)
        print_result(canonical, data, mode)
        if mode in {"live_fetch", "local_reparse"}:
            print(f"JSON saved      : {data['acquisition']['processed_file']}")
            print(f"Summary saved   : {data['acquisition']['summary_file']}")

        if args.catalog_source == "database":
            # Older cached parser JSON may predate explicit catalog-import
            # provenance. The cache is only reused when its catalog timestamp
            # matches the currently loaded catalog, so this ID is the correct
            # import reference for that cached output.
            catalog_metadata = data.setdefault("catalog", {})
            for target_key, source_key in (
                ("catalog_import_id", "catalog_import_id"),
                ("dataset_version", "catalog_dataset_version"),
                ("payload_sha256", "payload_sha256"),
            ):
                if catalog_metadata.get(target_key) is None and catalog.get(source_key) is not None:
                    catalog_metadata[target_key] = catalog.get(source_key)

        if args.catalog_source == "database" and not args.no_db_persist:
            acquisition = data.get("acquisition") or {}
            persistence = persist_parser_output(
                data,
                retrieval_mode=mode,
                raw_html_path=acquisition.get("raw_html_file"),
                raw_html_sha256=(data.get("source") or {}).get("content_sha256"),
            )
            print("PostgreSQL persistence: completed")
            print(f"Document ID      : {persistence['document_id']}")
            print(f"Parser Run ID    : {persistence['parser_run_id']}")
            print(f"Entity mentions  : {persistence['entity_mentions_saved']}")
            if persistence["already_current"]:
                print("Existing current parser run reused (idempotent cache operation).")
        else:
            print("PostgreSQL persistence: skipped")
        return 0
    except (AcquisitionError, ParserPersistenceError, requests.RequestException, OSError, ValueError, CatalogProviderError) as exc:
        print(f"ACQUISITION FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
