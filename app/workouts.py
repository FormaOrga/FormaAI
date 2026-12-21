"""Workout review facts (Phase 2 preview) + preview sample history.

Same division of labour as `app/deterministic` and `app/nutrition`: every
number here is computed in code from ``WorkoutSummary`` rows (totals,
per-session volume, per-exercise aggregates, muscle emphasis apportioned
through the exercise catalogue, latest-vs-earlier trend). The model only
interprets the returned ``facts`` dict.

Data sources, in order:
1. ``GET /api/workouts`` from the backend (KI-06 — not shipped yet; the
   controller today only has single-workout ``GET /workouts/{id}``);
2. workouts supplied by the caller (same pattern as chat/meal insights);
3. **dev only** — ``sample_workouts()`` below, enabled by
   ``FORMA_DEV_SAMPLE_WORKOUTS=true``, always labelled PREVIEW in
   ``limitations`` so synthetic history can never pass as real data.

The sample exercises use ids from the offline catalogue mirror
(``app/data/catalogue_seed.json``) so muscle emphasis resolves offline.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from app.deterministic import muscle_emphasis, session_summary
from app.schemas import WorkoutExSummary, WorkoutSummary


# --------------------------------------------------------------------------
# Preview dataset (dev only; NOT user data)
# --------------------------------------------------------------------------


def _at(days_ago: int, hour: int = 18) -> str:
    d = date.today() - timedelta(days=days_ago)
    return datetime.combine(d, time(hour, 0)).isoformat()


def sample_workouts() -> list[WorkoutSummary]:
    """Three synthetic chest-focused sessions over the last ~2 weeks with a
    mild, realistic upward progression. Only used when
    FORMA_DEV_SAMPLE_WORKOUTS=true or in tests — never silently in prod."""
    rows = [
        {
            "id": "sample-workout-a",
            "date": _at(9, 18),
            "duration_minutes": 62.0,
            "notes": "felt strong, focused on controlled tempo",
            "total_exercises": 3,
            "total_sets": 10,
            "exercises": [
                {
                    "exercise_id": "seed-barbell-bench-press",
                    "exercise_name": "Barbell Bench Press",
                    "order": 1,
                    "total_volume": 1920.0,  # 4 x 8 x 60 kg
                    "best_set": 480.0,
                    "rpe_max": 7.5,
                },
                {
                    "exercise_id": "seed-barbell-incline-bench-press",
                    "exercise_name": "Barbell Incline Bench Press",
                    "order": 2,
                    "total_volume": 1080.0,  # 3 x 8 x 45 kg
                    "best_set": 360.0,
                    "rpe_max": 7.5,
                },
                {
                    "exercise_id": "seed-cable-chest-fly",
                    "exercise_name": "Cable Chest Fly",
                    "order": 3,
                    "total_volume": 540.0,  # 3 x 12 x 15 kg
                    "best_set": 180.0,
                    "rpe_max": 7.0,
                },
            ],
        },
        {
            "id": "sample-workout-b",
            "date": _at(5, 18),
            "duration_minutes": 65.0,
            "notes": None,
            "total_exercises": 3,
            "total_sets": 10,
            "exercises": [
                {
                    "exercise_id": "seed-barbell-bench-press",
                    "exercise_name": "Barbell Bench Press",
                    "order": 1,
                    "total_volume": 2000.0,  # 4 x 8 x 62.5 kg
                    "best_set": 500.0,
                    "rpe_max": 8.0,
                },
                {
                    "exercise_id": "seed-dumbbell-bench-press",
                    "exercise_name": "Dumbbell Bench Press",
                    "order": 2,
                    "total_volume": 660.0,  # 3 x 10 x 22 kg
                    "best_set": 220.0,
                    "rpe_max": 8.0,
                },
                {
                    "exercise_id": "seed-machine-chest-fly",
                    "exercise_name": "Machine Chest Fly",
                    "order": 3,
                    "total_volume": 1080.0,  # 3 x 12 x 30 kg
                    "best_set": 360.0,
                    "rpe_max": 7.5,
                },
            ],
        },
        {
            "id": "sample-workout-c",
            "date": _at(2, 18),
            "duration_minutes": 58.0,
            "notes": "last set of bench felt heavy",
            "total_exercises": 4,
            "total_sets": 13,
            "exercises": [
                {
                    "exercise_id": "seed-barbell-bench-press",
                    "exercise_name": "Barbell Bench Press",
                    "order": 1,
                    "total_volume": 2240.0,  # 4 x 8 x 70 kg
                    "best_set": 560.0,
                    "rpe_max": 8.5,
                },
                {
                    "exercise_id": "seed-incline-dumbbell-press",
                    "exercise_name": "Incline Dumbbell Press",
                    "order": 2,
                    "total_volume": 780.0,  # 3 x 10 x 26 kg
                    "best_set": 260.0,
                    "rpe_max": 8.0,
                },
                {
                    "exercise_id": "seed-low-to-high-cable-fly",
                    "exercise_name": "Low To High Cable Fly",
                    "order": 3,
                    "total_volume": 540.0,  # 3 x 12 x 15 kg
                    "best_set": 180.0,
                    "rpe_max": 7.5,
                },
                {
                    "exercise_id": "seed-chest-dips",
                    "exercise_name": "Chest Dips",
                    "order": 4,
                    "total_volume": 240.0,  # 3 x 8 x 10 kg added
                    "best_set": 80.0,
                    "rpe_max": 8.0,
                },
            ],
        },
    ]
    return [WorkoutSummary.model_validate(r) for r in rows]


# --------------------------------------------------------------------------
# Date-window filtering
# --------------------------------------------------------------------------


def filter_recent_workouts(days: int, workouts: list[WorkoutSummary]) -> list[WorkoutSummary]:
    """Keep workouts dated within the last `days` days (both inclusive).
    Rows with an unparseable date are kept (cannot verify)."""
    oldest = date.today() - timedelta(days=days - 1)
    out: list[WorkoutSummary] = []
    for w in workouts:
        try:
            day: date | None = date.fromisoformat(str(w.date)[:10])
        except ValueError:
            day = None
        if day is None or day >= oldest:
            out.append(w)
    return out


# --------------------------------------------------------------------------
# Deterministic math — the model sees this dict, never raw logs to add up
# --------------------------------------------------------------------------


def _trend(sessions: list[dict]) -> dict | None:
    """Latest session vs the mean of earlier ones (only when ≥2 sessions
    and both sides have the metric)."""
    if len(sessions) < 2:
        return None
    latest, earlier = sessions[-1], sessions[:-1]
    out: dict[str, float] = {}

    prev_vol = [s["volume_kg"] for s in earlier if s["volume_kg"]]
    if prev_vol and latest["volume_kg"]:
        avg = sum(prev_vol) / len(prev_vol)
        out["previous_avg_volume_kg"] = round(avg, 1)
        out["volume_change_pct"] = round((latest["volume_kg"] / avg - 1) * 100, 1)

    prev_dur = [s["duration_minutes"] for s in earlier if s["duration_minutes"]]
    if prev_dur and latest["duration_minutes"]:
        avg_d = sum(prev_dur) / len(prev_dur)
        out["previous_avg_duration_minutes"] = round(avg_d, 1)
        out["duration_change_pct"] = round(
            (latest["duration_minutes"] / avg_d - 1) * 100, 1
        )
    return out or None


def workout_review_facts(
    workouts: list[WorkoutSummary],
    exercise_muscle_volumes: dict[str, dict[int, float]],
) -> dict:
    """Code-computed facts for a workout review over a set of sessions.

    ``exercise_muscle_volumes`` maps exercise id -> {muscle enum:
    percentage contribution} from the catalogue (live or mirror). Exercises
    not in the catalogue simply contribute no muscle attribution.
    """
    ordered = sorted(workouts, key=lambda w: w.date or "")
    summary = session_summary(ordered)
    training_days = sorted({w.date[:10] for w in ordered if w.date})
    muscle = muscle_emphasis(ordered, exercise_muscle_volumes)

    # Per-exercise aggregates across the window.
    by_exercise: dict[str, dict] = {}
    for w in ordered:
        for ex in w.exercises:
            if not ex.exercise_id:
                continue
            row = by_exercise.setdefault(
                ex.exercise_id,
                {
                    "exercise_id": ex.exercise_id,
                    "exercise_name": ex.exercise_name or ex.exercise_id,
                    "total_volume_kg": 0.0,
                    "best_set": None,
                    "rpe_max": None,
                    "appearances": 0,
                },
            )
            row["appearances"] += 1
            if ex.total_volume:
                row["total_volume_kg"] += ex.total_volume
            if ex.best_set is not None and (
                row["best_set"] is None or ex.best_set > row["best_set"]
            ):
                row["best_set"] = ex.best_set
            if ex.rpe_max is not None and (
                row["rpe_max"] is None or ex.rpe_max > row["rpe_max"]
            ):
                row["rpe_max"] = ex.rpe_max

    top_exercises = sorted(
        by_exercise.values(), key=lambda r: -r["total_volume_kg"]
    )[:5]
    for row in top_exercises:
        row["total_volume_kg"] = round(row["total_volume_kg"], 1)

    sessions: list[dict] = []
    for w in ordered:
        vol = sum((ex.total_volume or 0.0) for ex in w.exercises)
        sessions.append(
            {
                "id": w.id,
                "date": (w.date or "")[:10],
                "duration_minutes": w.duration_minutes,
                "total_sets": w.total_sets,
                "total_exercises": w.total_exercises or len(w.exercises),
                "volume_kg": round(vol, 1),
            }
        )

    return {
        **summary,
        "days_trained": len(training_days),
        "training_days": training_days,
        "muscle_volume_kg": muscle,
        "top_exercises": top_exercises,
        "sessions": sessions,
        "trend": _trend(sessions),
    }
