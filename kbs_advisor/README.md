# Genshin Impact Character Build Advisor (RSBP Final Project — Opsi A)

Implementasi Tahap 02 (**Model & Build**) untuk Final Project mata kuliah **EF234505 Rekayasa Sistem Berbasis Pengetahuan** menggunakan alur:

```text
User -> Groq LLM (Input Interpretation) -> KBS Rule Engine (CF + Frame + Fuzzy) -> SQLite DB & KG -> Groq LLM (Grounded Response) -> User
```

## 1. Struktur Folder

- `src/schemas.py` — Skema Pydantic v2 (`ParsedQuery`, `UserConditions`, `RuleStep`, `InferenceResult`).
- `src/certainty_factor.py` — Perhitungan **Certainty Factor (CF)** gaya MYCIN (`combine_cf`, `score_artifact_cf`, `score_weapon_cf`).
- `src/frames.py` — Representasi **Frame-Based Inheritance** (`BaseBuildFrame -> MainDPSFrame / ReactionDPSFrame / SupportFrame / GeneralFrame -> CharacterFrame`).
- `src/kb_builder.py` — Mengkompilasi katalog Genshin DB (`item_catalog.json`) dan 10 panduan karakter Prydwen menjadi SQLite (`data/kbs.db`) serta Knowledge Graph formal (`data/knowledge_graph.json`) lengkap dengan relasi `inheritsFrom`.
- `src/rule_engine.py` — Rule Engine deterministik (`R01`–`R09`) dengan **Fuzzy Matching** (`difflib`), **Multi-Role Summary**, `rule_trace` eksplisit, serta pemisahan status `matched`, `constraint_not_met`, `data_unavailable`, `invalid_character`, dan `out_of_scope`.
- `src/llm_groq.py` — Klien Groq API (`qwen/qwen3.8-27b` via REST) untuk Input Interpretation + Grounded Response Generation + `verify_grounding` anti-halusinasi.
- `main.py` — Chatbot CLI interaktif dan single-query runner (mendukung `--offline`, `--show-trace`, `--no-stats`).
- `tests/test_kbs.py` — 24 unit test (`unittest`) untuk memverifikasi KB, CF, Frame inheritance, Fuzzy matching, Multi-Role Summary, Competency Questions, dan anti-halusinasi.

## 2. Daftar Aturan Inferensi (`KBSRuleEngine`)

1. `R01_SCOPE_CHECK` — Memastikan permintaan masih dalam cakupan KBS (bukan simulasi damage/scan inventory).
2. `R02_CATALOG_VALIDATION` — Mencocokkan karakter terhadap katalog resmi Genshin DB (exact, alias, substring, dan **fuzzy matching** untuk typo seperti `Arlechino -> Arlecchino`).
3. `R03_KB_COVERAGE` — Membedakan karakter valid yang belum punya data build di KB (mis. `Kaeya` -> `data_unavailable`) dari karakter fiktif (`invalid_character`).
4. `R04_PROFILE_RESOLUTION` & `R04C_ALL_ROLES_SUMMARY` — Mencocokkan `build_profile`, menyimpulkan `reaction_dps` dari `hyperbloom`, serta merangkum **seluruh role tersedia** jika karakter multi-role ditanya tanpa menyebut role spesifik.
5. `R05_TEAM_VIEW_SELECTION` — Memilih tabel weapon sesuai `team_archetype` (`Vape`, `Overload`, `Melt`, `Lunar Team`, `Durincole Team`).
6. `R06_CONDITIONAL_ARTIFACTS` — Mempromosikan artifact kondisional jika syarat terpenuhi dan menghitung skor **Certainty Factor (CF)**.
7. `R07_EARLY_GAME_F2P_PRIORITY` — Memprioritaskan senjata F2P/budget + placeholder artifact untuk `early_game`/`f2p_only` serta menghitung skor **CF**.
8. `R06B_FRAME_INHERITANCE` — Menyelesaikan pewarisan slot `CharacterFrame -> ArchetypeFrame -> BaseBuildFrame`.
9. `R08_ITEM_ELIGIBILITY_CHECK` — Memvalidasi kelayakan artifact/weapon tertentu (mendukung fuzzy matching nama item).
10. `R09_PACKAGE_AND_GROUNDING` — Mengemas `main_stats`, `stat_priority`, sumber Prydwen, dan daftar `allowed_item_names` untuk pemeriksaan anti-halusinasi LLM.

## 3. Cara Menjalankan (Shell `fish`)

Masuk ke folder proyek:
```fish
cd /home/seannd/Code/RSBP/FP/kbs_advisor
```

### Build Knowledge Base & Knowledge Graph
```fish
python3 -m src.kb_builder
```

### Jalankan 24 Unit Tests
```fish
python3 -m unittest discover -s tests -v
```

### Tes Pipeline Tanpa API (Offline Rule Engine)
```fish
python3 main.py --offline --show-trace --query "kaeya bagus build untuk early game apa?"
python3 main.py --offline --show-trace --query "arlechino bagus build vape apa?"
python3 main.py --offline --show-trace --query "raiden bagus build apa?"
python3 main.py --offline --no-stats --query "raiden bagus build apa?"
```

### Jalankan Chatbot dengan Groq (`qwen/qwen3.8-27b`)
```fish
set -x GROQ_API_KEY "isi_api_key_groq_anda"
python3 main.py --show-trace --query "raiden bagus build apa?"
python3 main.py --show-trace
```
