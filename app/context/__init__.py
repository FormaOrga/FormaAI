"""Client that fetches authorized user context from the Forma backend.

This is *scoped retrieval* (spec §12.2): we pull only what a given feature
needs, for the authenticated user, and we always forward the user's own
JWT so the backend enforces ownership.

Graceful degradation is a design rule, not an afterthought: several
backend endpoints are still open work items in Forma.md (meals, hydration,
progress, user profile). The exercise catalogue (KI-04) and the paged
workout list (KI-06) have shipped; when any of the still-missing endpoints
is absent we fall back to an offline mirror and record a transparency note
instead of failing.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from app.schemas import (
    Exercise,
    MealEntry,
    MuscleInvolvement,
    ProgressEntry,
    UserContext,
    WaterEntry,
    WorkoutSummary,
)
from app.settings import get_forma_settings
from app.utils.logging import get_logger

logger = get_logger(__name__)

# Offline mirror of the backend's exercise seed (FormaBackend
# DataSeeder.cs). Retained as a fallback if the live GET /api/exercises
# (KI-04, shipped) is unreachable or returns a malformed payload.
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
    meals: list[MealEntry] = field(default_factory=list)
    hydration: list[WaterEntry] = field(default_factory=list)
    progress: list[ProgressEntry] = field(default_factory=list)
    # Human-readable notes for missing/incomplete data, fed to the model
    # and surfaced to the user.
    limitations: list[str] = field(default_factory=list)
    source_record_ids: list[str] = field(default_factory=list)
    # Provenance: True when the exercise data came from the live backend,
    # False when it came from the offline seed mirror.
    catalogue_is_live: bool = False
    # True when workouts came from the dev-only synthetic sample
    # (FORMA_DEV_SAMPLE_WORKOUTS=true), never from the backend.
    workouts_is_preview: bool = False
    # True when meals/hydration came from the offline preview sample
    # (no backend endpoint yet) rather than the user's logged records.
    nutrition_is_preview: bool = False
    hydration_is_preview: bool = False
    # True when measurements came from the dev-only synthetic progress
    # sample (FORMA_DEV_SAMPLE_PROGRESS=true).
    progress_is_preview: bool = False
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
            token = bearer_token.strip()
            if token.lower().startswith("bearer "):
                # Already formatted (e.g. Identity.token holds the raw
                # Authorization header): normalize the prefix, don't
                # double it.
                headers["Authorization"] = (
                    "Bearer " + token[len("bearer "):].strip()
                )
            else:
                headers["Authorization"] = f"Bearer {token}"
        return headers

    async def _get(
        self, client: httpx.AsyncClient, path: str, token: str | None
    ) -> dict[str, Any] | list[Any] | None:
        """GET a JSON object or bare array; None on 404/405 (endpoint not
        built yet), {} on an empty 200; logs and returns None on other
        errors."""
        try:
            resp = await client.get(f"{self.base_url}{path}", headers=self._headers(token))
        except httpx.HTTPError as exc:
            logger.warning("forma backend %s unreachable: %s", path, exc)
            return None
        if resp.status_code in (200, 201):
            if not resp.content:
                return {}
            data: Any = resp.json()
            return data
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
        meals: bool = False,
        hydration: bool = False,
        progress: bool = False,
        user_profile: bool = True,
    ) -> RetrievedContext:
        ctx = RetrievedContext()
        if exercise_ids:
            ctx.requested_ids = list(exercise_ids)
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            # 1. Exercise catalogue (KI-04, shipped FORMA-20): the real
            # endpoint returns a bare JSON array of ExerciseResponse rows.
            ex = (
                await self._get(client, "/api/exercises", token)
                if token and exercises
                else None
            )
            ex_rows: Any = (
                ex
                if isinstance(ex, list)
                else ex.get("exercises")
                if isinstance(ex, dict)
                else None
            )
            if isinstance(ex_rows, list) and ex_rows:
                ctx.exercises = _parse_exercises(ex_rows)
                if ctx.exercises:
                    ctx.catalogue_is_live = True
                if exercise_ids:
                    keep = {e.lower() for e in exercise_ids}
                    ctx.exercises = [e for e in ctx.exercises if e.id.lower() in keep]
                if not ctx.exercises and exercise_ids:
                    # Live catalogue parsed but none of the requested ids
                    # were present (renumbered seed?): keep the gap honest
                    # rather than silently answering from the mirror.
                    ctx.limitations.append(
                        "The live exercise catalogue did not include the "
                        "requested exercise id(s); exercise facts for this "
                        "request are limited."
                    )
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

            # 2. Recent workouts (KI-06, shipped FORMA-22): paged
            # GET /api/workouts?page=N&pageSize=N.
            if recent_workouts:
                wo = (
                    await self._get(client, "/api/workouts", token)
                    if token
                    else None
                )
                wo_rows: Any = wo.get("workouts") if isinstance(wo, dict) else None
                if isinstance(wo_rows, list) and wo_rows:
                    ctx.workouts = _parse_workouts(wo_rows)
                    ctx.source_record_ids = [w.id for w in ctx.workouts]
                elif isinstance(wo_rows, list):
                    # Endpoint is live, but the user has no workouts yet.
                    # That is a real (empty) history, not a missing feature.
                    ctx.workouts = []
                    ctx.limitations.append(
                        "No workouts are logged on the backend yet, so no "
                        "performance facts are included."
                    )
                elif (
                    get_forma_settings().dev_sample_workouts
                    or get_forma_settings().dev_mock_backend
                ):
                    # Explicit dev/demo opt-in (FORMA_DEV_SAMPLE_WORKOUTS or
                    # the umbrella FORMA_DEV_MOCK_BACKEND): synthetic data,
                    # always flagged so it cannot pass as real.
                    from app.workouts import sample_workouts

                    ctx.workouts = sample_workouts()
                    ctx.workouts_is_preview = True
                    ctx.source_record_ids = [w.id for w in ctx.workouts]
                    ctx.limitations.append(
                        "Workout history comes from PREVIEW sample data "
                        "(dev sample/simulated backend flag), not the user's "
                        "real training record."
                    )
                else:
                    # Endpoint not reachable for this request (no token,
                    # 404/405, network error); we cannot distinguish "not
                    # logged" from a backend that moved on.
                    ctx.limitations.append(
                        "Workout history is not available from the backend "
                        "yet; it could not be reached for this request."
                    )

            # 3. Meals / hydration (no controllers in the backend yet).
            # Requested only when the caller's scope asks for them
            # (ContextScope.nutrition / .hydration) or an insight endpoint
            # needs the data; fall back to the flagged preview sample.
            if meals:
                parsed = (
                    _parse_meals(await self._get(client, "/api/meals", token))
                    if token
                    else []
                )
                if parsed:
                    ctx.meals = parsed
                else:
                    from app.nutrition import sample_meals

                    ctx.meals = sample_meals()
                    ctx.nutrition_is_preview = True
                    ctx.limitations.append(
                        "Meal data comes from PREVIEW sample data, not the "
                        "user's real logs; the backend has no meal endpoint "
                        "yet."
                    )
            if hydration:
                parsed_w = (
                    _parse_water(await self._get(client, "/api/hydration", token))
                    if token
                    else []
                )
                if parsed_w:
                    ctx.hydration = parsed_w
                else:
                    from app.nutrition import sample_hydration

                    ctx.hydration = sample_hydration()
                    ctx.hydration_is_preview = True
                    ctx.limitations.append(
                        "Hydration data comes from PREVIEW sample data, not "
                        "the user's real logs; the backend has no hydration "
                        "endpoint yet."
                    )

            # 3b. Body measurements (no progress endpoint/entity yet).
            # Opt-in via scope.progress; dev-only synthetic sample gated
            # by FORMA_DEV_SAMPLE_PROGRESS, always flagged PREVIEW.
            if progress:
                raw_p = (
                    await self._get(client, "/api/progress", token)
                    if token
                    else None
                )
                parsed_p = _parse_progress(raw_p)
                if parsed_p:
                    ctx.progress = parsed_p
                elif (
                    get_forma_settings().dev_sample_progress
                    or get_forma_settings().dev_mock_backend
                ):
                    from app.progress import sample_progress

                    ctx.progress = sample_progress()
                    ctx.progress_is_preview = True
                    ctx.limitations.append(
                        "Progress data comes from PREVIEW sample "
                        "measurements, not the user's real records; the "
                        "backend has no progress endpoint yet."
                    )
                else:
                    ctx.limitations.append(
                        "Progress measurements are not available from the "
                        "backend yet; no measurement facts are included."
                    )

            # 4. User context: no GET /users/me endpoint exists today, so
            # the user's goal/equipment are only known if the caller
            # supplies them (future) or the client includes them. Keep the
            # hook here for when the backend ships a profile read.
            if user_profile:
                u = (
                    await self._get(client, "/api/users/me", token)
                    if token
                    else None
                )
                if u and isinstance(u, dict):
                    ctx.user = self._map_user(u)
                elif get_forma_settings().dev_mock_backend:
                    # Clearly-labelled simulated profile so dev flows can
                    # exercise goal/equipment context before /users/me ships.
                    ctx.user = UserContext(
                        id="simulated-dev-user",
                        goal=3,
                        goal_name="build muscle",
                        equipment=["barbell", "dumbbells", "bodyweight"],
                    )
                    ctx.limitations.append(
                        "User profile comes from the simulated dev backend "
                        "(FORMA_DEV_MOCK_BACKEND=true), not a real account; "
                        "backend GET /api/users/me is not shipped yet."
                    )

        return ctx

    # ------------------------------------------------------------------
    # Scoped reads for the nutrition/hydration insights (Phase 1).
    # Both endpoints are missing in the backend today (the entities
    # `Meal`/`MealFoodItem`/`FoodItem`/`WaterIntake` exist, but no
    # controllers expose them). These helpers are written against the DTO
    # contract proposed to the backend (see ARCHITECTURE.md) and degrade
    # to an empty list on any miss — the caller then falls back to
    # client-supplied or preview data.
    # ------------------------------------------------------------------
    async def fetch_meals(self, token: str | None) -> list[MealEntry]:
        if not token:
            return []
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            raw = await self._get(client, "/api/meals", token)
        return _parse_meals(raw)

    async def fetch_water(self, token: str | None) -> list[WaterEntry]:
        if not token:
            return []
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            raw = await self._get(client, "/api/hydration", token)
        return _parse_water(raw)

    async def fetch_progress(self, token: str | None) -> list[ProgressEntry]:
        """GET /api/progress (not shipped; no measurement entity exists
        in the backend yet). Written to the proposed DTO contract."""
        if not token:
            return []
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            raw = await self._get(client, "/api/progress", token)
        return _parse_progress(raw)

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


def _first_key(d: dict[str, Any], *names: str) -> Any:
    for n in names:
        if n in d:
            return d[n]
    return None


def _parse_exercises(rows: list[Any]) -> list[Exercise]:
    """Map ``GET /api/exercises`` rows into validated exercises.

    Accepts the real FormaBackend ``ExerciseResponse`` shape (camelCase,
    ``muscles[]`` with ``muscle``/``muscleName``/``percentageContribution``)
    as well as our own snake_case seed shape. Rows that fail validation
    are skipped with a warning, never fatal.
    """
    out: list[Exercise] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        raw_inv = row.get("muscle_involvements")
        if raw_inv is None:
            raw_inv = row.get("muscles") or []
        candidates = []
        for inv in raw_inv:
            if not isinstance(inv, dict):
                continue
            candidates.append(
                {
                    "muscle": inv.get("muscle"),
                    "percentage_contribution": inv.get(
                        "percentage_contribution", inv.get("percentageContribution")
                    ),
                    "name": inv.get("muscle_name", inv.get("muscleName")),
                }
            )
        try:
            name = row.get("name") or ""
            if not name:  # a row without a name is unusable -> skipped
                logger.warning(
                    "skipping exercise row %r: missing name", row.get("id")
                )
                continue
            out.append(
                Exercise(
                    id=str(row.get("id") or ""),
                    name=str(name),
                    equipment=row.get("equipment") or "",
                    difficulty=row.get("difficulty") or "",
                    muscle_involvements=[
                        MuscleInvolvement.model_validate(c)
                        for c in candidates
                        if c["muscle"] is not None
                        and c["percentage_contribution"] is not None
                    ],
                )
            )
        except Exception as exc:  # noqa: BLE001 - one bad row must not kill the file
            logger.warning("skipping invalid exercise row %r: %s", row.get("id"), exc)
    return out


def _parse_workouts(rows: list[Any]) -> list[WorkoutSummary]:
    """Map ``GET /api/workouts`` rows into validated summaries.

    Accepts the real FormaBackend ``WorkoutSummaryResponse`` shape
    (camelCase) and our own snake_case mirror shape alike. Rows that fail
    validation are skipped with a warning, never fatal.
    """
    out: list[WorkoutSummary] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            out.append(WorkoutSummary.model_validate(row))
        except Exception as exc:  # noqa: BLE001 - one bad row must not kill the list
            logger.warning("skipping invalid workout row %r: %s", row.get("id"), exc)
    return out


def _meal_type_value(raw: Any) -> str | None:
    """Normalize a meal type enum (numeric or named) to a string label."""
    if raw is None:
        return None
    if isinstance(raw, bool):
        return str(raw).lower()
    if isinstance(raw, int):
        names = {0: "breakfast", 1: "lunch", 2: "dinner", 3: "snack"}
        return names.get(raw, f"type {raw}")
    text = str(raw).strip()
    if text.isdigit():
        return _meal_type_value(int(text))
    return text or None


def _parse_meals(raw: Any) -> list[MealEntry]:
    """Map a `GET /meals` body into validated entries (lenient shapes).

    Accepts a bare list or `{"meals": [...]}` and the FormaBackend entity
    shape (`mealFoodItems[].foodItem` with `calories`/`protein`/
    `carbohydrates`/`fats` per 100 g) as well as the proposed DTO shape
    (`items[].food` or flattened `*Per100g` fields). Numeric `MealType`
    enums and camelCase/snake_case dates are both accepted. Rows that
    fail validation are skipped with a warning, never fatal.
    """
    if isinstance(raw, list):
        rows: Any = raw
    elif isinstance(raw, dict):
        rows = raw.get("meals") or raw.get("items") or raw.get("entries")
    else:
        return []
    if not isinstance(rows, list):
        return []
    out: list[MealEntry] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        items: list[dict[str, Any]] = []
        for item in (
            _first_key(row, "items", "mealFoodItems", "foods") or []
        ):
            if not isinstance(item, dict):
                continue
            nested = item.get("food") or item.get("foodItem")
            f = nested if isinstance(nested, dict) else {}
            merged = {**f, **item}
            items.append(
                {
                    "name": _first_key(merged, "name") or "",
                    "quantity_grams": _first_key(
                        merged, "quantity_grams", "quantityGrams", "quantity"
                    ),
                    "calories_per_100g": _first_key(
                        merged, "calories_per_100g", "caloriesPer100g", "calories"
                    ),
                    "protein_per_100g": _first_key(
                        merged, "protein_per_100g", "proteinPer100g", "protein"
                    ),
                    "carbs_per_100g": _first_key(
                        merged,
                        "carbs_per_100g",
                        "carbsPer100g",
                        "carbohydratesPer100g",
                        "carbohydrates",
                    ),
                    "fats_per_100g": _first_key(
                        merged, "fats_per_100g", "fatsPer100g", "fats", "fat"
                    ),
                }
            )
        try:
            out.append(
                MealEntry(
                    id=str(_first_key(row, "id") or ""),
                    logged_at=str(_first_key(row, "logged_at", "loggedAt") or ""),
                    type=_meal_type_value(_first_key(row, "type")),
                    notes=_first_key(row, "notes"),
                    foods=items,
                )
            )
        except Exception as exc:  # noqa: BLE001 - one bad row must not kill the list
            logger.warning("skipping invalid meal row %r: %s", row.get("id"), exc)
    return out


def _parse_water(raw: Any) -> list[WaterEntry]:
    if isinstance(raw, list):
        rows: Any = raw
    elif isinstance(raw, dict):
        rows = raw.get("water") or raw.get("intake") or raw.get("entries") or raw.get("logs")
    else:
        return []
    if not isinstance(rows, list):
        return []
    out: list[WaterEntry] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            out.append(
                WaterEntry(
                    id=str(_first_key(row, "id") or ""),
                    logged_at=str(_first_key(row, "logged_at", "loggedAt") or ""),
                    amount_ml=_first_key(row, "amount_ml", "amountMl", "amount"),
                )
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("skipping invalid water row %r: %s", row.get("id"), exc)
    return out


def _parse_progress(raw: Any) -> list[ProgressEntry]:
    """Map a `GET /progress` body into measurement entries.

    Accepts a bare list or ``{"entries"|"measurements"|"progress": [...]}``.
    Rows need ``date``, ``metric`` and numeric ``value`` (camelCase or
    snake_case); bad rows are skipped, never fatal.
    """
    if isinstance(raw, list):
        rows: Any = raw
    elif isinstance(raw, dict):
        rows = (
            raw.get("entries")
            or raw.get("measurements")
            or raw.get("progress")
            or []
        )
    else:
        return []
    if not isinstance(rows, list):
        return []
    out: list[ProgressEntry] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            out.append(
                ProgressEntry(
                    id=str(_first_key(row, "id") or ""),
                    date=str(_first_key(row, "date", "recorded_at", "recordedAt") or ""),
                    metric=str(_first_key(row, "metric", "name", "type") or ""),
                    value=_first_key(row, "value", "amount"),
                )
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("skipping invalid progress row %r: %s", row.get("id"), exc)
    return out
