"""HTTP API for the Forma AI service (FastAPI).

Endpoints (Phase 1):
  GET  /health                    liveness + provider status
  POST /api/ai/chat               grounded assistant answer
  POST /api/ai/exercise-compare   structured exercise comparison

Auth: every ``/api/ai/*`` route requires a valid Forma-issued JWT unless
``AUTH_ENFORCE_JWT=false`` (local development). The token is validated
against the SAME secret/issuer/audience as the ASP.NET Core backend, and
forwarded to the backend so ownership rules apply server-side.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException

from app.auth import AuthenticationError, Identity, get_identity
from app.context import FormaClient
from app.orchestrator import Orchestrator
from app.providers import ProviderError
from app.providers.factory import build_provider
from app.schemas import (
    ChatRequest,
    ChatResponse,
    ExerciseComparisonRequest,
    ExerciseComparisonResponse,
    UserContext,
)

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
