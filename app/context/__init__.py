"""Client that fetches authorized user context from the Forma backend.

This is *scoped retrieval* (spec §12.2): we pull only what a given feature
needs, for the authenticated user, and we always forward the user's own
JWT so the backend enforces ownership.

Graceful degradation is a design rule, not an afterthought: several
backend endpoints are still open work items in Forma.md (KI-04 exercise
catalogue, KI-06 workout list). When one is missing we fall back to an
offline mirror and record a transparency note instead of failing.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from app.schemas import Exercise, UserContext, WorkoutSummary
from app.settings import get_forma_settings
from app.utils.logging import get_logger

logger = get_logger(__name__)

# Offline mirror of the backend's exercise seed (FormaBackend
# DataSeeder.cs). Used ONLY while GET /exercises (KI-04) is not shipped.
_SEED_FILE = Path(__file__).resolve().parents[1] / "data" / "catalogue_seed.json"
# (parents[1] from this file is the `app` package root.)


def load_offline_catalogue() -> list[Exercise]:
    """Load the offline exercise catalogue (best effort)."""
    try:
        raw = json.loads(_SEED_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("offline catalogue unavailable: %s", exc)
        return []
    out: list[Exercise] = []
    for entry in raw:
        try:
            out.append(Exercise.model_validate(entry))
        except Exception as exc:  # noqa: BLE001 - one bad row must not kill the file
            logger.warning("skipping invalid catalogue row %r: %s", entry.get("name"), exc)
    return out


@dataclass
class RetrievedContext:
    """Everything we know for a user, plus soft gaps we hit along the way."""

    user: UserContext | None = None
    exercises: list[Exercise] = field(default_factory=list)
    workouts: list[WorkoutSummary] = field(default_factory=list)
    # Human-readable notes for missing/incomplete data, fed to the model
    # and surfaced to the user.
    limitations: list[str] = field(default_factory=list)
    source_record_ids: list[str] = field(default_factory=list)
    # Provenance: True when the exercise data came from the live backend,
    # False when it came from the offline seed mirror.
    catalogue_is_live: bool = False
    # The exercise ids the caller asked about (for features like compare).
    requested_ids: list[str] = field(default_factory=list)


class FormaClient:
    """Async client for the Forma ASP.NET Core API."""

    def __init__(self, timeout: float | None = None):
        cfg = get_forma_settings()
        self.base_url = cfg.api_url.rstrip("/")
        self.timeout = timeout or cfg.request_timeout

    # ------------------------------------------------------------------
    def _headers(self, bearer_token: str | None) -> dict[str, str]:
        headers: dict[str, str] = {}
        if bearer_token:
            headers["Authorization"] = f"Bearer {bearer_token}"
        return headers

    async def _get(
        self, client: httpx.AsyncClient, path: str, token: str | None
    ) -> dict[str, Any] | None:
        """GET a JSON object; None on 404/405 (endpoint not built yet),
        {} on 200; logs and returns None on other errors."""
        try:
            resp = await client.get(f"{self.base_url}{path}", headers=self._headers(token))
        except httpx.HTTPError as exc:
            logger.warning("forma backend %s unreachable: %s", path, exc)
            return None
        if resp.status_code in (200, 201):
            return resp.json() if resp.content else {}
        if resp.status_code in (404, 405):
            return None
        logger.warning("forma backend %s -> %s", path, resp.status_code)
        return None

    # ------------------------------------------------------------------
    async def gather(
        self,
        *,
        token: str | None = None,
        recent_workouts: bool = False,
        exercises: bool = True,
        exercise_ids: list[str] | None = None,
    ) -> RetrievedContext:
        ctx = RetrievedContext()
        if exercise_ids:
            ctx.requested_ids = list(exercise_ids)
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            # 1. Exercise catalogue (KI-04 — not shipped yet).
            ex = (
                await self._get(client, "/api/exercises", token)
                if token and exercises
                else None
            )
            if ex and isinstance(ex, dict) and ex.get("exercises"):
                ctx.exercises = [Exercise.model_validate(e) for e in ex["exercises"]]
                ctx.catalogue_is_live = True
                if exercise_ids:
                    keep = {e.lower() for e in exercise_ids}
                    ctx.exercises = [e for e in ctx.exercises if e.id.lower() in keep]
            elif not exercises:
                pass  # caller does not want exercise context
            else:
                ctx.exercises = load_offline_catalogue()
                ctx.catalogue_is_live = False
                ctx.limitations.append(
                    "Exercise facts come from a local catalogue mirror, "
                    "not the live backend; treat muscle data as reference "
                    "data for this user only."
                )
                if exercise_ids:
                    keep = {e.lower() for e in exercise_ids}
                    ctx.exercises = [e for e in ctx.exercises if e.id.lower() in keep]

            # 2. Recent workouts (KI-06 — not shipped yet; the controller
            # today only has single-workout GET /workouts/{id}).
            if recent_workouts:
                wo = (
                    await self._get(client, "/api/workouts", token)
                    if token
                    else None
                )
                if wo and isinstance(wo, dict) and wo.get("workouts"):
                    ctx.workouts = [WorkoutSummary.model_validate(w) for w in wo["workouts"]]
                    ctx.source_record_ids = [w.id for w in ctx.workouts]
                else:
                    ctx.limitations.append(
                        "Workout history is not available from the backend "
                        "yet; no performance facts are included."
                    )

            # 3. User context: no GET /users/me endpoint exists today, so
            # the user's goal/equipment are only known if the caller
            # supplies them (future) or the client includes them. Keep the
            # hook here for when the backend ships a profile read.
            if token:
                u = await self._get(client, "/api/users/me", token)
                if u and isinstance(u, dict):
                    ctx.user = self._map_user(u)

        return ctx

    @staticmethod
    def _map_user(raw: dict[str, Any]) -> UserContext | None:
        try:
            goal_raw = raw.get("goal")
            return UserContext(
                id=str(raw.get("userId") or raw.get("id") or ""),
                goal=int(goal_raw) if goal_raw is not None else 0,
                goal_name=raw.get("goalName"),
                training_since=raw.get("trainingSince"),
                equipment=list(raw.get("equipment") or []),
            )
        except (TypeError, ValueError) as exc:
            logger.warning("could not map user profile: %s", exc)
            return None
