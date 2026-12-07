"""Deterministic domain calculations (spec §12.3).

Anything we can compute reliably in code must NOT be left to the model:
totals, averages, deltas, muscle volume. The model interprets; it does not
arithmetic.
"""

from __future__ import annotations

from app.schemas import WorkoutSummary

GOAL_NAMES: dict[int, str] = {
    0: "lose weight",
    1: "fat loss",
    2: "maintain weight",
    3: "build muscle",
    4: "gain weight",
    5: "improve strength",
    6: "improve endurance",
    7: "body recomposition",
}

# Clean display names for the Forma `Muscle` enum (Forma.md §5.3).
# Sub-groups share names where the enum distinguishes heads; we keep the
# top-level names for readability.
MUSCLE_NAMES: dict[int, str] = {
    0: "chest", 1: "chest",
    2: "shoulders", 3: "shoulders", 4: "shoulders", 5: "shoulders",
    6: "biceps", 7: "biceps", 8: "biceps",
    9: "triceps", 10: "triceps", 11: "triceps",
    12: "forearms", 13: "forearms", 14: "forearms",
    **{i: "back" for i in range(15, 25)},
    **{i: "quadriceps" for i in range(25, 30)},
    30: "hamstrings", 31: "hamstrings", 32: "hamstrings",
    33: "calves", 34: "calves",
    35: "glutes", 36: "glutes", 37: "glutes",
    **{i: "adductors" for i in range(38, 42)},
    **{i: "core" for i in range(42, 47)},
    47: "neck", 48: "neck",
}


def muscle_name(value: int) -> str:
    return MUSCLE_NAMES.get(value, f"muscle-{value}")


def goal_name(goal: int | None) -> str:
    if goal is None:
        return "unspecified"
    return GOAL_NAMES.get(goal, f"goal {goal}")


def session_summary(workouts: list[WorkoutSummary]) -> dict:
    """Code-computed facts about recent training — never ask the model for
    arithmetic it can't verify."""
    count = len(workouts)
    minutes = sum(w.duration_minutes or 0 for w in workouts)
    volume = sum(ex.total_volume or 0 for w in workouts for ex in w.exercises)
    return {
        "workout_count": count,
        "total_minutes": minutes,
        "average_duration_minutes": round(minutes / count, 1) if count else 0,
        "total_volume_kg": round(volume, 1),
    }


def muscle_emphasis(
    workouts: list[WorkoutSummary],
    exercise_muscle_volumes: dict[str, dict[int, float]],
) -> dict[str, float]:
    """Aggregate weighted set volume per muscle across workouts.

    ``exercise_muscle_volumes`` maps exercise id -> {muscle enum value:
    percentage contribution}, resolved by the caller from the exercise
    catalogue. Returns muscle -> total contributed volume, highest first.
    """
    totals: dict[str, float] = {}
    for w in workouts:
        for ex in w.exercises:
            unit = ex.total_volume or 0
            for muscle_value, share in exercise_muscle_volumes.get(ex.exercise_id, {}).items():
                name = muscle_name(muscle_value)
                totals[name] = totals.get(name, 0.0) + unit * share / 100.0
    return {m: round(v, 1) for m, v in sorted(totals.items(), key=lambda kv: -kv[1])}


def primary_secondary(inv: list[tuple[int, float]]) -> tuple[list[str], list[str]]:
    """Split muscle involvement [(muscle, percentage)...] into primary
    (top contributors) and secondary list of display names.

    Different enum members can share a display name (e.g. both heads of
    the chest -> "chest"); contributions are summed per display name
    before ranking so a merged muscle is not listed twice.
    """
    if not inv:
        return [], []
    totals: dict[str, float] = {}
    for value, share in inv:
        name = muscle_name(value)
        totals[name] = totals.get(name, 0.0) + share
    ranked = sorted(totals.items(), key=lambda kv: -kv[1])
    # A muscle is "primary" when it carries at least ~40% of the exercise;
    # otherwise (no dominant mover) the single biggest one is primary.
    threshold = 40.0
    primary = [name for name, share in ranked if share >= threshold] or [ranked[0][0]]
    primary_names = set(primary)
    secondary = [name for name, _ in ranked if name not in primary_names]
    return primary, secondary
