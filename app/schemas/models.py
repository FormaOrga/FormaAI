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

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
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
    WORKOUT_INSIGHTS = "workout_insights"  # Phase 2 slice (deterministic + interpretation)
    NUTRITION_INSIGHTS = "nutrition_insights"  # Phase 1 (deterministic + interpretation)
    HYDRATION_INSIGHTS = "hydration_insights"  # Phase 1 (deterministic + interpretation)
    PROGRESS_INSIGHTS = "progress_insights"  # Phase 2 slice (deterministic + interpretation)
    COACHING_CHECK_IN = "coaching_check_in"  # Phase 2 optional coaching workflow
    SUPPLEMENT_INFORMATION = "supplement_information"  # spec §9 (general info only)
    TRAINING_PLAN_SUGGESTION = "training_plan_suggestion"  # Phase 2 user-confirmed proposal
    TRAINING_PLAN_CONFIRMATION = "training_plan_confirmation"  # stateless confirmation -> backend-ready payload


class ContextScope(BaseModel):
    """Explicit, minimal context selection (spec §3 — data minimization)."""

    user_profile: bool = Field(default=True, description="Goal, training-since, equipment")
    recent_workouts: bool = Field(default=False)
    exercises: bool = Field(default=False, description="Pull in the exercise catalogue")
    nutrition: bool = Field(default=False)
    hydration: bool = Field(default=False)
    progress: bool = Field(
        default=False, description="Pull in body-measurement progress entries"
    )


class AIMessage(BaseModel):
    """One prior chat turn. Client-supplied history is stateless context:
    the service never stores conversations (spec §18 open items). Only
    `user`/`assistant` turns are forwarded to the model; `system` is
    ignored so the client cannot override the system prompt."""

    role: Literal["user", "assistant", "system"]
    content: str = Field(..., min_length=1, max_length=4000)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    conversation_id: str | None = None
    # Optional prior turns (oldest first, bounded). The client owns
    # persistence/retention; the server only forwards them for this call.
    history: list[AIMessage] = Field(default_factory=list, max_length=20)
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


# --------------------------------------------------------------------------
# Nutrition & hydration insights (Phase 1)
# --------------------------------------------------------------------------


class FoodEntry(BaseModel):
    """One logged food (per 100 g values + quantity)."""

    model_config = _backend_config

    name: str = ""
    quantity_grams: float | None = None
    calories_per_100g: float | None = None
    protein_per_100g: float | None = None
    carbs_per_100g: float | None = None
    fats_per_100g: float | None = None


class MealEntry(BaseModel):
    """One logged meal (backend `Meal` + `MealFoodItem` + `FoodItem`)."""

    model_config = _backend_config

    id: str
    logged_at: str
    type: str | None = Field(default=None, description="Breakfast|Lunch|Dinner|Snack or enum value")
    notes: str | None = None
    foods: list[FoodEntry] = Field(default_factory=list)


class WaterEntry(BaseModel):
    """One logged water intake (backend `WaterIntake`)."""

    model_config = _backend_config

    id: str
    logged_at: str
    amount_ml: float | None = None


class NutritionInsightRequest(BaseModel):
    date_range_days: int = Field(default=1, ge=1, le=31)
    question: str | None = Field(default=None, max_length=1000)
    # Targets supplied while the backend has no nutrition goals endpoint:
    # the model never invents them; they are treated as user claims.
    protein_target_g: float | None = Field(default=None, gt=0)
    calories_target_kcal: float | None = Field(default=None, gt=0)
    # Client-supplied logs until GET /meals exists (same pattern as chat).
    meals: list[MealEntry] | None = None
    source: str | None = Field(
        default=None,
        description="Optional provenance label for client-supplied/preview data",
    )


class NutritionInsightResponse(InsightEnvelope):
    """Envelope plus the authoritative numbers (computed in code)."""

    feature: Literal["nutrition_insights"]
    facts: dict[str, Any] = Field(default_factory=dict)


class HydrationInsightRequest(BaseModel):
    date_range_days: int = Field(default=1, ge=1, le=31)
    question: str | None = Field(default=None, max_length=1000)
    # While the backend has no per-user hydration goal: treated as a user
    # claim, never invented by the model. Spec §7: no universal amount.
    target_ml: float | None = Field(default=None, gt=0)
    entries: list[WaterEntry] | None = None
    source: str | None = Field(
        default=None,
        description="Optional provenance label for client-supplied/preview data",
    )


class HydrationInsightResponse(InsightEnvelope):
    feature: Literal["hydration_insights"]
    facts: dict[str, Any] = Field(default_factory=dict)


class WorkoutInsightRequest(BaseModel):
    """Workout review over the latest sessions in a date window.

    Same data chain as the other insights: backend ``GET /api/workouts``
    (KI-06, missing) → client-supplied ``workouts`` → dev-only preview
    sample when ``FORMA_DEV_SAMPLE_WORKOUTS=true``.
    """

    days: int = Field(default=7, ge=1, le=90)
    question: str | None = Field(default=None, max_length=1000)
    workouts: list[WorkoutSummary] | None = Field(
        default=None,
        description="Client-supplied workout logs; fetched from the backend when omitted",
    )
    workout_id: str | None = Field(
        default=None,
        description="Focus the review on one session id (ignores the days window)",
    )


class WorkoutInsightResponse(InsightEnvelope):
    feature: Literal["workout_insights"]
    facts: dict[str, Any] = Field(default_factory=dict)


class ProgressEntry(BaseModel):
    """One dated body measurement (planned backend GET /api/progress row).

    ``metric`` is a unit-suffixed key such as ``weight_kg`` or
    ``waist_cm`` so series stay comparable.
    """

    model_config = _backend_config

    id: str = ""
    date: str
    metric: str = Field(..., min_length=1)
    value: float


class ProgressInsightRequest(BaseModel):
    days: int = Field(default=30, ge=1, le=366)
    question: str | None = Field(default=None, max_length=1000)
    entries: list[ProgressEntry] | None = Field(
        default=None,
        description="Client-supplied measurements; fetched from the backend when omitted",
    )


class ProgressInsightResponse(InsightEnvelope):
    feature: Literal["progress_insights"]
    facts: dict[str, Any] = Field(default_factory=dict)


class CoachingCheckInRequest(BaseModel):
    """Optional cross-domain coaching check-in (spec §2, §17 Phase 2).

    Proactive coaching is opt-in: ``opted_in`` must be true (the user
    enabled check-ins in the app). Omitting a domain means "read it from
    the backend when available" — missing endpoints simply reduce coverage
    rather than fabricating logs. Meal/water preview samples are not
    auto-filled here, so a check-in never mixes synthetic logs into a
    multi-domain assessment unless a dev flag explicitly supplies workouts
    or measurements.
    """

    days: int = Field(default=7, ge=7, le=28)
    opted_in: bool = Field(
        default=False,
        description="User enabled optional coaching check-ins in the app",
    )
    question: str | None = Field(default=None, max_length=1000)
    context: UserContext | None = Field(
        default=None,
        description="Client-supplied goal/equipment until GET /api/users/me exists",
    )
    workouts: list[WorkoutSummary] | None = None
    meals: list[MealEntry] | None = None
    hydration: list[WaterEntry] | None = None
    progress: list[ProgressEntry] | None = None
    protein_target_g: float | None = Field(default=None, gt=0)
    calories_target_kcal: float | None = Field(default=None, gt=0)
    hydration_target_ml: float | None = Field(default=None, gt=0)


class CoachingCheckInResponse(InsightEnvelope):
    feature: Literal["coaching_check_in"]
    enabled: bool = True
    requires_professional_help: bool = False
    facts: dict[str, Any] = Field(default_factory=dict)


class ProposedChange(BaseModel):
    """One optional plan adjustment proposed to the user.

    Nothing here is persisted or executed by the AI service: the app must
    show the change, collect confirmation, and only then call the backend
    (spec §4, §14 — AI never silently rewrites a plan).
    """

    change_id: str = Field(
        default="",
        description=(
            "Stable content-addressed id (derived by the service from the "
            "change fields) used to select/track a user-confirmed change"
        ),
    )
    area: str = Field(..., description="consistency | progression | recovery | muscle_balance | ...")
    current: str
    proposed: str
    rationale: str
    grounded_on: list[str] = Field(
        default_factory=list,
        description="Computed fact keys / record ids supporting this change",
    )
    requires_user_confirmation: bool = True


class TrainingPlanProposal(BaseModel):
    proposal_type: Literal["training_plan_adjustment"] = "training_plan_adjustment"
    summary: str
    applied: bool = False
    requires_user_confirmation: bool = True
    changes: list[ProposedChange] = Field(default_factory=list)
    facts: dict[str, Any] = Field(default_factory=dict)
    limitations: list[str] = Field(default_factory=list)
    source_record_ids: list[str] = Field(default_factory=list)


class TrainingPlanSuggestionRequest(BaseModel):
    days: int = Field(default=28, ge=7, le=180)
    workouts: list[WorkoutSummary] | None = Field(
        default=None,
        description="Client-supplied workout logs; fetched from the backend when omitted",
    )


class TrainingPlanSuggestionResponse(InsightEnvelope):
    feature: Literal["training_plan_suggestion"]
    proposal: TrainingPlanProposal


_ChangeId = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)
]


class TrainingPlanConfirmationRequest(BaseModel):
    """Confirm a subset of a previously proposed plan adjustment.

    Stateless: the client sends back the proposal it displayed plus the ids
    of the changes the user explicitly approved. The AI service validates
    the selection and returns a backend-ready execution payload; it never
    applies or persists anything itself.
    """

    proposal: TrainingPlanProposal
    selected_change_ids: list[_ChangeId] = Field(..., min_length=1, max_length=50)


class PlanExecutionPayload(BaseModel):
    """Backend-ready, user-approved adjustment payload (never auto-applied)."""

    action: Literal["apply_training_plan_adjustment"] = (
        "apply_training_plan_adjustment"
    )
    proposal_type: Literal["training_plan_adjustment"] = (
        "training_plan_adjustment"
    )
    selected_change_ids: list[str] = Field(default_factory=list)
    changes: list[ProposedChange] = Field(default_factory=list)
    source_record_ids: list[str] = Field(default_factory=list)
    facts: dict[str, Any] = Field(default_factory=dict)
    user_confirmed: bool = True


class TrainingPlanConfirmationResponse(InsightEnvelope):
    feature: Literal["training_plan_confirmation"]
    applied: bool = False
    selected_change_ids: list[str] = Field(default_factory=list)
    confirmed_changes: list[ProposedChange] = Field(default_factory=list)
    execution_payload: PlanExecutionPayload


_SupplementName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]


class SupplementInfoRequest(BaseModel):
    """General, evidence-aware supplement information (spec §9).

    ``supplements`` are user-stated names/products only — no dosing data is
    requested, stored, or recommended. At least one name or a question is
    required; there is no backend supplement entity yet.
    """

    supplements: list[_SupplementName] = Field(
        default_factory=list,
        max_length=10,
        description="User-stated supplement/product names",
    )
    question: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _require_topic(self) -> "SupplementInfoRequest":
        if not self.supplements and not (self.question and self.question.strip()):
            raise ValueError("Provide at least one supplement name or a question.")
        return self


class SupplementInfoResponse(InsightEnvelope):
    feature: Literal["supplement_information"]
    supplements: list[str] = Field(default_factory=list)


class FeedbackRequest(BaseModel):
    feature: str = Field(..., min_length=1, max_length=80)
    helpful: bool | None = None
    comment: str | None = Field(default=None, max_length=2000)
    failure_category: str | None = Field(
        default=None,
        max_length=40,
        description=(
            "Optional failure category (accuracy, safety, missing_data, "
            "relevance, format, other); aggregated for the eval loop"
        ),
    )


class FeedbackResponse(BaseModel):
    ok: bool
    count: int = Field(..., description="Stored feedback entries (bounded)")


class FeedbackReviewResponse(BaseModel):
    """Redacted aggregate review used to triage recurring failures into
    golden cases. Never contains comment text or user identifiers."""

    feature: Literal["feedback_review"]
    generated_at: str
    summary: str
    redacted: bool
    comment_text_stored: bool
    stats: dict[str, Any] = Field(default_factory=dict)
    by_feature: list[dict[str, Any]] = Field(default_factory=list)
    eval_candidates: list[dict[str, Any]] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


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
