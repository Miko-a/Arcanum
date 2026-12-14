# Arcanum — Genshin Impact Character Build Advisor (RAG)

<<<<<<< HEAD
**Arcanum** adalah aplikasi web rekomendasi build karakter Genshin Impact untuk Final Project mata kuliah **EF234505 Rekayasa Sistem Berbasis Pengetahuan (ITS)**.

Pemain dapat bertanya dalam bahasa sehari-hari, misalnya **“Apa senjata dan artefak yang cocok untuk Raiden Shogun sebagai Reaction DPS?”**

## Arsitektur sistem

```mermaid
flowchart LR
    A["Pertanyaan pemain di frontend Next.js"]
    B["API FastAPI menerima pertanyaan"]
    C["Ollama membuat embedding pertanyaan"]
    D["RAG mencari potongan panduan Prydwen di PostgreSQL dan pgvector"]
    E["Groq menyusun jawaban dari hasil pencarian"]
    F["Frontend menampilkan rekomendasi build dan sumber"]
    A --> B --> C --> D --> E --> F
```

GenshinDB menyediakan katalog karakter, senjata, dan artefak. PostgreSQL juga menyimpan akun dan riwayat percakapan.

## Struktur repositori

```text
Arcanum/
├── frontend/
│   ├── app/               # Halaman login, chat, riwayat, dan admin
│   ├── components/        # Komponen antarmuka
│   ├── lib/               # Klien API dan pemeriksaan sesi
│   └── tests/             # Tes Playwright
├── backend_db_parser/
│   ├── api/               # Endpoint FastAPI
│   ├── kb/                # Akses data, embedding, retrieval, dan jawaban RAG
│   ├── prydwen/           # Pengambilan dan parsing panduan Prydwen
│   ├── database/          # Skema PostgreSQL, pgvector, dan migrasi
│   ├── data/              # Snapshot katalog dan berkas Prydwen
│   ├── scripts/           # Setup database, impor data, dan peluncur API
│   └── tests/             # Tes backend
├── docs/
│   └── API.md             # Kontrak API
└── README.md
```

Lihat [dokumentasi API](docs/API.md) untuk daftar endpoint.

## Fitur

- Chat rekomendasi senjata, artefak, dan build karakter berdasarkan panduan Prydwen.
- Registrasi, login, reset password dengan kode pemulihan, dan riwayat percakapan per akun.
- Panel admin untuk katalog GenshinDB, panduan Prydwen, dan Rebuild Corpus pada versi yang sudah memuat endpoint admin tersebut.

## Prasyarat

Panduan berikut memakai versi web di branch `main`. Siapkan **Python 3.11+**, **Node.js 20.9+** beserta npm, dan **Docker dengan Compose** yang sedang berjalan. Compose menyiapkan PostgreSQL 18 dengan pgvector. Untuk chat rekomendasi build, siapkan juga **Ollama** dan **Groq API key**.

## Cara menjalankan di Windows (PowerShell)

### 1. Siapkan database dan dependensi backend

Dari folder root `Arcanum`, jalankan:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend_db_parser\requirements.txt
cd backend_db_parser
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

Isi `DB_PASSWORD` di `backend_db_parser/.env`. Pertahankan `DB_HOST=127.0.0.1` dan `DB_PORT=5433` untuk database Docker bawaan. Jika volume PostgreSQL sudah ada, gunakan password database saat volume itu pertama kali dibuat.

```powershell
docker compose up -d
docker compose ps
```

Tunggu sampai layanan `db` berstatus `healthy`, lalu jalankan dari `backend_db_parser`:

```powershell
..\.venv\Scripts\python.exe -m scripts.init_database --with-pgvector
..\.venv\Scripts\python.exe -m scripts.load_json
..\.venv\Scripts\python.exe -m scripts.migrate_database
```

### 2. Siapkan corpus untuk chat rekomendasi build

Jalankan Ollama dan isi `GROQ_API_KEY` di `backend_db_parser/.env`. Dari `backend_db_parser`, jalankan:

```powershell
ollama pull qwen3-embedding:0.6b
..\.venv\Scripts\python.exe -m scripts.load_fixtures
..\.venv\Scripts\python.exe -m prydwen.acquire --sync-tier-list
..\.venv\Scripts\python.exe -m scripts.build_chunks
..\.venv\Scripts\python.exe -m scripts.embed_chunks
```

Fixture menyediakan panduan awal untuk 10 karakter, termasuk Raiden Shogun. Sinkronisasi tier list membutuhkan akses ke Prydwen. Langkah ini bisa dilewati untuk mencoba registrasi dan login.

### 3. Jalankan API dan frontend

Dari terminal backend, jalankan:

```powershell
..\.venv\Scripts\python.exe -m scripts.serve_api
```

Biarkan terminal tersebut terbuka. Dokumentasi interaktif API tersedia di [localhost:8000/docs](http://localhost:8000/docs).

Buka terminal PowerShell kedua di folder root `Arcanum`, lalu jalankan:

```powershell
cd frontend
npm.cmd ci
if (-not (Test-Path .env.local)) { Copy-Item .env.example .env.local }
npm.cmd run dev -- --port 3000
```

Buka [localhost:3000/login](http://localhost:3000/login) dan pilih **Daftar** untuk membuat akun biasa. Untuk membuat akun admin, jalankan `..\.venv\Scripts\python.exe -m scripts.create_user admin --admin` dari `backend_db_parser`. Masukkan password akun minimal 12 karakter dan simpan kode pemulihan yang ditampilkan. Login lewat halaman yang sama.

## Cara menjalankan di macOS/Linux (Bash atau Zsh)

### 1. Siapkan database dan dependensi backend

Dari folder root `Arcanum`, jalankan:

```bash
python3 -m venv .venv
./.venv/bin/python -m pip install -r backend_db_parser/requirements.txt
cd backend_db_parser
if [ ! -f .env ]; then cp .env.example .env; fi
```

Buka `backend_db_parser/.env` di editor dan isi `DB_PASSWORD`. Compose bawaan memakai `DB_HOST=127.0.0.1` dan `DB_PORT=5433`. Jika volume PostgreSQL sudah ada, gunakan password awal volume itu.

```bash
docker compose up -d
docker compose ps
```

Setelah layanan `db` berstatus `healthy`, jalankan dari `backend_db_parser`:

```bash
../.venv/bin/python -m scripts.init_database --with-pgvector
../.venv/bin/python -m scripts.load_json
../.venv/bin/python -m scripts.migrate_database
```

### 2. Siapkan corpus untuk chat rekomendasi build

Jalankan Ollama dan isi `GROQ_API_KEY` di `backend_db_parser/.env`. Langkah ini bisa dilewati untuk mencoba registrasi dan login.

```bash
ollama pull qwen3-embedding:0.6b
../.venv/bin/python -m scripts.load_fixtures
../.venv/bin/python -m prydwen.acquire --sync-tier-list
../.venv/bin/python -m scripts.build_chunks
../.venv/bin/python -m scripts.embed_chunks
=======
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
>>>>>>> ec251b8b762f848d0fa4ba29dc1c642ca0f68e83
```

### 3. Jalankan API dan frontend

Dari `backend_db_parser`, jalankan API dan biarkan terminalnya terbuka:

```bash
../.venv/bin/python -m scripts.serve_api
```

Buka terminal kedua dari folder root `Arcanum`:

```bash
cd frontend
npm ci
if [ ! -f .env.local ]; then cp .env.example .env.local; fi
npm run dev -- --port 3000
```

Buka [localhost:3000/login](http://localhost:3000/login) untuk daftar atau masuk. Untuk membuat akun admin, jalankan `../.venv/bin/python -m scripts.create_user admin --admin` dari `backend_db_parser`. Gunakan password minimal 12 karakter dan simpan kode pemulihannya. Dokumentasi interaktif API tersedia di [localhost:8000/docs](http://localhost:8000/docs).

## Menjalankan ulang proyek

Nyalakan PostgreSQL dengan `docker compose up -d` dari `backend_db_parser`, lalu jalankan kembali API dan frontend. Nyalakan Ollama jika ingin menggunakan chat. Data tersimpan di volume PostgreSQL. Jalankan impor awal dan embedding saat menyiapkan database baru atau memperbarui corpus. Detail pipeline tersedia di [README backend](backend_db_parser/README.md).
