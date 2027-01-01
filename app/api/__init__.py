"""HTTP API for the Forma AI service (FastAPI).

Endpoints:
  GET  /health                    liveness + provider status
  POST /api/ai/chat               grounded assistant answer
  POST /api/ai/exercise-compare   structured exercise comparison
  POST /api/ai/insights/nutrition deterministic meal summary + interpretation
  POST /api/ai/insights/hydration deterministic water summary + interpretation
  POST /api/ai/insights/workouts  deterministic workout review + interpretation
  POST /api/ai/insights/progress  deterministic measurement trends + interpretation
  POST /api/ai/coaching/check-in  opt-in, evidence-gated cross-domain check-in
  POST /api/ai/training/plan-suggestion  typed, user-confirmed plan proposal
  POST /api/ai/training/plan-confirmation  validate selection -> backend payload (never applies)
  POST /api/ai/inbody/analyze     Phase 3 prototype: image preflight + vision extraction (never saves)
  POST /api/ai/inbody/confirm     validate selected/corrected fields -> backend payload (never saves)
  POST /api/ai/inbody/compare     deterministic comparison of confirmed dated reports
  POST /api/ai/video/analyze      Phase 4 prototype: video preflight + movement observations (never saves)
  POST /api/ai/video/confirm      validate selected/corrected observations -> backend payload (never saves)
  POST /api/ai/dev/backend/inbody/reports     DEV ONLY: simulated InBody save
  GET  /api/ai/dev/backend/inbody/reports     DEV ONLY: simulated InBody list
  DELETE /api/ai/dev/backend/inbody/reports/{id}  DEV ONLY: simulated InBody delete
  POST /api/ai/dev/backend/training-plan/apply  DEV ONLY: simulated plan apply
  POST /api/ai/dev/backend/video/analyses       DEV ONLY: simulated video save
  GET  /api/ai/dev/backend/video/analyses       DEV ONLY: simulated video list
  DELETE /api/ai/dev/backend/video/analyses/{id} DEV ONLY: simulated video delete
  POST /api/ai/supplements/info    general evidence-aware supplement information
  POST /api/ai/feedback           bounded feedback sink (Phase 1)
  GET  /api/ai/feedback/review    redacted aggregate review + eval candidates
  POST /api/ai/skills/run         invoke a registered agentic skill by name

Auth: every ``/api/ai/*`` route requires a valid Forma-issued JWT unless
``AUTH_ENFORCE_JWT=false`` (local development). The token is validated
against the SAME secret/issuer/audience as the ASP.NET Core backend, and
forwarded to the backend so ownership rules apply server-side.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Query

from app.auth import Identity, dev_user_id, get_identity
from app.context import FormaClient
from app.dev_backend import (
    SimulatedBackendError,
    apply_training_plan,
    delete_inbody_report,
    delete_video_analysis,
    is_simulated_backend_enabled,
    list_inbody_reports,
    list_video_analyses,
    save_inbody_report,
    save_video_analysis,
)
from app.feedback import sink as feedback_sink
from app.inbody import (
    InBodyConfirmationError,
    InBodyImageError,
    build_report_confirmation,
    compare_confirmed_reports,
)
from app.nutrition import filter_recent, filter_recent_water
from app.orchestrator import Orchestrator
from app.plans import (
    PlanConfirmationError,
    build_plan_confirmation,
    build_plan_proposal,
)
from app.progress import filter_recent_progress, sample_progress
from app.providers import ProviderError
from app.providers.factory import build_provider
from app.schemas import (
    ChatRequest,
    ChatResponse,
    CoachingCheckInRequest,
    CoachingCheckInResponse,
    ExerciseComparisonRequest,
    ExerciseComparisonResponse,
    FeedbackRequest,
    FeedbackResponse,
    FeedbackReviewResponse,
    HydrationInsightRequest,
    HydrationInsightResponse,
    InBodyAnalysisResponse,
    InBodyAnalyzeRequest,
    InBodyCompareRequest,
    InBodyComparisonResponse,
    InBodyConfirmationRequest,
    InBodyConfirmationResponse,
    InBodyExecutionPayload,
    NutritionInsightRequest,
    NutritionInsightResponse,
    PlanExecutionPayload,
    ProgressInsightRequest,
    ProgressInsightResponse,
    SimulatedInBodyDeleteResponse,
    SimulatedInBodyListResponse,
    SimulatedInBodySaveResponse,
    SimulatedPlanApplyResponse,
    SkillInvocationRequest,
    SkillInvocationResponse,
    SimulatedVideoDeleteResponse,
    SimulatedVideoListResponse,
    SimulatedVideoSaveResponse,
    SupplementInfoRequest,
    SupplementInfoResponse,
    TrainingPlanConfirmationRequest,
    TrainingPlanConfirmationResponse,
    TrainingPlanSuggestionRequest,
    TrainingPlanSuggestionResponse,
    WaterEntry,
    UserContext,
    VideoAnalysisResponse,
    VideoAnalyzeRequest,
    VideoConfirmationRequest,
    VideoConfirmationResponse,
    VideoExecutionPayload,
    WorkoutInsightRequest,
    WorkoutInsightResponse,
)
from app.settings import get_forma_settings
from app.skills import SkillRequest, execute_skill
from app.video import (
    VideoConfirmationError,
    VideoError,
    build_video_confirmation,
)
from app.workouts import filter_recent_workouts

router = APIRouter()


def get_orchestrator() -> Orchestrator:
    return Orchestrator()


@router.get("/health")
async def health() -> dict:
    provider, model = build_provider()
    return {
        "status": "ok",
        "provider": provider.name,
        "model": model,
        "provider_healthy": provider.healthy(),
        "supports_vision": provider.supports_vision,
        "simulated_backend": is_simulated_backend_enabled(),
        "feedback": feedback_sink.stats(),
    }


@router.post("/api/ai/chat", response_model=ChatResponse)
async def chat(
    body: ChatRequest,
    identity: Identity | None = Depends(get_identity),
    orchestrator: Orchestrator = Depends(get_orchestrator),
) -> ChatResponse:
    client = FormaClient()
    ctx = await client.gather(
        token=identity.token if identity else None,
        recent_workouts=body.scope.recent_workouts,
        exercises=body.scope.exercises,
        meals=body.scope.nutrition,
        hydration=body.scope.hydration,
        progress=body.scope.progress,
        user_profile=body.scope.user_profile,
    )
    if identity is None:
        ctx.limitations.append(
            "Not authenticated (development mode); the answer uses only "
            "general knowledge, no user data."
        )
    try:
        return await orchestrator.chat(
            body.message,
            ctx,
            grounded_only=body.grounded_only,
            user_context=body.context,
            history=body.history,
        )
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/api/ai/exercise-compare", response_model=ExerciseComparisonResponse)
async def exercise_compare(
    body: ExerciseComparisonRequest,
    identity: Identity | None = Depends(get_identity),
    orchestrator: Orchestrator = Depends(get_orchestrator),
) -> ExerciseComparisonResponse:
    client = FormaClient()
    ctx = await client.gather(
        token=identity.token if identity else None,
        exercises=True,
        exercise_ids=body.exercise_ids,
    )
    try:
        return await orchestrator.compare(ctx, note=body.note)
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


# ----------------------------------------------------------------------
# Deterministic insights (Phase 1): nutrition & hydration.
# Data flow: backend GET /meals & /api/hydration when they ship (the
# backend has the entities but no controllers yet), else client-supplied
# logs, else a clearly-flagged offline preview sample. The model only
# interprets code-computed facts (spec §12.3).
# ----------------------------------------------------------------------


@router.post("/api/ai/insights/nutrition", response_model=NutritionInsightResponse)
async def nutrition_insight(
    body: NutritionInsightRequest,
    identity: Identity | None = Depends(get_identity),
    orchestrator: Orchestrator = Depends(get_orchestrator),
) -> NutritionInsightResponse:
    token = identity.token if identity else None
    if body.meals is not None:
        meals = list(body.meals)
        used_preview = False
    else:
        client = FormaClient()
        meals = await client.fetch_meals(token)
        used_preview = False
    meals = filter_recent(body.date_range_days, meals)

    if not meals and used_preview is False and body.meals is None:
        # Nothing from backend, nothing supplied: preview sample so the
        # feature is demonstrable end-to-end. Always flagged in `limitations`.
        from app.nutrition import sample_meals

        meals = filter_recent(body.date_range_days, sample_meals())
        used_preview = True

    ctx = await FormaClient().gather(token=token, exercises=False)
    return await orchestrator.nutrition(
        meals,
        days=body.date_range_days,
        protein_target_g=body.protein_target_g,
        calories_target_kcal=body.calories_target_kcal,
        question=body.question,
        user=ctx.user,
        used_preview=used_preview,
    )


@router.post("/api/ai/insights/hydration", response_model=HydrationInsightResponse)
async def hydration_insight(
    body: HydrationInsightRequest,
    identity: Identity | None = Depends(get_identity),
    orchestrator: Orchestrator = Depends(get_orchestrator),
) -> HydrationInsightResponse:
    token = identity.token if identity else None
    if body.entries is not None:
        entries = list(body.entries)
        used_preview = False
    else:
        client = FormaClient()
        entries = await client.fetch_water(token)
        used_preview = False
    entries = filter_recent_water(body.date_range_days, entries)

    if not entries and body.entries is None:
        from app.nutrition import sample_hydration

        entries = filter_recent_water(body.date_range_days, sample_hydration())
        used_preview = True

    ctx = await FormaClient().gather(token=token, exercises=False)
    return await orchestrator.hydration(
        entries,
        days=body.date_range_days,
        target_ml=body.target_ml,
        question=body.question,
        user=ctx.user,
        used_preview=used_preview,
    )


@router.post("/api/ai/insights/workouts", response_model=WorkoutInsightResponse)
async def workout_insight(
    body: WorkoutInsightRequest,
    identity: Identity | None = Depends(get_identity),
    orchestrator: Orchestrator = Depends(get_orchestrator),
) -> WorkoutInsightResponse:
    """Review recent sessions (Phase 2 slice).

    Facts (volume, per-session breakdown, top exercises, muscle emphasis,
    latest-vs-earlier trend) are computed in code; the model interprets.
    Workout data: backend GET /api/workouts (KI-06) →
    client-supplied ``workouts`` → dev-only preview sample when
    FORMA_DEV_SAMPLE_WORKOUTS=true (always flagged) when the backend has
    no workouts yet.
    """
    token = identity.token if identity else None
    client = FormaClient()
    if body.workouts is not None:
        workouts = list(body.workouts)
        ctx = await client.gather(
            token=token, exercises=True, recent_workouts=False
        )
        used_preview = False
    else:
        ctx = await client.gather(
            token=token, exercises=True, recent_workouts=True
        )
        workouts = ctx.workouts
        used_preview = ctx.workouts_is_preview
    if body.workout_id:
        wanted = body.workout_id.strip().lower()
        workouts = [w for w in workouts if w.id.lower() == wanted]
    else:
        workouts = filter_recent_workouts(body.days, workouts)
    return await orchestrator.workout_review(
        workouts,
        exercises=ctx.exercises,
        days=body.days,
        question=body.question,
        user=ctx.user,
        used_preview=used_preview and bool(workouts),
        context_limitations=ctx.limitations,
        workout_id=body.workout_id,
    )


@router.post("/api/ai/insights/progress", response_model=ProgressInsightResponse)
async def progress_insight(
    body: ProgressInsightRequest,
    identity: Identity | None = Depends(get_identity),
    orchestrator: Orchestrator = Depends(get_orchestrator),
) -> ProgressInsightResponse:
    """Measurement trends (Phase 2 slice, spec §8).

    Facts (first/latest, change, least-squares trend per week, 7-day
    recent change, min/max) are computed in code; the model interprets
    under the §8 boundaries. Data: backend GET /api/progress (not
    shipped) → client-supplied ``entries`` → dev-only preview sample when
    FORMA_DEV_SAMPLE_PROGRESS=true (always flagged).
    """
    token = identity.token if identity else None
    client = FormaClient()
    if body.entries is not None:
        entries = list(body.entries)
        used_preview = False
    else:
        entries = await client.fetch_progress(token)
        used_preview = False
        if not entries and get_forma_settings().dev_sample_progress:
            entries = sample_progress()
            used_preview = True
    entries = filter_recent_progress(body.days, entries)
    ctx = await client.gather(token=token, exercises=False)
    return await orchestrator.progress(
        entries,
        days=body.days,
        question=body.question,
        user=ctx.user,
        used_preview=used_preview and bool(entries),
        context_limitations=ctx.limitations,
    )


@router.post("/api/ai/coaching/check-in", response_model=CoachingCheckInResponse)
async def coaching_check_in(
    body: CoachingCheckInRequest,
    identity: Identity | None = Depends(get_identity),
    orchestrator: Orchestrator = Depends(get_orchestrator),
) -> CoachingCheckInResponse:
    """Opt-in, evidence-gated cross-domain coaching check-in (Phase 2).

    Proactive coaching only runs when ``opted_in`` is true (the user enabled
    check-ins in the app); otherwise no user data is retrieved or evaluated.
    Omitted domains are read from the backend when available; missing
    endpoints reduce coverage rather than fabricating data. Meal/water
    preview samples are never auto-filled here, so a check-in cannot mix
    synthetic logs into a multi-domain assessment; workout/progress preview
    data still requires its dev flag and is always labelled PREVIEW.
    Facts are computed in code (``app.coaching``); the model only interprets
    them, and no model call is made when evidence is insufficient.
    """
    if not body.opted_in:
        return await orchestrator.coaching_check_in(
            opted_in=False,
            days=body.days,
            workouts=[],
            exercises=[],
            meals=[],
            hydration=[],
            progress=[],
            question=body.question,
            user=body.context,
        )

    token = identity.token if identity else None
    client = FormaClient()
    supplied_workouts = body.workouts is not None
    supplied_progress = body.progress is not None
    ctx = await client.gather(
        token=token,
        recent_workouts=not supplied_workouts,
        exercises=True,
        meals=False,
        hydration=False,
        progress=not supplied_progress,
        user_profile=True,
    )
    workouts = (
        list(body.workouts)
        if supplied_workouts and body.workouts is not None
        else ctx.workouts
    )
    progress = (
        list(body.progress)
        if supplied_progress and body.progress is not None
        else ctx.progress
    )
    if body.meals is not None:
        meals = list(body.meals)
    else:
        meals = await client.fetch_meals(token)
    if body.hydration is not None:
        hydration = list(body.hydration)
    else:
        hydration = await client.fetch_water(token)

    workouts = filter_recent_workouts(body.days, workouts)
    meals = filter_recent(body.days, meals)
    hydration = filter_recent_water(body.days, hydration)
    progress = filter_recent_progress(body.days, progress)

    preview_domains: list[str] = []
    if not supplied_workouts and ctx.workouts_is_preview and workouts:
        preview_domains.append("workouts")
    if not supplied_progress and ctx.progress_is_preview and progress:
        preview_domains.append("progress")

    return await orchestrator.coaching_check_in(
        opted_in=True,
        days=body.days,
        workouts=workouts,
        exercises=ctx.exercises,
        meals=meals,
        hydration=hydration,
        progress=progress,
        question=body.question,
        user=body.context or ctx.user,
        protein_target_g=body.protein_target_g,
        calories_target_kcal=body.calories_target_kcal,
        hydration_target_ml=body.hydration_target_ml,
        preview_domains=preview_domains,
        context_limitations=ctx.limitations,
    )


@router.post(
    "/api/ai/training/plan-suggestion",
    response_model=TrainingPlanSuggestionResponse,
)
async def training_plan_suggestion(
    body: TrainingPlanSuggestionRequest,
    identity: Identity | None = Depends(get_identity),
) -> TrainingPlanSuggestionResponse:
    """Draft a typed training-plan adjustment for user confirmation.

    Deterministic (no model call): facts and per-change rationale/provenance
    come from ``app.plans`` / ``app.workouts``. Nothing is applied or
    persisted — ``proposal.applied`` is always False and the app must get
    the user's confirmation before any backend write (which has no endpoint
    yet). Workout data: backend GET /api/workouts (KI-06) →
    client-supplied ``workouts`` → dev-only preview sample when
    FORMA_DEV_SAMPLE_WORKOUTS=true (always flagged) when the backend has
    no workouts yet.
    """
    token = identity.token if identity else None
    client = FormaClient()
    if body.workouts is not None:
        workouts = list(body.workouts)
        ctx = await client.gather(
            token=token, exercises=True, recent_workouts=False
        )
        used_preview = False
    else:
        ctx = await client.gather(
            token=token, exercises=True, recent_workouts=True
        )
        workouts = ctx.workouts
        used_preview = ctx.workouts_is_preview
    workouts = filter_recent_workouts(body.days, workouts)
    volumes = {
        e.id.lower(): {
            i.muscle: i.percentage_contribution for i in e.muscle_involvements
        }
        for e in ctx.exercises
    }
    proposal = build_plan_proposal(
        workouts,
        days=body.days,
        goal=ctx.user.goal if ctx.user else None,
        exercise_muscle_volumes=volumes,
        used_preview=used_preview and bool(workouts),
        extra_limitations=ctx.limitations,
    )
    return TrainingPlanSuggestionResponse(
        feature="training_plan_suggestion",
        summary=proposal["summary"],
        observations=[],
        recommendations=[],
        limitations=proposal["limitations"],
        source_record_ids=proposal["source_record_ids"],
        generated_at=datetime.now(timezone.utc).isoformat(),
        requires_user_confirmation=proposal["requires_user_confirmation"],
        proposal=proposal,
    )


@router.post(
    "/api/ai/training/plan-confirmation",
    response_model=TrainingPlanConfirmationResponse,
)
async def training_plan_confirmation(
    body: TrainingPlanConfirmationRequest,
    identity: Identity | None = Depends(get_identity),
) -> TrainingPlanConfirmationResponse:
    """Validate a user's selected plan changes and return an execution payload.

    Deterministic and stateless (no model call, no backend write): checks the
    proposal's stable change ids against their content, rejects unknown or
    tampered selections, and includes only selected changes. The response is
    always ``applied: false``; the app forwards ``execution_payload`` to the
    backend apply endpoint, which owns authorization and persistence.
    """
    try:
        confirmation = build_plan_confirmation(
            body.proposal, body.selected_change_ids
        )
    except PlanConfirmationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - malformed proposal payload
        raise HTTPException(
            status_code=422, detail=f"Invalid training plan proposal: {exc}"
        ) from exc

    return TrainingPlanConfirmationResponse(
        feature="training_plan_confirmation",
        summary=confirmation["summary"],
        observations=confirmation["observations"],
        recommendations=confirmation["recommendations"],
        limitations=confirmation["limitations"],
        source_record_ids=confirmation["source_record_ids"],
        generated_at=datetime.now(timezone.utc).isoformat(),
        requires_user_confirmation=confirmation["requires_user_confirmation"],
        applied=confirmation["applied"],
        selected_change_ids=confirmation["selected_change_ids"],
        confirmed_changes=confirmation["confirmed_changes"],
        execution_payload=confirmation["execution_payload"],
    )


@router.post("/api/ai/inbody/analyze", response_model=InBodyAnalysisResponse)
async def inbody_analyze(
    body: InBodyAnalyzeRequest,
    identity: Identity | None = Depends(get_identity),
    orchestrator: Orchestrator = Depends(get_orchestrator),
) -> InBodyAnalysisResponse:
    """Analyze an uploaded InBody report photo (spec §10, Phase 3 prototype).

    Requires explicit user consent. The image is validated and held only in
    memory; no bytes are logged, stored, or echoed. If the image fails
    deterministic quality checks or the configured provider has no vision
    support, the response honestly reports that and never guesses values.
    Extracted fields are candidates for user review/correction; nothing is
    saved by this service.
    """
    try:
        return await orchestrator.analyze_inbody(
            data_base64=body.image.data_base64,
            mime_type=body.image.mime_type,
        )
    except InBodyImageError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/api/ai/inbody/confirm", response_model=InBodyConfirmationResponse)
async def inbody_confirm(
    body: InBodyConfirmationRequest,
    identity: Identity | None = Depends(get_identity),
) -> InBodyConfirmationResponse:
    """Validate selected/corrected report fields and return a payload.

    Deterministic and stateless (no model call, no persistence): verifies
    field/draft integrity ids, re-normalizes corrections safely, rejects
    unknown/tampered selections, and returns only confirmed fields ready for
    FormaBackend. ``saved`` is always False; the backend owns storage.
    """
    try:
        confirmation = build_report_confirmation(body)
    except InBodyConfirmationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - malformed draft payload
        raise HTTPException(
            status_code=422, detail=f"Invalid InBody draft: {exc}"
        ) from exc
    return InBodyConfirmationResponse(
        feature="inbody_confirmation",
        summary=confirmation["summary"],
        observations=confirmation["observations"],
        recommendations=confirmation["recommendations"],
        limitations=confirmation["limitations"],
        source_record_ids=confirmation["source_record_ids"],
        generated_at=datetime.now(timezone.utc).isoformat(),
        requires_user_confirmation=False,
        saved=False,
        selected_field_ids=confirmation["selected_field_ids"],
        confirmed_fields=confirmation["confirmed_fields"],
        execution_payload=confirmation["execution_payload"],
    )


@router.post("/api/ai/inbody/compare", response_model=InBodyComparisonResponse)
async def inbody_compare(
    body: InBodyCompareRequest,
    identity: Identity | None = Depends(get_identity),
) -> InBodyComparisonResponse:
    """Compare confirmed dated InBody reports deterministically (no model).

    Only user-confirmed fields with equivalent normalized units and distinct
    dates are compared; ambiguous/unconfirmed/mismatched rows are skipped
    and disclosed. Reports are supplied by the caller/backend; nothing is
    stored or modified.
    """
    result = compare_confirmed_reports(body.reports)
    return InBodyComparisonResponse(
        feature="inbody_comparison",
        summary=result["summary"],
        observations=result["observations"],
        recommendations=result["recommendations"],
        limitations=result["limitations"],
        source_record_ids=result["source_record_ids"],
        generated_at=datetime.now(timezone.utc).isoformat(),
        requires_user_confirmation=False,
        facts=result["facts"],
    )


@router.post("/api/ai/video/analyze", response_model=VideoAnalysisResponse)
async def video_analyze(
    body: VideoAnalyzeRequest,
    identity: Identity | None = Depends(get_identity),
    orchestrator: Orchestrator = Depends(get_orchestrator),
) -> VideoAnalysisResponse:
    """Analyze an uploaded exercise video (spec §11, Phase 4 prototype).

    Requires explicit consent and a supported exercise/camera-view
    combination. The video is validated (container + size) and held only in
    memory; no bytes are logged, stored, or echoed — only the SHA-256
    digest is returned for provenance. If preflight fails or the configured
    provider has no video support, the response honestly reports that and
    never guesses observations. Movement observations are confidence-tagged
    candidates for user review; nothing is saved by this service.
    """
    try:
        return await orchestrator.analyze_video(
            data_base64=body.video.data_base64,
            mime_type=body.video.mime_type,
            exercise=body.exercise,
            camera_view=body.camera_view,
        )
    except VideoError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/api/ai/video/confirm", response_model=VideoConfirmationResponse)
async def video_confirm(
    body: VideoConfirmationRequest,
    identity: Identity | None = Depends(get_identity),
) -> VideoConfirmationResponse:
    """Validate selected/corrected movement observations and return a payload.

    Deterministic and stateless (no model call, no persistence): verifies
    draft/observation integrity ids, re-normalizes corrections safely,
    rejects unknown/tampered selections, and returns only confirmed
    observations ready for FormaBackend. ``saved`` is always False; the
    backend owns storage, retention, and deletion.
    """
    try:
        confirmation = build_video_confirmation(body)
    except VideoConfirmationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - malformed draft payload
        raise HTTPException(
            status_code=422, detail=f"Invalid video analysis draft: {exc}"
        ) from exc
    return VideoConfirmationResponse(
        feature="video_confirmation",
        summary=confirmation["summary"],
        observations=confirmation["observations"],
        recommendations=confirmation["recommendations"],
        limitations=confirmation["limitations"],
        source_record_ids=confirmation["source_record_ids"],
        generated_at=datetime.now(timezone.utc).isoformat(),
        requires_user_confirmation=False,
        saved=False,
        selected_observation_ids=confirmation["selected_observation_ids"],
        confirmed_observations=confirmation["confirmed_observations"],
        execution_payload=confirmation["execution_payload"],
    )


# --------------------------------------------------------------------------
# DEV/DEMO ONLY simulated FormaBackend endpoints. Disabled by default; the
# real backend owns storage, apply, retention, and deletion. These exist so
# the app can exercise complete flows before backend endpoints ship.
# --------------------------------------------------------------------------


def _require_simulated_backend() -> None:
    if not is_simulated_backend_enabled():
        raise HTTPException(
            status_code=404,
            detail=(
                "Simulated dev backend is disabled. Set "
                "FORMA_DEV_MOCK_BACKEND=true for local dev/demo only."
            ),
        )


def _simulated_user_id(identity: Identity | None) -> str:
    return identity.user_id if identity is not None else dev_user_id()


@router.post(
    "/api/ai/dev/backend/inbody/reports",
    response_model=SimulatedInBodySaveResponse,
)
async def dev_simulated_inbody_save(
    body: InBodyExecutionPayload,
    identity: Identity | None = Depends(get_identity),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict:
    """DEV/DEMO ONLY: mimic ``POST /api/inbody/reports`` in memory.

    Stores confirmed fields only (never image bytes) under the current user,
    tags every response ``simulated: true``, and resets on restart.
    """
    _require_simulated_backend()
    try:
        return save_inbody_report(
            _simulated_user_id(identity),
            body,
            idempotency_key=idempotency_key,
        )
    except SimulatedBackendError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get(
    "/api/ai/dev/backend/inbody/reports",
    response_model=SimulatedInBodyListResponse,
)
async def dev_simulated_inbody_list(
    identity: Identity | None = Depends(get_identity),
) -> dict:
    """DEV/DEMO ONLY: mimic ``GET /api/inbody/reports`` for the current user."""
    _require_simulated_backend()
    return list_inbody_reports(_simulated_user_id(identity))


@router.delete(
    "/api/ai/dev/backend/inbody/reports/{report_id}",
    response_model=SimulatedInBodyDeleteResponse,
)
async def dev_simulated_inbody_delete(
    report_id: str,
    identity: Identity | None = Depends(get_identity),
) -> dict:
    """DEV/DEMO ONLY: mimic explicit deletion of a simulated report."""
    _require_simulated_backend()
    return delete_inbody_report(_simulated_user_id(identity), report_id)


@router.post(
    "/api/ai/dev/backend/training-plan/apply",
    response_model=SimulatedPlanApplyResponse,
)
async def dev_simulated_training_plan_apply(
    body: PlanExecutionPayload,
    identity: Identity | None = Depends(get_identity),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict:
    """DEV/DEMO ONLY: mimic ``POST /api/training-plan/apply`` in memory.

    Re-checks stable change ids and idempotency, tags responses
    ``simulated: true``, and resets on restart.
    """
    _require_simulated_backend()
    try:
        return apply_training_plan(
            _simulated_user_id(identity),
            body,
            idempotency_key=idempotency_key,
        )
    except SimulatedBackendError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post(
    "/api/ai/dev/backend/video/analyses",
    response_model=SimulatedVideoSaveResponse,
)
async def dev_simulated_video_save(
    body: VideoExecutionPayload,
    identity: Identity | None = Depends(get_identity),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict:
    """DEV/DEMO ONLY: mimic ``POST /api/video/analyses`` in memory.

    Stores confirmed observations only (never video bytes) under the current
    user, tags every response ``simulated: true``, and resets on restart.
    """
    _require_simulated_backend()
    try:
        return save_video_analysis(
            _simulated_user_id(identity),
            body,
            idempotency_key=idempotency_key,
        )
    except SimulatedBackendError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get(
    "/api/ai/dev/backend/video/analyses",
    response_model=SimulatedVideoListResponse,
)
async def dev_simulated_video_list(
    identity: Identity | None = Depends(get_identity),
) -> dict:
    """DEV/DEMO ONLY: mimic ``GET /api/video/analyses`` for the current user."""
    _require_simulated_backend()
    return list_video_analyses(_simulated_user_id(identity))


@router.delete(
    "/api/ai/dev/backend/video/analyses/{analysis_id}",
    response_model=SimulatedVideoDeleteResponse,
)
async def dev_simulated_video_delete(
    analysis_id: str,
    identity: Identity | None = Depends(get_identity),
) -> dict:
    """DEV/DEMO ONLY: mimic explicit deletion of a simulated video analysis."""
    _require_simulated_backend()
    return delete_video_analysis(_simulated_user_id(identity), analysis_id)


@router.post("/api/ai/supplements/info", response_model=SupplementInfoResponse)
async def supplement_info(
    body: SupplementInfoRequest,
    identity: Identity | None = Depends(get_identity),
    orchestrator: Orchestrator = Depends(get_orchestrator),
) -> SupplementInfoResponse:
    """General, evidence-aware supplement information (spec §9).

    Names are user-stated labels only; there is no backend supplement
    entity, no personal medical advice, no dosing, and no persistence.
    """
    try:
        return await orchestrator.supplement_info(
            body.supplements, question=body.question
        )
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/api/ai/feedback", response_model=FeedbackResponse)
async def feedback(
    body: FeedbackRequest,
    identity: Identity | None = Depends(get_identity),
) -> FeedbackResponse:
    """Record user feedback (spec Phase 1). Bounded, in-process: metadata
    is logged, the store is a ring buffer, nothing leaves the service."""
    size = feedback_sink.record(
        feature=body.feature,
        helpful=body.helpful,
        comment=body.comment,
        failure_category=body.failure_category,
    )
    return FeedbackResponse(ok=True, count=size)


@router.get("/api/ai/feedback/review", response_model=FeedbackReviewResponse)
async def feedback_review(
    min_occurrences: int = Query(default=2, ge=1, le=50),
    identity: Identity | None = Depends(get_identity),
) -> FeedbackReviewResponse:
    """Redacted feedback review for the Phase 2 eval loop.

    Aggregates metadata only (feature, helpfulness, failure category) and
    returns recurring-failure candidates as human-review hints for adding
    golden cases. Comment text, user ids and free-form content are never
    stored, logged, or returned.
    """
    return FeedbackReviewResponse(**feedback_sink.redacted_review(
        min_occurrences=min_occurrences
    ))


@router.post("/api/ai/skills/run", response_model=SkillInvocationResponse)
async def run_skill(
    body: SkillInvocationRequest,
    identity: Identity | None = Depends(get_identity),
) -> SkillInvocationResponse:
    """Invoke a registered agentic skill by name.

    All registered skills compute deterministically in code (no model is
    called here); the dedicated insight endpoints layer model
    interpretation on top where needed. A skill that cannot run reports
    ``invalid_request`` with the missing payload key in ``data``.
    """
    result = execute_skill(
        SkillRequest(
            skill_name=body.skill_name,
            context=body.context,
            payload=body.payload,
        )
    )
    return SkillInvocationResponse(
        skill_name=result.skill_name,
        status=result.status,
        summary=result.summary,
        data=result.data,
    )
