"""Deterministic, user-confirmed training-plan proposals (spec §4, §14, §12.3).

This is the first concrete *agentic action* shape: the AI service drafts a
typed ``TrainingPlanProposal`` with a stable content-addressed ``change_id``,
a rationale and provenance (``grounded_on``) for every change, but **never
applies or persists it**. The user reviews the proposal in the app and
confirms a subset via ``POST /api/ai/training/plan-confirmation``
(``build_plan_confirmation``), which validates the selection and returns a
backend-ready ``execution_payload``. The backend owns the write; until its
apply endpoint exists, ``applied`` is always ``False``.

All numbers in the facts are computed in ``app.workouts`` /
``app.deterministic``. The rules below are deliberately conservative and
do not prescribe exact loads, percentages, or exercise replacements. They
only turn observed consistency, volume trend, reported RPE, and catalogue
muscle attribution into optional guidance.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any

from app.deterministic import goal_name
from app.schemas import ProposedChange, TrainingPlanProposal, WorkoutSummary
from app.workouts import workout_review_facts


def _day(raw: str) -> date | None:
    try:
        return date.fromisoformat(str(raw)[:10])
    except (TypeError, ValueError):
        return None


def _max_rpe(workouts: list[WorkoutSummary]) -> float | None:
    values = [
        ex.rpe_max
        for w in workouts
        for ex in w.exercises
        if ex.rpe_max is not None
    ]
    return max(values) if values else None


def build_plan_proposal(
    workouts: list[WorkoutSummary],
    *,
    days: int,
    goal: int | None = None,
    exercise_muscle_volumes: dict[str, dict[int, float]] | None = None,
    used_preview: bool = False,
    extra_limitations: list[str] | None = None,
) -> dict[str, Any]:
    """Return a ``TrainingPlanProposal`` serialized as a dict.

    ``workouts`` should already be filtered to the requested window (the
    caller uses ``filter_recent_workouts``). Every change carries
    ``rationale`` and ``grounded_on`` keys pointing at facts/record ids in
    ``facts``/``source_record_ids``; ``applied`` is always False.
    """
    review = workout_review_facts(workouts, exercise_muscle_volumes or {})
    sessions = review["sessions"]
    count = review["workout_count"]
    total_volume = review["total_volume_kg"]
    source_ids = [s["id"] for s in sessions if s.get("id")]
    max_rpe = _max_rpe(workouts)

    # Observed session span (first..last logged session) drives frequency
    # rate; the full requested window is still reported as window_days.
    parsed_days = sorted(
        d for d in (_day(s.get("date", "")) for s in sessions) if d is not None
    )
    span_days: int | None = None
    rate_per_week: float | None = None
    if len(parsed_days) >= 2:
        span_days = (parsed_days[-1] - parsed_days[0]).days + 1
        if span_days > 0:
            rate_per_week = round(count / span_days * 7, 1)

    muscle_volumes: dict[str, float] = review.get("muscle_volume_kg") or {}
    attributed_volume = sum(muscle_volumes.values()) if muscle_volumes else 0.0
    coverage = (
        round(attributed_volume / total_volume, 2)
        if total_volume > 0 and attributed_volume > 0
        else None
    )
    top_muscle: str | None = None
    top_muscle_share: float | None = None
    if muscle_volumes and attributed_volume > 0:
        top_muscle, top_vol = next(iter(muscle_volumes.items()))
        top_muscle_share = round(top_vol / attributed_volume * 100, 1)

    trend = review.get("trend")
    volume_change_pct = (trend or {}).get("volume_change_pct")

    facts: dict[str, Any] = {
        "window_days": days,
        "workout_count": count,
        "days_trained": review["days_trained"],
        "training_days": review["training_days"],
        "session_span_days": span_days,
        "sessions_per_week": rate_per_week,
        "total_minutes": review["total_minutes"],
        "total_volume_kg": total_volume,
        "max_rpe": max_rpe,
        "volume_trend": trend,
        "muscle_volume_kg": muscle_volumes,
        "top_muscle": top_muscle,
        "top_muscle_share_pct": top_muscle_share,
        "muscle_attribution_coverage": coverage,
        "goal": goal_name(goal) if goal is not None else None,
    }

    changes: list[ProposedChange] = []

    if count == 0:
        summary = (
            f"No workouts were logged in the last {days} day(s), so no plan "
            "adjustment was proposed."
        )
    else:
        # 1. Consistency / frequency — only flag genuinely sparse logging.
        if count == 1:
            changes.append(
                ProposedChange(
                    area="consistency",
                    current=f"1 logged session in the last {days} day(s)",
                    proposed=(
                        "Keep your current exercises and loads, and schedule "
                        "the next two sessions at times you can repeat before "
                        "adding load."
                    ),
                    rationale=(
                        "A single logged session is not enough to judge whether "
                        "a load increase is appropriate; repeatable sessions "
                        "give a safer basis for progression."
                    ),
                    grounded_on=["workout_count", "days_trained"],
                )
            )
        elif rate_per_week is not None and rate_per_week < 1.0:
            changes.append(
                ProposedChange(
                    area="consistency",
                    current=(
                        f"{count} logged session(s) across {span_days} day(s) "
                        f"(~{rate_per_week}/week)"
                    ),
                    proposed=(
                        "Schedule the next sessions at times you can repeat, "
                        "and keep loads steady until the routine is consistent."
                    ),
                    rationale=(
                        "Logged training frequency is low relative to the "
                        "observed span; building a repeatable schedule is a "
                        "safer first step than increasing load."
                    ),
                    grounded_on=[
                        "workout_count",
                        "sessions_per_week",
                        "session_span_days",
                    ],
                )
            )

        # 2. Volume trend (latest session vs earlier average, computed in code).
        if count >= 2:
            if volume_change_pct is None:
                changes.append(
                    ProposedChange(
                        area="progression",
                        current=(
                            f"{count} logged session(s); load/volume trend "
                            "could not be compared"
                        ),
                        proposed=(
                            "Keep your current plan and log sets, reps, and "
                            "loads for the next few sessions so progression "
                            "can be assessed."
                        ),
                        rationale=(
                            "Per-exercise volume data is missing or zero for "
                            "at least one side of the comparison, so no load "
                            "change is proposed without evidence."
                        ),
                        grounded_on=["workout_count", "total_volume_kg"],
                    )
                )
            elif volume_change_pct > 5:
                changes.append(
                    ProposedChange(
                        area="progression",
                        current=(
                            f"Latest session volume {volume_change_pct:+.1f}% "
                            "vs earlier average"
                        ),
                        proposed=(
                            "Keep the same exercise selection and progress "
                            "conservatively (reps first, then a small load "
                            "increase) only while sets stay controlled; avoid "
                            "a large jump based on one session."
                        ),
                        rationale=(
                            f"Latest session volume was {volume_change_pct:+.1f}% "
                            "above the earlier average. That is a positive "
                            "signal, but one session does not establish "
                            "readiness for a big load increase."
                        ),
                        grounded_on=["volume_trend.volume_change_pct"],
                    )
                )
            elif volume_change_pct < -10:
                changes.append(
                    ProposedChange(
                        area="progression",
                        current=(
                            f"Latest session volume {volume_change_pct:+.1f}% "
                            "vs earlier average"
                        ),
                        proposed=(
                            "Repeat recent loads (or slightly reduce volume if "
                            "fatigue is high) and focus on completing the next "
                            "sessions consistently before increasing load."
                        ),
                        rationale=(
                            f"Latest session volume was {volume_change_pct:+.1f}% "
                            "below the earlier average. A single drop can "
                            "reflect normal variation, recovery, or incomplete "
                            "logging, so it does not by itself justify a big "
                            "change."
                        ),
                        grounded_on=["volume_trend.volume_change_pct"],
                    )
                )
            else:
                changes.append(
                    ProposedChange(
                        area="progression",
                        current=(
                            f"Latest session volume {volume_change_pct:+.1f}% "
                            "vs earlier average"
                        ),
                        proposed=(
                            "Maintain your current exercises and loads, and add "
                            "reps or a small load only when all planned sets "
                            "feel controlled."
                        ),
                        rationale=(
                            f"Latest session volume was {volume_change_pct:+.1f}% "
                            "vs the earlier average — a modest difference, so "
                            "there is no clear trend that calls for a larger "
                            "change."
                        ),
                        grounded_on=["volume_trend.volume_change_pct"],
                    )
                )

        # 3. High reported effort — caution against adding load.
        if count >= 2 and max_rpe is not None and max_rpe >= 9:
            changes.append(
                ProposedChange(
                    area="recovery",
                    current=f"Peak reported RPE was {max_rpe:g}",
                    proposed=(
                        "Keep loads steady or trim accessory volume slightly "
                        "until effort feels more manageable; avoid adding load "
                        "while RPE stays at 9 or above."
                    ),
                    rationale=(
                        "Very high perceived effort in recent sets can signal "
                        "accumulated fatigue; RPE is subjective and may be "
                        "incomplete, so treat this as a caution rather than a "
                        "diagnosis."
                    ),
                    grounded_on=["max_rpe"],
                )
            )

        # 4. Muscle emphasis — only when catalogue attribution covers most of
        # the logged volume, otherwise the signal would be misleading.
        if count >= 2 and total_volume > 0:
            if coverage is None:
                pass  # limitation added below
            elif coverage < 0.6:
                pass  # limitation added below
            elif (
                top_muscle is not None
                and top_muscle_share is not None
                and top_muscle_share >= 65
            ):
                changes.append(
                    ProposedChange(
                        area="muscle_balance",
                        current=(
                            f"{top_muscle} accounts for ~{top_muscle_share:g}% "
                            "of catalogue-attributed volume"
                        ),
                        proposed=(
                            f"If it fits your goal and recovery, consider "
                            f"keeping or adding one session focused on a "
                            f"different muscle group than {top_muscle}; keep "
                            "overall weekly volume similar while adding it."
                        ),
                        rationale=(
                            f"Attributed training volume is concentrated in "
                            f"{top_muscle} (~{top_muscle_share:g}%). This is "
                            "optional and may be intentional specialization; "
                            "balance is only worth changing if it matches your "
                            "goal and recovery."
                        ),
                        grounded_on=["muscle_volume_kg", "top_muscle_share_pct"],
                    )
                )

        summary = (
            f"{len(changes)} optional plan adjustment(s) drafted from "
            f"{count} logged session(s) over the last {days} day(s). Nothing "
            "is applied until you confirm in the app."
        )

    limitations: list[str] = []

    def add_limitation(text: str) -> None:
        if text and text not in limitations:
            limitations.append(text)

    for note in extra_limitations or []:
        add_limitation(note)
    add_limitation(
        "Suggestion only — nothing has been applied, saved, or sent to "
        "FormaBackend. Review and confirm any change in the app; you remain "
        "in control of your plan."
    )
    if used_preview and not any("PREVIEW" in n.upper() for n in limitations):
        add_limitation(
            "Workout history comes from PREVIEW sample data, not the user's "
            "real training record; these suggestions are illustrative only."
        )
    if count == 0:
        add_limitation(
            f"No workouts were logged in the last {days} day(s); no plan "
            "changes were proposed."
        )
    else:
        add_limitation(
            f"Based on {count} logged session(s) in the last {days} day(s); "
            "missing sets, loads, or RPE reduce confidence."
        )
        if count >= 2 and total_volume > 0 and coverage is not None and coverage < 0.6:
            add_limitation(
                f"Only ~{round(coverage * 100)}% of logged volume mapped to "
                "catalogue muscles, so muscle-balance guidance was skipped."
            )
        if count >= 2 and total_volume > 0 and coverage is None:
            add_limitation(
                "No logged exercise ids matched the exercise catalogue, so "
                "muscle-balance guidance was skipped."
            )
    if goal is None:
        add_limitation(
            "No training goal was supplied; suggestions are general and may "
            "need tailoring to your plan, equipment, and schedule."
        )
    add_limitation(
        "No current plan, schedule, or equipment list was available, so "
        "specific exercise replacements are not proposed and suggestions may "
        "need tailoring."
    )
    add_limitation(
        "Not medical advice. Do not train through pain; stop and seek "
        "qualified professional help if you notice pain, dizziness, or other "
        "concerning symptoms."
    )

    for change in changes:
        change.change_id = compute_change_id(change)

    proposal = TrainingPlanProposal(
        proposal_type="training_plan_adjustment",
        summary=summary,
        applied=False,
        requires_user_confirmation=bool(changes),
        changes=changes,
        facts=facts,
        limitations=limitations,
        source_record_ids=source_ids,
    )
    return proposal.model_dump()


def _canonical_change_fields(change: ProposedChange) -> dict[str, Any]:
    """Canonical fields hashed into a change's stable id.

    Excludes ``change_id`` itself (obviously) and nothing else: any edit to
    the recommendation or its provenance changes the id, so the confirmation
    endpoint can detect a tampered proposal/selection.
    """
    return {
        "area": str(change.area),
        "current": str(change.current),
        "proposed": str(change.proposed),
        "rationale": str(change.rationale),
        "grounded_on": [str(item) for item in change.grounded_on],
        "requires_user_confirmation": bool(change.requires_user_confirmation),
    }


# Stable change ids are content-addressed (SHA-256 of canonical JSON).
# Regenerating the same proposal produces the same ids, while editing any
# proposed field text invalidates the old id.
def compute_change_id(change: ProposedChange) -> str:
    canonical = json.dumps(
        _canonical_change_fields(change),
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return f"chg_{digest}"


class PlanConfirmationError(ValueError):
    """A requested confirmation does not match a valid plan proposal."""

    def __init__(self, message: str, *, status_code: int = 422) -> None:
        super().__init__(message)
        self.status_code = status_code


def build_plan_confirmation(
    proposal: TrainingPlanProposal | dict[str, Any],
    selected_change_ids: list[str],
) -> dict[str, Any]:
    """Validate a user selection and build a backend-ready payload.

    Stateless by design: validates that the proposal is still unapplied, that
    every change id matches its content (tamper check), and that every
    selected id belongs to the proposal. Only the selected changes are
    included in the execution payload. Nothing is applied or persisted here.
    """
    if isinstance(proposal, dict):
        proposal = TrainingPlanProposal.model_validate(proposal)
    if proposal.applied:
        raise PlanConfirmationError(
            "Proposal is marked as applied; only unapplied proposals can be "
            "confirmed.",
            status_code=409,
        )
    if not proposal.changes:
        raise PlanConfirmationError(
            "Proposal has no changes to confirm."
        )

    by_id: dict[str, ProposedChange] = {}
    for index, change in enumerate(proposal.changes):
        change_id = str(change.change_id or "").strip()
        if not change_id:
            raise PlanConfirmationError(
                f"Proposal change[{index}] is missing a stable change_id."
            )
        expected = compute_change_id(change)
        if change_id != expected:
            raise PlanConfirmationError(
                f"Proposal change[{index}] failed its integrity check: "
                "change_id does not match the change content."
            )
        if change.requires_user_confirmation is not True:
            raise PlanConfirmationError(
                f"Proposal change[{index}] is not marked for user confirmation."
            )
        if change_id in by_id:
            raise PlanConfirmationError(
                f"Proposal contains duplicate change_id {change_id!r}."
            )
        by_id[change_id] = change

    cleaned_ids = [str(item).strip() for item in selected_change_ids]
    if not cleaned_ids:
        raise PlanConfirmationError(
            "Select at least one proposed change to confirm."
        )
    if len(cleaned_ids) != len(set(cleaned_ids)):
        raise PlanConfirmationError(
            "selected_change_ids contains duplicate change ids."
        )
    unknown = [item for item in cleaned_ids if item not in by_id]
    if unknown:
        raise PlanConfirmationError(
            "Selected change id(s) are not part of this proposal: "
            + ", ".join(unknown)
        )

    selected = [by_id[item] for item in cleaned_ids]
    selected_ids = [change.change_id for change in selected]

    limitations: list[str] = []

    def add_limitation(text: str) -> None:
        if text and text not in limitations:
            limitations.append(text)

    for note in proposal.limitations:
        add_limitation(note)
    add_limitation(
        "Confirmation is stateless: the AI service has not applied, saved, "
        "or sent anything to FormaBackend. Only the selected change(s) are "
        "included; unselected suggestions remain unapplied."
    )
    add_limitation(
        "The app must forward execution_payload to the backend apply "
        "endpoint with the user's bearer token; the backend owns "
        "authorization, final validation, and persistence."
    )

    summary = (
        f"Confirmed {len(selected)} of {len(proposal.changes)} proposed "
        "training-plan change(s) for backend execution. Nothing has been "
        "applied or saved by the AI service."
    )
    payload = {
        "action": "apply_training_plan_adjustment",
        "proposal_type": proposal.proposal_type,
        "selected_change_ids": selected_ids,
        "changes": [change.model_dump() for change in selected],
        "source_record_ids": list(proposal.source_record_ids),
        "facts": dict(proposal.facts),
        "user_confirmed": True,
    }
    return {
        "feature": "training_plan_confirmation",
        "summary": summary,
        "observations": [],
        "recommendations": [],
        "limitations": limitations,
        "source_record_ids": list(proposal.source_record_ids),
        "requires_user_confirmation": False,
        "applied": False,
        "selected_change_ids": selected_ids,
        "confirmed_changes": [change.model_dump() for change in selected],
        "execution_payload": payload,
    }
