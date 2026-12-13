# Arcanum — Genshin Impact Character Build Advisor (RAG)

**Arcanum** adalah sistem rekomendasi build karakter Genshin Impact berbasis **Retrieval-Augmented Generation (RAG)** dengan **rule-guided retrieval** dan **strict grounding validator** untuk Final Project mata kuliah **EF234505 Rekayasa Sistem Berbasis Pengetahuan (RSBP) ITS**.

- **Sumber pengetahuan utama**: [Prydwen.gg](https://www.prydwen.gg/genshin-impact/) (build profile/role, rekomendasi artifact & weapon, ranking, alasan, kondisi penggunaan, dan `source_url`).
- **Katalog validasi**: GenshinDB API v5.
- **Database & Vector Index**: PostgreSQL 18 + `pgvector` (HNSW) dengan embedding lokal Ollama `qwen3-embedding:0.6b`.
- **LLM**: Groq API (`qwen/qwen3.8-27b`) untuk Stage 1 (Query Interpretation) dan Stage 2 (Answer Generation ringkas berbahasa Indonesia).

## Arsitektur Sistem

```text
Pertanyaan pengguna (Bahasa Indonesia)
      ↓
Stage 1: Query Interpretation (Groq qwen/qwen3.8-27b + keyword guard/fallback)
      ↓
Rule-Guided Retrieval (V1–V5 Gates -> F1–F4 Filters -> pgvector -> C1–C4 Conditions)
      ↓
Stage 2: Grounded Answer Generation (Groq qwen/qwen3.8-27b)
      ↓
Strict Grounding Validator (whitelist item/karakter/URL, urutan rank Prydwen, syarat kondisi)
      ↓
Jawaban terverifikasi (+ fallback deterministik berurut rank jika gagal grounding/API)
      ↓
FastAPI (backend_db_parser/api/) ↔ Next.js Frontend (frontend/)
```

## Struktur Repositori

- `backend_db_parser/`: Backend utama — skema PostgreSQL + `pgvector`, parser Prydwen, chunking, embedding Ollama, rule-guided retrieval, Groq LLM + strict grounding validator, evaluasi, dan FastAPI server. Lihat [`backend_db_parser/README.md`](backend_db_parser/README.md).
- `frontend/`: Aplikasi web Next.js (login/register, chat interaktif, riwayat percakapan, panel admin, dan tes E2E Playwright).
- `docs/API.md`: Kontrak HTTP API antara frontend dan backend.
- `kbs_advisor/`: Prototipe awal Tahap 02 (rule-based KBS + SQLite/KG, disimpan sebagai arsip).

## Quickstart (Linux — `fish` shell)

### 1. Jalankan Database & Setup Backend
```fish
cd backend_db_parser
python3 -m venv .venv
source .venv/bin/activate.fish
pip install -r requirements.txt
cp .env.example .env
# Isi DB_PASSWORD dan GROQ_API_KEY di backend_db_parser/.env (JANGAN commit .env)

docker compose up -d
python3 -m scripts.init_database --with-pgvector
python3 -m scripts.load_json
python3 -m scripts.migrate_database
python3 -m scripts.load_fixtures
python3 -m prydwen.acquire --sync-tier-list
python3 -m scripts.build_chunks
ollama pull qwen3-embedding:0.6b
python3 -m scripts.embed_chunks
```

### 2. Jalankan Unit Test, CLI, API & Evaluasi
```fish
# Unit test (offline, tanpa DB/Groq)
python3 -m pytest -q

# Uji tanya-jawab langsung lewat CLI
python3 -m scripts.ask "raiden reaction dps lunar senjata apa"

# Evaluasi retrieval, RAG + Grounding Validator, dan baseline LLM-only
python3 -m scripts.evaluate --answers --baseline-llm --delay 20

# Jalankan server API (http://localhost:8000)
python3 -m scripts.serve_api
```

### 3. Jalankan Frontend
```fish
cd frontend
npm install
npm run dev
```

## Quickstart (Windows — PowerShell)

```powershell
cd backend_db_parser
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
docker compose up -d
python -m scripts.init_database --with-pgvector
python -m scripts.load_json
python -m scripts.migrate_database
python -m scripts.load_fixtures
python -m prydwen.acquire --sync-tier-list
python -m scripts.build_chunks
ollama pull qwen3-embedding:0.6b
python -m scripts.embed_chunks
python -m pytest -q
python -m scripts.serve_api
```
