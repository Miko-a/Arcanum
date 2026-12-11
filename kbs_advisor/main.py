"""CLI entrypoint for Genshin Impact Character Build Advisor (User -> LLM -> KBS -> DB -> LLM -> User)."""

from __future__ import annotations

import argparse
import difflib
import json
import re
from pathlib import Path

from src.kb_builder import build_kb
from src.llm_groq import DEFAULT_GROQ_MODEL, GroqAdvisorLLM, verify_grounding
from src.rule_engine import CHARACTER_ALIASES, KBSRuleEngine
from src.schemas import InferenceResult, ParsedQuery, UserConditions


def _offline_interpret(
    user_text: str,
    catalog_chars: list[str],
    catalog_arts: list[str],
    catalog_weps: list[str],
) -> ParsedQuery:
    """Deterministic fallback parser for --offline mode (no Groq API call)."""
    lower = user_text.lower()

    # Character detection (catalog names longest-first, then aliases)
    character: str | None = None
    for cname in sorted(catalog_chars, key=len, reverse=True):
        if re.search(rf"(?<![a-z0-9]){re.escape(cname.lower())}(?![a-z0-9])", lower):
            character = cname
            break
    if not character:
        for alias, target in sorted(CHARACTER_ALIASES.items(), key=lambda kv: len(kv[0]), reverse=True):
            if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", lower):
                character = target
                break

    # Fuzzy fallback across single tokens / 2-word pairs before assuming unknown name
    if not character:
        tokens = re.findall(r"[a-zA-Z]+", user_text)
        stopwords = {
            "build", "untuk", "early", "game", "apa", "bagus", "yang", "buat",
            "rekomendasi", "artifact", "weapon", "senjata", "dan", "untuknya",
            "main", "dps", "support", "reaction", "tolong", "carikan", "apakah",
            "bolehkah", "pakai", "f2p", "saya", "mau", "ingin", "vape", "melt",
            "overload", "lunar", "hyperbloom", "tim", "team",
        }
        unknowns = [t for t in tokens if t.lower() not in stopwords]
        lower_chars = {c.lower(): c for c in catalog_chars}
        candidates = list(unknowns) + [
            f"{unknowns[i]} {unknowns[i + 1]}" for i in range(len(unknowns) - 1)
        ]
        for cand in candidates:
            if difflib.get_close_matches(cand.lower(), list(lower_chars.keys()), n=1, cutoff=0.75):
                character = cand
                break
        if not character and unknowns:
            character = unknowns[0]

    build_profile: str | None = None
    if any(k in lower for k in ("reaction dps", "reaction_dps", "hyperbloom")):
        build_profile = "reaction_dps"
    elif any(k in lower for k in ("main dps", "main_dps", "hypercarry")):
        build_profile = "main_dps"
    elif "support" in lower or "off-field" in lower:
        build_profile = "support"

    team_archetype: str | None = None
    for arch in ("lunar", "durincole", "overload", "vape", "melt", "hyperbloom", "aggravate", "burning"):
        if arch in lower:
            team_archetype = arch
            break

    game_stage = "early_game" if any(k in lower for k in ("early game", "early-game", "pemula")) else None
    f2p_only = "f2p" in lower or "gratisan" in lower

    spec_art: str | None = None
    for aname in sorted(catalog_arts, key=len, reverse=True):
        if aname.lower() in lower:
            spec_art = aname
            break

    spec_wep: str | None = None
    for wname in sorted(catalog_weps, key=len, reverse=True):
        if len(wname) >= 5 and wname.lower() in lower:
            spec_wep = wname
            break

    intent = "build_recommendation"
    if any(k in lower for k in ("bolehkah", "cocok", "syarat", "eligible")) and (spec_art or spec_wep):
        intent = "check_item_eligibility"
    elif any(k in lower for k in ("hitung damage", "rasio crit", "inventory", "simulasi rotasi")):
        intent = "out_of_scope"

    return ParsedQuery(
        character=character,
        build_profile=build_profile,
        conditions=UserConditions(
            team_archetype=team_archetype,
            game_stage=game_stage,
            f2p_only=f2p_only,
            sole_electro="sole electro" in lower,
            other_holder_has_deepwood="deepwood" in lower and ("rekan" in lower or "lain" in lower),
            specific_artifact_query=spec_art,
            specific_weapon_query=spec_wep,
        ),
        intent=intent,  # type: ignore[arg-type]
        needs_clarification=character is None,
    )


def _offline_format(inf: InferenceResult, include_stats: bool = True) -> str:
    """Deterministic Indonesian formatter for --offline mode."""
    if inf.status in ("data_unavailable", "invalid_character", "constraint_not_met", "out_of_scope"):
        lines = [f"[{inf.status.upper()}]"]
        if inf.eligibility_verdict:
            lines.append(f"Verdict: {inf.eligibility_verdict.get('reason')}")
        lines.extend(inf.notes)
        if inf.source and inf.source.get("url"):
            lines.append(f"Sumber: {inf.source['url']}")
        return "\n".join(lines)

    lines: list[str] = []
    if inf.fuzzy_match:
        lines.append(
            f"[Fuzzy Match] '{inf.fuzzy_match['input']}' -> '{inf.fuzzy_match['matched']}' (skor: {inf.fuzzy_match['score']})"
        )
    lines.append(
        f"Rekomendasi Build {inf.character} (Profil: {inf.resolved_profile}, Team View: {inf.selected_team_view or 'General'})"
    )
    if inf.frame_context:
        lines.append(f"Frame Inheritance: {' -> '.join(inf.frame_context['inheritance_chain'])}")

    if inf.all_roles_summary:
        lines.append("")
        lines.append(f"Ringkasan Semua Role Tersedia ({len(inf.all_roles_summary)} role):")
        for role in inf.all_roles_summary:
            top_art = role["artifacts"][0]["name"] if role["artifacts"] else "-"
            top_cf = role["artifacts"][0]["certainty_factor"] if role["artifacts"] else 0.0
            lines.append(
                f"  * {role['profile_key']} [{role['archetype_frame']}] - {role['role_label']}: "
                f"Utama = {top_art} (CF: {top_cf})"
            )

    lines.extend(["", "Artifact Utama:"])
    for a in inf.primary_artifacts:
        tag = " [Dipromosikan oleh kondisi]" if a.get("promoted_by_condition") else ""
        cf_str = f" [CF: {a['certainty_factor']} | {a['cf_label']}]" if "certainty_factor" in a else ""
        lines.append(f"  - {a['name']}{tag}{cf_str}: {a.get('reason') or '-'}")

    if inf.alternative_artifacts:
        lines.append("Artifact Alternatif:")
        for a in inf.alternative_artifacts:
            cf_str = f" [CF: {a['certainty_factor']} | {a['cf_label']}]" if "certainty_factor" in a else ""
            lines.append(f"  - {a['name']}{cf_str}: {a.get('reason') or '-'}")

    if inf.placeholder_artifacts:
        lines.append("Artifact Placeholder / Transisi:")
        for a in inf.placeholder_artifacts:
            cf_str = f" [CF: {a['certainty_factor']} | {a['cf_label']}]" if "certainty_factor" in a else ""
            lines.append(f"  - {a['name']}{cf_str}: {a.get('reason') or '-'}")

    lines.append("")
    lines.append("Weapon Utama:")
    for w in inf.primary_weapons:
        pct = []
        if w.get("team_percent") is not None:
            pct.append(f"Team {w['team_percent']}%")
        if w.get("solo_percent") is not None:
            pct.append(f"Solo {w['solo_percent']}%")
        pct_str = f" ({', '.join(pct)})" if pct else ""
        ref_str = f" R{w['refinement']}" if w.get("refinement") else ""
        f2p_str = " [F2P/Budget]" if w.get("is_budget_friendly") else ""
        cf_str = f" [CF: {w['certainty_factor']} | {w['cf_label']}]" if "certainty_factor" in w else ""
        lines.append(f"  - {w['name']}{ref_str}{pct_str}{f2p_str}{cf_str}")

    if inf.alternative_weapons:
        lines.append("Weapon Alternatif:")
        for w in inf.alternative_weapons:
            ref_str = f" R{w['refinement']}" if w.get("refinement") else ""
            cf_str = f" [CF: {w['certainty_factor']}]" if "certainty_factor" in w else ""
            lines.append(f"  - {w['name']}{ref_str}{cf_str}")

    if include_stats:
        if inf.main_stats.get("raw_text"):
            lines.append("")
            lines.append(f"Main Stats: {inf.main_stats['raw_text']}")
        if inf.stat_priority.get("expression"):
            lines.append(f"Stat Priority: {inf.stat_priority['expression']}")
    if inf.notes:
        lines.append("")
        lines.append("Catatan Aturan:")
        for n in inf.notes:
            lines.append(f"  * {n}")
    if inf.source and inf.source.get("url"):
        lines.append("")
        lines.append(f"Sumber: {inf.source['url']} (Updated: {inf.source.get('last_updated')})")
    return "\n".join(lines)


def run_single_turn(
    user_text: str,
    engine: KBSRuleEngine,
    llm: GroqAdvisorLLM | None,
    offline: bool,
    show_trace: bool,
    include_stats: bool = True,
) -> None:
    """Execute User -> LLM -> KBS -> DB -> LLM -> User for one query."""
    catalog = engine.get_catalog_snapshot()

    if offline or llm is None:
        parsed = _offline_interpret(
            user_text, catalog["characters"], catalog["artifacts"], catalog["weapons"]
        )
    else:
        parsed = llm.interpret_query(user_text)

    if parsed.needs_clarification and not parsed.character:
        print("\n[Klarifikasi Diperlukan]")
        print(
            parsed.clarification_reason
            or "Mohon sebutkan nama karakter Genshin Impact yang ingin Anda bangun."
        )
        return

    inference = engine.evaluate(parsed)

    if offline or llm is None:
        answer = _offline_format(inference, include_stats=include_stats)
    else:
        answer = llm.generate_response(user_text, parsed, inference, include_stats=include_stats)

    grounding = verify_grounding(
        answer, inference, catalog["weapons"], catalog["artifacts"]
    )

    if show_trace:
        print("\n--- [1] LLM Input Interpretation (JSON) ---")
        print(json.dumps(parsed.model_dump(), indent=2, ensure_ascii=False))
        print("\n--- [2] KBS Rule Trace ---")
        print(f"Status: {inference.status}")
        for step in inference.rule_trace:
            print(f"  [{step.outcome.upper()}] {step.rule_id}: {step.detail}")
        print("\n--- [3] Grounding Verification ---")
        print(json.dumps(grounding, ensure_ascii=False))

    print("\n=== Jawaban Sistem ===")
    print(answer)
    if not grounding["grounded"]:
        print(
            f"\n[PERINGATAN GROUNDING] LLM menyebut item di luar Knowledge Base: {grounding['hallucinated_items']}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="RSBP Final Project — Genshin Impact Character Build Advisor (KBS + Groq LLM)"
    )
    parser.add_argument("--rebuild-kb", action="store_true", help="Rebuild SQLite KB and KG JSON.")
    parser.add_argument("--query", type=str, default=None, help="Run a single query and exit.")
    parser.add_argument(
        "--model",
        type=str,
        default=DEFAULT_GROQ_MODEL,
        help=f"Groq model ID (default: {DEFAULT_GROQ_MODEL}).",
    )
    parser.add_argument(
        "--show-trace",
        action="store_true",
        help="Show parsed JSON, KBS rule trace, and grounding check.",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Run without Groq API using deterministic fallback parser & formatter.",
    )
    parser.add_argument(
        "--no-stats",
        action="store_true",
        help="Hide Main Stats & Stat Priority (show artifacts + weapons only).",
    )
    args = parser.parse_args()

    project_root = Path(__file__).resolve().parent
    audit_dir = project_root.parent / "audit-10-characters-v0.2.5"
    data_dir = project_root / "data"
    db_path = data_dir / "kbs.db"

    if args.rebuild_kb or not db_path.is_file():
        res = build_kb(audit_dir, data_dir)
        print(f"[KB Ready] {res['stats']}")
        if args.rebuild_kb and not args.query:
            return

    engine = KBSRuleEngine(db_path)
    llm = None if args.offline else GroqAdvisorLLM(model=args.model)
    include_stats = not args.no_stats

    if args.query:
        run_single_turn(args.query, engine, llm, args.offline, args.show_trace, include_stats)
        return

    mode_label = "OFFLINE (Rule Engine only)" if args.offline else f"GROQ ({llm.model})"  # type: ignore[union-attr]
    print(f"Genshin Build Advisor [Mode: {mode_label}]. Ketik 'exit' untuk keluar.")
    while True:
        try:
            user_text = input("\nAnda> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nSampai jumpa!")
            break
        if not user_text:
            continue
        if user_text.lower() in {"exit", "quit", "keluar"}:
            print("Sampai jumpa!")
            break
        run_single_turn(user_text, engine, llm, args.offline, args.show_trace, include_stats)


if __name__ == "__main__":
    main()
