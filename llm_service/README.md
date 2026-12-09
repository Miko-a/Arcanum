# Arcanum — `llm_service` (Anggota 1: LLM Generation, Grounding & Evaluation)

Modul RAG LLM menggunakan **Groq API (`qwen/qwen3.8-27b`)** dengan kontrak `RetrievedChunk` yang selaras dengan tabel PostgreSQL `document_chunks` (`backend_db_parser/database/schema.sql`).

## Komponen

- `src/schemas.py` — Skema Pydantic v2 (`StructuredRetrievalQuery`, `RetrievedChunk`, `GroundingReport`, `RAGResponse`).
- `src/groq_client.py` — Klien Groq REST API untuk **Stage 1 (Query Interpretation)** dan **Stage 2 (Answer Generation)**.
- `src/grounding.py` — Validasi pasca-generation (6 aturan grounding: item whitelist, citation, urutan ranking Prydwen, condition, anti-campur karakter) + `build_deterministic_fallback`.
- `src/retriever_fixture.py` — Interface `BaseRetriever` (siap diintegrasikan dengan ChromaDB/PostgreSQL Anggota 3) + `FixtureRetriever`.
- `src/rag_service.py` — Orchestrator end-to-end dengan 6 status (`success`, `insufficient_context`, `invalid_query`, `retrieval_failed`, `generation_failed`, `ungrounded`).
- `fixtures/retrieved_chunks.json` — Sample `document_chunks` dari data Prydwen (Raiden Shogun & Furina).
- `tests/test_llm_and_grounding.py` — 11 unit test deterministik (tanpa memanggil Groq API).
- `eval_groq.py` — Live evaluation runner untuk 10 skenario end-to-end dengan metrik evaluasi lengkap.

## Cara Menjalankan Unit Test (Offline / Tanpa API Key)

**Linux / macOS (`fish` / `bash`):**
```bash
cd /home/seannd/Code/RSBP/FP/Arcanum/llm_service
python3 -m unittest discover -s tests -v
```

**Windows (PowerShell):**
```powershell
cd Arcanum\llm_service
python -m unittest discover -s tests -v
```

## Cara Menjalankan Live Evaluation dengan Groq (`qwen/qwen3.8-27b`)

**Fish shell (Linux):**
```fish
cd /home/seannd/Code/RSBP/FP/Arcanum/llm_service
set -x GROQ_API_KEY "gsk_isi_api_key_groq_anda"
python3 eval_groq.py
```

**Windows (PowerShell):**
```powershell
cd Arcanum\llm_service
$env:GROQ_API_KEY = "gsk_isi_api_key_groq_anda"
python eval_groq.py
```
