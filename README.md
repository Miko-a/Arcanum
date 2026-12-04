# Arcanum

**Arcanum** adalah sistem rekomendasi build karakter Genshin Impact berbasis pengetahuan (**Knowledge-Based System**) yang terintegrasi dengan **Groq LLM (`qwen/qwen3.8-27b`)** sebagai antarmuka bahasa alami untuk Final Project mata kuliah **EF234505 Rekayasa Sistem Berbasis Pengetahuan (ITS)**.

Pemain cukup bertanya dalam bahasa sehari-hari, misalnya:
> *"Saya ingin membuat build Raiden Shogun untuk Reaction DPS. Apa yang cocok?"*  
> *"kaeya bagus build untuk early game apa?"*  
> *"arlechino bagus build vape apa?"*

---

## Arsitektur Sistem

```text
Input pengguna
      ↓
Qwen3.8-27B melalui Groq API (Input Interpretation)
      ↓
Interpretasi input menjadi JSON (Pydantic v2)
      ↓
Validasi parameter (Genshin DB Catalog + Fuzzy Matching)
      ↓
Knowledge Base (SQLite + Knowledge Graph) + Rule Engine (CF + Frame Inheritance)
      ↓
Hasil inferensi + reasoning trace (`rule_trace`)
      ↓
Qwen3.8-27B melalui Groq API (Grounded Response Generation)
      ↓
Jawaban bahasa alami (+ verifikasi anti-halusinasi)
```

---

## Struktur

- `kbs_genshin_interaktif.py`: aplikasi interaktif utama.
- `kbs_advisor/main.py`: CLI dan orchestration backend (`User -> Groq LLM -> KBS -> DB -> Groq LLM -> User`).
- `kbs_advisor/src/`: knowledge representation, `paths.py`, rule engine, certainty factor, frame inheritance, schema validation, dan integrasi Groq.
- `kbs_advisor/data/`: SQLite knowledge base (`kbs.db`) dan knowledge graph (`knowledge_graph.json`).
- `kbs_advisor/tests/`: 24 unit test sistem (`unittest`).

---

## Menjalankan Aplikasi Interaktif Utama

Dari direktori `Arcanum`:
```bash
python3 kbs_genshin_interaktif.py
```
*(Di Windows PowerShell: `python kbs_genshin_interaktif.py`)*

---

## Struktur Repositori Detail

```text
Arcanum/
├── README.md
├── .gitignore
├── kbs_genshin_interaktif.py        # Prototipe interaktif awal
└── kbs_advisor/                     # Implementasi KBS + Groq LLM (Tahap 02)
    ├── main.py                      # CLI chatbot & single-query runner
    ├── README.md                    # Dokumentasi teknis detail modul
    ├── data/
    │   ├── kbs.db                   # SQLite Knowledge Base (10 karakter + katalog Genshin DB)
    │   └── knowledge_graph.json     # Knowledge Graph (135 nodes, 236 triples + Frame hierarchy)
    ├── src/
    │   ├── schemas.py               # Skema Pydantic v2 (ParsedQuery, InferenceResult, RuleStep)
    │   ├── kb_builder.py            # Compiler data Prydwen + Genshin DB -> SQLite & KG JSON
    │   ├── certainty_factor.py      # Perhitungan Certainty Factor (CF) gaya MYCIN
    │   ├── frames.py                # Frame-based inheritance (BaseBuildFrame -> Archetype -> Character)
    │   ├── rule_engine.py           # Rule Engine deterministik (R01-R09) + Fuzzy Matching + Multi-Role
    │   └── llm_groq.py              # Klien Groq REST API (qwen/qwen3.8-27b) + verify_grounding
    └── tests/
        └── test_kbs.py              # 24 unit test (unittest)
```

---

## Fitur Utama KBS (`kbs_advisor`)

- **Rule-Based Reasoning (`R01`–`R09`) + `rule_trace`**: setiap keputusan rekomendasi dapat ditelusuri langkah demi langkah.
- **Certainty Factor (CF)**: kombinasi CF gaya MYCIN untuk memberi skor keyakinan pada setiap artifact dan weapon.
- **Frame-Based Archetype Inheritance**: pewarisan slot dari `BaseBuildFrame` → `MainDPSFrame` / `ReactionDPSFrame` / `SupportFrame` / `GeneralFrame` → `CharacterFrame`.
- **Fuzzy Matching**: otomatis mengoreksi typo nama karakter/item (mis. `Arlechino` → `Arlecchino`, `Neuvilete` → `Neuvillette`).
- **Multi-Role Summary**: jika karakter multi-role (seperti Raiden Shogun atau Mavuika) ditanya tanpa menyebut role, sistem merangkum seluruh role yang tersedia.
- **Pemisahan Status Eksplisit**: membedakan `matched`, `constraint_not_met` (*belum memenuhi syarat*), `data_unavailable` (*karakter valid seperti Kaeya namun data build belum tersedia*), `invalid_character`, dan `out_of_scope`.
- **Anti-Hallucination Grounding**: `verify_grounding` memeriksa apakah jawaban LLM menyebut item di luar hasil inferensi KBS.

---

## Prasyarat

- **Python 3.10+**
- Dependensi Python: `requests`, `pydantic`
- **Groq API Key** (hanya diperlukan untuk mode live LLM; mode `--offline` bisa jalan tanpa API key)

---

## Cara Menjalankan di Windows (PowerShell)

### 1. Clone Repositori
```powershell
git clone -b feat223 https://github.com/Miko-a/Arcanum.git
cd Arcanum\kbs_advisor
```

### 2. Install Dependensi
```powershell
pip install requests pydantic
```

### 3. Jalankan 24 Unit Test
```powershell
python -m unittest discover -s tests -v
```

### 4. Mode Offline (Tanpa API Key — Rule Engine Only)
```powershell
python main.py --offline --show-trace --query "kaeya bagus build untuk early game apa?"
python main.py --offline --show-trace --query "arlechino bagus build vape apa?"
python main.py --offline --show-trace --query "raiden bagus build apa?"
```
*(Tambahkan `--no-stats` jika ingin menampilkan **artefak + senjata saja** tanpa Main Stats & Stat Priority.)*

### 5. Mode Live dengan Groq API (`qwen/qwen3.8-27b`)
Set API key di **PowerShell**:
```powershell
$env:GROQ_API_KEY = "gsk_isi_api_key_groq_anda"
```
*(Jika memakai **Command Prompt / CMD**, gunakan: `set GROQ_API_KEY=gsk_isi_api_key_groq_anda`)*

Lalu jalankan chatbot:
```powershell
# Single query dengan trace lengkap
python main.py --show-trace --query "raiden bagus build untuk early game apa?"

# Mode chatbot interaktif
python main.py --show-trace
```

> **Catatan Windows:** Jika perintah `python` tidak dikenali, ganti `python` dengan `py` (mis. `py main.py --show-trace`).

---

## Cara Menjalankan di Linux / macOS

### 1. Clone Repositori & Install Dependensi
```bash
git clone -b feat223 https://github.com/Miko-a/Arcanum.git
cd Arcanum/kbs_advisor
pip install requests pydantic
```

### 2. Jalankan 24 Unit Test
```bash
python3 -m unittest discover -s tests -v
```

### 3. Mode Offline (Tanpa API Key)
```bash
python3 main.py --offline --show-trace --query "raiden bagus build apa?"
```

### 4. Mode Live dengan Groq API (`qwen/qwen3.8-27b`)

**Fish shell:**
```fish
set -x GROQ_API_KEY "gsk_isi_api_key_groq_anda"
python3 main.py --show-trace
```

**Bash / Zsh:**
```bash
export GROQ_API_KEY="gsk_isi_api_key_groq_anda"
python3 main.py --show-trace
```
