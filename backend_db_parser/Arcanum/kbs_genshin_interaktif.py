"""Contoh KBS sederhana untuk Genshin Build Advisor.

Demo ini memperlihatkan tiga komponen:
1. Frame Base: menyimpan fakta karakter dan build dalam slot.
2. Rule Base: menyimpan aturan IF-THEN.
3. Inference Engine: mengevaluasi fakta terhadap aturan.

CATATAN DATA:
Data Nahida/Deepwood Memories di bawah hanya data demonstrasi untuk menunjukkan
mekanisme KBS. Ganti/validasi isinya dengan hasil ekstraksi proyek dari Prydwen
dan GenshinDB sebelum dipakai sebagai rekomendasi produksi.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable
import json


def normalize(value: Any) -> str:
    """Samakan format input seperti 'Off-field', 'off field', 'off_field'."""
    return str(value).strip().casefold().replace("-", "_").replace(" ", "_")


@dataclass
class Frame:
    """Representasi objek/konsep dengan slot dan nilai (filler)."""

    name: str
    slots: dict[str, Any]
    parent: Frame | None = None

    def get(self, slot: str, default: Any = None) -> Any:
        if slot in self.slots:
            return self.slots[slot]
        if self.parent is not None:
            return self.parent.get(slot, default)
        return default

    def to_dict(self) -> dict[str, Any]:
        values = self.parent.to_dict() if self.parent is not None else {}
        values.update(self.slots)
        return values


class KnowledgeBase:
    """Frame Base: menyimpan fakta karakter, build, dan label konteks."""

    def __init__(self) -> None:
        self.character_template = Frame(
            name="Character",
            slots={"entity_type": "character"},
        )
        self.build_template = Frame(
            name="BuildProfile",
            slots={
                "entity_type": "build_profile",
                "artifact_sets": [],
                "weapons": [],
                "main_stats": [],
                "sub_stats": [],
            },
        )

        # Contoh fakta karakter. Dalam sistem sebenarnya, fakta ini diisi dari
        # data yang sudah diekstrak/di-normalisasi dari GenshinDB.
        self.characters: dict[str, Frame] = {
            "nahida": Frame(
                name="Nahida",
                parent=self.character_template,
                slots={
                    "name": "Nahida",
                    "element": "Dendro",
                    "weapon_type": "Catalyst",
                    "rarity": 5,
                    "available_profiles": ["off_field"],
                    "sources": {
                        "element": "GenshinDB (data demo)",
                        "weapon_type": "GenshinDB (data demo)",
                        "rarity": "GenshinDB (data demo)",
                    },
                },
            )
        }

        # Contoh fakta build. Jangan anggap ini data build final/terbaru.
        self.build_profiles: dict[tuple[str, str], Frame] = {
            ("nahida", "off_field"): Frame(
                name="Nahida_OffField",
                parent=self.build_template,
                slots={
                    "character": "Nahida",
                    "profile": "off_field",
                    "artifact_sets": [
                        {
                            "name": "Deepwood Memories",
                            "source": "Prydwen (data demo)",
                            "note": "Contoh record untuk menguji alur inferensi.",
                        }
                    ],
                    # Sengaja kosong untuk mendemonstrasikan bahwa KBS tidak
                    # boleh mengarang fakta yang belum ada di basis pengetahuan.
                    "weapons": [],
                    "main_stats": [],
                    "sub_stats": [],
                },
            )
        }

        # BuildContext adalah label konteks, bukan permintaan untuk membangun
        # atau mencari komposisi anggota sebuah tim.
        self.context_catalog: dict[tuple[str, str], dict[str, str]] = {
            ("reaction_context", "hyperbloom"): {
                "label": "Hyperbloom",
                "source": "Prydwen (label konteks demo)",
            },
            ("reaction_context", "vape"): {
                "label": "Vape",
                "source": "Prydwen (label konteks demo)",
            },
            ("reaction_context", "melt"): {
                "label": "Melt",
                "source": "Prydwen (label konteks demo)",
            },
            ("reaction_context", "overload"): {
                "label": "Overload",
                "source": "Prydwen (label konteks demo)",
            },
            ("named_team_view", "durincole_team"): {
                "label": "Durincole Team",
                "source": "Prydwen (label konteks demo)",
            },
            ("named_team_view", "lunar_team"): {
                "label": "Lunar Team",
                "source": "Prydwen (label konteks demo)",
            },
        }

    def get_character(self, name: Any) -> Frame | None:
        return self.characters.get(normalize(name))

    def get_build_profile(self, character: Any, profile: Any) -> Frame | None:
        return self.build_profiles.get((normalize(character), normalize(profile)))

    def get_context(self, context_type: Any, value: Any) -> dict[str, str] | None:
        return self.context_catalog.get((normalize(context_type), normalize(value)))


@dataclass
class Rule:
    """Satu aturan IF-THEN."""

    rule_id: str
    description: str
    condition: Callable[[dict[str, Any]], bool]
    action: Callable[[dict[str, Any]], None]


class RuleBase:
    def __init__(self, rules: list[Rule]) -> None:
        self.rules = rules


class InferenceEngine:
    """Mengevaluasi Rule Base terhadap fakta di Frame Base."""

    def __init__(self, knowledge_base: KnowledgeBase) -> None:
        self.kb = knowledge_base
        self.rule_base = RuleBase(self._create_rules())

    @staticmethod
    def _create_rules() -> list[Rule]:
        def character_not_found(state: dict[str, Any]) -> bool:
            return state["character_frame"] is None

        def mark_character_not_found(state: dict[str, Any]) -> None:
            state["result"]["status"] = "character_not_found"
            state["result"]["message"] = (
                "Karakter tidak ditemukan di Knowledge Base. "
                "Periksa nama atau tambahkan datanya terlebih dahulu."
            )
            state["halt"] = True

        def character_found(state: dict[str, Any]) -> bool:
            return state["character_frame"] is not None

        def load_character_facts(state: dict[str, Any]) -> None:
            frame = state["character_frame"]
            state["result"]["character"] = {
                "name": frame.get("name"),
                "element": frame.get("element"),
                "weapon_type": frame.get("weapon_type"),
                "rarity": frame.get("rarity"),
                "sources": frame.get("sources", {}),
            }
            state["result"]["available_build_profiles"] = frame.get(
                "available_profiles", []
            )

        def profile_not_specified(state: dict[str, Any]) -> bool:
            return (
                not state["halt"]
                and state["character_frame"] is not None
                and not state["requested_profile"]
            )

        def explain_optional_profile(state: dict[str, Any]) -> None:
            state["result"]["status"] = "profile_not_specified"
            state["result"]["message"] = (
                "Build profile bersifat opsional. Karena belum dipilih, "
                "KBS hanya menampilkan fakta karakter dan profil yang tersedia; "
                "KBS tidak menebak satu build tertentu."
            )

        def profile_not_supported(state: dict[str, Any]) -> bool:
            if state["halt"] or state["character_frame"] is None:
                return False
            if not state["requested_profile"]:
                return False
            available = state["character_frame"].get("available_profiles", [])
            return state["requested_profile"] not in [normalize(x) for x in available]

        def reject_profile(state: dict[str, Any]) -> None:
            state["result"]["status"] = "profile_not_supported"
            state["result"]["message"] = (
                "Build profile tersebut tidak tercatat sebagai profil yang "
                "tersedia untuk karakter ini."
            )

        def profile_data_missing(state: dict[str, Any]) -> bool:
            return (
                not state["halt"]
                and bool(state["requested_profile"])
                and state["character_frame"] is not None
                and state["profile_frame"] is None
                and state["result"].get("status") != "profile_not_supported"
            )

        def report_missing_profile_data(state: dict[str, Any]) -> None:
            state["result"]["status"] = "build_data_not_found"
            state["result"]["message"] = (
                "Profil dikenali, tetapi detail build belum tersedia di Frame Base."
            )

        def profile_data_found(state: dict[str, Any]) -> bool:
            return (
                state["profile_frame"] is not None
                and not state["halt"]
                and state["result"].get("status") != "profile_not_supported"
            )

        def load_profile_facts(state: dict[str, Any]) -> None:
            frame = state["profile_frame"]
            fields = ["artifact_sets", "weapons", "main_stats", "sub_stats"]
            recommendations: dict[str, Any] = {}
            missing: list[str] = []

            for field in fields:
                value = frame.get(field, [])
                if value:
                    recommendations[field] = value
                else:
                    missing.append(field)

            state["result"]["build_profile"] = frame.get("profile")
            state["result"]["recommendations"] = recommendations
            state["result"]["missing_knowledge_fields"] = missing
            state["result"]["status"] = "partial" if missing else "ok"
            state["result"]["message"] = (
                "Rekomendasi berhasil diambil dari fakta yang tersedia. "
                "Bagian yang belum ada tidak akan dibuat-buat."
            )

        def context_supplied(state: dict[str, Any]) -> bool:
            return bool(state["requested_context"]) and not state["halt"]

        def process_context(state: dict[str, Any]) -> None:
            context = state["requested_context"]
            if not isinstance(context, dict):
                state["result"]["warnings"].append(
                    "Format build_context harus berupa objek dengan context_type dan value."
                )
                return

            context_type = context.get("context_type")
            value = context.get("value")
            if not context_type or not value:
                state["result"]["warnings"].append(
                    "build_context memerlukan context_type dan value."
                )
                return

            found = state["kb"].get_context(context_type, value)
            if found is None:
                state["result"]["warnings"].append(
                    "Label konteks tidak ditemukan di context catalog; "
                    "rekomendasi umum tidak diubah."
                )
                return

            context_type_normalized = normalize(context_type)
            state["result"]["build_context"] = {
                "context_type": context_type_normalized,
                "label": found["label"],
                "source": found["source"],
            }
            if context_type_normalized == "named_team_view":
                state["result"]["context_note"] = (
                    "Label ini diperlakukan sebagai named team view dari sumber. "
                    "KBS tidak mencari, menebak, atau mewajibkan anggota timnya."
                )
            else:
                state["result"]["context_note"] = (
                    "Reaction context dikenali sebagai konteks. "
                    "Rekomendasi khusus konteks hanya diberikan bila fakta "
                    "khusus konteks tersedia di Knowledge Base."
                )

        return [
            Rule("R01", "IF karakter tidak ditemukan THEN hentikan inferensi", character_not_found, mark_character_not_found),
            Rule("R02", "IF karakter ditemukan THEN muat fakta karakter", character_found, load_character_facts),
            Rule("R03", "IF build profile tidak diberikan THEN tampilkan profil tersedia", profile_not_specified, explain_optional_profile),
            Rule("R04", "IF build profile tidak didukung THEN beri status profile_not_supported", profile_not_supported, reject_profile),
            Rule("R05", "IF data profil build belum ada THEN beri status build_data_not_found", profile_data_missing, report_missing_profile_data),
            Rule("R06", "IF frame profil ditemukan THEN ambil fakta rekomendasi", profile_data_found, load_profile_facts),
            Rule("R07", "IF build context diberikan THEN validasi dan lampirkan konteks", context_supplied, process_context),
        ]

    def infer(self, request: dict[str, Any]) -> dict[str, Any]:
        character_frame = self.kb.get_character(request.get("character", ""))
        requested_profile = (
            normalize(request["build_profile"])
            if request.get("build_profile")
            else None
        )
        profile_frame = (
            self.kb.get_build_profile(request.get("character", ""), requested_profile)
            if requested_profile
            else None
        )

        state: dict[str, Any] = {
            "kb": self.kb,
            "character_frame": character_frame,
            "requested_profile": requested_profile,
            "profile_frame": profile_frame,
            "requested_context": request.get("build_context"),
            "halt": False,
            "result": {
                "status": "processing",
                "warnings": [],
            },
        }

        for rule in self.rule_base.rules:
            if rule.condition(state):
                rule.action(state)

        # Status processing berarti ada kondisi yang belum ditangani aturan.
        if state["result"]["status"] == "processing":
            state["result"]["status"] = "no_recommendation"
            state["result"]["message"] = "Belum ada aturan yang menghasilkan rekomendasi."

        return state["result"]


class GenshinBuildKBS:
    def __init__(self) -> None:
        self.knowledge_base = KnowledgeBase()
        self.inference_engine = InferenceEngine(self.knowledge_base)

    def query(self, request: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(request, dict):
            raise TypeError("Request harus berupa dictionary/JSON object.")
        if not request.get("character"):
            return {
                "status": "invalid_input",
                "message": "Field 'character' wajib diisi.",
            }
        return self.inference_engine.infer(request)


def ask_context() -> dict[str, str] | None:
    """Minta konteks opsional dari pengguna melalui terminal."""
    print("\nBuild Context (opsional):")
    print("  0. Tidak menggunakan konteks")
    print("  1. Reaction Context")
    print("  2. Named Team View")

    while True:
        choice = input("Pilih konteks [0/1/2] (default 0): ").strip() or "0"
        if choice == "0":
            return None
        if choice == "1":
            value = input("Masukkan reaction (Hyperbloom/Vape/Melt/Overload): ").strip()
            if not value:
                print("Reaction tidak boleh kosong. Ulangi.")
                continue
            return {"context_type": "reaction_context", "value": value}
        if choice == "2":
            value = input("Masukkan nama konteks tim (Durincole Team/Lunar Team): ").strip()
            if not value:
                print("Nama konteks tidak boleh kosong. Ulangi.")
                continue
            return {"context_type": "named_team_view", "value": value}
        print("Pilihan tidak valid. Masukkan 0, 1, atau 2.")


def print_result_summary(result: dict[str, Any]) -> None:
    """Tampilkan ringkasan hasil agar mudah dibaca saat belajar."""
    print("\n=== RINGKASAN HASIL KBS ===")
    print(f"Status  : {result.get('status', '-')}")
    print(f"Pesan   : {result.get('message', '-')}")

    character = result.get("character")
    if character:
        print("Karakter:")
        print(f"  Nama         : {character.get('name', '-')}")
        print(f"  Elemen       : {character.get('element', '-')}")
        print(f"  Jenis senjata: {character.get('weapon_type', '-')}")
        print(f"  Rarity       : {character.get('rarity', '-')}")

    if result.get("available_build_profiles"):
        print("Profil tersedia:", ", ".join(result["available_build_profiles"]))
    if result.get("build_profile"):
        print("Profil dipilih :", result["build_profile"])

    recommendations = result.get("recommendations", {})
    if recommendations:
        print("Rekomendasi:")
        for field, items in recommendations.items():
            print(f"  {field}:")
            for item in items:
                if isinstance(item, dict):
                    print(f"    - {item.get('name', item)}")
                    if item.get("source"):
                        print(f"      Sumber: {item['source']}")
                else:
                    print(f"    - {item}")

    missing = result.get("missing_knowledge_fields", [])
    if missing:
        print("Pengetahuan yang belum tersedia:", ", ".join(missing))

    context = result.get("build_context")
    if context:
        print(
            "Build context :",
            f"{context.get('context_type')} — {context.get('label')}"
        )
    if result.get("context_note"):
        print("Catatan konteks:", result["context_note"])

    warnings = result.get("warnings", [])
    for warning in warnings:
        print("Peringatan:", warning)


def run_interactive() -> None:
    """Jalankan KBS interaktif: input pengguna -> inferensi -> output."""
    kbs = GenshinBuildKBS()

    print("=" * 58)
    print("       GENSHIN BUILD ADVISOR — KBS INTERAKTIF")
    print("=" * 58)
    print("Mode belajar: Frame Base + Rule Base + Inference Engine")
    print("Data saat ini hanya data demonstrasi untuk Nahida.")
    print("Ketik 'q' pada input karakter untuk keluar.\n")

    while True:
        character = input("Masukkan nama karakter [contoh: Nahida]: ").strip()
        if character.casefold() in {"q", "quit", "exit"}:
            print("Program KBS selesai.")
            break
        if not character:
            print("Nama karakter wajib diisi.\n")
            continue

        character_frame = kbs.knowledge_base.get_character(character)
        if character_frame:
            available = character_frame.get("available_profiles", [])
            print("Profil yang tercatat:", ", ".join(available) if available else "belum ada")
        else:
            print("Karakter belum ada di Frame Base. KBS tetap akan memproses dan memberi status.")

        profile = input("Masukkan build profile [opsional, contoh: Off-field]: ").strip()
        context = ask_context()

        # Objek ini merepresentasikan JSON yang pada arsitektur lengkap
        # akan dibentuk oleh LLM Input Parser.
        user_request: dict[str, Any] = {"character": character}
        if profile:
            user_request["build_profile"] = profile
        if context is not None:
            user_request["build_context"] = context

        print("\n=== INPUT TERSTRUKTUR (SIMULASI OUTPUT LLM) ===")
        print(json.dumps(user_request, indent=2, ensure_ascii=False))

        answer = kbs.query(user_request)
        print("\n=== OUTPUT JSON DARI KBS ===")
        print(json.dumps(answer, indent=2, ensure_ascii=False))
        print_result_summary(answer)

        again = input("\nCoba input lain? [Y/n]: ").strip().casefold()
        if again in {"n", "no", "tidak", "t"}:
            print("Program KBS selesai.")
            break
        print("\n" + "-" * 58 + "\n")


if __name__ == "__main__":
    run_interactive()
