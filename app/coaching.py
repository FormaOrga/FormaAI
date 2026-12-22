"""Deterministic cross-domain facts for optional coaching check-ins.

Spec §2/§17 Phase 2 describes *context-aware coaching workflows*: the
service may proactively surface an insight or prompt **only when the user
has enabled it and the evidence is sufficient**. This module is the
deterministic core for that feature: it reuses the same code-computed math
as the per-domain insights (``app.workouts``, ``app.nutrition``,
``app.progress``), assembles a domain-coverage map and derives conservative
focus signals. The model only interprets these facts; it never computes
numbers, invents missing logs, or decides whether enough evidence exists.

Rules kept here (and tested):

- Every number comes from a deterministic helper in another module.
- A domain with no usable records is reported in ``missing_domains`` and
  never filled with synthetic data (meal/water preview samples are not
  auto-filled for check-ins; workout/progress preview data is only included
  when the caller supplies it via the dev flags and is always labelled).
- ``evidence_sufficient`` is deterministic: at least two domains with usable
  records, or at least two usable records in one domain. Anything thinner
  produces an honest "not enough data" response without a model call.
- Signals are optional focus areas, each with ``grounded_on`` fact paths so
  the prompt (and tests) can verify provenance. They are conservative and
  non-prescriptive: no diagnosis, body-weight targets, or exact intakes.
"""

from __future__ import annotations

from typing import Any

from app.deterministic import goal_name
from app.nutrition import hydration_facts, nutrition_facts
from app.progress import progress_facts
from app.schemas import (
    MealEntry,
    ProgressEntry,
    WaterEntry,
    WorkoutSummary,
)
from app.workouts import workout_review_facts

DOMAIN_ORDER = ("workouts", "nutrition", "hydration", "progress")


def _parse_day(raw: Any):
    from datetime import date

    try:
        return date.fromisoformat(str(raw)[:10])
    except (TypeError, ValueError):
        return None


def _training_facts(
    workouts: list[WorkoutSummary],
    exercise_muscle_volumes: dict[str, dict[int, float]],
) -> dict[str, Any]:
    """Workout review facts plus the extra aggregates a check-in uses."""
    facts = dict(workout_review_facts(workouts, exercise_muscle_volumes))
    sessions = facts.get("sessions") or []

    parsed_days = sorted(
        d for d in (_parse_day(s.get("date", "")) for s in sessions) if d is not None
    )
    span_days: int | None = None
    rate_per_week: float | None = None
    if len(parsed_days) >= 2:
        span_days = (parsed_days[-1] - parsed_days[0]).days + 1
        if span_days > 0:
            rate_per_week = round(len(workouts) / span_days * 7, 1)
    facts["session_span_days"] = span_days
    facts["sessions_per_week"] = rate_per_week

    rpe_values = [
        ex.rpe_max
        for w in workouts
        for ex in w.exercises
        if ex.rpe_max is not None
    ]
    facts["max_rpe"] = max(rpe_values) if rpe_values else None

    muscle_volumes: dict[str, float] = facts.get("muscle_volume_kg") or {}
    attributed = sum(muscle_volumes.values()) if muscle_volumes else 0.0
    total_volume = facts.get("total_volume_kg") or 0.0
    coverage = (
        round(attributed / total_volume, 2)
        if total_volume > 0 and attributed > 0
        else None
    )
    top_muscle: str | None = None
    top_share: float | None = None
    if muscle_volumes and attributed > 0:
        top_muscle, top_vol = next(iter(muscle_volumes.items()))
        top_share = round(top_vol / attributed * 100, 1)
    facts["muscle_attribution_coverage"] = coverage
    facts["top_muscle"] = top_muscle
    facts["top_muscle_share_pct"] = top_share
    return facts


def _signal(area: str, domain: str, statement: str, grounded_on: list[str]) -> dict:
    return {
        "area": area,
        "domain": domain,
        "statement": statement,
        "grounded_on": grounded_on,
    }


def build_coaching_facts(
    *,
    days: int,
    workouts: list[WorkoutSummary],
    exercise_muscle_volumes: dict[str, dict[int, float]] | None = None,
    meals: list[MealEntry],
    hydration: list[WaterEntry],
    progress: list[ProgressEntry],
    protein_target_g: float | None = None,
    calories_target_kcal: float | None = None,
    hydration_target_ml: float | None = None,
    goal: int | None = None,
    preview_domains: list[str] | None = None,
) -> dict[str, Any]:
    """Assemble code-computed cross-domain facts for a check-in.

    All inputs are expected to be date-filtered by the caller for ``days``.
    """
    training = _training_facts(workouts, exercise_muscle_volumes or {})
    nutrition = nutrition_facts(meals)
    water = hydration_facts(hydration)
    trends = progress_facts(progress)

    training_available = training["workout_count"] > 0
    nutrition_available = nutrition["meal_count"] > 0
    hydration_available = water["entry_count"] > 0
    progress_available = trends["metric_count"] > 0

    available = [
        domain
        for domain, ok in (
            ("workouts", training_available),
            ("nutrition", nutrition_available),
            ("hydration", hydration_available),
            ("progress", progress_available),
        )
        if ok
    ]
    missing = [d for d in DOMAIN_ORDER if d not in available]

    usable_records = (
        (training["workout_count"] if training_available else 0)
        + (nutrition["meal_count"] if nutrition_available else 0)
        + (water["entry_count"] if hydration_available else 0)
        + (trends["reading_count"] if progress_available else 0)
    )
    evidence_sufficient = len(available) >= 2 or usable_records >= 2

    signals: list[dict[str, Any]] = []

    if training_available:
        count = training["workout_count"]
        if count == 1:
            signals.append(
                _signal(
                    "training_consistency",
                    "workouts",
                    (
                        f"Only {count} workout was logged in the last {days} "
                        "day(s); one session is too little to judge "
                        "consistency or readiness."
                    ),
                    ["training.workout_count", "training.days_trained"],
                )
            )
        else:
            rate = training["sessions_per_week"]
            span = training["session_span_days"]
            if rate is not None and rate < 1.0:
                signals.append(
                    _signal(
                        "training_consistency",
                        "workouts",
                        (
                            f"{count} workouts across {span} day(s) is about "
                            f"{rate}/week, which is low relative to the "
                            "observed span."
                        ),
                        [
                            "training.workout_count",
                            "training.session_span_days",
                            "training.sessions_per_week",
                        ],
                    )
                )
            elif rate is not None:
                signals.append(
                    _signal(
                        "training_consistency",
                        "workouts",
                        (
                            f"{count} workouts across {span} day(s), about "
                            f"{rate}/week."
                        ),
                        [
                            "training.workout_count",
                            "training.session_span_days",
                            "training.sessions_per_week",
                        ],
                    )
                )
            else:
                signals.append(
                    _signal(
                        "training_consistency",
                        "workouts",
                        (
                            f"{count} workouts were logged in the window; a "
                            "repeatable weekly rate could not be computed from "
                            "their dates."
                        ),
                        ["training.workout_count", "training.days_trained"],
                    )
                )

        volume_pct = (training.get("trend") or {}).get("volume_change_pct")
        if volume_pct is not None:
            if volume_pct > 5:
                signals.append(
                    _signal(
                        "progression",
                        "workouts",
                        (
                            f"Latest session volume is {volume_pct:+.1f}% above "
                            "the earlier average; one session alone does not "
                            "establish readiness for a large load increase."
                        ),
                        ["training.trend.volume_change_pct"],
                    )
                )
            elif volume_pct < -10:
                signals.append(
                    _signal(
                        "recovery",
                        "workouts",
                        (
                            f"Latest session volume is {volume_pct:+.1f}% below "
                            "the earlier average; one drop can reflect normal "
                            "variation, recovery, or incomplete logging."
                        ),
                        ["training.trend.volume_change_pct"],
                    )
                )
            else:
                signals.append(
                    _signal(
                        "progression",
                        "workouts",
                        (
                            f"Latest session volume is {volume_pct:+.1f}% vs "
                            "the earlier average (roughly steady)."
                        ),
                        ["training.trend.volume_change_pct"],
                    )
                )

        max_rpe = training.get("max_rpe")
        if count >= 2 and max_rpe is not None and max_rpe >= 9:
            signals.append(
                _signal(
                    "recovery",
                    "workouts",
                    (
                        f"Peak reported RPE was {max_rpe:g}; very high "
                        "perceived effort is a caution to keep loads steady, "
                        "not a diagnosis."
                    ),
                    ["training.max_rpe"],
                )
            )

        coverage = training.get("muscle_attribution_coverage")
        top_muscle = training.get("top_muscle")
        top_share = training.get("top_muscle_share_pct")
        if (
            count >= 2
            and coverage is not None
            and coverage >= 0.6
            and top_muscle
            and top_share is not None
            and top_share >= 65
        ):
            signals.append(
                _signal(
                    "muscle_balance",
                    "workouts",
                    (
                        f"{top_muscle} accounts for ~{top_share:g}% of "
                        "catalogue-attributed training volume; changing "
                        "emphasis is optional and depends on the user's goal."
                    ),
                    [
                        "training.muscle_volume_kg",
                        "training.top_muscle_share_pct",
                    ],
                )
            )

    if nutrition_available:
        if protein_target_g is not None:
            nutrition["protein_target_g"] = float(protein_target_g)
            nutrition["protein_delta_g"] = round(
                nutrition["protein_g"] - float(protein_target_g), 1
            )
            signals.append(
                _signal(
                    "nutrition_protein_target",
                    "nutrition",
                    (
                        f"Logged protein is {nutrition['protein_g']} g vs the "
                        f"user-supplied target of {protein_target_g:g} g "
                        f"(difference {nutrition['protein_delta_g']:+g} g)."
                    ),
                    [
                        "nutrition.protein_g",
                        "nutrition.protein_target_g",
                        "nutrition.protein_delta_g",
                    ],
                )
            )
        if calories_target_kcal is not None:
            nutrition["calories_target_kcal"] = float(calories_target_kcal)
            nutrition["calories_delta_kcal"] = round(
                nutrition["total_calories_kcal"] - float(calories_target_kcal), 1
            )
            signals.append(
                _signal(
                    "nutrition_energy_target",
                    "nutrition",
                    (
                        f"Logged energy is {nutrition['total_calories_kcal']} "
                        f"kcal vs the user-supplied target of "
                        f"{calories_target_kcal:g} kcal (difference "
                        f"{nutrition['calories_delta_kcal']:+g} kcal)."
                    ),
                    [
                        "nutrition.total_calories_kcal",
                        "nutrition.calories_target_kcal",
                        "nutrition.calories_delta_kcal",
                    ],
                )
            )
        if protein_target_g is None and calories_target_kcal is None:
            signals.append(
                _signal(
                    "nutrition_logging",
                    "nutrition",
                    (
                        f"{nutrition['meal_count']} meal(s) logged in the last "
                        f"{days} day(s): {nutrition['total_calories_kcal']} "
                        f"kcal, {nutrition['protein_g']} g protein, "
                        f"{nutrition['carbs_g']} g carbs, "
                        f"{nutrition['fats_g']} g fat."
                    ),
                    [
                        "nutrition.meal_count",
                        "nutrition.total_calories_kcal",
                        "nutrition.protein_g",
                    ],
                )
            )

    if hydration_available:
        if hydration_target_ml is not None:
            water["target_ml"] = float(hydration_target_ml)
            water["delta_ml"] = round(
                water["total_ml"] - float(hydration_target_ml), 1
            )
            signals.append(
                _signal(
                    "hydration_target",
                    "hydration",
                    (
                        f"Logged water is {water['total_ml']} ml vs the "
                        f"user-supplied target of {hydration_target_ml:g} ml "
                        f"(difference {water['delta_ml']:+g} ml); the target "
                        "is user-supplied, not a universal requirement."
                    ),
                    [
                        "hydration.total_ml",
                        "hydration.target_ml",
                        "hydration.delta_ml",
                    ],
                )
            )
        else:
            signals.append(
                _signal(
                    "hydration_logging",
                    "hydration",
                    (
                        f"{water['total_ml']} ml logged across "
                        f"{water['entry_count']} entr"
                        f"{'y' if water['entry_count'] == 1 else 'ies'}; no "
                        "personal hydration target was supplied."
                    ),
                    ["hydration.total_ml", "hydration.entry_count"],
                )
            )

    if progress_available:
        for metric, m in list(sorted(trends["metrics"].items()))[:2]:
            if m["readings"] >= 2 and m["trend_per_week"] is not None:
                statement = (
                    f"{metric}: {m['first_value']} -> {m['latest_value']} "
                    f"(change {m['change']}); least-squares trend "
                    f"{m['trend_per_week']} per week."
                )
                grounded_on = [
                    f"progress.metrics.{metric}.change",
                    f"progress.metrics.{metric}.trend_per_week",
                ]
                if m["recent_change_7d"] is not None:
                    statement += (
                        f" Last-7d change {m['recent_change_7d']} (short-term "
                        "fluctuation can differ from the trend)."
                    )
                    grounded_on.append(
                        f"progress.metrics.{metric}.recent_change_7d"
                    )
                signals.append(
                    _signal(
                        "progress_trend",
                        "progress",
                        statement,
                        grounded_on,
                    )
                )
            else:
                signals.append(
                    _signal(
                        "progress_logging",
                        "progress",
                        (
                            f"{metric}: only one reading ({m['latest_value']} "
                            f"on {m['latest_date']}); no trend can be computed."
                        ),
                        [
                            f"progress.metrics.{metric}.readings",
                            f"progress.metrics.{metric}.latest_value",
                        ],
                    )
                )

    previews = [
        d
        for d in DOMAIN_ORDER
        if d in set(preview_domains or []) and d in available
    ]

    facts: dict[str, Any] = {
        "opted_in": True,
        "window_days": days,
        "goal": goal_name(goal) if goal is not None else None,
        "data_coverage": available,
        "missing_domains": missing,
        "domain_count": len(available),
        "usable_record_count": usable_records,
        "evidence_sufficient": evidence_sufficient,
        "preview_domains": previews,
        "signals": signals,
    }
    if training_available:
        facts["training"] = training
    if nutrition_available:
        facts["nutrition"] = nutrition
    if hydration_available:
        facts["hydration"] = water
    if progress_available:
        facts["progress"] = trends
    return facts
