"""Deterministic Knowledge-Based System (KBS) Rule Engine over the SQLite Knowledge Base."""

from __future__ import annotations

import difflib
import json
import sqlite3
from pathlib import Path
from typing import Any, Optional

from .certainty_factor import score_artifact_cf, score_weapon_cf
from .frames import ARCHETYPE_REGISTRY, build_character_frame, profile_to_archetype_id
from .schemas import InferenceResult, ParsedQuery, RuleStep

CHARACTER_ALIASES = {
    "raiden": "Raiden Shogun",
    "ei": "Raiden Shogun",
    "shogun": "Raiden Shogun",
    "yae": "Yae Miko",
    "neuvi": "Neuvillette",
    "arle": "Arlecchino",
    "kazuha": "Kaedehara Kazuha",
    "kokomi": "Sangonomiya Kokomi",
    "ayaka": "Kamisato Ayaka",
    "ayato": "Kamisato Ayato",
    "sara": "Kujou Sara",
    "kuki": "Kuki Shinobu",
    "shinobu": "Kuki Shinobu",
    "itto": "Arataki Itto",
    "heizou": "Shikanoin Heizou",
    "childe": "Tartaglia",
}

PROFILE_SYNONYMS = {
    "main_dps": "main_dps",
    "main dps": "main_dps",
    "dps": "main_dps",
    "on_field": "main_dps",
    "on-field": "main_dps",
    "hypercarry": "main_dps",
    "reaction_dps": "reaction_dps",
    "reaction dps": "reaction_dps",
    "hyperbloom": "reaction_dps",
    "reaction": "reaction_dps",
    "em": "reaction_dps",
    "support": "support",
    "sub_dps": "support",
    "sub-dps": "support",
    "off_field": "support",
    "off-field": "support",
    "general": "general",
}

PROMOTABLE_TAGS = {
    "lunar",
    "burning",
    "sole_electro",
    "deepwood_covered",
    "sacrificial_jade",
    "non_multiplicative",
}

GATING_TAGS = {
    "lunar",
    "burning",
    "sole_electro",
    "deepwood_covered",
    "sacrificial_jade",
}


class KBSRuleEngine:
    """Evaluates structured queries against Genshin DB + Prydwen SQLite Knowledge Base."""

    def __init__(self, db_path: Path) -> None:
        if not db_path.is_file():
            raise FileNotFoundError(
                f"Knowledge Base SQLite file not found: {db_path}. Run kb_builder first."
            )
        self.db_path = db_path

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def get_catalog_snapshot(self) -> dict[str, list[str]]:
        """Return all catalog characters, artifact sets, and weapons for grounding verification."""
        with self._connect() as conn:
            chars = [r["name"] for r in conn.execute("SELECT name FROM catalog_characters")]
            arts = [r["name"] for r in conn.execute("SELECT name FROM catalog_artifacts")]
            weps = [r["name"] for r in conn.execute("SELECT name FROM catalog_weapons")]
        return {"characters": chars, "artifacts": arts, "weapons": weps}

    def _resolve_catalog_name(
        self,
        conn: sqlite3.Connection,
        table: str,
        raw_name: Optional[str],
        use_aliases: bool = False,
        fuzzy_cutoff: float = 0.75,
    ) -> tuple[Optional[str], str, float]:
        if not raw_name:
            return None, "none", 0.0
        cleaned = raw_name.strip()
        if not cleaned:
            return None, "none", 0.0

        match_method = "exact"
        if use_aliases and cleaned.lower() in CHARACTER_ALIASES:
            cleaned = CHARACTER_ALIASES[cleaned.lower()]
            match_method = "alias"

        row = conn.execute(
            f"SELECT name FROM {table} WHERE name_lower = ?", (cleaned.lower(),)
        ).fetchone()
        if row:
            return str(row["name"]), match_method, 1.0

        # Fallback substring match only when unambiguous and reasonably specific
        if len(cleaned) >= 4:
            rows = conn.execute(
                f"SELECT name FROM {table} WHERE name_lower LIKE ?", (f"%{cleaned.lower()}%",)
            ).fetchall()
            if len(rows) == 1:
                matched_name = str(rows[0]["name"])
                ratio = round(len(cleaned) / max(len(matched_name), 1), 3)
                return matched_name, "substring", ratio

        # Fuzzy matching for typos using difflib SequenceMatcher
        all_rows = conn.execute(f"SELECT name, name_lower FROM {table}").fetchall()
        lower_to_name = {str(r["name_lower"]): str(r["name"]) for r in all_rows}
        close = difflib.get_close_matches(
            cleaned.lower(), list(lower_to_name.keys()), n=1, cutoff=fuzzy_cutoff
        )
        if close:
            best_lower = close[0]
            ratio = round(
                difflib.SequenceMatcher(None, cleaned.lower(), best_lower).ratio(), 3
            )
            return lower_to_name[best_lower], "fuzzy", ratio

        return None, "none", 0.0

    def _active_condition_tags(self, query: ParsedQuery) -> set[str]:
        tags: set[str] = set()
        cond = query.conditions
        arch = (cond.team_archetype or "").strip().lower()
        if arch:
            if "lunar" in arch:
                tags.add("lunar")
            if "hyperbloom" in arch:
                tags.add("hyperbloom")
            if "aggravate" in arch:
                tags.add("aggravate")
            if "burning" in arch:
                tags.add("burning")
            if "non_multiplicative" in arch or "non-multiplicative" in arch:
                tags.add("non_multiplicative")
            elif any(k in arch for k in ("vape", "melt", "multiplicative")):
                tags.add("vape_melt")
        if cond.sole_electro:
            tags.add("sole_electro")
        if cond.other_holder_has_deepwood:
            tags.add("deepwood_covered")
        if cond.specific_weapon_query and "sacrificial jade" in cond.specific_weapon_query.lower():
            tags.add("sacrificial_jade")
        return tags

    def evaluate(self, query: ParsedQuery) -> InferenceResult:
        """Run deterministic rule pipeline R01-R09 and return InferenceResult with rule trace."""
        trace: list[RuleStep] = []

        # R01: Scope check
        if query.intent == "out_of_scope":
            trace.append(
                RuleStep(
                    rule_id="R01_SCOPE_CHECK",
                    description="Check whether request is within Genshin Build Advisor KBS scope",
                    outcome="fired",
                    detail="Permintaan berada di luar cakupan sistem (simulasi damage, optimasi inventory, atau topik non-build).",
                )
            )
            return InferenceResult(
                status="out_of_scope",
                notes=[
                    "Sistem hanya melayani rekomendasi artifact, weapon, main stats, dan stat priority berbasis Knowledge Base."
                ],
                rule_trace=trace,
            )
        trace.append(
            RuleStep(
                rule_id="R01_SCOPE_CHECK",
                description="Check whether request is within Genshin Build Advisor KBS scope",
                outcome="passed",
                detail=f"Intent '{query.intent}' berada dalam cakupan KBS.",
            )
        )

        with self._connect() as conn:
            # R02: Catalog validation (exact, alias, substring, or fuzzy match)
            canonical_char, char_match_method, char_match_score = self._resolve_catalog_name(
                conn, "catalog_characters", query.character, use_aliases=True
            )
            if not canonical_char:
                trace.append(
                    RuleStep(
                        rule_id="R02_CATALOG_VALIDATION",
                        description="Validate character against local Genshin DB catalog (with fuzzy matching)",
                        outcome="not_found",
                        detail=f"Karakter '{query.character}' tidak ditemukan pada katalog Genshin DB.",
                    )
                )
                return InferenceResult(
                    status="invalid_character",
                    character=query.character,
                    notes=[
                        f"Karakter '{query.character or '-'}' tidak dikenali di katalog Genshin DB."
                    ],
                    rule_trace=trace,
                )

            fuzzy_match_info: Optional[dict[str, Any]] = None
            r02_outcome = "passed"
            r02_detail = f"Karakter '{canonical_char}' tervalidasi di katalog Genshin DB."
            if char_match_method == "fuzzy":
                fuzzy_match_info = {
                    "input": query.character,
                    "matched": canonical_char,
                    "score": char_match_score,
                }
                r02_outcome = "fired"
                r02_detail = (
                    f"Fuzzy match mengoreksi '{query.character}' -> '{canonical_char}' "
                    f"(skor kemiripan {char_match_score})."
                )

            trace.append(
                RuleStep(
                    rule_id="R02_CATALOG_VALIDATION",
                    description="Validate character against local Genshin DB catalog (with fuzzy matching)",
                    outcome=r02_outcome,
                    detail=r02_detail,
                )
            )

            # R03: KB coverage check
            char_row = conn.execute(
                "SELECT * FROM characters WHERE name = ?", (canonical_char,)
            ).fetchone()
            if not char_row:
                trace.append(
                    RuleStep(
                        rule_id="R03_KB_COVERAGE",
                        description="Check whether build guide exists in Prydwen Knowledge Base",
                        outcome="not_found",
                        detail=(
                            f"Karakter '{canonical_char}' valid di Genshin DB, namun panduan build-nya "
                            "belum tersedia pada Knowledge Base Prydwen saat ini."
                        ),
                    )
                )
                unavail_notes = [
                    f"{canonical_char} adalah karakter valid di Genshin DB, tetapi data build-nya belum tersedia di Knowledge Base."
                ]
                if fuzzy_match_info:
                    unavail_notes.insert(
                        0,
                        f"Koreksi typo (fuzzy match): '{fuzzy_match_info['input']}' -> '{canonical_char}' (skor {char_match_score}).",
                    )
                return InferenceResult(
                    status="data_unavailable",
                    character=canonical_char,
                    notes=unavail_notes,
                    rule_trace=trace,
                    fuzzy_match=fuzzy_match_info,
                )

            trace.append(
                RuleStep(
                    rule_id="R03_KB_COVERAGE",
                    description="Check whether build guide exists in Prydwen Knowledge Base",
                    outcome="passed",
                    detail=f"Data build '{canonical_char}' ditemukan di Knowledge Base.",
                )
            )

            # R04: Profile resolution
            profile_rows = conn.execute(
                "SELECT profile_key, source_label FROM build_profiles WHERE character_name = ? ORDER BY id",
                (canonical_char,),
            ).fetchall()
            available_profiles = [str(r["profile_key"]) for r in profile_rows]
            notes: list[str] = []
            if fuzzy_match_info:
                notes.append(
                    f"Koreksi typo (fuzzy match): '{fuzzy_match_info['input']}' -> '{canonical_char}' (skor {char_match_score})."
                )

            req_raw = (query.build_profile or "").strip().lower()
            req_norm = PROFILE_SYNONYMS.get(req_raw, req_raw) if req_raw else None
            resolved_profile: Optional[str] = None
            inferred_from_reaction = False

            if available_profiles == ["general"]:
                resolved_profile = "general"
                if req_norm and req_norm != "general":
                    notes.append(
                        f"Prydwen menyatukan rekomendasi {canonical_char} pada profil 'general' (tidak dipisah ke '{req_norm}')."
                    )
                trace.append(
                    RuleStep(
                        rule_id="R04_PROFILE_RESOLUTION",
                        description="Resolve requested build profile against available character profiles",
                        outcome="passed",
                        detail=f"Menggunakan profil tunggal 'general' untuk {canonical_char}.",
                    )
                )
            elif req_norm and req_norm in available_profiles:
                resolved_profile = req_norm
                trace.append(
                    RuleStep(
                        rule_id="R04_PROFILE_RESOLUTION",
                        description="Resolve requested build profile against available character profiles",
                        outcome="passed",
                        detail=f"Profil '{resolved_profile}' cocok dengan profil tersedia {available_profiles}.",
                    )
                )
            elif req_norm is None:
                arch = (query.conditions.team_archetype or "").lower()
                if "hyperbloom" in arch and "reaction_dps" in available_profiles:
                    resolved_profile = "reaction_dps"
                    inferred_from_reaction = True
                    trace.append(
                        RuleStep(
                            rule_id="R04B_INFER_PROFILE_FROM_REACTION",
                            description="Infer build profile from team reaction archetype when profile is omitted",
                            outcome="fired",
                            detail="Archetype 'hyperbloom' memicu pemilihan profil 'reaction_dps'.",
                        )
                    )
                else:
                    resolved_profile = (
                        "main_dps" if "main_dps" in available_profiles else available_profiles[0]
                    )
                    notes.append(
                        f"Profil build tidak disebutkan; sistem memakai profil default '{resolved_profile}'. "
                        f"Profil lain yang tersedia: {', '.join(available_profiles)}."
                    )
                    trace.append(
                        RuleStep(
                            rule_id="R04_PROFILE_RESOLUTION",
                            description="Resolve requested build profile against available character profiles",
                            outcome="fired",
                            detail=(
                                f"Profil default '{resolved_profile}' dipilih karena input tidak menyebut role spesifik; "
                                f"tersedia {available_profiles}."
                            ),
                        )
                    )
            else:
                trace.append(
                    RuleStep(
                        rule_id="R04_PROFILE_RESOLUTION",
                        description="Resolve requested build profile against available character profiles",
                        outcome="not_met",
                        detail=(
                            f"Profil '{req_norm}' tidak tersedia untuk {canonical_char}; "
                            f"profil valid: {available_profiles}."
                        ),
                    )
                )
                return InferenceResult(
                    status="constraint_not_met",
                    character=canonical_char,
                    available_profiles=available_profiles,
                    notes=[
                        f"{canonical_char} tidak memiliki profil '{req_norm}' di KB. Pilih salah satu: {', '.join(available_profiles)}."
                    ],
                    source={
                        "site": char_row["source_site"],
                        "page_title": char_row["page_title"],
                        "url": char_row["source_url"],
                        "last_updated": char_row["last_updated"],
                    },
                    rule_trace=trace,
                )

            # R04C: Multi-Role Summary when user omitted specific role and character has >1 role
            all_roles_summary: list[dict[str, Any]] = []
            if req_norm is None and len(available_profiles) > 1 and not inferred_from_reaction:
                for prof_key in available_profiles:
                    prof_arts = conn.execute(
                        """
                        SELECT artifact_name, classification, rank_order, catalog_match, condition_tags_json, reason
                        FROM artifact_recommendations
                        WHERE character_name = ? AND profile_key = ?
                        ORDER BY rank_order
                        """,
                        (canonical_char, prof_key),
                    ).fetchall()
                    archetype_id = profile_to_archetype_id(prof_key)
                    arch_slots = ARCHETYPE_REGISTRY[archetype_id].slots
                    summary_arts: list[dict[str, Any]] = []
                    for r in prof_arts:
                        r_tags = json.loads(r["condition_tags_json"] or "[]")
                        r_cf = score_artifact_cf(
                            classification=r["classification"],
                            catalog_match=bool(r["catalog_match"]),
                            promoted_by_condition=False,
                            has_unmet_gating_condition=any(t in GATING_TAGS for t in r_tags),
                            is_budget_mode=False,
                        )
                        summary_arts.append(
                            {
                                "name": r["artifact_name"],
                                "classification": r["classification"],
                                "reason": r["reason"],
                                "certainty_factor": r_cf["certainty_factor"],
                                "cf_label": r_cf["cf_label"],
                            }
                        )
                    all_roles_summary.append(
                        {
                            "profile_key": prof_key,
                            "archetype_frame": archetype_id,
                            "role_label": arch_slots.get("role_label", prof_key),
                            "gameplay_focus": arch_slots.get("gameplay_focus", ""),
                            "artifacts": summary_arts,
                        }
                    )
                trace.append(
                    RuleStep(
                        rule_id="R04C_ALL_ROLES_SUMMARY",
                        description="Summarize all available build roles when user omits specific role",
                        outcome="fired",
                        detail=f"Menyusun ringkasan {len(all_roles_summary)} role untuk {canonical_char}: {available_profiles}.",
                    )
                )

            # R05: Team view selection for weapons
            view_rows = conn.execute(
                "SELECT DISTINCT team_view FROM weapon_recommendations WHERE character_name = ?",
                (canonical_char,),
            ).fetchall()
            raw_views = [r["team_view"] for r in view_rows]
            available_team_views = [v for v in raw_views if v is not None]

            selected_team_view: Optional[str] = raw_views[0] if raw_views else None
            arch = (query.conditions.team_archetype or "").strip().lower()
            if arch and available_team_views:
                matched_view = next(
                    (v for v in available_team_views if arch in v.lower() or v.lower() in arch),
                    None,
                )
                if matched_view:
                    selected_team_view = matched_view
                    trace.append(
                        RuleStep(
                            rule_id="R05_TEAM_VIEW_SELECTION",
                            description="Select weapon ranking table matching requested team archetype",
                            outcome="fired",
                            detail=f"Memilih tabel weapon '{selected_team_view}' sesuai kondisi tim '{arch}'.",
                        )
                    )
                else:
                    trace.append(
                        RuleStep(
                            rule_id="R05_TEAM_VIEW_SELECTION",
                            description="Select weapon ranking table matching requested team archetype",
                            outcome="skipped",
                            detail=(
                                f"Tidak ada tabel khusus untuk '{arch}'; memakai default '{selected_team_view}'. "
                                f"Tabel tersedia: {available_team_views}."
                            ),
                        )
                    )
            else:
                trace.append(
                    RuleStep(
                        rule_id="R05_TEAM_VIEW_SELECTION",
                        description="Select weapon ranking table matching requested team archetype",
                        outcome="passed",
                        detail=f"Memakai tabel weapon '{selected_team_view or 'General'}'.",
                    )
                )

            is_budget_mode = (
                query.conditions.game_stage == "early_game" or query.conditions.f2p_only
            )

            # R06: Conditional Artifact Reasoning + Certainty Factor
            art_rows = conn.execute(
                """
                SELECT * FROM artifact_recommendations
                WHERE character_name = ? AND profile_key = ?
                ORDER BY rank_order
                """,
                (canonical_char, resolved_profile),
            ).fetchall()

            active_tags = self._active_condition_tags(query)
            primary_artifacts: list[dict[str, Any]] = []
            alternative_artifacts: list[dict[str, Any]] = []
            placeholder_artifacts: list[dict[str, Any]] = []
            promoted_names: list[str] = []

            for row in art_rows:
                conds = json.loads(row["conditions_json"] or "[]")
                tags = json.loads(row["condition_tags_json"] or "[]")
                matched_promo_tags = [t for t in tags if t in active_tags and t in PROMOTABLE_TAGS]
                promoted = row["classification"] == "alternative" and bool(matched_promo_tags)
                has_unmet_gating = any(t in GATING_TAGS and t not in active_tags for t in tags)

                cf_info = score_artifact_cf(
                    classification=row["classification"],
                    catalog_match=bool(row["catalog_match"]),
                    promoted_by_condition=promoted,
                    has_unmet_gating_condition=has_unmet_gating,
                    is_budget_mode=is_budget_mode,
                )

                art_dict = {
                    "name": row["artifact_name"],
                    "classification": row["classification"],
                    "rank_order": row["rank_order"],
                    "reason": row["reason"],
                    "conditions": conds,
                    "condition_tags": tags,
                    "catalog_match": bool(row["catalog_match"]),
                    "catalog_status": row["catalog_status"],
                    "promoted_by_condition": promoted,
                    **cf_info,
                }
                if promoted:
                    art_dict["matched_conditions"] = matched_promo_tags
                    primary_artifacts.append(art_dict)
                    promoted_names.append(f"{row['artifact_name']} ({', '.join(matched_promo_tags)})")
                elif row["classification"] == "primary":
                    primary_artifacts.append(art_dict)
                elif row["classification"] == "placeholder":
                    placeholder_artifacts.append(art_dict)
                else:
                    alternative_artifacts.append(art_dict)

            primary_artifacts.sort(key=lambda a: (-a["certainty_factor"], a["rank_order"]))
            alternative_artifacts.sort(key=lambda a: (-a["certainty_factor"], a["rank_order"]))
            placeholder_artifacts.sort(key=lambda a: (-a["certainty_factor"], a["rank_order"]))

            if promoted_names:
                trace.append(
                    RuleStep(
                        rule_id="R06_CONDITIONAL_ARTIFACTS",
                        description="Promote conditional artifact sets and compute Certainty Factor (CF)",
                        outcome="fired",
                        detail=f"Mempromosikan artifact kondisional ke utama: {', '.join(promoted_names)}.",
                    )
                )
            else:
                trace.append(
                    RuleStep(
                        rule_id="R06_CONDITIONAL_ARTIFACTS",
                        description="Promote conditional artifact sets and compute Certainty Factor (CF)",
                        outcome="passed",
                        detail="Skor Certainty Factor (CF) dihitung; mempertahankan urutan utama Prydwen.",
                    )
                )

            # R07: Early-game / F2P Weapon Prioritization + Certainty Factor
            if selected_team_view is None:
                wep_rows = conn.execute(
                    """
                    SELECT * FROM weapon_recommendations
                    WHERE character_name = ? AND team_view IS NULL
                    ORDER BY rank_order
                    """,
                    (canonical_char,),
                ).fetchall()
            else:
                wep_rows = conn.execute(
                    """
                    SELECT * FROM weapon_recommendations
                    WHERE character_name = ? AND team_view = ?
                    ORDER BY rank_order
                    """,
                    (canonical_char, selected_team_view),
                ).fetchall()

            team_view_matched = bool(
                arch
                and selected_team_view
                and (arch in selected_team_view.lower() or selected_team_view.lower() in arch)
            )
            all_weapons: list[dict[str, Any]] = []
            for r in wep_rows:
                w_budget = bool(r["is_budget_friendly"])
                w_cf = score_weapon_cf(
                    rank_order=r["rank_order"],
                    catalog_match=bool(r["catalog_match"]),
                    team_view_matched=team_view_matched,
                    is_budget_mode=is_budget_mode,
                    is_budget_friendly=w_budget,
                )
                all_weapons.append(
                    {
                        "name": r["weapon_name"],
                        "refinement": r["refinement"],
                        "rank_order": r["rank_order"],
                        "team_percent": r["team_percent"],
                        "solo_percent": r["solo_percent"],
                        "notes": r["notes"],
                        "is_budget_friendly": w_budget,
                        "catalog_match": bool(r["catalog_match"]),
                        **w_cf,
                    }
                )

            if is_budget_mode:
                budget_weapons = sorted(
                    (w for w in all_weapons if w["is_budget_friendly"]),
                    key=lambda w: (-w["certainty_factor"], w["rank_order"]),
                )
                non_budget = sorted(
                    (w for w in all_weapons if not w["is_budget_friendly"]),
                    key=lambda w: (-w["certainty_factor"], w["rank_order"]),
                )
                if budget_weapons:
                    primary_weapons = budget_weapons[:4]
                    alternative_weapons = non_budget[:4]
                else:
                    primary_weapons = all_weapons[:3]
                    alternative_weapons = all_weapons[3:8]
                if placeholder_artifacts:
                    notes.append(
                        f"Untuk fase early-game, opsi transisi '{placeholder_artifacts[0]['name']}' "
                        "dapat dipakai sebelum farming 4-piece set utama."
                    )
                notes.append(
                    "Mode early-game/F2P aktif: senjata 3-4 bintang/craftable/F2P diprioritaskan di atas senjata 5 bintang."
                )
                trace.append(
                    RuleStep(
                        rule_id="R07_EARLY_GAME_F2P_PRIORITY",
                        description="Prioritize F2P/budget weapons, compute CF, and surface placeholder artifacts",
                        outcome="fired",
                        detail=f"Memprioritaskan {len(primary_weapons)} senjata F2P/budget berdasarkan CF.",
                    )
                )
            else:
                all_weapons.sort(key=lambda w: (-w["certainty_factor"], w["rank_order"]))
                primary_weapons = all_weapons[:3]
                alternative_weapons = all_weapons[3:8]
                trace.append(
                    RuleStep(
                        rule_id="R07_EARLY_GAME_F2P_PRIORITY",
                        description="Prioritize F2P/budget weapons, compute CF, and surface placeholder artifacts",
                        outcome="skipped",
                        detail="Urutan standar berdasarkan ranking performa & Certainty Factor (CF) Prydwen.",
                    )
                )

            # R06B: Frame-based archetype inheritance
            main_stats_obj = json.loads(char_row["main_stats_json"] or "{}")
            stat_prio_obj = json.loads(char_row["stat_priority_json"] or "{}")
            char_slots: dict[str, Any] = {
                "character_name": canonical_char,
                "resolved_profile": resolved_profile,
                "team_view": selected_team_view or "General",
                "recommended_primary_artifact": primary_artifacts[0]["name"] if primary_artifacts else None,
                "recommended_primary_weapon": primary_weapons[0]["name"] if primary_weapons else None,
                "source_url": char_row["source_url"],
            }
            if stat_prio_obj.get("expression"):
                char_slots["default_stat_focus"] = stat_prio_obj["expression"]
            frame_context = build_character_frame(canonical_char, resolved_profile, char_slots)
            trace.append(
                RuleStep(
                    rule_id="R06B_FRAME_INHERITANCE",
                    description="Resolve Frame-based slot inheritance from ArchetypeFrame to CharacterFrame",
                    outcome="passed",
                    detail=" -> ".join(frame_context["inheritance_chain"]),
                )
            )

            # R08: Specific Item Eligibility Verification
            eligibility_verdict: Optional[dict[str, Any]] = None
            queried_valid_items: list[str] = []
            final_status = "matched"

            if query.intent == "check_item_eligibility":
                art_query = query.conditions.specific_artifact_query
                wep_query = query.conditions.specific_weapon_query
                if art_query:
                    cat_art, _, _ = self._resolve_catalog_name(conn, "catalog_artifacts", art_query)
                    if not cat_art:
                        trace.append(
                            RuleStep(
                                rule_id="R08_ITEM_ELIGIBILITY_CHECK",
                                description="Verify whether queried artifact/weapon satisfies character profile and conditions",
                                outcome="not_found",
                                detail=f"Artifact '{art_query}' tidak ditemukan di katalog Genshin DB.",
                            )
                        )
                        return InferenceResult(
                            status="data_unavailable",
                            character=canonical_char,
                            resolved_profile=resolved_profile,
                            notes=[f"Artifact '{art_query}' tidak terdaftar di katalog Genshin DB."],
                            rule_trace=trace,
                        )
                    queried_valid_items.append(cat_art)
                    in_profile = next(
                        (
                            a
                            for a in (*primary_artifacts, *alternative_artifacts, *placeholder_artifacts)
                            if a["name"].lower() == cat_art.lower()
                        ),
                        None,
                    )
                    if not in_profile:
                        other_rows = conn.execute(
                            """
                            SELECT profile_key FROM artifact_recommendations
                            WHERE character_name = ? AND lower(artifact_name) = ?
                            """,
                            (canonical_char, cat_art.lower()),
                        ).fetchall()
                        other_profiles = [r["profile_key"] for r in other_rows]
                        if other_profiles:
                            reason = (
                                f"Artifact '{cat_art}' tidak direkomendasikan untuk profil '{resolved_profile}', "
                                f"melainkan untuk profil {', '.join(other_profiles)}."
                            )
                        else:
                            reason = (
                                f"Artifact '{cat_art}' tidak termasuk rekomendasi {canonical_char} "
                                f"pada profil '{resolved_profile}' di Knowledge Base."
                            )
                        eligibility_verdict = {
                            "eligible": False,
                            "item_type": "artifact",
                            "item": cat_art,
                            "reason": reason,
                        }
                        final_status = "constraint_not_met"
                        trace.append(
                            RuleStep(
                                rule_id="R08_ITEM_ELIGIBILITY_CHECK",
                                description="Verify whether queried artifact/weapon satisfies character profile and conditions",
                                outcome="not_met",
                                detail=reason,
                            )
                        )
                    else:
                        required_gates = [t for t in in_profile["condition_tags"] if t in GATING_TAGS]
                        missing = [t for t in required_gates if t not in active_tags]
                        if missing:
                            reason = (
                                f"Artifact '{cat_art}' memerlukan kondisi khusus {missing} "
                                f"yang belum terpenuhi pada query pengguna."
                            )
                            eligibility_verdict = {
                                "eligible": False,
                                "item_type": "artifact",
                                "item": cat_art,
                                "missing_conditions": missing,
                                "reason": reason,
                            }
                            final_status = "constraint_not_met"
                            trace.append(
                                RuleStep(
                                    rule_id="R08_ITEM_ELIGIBILITY_CHECK",
                                    description="Verify whether queried artifact/weapon satisfies character profile and conditions",
                                    outcome="not_met",
                                    detail=reason,
                                )
                            )
                        else:
                            reason = (
                                f"Artifact '{cat_art}' memenuhi syarat untuk {canonical_char} ({resolved_profile})."
                            )
                            eligibility_verdict = {
                                "eligible": True,
                                "item_type": "artifact",
                                "item": cat_art,
                                "reason": reason,
                            }
                            trace.append(
                                RuleStep(
                                    rule_id="R08_ITEM_ELIGIBILITY_CHECK",
                                    description="Verify whether queried artifact/weapon satisfies character profile and conditions",
                                    outcome="passed",
                                    detail=reason,
                                )
                            )
                elif wep_query:
                    cat_wep, _, _ = self._resolve_catalog_name(conn, "catalog_weapons", wep_query)
                    if not cat_wep:
                        trace.append(
                            RuleStep(
                                rule_id="R08_ITEM_ELIGIBILITY_CHECK",
                                description="Verify whether queried artifact/weapon satisfies character profile and conditions",
                                outcome="not_found",
                                detail=f"Weapon '{wep_query}' tidak ditemukan di katalog Genshin DB.",
                            )
                        )
                        return InferenceResult(
                            status="data_unavailable",
                            character=canonical_char,
                            resolved_profile=resolved_profile,
                            notes=[f"Weapon '{wep_query}' tidak terdaftar di katalog Genshin DB."],
                            rule_trace=trace,
                        )
                    queried_valid_items.append(cat_wep)
                    in_weps = next(
                        (w for w in all_weapons if w["name"].lower() == cat_wep.lower()), None
                    )
                    if not in_weps:
                        reason = (
                            f"Weapon '{cat_wep}' tidak termasuk daftar rekomendasi {canonical_char} "
                            f"pada tabel '{selected_team_view or 'General'}'."
                        )
                        eligibility_verdict = {
                            "eligible": False,
                            "item_type": "weapon",
                            "item": cat_wep,
                            "reason": reason,
                        }
                        final_status = "constraint_not_met"
                        trace.append(
                            RuleStep(
                                rule_id="R08_ITEM_ELIGIBILITY_CHECK",
                                description="Verify whether queried artifact/weapon satisfies character profile and conditions",
                                outcome="not_met",
                                detail=reason,
                            )
                        )
                    else:
                        reason = f"Weapon '{cat_wep}' direkomendasikan pada peringkat #{in_weps['rank_order']}."
                        eligibility_verdict = {
                            "eligible": True,
                            "item_type": "weapon",
                            "item": cat_wep,
                            "reason": reason,
                        }
                        trace.append(
                            RuleStep(
                                rule_id="R08_ITEM_ELIGIBILITY_CHECK",
                                description="Verify whether queried artifact/weapon satisfies character profile and conditions",
                                outcome="passed",
                                detail=reason,
                            )
                        )

            # R09: Package result & compute allowed item whitelist for grounding
            allowed_names = sorted(
                {
                    *(a["name"] for a in primary_artifacts),
                    *(a["name"] for a in alternative_artifacts),
                    *(a["name"] for a in placeholder_artifacts),
                    *(w["name"] for w in primary_weapons),
                    *(w["name"] for w in alternative_weapons),
                    *(a["name"] for role in all_roles_summary for a in role["artifacts"]),
                    *queried_valid_items,
                }
            )
            trace.append(
                RuleStep(
                    rule_id="R09_PACKAGE_AND_GROUNDING",
                    description="Package main stats, stat priority, source attribution, and item whitelist",
                    outcome="passed",
                    detail=f"Menyusun {len(allowed_names)} item terverifikasi untuk grounding LLM.",
                )
            )

            return InferenceResult(
                status=final_status,
                character=canonical_char,
                resolved_profile=resolved_profile,
                available_profiles=available_profiles,
                selected_team_view=selected_team_view,
                available_team_views=available_team_views,
                primary_artifacts=primary_artifacts,
                alternative_artifacts=alternative_artifacts,
                placeholder_artifacts=placeholder_artifacts,
                primary_weapons=primary_weapons,
                alternative_weapons=alternative_weapons,
                main_stats=main_stats_obj,
                stat_priority=stat_prio_obj,
                eligibility_verdict=eligibility_verdict,
                notes=notes,
                source={
                    "site": char_row["source_site"],
                    "page_title": char_row["page_title"],
                    "url": char_row["source_url"],
                    "last_updated": char_row["last_updated"],
                },
                rule_trace=trace,
                allowed_item_names=allowed_names,
                fuzzy_match=fuzzy_match_info,
                frame_context=frame_context,
                all_roles_summary=all_roles_summary,
            )
