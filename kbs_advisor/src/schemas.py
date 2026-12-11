"""Pydantic v2 schemas for query interpretation, rule tracing, and KBS inference output."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class UserConditions(BaseModel):
    """Structured user constraints extracted from natural language input."""

    team_archetype: Optional[str] = Field(
        default=None,
        description=(
            "Normalized team or reaction context such as vape, overload, melt, "
            "lunar, durincole, hyperbloom, aggravate, burning, non_multiplicative."
        ),
    )
    game_stage: Optional[Literal["early_game", "endgame"]] = Field(
        default=None,
        description="Player progression stage if mentioned (early_game or endgame).",
    )
    f2p_only: bool = Field(
        default=False,
        description="True when user asks for F2P, free, or low-budget equipment.",
    )
    sole_electro: bool = Field(
        default=False,
        description="True when user specifies the character is the sole Electro unit.",
    )
    other_holder_has_deepwood: bool = Field(
        default=False,
        description="True when another teammate already holds Deepwood Memories.",
    )
    specific_artifact_query: Optional[str] = Field(
        default=None,
        description="Specific artifact set name the user wants to validate.",
    )
    specific_weapon_query: Optional[str] = Field(
        default=None,
        description="Specific weapon name the user wants to validate.",
    )


class ParsedQuery(BaseModel):
    """Structured representation produced by LLM Input Interpretation."""

    character: Optional[str] = Field(
        default=None,
        description="Target Genshin Impact character name.",
    )
    build_profile: Optional[str] = Field(
        default=None,
        description="Requested build role: main_dps, reaction_dps, support, or general.",
    )
    conditions: UserConditions = Field(default_factory=UserConditions)
    intent: Literal[
        "build_recommendation",
        "check_item_eligibility",
        "compare_profiles",
        "out_of_scope",
    ] = Field(
        default="build_recommendation",
        description="Primary user intent within the KBS scope.",
    )
    needs_clarification: bool = Field(
        default=False,
        description="True when input lacks required entity or is ambiguous.",
    )
    clarification_reason: Optional[str] = Field(
        default=None,
        description="Short explanation of what needs clarification.",
    )


class RuleStep(BaseModel):
    """Single rule evaluation entry in the KBS inference trace."""

    rule_id: str
    description: str
    outcome: Literal["passed", "fired", "skipped", "not_met", "not_found"]
    detail: str


class InferenceResult(BaseModel):
    """Deterministic output produced by the KBS Rule Engine."""

    status: Literal[
        "matched",
        "constraint_not_met",
        "data_unavailable",
        "invalid_character",
        "out_of_scope",
    ]
    character: Optional[str] = None
    resolved_profile: Optional[str] = None
    available_profiles: list[str] = Field(default_factory=list)
    selected_team_view: Optional[str] = None
    available_team_views: list[str] = Field(default_factory=list)
    primary_artifacts: list[dict] = Field(default_factory=list)
    alternative_artifacts: list[dict] = Field(default_factory=list)
    placeholder_artifacts: list[dict] = Field(default_factory=list)
    primary_weapons: list[dict] = Field(default_factory=list)
    alternative_weapons: list[dict] = Field(default_factory=list)
    main_stats: dict = Field(default_factory=dict)
    stat_priority: dict = Field(default_factory=dict)
    eligibility_verdict: Optional[dict] = None
    notes: list[str] = Field(default_factory=list)
    source: Optional[dict] = None
    rule_trace: list[RuleStep] = Field(default_factory=list)
    allowed_item_names: list[str] = Field(default_factory=list)
    fuzzy_match: Optional[dict] = None
    frame_context: Optional[dict] = None
    all_roles_summary: list[dict] = Field(default_factory=list)
