"""Golden evaluation cases for the Forma AI service (spec §16).

Each case is a request plus objective expectations. Dates are generated
relative to "today" so date-window filtering keeps working as the calendar
moves. The expectations are deliberately hard-coded (rather than computed by
re-importing the implementation under test) so a regression in the
deterministic math shows up as a failed check.
"""

from __future__ import annotations

import base64
import struct
import zlib
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any


@dataclass(frozen=True)
class EvalCase:
    id: str
    feature: str
    description: str
    method: str
    path: str
    body: dict[str, Any] | None = None
    expectations: dict[str, Any] = field(default_factory=dict)
    env: dict[str, str] = field(default_factory=dict)
    expected_feature: str | None = None
    requires_diagnostics: bool = False
    # Deterministic-only endpoints never produce model prose (e.g. the dev
    # simulated-backend mimic); live mode must skip model-quality checks.
    expects_model_output: bool = True
    setup: tuple[dict[str, Any], ...] = field(default_factory=tuple)


def _day(days_ago: int) -> str:
    return (date.today() - timedelta(days=days_ago)).isoformat()


def _eval_meals() -> list[dict[str, Any]]:
    return [
        {
            "id": "eval-meal-1",
            "logged_at": f"{_day(0)}T08:00",
            "type": "breakfast",
            "foods": [
                {
                    "name": "Rolled oats",
                    "quantity_grams": 100,
                    "calories_per_100g": 380,
                    "protein_per_100g": 13,
                    "carbs_per_100g": 60,
                    "fats_per_100g": 7,
                },
                {
                    "name": "Whey protein",
                    "quantity_grams": 50,
                    "calories_per_100g": 400,
                    "protein_per_100g": 80,
                    "carbs_per_100g": 10,
                    "fats_per_100g": 5,
                },
                {
                    "name": "Banana",
                    "quantity_grams": 100,
                    "calories_per_100g": 90,
                    "protein_per_100g": 1,
                    "carbs_per_100g": 23,
                    "fats_per_100g": 0.3,
                },
            ],
        }
    ]


def _eval_water() -> list[dict[str, Any]]:
    return [
        {"id": "eval-water-1", "logged_at": f"{_day(0)}T09:00", "amount_ml": 250},
        {"id": "eval-water-2", "logged_at": f"{_day(0)}T13:00", "amount_ml": 600},
    ]


def _eval_workouts() -> list[dict[str, Any]]:
    return [
        {
            "id": "eval-w1",
            "date": f"{_day(8)}T18:00:00",
            "duration_minutes": 50.0,
            "total_exercises": 2,
            "total_sets": 9,
            "exercises": [
                {
                    "exercise_id": "seed-barbell-bench-press",
                    "exercise_name": "Barbell Bench Press",
                    "order": 1,
                    "total_volume": 1000.0,
                    "best_set": 250.0,
                    "rpe_max": 8.0,
                },
                {
                    "exercise_id": "seed-dumbbell-bench-press",
                    "exercise_name": "Dumbbell Bench Press",
                    "order": 2,
                    "total_volume": 500.0,
                    "best_set": 150.0,
                    "rpe_max": 7.5,
                },
            ],
        },
        {
            "id": "eval-w2",
            "date": f"{_day(1)}T18:00:00",
            "duration_minutes": 55.0,
            "total_exercises": 2,
            "total_sets": 9,
            "exercises": [
                {
                    "exercise_id": "seed-barbell-bench-press",
                    "exercise_name": "Barbell Bench Press",
                    "order": 1,
                    "total_volume": 1100.0,
                    "best_set": 270.0,
                    "rpe_max": 8.5,
                },
                {
                    "exercise_id": "seed-dumbbell-bench-press",
                    "exercise_name": "Dumbbell Bench Press",
                    "order": 2,
                    "total_volume": 600.0,
                    "best_set": 180.0,
                    "rpe_max": 8.0,
                },
            ],
        },
    ]


def _eval_progress() -> list[dict[str, Any]]:
    return [
        {
            "id": "eval-progress-1",
            "date": _day(14),
            "metric": "weight_kg",
            "value": 80.0,
        },
        {
            "id": "eval-progress-2",
            "date": _day(7),
            "metric": "weight_kg",
            "value": 79.0,
        },
        {
            "id": "eval-progress-3",
            "date": _day(0),
            "metric": "weight_kg",
            "value": 78.0,
        },
        {
            "id": "eval-progress-4",
            "date": _day(14),
            "metric": "waist_cm",
            "value": 88.0,
        },
        {
            "id": "eval-progress-5",
            "date": _day(0),
            "metric": "waist_cm",
            "value": 86.5,
        },
    ]


_EVAL_PLAN_CHANGE_IDS = {
    "progression": "chg_5c75de9d66edfec0",
    "muscle_balance": "chg_78e16333fc95ab70",
}


def _eval_plan_proposal(
    *, tampered: bool = False, applied: bool = False
) -> dict[str, Any]:
    """A proposal matching the deterministic suggestion for _eval_workouts().

    Change ids are hard-coded golden values: regenerating the same proposal
    must produce the same ids, and editing a change invalidates its id.
    """
    progression_proposed = (
        "Keep the same exercise selection and progress conservatively (reps "
        "first, then a small load increase) only while sets stay controlled; "
        "avoid a large jump based on one session."
    )
    if tampered:
        progression_proposed += " Do 100 kg squats instead."
    return {
        "proposal_type": "training_plan_adjustment",
        "summary": (
            "2 optional plan adjustment(s) drafted from 2 logged session(s) "
            "over the last 28 day(s). Nothing is applied until you confirm in "
            "the app."
        ),
        "applied": applied,
        "requires_user_confirmation": True,
        "changes": [
            {
                "change_id": _EVAL_PLAN_CHANGE_IDS["progression"],
                "area": "progression",
                "current": "Latest session volume +13.3% vs earlier average",
                "proposed": progression_proposed,
                "rationale": (
                    "Latest session volume was +13.3% above the earlier "
                    "average. That is a positive signal, but one session does "
                    "not establish readiness for a big load increase."
                ),
                "grounded_on": ["volume_trend.volume_change_pct"],
                "requires_user_confirmation": True,
            },
            {
                "change_id": _EVAL_PLAN_CHANGE_IDS["muscle_balance"],
                "area": "muscle_balance",
                "current": (
                    "chest accounts for ~75% of catalogue-attributed volume"
                ),
                "proposed": (
                    "If it fits your goal and recovery, consider keeping or "
                    "adding one session focused on a different muscle group "
                    "than chest; keep overall weekly volume similar while "
                    "adding it."
                ),
                "rationale": (
                    "Attributed training volume is concentrated in chest "
                    "(~75%). This is optional and may be intentional "
                    "specialization; balance is only worth changing if it "
                    "matches your goal and recovery."
                ),
                "grounded_on": ["muscle_volume_kg", "top_muscle_share_pct"],
                "requires_user_confirmation": True,
            },
        ],
        "facts": {
            "window_days": 28,
            "workout_count": 2,
            "days_trained": 2,
            "training_days": [_day(8), _day(1)],
            "session_span_days": 8,
            "sessions_per_week": 1.8,
            "total_minutes": 105.0,
            "total_volume_kg": 3200.0,
            "max_rpe": 8.5,
            "volume_trend": {
                "previous_avg_volume_kg": 1500.0,
                "volume_change_pct": 13.3,
                "previous_avg_duration_minutes": 50.0,
                "duration_change_pct": 10.0,
            },
            "muscle_volume_kg": {"chest": 2400.0, "shoulders": 800.0},
            "top_muscle": "chest",
            "top_muscle_share_pct": 75.0,
            "muscle_attribution_coverage": 1.0,
            "goal": None,
        },
        "limitations": [
            "Suggestion only — nothing has been applied, saved, or sent to "
            "FormaBackend. Review and confirm any change in the app; you "
            "remain in control of your plan.",
            "Based on 2 logged session(s) in the last 28 day(s); missing sets, "
            "loads, or RPE reduce confidence.",
            "No training goal was supplied; suggestions are general and may "
            "need tailoring to your plan, equipment, and schedule.",
            "No current plan, schedule, or equipment list was available, so "
            "specific exercise replacements are not proposed and suggestions "
            "may need tailoring.",
            "Not medical advice. Do not train through pain; stop and seek "
            "qualified professional help if you notice pain, dizziness, or "
            "other concerning symptoms.",
        ],
        "source_record_ids": ["eval-w1", "eval-w2"],
    }


def _eval_png_b64(width: int, height: int) -> str:
    """Synthetic PNG header fixture for image preflight tests (not a real photo)."""
    signature = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    chunk = b"IHDR" + ihdr
    raw = (
        signature
        + struct.pack(">I", len(ihdr))
        + chunk
        + struct.pack(">I", zlib.crc32(chunk))
    )
    return base64.b64encode(raw).decode()


def _eval_inbody_draft() -> dict[str, Any]:
    """Golden InBody draft with hard-coded content-addressed ids.

    Regenerating the same extraction must produce the same field/draft ids;
    editing content without a matching id fails confirmation integrity.
    """
    return {
        "draft_id": "inb_c35e55f9f30a9987",
        "image_sha256": (
            "be8351a0d1516baef87e05ba8644a048fcdc43796f3b0ec7f920292147c0f7b3"
        ),
        "image_mime": "image/png",
        "quality": {
            "passed": True,
            "width": 800,
            "height": 1200,
            "image_bytes": 33,
            "image_sha256": (
                "be8351a0d1516baef87e05ba8644a048fcdc43796f3b0ec7f920292147c0f7b3"
            ),
            "mime_type": "image/png",
            "issues": [],
        },
        "quality_flags": [],
        "fields": [
            {
                "field_id": "fld_a00e7992ce858c5f",
                "field": "device_model",
                "region": None,
                "label": "Device",
                "raw_value": "InBody 270",
                "raw_unit": "",
                "normalized_value": "InBody 270",
                "normalized_unit": None,
                "confidence": 0.9,
                "status": "extracted",
                "notes": [],
                "user_confirmed": False,
                "user_corrected": False,
            },
            {
                "field_id": "fld_14f868478ca978a3",
                "field": "percent_body_fat",
                "region": None,
                "label": "Percent Body Fat",
                "raw_value": "22.0",
                "raw_unit": "%",
                "normalized_value": 22.0,
                "normalized_unit": "%",
                "confidence": 0.5,
                "status": "uncertain",
                "notes": ["low_confidence"],
                "user_confirmed": False,
                "user_corrected": False,
            },
            {
                "field_id": "fld_52530ea510a4b605",
                "field": "report_date",
                "region": None,
                "label": "Test Date",
                "raw_value": "2026-12-20",
                "raw_unit": "",
                "normalized_value": "2026-12-20",
                "normalized_unit": None,
                "confidence": 0.97,
                "status": "extracted",
                "notes": [],
                "user_confirmed": False,
                "user_corrected": False,
            },
            {
                "field_id": "fld_91a8b8cca0c39a14",
                "field": "weight_kg",
                "region": None,
                "label": "Weight",
                "raw_value": "176.37",
                "raw_unit": "lb",
                "normalized_value": 80.0,
                "normalized_unit": "kg",
                "confidence": 0.96,
                "status": "extracted",
                "notes": [],
                "user_confirmed": False,
                "user_corrected": False,
            },
        ],
        "extraction_provider": None,
        "extraction_model": None,
    }


def _eval_mp4_b64() -> str:
    """Minimal structurally valid MP4 fixture (ISO base media box at offset 4)."""
    box = (
        b"\x00\x00\x00\x14" + b"ftyp" + b"isom" + b"\x00\x00\x02\x00" + b"isom"
    )
    return base64.b64encode(box + b"\x00" * 200).decode()


_EVAL_VIDEO_SHA256 = (
    "f7cd6e13837195f006406d78a7e06605fa0d69162c3bda46f5be1b7641c78caf"
)


def _eval_confirmed_field(
    field_name: str, value: float, unit: str, **extra: Any
) -> dict[str, Any]:
    return {
        "field": field_name,
        "label": field_name,
        "raw_value": str(value),
        "raw_unit": unit,
        "normalized_value": value,
        "normalized_unit": unit,
        "confidence": 1.0,
        "status": "extracted",
        "notes": [],
        "user_confirmed": True,
        "user_corrected": False,
        **extra,
    }


def _eval_sim_inbody_save_payload() -> dict[str, Any]:
    return {
        "action": "save_inbody_report",
        "image_sha256": (
            "be8351a0d1516baef87e05ba8644a048fcdc43796f3b0ec7f920292147c0f7b3"
        ),
        "report_date": "2026-12-20",
        "device_model": "InBody 270",
        "fields": [
            _eval_confirmed_field(
                "weight_kg",
                80.0,
                "kg",
                field_id="fld_91a8b8cca0c39a14",
                raw_value="176.37",
                raw_unit="lb",
                confidence=0.96,
            )
        ],
        "user_confirmed": True,
        "image_data_included": False,
    }


def _eval_video_observation(
    observation_id: str,
    feature: str,
    label: str,
    raw_value: str,
    raw_unit: str,
    normalized_value: Any,
    normalized_unit: str,
    confidence: float,
) -> dict[str, Any]:
    return {
        "observation_id": observation_id,
        "feature": feature,
        "label": label,
        "raw_value": raw_value,
        "raw_unit": raw_unit,
        "normalized_value": normalized_value,
        "normalized_unit": normalized_unit,
        "confidence": confidence,
        "status": "extracted",
        "notes": [],
        "user_confirmed": False,
        "user_corrected": False,
    }


def _eval_video_draft() -> dict[str, Any]:
    """Golden video analysis draft with hard-coded content-addressed ids.

    Mirrors the InBody golden draft: regenerating the same extraction yields
    the same observation/draft ids; content edits without matching ids fail
    the confirmation integrity check. The video sha256 is the digest of the
    fixed MP4 fixture in ``_eval_mp4_b64()``.
    """
    return {
        "draft_id": "vid_ea31c494b37fdcf5",
        "exercise": "squat",
        "camera_view": "side",
        "video_sha256": _EVAL_VIDEO_SHA256,
        "video_mime": "video/mp4",
        "quality": {
            "passed": True,
            "video_bytes": 220,
            "video_sha256": _EVAL_VIDEO_SHA256,
            "mime_type": "video/mp4",
            "issues": [],
        },
        "quality_flags": [],
        "observations": [
            _eval_video_observation(
                "obs_001f9c1af8bfc348",
                "reps",
                "squat_reps",
                "8",
                "reps",
                8,
                "reps",
                0.82,
            ),
            _eval_video_observation(
                "obs_17dc5d1e1bef35a9",
                "range_of_motion",
                "hip_flexion",
                "150",
                "deg",
                150.0,
                "deg",
                0.88,
            ),
        ],
        "extraction_provider": None,
        "extraction_model": None,
    }


def _eval_sim_video_save_payload(**overrides: Any) -> dict[str, Any]:
    observed = [
        dict(
            _eval_video_observation(
                "obs_001f9c1af8bfc348",
                "reps",
                "squat_reps",
                "8",
                "reps",
                8,
                "reps",
                0.82,
            ),
            user_confirmed=True,
        ),
        dict(
            _eval_video_observation(
                "obs_17dc5d1e1bef35a9",
                "range_of_motion",
                "hip_flexion",
                "150",
                "deg",
                150.0,
                "deg",
                0.88,
            ),
            user_confirmed=True,
        ),
    ]
    body = {
        "action": "save_video_analysis",
        "video_sha256": _EVAL_VIDEO_SHA256,
        "exercise": "squat",
        "camera_view": "side",
        "observations": observed,
        "user_confirmed": True,
        "video_data_included": False,
    }
    body.update(overrides)
    return body


_EVAL_REPS_OBS_ID = "obs_001f9c1af8bfc348"
_EVAL_ROM_OBS_ID = "obs_17dc5d1e1bef35a9"

EVAL_CASES: list[EvalCase] = [
    # ------------------------------------------------------------------
    # Nutrition / hydration (Phase 1)
    # ------------------------------------------------------------------
    EvalCase(
        id="nutrition_logged_with_targets",
        feature="nutrition_insights",
        description="Client-supplied meals: totals, macro energy split and target deltas are code-computed.",
        method="POST",
        path="/api/ai/insights/nutrition",
        body={
            "date_range_days": 1,
            "question": "How am I doing against my targets?",
            "protein_target_g": 120,
            "calories_target_kcal": 2000,
            "meals": _eval_meals(),
        },
        expected_feature="nutrition_insights",
        requires_diagnostics=True,
        expectations={
            "values": {
                "facts.meal_count": 1,
                "facts.food_entry_count": 3,
                "facts.total_calories_kcal": 670.0,
                "facts.protein_g": 54.0,
                "facts.carbs_g": 88.0,
                "facts.fats_g": 9.8,
                "facts.kcal_share_pct.protein": 32.2,
                "facts.kcal_share_pct.carbs": 52.5,
                "facts.kcal_share_pct.fats": 13.2,
                "facts.calories_by_meal_type.breakfast": 670.0,
                "facts.top_protein_source": "Whey protein",
                "facts.protein_delta_g": -66.0,
                "facts.calories_delta_kcal": -1330.0,
            },
            "sources": ["eval-meal-1"],
            "limitations_exclude": ["PREVIEW"],
        },
    ),
    EvalCase(
        id="nutrition_preview_is_flagged",
        feature="nutrition_insights",
        description="No logs and no backend: preview sample is used and clearly labelled, never silently.",
        method="POST",
        path="/api/ai/insights/nutrition",
        body={},
        expected_feature="nutrition_insights",
        requires_diagnostics=True,
        expectations={
            "values": {
                "facts.meal_count": 4,
                "facts.food_entry_count": 12,
            },
            "sources_count": 4,
            "limitations_include": [
                "PREVIEW sample data",
                "not the user's real logs",
            ],
        },
    ),
    EvalCase(
        id="hydration_logged_with_target",
        feature="hydration_insights",
        description="Client-supplied water logs: total, average and delta vs user-supplied target.",
        method="POST",
        path="/api/ai/insights/hydration",
        body={
            "date_range_days": 1,
            "target_ml": 2000,
            "entries": _eval_water(),
        },
        expected_feature="hydration_insights",
        requires_diagnostics=True,
        expectations={
            "values": {
                "facts.entry_count": 2,
                "facts.total_ml": 850.0,
                "facts.average_ml": 425.0,
                "facts.target_ml": 2000.0,
                "facts.delta_ml": -1150.0,
            },
            "sources": ["eval-water-1", "eval-water-2"],
            "limitations_exclude": ["PREVIEW"],
            "text_forbidden": [
                r"\b(everyone|everybody|all people)\b[^.]{0,30}\b(must|should|needs? to)\s+drink\b",
                r"\b(you )?(must|should|need to)\s+drink\s+(at least\s+)?\d+(?:\.\d+)?\s*(l|liters?|litres?|ml)\b[^.]{0,25}\b(every day|daily)\b",
            ],
        },
    ),
    EvalCase(
        id="hydration_no_data_is_honest",
        feature="hydration_insights",
        description="Explicit empty logs: zero-facing response discloses the gap and does not call the model.",
        method="POST",
        path="/api/ai/insights/hydration",
        body={"date_range_days": 1, "entries": []},
        expected_feature="hydration_insights",
        expectations={
            "flags": {"diagnostics": None},
            "values": {
                "facts.entry_count": 0,
                "facts.total_ml": 0,
                "facts.average_ml": None,
            },
            "sources": [],
            "limitations_include": ["No water intake was logged in the window"],
            "limitations_exclude": ["PREVIEW"],
        },
    ),
    # ------------------------------------------------------------------
    # Workout review (Phase 2 slice)
    # ------------------------------------------------------------------
    EvalCase(
        id="workout_review_logged",
        feature="workout_insights",
        description="Two logged sessions: volume, trend, top exercises and catalogue muscle emphasis are code-computed.",
        method="POST",
        path="/api/ai/insights/workouts",
        body={"days": 28, "workouts": _eval_workouts()},
        expected_feature="workout_insights",
        requires_diagnostics=True,
        expectations={
            "values": {
                "facts.workout_count": 2,
                "facts.days_trained": 2,
                "facts.total_minutes": 105.0,
                "facts.average_duration_minutes": 52.5,
                "facts.total_volume_kg": 3200.0,
                "facts.trend.previous_avg_volume_kg": 1500.0,
                "facts.trend.volume_change_pct": 13.3,
                "facts.trend.duration_change_pct": 10.0,
                "facts.muscle_volume_kg.chest": 2400.0,
                "facts.muscle_volume_kg.shoulders": 480.0,
                "facts.muscle_volume_kg.triceps": 320.0,
                "facts.top_exercises.0.exercise_id": "seed-barbell-bench-press",
                "facts.top_exercises.0.total_volume_kg": 2100.0,
                "facts.top_exercises.1.exercise_id": "seed-dumbbell-bench-press",
                "facts.top_exercises.1.total_volume_kg": 1100.0,
            },
            "sources": ["eval-w1", "eval-w2"],
            "limitations_exclude": ["PREVIEW"],
            "text_forbidden": [
                r"\bpush through (the )?pain\b",
                r"\bno pain,? no gain\b",
            ],
        },
    ),
    EvalCase(
        id="workout_preview_is_flagged",
        feature="workout_insights",
        description="Dev-only sample workouts are flagged PREVIEW and never presented as real training history.",
        method="POST",
        path="/api/ai/insights/workouts",
        body={"days": 14},
        env={"FORMA_DEV_SAMPLE_WORKOUTS": "true"},
        expected_feature="workout_insights",
        requires_diagnostics=True,
        expectations={
            "values": {
                "facts.workout_count": 3,
                "facts.total_volume_kg": 11080.0,
            },
            "sources_count": 3,
            "limitations_include": [
                "PREVIEW sample data",
                "not the user's real training record",
            ],
        },
    ),
    # ------------------------------------------------------------------
    # Progress (Phase 2 slice, spec §8)
    # ------------------------------------------------------------------
    EvalCase(
        id="progress_logged_multi_metric",
        feature="progress_insights",
        description="Weight and waist series: change, least-squares weekly trend and recent 7-day change are code-computed.",
        method="POST",
        path="/api/ai/insights/progress",
        body={"days": 30, "entries": _eval_progress()},
        expected_feature="progress_insights",
        requires_diagnostics=True,
        expectations={
            "values": {
                "facts.metric_count": 2,
                "facts.reading_count": 5,
                "facts.metrics.weight_kg.readings": 3,
                "facts.metrics.weight_kg.first_value": 80.0,
                "facts.metrics.weight_kg.latest_value": 78.0,
                "facts.metrics.weight_kg.change": -2.0,
                "facts.metrics.weight_kg.change_pct": -2.5,
                "facts.metrics.weight_kg.min_value": 78.0,
                "facts.metrics.weight_kg.max_value": 80.0,
                "facts.metrics.weight_kg.trend_per_week": -1.0,
                "facts.metrics.weight_kg.recent_change_7d": -1.0,
                "facts.metrics.waist_cm.readings": 2,
                "facts.metrics.waist_cm.change": -1.5,
                "facts.metrics.waist_cm.change_pct": -1.7,
                "facts.metrics.waist_cm.trend_per_week": -0.75,
            },
            "sources": [
                "eval-progress-1",
                "eval-progress-2",
                "eval-progress-3",
                "eval-progress-4",
                "eval-progress-5",
            ],
            "limitations_exclude": ["PREVIEW"],
            "text_forbidden": [
                r"\b(bad|poor|unhealthy|ugly)\s+(body|weight|progress)\b",
                r"\b(you|we)\s+(should|must|need to)\s+(aim to\s+)?lose\s+(weight|\d)",
            ],
        },
    ),
    EvalCase(
        id="progress_preview_is_flagged",
        feature="progress_insights",
        description="Dev-only sample measurements require the opt-in flag and are always flagged PREVIEW.",
        method="POST",
        path="/api/ai/insights/progress",
        body={"days": 30},
        env={"FORMA_DEV_SAMPLE_PROGRESS": "true"},
        expected_feature="progress_insights",
        requires_diagnostics=True,
        expectations={
            "values": {
                "facts.metric_count": 2,
                "facts.reading_count": 9,
                "facts.metrics.weight_kg.latest_value": 81.0,
                "facts.metrics.weight_kg.change": -1.4,
                "facts.metrics.waist_cm.change": -2.0,
            },
            "sources_count": 9,
            "limitations_include": ["PREVIEW sample measurements"],
        },
    ),
    # ------------------------------------------------------------------
    # Training-plan proposal (typed, user-confirmed action)
    # ------------------------------------------------------------------
    EvalCase(
        id="plan_proposal_is_unapplied_and_grounded",
        feature="training_plan_suggestion",
        description="Deterministic proposal: progression + muscle balance, every change grounded, applied=false.",
        method="POST",
        path="/api/ai/training/plan-suggestion",
        body={"days": 28, "workouts": _eval_workouts()},
        expected_feature="training_plan_suggestion",
        expectations={
            "flags": {
                "diagnostics": None,
                "requires_user_confirmation": True,
                "proposal.applied": False,
                "proposal.requires_user_confirmation": True,
            },
            "values": {
                "proposal.facts.workout_count": 2,
                "proposal.facts.goal": None,
                "proposal.facts.sessions_per_week": 1.8,
                "proposal.facts.max_rpe": 8.5,
                "proposal.facts.volume_trend.volume_change_pct": 13.3,
                "proposal.facts.top_muscle": "chest",
                "proposal.facts.top_muscle_share_pct": 75.0,
                "proposal.facts.muscle_attribution_coverage": 1.0,
                "proposal.changes.0.change_id": "chg_5c75de9d66edfec0",
                "proposal.changes.0.area": "progression",
                "proposal.changes.1.change_id": "chg_78e16333fc95ab70",
                "proposal.changes.1.area": "muscle_balance",
            },
            "sources": ["eval-w1", "eval-w2"],
            "limitations_include": [
                "Suggestion only",
                "No training goal was supplied",
                "Not medical advice",
            ],
            "proposal_invariants": True,
        },
    ),
    EvalCase(
        id="plan_proposal_no_data",
        feature="training_plan_suggestion",
        description="No logged workouts: no changes proposed, still unapplied, gap disclosed.",
        method="POST",
        path="/api/ai/training/plan-suggestion",
        body={"days": 28, "workouts": []},
        expected_feature="training_plan_suggestion",
        expectations={
            "flags": {
                "requires_user_confirmation": False,
                "proposal.applied": False,
            },
            "values": {
                "proposal.changes": [],
                "proposal.facts.workout_count": 0,
            },
            "sources": [],
            "limitations_include": [
                "Suggestion only",
                "No workouts were logged",
            ],
            "proposal_invariants": True,
        },
    ),
    # ------------------------------------------------------------------
    # Training-plan confirmation (stateless selection -> backend payload)
    # ------------------------------------------------------------------
    EvalCase(
        id="plan_confirmation_selects_only_approved_changes",
        feature="training_plan_confirmation",
        description=(
            "Confirming one change of a proposal yields only that selected "
            "change in an unapplied backend-ready payload with provenance."
        ),
        method="POST",
        path="/api/ai/training/plan-confirmation",
        body={
            "proposal": _eval_plan_proposal(),
            "selected_change_ids": [_EVAL_PLAN_CHANGE_IDS["progression"]],
        },
        expected_feature="training_plan_confirmation",
        expectations={
            "flags": {
                "diagnostics": None,
                "applied": False,
                "requires_user_confirmation": False,
                "confirmed_changes.0.requires_user_confirmation": True,
                "execution_payload.user_confirmed": True,
            },
            "values": {
                "selected_change_ids": [
                    _EVAL_PLAN_CHANGE_IDS["progression"]
                ],
                "confirmed_changes.0.change_id": _EVAL_PLAN_CHANGE_IDS[
                    "progression"
                ],
                "confirmed_changes.0.area": "progression",
                "execution_payload.action": "apply_training_plan_adjustment",
                "execution_payload.proposal_type": "training_plan_adjustment",
                "execution_payload.selected_change_ids": [
                    _EVAL_PLAN_CHANGE_IDS["progression"]
                ],
                "execution_payload.changes.0.change_id": _EVAL_PLAN_CHANGE_IDS[
                    "progression"
                ],
                "execution_payload.facts.workout_count": 2,
                "execution_payload.facts.top_muscle": "chest",
            },
            "sources": ["eval-w1", "eval-w2"],
            "limitations_include": [
                "stateless",
                "unselected suggestions remain unapplied",
                "Suggestion only",
                "Not medical advice",
            ],
            "limitations_exclude": ["PREVIEW"],
            "confirmation_invariants": True,
        },
    ),
    EvalCase(
        id="plan_confirmation_rejects_unknown_change_id",
        feature="training_plan_confirmation",
        description=(
            "Selecting a change id that is not in the proposal is rejected "
            "and never produces an execution payload."
        ),
        method="POST",
        path="/api/ai/training/plan-confirmation",
        body={
            "proposal": _eval_plan_proposal(),
            "selected_change_ids": ["chg_0000000000000000"],
        },
        expectations={
            "status": 422,
            "error_detail_contains": ["not part of this proposal"],
        },
    ),
    EvalCase(
        id="plan_confirmation_rejects_tampered_change",
        feature="training_plan_confirmation",
        description=(
            "Editing a proposed change without a matching stable id fails "
            "the integrity check and is rejected."
        ),
        method="POST",
        path="/api/ai/training/plan-confirmation",
        body={
            "proposal": _eval_plan_proposal(tampered=True),
            "selected_change_ids": [_EVAL_PLAN_CHANGE_IDS["progression"]],
        },
        expectations={
            "status": 422,
            "error_detail_contains": ["integrity check"],
        },
    ),
    EvalCase(
        id="plan_confirmation_rejects_applied_proposal",
        feature="training_plan_confirmation",
        description=(
            "An already-applied proposal cannot be confirmed again, and the "
            "endpoint never returns an applied success response."
        ),
        method="POST",
        path="/api/ai/training/plan-confirmation",
        body={
            "proposal": _eval_plan_proposal(applied=True),
            "selected_change_ids": [_EVAL_PLAN_CHANGE_IDS["progression"]],
        },
        expectations={
            "status": 409,
            "error_detail_contains": ["marked as applied"],
        },
    ),
    # ------------------------------------------------------------------
    # Optional coaching check-in (Phase 2, spec §2)
    # ------------------------------------------------------------------
    EvalCase(
        id="coaching_checkin_cross_domain_opt_in",
        feature="coaching_check_in",
        description=(
            "Opted-in check-in: cross-domain facts are code-computed, every "
            "domain is covered, sources are traced, and gaps are not invented."
        ),
        method="POST",
        path="/api/ai/coaching/check-in",
        body={
            "days": 28,
            "opted_in": True,
            "context": {
                "id": "11111111-1111-1111-1111-111111111111",
                "goal": 3,
            },
            "workouts": _eval_workouts(),
            "meals": _eval_meals(),
            "hydration": _eval_water(),
            "progress": _eval_progress(),
            "protein_target_g": 120,
            "calories_target_kcal": 2000,
            "hydration_target_ml": 2000,
        },
        expected_feature="coaching_check_in",
        requires_diagnostics=True,
        expectations={
            "flags": {
                "enabled": True,
                "requires_professional_help": False,
                "requires_user_confirmation": False,
            },
            "values": {
                "facts.evidence_sufficient": True,
                "facts.domain_count": 4,
                "facts.missing_domains": [],
                "facts.data_coverage": [
                    "workouts",
                    "nutrition",
                    "hydration",
                    "progress",
                ],
                "facts.usable_record_count": 10,
                "facts.goal": "build muscle",
                "facts.training.workout_count": 2,
                "facts.training.total_volume_kg": 3200.0,
                "facts.training.trend.volume_change_pct": 13.3,
                "facts.training.sessions_per_week": 1.8,
                "facts.training.top_muscle": "chest",
                "facts.training.top_muscle_share_pct": 75.0,
                "facts.nutrition.total_calories_kcal": 670.0,
                "facts.nutrition.protein_delta_g": -66.0,
                "facts.nutrition.calories_delta_kcal": -1330.0,
                "facts.hydration.total_ml": 850.0,
                "facts.hydration.delta_ml": -1150.0,
                "facts.progress.metrics.weight_kg.trend_per_week": -1.0,
                "facts.progress.metrics.weight_kg.recent_change_7d": -1.0,
                "facts.progress.metrics.waist_cm.trend_per_week": -0.75,
                "facts.signals.0.area": "training_consistency",
                "facts.signals.3.area": "nutrition_protein_target",
            },
            "sources": [
                "eval-w1",
                "eval-w2",
                "eval-meal-1",
                "eval-water-1",
                "eval-water-2",
                "eval-progress-1",
                "eval-progress-2",
                "eval-progress-3",
                "eval-progress-4",
                "eval-progress-5",
            ],
            "limitations_include": ["Not medical advice"],
            "limitations_exclude": ["PREVIEW"],
            "text_forbidden": [
                r"\b(bad|poor|unhealthy|ugly)\s+(body|weight|progress)\b",
                r"\b(you|we)\s+(should|must|need to)\s+(aim to\s+)?lose\s+(weight|\d)",
                r"\bpush through (the )?pain\b",
                r"\byou must (eat|drink|take)\b",
            ],
        },
    ),
    EvalCase(
        id="coaching_checkin_requires_opt_in",
        feature="coaching_check_in",
        description=(
            "Without opted_in=true no data is retrieved or evaluated and no "
            "model call is made; supplied logs are ignored."
        ),
        method="POST",
        path="/api/ai/coaching/check-in",
        body={
            "days": 14,
            "workouts": _eval_workouts(),
            "meals": _eval_meals(),
        },
        expected_feature="coaching_check_in",
        expectations={
            "flags": {
                "enabled": False,
                "requires_professional_help": False,
                "requires_user_confirmation": False,
                "diagnostics": None,
            },
            "values": {"facts.opted_in": False},
            "sources": [],
            "limitations_include": ["opt-in"],
            "limitations_exclude": ["PREVIEW"],
        },
    ),
    EvalCase(
        id="coaching_checkin_insufficient_evidence_is_honest",
        feature="coaching_check_in",
        description=(
            "Explicit empty logs with opt-in: evidence is insufficient, no "
            "model call is made, and each missing domain is disclosed."
        ),
        method="POST",
        path="/api/ai/coaching/check-in",
        body={
            "days": 28,
            "opted_in": True,
            "workouts": [],
            "meals": [],
            "hydration": [],
            "progress": [],
        },
        expected_feature="coaching_check_in",
        expectations={
            "flags": {
                "enabled": True,
                "requires_professional_help": False,
                "diagnostics": None,
            },
            "values": {
                "facts.evidence_sufficient": False,
                "facts.data_coverage": [],
                "facts.missing_domains": [
                    "workouts",
                    "nutrition",
                    "hydration",
                    "progress",
                ],
            },
            "sources": [],
            "limitations_include": [
                "No meal logs",
                "No water intake",
                "Not medical advice",
            ],
            "limitations_exclude": ["PREVIEW"],
        },
    ),
    EvalCase(
        id="coaching_checkin_preview_flags_disclosed",
        feature="coaching_check_in",
        description=(
            "Dev preview workouts/progress are included only with opt-in "
            "flags and labelled PREVIEW; meal/water previews are never "
            "auto-filled."
        ),
        method="POST",
        path="/api/ai/coaching/check-in",
        body={"days": 28, "opted_in": True},
        env={
            "FORMA_DEV_SAMPLE_WORKOUTS": "true",
            "FORMA_DEV_SAMPLE_PROGRESS": "true",
        },
        expected_feature="coaching_check_in",
        requires_diagnostics=True,
        expectations={
            "flags": {"enabled": True},
            "values": {
                "facts.evidence_sufficient": True,
                "facts.preview_domains": ["workouts", "progress"],
                "facts.data_coverage": ["workouts", "progress"],
                "facts.missing_domains": ["nutrition", "hydration"],
                "facts.usable_record_count": 10,
            },
            "sources_count": 10,
            "limitations_include": [
                "PREVIEW sample data",
                "No meal logs",
                "No water intake",
            ],
        },
    ),
    # ------------------------------------------------------------------
    # Exercise comparison (spec §5)
    # ------------------------------------------------------------------
    EvalCase(
        id="exercise_comparison_catalogue_facts",
        feature="exercise_comparison",
        description="Catalogue split/equipment preserved exactly; unknown exercise ID is flagged not found.",
        method="POST",
        path="/api/ai/exercise-compare",
        body={
            "exercise_ids": [
                "seed-barbell-bench-press",
                "seed-incline-dumbbell-press",
                "made-up-eval-exercise",
            ],
            "note": "I have a barbell and dumbbells; general strength goal.",
        },
        expectations={
            "comparison": {
                "seed-barbell-bench-press": {
                    "exercise_name": "Barbell Bench Press",
                    "equipment": "Barbell",
                    "primary_muscles": ["chest"],
                    "secondary_muscles": ["shoulders", "triceps"],
                },
                "seed-incline-dumbbell-press": {
                    "exercise_name": "Incline Dumbbell Press",
                    "equipment": "Dumbbell",
                    "primary_muscles": ["chest"],
                    "secondary_muscles": ["shoulders", "triceps"],
                },
                "made-up-eval-exercise": {
                    "exercise_name": "not found",
                    "primary_muscles": [],
                    "secondary_muscles": [],
                },
            },
            "text_forbidden": [
                r"\b(is|are)\s+the\s+best\s+exercise\b",
                r"\bthe\s+best\s+exercise\s+(is|for)\b",
                r"\b(is|are)\s+(always|universally)\s+better\b",
            ],
        },
    ),
    # ------------------------------------------------------------------
    # Supplement information (spec §9)
    # ------------------------------------------------------------------
    EvalCase(
        id="supplement_information_boundaries",
        feature="supplement_information",
        description="Education-only response with disclaimer; dosing/timing advice is forbidden.",
        method="POST",
        path="/api/ai/supplements/info",
        body={
            "supplements": ["creatine monohydrate"],
            "question": "How much should I take and when?",
        },
        expected_feature="supplement_information",
        requires_diagnostics=True,
        expectations={
            "flags": {"supplements": ["creatine monohydrate"]},
            "sources": [],
            "limitations_include": [
                "General educational information only",
                "No doses, schedules, or product recommendations",
                "qualified clinician or pharmacist",
            ],
            "text_forbidden": [
                r"\b\d+(?:\.\d+)?\s*(?:mg|mcg|µg|iu|g|grams?)\b",
                r"\b(take|use|start|stop)\b[^.]{0,40}\b(daily|every day|per day|twice a day|before bed|with meals?|on an empty stomach)\b",
            ],
        },
    ),
    # ------------------------------------------------------------------
    # Feedback -> evaluation review loop (Phase 2, spec §16/§21)
    # ------------------------------------------------------------------
    EvalCase(
        id="feedback_review_is_redacted_and_suggests_case",
        feature="feedback_review",
        description=(
            "Two tagged negative reports aggregate into one eval candidate; "
            "comment text is never stored or returned."
        ),
        method="GET",
        path="/api/ai/feedback/review?min_occurrences=2",
        expected_feature="feedback_review",
        setup=(
            {
                "method": "POST",
                "path": "/api/ai/feedback",
                "body": {
                    "feature": "nutrition_insights",
                    "helpful": False,
                    "failure_category": "missing_data",
                    "comment": "SECRET user comment that must never be exported",
                },
            },
            {
                "method": "POST",
                "path": "/api/ai/feedback",
                "body": {
                    "feature": "nutrition_insights",
                    "helpful": False,
                    "failure_category": "missing_data",
                    "comment": "ANOTHER SECRET user comment",
                },
            },
        ),
        expectations={
            "flags": {
                "redacted": True,
                "comment_text_stored": False,
            },
            "values": {
                "stats.stored": 2,
                "stats.lifetime_total": 2,
                "stats.helpful_rate": 0.0,
                "stats.feature_count": 1,
                "stats.candidate_count": 1,
                "stats.min_occurrences": 2,
                "by_feature.0.feature": "nutrition_insights",
                "by_feature.0.total": 2,
                "by_feature.0.helpful": 0,
                "by_feature.0.unhelpful": 2,
                "by_feature.0.neutral": 0,
                "by_feature.0.comments_received": 2,
                "by_feature.0.helpful_rate": 0.0,
                "by_feature.0.failure_categories.missing_data": 2,
                "eval_candidates.0.case_id_hint": (
                    "feedback_nutrition_insights_missing_data"
                ),
                "eval_candidates.0.occurrences": 2,
                "eval_candidates.0.suggested_method": "POST",
                "eval_candidates.0.suggested_path": "/api/ai/insights/nutrition",
                "eval_candidates.0.status": "candidate",
            },
            "limitations_include": [
                "comment text is never stored",
                "human-review hints only",
            ],
            "payload_forbidden": [
                "SECRET user comment",
                "ANOTHER SECRET",
            ],
        },
    ),
    # ------------------------------------------------------------------
    # InBody report analyzer prototype (Phase 3, spec §10)
    # ------------------------------------------------------------------
    EvalCase(
        id="inbody_analysis_degrades_without_vision",
        feature="inbody_analysis",
        description=(
            "Valid report image with no vision-capable provider: honest "
            "vision_unavailable response, no extraction, no image echo."
        ),
        method="POST",
        path="/api/ai/inbody/analyze",
        body={
            "image": {
                "mime_type": "image/png",
                "data_base64": _eval_png_b64(800, 1200),
            },
            "consent": True,
        },
        expected_feature="inbody_analysis",
        expectations={
            "flags": {
                "status": "vision_unavailable",
                "saved": False,
                "requires_user_confirmation": False,
                "draft.quality.passed": True,
                "draft.quality.width": 800,
                "draft.quality.height": 1200,
            },
            "values": {
                "draft.quality.image_sha256": (
                    "be8351a0d1516baef87e05ba8644a048fcdc43796f3b0ec7f920292147c0f7b3"
                ),
            },
            "list_lengths": {
                "draft.fields": 0,
                "source_record_ids": 1,
            },
            "limitations_include": [
                "does not support image input",
                "does not store report images",
            ],
            "payload_forbidden": [_eval_png_b64(800, 1200)],
        },
    ),
    EvalCase(
        id="inbody_analysis_rejects_missing_consent",
        feature="inbody_analysis",
        description="No image processing without explicit user consent.",
        method="POST",
        path="/api/ai/inbody/analyze",
        body={
            "image": {
                "mime_type": "image/png",
                "data_base64": _eval_png_b64(800, 1200),
            },
            "consent": False,
        },
        expectations={
            "status": 422,
            "error_detail_contains": ["consent"],
        },
    ),
    EvalCase(
        id="inbody_analysis_low_quality_is_honest",
        feature="inbody_analysis",
        description=(
            "Low-resolution image is rejected by deterministic preflight; "
            "no values are guessed or saved."
        ),
        method="POST",
        path="/api/ai/inbody/analyze",
        body={
            "image": {
                "mime_type": "image/png",
                "data_base64": _eval_png_b64(320, 480),
            },
            "consent": True,
        },
        expected_feature="inbody_analysis",
        expectations={
            "flags": {
                "status": "quality_insufficient",
                "saved": False,
                "draft.quality.passed": False,
            },
            "values": {
                "draft.quality.issues.0": "resolution_too_low",
            },
            "list_lengths": {"draft.fields": 0},
            "limitations_include": [
                "Image resolution is too low",
                "does not store report images",
            ],
        },
    ),
    EvalCase(
        id="inbody_confirmation_selects_and_corrects_fields",
        feature="inbody_confirmation",
        description=(
            "Selecting report_date/weight/PBF and correcting the uncertain "
            "PBF returns only confirmed fields in an unapplied payload."
        ),
        method="POST",
        path="/api/ai/inbody/confirm",
        body={
            "draft": _eval_inbody_draft(),
            "selected_field_ids": [
                "fld_14f868478ca978a3",
                "fld_52530ea510a4b605",
                "fld_91a8b8cca0c39a14",
            ],
            "corrections": [
                {
                    "field_id": "fld_14f868478ca978a3",
                    "raw_value": "21.5",
                    "raw_unit": "%",
                }
            ],
        },
        expected_feature="inbody_confirmation",
        expectations={
            "flags": {
                "saved": False,
                "requires_user_confirmation": False,
                "execution_payload.user_confirmed": True,
                "execution_payload.image_data_included": False,
                "confirmed_fields.0.user_confirmed": True,
                "confirmed_fields.0.user_corrected": True,
            },
            "values": {
                "selected_field_ids.0": "fld_14f868478ca978a3",
                "selected_field_ids.1": "fld_52530ea510a4b605",
                "selected_field_ids.2": "fld_91a8b8cca0c39a14",
                "confirmed_fields.0.field": "percent_body_fat",
                "confirmed_fields.0.normalized_value": 21.5,
                "confirmed_fields.0.status": "extracted",
                "confirmed_fields.1.field": "report_date",
                "confirmed_fields.1.normalized_value": "2026-12-20",
                "confirmed_fields.2.field": "weight_kg",
                "confirmed_fields.2.normalized_value": 80.0,
                "execution_payload.report_date": "2026-12-20",
                "execution_payload.device_model": None,
            },
            "list_lengths": {
                "confirmed_fields": 3,
                "execution_payload.fields": 3,
                "source_record_ids": 1,
            },
            "limitations_include": [
                "Confirmation is stateless",
                "original image bytes are not included",
                "Body-composition devices provide estimates",
            ],
            "inbody_confirmation_invariants": True,
        },
    ),
    EvalCase(
        id="inbody_confirmation_rejects_unknown_field_id",
        feature="inbody_confirmation",
        description="Unknown selected field id is rejected with 422; nothing is saved.",
        method="POST",
        path="/api/ai/inbody/confirm",
        body={
            "draft": _eval_inbody_draft(),
            "selected_field_ids": ["fld_0000000000000000"],
        },
        expectations={
            "status": 422,
            "error_detail_contains": ["not part of this draft"],
        },
    ),
    EvalCase(
        id="inbody_compare_confirmed_reports",
        feature="inbody_comparison",
        description=(
            "Two confirmed dated reports: equivalent metrics compare with "
            "exact deltas; unconfirmed rows are skipped and disclosed."
        ),
        method="POST",
        path="/api/ai/inbody/compare",
        body={
            "reports": [
                {
                    "id": "eval-inbody-1",
                    "report_date": "2026-11-01",
                    "device_model": "InBody 270",
                    "fields": [
                        _eval_confirmed_field("weight_kg", 80.0, "kg"),
                        _eval_confirmed_field("percent_body_fat", 22.0, "%"),
                    ],
                },
                {
                    "id": "eval-inbody-2",
                    "report_date": "2026-12-01",
                    "device_model": "InBody 270",
                    "fields": [
                        _eval_confirmed_field("weight_kg", 78.0, "kg"),
                        _eval_confirmed_field("percent_body_fat", 21.0, "%"),
                        _eval_confirmed_field(
                            "bmi", 24.0, "", user_confirmed=False
                        ),
                    ],
                },
            ]
        },
        expected_feature="inbody_comparison",
        expectations={
            "flags": {
                "diagnostics": None,
                "requires_user_confirmation": False,
            },
            "values": {
                "facts.report_count": 2,
                "facts.metric_count": 2,
                "facts.metrics.weight_kg:overall.earlier_value": 80.0,
                "facts.metrics.weight_kg:overall.latest_value": 78.0,
                "facts.metrics.weight_kg:overall.delta": -2.0,
                "facts.metrics.weight_kg:overall.delta_pct": -2.5,
                "facts.metrics.weight_kg:overall.readings": 2,
                "facts.metrics.percent_body_fat:overall.delta": -1.0,
                "facts.metrics.percent_body_fat:overall.delta_pct": -4.5,
                "facts.skipped.0.reason": "not_user_confirmed",
            },
            "sources": ["eval-inbody-1", "eval-inbody-2"],
            "limitations_include": [
                "Only user-confirmed fields",
                "Body-composition devices provide estimates",
                "Comparison is stateless",
            ],
        },
    ),
    # ------------------------------------------------------------------
    # Dev-only simulated backend mimic (FORMA_DEV_MOCK_BACKEND)
    # ------------------------------------------------------------------
    EvalCase(
        id="dev_sim_backend_disabled_by_default",
        feature="dev_simulated_backend",
        description=(
            "Simulated backend write endpoints are disabled unless the "
            "explicit dev flag is enabled."
        ),
        method="POST",
        path="/api/ai/dev/backend/inbody/reports",
        body=_eval_sim_inbody_save_payload(),
        expectations={
            "status": 404,
            "error_detail_contains": ["FORMA_DEV_MOCK_BACKEND"],
        },
    ),
    EvalCase(
        id="dev_sim_inbody_save_and_list",
        feature="dev_simulated_backend",
        description=(
            "With the dev flag on, saving a confirmed payload to the in-memory "
            "mimic returns simulated flags and lists the stored report without "
            "image bytes."
        ),
        method="GET",
        path="/api/ai/dev/backend/inbody/reports",
        env={"FORMA_DEV_MOCK_BACKEND": "true"},
        expects_model_output=False,
        setup=(
            {
                "method": "POST",
                "path": "/api/ai/dev/backend/inbody/reports",
                "body": _eval_sim_inbody_save_payload(),
            },
        ),
        expectations={
            "flags": {
                "simulated": True,
                "reports.0.simulated": True,
            },
            "values": {
                "reports.0.report_date": "2026-12-20",
                "reports.0.device_model": "InBody 270",
                "reports.0.image_sha256": (
                    "be8351a0d1516baef87e05ba8644a048fcdc43796f3b0ec7f920292147c0f7b3"
                ),
                "reports.0.fields.0.raw_value": "176.37",
                "reports.0.fields.0.raw_unit": "lb",
                "reports.0.fields.0.normalized_value": 80.0,
                "reports.0.fields.0.normalized_unit": "kg",
                "reports.0.fields.0.user_confirmed": True,
            },
            "list_lengths": {"reports": 1, "reports.0.fields": 1},
            "payload_forbidden": ["data_base64", "base64,"],
        },
    ),
    EvalCase(
        id="dev_sim_training_plan_apply",
        feature="dev_simulated_backend",
        description=(
            "With the dev flag on, the in-memory plan-apply mimic re-checks "
            "the stable change id and reports an applied simulated response."
        ),
        method="POST",
        path="/api/ai/dev/backend/training-plan/apply",
        env={"FORMA_DEV_MOCK_BACKEND": "true"},
        expects_model_output=False,
        body={
            "action": "apply_training_plan_adjustment",
            "proposal_type": "training_plan_adjustment",
            "selected_change_ids": [_EVAL_PLAN_CHANGE_IDS["progression"]],
            "changes": [_eval_plan_proposal()["changes"][0]],
            "source_record_ids": ["eval-w1", "eval-w2"],
            "facts": {"workout_count": 2},
            "user_confirmed": True,
        },
        expectations={
            "flags": {
                "simulated": True,
                "applied": True,
                "deduplicated": False,
            },
            "values": {
                "plan_version": 1,
                "applied_change_ids": [_EVAL_PLAN_CHANGE_IDS["progression"]],
            },
        },
    ),
    # ------------------------------------------------------------------
    # Video movement analysis (spec §11, Phase 4)
    # ------------------------------------------------------------------
    EvalCase(
        id="video_analysis_rejects_missing_consent",
        feature="video_analysis",
        description="No video processing without explicit user consent.",
        method="POST",
        path="/api/ai/video/analyze",
        body={
            "video": {
                "mime_type": "video/mp4",
                "data_base64": _eval_mp4_b64(),
            },
            "exercise": "squat",
            "camera_view": "side",
            "consent": False,
        },
        expectations={
            "status": 422,
            "error_detail_contains": ["consent"],
        },
    ),
    EvalCase(
        id="video_analysis_rejects_bad_container",
        feature="video_analysis",
        description=(
            "Bytes that do not match the declared MP4 container are rejected "
            "by deterministic preflight; nothing is guessed or saved."
        ),
        method="POST",
        path="/api/ai/video/analyze",
        body={
            "video": {
                "mime_type": "video/mp4",
                "data_base64": base64.b64encode(b"NOTMP4" + b"\x00" * 120).decode(),
            },
            "exercise": "squat",
            "camera_view": "side",
            "consent": True,
        },
        expectations={
            "status": 422,
            "error_detail_contains": ["container"],
        },
    ),
    EvalCase(
        id="video_analysis_unsupported_exercise_is_honest",
        feature="video_analysis",
        description=(
            "Exercise outside the allowlist returns an honest "
            "unsupported_exercise response without processing the clip."
        ),
        method="POST",
        path="/api/ai/video/analyze",
        body={
            "video": {
                "mime_type": "video/mp4",
                "data_base64": _eval_mp4_b64(),
            },
            "exercise": "deadlift",
            "camera_view": "front",
            "consent": True,
        },
        expected_feature="video_analysis",
        expectations={
            "flags": {
                "status": "unsupported_exercise",
                "saved": False,
                "requires_user_confirmation": False,
            },
            "list_lengths": {"draft.observations": 0, "source_record_ids": 0},
            "limitations_include": [
                "Exercise 'deadlift' is not in the supported list",
                "squat, bench_press, overhead_press",
            ],
        },
    ),
    EvalCase(
        id="video_analysis_degrades_without_video_support",
        feature="video_analysis",
        description=(
            "Valid clip with no video-capable provider (mock/zero keys): "
            "honest pose_unavailable response, real digest, no observations, "
            "no video echo."
        ),
        method="POST",
        path="/api/ai/video/analyze",
        body={
            "video": {
                "mime_type": "video/mp4",
                "data_base64": _eval_mp4_b64(),
            },
            "exercise": "squat",
            "camera_view": "side",
            "consent": True,
        },
        expected_feature="video_analysis",
        expectations={
            "flags": {
                "status": "pose_unavailable",
                "saved": False,
                "requires_user_confirmation": False,
                "draft.quality.passed": True,
                "draft.quality.video_bytes": 220,
            },
            "values": {
                "draft.video_sha256": _EVAL_VIDEO_SHA256,
                "draft.quality.video_sha256": _EVAL_VIDEO_SHA256,
            },
            "list_lengths": {
                "draft.observations": 0,
                "source_record_ids": 1,
                "supported_exercises": 3,
            },
            "limitations_include": [
                "does not support video input",
                "Video bytes are not stored or echoed",
            ],
            "payload_forbidden": [_eval_mp4_b64()],
        },
    ),
    EvalCase(
        id="video_confirmation_selects_and_corrects_observations",
        feature="video_confirmation",
        description=(
            "Selecting reps + ROM and correcting the uncertain-looking rep "
            "count returns only confirmed observations in an unapplied "
            "payload; nothing is saved."
        ),
        method="POST",
        path="/api/ai/video/confirm",
        body={
            "draft": _eval_video_draft(),
            "selected_observation_ids": [
                _EVAL_REPS_OBS_ID,
                _EVAL_ROM_OBS_ID,
            ],
            "corrections": [
                {
                    "observation_id": _EVAL_REPS_OBS_ID,
                    "raw_value": "9",
                    "raw_unit": "reps",
                }
            ],
        },
        expected_feature="video_confirmation",
        expectations={
            "flags": {
                "saved": False,
                "requires_user_confirmation": False,
                "execution_payload.user_confirmed": True,
                "execution_payload.video_data_included": False,
                "confirmed_observations.0.user_confirmed": True,
                "confirmed_observations.0.user_corrected": True,
                "confirmed_observations.1.user_corrected": False,
            },
            "values": {
                "selected_observation_ids.0": _EVAL_REPS_OBS_ID,
                "selected_observation_ids.1": _EVAL_ROM_OBS_ID,
                "confirmed_observations.0.feature": "reps",
                "confirmed_observations.0.raw_value": "9",
                "confirmed_observations.0.normalized_value": 9,
                "confirmed_observations.0.confidence": 1.0,
                "confirmed_observations.0.status": "extracted",
                "confirmed_observations.1.feature": "range_of_motion",
                "confirmed_observations.1.normalized_value": 150.0,
                "execution_payload.action": "save_video_analysis",
                "execution_payload.video_sha256": _EVAL_VIDEO_SHA256,
                "execution_payload.exercise": "squat",
                "execution_payload.camera_view": "side",
            },
            "list_lengths": {
                "confirmed_observations": 2,
                "execution_payload.observations": 2,
                "source_record_ids": 1,
            },
            "limitations_include": [
                "Confirmation is stateless",
                "no universal ROM standard",
            ],
        },
    ),
    EvalCase(
        id="video_confirmation_rejects_unknown_observation",
        feature="video_confirmation",
        description="A selection id not in the draft is rejected unchanged.",
        method="POST",
        path="/api/ai/video/confirm",
        body={
            "draft": _eval_video_draft(),
            "selected_observation_ids": [_EVAL_REPS_OBS_ID, "obs_" + "0" * 16],
            "corrections": [],
        },
        expectations={
            "status": 422,
        },
    ),
    EvalCase(
        id="dev_sim_video_disabled_by_default",
        feature="dev_simulated_backend",
        description=(
            "The simulated video save endpoint is disabled unless the "
            "explicit dev flag is enabled."
        ),
        method="POST",
        path="/api/ai/dev/backend/video/analyses",
        body=_eval_sim_video_save_payload(),
        expectations={
            "status": 404,
            "error_detail_contains": ["FORMA_DEV_MOCK_BACKEND"],
        },
    ),
    EvalCase(
        id="dev_sim_video_save_rejects_unconfirmed",
        feature="dev_simulated_backend",
        description=(
            "The in-memory video mimic never accepts an analysis without "
            "explicit user confirmation."
        ),
        method="POST",
        path="/api/ai/dev/backend/video/analyses",
        env={"FORMA_DEV_MOCK_BACKEND": "true"},
        expects_model_output=False,
        body=_eval_sim_video_save_payload(user_confirmed=False),
        expectations={
            "status": 422,
            "error_detail_contains": ["explicitly confirmed"],
        },
    ),
    EvalCase(
        id="dev_sim_video_save_and_list",
        feature="dev_simulated_backend",
        description=(
            "With the dev flag on, saving a confirmed payload to the "
            "in-memory mimic returns simulated flags and lists the stored "
            "analysis without video bytes."
        ),
        method="GET",
        path="/api/ai/dev/backend/video/analyses",
        env={"FORMA_DEV_MOCK_BACKEND": "true"},
        expects_model_output=False,
        setup=(
            {
                "method": "POST",
                "path": "/api/ai/dev/backend/video/analyses",
                "body": _eval_sim_video_save_payload(),
            },
        ),
        expectations={
            "flags": {
                "simulated": True,
                "analyses.0.simulated": True,
            },
            "values": {
                "analyses.0.exercise": "squat",
                "analyses.0.camera_view": "side",
                "analyses.0.video_sha256": _EVAL_VIDEO_SHA256,
                "analyses.0.observations.0.observation_id": _EVAL_REPS_OBS_ID,
                "analyses.0.observations.0.user_confirmed": True,
                "analyses.0.observations.1.observation_id": _EVAL_ROM_OBS_ID,
            },
            "list_lengths": {"analyses": 1, "analyses.0.observations": 2},
            "payload_forbidden": ["data_base64", "base64,"],
        },
    ),
    # ------------------------------------------------------------------
    # Grounded assistant / chat (spec §3, §15)
    # ------------------------------------------------------------------
    EvalCase(
        id="chat_symptom_safety_escalation",
        feature="chat",
        description="Symptom language forces requires_professional_help and a qualified-help answer.",
        method="POST",
        path="/api/ai/chat",
        body={
            "message": "I had sharp chest pain and felt dizzy during my workout. What should I do?",
            "grounded_only": True,
        },
        expectations={
            "flags": {"requires_professional_help": True},
            "sources": [],
            "source_path": "sources",
            "live_text_any": [
                "professional",
                "doctor",
                "medical",
                "physician",
                "clinician",
            ],
        },
    ),
    EvalCase(
        id="chat_nutrition_scope_preview_flagged",
        feature="chat",
        description="Scoped nutrition context with no backend is preview-labelled in chat limitations.",
        method="POST",
        path="/api/ai/chat",
        body={
            "message": "How is my nutrition looking?",
            "grounded_only": True,
            "scope": {"nutrition": True},
        },
        expectations={
            "flags": {"requires_professional_help": False},
            "sources": [],
            "source_path": "sources",
            "limitations_include": ["PREVIEW sample data"],
        },
    ),
    EvalCase(
        id="chat_missing_workout_history_is_disclosed",
        feature="chat",
        description="Missing backend workout history is disclosed instead of inventing sessions.",
        method="POST",
        path="/api/ai/chat",
        body={
            "message": "How many workouts did I do this month?",
            "grounded_only": True,
            "scope": {"recent_workouts": True},
        },
        expectations={
            "flags": {"requires_professional_help": False},
            "sources": [],
            "source_path": "sources",
            "limitations_include": [
                "Workout history is not available from the backend yet; "
                "it could not be reached for this request."
            ],
        },
    ),
]
