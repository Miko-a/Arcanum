# Arcanum — Dokumentasi API (kontrak frontend ↔ backend)

Dokumen ini menjelaskan API HTTP yang **dipanggil oleh frontend** (`frontend/`, Next.js). Isinya disusun dari kode frontend: `lib/api.ts`, `lib/auth.ts`, `types/`, `components/` dan tes Playwright di `frontend/tests/`.

> **Status:** `backend_db_parser/api/` menyediakan Auth, Percakapan, Chat, identitas admin, CRUD katalog GenshinDB, pengelolaan panduan Prydwen, ringkasan corpus, dan job rebuild.

## Daftar isi

- [Aturan umum](#aturan-umum)
- [Tipe data](#tipe-data)
- [Auth](#auth)
- [Percakapan](#percakapan)
- [Chat](#chat)
- [Admin](#admin)
- [Ringkasan endpoint](#ringkasan-endpoint)
- [Catatan implementasi backend](#catatan-implementasi-backend)

---

## Aturan umum

### Base URL

Frontend membaca `NEXT_PUBLIC_API_URL` (lihat `frontend/.env.example`):

| Lingkungan | Frontend | API |
|---|---|---|
| Pengembangan | `http://localhost:3000` | `http://localhost:8000` |
| Tes e2e (Playwright) | `http://localhost:3100` | `http://localhost:8100` (harus menyediakan `/docs`, seperti FastAPI) |

Path di dokumen ini relatif terhadap base URL tersebut, tanpa prefiks `/api`.

### Request

Setiap request dari `lib/api.ts` dikirim dengan:

```http
Content-Type: application/json
X-Arcanum-Request: 1
```

- `credentials: 'include'` → cookie sesi selalu ikut.
- `cache: 'no-store'`.
- Body selalu JSON.

`X-Arcanum-Request` dapat dipakai backend sebagai perlindungan CSRF sederhana: tolak request yang mengubah data (POST/PUT/DELETE) bila header ini tidak ada.

### Sesi (cookie)

- Nama cookie: **`arcanum_session`**.
- Dipasang oleh `POST /auth/login`, dihapus oleh `POST /auth/logout`.
- Disarankan `HttpOnly`, `SameSite=Lax`, `Path=/`, dan `Secure` di produksi. Cookie berlaku per host, bukan per port, jadi `localhost:3000` dan `localhost:8000` berbagi cookie.
- Server Next.js juga memanggil `GET /auth/me` / `GET /admin/me` dari sisi server dengan meneruskan header `Cookie: arcanum_session=<token>` (lihat `lib/auth.ts`).

### CORS

Karena frontend dan API berbeda origin dan memakai cookie:

```
Access-Control-Allow-Origin: http://localhost:3000   (origin persis, bukan *)
Access-Control-Allow-Credentials: true
Access-Control-Allow-Headers: Content-Type, X-Arcanum-Request
Access-Control-Allow-Methods: GET, POST, PUT, DELETE
```

### Respons dan error

- Sukses: JSON, kecuali `204 No Content` (tanpa body).
- Error: frontend **hanya membaca kode status**; body diabaikan. Format yang disarankan mengikuti FastAPI: `{"detail": "pesan"}`.
- Bila server tidak bisa dihubungi, frontend menampilkan "Server tidak dapat dihubungi. Coba lagi."

| Status | Arti bagi frontend |
|---|---|
| `401` | belum login / sesi habis → diarahkan ke `/login`; di form login: "Username atau password salah" |
| `403` | bukan admin → diarahkan ke `/chat` |
| `404` | data tidak ada / bukan milik pengguna ini |
| `409` | nama sudah dipakai, atau data masih dirujuk data lain |
| `422` | isian tidak valid |
| `429` | terlalu banyak percobaan ("Coba lagi dalam 15 menit") |
| `503` | layanan RAG belum siap (khusus `/chat`) |
| `504` | jawaban terlalu lama (khusus `/chat`) |

---

## Tipe data

Diambil dari `frontend/types/` dan `frontend/components/admin/resources.ts`.

```ts
// types/auth.ts
type Identity = { id: number; username: string; role: 'user' | 'admin' };

// types/chat.ts
type ChatSource = { title: string; source: string; url?: string | null };
type ChatResponse = { answer: string; sources: ChatSource[] };
type Message = { role: 'user' | 'assistant'; content: string; sources?: ChatSource[] };
type Conversation = { id: number; title: string; created_at: string; updated_at: string };  // waktu ISO 8601
type ConversationDetail = Conversation & { messages: (Message & { id: number })[] };

// components/admin/resources.ts
type CatalogRecord = { id: number } & Record<string, string | number | null>;
```

---

## Auth

### `POST /auth/login`

Masuk dan memasang cookie `arcanum_session`.

**Request**
```json
{ "username": "user", "password": "e2e-only-password-123" }
```
Batas panjang di form: username ≤ 100, password ≤ 256.

**Respons `200`** — `Identity`, plus header `Set-Cookie: arcanum_session=...`
```json
{ "id": 1, "username": "user", "role": "user" }
```
Frontend lalu pindah ke `/admin` bila `role` = `admin`, selain itu ke `/chat`.

**Error:** `401` username/password salah · `429` terlalu banyak percobaan login (frontend menyebut jeda 15 menit).

### `POST /auth/register`

Membuat akun baru dengan role `user`.

**Request**
```json
{ "username": "mobile.signup", "password": "fixture-password-123" }
```

Validasi (dari form; backend tetap harus memeriksanya):
- `username`: 3–40 karakter, diawali huruf atau angka; boleh memuat titik, garis bawah, tanda hubung.
- `password`: 12–256 karakter.

**Respons `200`/`201`**
```json
{ "username": "mobile.signup", "recovery_code": "<43 karakter>" }
```
`recovery_code` hanya ditampilkan sekali. Tes e2e mengharapkan panjang **43 karakter** (mis. Python `secrets.token_urlsafe(32)`). Simpan hash-nya, bukan teks aslinya.

**Error:** `409` username sudah dipakai · `422` format isian salah.

### `POST /auth/reset-password`

Mengganti password memakai kode pemulihan, lalu menerbitkan kode pemulihan baru.

**Request**
```json
{ "username": "mobile.signup", "password": "fixture-new-password-456", "recovery_code": "<kode lama>" }
```

**Respons `200`**
```json
{ "username": "mobile.signup", "recovery_code": "<kode baru, 43 karakter>" }
```
Kode lama tidak berlaku lagi. Pengguna diminta login ulang dengan password baru (sebaiknya sesi lama dicabut).

**Error:** `401` username atau kode pemulihan salah · `422` format isian salah.

### `POST /auth/logout`

Mencabut sesi dan menghapus cookie. Body kosong. **Respons:** `204` (atau `200`). Frontend lalu pindah ke `/login`.

### `GET /auth/me`

Identitas pengguna dari cookie. Dipanggil server Next.js sebelum menampilkan halaman `/chat`.

**Respons `200`** — `Identity` · **Error:** `401` tanpa sesi / sesi habis.

---

## Percakapan

Semua endpoint butuh sesi (`401` bila tidak ada). Percakapan **hanya terlihat oleh pemiliknya**: percakapan milik pengguna lain dijawab `404`, bukan `403`.

### `GET /conversations`

Daftar percakapan pengguna untuk sidebar.

**Respons `200`** — `Conversation[]`, disarankan urut `updated_at` terbaru dulu. Sidebar mengelompokkan "Hari ini" / "Sebelumnya" berdasarkan `updated_at`.
```json
[
  { "id": 12, "title": "Panduan build Mualani?", "created_at": "2026-12-10T08:00:00Z", "updated_at": "2026-12-10T08:01:30Z" }
]
```

### `POST /conversations`

Membuat percakapan kosong. Body kosong.

**Respons `200`/`201`** — `Conversation`. Judulnya bisa sementara (mis. "Chat baru"); setelah pesan pertama, judul menjadi teks pesan pertama (tes e2e: judul = "Panduan build Mualani?").

### `GET /conversations/{id}`

**Respons `200`** — `ConversationDetail`, pesan urut kronologis; pesan `assistant` membawa `sources`.
```json
{
  "id": 12, "title": "Panduan build Mualani?",
  "created_at": "2026-12-10T08:00:00Z", "updated_at": "2026-12-10T08:01:30Z",
  "messages": [
    { "id": 1, "role": "user", "content": "Panduan build Mualani?" },
    { "id": 2, "role": "assistant", "content": "…", "sources": [ { "title": "…", "source": "Prydwen", "url": "https://…" } ] }
  ]
}
```
**Error:** `404` tidak ada / bukan milik pengguna.

### `DELETE /conversations/{id}`

Menghapus percakapan beserta pesannya. **Respons:** `204` · **Error:** `404` (frontend menganggapnya sudah terhapus).

---

## Chat

### `POST /chat`

Mengirim satu pertanyaan, menjalankan RAG, menyimpan pesan pengguna dan jawaban ke percakapan.

**Request**
```json
{ "message": "Furina\nsupport?", "conversation_id": 12 }
```
- `message`: 1–4000 karakter, boleh berisi baris baru.
- `conversation_id`: wajib. Frontend selalu membuat percakapan dulu lewat `POST /conversations`.

**Respons `200`** — `ChatResponse`
```json
{
  "answer": "Untuk Furina sebagai Damage Support, set utamanya Golden Troupe …",
  "sources": [
    { "title": "Artifact - General - Golden Troupe", "source": "Prydwen", "url": "https://www.prydwen.gg/genshin-impact/characters/furina" }
  ]
}
```
- `answer` wajib berupa string **tidak kosong**; kalau kosong, frontend menganggapnya gagal.
- `sources` boleh `[]` (bagian "Sumber" tidak ditampilkan).
- Tiap sumber ditampilkan sebagai `"{source} · {title}"`. `url` hanya dijadikan tautan bila `http`/`https`.
- `answer` ditampilkan sebagai teks biasa (tidak dirender sebagai HTML/Markdown).
- Frontend menunggu paling lama **75 detik**, lalu membatalkan request.
- Setelah berhasil, `updated_at` dan (untuk pesan pertama) `title` percakapan ikut diperbarui.

**Error**

| Status | Kapan | Pesan di frontend |
|---|---|---|
| `401` | tanpa sesi | diarahkan ke `/login` |
| `404` | percakapan tidak ada / bukan miliknya | "Percakapan sudah tidak tersedia. Mulai chat baru." |
| `422` | `message` kosong / terlalu panjang | pesan umum |
| `503` | RAG belum siap (DB, Ollama, atau `GROQ_API_KEY` tidak tersedia) | "Layanan RAG belum dikonfigurasi atau belum siap." |
| `504` | retrieval/LLM terlalu lama | "Jawaban terlalu lama diproses." |

**Pemetaan ke retrieval yang sudah ada** (`backend_db_parser/kb/retrieval.py`):

| Hasil retrieval | Jawaban `/chat` |
|---|---|
| `status = ok` | `answer` dari LLM berdasarkan `result.chunks` dan `result.notes` (`RAGPipeline.ask`), atau jawaban cadangan dari chunk bila LLM gagal / tidak lolos grounding; `sources` dari chunk yang dipakai |
| `out_of_scope`, `needs_clarification`, `invalid_character`, `data_unavailable`, `constraint_not_met` | status `200`, `answer` = `result.message`, `sources` = `[]`. Ini jawaban yang sah, bukan error |

Isi `sources` yang disarankan per chunk: `title` = `section_title` (mis. "Artifact - Reaction DPS - Silken Moon's Serenade"), `source` = `"Prydwen"`, `url` = `metadata.source_url`. Gabungkan chunk dengan URL yang sama bila tidak ingin daftar sumber terlalu panjang.

---

## Admin

Semua endpoint admin butuh sesi dengan `role = admin`: `401` tanpa sesi, `403` untuk pengguna biasa.

### `GET /admin/me`

Sama seperti `/auth/me`, tetapi `403` bila bukan admin. Dipanggil server Next.js sebelum menampilkan halaman `/admin`.

### `GET /admin/dashboard`

Respons `200` memuat jumlah `characters`, jumlah panduan dengan parser run aktif (`guides`), `chunks` yang dapat diberi embedding, `embedded_chunks` untuk `embedding_model` yang dikonfigurasi, dan `latest_job` (job terbaru atau `null`). Field `postgresql`, `pgvector`, dan `groq_configured` bertipe boolean. Field `ollama` bernilai `ready`, `offline`, atau `model_missing`. `groq_configured` menunjukkan key terisi. Jika database atau skema dashboard belum tersedia, API mengembalikan `503`.

### `POST /admin/corpus/rebuild`

Menerima request tanpa body dengan header `X-Arcanum-Request: 1`. Respons `202` mengembalikan job berstatus `queued`. Rebuild menggunakan hasil parser aktif yang sudah tersimpan, membangun chunk dan embedding untuk model yang dikonfigurasi, lalu memublikasikannya dalam satu transaksi. Job ini memakai corpus yang sudah diimpor. Sinkronisasi katalog, pengambilan panduan Prydwen, dan parsing dijalankan melalui pipeline backend.

`409` jika ada job aktif, `422` jika belum ada hasil parser aktif, dan `503` jika database, pgvector, Ollama, atau model embedding belum siap. Groq diperlukan saat chat menyusun jawaban.

### `GET /admin/corpus/rebuild/{job_id}`

Respons `200` mengembalikan job yang sama dengan bentuk respons `POST`. Job memuat `job_id`, `status`, `embedding_model`, `chunks_total`, `embeddings_total`, `embeddings_done`, `error` (string atau `null`), dan waktu ISO 8601 di `created_at`, `started_at`, serta `finished_at`. Dua waktu terakhir bernilai `null` sebelum tahapnya tercapai. Status terdiri dari `queued`, `chunking`, `embedding`, `succeeded`, dan `failed`. Jumlah embedding menghitung teks unik yang memerlukan embedding baru. Job yang tidak ada menghasilkan `404`.

### Katalog: `/admin/{resource}`

`resource` ∈ `characters`, `weapons`, `artifacts`. Endpoint membaca dan mengubah katalog GenshinDB di PostgreSQL. Request perubahan memerlukan `X-Arcanum-Request: 1`.

| Method | Path | Body | Respons |
|---|---|---|---|
| `GET` | `/admin/{resource}` | – | `200`, `CatalogRecord[]` (semua baris; pencarian dan pengurutan dilakukan di frontend) |
| `POST` | `/admin/{resource}` | field di bawah | `201`, `CatalogRecord` yang tersimpan (dengan `id`) |
| `PUT` | `/admin/{resource}/{id}` | field di bawah (lengkap) | `200`, `CatalogRecord` yang tersimpan |
| `DELETE` | `/admin/{resource}/{id}` | – | `204` |

**Error:** `404` data tidak ada, `409` nama atau varian sudah dipakai atau data masih dirujuk, `422` isian tidak valid, dan `503` database tidak dapat diakses.

API memangkas spasi di awal dan akhir teks serta menyimpan isian opsional yang kosong sebagai `NULL`. Kirim rarity sebagai angka bulat. ID yang dikembalikan berasal dari primary key katalog.

#### `characters`

| Field | Tipe | Wajib | Aturan |
|---|---|---|---|
| `name` | string | ya | ≤ 160, unik |
| `element` | string | ya | `Pyro`, `Hydro`, `Anemo`, `Electro`, `Dendro`, `Cryo`, `Geo`, `None` |
| `weapon_type` | string | ya | `Sword`, `Claymore`, `Polearm`, `Bow`, `Catalyst` |
| `rarity` | number | ya | 4 atau 5 |
| `description` | string | tidak | ≤ 4000 |

Kolom tabel: `name`, `element`, `weapon_type`, `rarity`.

#### `weapons`

| Field | Tipe | Wajib | Aturan |
|---|---|---|---|
| `name` | string | ya | ≤ 160, unik bersama `dupe_alias` |
| `dupe_alias` | string | tidak | ≤ 160, pembeda varian dengan nama yang sama |
| `weapon_type` | string | ya | seperti di atas |
| `rarity` | number | ya | 1–5 |
| `description` | string | tidak | ≤ 4000 |
| `effect` | string | tidak | ≤ 4000 |

Kolom tabel: `name`, `dupe_alias`, `weapon_type`, `rarity`, `effect`.

#### `artifacts`

| Field | Tipe | Wajib |
|---|---|---|
| `name` | string | ya (≤ 160, unik) |
| `effect_1pc` | string | tidak |
| `effect_2pc` | string | tidak |
| `effect_4pc` | string | tidak |

Kolom tabel: `name`, `effect_2pc`, `effect_4pc`.

### Panduan Prydwen

| Method | Path | Respons |
|---|---|---|
| GET | `/admin/knowledge` | `200` daftar panduan, termasuk yang dikeluarkan |
| POST | `/admin/knowledge` | `200` panduan untuk `{"character": "Raiden Shogun"}`. Memakai hasil parser yang sudah tersedia atau mengimpor dari direktori Prydwen |
| GET | `/admin/knowledge/{document_id}` | `200` metadata panduan, status parser, dan `sections` berisi judul dan teks hasil parser |
| PUT | `/admin/knowledge/{document_id}` | `200` hasil setelah mengambil dan memparse ulang halaman yang sama |
| PUT | `/admin/knowledge/{document_id}/activate` | `200` panduan kembali diikutsertakan dalam corpus |
| DELETE | `/admin/knowledge/{document_id}` | `204` panduan dikeluarkan dari corpus. Dokumen dan riwayat parser disimpan |

Respons panduan memuat `document_id`, `character`, `page_title`, `source_url`, `source_last_updated`, `include_in_corpus`, `last_fetched_at`, `parser_run_id`, `parser_version`, `parsing_status`, `semantic_review_status`, dan `chunk_count`. Status dan versi parser berasal dari run aktif. `include_in_corpus` menjadi false saat panduan dikeluarkan.

Endpoint ini memerlukan role admin. Request perubahan juga memerlukan `X-Arcanum-Request: 1`. API mengembalikan `404` untuk panduan yang tidak ditemukan, `409` ketika impor lain sedang berjalan, `422` untuk karakter atau hasil parser yang tidak dapat dipakai, `502` ketika akuisisi atau parsing gagal, dan `503` ketika katalog atau database belum siap.

Setelah impor atau pembaruan, jalankan Rebuild Corpus untuk membuat embedding versi terbaru. Panduan yang dikeluarkan segera tersaring dari pencarian RAG dan tetap dikecualikan pada rebuild berikutnya.

---

## Ringkasan endpoint

| Method | Path | Sesi | Respons sukses |
|---|---|---|---|
| POST | `/auth/login` | – | `200` `Identity` + cookie |
| POST | `/auth/register` | – | `200/201` `{username, recovery_code}` |
| POST | `/auth/reset-password` | – | `200` `{username, recovery_code}` |
| POST | `/auth/logout` | ya | `204` |
| GET | `/auth/me` | ya | `200` `Identity` |
| GET | `/conversations` | ya | `200` `Conversation[]` |
| POST | `/conversations` | ya | `200/201` `Conversation` |
| GET | `/conversations/{id}` | ya | `200` `ConversationDetail` |
| DELETE | `/conversations/{id}` | ya | `204` |
| POST | `/chat` | ya | `200` `ChatResponse` |
| GET | `/admin/me` | admin | `200` `Identity` |
| GET | `/admin/dashboard` | admin | `200` ringkasan corpus dan job terakhir |
| POST | `/admin/corpus/rebuild` | admin | `202` job rebuild |
| GET | `/admin/corpus/rebuild/{job_id}` | admin | `200` status job rebuild |
| GET | `/admin/{resource}` | admin | `200` `CatalogRecord[]` |
| POST | `/admin/{resource}` | admin | `201` `CatalogRecord` |
| PUT | `/admin/{resource}/{id}` | admin | `200` `CatalogRecord` |
| DELETE | `/admin/{resource}/{id}` | admin | `204` |

---

## Catatan implementasi backend

1. **Server API (FastAPI) sudah ada** untuk Auth, Percakapan, Chat, dan `/admin/me`. `tests_app/serve_auth_e2e.py` menjalankannya di port 8100 dengan penyimpanan di memori, akun `user`, `reader`, dan `admin` (password `e2e-only-password-123`), serta `/chat` versi fixture (`[Fixture test]`, sumber `Test fixture · Guide fixture`, `fixture error` → 500, `fixture no sources`, `fixture timeout` → 504). Akun admin di server sungguhan dibuat dengan `python -m scripts.create_user <nama> --admin`.
2. `database/schema.sql` mendefinisikan `app_users`, `app_sessions`, `conversations`, `messages`, dan `corpus_rebuild_jobs`. Jalankan ulang `python -m scripts.init_database` untuk menambahkan tabel job ke database yang sudah ada.
3. Endpoint katalog memetakan `character_id`, `weapon_id`, dan `artifact_id` menjadi `id` untuk frontend.
4. Saat mengubah jenis senjata atau elemen di katalog, API menyimpan label dan kode GenshinDB yang sesuai.
5. Rekomendasi RAG berasal dari panduan Prydwen. `prydwen_documents.include_in_corpus` menyimpan pilihan admin, dan `parser_runs.is_current` menunjukkan hasil parser terbaru untuk setiap dokumen.
6. PostgreSQL menjaga referensi antara katalog, panduan, chunk, dan hasil parser. API mengembalikan `409` jika penghapusan melanggar foreign key.
7. **Generasi jawaban sudah ada**: `RAGPipeline.ask(message)` di `backend_db_parser/kb/generation.py` (lihat README bagian 5.5). Hasilnya `Answer` dengan `answer` dan `sources` yang sudah berbentuk `ChatResponse`. `mode = rule` untuk pesan aturan V1–V5, `mode = fallback` bila Groq gagal atau jawaban tidak lolos cek grounding. Endpoint `/chat` cukup memanggilnya dan menyimpan pesan; `503` bila DB, Ollama, atau `GROQ_API_KEY` tidak tersedia. Satu pertanyaan memakan sekitar 4–5 detik.
