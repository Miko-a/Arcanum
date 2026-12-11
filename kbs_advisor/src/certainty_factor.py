"""MYCIN-style Certainty Factor (CF) computation for KBS rule inference."""

from __future__ import annotations

from typing import Any


def combine_cf(cf1: float, cf2: float) -> float:
    """Combine two MYCIN certainty factors in [-1.0, 1.0]."""
    if cf1 >= 0.0 and cf2 >= 0.0:
        combined = cf1 + cf2 * (1.0 - cf1)
    elif cf1 < 0.0 and cf2 < 0.0:
        combined = cf1 + cf2 * (1.0 + cf1)
    else:
        denom = 1.0 - min(abs(cf1), abs(cf2))
        combined = 0.0 if denom == 0.0 else (cf1 + cf2) / denom
    clamped = max(-1.0, min(1.0, combined))
    return round(clamped, 4)


def combine_cf_sequence(evidences: list[tuple[str, float]]) -> tuple[float, list[dict[str, Any]]]:
    """Iteratively combine a sequence of (factor_name, delta_cf) pairs with trace breakdown."""
    if not evidences:
        return 0.0, []

    running = max(-1.0, min(1.0, evidences[0][1]))
    breakdown: list[dict[str, Any]] = [
        {
            "factor": evidences[0][0],
            "delta_cf": round(evidences[0][1], 4),
            "cumulative_cf": round(running, 4),
        }
    ]
    for label, delta in evidences[1:]:
        running = combine_cf(running, delta)
        breakdown.append(
            {
                "factor": label,
                "delta_cf": round(delta, 4),
                "cumulative_cf": round(running, 4),
            }
        )
    return round(running, 4), breakdown


def cf_label(cf: float) -> str:
    """Human-readable Indonesian confidence label for a certainty factor."""
    if cf >= 0.85:
        return "Sangat Direkomendasikan"
    if cf >= 0.65:
        return "Direkomendasikan"
    if cf >= 0.40:
        return "Alternatif / Situasional"
    if cf > 0.0:
        return "Transisi / Placeholder"
    return "Tidak Direkomendasikan"


def score_artifact_cf(
    classification: str,
    catalog_match: bool,
    promoted_by_condition: bool,
    has_unmet_gating_condition: bool,
    is_budget_mode: bool,
) -> dict[str, Any]:
    """Calculate combined MYCIN CF for an artifact recommendation."""
    base_map = {"primary": 0.85, "alternative": 0.60, "placeholder": 0.40}
    base_cf = base_map.get(classification, 0.55)
    evidences: list[tuple[str, float]] = [(f"base_{classification}", base_cf)]

    if catalog_match:
        evidences.append(("catalog_verified", 0.15))
    if promoted_by_condition:
        evidences.append(("condition_matched", 0.65))
    elif has_unmet_gating_condition:
        evidences.append(("conditional_requirement_unmet", -0.35))
    if is_budget_mode and classification == "placeholder":
        evidences.append(("early_game_placeholder_boost", 0.40))

    final_cf, breakdown = combine_cf_sequence(evidences)
    return {
        "certainty_factor": final_cf,
        "cf_label": cf_label(final_cf),
        "cf_breakdown": breakdown,
    }


def score_weapon_cf(
    rank_order: int,
    catalog_match: bool,
    team_view_matched: bool,
    is_budget_mode: bool,
    is_budget_friendly: bool,
) -> dict[str, Any]:
    """Calculate combined MYCIN CF for a weapon recommendation."""
    if rank_order == 1:
        base_cf = 0.88
    elif rank_order == 2:
        base_cf = 0.82
    elif rank_order == 3:
        base_cf = 0.76
    elif rank_order <= 5:
        base_cf = 0.68
    else:
        base_cf = 0.58

    evidences: list[tuple[str, float]] = [(f"base_rank_{rank_order}", base_cf)]
    if catalog_match:
        evidences.append(("catalog_verified", 0.15))
    if team_view_matched:
        evidences.append(("team_view_matched", 0.25))
    if is_budget_mode:
        if is_budget_friendly:
            evidences.append(("early_game_f2p_boost", 0.60))
        else:
            evidences.append(("early_game_high_cost_penalty", -0.35))

    final_cf, breakdown = combine_cf_sequence(evidences)
    return {
        "certainty_factor": final_cf,
        "cf_label": cf_label(final_cf),
        "cf_breakdown": breakdown,
    }
