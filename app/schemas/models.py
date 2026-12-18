"""Pydantic models for the Forma AI public API.

Two layers live here:
- `backend` models: shapes we *expect* the ASP.NET Core backend to return
  (workouts, exercise catalogue, users). These are what context retrieval
  parses.
- `api` models: the Forma AI request/response contract (assistant chat,
  exercise comparison) plus the generic insight envelope from spec §14.
"""

from __future__ import annotations

from enum import Enum
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

# Backend-facing models accept the ASP.NET Core camelCase payload
# (System.Text.Json default) as well as our own snake_case names.
_backend_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

# --------------------------------------------------------------------------
# Backend shapes (consumed)
# --------------------------------------------------------------------------


class MuscleInvolvement(BaseModel):
    muscle: int = Field(..., description="Muscle enum value (0-48) from Forma domain")
    percentage_contribution: float

    # The backend has no /exercises endpoint yet (KI-04); until it ships, an
    # offline catalogue (seed.json) can back this shape so the service runs
    # standalone.
    name: str | None = None


class Exercise(BaseModel):
    id: str
    name: str
    equipment: str = ""
    difficulty: str = ""
    muscle_involvements: list[MuscleInvolvement] = Field(default_factory=list)

    # Optional enrichment fields (spec §5); fall back to LLM knowledge only
    # when absent and clearly labelled as general guidance.
    description: str | None = None
    movement_pattern: str | None = None
    technique_cues: list[str] = Field(default_factory=list)
    common_mistakes: list[str] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)


class UserContext(BaseModel):
    id: str
    goal: int = Field(..., description="Goal enum value from Forma domain")
    goal_name: str | None = None
    training_since: str | None = None
    # Self-reported experience/preferences when the backend exposes them.
    equipment: list[str] = Field(default_factory=list)


class WorkoutExSummary(BaseModel):
    """One exercise within a logged workout (sets folded into load totals)."""

    exercise_id: str
    exercise_name: str = ""
    order: int = 0
    total_volume: float | None = Field(default=None, description="Sum of rep*weight across sets")
    best_set: float | None = None
    rpe_max: float | None = None


class WorkoutSummary(BaseModel):
    """One logged workout, as returned (planned) by GET /workouts."""

    model_config = _backend_config

    id: str
    date: str
    duration_minutes: float | None = None
    notes: str | None = None
    total_exercises: int = 0
    total_sets: int = 0
    # Optional per-exercise load detail when the endpoint returns it.
    exercises: list[WorkoutExSummary] = Field(default_factory=list)


# --------------------------------------------------------------------------
# Public API contract
# --------------------------------------------------------------------------


class Feature(str, Enum):
    CHAT = "chat"
    EXERCISE_COMPARISON = "exercise_comparison"
    WORKOUT_INSIGHTS = "workout_insights"  # Phase 2
    NUTRITION_INSIGHTS = "nutrition_insights"  # Phase 2
    PROGRESS_INSIGHTS = "progress_insights"  # Phase 2


class ContextScope(BaseModel):
    """Explicit, minimal context selection (spec §3 — data minimization)."""

    user_profile: bool = Field(default=True, description="Goal, training-since, equipment")
    recent_workouts: bool = Field(default=False)
    exercises: bool = Field(default=False, description="Pull in the exercise catalogue")
    nutrition: bool = Field(default=False)
    hydration: bool = Field(default=False)


class AIMessage(BaseModel):
    role: Literal["user", "assistant", "system"]
    content: str


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    conversation_id: str | None = None
    scope: ContextScope = Field(default_factory=ContextScope)
    # When True the model must answer strictly from supplied context.
    grounded_only: bool = Field(default=False)
    # Optional facts for fields the backend does not serve yet (goal,
    # equipment, recent sessions). Treated as user-supplied claims, never
    # as stored records.
    context: UserContext | None = None


class ChatResponse(BaseModel):
    answer: str
    sources: list[str] = Field(
        default_factory=list, description="Record IDs the answer was based on"
    )
    limitations: list[str] = Field(
        default_factory=list, description="Missing data / uncertainty notes"
    )
    requires_professional_help: bool = Field(
        default=False, description="True when a doctor/professional is advised"
    )


class ExerciseComparisonRequest(BaseModel):
    exercise_ids: Annotated[list[str], Field(min_length=2, max_length=6)]
    note: str | None = Field(
        default=None,
        max_length=500,
        description="Optional user context, e.g. goal or equipment constraint",
    )
    scope: ContextScope = Field(default_factory=ContextScope)


class ExerciseComparisonResponse(BaseModel):
    summary: str
    comparison: list[ExerciseColumn]
    recommendation_note: str | None = None


class ExerciseColumn(BaseModel):
    exercise_id: str
    exercise_name: str
    primary_muscles: list[str] = Field(default_factory=list)
    secondary_muscles: list[str] = Field(default_factory=list)
    movement_pattern: str | None = None
    equipment: str = ""
    notes: str | None = None


class Diagnostics(BaseModel):
    """Model/cost trace attached to every insight (spec §15)."""

    provider: str
    model: str
    latency_ms: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None


class InsightEnvelope(BaseModel):
    """Generic insight shape from spec §14.

    All AI features ultimately produce this; endpoint responses may add
    fields. The envelope is what gets logged and (later) persisted.
    """

    feature: str
    summary: str
    observations: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    source_record_ids: list[str] = Field(default_factory=list)
    generated_at: str
    requires_user_confirmation: bool = Field(default=False)
    diagnostics: Diagnostics | None = None


class AIApiError(BaseModel):
    code: str
    message: str


class SkillInvocationRequest(BaseModel):
    """Generic entry point for the agentic skill registry."""

    skill_name: str = Field(..., min_length=1)
    context: dict[str, Any] = Field(default_factory=dict)
    payload: dict[str, Any] = Field(default_factory=dict)


class SkillInvocationResponse(BaseModel):
    skill_name: str
    status: str = Field(
        ...,
        description="ok | placeholder | invalid_request | unknown_skill",
    )
    summary: str
    data: dict[str, Any] = Field(default_factory=dict)


# Union alias kept for future generic endpoints.
Context = Union[UserContext, WorkoutSummary]
