# Genshin Build Advisor — Backend v4 (PostgreSQL-backed Prydwen catalog)

This package combines the v3.1 PostgreSQL catalog backend with the existing Prydwen parser prototype, updated to v0.2.6.

## What changed

- Adds `kb/catalog_provider.py`, which reads the canonical Character, Artifact, and Weapon names directly from PostgreSQL.
- `acquire_character.py` now uses the PostgreSQL catalog by default.
- The legacy local catalog can still be selected with `--catalog-source file`.
- Adds a catalog connectivity check and an offline parser preview using the saved Raiden HTML fixture.
- Persists parser output, document provenance, and validated entity mentions into the existing PostgreSQL tables.
- The original DOM-first parser and its regression tests are retained.

GenshinDB remains a reference catalog for identity validation. Prydwen remains the source for build-guide content. A successful catalog match does not establish recommendation quality; semantic review remains pending.

## 1. Setup

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:PG_APP_URL = 'postgresql://postgres:YOUR_PASSWORD@127.0.0.1:5432/genshin_build_advisor'
```

Use the actual database password. Do not commit it or share it in chat.

This package expects the v3.1 schema and imported catalog to already exist. If using a fresh database, first run the database initialization and GenshinDB import workflow from v3.1.

## 2. Check database catalog access

```powershell
python scripts/check_parser_catalog.py
```

Expected source counts for the imported snapshot:

- 126 Character names
- 63 Artifact set names
- 256 Weapon records (some display names are duplicated, so the unique Weapon-name count may be lower)

The parser consumes canonical distinct display names. Duplicate weapon records remain in PostgreSQL and are not deleted.

## 3. Offline parser smoke test (no HTTP)

This uses the existing local Raiden HTML fixture and the database-backed catalog:

```powershell
python scripts/preview_parser_with_db.py
```

Optional arguments:

```powershell
python scripts/preview_parser_with_db.py --character "Raiden Shogun" --html data/sample_raiden_prydwen.html
```

It writes a JSON preview and text summary under `data/processed/prydwen/`. It does not make network requests. To additionally save that fixture result as a `manual` parser run in PostgreSQL, pass `--persist`:

```powershell
python scripts/preview_parser_with_db.py --persist
```

To persist a parser JSON file that was produced earlier:

```powershell
python scripts/persist_parser_output.py data/processed/prydwen/raiden_shogun.json --retrieval-mode manual
```

Optionally provide its raw HTML file with `--raw-html data/raw/prydwen/raiden_shogun.html`.

## 4. Use the database catalog for normal Prydwen acquisition

First synchronize the Prydwen character directory. This is a separate HTTP request:

```powershell
python acquire_character.py --sync-prydwen-index
```

Then acquire one character as a smoke test:

```powershell
python acquire_character.py --character "Raiden Shogun"
```

The default `--catalog-source` is `database`, so the Character, Artifact, and Weapon validation names come from PostgreSQL. After parsing, `acquire_character.py` also persists the result to PostgreSQL by default. It preserves the existing Prydwen index/URL resolution, local raw HTML, cache, and parser output files.

The persistence step writes:

- `prydwen_documents`: one source-document record per Prydwen page URL.
- `parser_runs`: complete parser JSON in `parser_output` (JSONB), parser/schema versions, GenshinDB import reference, metrics, extraction quality, warnings, parsing status, and semantic-review status. Earlier runs are retained; only the newest persisted run is marked `is_current`.
- `parser_entity_mentions`: Character, Weapon, and Artifact mentions found by the parser, including source section/evidence, catalog match status, review flag, and a foreign-key reference when the catalog match is resolvable.

Composite Artifact labels such as `2PC Combinations` are stored as `composite_not_single_catalog_item` without an Artifact foreign key. Cross-category mentions are stored as `cross_category_mismatch`. If a Weapon display name has multiple GenshinDB variants, one stable Weapon row is used for the FK and all matching variant IDs are retained in the mention's `details` JSONB.

Use `--no-db-persist` to run acquisition without writing parser tables:

```powershell
python acquire_character.py --character "Raiden Shogun" --no-db-persist
```

Cached parser JSON is also checked against the current PostgreSQL parser run. An identical parser version/output reuses the current run rather than creating duplicates. Local reparse creates a new run only when the parser output changes.

The acquisition code applies its existing crawl-delay handling between requests. Avoid parallel requests or bulk scraping. Review the site's current terms and robots policy before running broader acquisition.

For backward compatibility only, a local pre-generated catalog can be selected with:

```powershell
python acquire_character.py --character "Raiden Shogun" --catalog-source file
```

## 5. Test suite

Run database-backend and provider tests:

```powershell
python -m pytest -q
```

Run the original Prydwen parser regression suite:

```powershell
python -m unittest discover -s tests_prydwen -v
```

The parser's original regression fixtures are offline snapshots. They do not scrape Prydwen.

## 6. Current integration boundary

Implemented in this version:

- PostgreSQL → parser catalog provider
- DB-backed Character/Artifact/Weapon canonical-name validation in the existing parser flow
- Transactional persistence into `prydwen_documents`, `parser_runs`, and `parser_entity_mentions`
- Idempotent reuse of an identical current parser run
- Offline parser smoke-test script with optional database persistence
- Existing Prydwen acquisition, raw HTML, and local JSON output flow

Not implemented yet:

- Document chunk generation into `document_chunks`
- Embedding generation and pgvector storage
- Retrieval API / hybrid retrieval

Parser JSON persistence and entity-mention persistence are separate from RAG chunking. The next backend step is to build reviewed/grounded document chunks from the persisted parser output; embeddings and retrieval should follow after the chunk schema and content strategy are confirmed.
