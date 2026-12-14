# Genshin Build Advisor — Backend v4 (PostgreSQL-backed Prydwen catalog)

This package combines the v3.1 PostgreSQL catalog backend with the existing Prydwen parser prototype, updated to v0.2.6.

## What changed

- Adds `kb/catalog_provider.py`, which reads the canonical Character, Artifact, and Weapon names directly from PostgreSQL.
- `prydwen/acquire.py` now uses the PostgreSQL catalog by default.
- The legacy local catalog can still be selected with `--catalog-source file`.
- Adds a catalog connectivity check and an offline parser preview using the saved Raiden HTML fixture.
- Persists parser output, document provenance, and validated entity mentions into the existing PostgreSQL tables.
- The original DOM-first parser and its regression tests are retained.

GenshinDB remains a reference catalog for identity validation. Prydwen remains the source for build-guide content. A successful catalog match does not establish recommendation quality; semantic review remains pending.

## Project layout

```
backend_db_parser/
  kb/            Database access layer + shared helpers
    paths.py       All filesystem paths (data/, database/, output/, fixtures)
    utils.py       norm, norm_key, load_json, atomic_write_json
    db.py, catalog_provider.py, parser_persistence.py, character_roles.py
    chunking.py, embedding.py   RAG chunks and Ollama embeddings
    query_parser.py, retrieval.py   question -> structured query -> rule-guided retrieval
    generation.py, groq.py          prompt from the retrieved chunks -> Groq answer -> grounding check
    evaluation.py                   retrieval and answer metrics for evaluation/questions.json
  api/           HTTP API for the frontend (FastAPI): app.py, store.py, chat.py, security.py
  prydwen/       Prydwen parser (parser.py), tier list parser (tier_list.py) and acquisition CLI (acquire.py)
  scripts/       Database setup, GenshinDB import/sync, parser preview/persist tools
  database/      SQL schema and migrations
  data/          GenshinDB snapshot, sample catalog and sample Prydwen HTML
  tests/         All tests (tests/prydwen/ holds the parser regression suite)
  tests_app/     serve_auth_e2e.py: API server for the frontend's Playwright tests
  docker-compose.yaml   PostgreSQL 18 + pgvector database container
```

Run every command from inside `backend_db_parser/` using `python -m <package>.<module>`, so that `kb`, `prydwen` and `scripts` are importable without path hacks.

## 1. Setup

The database runs in Docker (PostgreSQL 18 with the pgvector extension), so every team member gets the same version without installing PostgreSQL or compiling pgvector.

Requirements: Python 3, and [Docker Desktop](https://www.docker.com/products/docker-desktop/) running.

### 1.1 Python environment

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

### 1.2 Configure `.env`

```powershell
Copy-Item .env.example .env
```

Open `.env` and choose your own password:

```
DB_HOST=127.0.0.1
DB_PORT=5433
DB_NAME=genshin_build_advisor
DB_USER=postgres
DB_PASSWORD=your_password
```

The same file is read by Docker Compose (to create the database) and by every Python script (via `python-dotenv` in `kb/db.py`), so there is nothing to set in the terminal.

- Port `5433` avoids a clash with a locally installed PostgreSQL on `5432`.
- Write the password as-is: special characters such as `@ # / :` need no escaping.
- The user and password are applied **only when the container is created for the first time**. Changing `DB_PASSWORD` later does not change the database password (see "Reset" below).
- `.env` is git-ignored. Do not commit it or share the password in chat.

### 1.3 Start the database

```powershell
docker compose up -d
docker compose ps
```

Wait until `STATUS` shows `healthy`. The first run downloads the `pgvector/pgvector:pg18` image.

### 1.4 Create tables, enable pgvector and load the catalog

```powershell
python -m scripts.init_database --with-pgvector
python -m scripts.load_json
python -m scripts.migrate_database
```

`init_database` reports that the database already exists (Docker created it empty); that is expected. It then applies `database/schema.sql` and `database/pgvector.sql` (the `vector` extension, the `chunk_embeddings` table and its HNSW index). It never drops anything, so rerun it after pulling schema changes — for example, a database created before the HNSW index was added needs `python -m scripts.init_database --with-pgvector` once more.

Check that pgvector is enabled:

```powershell
docker compose exec db psql -U postgres -d genshin_build_advisor -c "\dx vector"
```

### Docker commands

| Purpose | Command |
|---|---|
| Start | `docker compose up -d` |
| Stop (data kept) | `docker compose stop` |
| Remove the container (data kept in the `pgdata` volume) | `docker compose down` |
| **Reset: delete the container and ALL data** | `docker compose down -v` |
| Logs | `docker compose logs db` |
| psql shell | `docker compose exec db psql -U postgres -d genshin_build_advisor` |

Data lives in the Docker volume `pgdata`, not in the project folder, and is not shared through git. Each team member runs steps 1.3–1.4 once. Prydwen parser results must be acquired again (section 4) or shared as a database dump.

## 2. Check database catalog access

```powershell
python -m scripts.check_parser_catalog
```

Expected source counts for the imported snapshot:

- 126 Character names
- 63 Artifact set names
- 256 Weapon records (some display names are duplicated, so the unique Weapon-name count may be lower)

The parser consumes canonical distinct display names. Duplicate weapon records remain in PostgreSQL and are not deleted.

## 3. Offline parser smoke test (no HTTP)

This uses the existing local Raiden HTML fixture and the database-backed catalog:

```powershell
python -m scripts.preview_parser_with_db
```

Optional arguments:

```powershell
python -m scripts.preview_parser_with_db --character "Raiden Shogun" --html data/sample_raiden_prydwen.html
```

It writes a JSON preview and text summary under `data/processed/prydwen/`. It does not make network requests. To additionally save that fixture result as a `manual` parser run in PostgreSQL, pass `--persist`:

```powershell
python -m scripts.preview_parser_with_db --persist
```

To persist a parser JSON file that was produced earlier:

```powershell
python -m scripts.persist_parser_output data/processed/prydwen/raiden_shogun.json --retrieval-mode manual
```

Optionally provide its raw HTML file with `--raw-html data/raw/prydwen/raiden_shogun.html`.

## 4. Use the database catalog for normal Prydwen acquisition

First synchronize the Prydwen character directory. This is a separate HTTP request:

```powershell
python -m prydwen.acquire --sync-prydwen-index
```

Then acquire one character as a smoke test:

```powershell
python -m prydwen.acquire --character "Raiden Shogun"
```

The default `--catalog-source` is `database`, so the Character, Artifact, and Weapon validation names come from PostgreSQL. After parsing, `prydwen.acquire` also persists the result to PostgreSQL by default. It preserves the existing Prydwen index/URL resolution, local raw HTML, cache, and parser output files.

The persistence step writes:

- `prydwen_documents`: one source-document record per Prydwen page URL.
- `parser_runs`: complete parser JSON in `parser_output` (JSONB), parser/schema versions, GenshinDB import reference, metrics, extraction quality, warnings, parsing status, and semantic-review status. Earlier runs are retained; only the newest persisted run is marked `is_current`.
- `parser_entity_mentions`: Character, Weapon, and Artifact mentions found by the parser, including source section/evidence, catalog match status, review flag, and a foreign-key reference when the catalog match is resolvable.

Composite Artifact labels such as `2PC Combinations` are stored as `composite_not_single_catalog_item` without an Artifact foreign key. Cross-category mentions are stored as `cross_category_mismatch`. If a Weapon display name has multiple GenshinDB variants, one stable Weapon row is used for the FK and all matching variant IDs are retained in the mention's `details` JSONB.

Use `--no-db-persist` to run acquisition without writing parser tables:

```powershell
python -m prydwen.acquire --character "Raiden Shogun" --no-db-persist
```

Cached parser JSON is also checked against the current PostgreSQL parser run. An identical parser version/output reuses the current run rather than creating duplicates. Local reparse creates a new run only when the parser output changes.

The acquisition code applies its existing crawl-delay handling between requests. Avoid parallel requests or bulk scraping. Review the site's current terms and robots policy before running broader acquisition.

### 4.1 Character roles from the tier list

Retrieval rule V5 checks a requested role against [Prydwen's tier list](https://www.prydwen.gg/genshin-impact/tier-list), which puts every character in one or more of three roles: On-Field DPS, Damage Support, Pure Support / Sustain. One request reads all characters:

```powershell
python -m prydwen.acquire --sync-tier-list             # fetch, parse, replace character_roles
python -m prydwen.acquire --sync-tier-list --reparse   # reparse data/raw/prydwen/tier_list.html, no HTTP
```

The parsed roles are also written to `data/processed/prydwen/tier_list.json`. Rows go to `character_roles` (character, role, tier such as `T1.5`, tags such as `reaction` or `high app`). Names not in the GenshinDB catalog (the elemental `Traveler` variants) are skipped and listed. A page whose layout no longer parses leaves the saved HTML and the table unchanged. The page shown is the "Overall" tier list.

For backward compatibility only, a local pre-generated catalog can be selected with:

```powershell
python -m prydwen.acquire --character "Raiden Shogun" --catalog-source file
```

## 5. RAG: chunks and embeddings

The RAG layer turns the current parser runs into retrieval chunks (`document_chunks`) and stores one vector per chunk (`chunk_embeddings`, pgvector).

### 5.1 Load the 10 fixture characters

Without scraping Prydwen, every team member can load the same 10 characters from the offline fixtures in `tests/fixtures/prydwen/`:

```powershell
python -m scripts.load_fixtures
```

This parses each fixture against the PostgreSQL catalog and persists it as a `manual` parser run. The output is deterministic, so rerunning reports `unchanged` instead of creating new runs. The fixtures contain only the Build section of each page (no teams or synergy text).

### 5.2 Build chunks

```powershell
python -m scripts.build_chunks                          # all current parser runs
python -m scripts.build_chunks --character "Raiden Shogun" --dry-run   # print, write nothing
```

| `chunk_type` | One chunk per | Filter columns / metadata |
|---|---|---|
| `weapon_overview` | character | `metadata.items` |
| `weapon_ranking` | weapon table (team view) | `build_context_type='team_view'`, `build_context_value` (e.g. `Vape`); `metadata.items` with rank, refinement, `rarity`, `is_budget_friendly` |
| `artifact_recommendation` | artifact set per build profile | `build_profile` (e.g. `reaction_dps`); `metadata.classification`, `metadata.condition_tags` (e.g. `sole_electro`, `lunar`) |
| `main_stats` | character | `metadata.slots` |
| `stat_priority` | character, when the parser found one | `metadata.expression` |

Each chunk starts with a header such as `Character: Raiden Shogun | Section: Artifact set | Role: Reaction DPS`. The 10 fixtures give 67 chunks. Rerunning leaves unchanged chunks (and their embeddings) in place, and removes chunks of parser runs that are no longer current (`--keep-stale` keeps them).

### 5.3 Embed chunks (Ollama + qwen3-embedding)

Embeddings are computed locally with [Ollama](https://ollama.com/download) and the multilingual `qwen3-embedding:0.6b` model (1024 dimensions, ~640 MB; uses an NVIDIA GPU when available, otherwise the CPU). Install Ollama, then:

```powershell
ollama pull qwen3-embedding:0.6b
python -m scripts.embed_chunks           # only chunks without an embedding for this model
python -m scripts.embed_chunks --force   # re-embed everything
```

`OLLAMA_URL` and `EMBEDDING_MODEL` can be set in `.env` (see `.env.example`); the defaults are `http://localhost:11434` and `qwen3-embedding:0.6b`. Queries must be embedded with `OllamaEmbedder.embed_query` (it adds the Qwen3 query instruction) and documents with `embed_documents`. The HNSW index in `database/pgvector.sql` covers this model only; a query uses it when it repeats `embedding::vector(1024)` and filters on `embedding_model`.

### 5.4 Retrieval with rules

`kb/retrieval.py` retrieves the chunks for one question; `kb/query_parser.py` first turns the question into a structured `RetrievalQuery` (character, role, team, topic, conditions, mentioned items, intent). Try it with:

```powershell
python -m scripts.retrieve "nahida pakai artifact apa kalau teman sudah pakai deepwood"
python -m scripts.retrieve "raiden reaction dps lunar senjata apa" --compare   # with vs without rules
python -m scripts.retrieve "..." --json                                       # full result, as the API will return it
```

The query parser is Groq (`openai/gpt-oss-120b`) when `GROQ_API_KEY` is set in `.env`, otherwise a keyword parser (`--parser offline|groq` forces one). Groq failures fall back to the keyword parser. The character name is always checked by rule V3, never trusted from the LLM.

The role vocabulary is the tier list's: `on_field_dps` ("main dps", "on-field", "hypercarry"), `damage_support` ("sub dps", "off-field", "damage support", "reaction dps"), `pure_support` ("healer", "shielder", "sustain", "pure support"), and `support` for a bare "support", which accepts either support role. A question naming several roles gets no role.

Artifact profiles are the guide's tabs (chunk `build_profile`) and are mapped to roles by F2: `general` covers every role; an on-field tab (`main_dps`) is On-Field DPS; an off-field tab (`support`, `reaction_dps`) is the character's off-field role in the tier list (Mavuika's "Support" tab is Damage Support, Raiden's "Reaction DPS" tab is Damage Support); other tab labels have no role.

Rules run in this order (`RULES` in `kb/retrieval.py`); each one writes a line to the result's rule trace:

| Rule | What it does |
|---|---|
| V1 scope | out-of-scope intent (damage calculation, account analysis) → `out_of_scope` |
| V2 clarification | no character named → `needs_clarification` |
| V3 character | exact name, alias, unique word or typo → canonical name; otherwise `invalid_character` |
| V4 data available | no embedded chunks for the character → `data_unavailable`; otherwise loads its chunks (F1 character filter, in SQL) |
| V5 role | the character does not have the requested role in the tier list (`character_roles`) → `constraint_not_met`. A character missing from the tier list is checked against its guide tabs; a General-only guide passes with a note that the role could not be verified |
| F2 role filter | keeps the artifact profiles (guide tabs) of the requested role and drops the others; a General-only guide keeps General with a note |
| F3 team filter | keeps only the weapon table of the requested team, when it exists |
| PGVECTOR | cosine similarity between the question and each remaining chunk |
| F4 topic / item | +0.25 for chunks of the asked topic (weapon, artifact, main stats), +0.15 for chunks naming a mentioned item |
| C1 condition met | +0.15 and `promoted` when a chunk's condition tag matches the user's conditions |
| C2 condition unmet | note "only if ..."; −0.05 for non-primary, unpromoted chunks |
| C3 budget | for F2P / early game, notes the budget-friendly weapons of each weapon table |
| C4 conflict | −0.20 and a note when a chunk contradicts a stated condition (`no_other_holder` vs `deepwood_covered`) |

V1–V5 stop before pgvector is queried. The top `k = 6` chunks by score are returned with their notes, the rule trace and `allowed_items` (weapon and artifact names in the chunks, for checking the generated answer). A chunk's reaction tags are alternatives (`[aggravate, hyperbloom]` = either team); its situation tags must all hold. `Retriever.retrieve(query, use_rules=False)` is the baseline: plain pgvector top-k over all chunks.

### 5.5 Answer generation (augmentation + Groq)

`kb/generation.py` turns a `RetrievalResult` into an answer; `RAGPipeline.ask(question)` runs the whole chain and is what the `/chat` endpoint will call.

```powershell
python -m scripts.ask "raiden reaction dps lunar senjata apa"
python -m scripts.ask "..." --show-prompt   # print the prompt built from the chunks; no LLM call
python -m scripts.ask "..." --json          # answer, sources, grounding report, timings and retrieval trace
```

| Step | What happens |
|---|---|
| Rule answer | a retrieval status other than `ok` (V1–V5) is answered with the rule's message; the LLM is not called (`mode = rule`) |
| Augmentation | `build_messages`: system rules (only items from the context, keep the guide's rank order, pass on conditions and warnings, plain text in Indonesian) + the question as parsed (character, requested role, tier-list roles, team, conditions, topic) + the numbered chunks with their rule notes |
| Generation | Groq chat completion (`GROQ_MODEL`, default `openai/gpt-oss-120b`); Markdown is stripped because the frontend shows plain text |
| Grounding check | every weapon/artifact name (from the catalog), character name and URL in the answer must appear in the chunks or their notes; rank-order and missing-condition findings are warnings only |
| Fallback | if Groq fails or the answer is not grounded, the chunks themselves are returned as a plain list (`mode = fallback`, with `fallback_reason`) |

`sources` lists one entry per retrieved chunk (`title`, `source = "Prydwen"`, `url`), as the frontend expects. The grounding check compares names only: a reason the model adds in its own words is not detected. Groq's free tier allows about 8,000 tokens per minute (roughly 3 questions); a 429 that asks for a pause of at most 10 seconds is retried once, otherwise the fallback answer is used.

### 5.6 Evaluation

`evaluation/questions.json` holds 28 questions in 8 categories (topic, role, role gate, team, condition, item, character name, gate). Each answerable question lists the chunks that are relevant (`relevant`, by section title), chunks that must not be retrieved (`excluded`, e.g. the other team's weapon table) and items the answer should name (`answer_items`). The labels were drafted from the chunk list and should be reviewed by a person.

```powershell
python -m scripts.evaluate --check-labels      # every label must match an existing chunk
python -m scripts.evaluate --k 3               # retrieval: rules vs plain pgvector, keyword parser
python -m scripts.evaluate --parser groq --delay 8
python -m scripts.evaluate --answers --delay 22   # also generate answers with Groq (slow: rate limit)
```

Both retrieval modes get the same parsed query. Metrics at k: `status_accuracy` (the expected gate or `ok`), `hit`, `recall` and `mrr` over the relevant chunks, `other` (share of the top k that belongs to another character) and `excluded_total`. With `--answers`: answer mode (llm/fallback/rule), grounding pass rate, share of `answer_items` named in LLM answers, and answers with grounding warnings. Results are written to `evaluation/results/`.

Results with the keyword parser (28 questions, 22 answerable):

| Metric | Rules k=3 | Plain k=3 | Rules k=6 | Plain k=6 |
|---|---|---|---|---|
| Status accuracy | 1.000 | 0.786 | 1.000 | 0.786 |
| Recall | 0.977 | 0.860 | 1.000 | 0.970 |
| MRR | 0.977 | 0.689 | 0.977 | 0.689 |
| Other character in top k | 0.000 | 0.106 | 0.000 | 0.212 |
| Excluded chunks retrieved | 0 | 2 | 0 | 5 |

Plain pgvector has no gates, so it answers the 6 questions that should stop. At k=3 the two role questions with 4 relevant chunks cannot exceed recall 0.75. Each guide has 4–14 chunks, so recall at k=6 is close to 1 for both modes; MRR, other-character chunks and excluded chunks show the difference better.

Answers (`--answers`, k=6, keyword parser, `openai/gpt-oss-120b`): 22 LLM answers and 6 rule answers, 0 fallbacks; all 22 passed the grounding check, every expected `answer_items` name was in the answer (13 questions have them), no grounding warnings; generation took 1.2 s on average. Grounding compares names only, so these numbers do not show whether reasons added by the model are faithful: read the answers in the results file.

### 5.7 Full setup from an empty database

```powershell
docker compose up -d
python -m scripts.init_database --with-pgvector
python -m scripts.load_json
python -m scripts.migrate_database
python -m scripts.load_fixtures
python -m prydwen.acquire --sync-tier-list   # one request to Prydwen
python -m scripts.build_chunks
python -m scripts.embed_chunks
```

A database created before `character_roles` existed only needs `python -m scripts.init_database --with-pgvector` (it adds missing tables, drops nothing) and the tier list sync.

## 6. HTTP API for the frontend

`api/` serves authentication, conversations, chat, admin identity, GenshinDB reference catalog CRUD, Prydwen guide management, and the admin corpus dashboard and rebuild endpoints documented in `../docs/API.md`.

```powershell
python -m scripts.init_database --with-pgvector   # adds app_users, app_sessions, conversations, messages
python -m scripts.create_user admin --admin       # admins cannot register themselves; asks for a password
python -m scripts.serve_api                       # http://localhost:8000, interactive docs at /docs
```

Set `NEXT_PUBLIC_API_URL=http://localhost:8000` in the frontend. Optional `.env` settings: `API_CORS_ORIGINS`, `API_COOKIE_SECURE`, `API_SESSION_DAYS`, `API_CHAT_TIMEOUT` (see `.env.example`).

### Rebuild the corpus from the admin dashboard

Run `python -m scripts.init_database --with-pgvector` to initialize or update the database, including `corpus_rebuild_jobs`. Load the catalog and parser outputs if needed (see section 5.7), start Ollama, and pull the configured embedding model. Then run `python -m scripts.serve_api`, sign in as an admin, and select **Rebuild Corpus** on `/admin`.

The API worker builds chunks from current parser outputs and reuses embeddings for unchanged text. It publishes the rebuilt corpus and records success in one PostgreSQL transaction. Admins can refresh the dashboard to recover the latest status. A queued job can run after a restart. A job interrupted during processing is marked failed so it can be retried. Groq is used by chat generation.

### Manage the reference catalog

Sign in as an admin and open **Karakter**, **Senjata**, or **Artefak** to view and edit existing catalog rows. The API uses the current PostgreSQL schema. Catalog writes preserve imported source metadata and artifact pieces. PostgreSQL rejects deletion when a guide or parser result still references the item.

### Manage Prydwen guides

Run `python -m scripts.init_database` on existing databases to add `prydwen_documents.include_in_corpus`. Existing guides are included by default. On `/admin/knowledge`, admins can import by character name, fetch and parse a newer version of an existing guide, remove it from corpus retrieval, or reactivate it. The importer resolves character links from the Prydwen directory and reuses the existing acquisition and persistence pipeline. The remove action keeps stored documents and parser runs. Run **Rebuild Corpus** after importing or refreshing guides to index the latest outputs. Rebuild and chat both honor the same document setting.

| Topic | How it works |
|---|---|
| Passwords | scrypt with a random salt (`api/security.py`) |
| Sessions | cookie `arcanum_session` (HttpOnly, SameSite=Lax, 7 days); the database keeps only its SHA-256 |
| Recovery code | 43 characters, shown once at register/reset; stored as SHA-256; a reset ends every session of the user |
| Login limit | 5 failed logins (or resets) per username and IP in 15 minutes → `429`; kept in memory, so it resets when the server restarts |
| CSRF | POST/PUT/DELETE without `X-Arcanum-Request: 1` → `403` |
| `/chat` | checks the conversation, runs `RAGPipeline.ask` (created on the first question), saves the question and answer in one transaction; the first message becomes the title (max 80 characters) |
| Chat errors | `503` database/Ollama down or `GROQ_API_KEY` missing · `500` empty answer · `504` after `API_CHAT_TIMEOUT` seconds; nothing is saved |
| Stored, not sent | `messages.metadata`: retrieval status, mode (llm/fallback/rule), fallback reason, grounding issues, timings |

`tests_app/serve_auth_e2e.py` runs the same API on port 8100 with an in-memory account store and a fixed chat answer. The catalog browser suite also needs `ARCANUM_E2E_CATALOG_SCHEMA` set to an empty PostgreSQL schema named `test_catalog_<32 lowercase hex characters>` with `database/schema.sql` applied. Use a disposable schema for these tests.

## 7. Test suite

Run the whole suite (database backend, provider and the Prydwen parser regression tests in `tests/prydwen/`):

```powershell
python -m pytest -q
```

`pytest.ini` puts the backend root on the import path, so no extra setup is needed.

The parser's original regression fixtures are offline snapshots. They do not scrape Prydwen.

## 8. Current integration boundary

Implemented in this version:

- PostgreSQL → parser catalog provider
- DB-backed Character/Artifact/Weapon canonical-name validation in the existing parser flow
- Transactional persistence into `prydwen_documents`, `parser_runs`, and `parser_entity_mentions`
- Idempotent reuse of an identical current parser run
- Offline parser smoke-test script with optional database persistence
- Existing Prydwen acquisition, raw HTML, and local JSON output flow
- Offline loading of the 10 fixture characters (`scripts.load_fixtures`)
- Chunk generation into `document_chunks` with retrieval metadata (`kb/chunking.py`, `scripts.build_chunks`)
- Embedding generation with Ollama `qwen3-embedding:0.6b` and pgvector storage with an HNSW index (`kb/embedding.py`, `scripts.embed_chunks`)
- Character roles from Prydwen's tier list (`prydwen/tier_list.py`, `kb/character_roles.py`, `prydwen.acquire --sync-tier-list`)
- Query parsing with Groq or keywords (`kb/query_parser.py`) and rule-guided retrieval (`kb/retrieval.py`, `scripts.retrieve`)
- Answer generation with Groq, grounding check and fallback (`kb/generation.py`, `scripts.ask`)
- Evaluation set and script (`evaluation/questions.json`, `kb/evaluation.py`, `scripts.evaluate`)
- HTTP API: accounts, sessions, conversations and `/chat` (`api/`, `scripts.serve_api`, `scripts.create_user`)

- Admin catalog CRUD, Prydwen guide management, and corpus rebuild jobs (`/admin/*`)

Chunks are built from current parser runs regardless of semantic review status (all runs are still `pending`); retrieval should join `parser_runs` to read the review status rather than copying it into chunk metadata.
