# Arcanum

**Arcanum** adalah aplikasi web rekomendasi build karakter Genshin Impact untuk Final Project mata kuliah **EF234505 Rekayasa Sistem Berbasis Pengetahuan (ITS)**. Pemain dapat bertanya dalam bahasa Indonesia, misalnya **“Apa senjata dan artefak yang cocok untuk Raiden Shogun sebagai Reaction DPS?”**

## Arsitektur sistem

```mermaid
flowchart LR
    A["Pertanyaan di Next.js"] --> B["FastAPI dan interpretasi kueri"]
    B --> C["Pencarian berbasis aturan dan pgvector"]
    C --> D["Groq menyusun jawaban"]
    D --> E["Validasi terhadap panduan Prydwen"]
    E --> F["Rekomendasi dan sumber di frontend"]
```

- **Sumber data.** GenshinDB menyediakan katalog karakter, senjata, dan artefak. Prydwen menyediakan panduan build, peringkat rekomendasi, dan syarat penggunaannya.
- **Interpretasi dan pencarian.** Groq mengubah pertanyaan menjadi kueri terstruktur dengan pencocokan kata kunci sebagai cadangan. Aturan retrieval menyaring konteks karakter dan build. Embedding dari Ollama membantu mencari potongan panduan di PostgreSQL dengan pgvector.
- **Penyusunan jawaban.** Groq menyusun jawaban dari potongan yang ditemukan. Validator mengecek entitas, tautan, urutan peringkat, dan syarat penggunaan artefak terhadap konteks Prydwen. Jika Groq gagal atau jawabannya gagal validasi, sistem menampilkan ringkasan dari potongan panduan.
- **Penyimpanan.** PostgreSQL menyimpan katalog, hasil parser, embedding, akun, dan riwayat percakapan.

## Struktur repositori

```text
Arcanum/
├── frontend/
│   ├── app/               # Halaman akun, chat, riwayat, dan admin
│   ├── components/        # Komponen antarmuka
│   ├── lib/               # Klien API dan pemeriksaan sesi
│   └── tests/             # Tes Playwright
├── backend_db_parser/
│   ├── api/               # Endpoint FastAPI
│   ├── kb/                # Akses data, embedding, retrieval, dan jawaban RAG
│   ├── prydwen/           # Akuisisi dan parsing panduan Prydwen
│   ├── database/          # Skema PostgreSQL, pgvector, dan migrasi
│   ├── data/              # Snapshot katalog dan berkas Prydwen
│   ├── scripts/           # Setup database, impor, CLI, dan peluncur API
│   ├── evaluation/        # Pertanyaan dan hasil evaluasi
│   ├── tests/             # Tes backend
│   └── docker-compose.yaml
├── docs/
│   └── API.md             # Kontrak API
└── README.md
```

## Fitur

- Chat rekomendasi build dengan rujukan ke panduan Prydwen.
- Registrasi, login, pemulihan password dengan kode pemulihan, dan riwayat percakapan per akun.
- Dashboard admin untuk memeriksa kesiapan RAG, mengelola katalog GenshinDB dan panduan Prydwen, serta menjalankan **Rebuild Corpus**.
- Evaluasi retrieval dan perbandingan jawaban RAG dengan baseline LLM tanpa konteks panduan.

## Prasyarat dan konfigurasi

Siapkan **Python 3.11+**, **Node.js 20.9+** dengan npm, dan **Docker dengan Compose**. Compose menjalankan PostgreSQL 18 dengan pgvector. Siapkan **Ollama** dan **Groq API key** jika ingin memakai chat rekomendasi.

| Berkas | Variabel | Nilai |
| --- | --- | --- |
| `backend_db_parser/.env` | `DB_HOST`, `DB_PORT` | `127.0.0.1` dan `5433` untuk Compose bawaan |
| `backend_db_parser/.env` | `DB_PASSWORD` | Tentukan saat membuat volume. Pakai password awal jika volume sudah ada. |
| `backend_db_parser/.env` | `OLLAMA_URL`, `EMBEDDING_MODEL` | `http://localhost:11434` dan `qwen3-embedding:0.6b` |
| `backend_db_parser/.env` | `GROQ_API_KEY`, `GROQ_MODEL` | Key dari Groq. Model bawaan di kode adalah `qwen/qwen3.8-27b`. |
| `frontend/.env.local` | `NEXT_PUBLIC_API_URL` | `http://localhost:8000` |

Gunakan berkas `.env.example` sebagai template dan simpan kredensial di berkas lokal. Nilai `GROQ_MODEL` yang sudah ada di `.env` atau environment shell tetap menjadi override. Restart API setelah mengubah model atau key.

## Cara menjalankan di Windows (PowerShell)

### 1. Siapkan database dan dependensi backend

Dari folder root `Arcanum`, jalankan:

```powershell
if (-not (Test-Path .venv)) { py -3 -m venv .venv }
.\.venv\Scripts\python.exe -m pip install -r backend_db_parser\requirements.txt
cd backend_db_parser
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

Isi `DB_PASSWORD`, lalu mulai database:

```powershell
docker compose up -d
docker compose ps
```

Setelah layanan `db` berstatus `healthy`, jalankan dari `backend_db_parser`:

```powershell
..\.venv\Scripts\python.exe -m scripts.init_database --with-pgvector
..\.venv\Scripts\python.exe -m scripts.load_json
..\.venv\Scripts\python.exe -m scripts.migrate_database
```

### 2. Siapkan corpus untuk chat

Jalankan Ollama dan isi `GROQ_API_KEY` di `backend_db_parser/.env`. Lewati langkah corpus ini jika hanya ingin mencoba login, registrasi, atau katalog admin.

```powershell
ollama pull qwen3-embedding:0.6b
..\.venv\Scripts\python.exe -m scripts.load_fixtures
..\.venv\Scripts\python.exe -m prydwen.acquire --sync-tier-list
..\.venv\Scripts\python.exe -m scripts.build_chunks
..\.venv\Scripts\python.exe -m scripts.embed_chunks
```

### 3. Jalankan API dan frontend

Dari `backend_db_parser`, jalankan API dan biarkan terminal terbuka:

```powershell
..\.venv\Scripts\python.exe -m scripts.serve_api
```

Buka terminal kedua dari folder root `Arcanum`:

```powershell
cd frontend
npm.cmd ci
if (-not (Test-Path .env.local)) { Copy-Item .env.example .env.local }
npm.cmd run dev -- --port 3000
```

## Cara menjalankan di macOS/Linux (Bash, Zsh, atau Fish)

### 1. Siapkan database dan dependensi backend

Dari folder root `Arcanum`, jalankan:

```bash
test -d .venv || python3 -m venv .venv
./.venv/bin/python -m pip install -r backend_db_parser/requirements.txt
cd backend_db_parser
test -f .env || cp .env.example .env
```

Buka `backend_db_parser/.env` di editor dan isi `DB_PASSWORD`, lalu mulai database:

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

### 2. Siapkan corpus untuk chat

Jalankan Ollama dan isi `GROQ_API_KEY` di `backend_db_parser/.env`. Lewati langkah corpus ini jika hanya ingin mencoba login, registrasi, atau katalog admin.

```bash
ollama pull qwen3-embedding:0.6b
../.venv/bin/python -m scripts.load_fixtures
../.venv/bin/python -m prydwen.acquire --sync-tier-list
../.venv/bin/python -m scripts.build_chunks
../.venv/bin/python -m scripts.embed_chunks
```

### 3. Jalankan API dan frontend

Dari `backend_db_parser`, jalankan API dan biarkan terminal terbuka:

```bash
../.venv/bin/python -m scripts.serve_api
```

Buka terminal kedua dari folder root `Arcanum`:

```bash
cd frontend
npm ci
test -f .env.local || cp .env.example .env.local
npm run dev -- --port 3000
```

## Akses web dan akun admin

- Untuk **akun biasa**, buka [localhost:3000/login](http://localhost:3000/login) dan pilih **Daftar**.
- Untuk **akun admin**, dari `backend_db_parser` jalankan `..\.venv\Scripts\python.exe -m scripts.create_user admin --admin` di Windows atau `../.venv/bin/python -m scripts.create_user admin --admin` di macOS/Linux. Gunakan password akun minimal 12 karakter dan simpan kode pemulihan yang tampil. Masuk lewat halaman login yang sama.
- Dokumentasi interaktif API tersedia di [localhost:8000/docs](http://localhost:8000/docs).

Fixture menyediakan panduan awal untuk 10 karakter, termasuk Raiden Shogun. Sinkronisasi tier list membutuhkan akses ke Prydwen. Setelah mengimpor atau memperbarui panduan melalui panel admin, jalankan **Rebuild Corpus** agar chat memakai versi terbaru.

## Tes, CLI, dan evaluasi

Mulai dari `backend_db_parser`. Pilih perintah Python sesuai lokasi virtual environment:

| Kebutuhan | Perintah setelah mengganti `python` dengan interpreter virtual environment |
| --- | --- |
| Tes backend | `python -m pytest -q` |
| Coba rekomendasi dari terminal | `python -m scripts.ask "Senjata Raiden Shogun untuk Reaction DPS apa?"` |
| Evaluasi retrieval | `python -m scripts.evaluate` |
| Bandingkan jawaban RAG dan baseline LLM | `python -m scripts.evaluate --answers --baseline-llm --delay 20` |

Interpreter yang dipakai dari `backend_db_parser` adalah `..\.venv\Scripts\python.exe` di Windows atau `../.venv/bin/python` di macOS/Linux. CLI dan evaluasi memakai corpus PostgreSQL serta Ollama. Mode `--answers` dan `--baseline-llm` juga memakai Groq. Baseline mengirim pertanyaan ke model tanpa potongan panduan dan menilainya terhadap rujukan Prydwen. Laporan JSON disimpan di `backend_db_parser/evaluation/results/`.

## Menjalankan ulang proyek

Nyalakan PostgreSQL dengan `docker compose up -d` dari `backend_db_parser`, lalu jalankan kembali API dan frontend. Nyalakan Ollama untuk chat. Data tersimpan di volume PostgreSQL. Jalankan ulang `scripts.init_database --with-pgvector` setelah menarik perubahan skema, dan impor ulang data atau rebuild corpus saat sumber pengetahuannya berubah.

Lihat [README backend](backend_db_parser/README.md) untuk detail pipeline dan [kontrak API](docs/API.md) untuk format request dan respons.
