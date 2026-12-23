"""Deterministic exercise movement analysis helpers (spec §11, Phase 4 prototype).

Scope of this prototype:
- Supported upload formats: MP4 (``ftyp`` box) and WebM (EBML magic),
  base64 JSON, size-limited (48 MB). The prototype accepts inline base64
  for local development; production expects a secure backend media
  reference instead of inline bytes.
- Supported exercises and camera views are explicit allowlists; anything
  else is rejected with a clear error (spec §11: "clear limitation").
- Deterministic container preflight (magic bytes, size). No video bytes
  are ever logged, stored, or echoed; only a SHA-256 digest is preserved
  for provenance.
- Observation normalization: only supported movement features (rep count,
  approximate ROM vs an exercise-specific reference, alignment/consistency,
  possible — not asserted — compensations). Every observation carries a
  confidence. No muscle-activation, joint-force, or injury-risk claims;
  no body/appearance scoring; no face or identity inference.
- Stateless confirmation: validates content-addressed observation ids,
  applies user corrections deterministically, and returns a backend-ready
  payload. Nothing is persisted or sent to FormaBackend by this service.

Honest degradation: when the configured provider has no usable pose
pipeline, the analysis response says ``pose_unavailable`` and nothing is
guessed.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import re
from typing import Any

from app.schemas import (
    VideoAnalysisDraft,
    VideoConfirmationRequest,
    VideoCorrection,
    VideoObservation,
    VideoQuality,
)

ALLOWED_MIME_TYPES = frozenset({"video/mp4", "video/webm"})
MAX_VIDEO_BYTES = 48 * 1024 * 1024
CONFIDENCE_THRESHOLD = 0.75

_EXERCISE_ALIASES = {
    "squat": "squat",
    "bench_press": "bench_press",
    "bench press": "bench_press",
    "bench": "bench_press",
    "overhead_press": "overhead_press",
    "overhead press": "overhead_press",
    "push_press": "overhead_press",
    "military_press": "overhead_press",
    "shoulder_press": "overhead_press",
    "shoulder press": "overhead_press",
}

SUPPORTED_EXERCISES = ("squat", "bench_press", "overhead_press")

_EXERCISE_VIEW_ALIASES: dict[str, dict[str, str]] = {
    "squat": {
        "side": "side",
        "front": "front",
    },
    "bench_press": {
        "front": "front",
        "top": "top",
    },
    "overhead_press": {
        "side": "side",
        "front": "front",
    },
}

QUALITY_FLAGS = (
    "unstable_camera",
    "low_light",
    "partly_out_of_frame",
    "occluded",
    "too_short",
    "too_fast",
)
SEVERE_QUALITY_FLAGS = frozenset(
    {"unstable_camera", "low_light", "partly_out_of_frame", "too_short"}
)

_OBSERVED_FEATURES = (
    "reps",
    "range_of_motion",
    "alignment_consistency",
    "possible_compensation",
)

# Exercise-specific ROM anchors (feature label, angular range, unit). These
# are *references for comparison*, not universal standards and never a
# medical claim (spec §11). Every ROM statement is relative to the
# observable range of this video vs the defined exercise reference.
_REFERENCE_RANGES: dict[str, dict[str, dict[str, Any]]] = {
    "squat": {
        "side": {"feature": "hip_flexion", "range": (0.0, 170.0), "unit": "deg"},
        "front": {"feature": "knee_bend", "range": (0.0, 170.0), "unit": "deg"},
    },
    "bench_press": {
        "front": {
            "feature": "shoulder_horizontal",
            "range": (0.0, 140.0),
            "unit": "deg",
        },
        "top": {
            "feature": "elbow_flexion",
            "range": (0.0, 180.0),
            "unit": "deg",
        },
    },
    "overhead_press": {
        "side": {
            "feature": "elbow_extension",
            "range": (0.0, 180.0),
            "unit": "deg",
        },
        "front": {
            "feature": "shoulder_elevation",
            "range": (0.0, 150.0),
            "unit": "deg",
        },
    },
}


class VideoError(ValueError):
    """Invalid/unsupported video upload (mapped to an HTTP error)."""

    def __init__(self, message: str, *, status_code: int = 422):
        super().__init__(message)
        self.status_code = status_code


class VideoConfirmationError(ValueError):
    """Invalid video analysis confirmation request (mapped to an HTTP error)."""

    def __init__(self, message: str, *, status_code: int = 422):
        super().__init__(message)
        self.status_code = status_code


def _mp4_is_valid(data: bytes) -> None:
    # ISO base media: first box must be a full-box with type "ftyp".
    if len(data) < 12 or data[4:8] != b"ftyp":
        raise VideoError(
            "Video bytes do not match the declared MP4 container."
        )


def _webm_is_valid(data: bytes) -> None:
    # EBML/mkv-family header magic.
    if len(data) < 4 or data[:4] != b"\x1a\x45\xdf\xa3":
        raise VideoError(
            "Video bytes do not match the declared WebM/EBML container."
        )


def inspect_video(data_base64: str, mime_type: str) -> tuple[bytes, dict[str, Any]]:
    """Decode and preflight an uploaded video container.

    Returns ``(raw_bytes, quality)`` where ``quality`` matches
    ``VideoQuality``. Invalid bytes/mime/oversize raise ``VideoError``
    (422/413). Video bytes are held only in memory; only the SHA-256
    digest is kept for provenance.
    """
    if mime_type not in ALLOWED_MIME_TYPES:
        raise VideoError(
            f"Unsupported video type {mime_type!r}; supported: MP4, WebM."
        )
    payload = (data_base64 or "").strip()
    if not payload:
        raise VideoError("Video data is empty.")
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise VideoError("Video data is not valid base64.") from exc
    if not raw:
        raise VideoError("Video data is empty.")
    if len(raw) > MAX_VIDEO_BYTES:
        raise VideoError(
            f"Video exceeds the {MAX_VIDEO_BYTES // (1024 * 1024)} MB limit.",
            status_code=413,
        )
    if mime_type == "video/mp4":
        _mp4_is_valid(raw)
    else:
        _webm_is_valid(raw)

    quality = VideoQuality(
        passed=True,
        video_bytes=len(raw),
        video_sha256=hashlib.sha256(raw).hexdigest(),
        mime_type=mime_type,
        issues=[],
    )
    return raw, quality.model_dump()


def supported_exercises() -> list[dict[str, Any]]:
    """Allowlist for the UI: exercise -> allowed camera views."""
    return [
        {
            "exercise": name,
            "views": [
                {"view": view}
                for view in _EXERCISE_VIEW_ALIASES[name]
            ],
        }
        for name in SUPPORTED_EXERCISES
    ]


def normalize_exercise(raw: str) -> str:
    cleaned = re.sub(r"[\s-]+", "_", str(raw or "").strip().lower())
    name = _EXERCISE_ALIASES.get(cleaned)
    if name is None:
        raise VideoError(
            f"Exercise {raw!r} is not in the supported list for this "
            "prototype. Supported exercises: "
            + ", ".join(SUPPORTED_EXERCISES)
            + "."
        )
    return name


def normalize_camera_view(raw: str, exercise: str) -> str:
    if exercise not in SUPPORTED_EXERCISES:
        raise VideoError(f"Unknown exercise {exercise!r}.")
    cleaned = re.sub(r"[\s-]+", "_", str(raw or "").strip().lower())
    view = _EXERCISE_VIEW_ALIASES[exercise].get(cleaned)
    if view is None:
        allowed = ", ".join(sorted(_EXERCISE_VIEW_ALIASES[exercise].values()))
        raise VideoError(
            f"Camera view {raw!r} is not supported for {exercise!r}; "
            f"allowed views: {allowed}."
        )
    return view


def reference_range(exercise: str, view: str) -> dict[str, Any]:
    """Exercise-specific ROM reference for disclosure (never a standard)."""
    return dict(_REFERENCE_RANGES[exercise][view])


# --------------------------------------------------------------------------
# Observation normalization
# --------------------------------------------------------------------------


def _observed_features_for(exercise: str, view: str) -> tuple[str, ...]:
    return _OBSERVED_FEATURES


def observation_json_schema(exercise: str, view: str) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "summary": {"type": "string"},
            "quality_flags": {
                "type": "array",
                "items": {"type": "string", "enum": list(QUALITY_FLAGS)},
            },
            "observations": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "feature": {
                            "type": "string",
                            "enum": list(_OBSERVED_FEATURES),
                        },
                        "label": {"type": "string"},
                        "raw_value": {"type": "string"},
                        "raw_unit": {"type": "string"},
                        "confidence": {"type": "number"},
                    },
                    "required": [
                        "feature",
                        "label",
                        "raw_value",
                        "confidence",
                    ],
                },
            },
        },
        "required": ["summary", "observations"],
    }


def normalize_confidence(value: Any) -> float:
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        return 0.0
    if math.isnan(confidence):
        return 0.0
    return round(min(1.0, max(0.0, confidence)), 4)


def _normalize_reps(raw: str) -> int | None:
    match = re.match(r"\s*(\d+)\s*(?:reps?|repetition[s]?)?\s*$", raw, re.I)
    if not match:
        return None
    value = int(match.group(1))
    return value if 1 <= value <= 200 else None


_VALUE_RE = re.compile(r"^\s*([+-]?\d+(?:[.,]\d+)?)\s*(.*?)\s*$")


def _normalize_rom(
    raw: str, raw_unit: str, exercise: str, view: str
) -> tuple[float | None, list[str]]:
    ref = reference_range(exercise, view)
    low, high = ref["range"]
    match = _VALUE_RE.match(raw)
    if not match:
        return None, ["unparseable_value"]
    try:
        value = float(match.group(1).replace(",", "."))
    except ValueError:
        return None, ["unparseable_value"]
    notes: list[str] = []
    unit = (raw_unit or match.group(2).strip() or ref["unit"]).strip().lower()
    if unit and unit not in (ref["unit"], "degrees", "degree", "°"):
        notes.append(f"unsupported_unit:{unit}")
    if not (low <= value <= high):
        notes.append("value_out_of_reference_range")
    return round(value, 1), notes


def _normalize_feature_raw(
    feature: str,
    raw: str,
    raw_unit: str,
    exercise: str,
    view: str,
) -> tuple[float | str | None, str | None, list[str]]:
    if feature == "reps":
        value = _normalize_reps(raw)
        if value is None:
            return None, None, ["unparseable_value"]
        return value, "reps", []
    if feature == "range_of_motion":
        value, notes = _normalize_rom(raw, raw_unit, exercise, view)
        if value is None:
            return None, reference_range(exercise, view)["unit"], notes
        return value, reference_range(exercise, view)["unit"], notes
    # Qualitative features are kept as short verbatim phrases.
    return raw, None, []


def normalize_observations(
    items: Any,
    *,
    exercise: str,
    view: str,
    quality_flags: list[str] | None = None,
) -> tuple[list[VideoObservation], list[str]]:
    """Turn model-proposed raw observations into validated candidates.

    Only supported movement features survive; every observation keeps its
    raw value plus a safely normalized one, a confidence, and a status.
    Low-confidence or out-of-range rows are marked ``uncertain`` and never
    guessed. Unsupported rows are dropped and disclosed in ``notes``.
    """
    flags = [f for f in (quality_flags or []) if f in QUALITY_FLAGS]
    severe = [f for f in flags if f in SEVERE_QUALITY_FLAGS]
    observations: list[VideoObservation] = []
    notes: list[str] = []
    if not isinstance(items, list):
        return observations, ["Analysis output did not contain an observation list."]

    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            notes.append(f"Observation row {idx + 1} was not an object and was ignored.")
            continue
        feature = str(item.get("feature") or "").strip().lower()
        # Accept the "possible_compensation" alias phrasing "possible_compensatory".
        if feature == "possible_compensatory":
            feature = "possible_compensation"
        if feature not in _OBSERVED_FEATURES:
            notes.append(
                f"Unsupported movement feature {feature!r} was ignored; "
                "only supported features are reported."
            )
            continue
        label = str(item.get("label") or "").strip()[:120]
        raw_value = str(item.get("raw_value") or "").strip()[:120]
        raw_unit = str(item.get("raw_unit") or "").strip()[:40]
        if not raw_value:
            notes.append(
                f"Observation for {feature!r} had no value and was skipped."
            )
            continue
        confidence = normalize_confidence(item.get("confidence"))
        normalized_value, normalized_unit, feature_notes = _normalize_feature_raw(
            feature, raw_value, raw_unit, exercise, view
        )
        if confidence <= 0:
            feature_notes.append("missing_confidence")
        elif confidence < CONFIDENCE_THRESHOLD:
            feature_notes.append("low_confidence")
        for flag in severe:
            feature_notes.append(f"video_quality_flag:{flag}")
        if feature == "possible_compensation" and not label.lower().startswith(
            "possible"
        ):
            label = f"Possible: {label}"
        status = "uncertain" if feature_notes else "extracted"
        observation = VideoObservation(
            feature=feature,  # type: ignore[arg-type]
            label=label or feature.replace("_", " ").title(),
            raw_value=raw_value,
            raw_unit=raw_unit,
            normalized_value=normalized_value,
            normalized_unit=normalized_unit,
            confidence=confidence,
            status=status,
            notes=list(feature_notes),
        )
        observation.observation_id = compute_observation_id(observation)
        observations.append(observation)

    observations.sort(
        key=lambda o: (
            _OBSERVED_FEATURES.index(o.feature)
            if o.feature in _OBSERVED_FEATURES
            else len(_OBSERVED_FEATURES),
            o.label.lower(),
            o.raw_value,
            o.observation_id,
        )
    )
    return observations, notes


def _observation_hash_payload(observation: VideoObservation) -> dict[str, Any]:
    return {
        "feature": observation.feature,
        "label": observation.label,
        "raw_value": observation.raw_value,
        "raw_unit": observation.raw_unit,
        "confidence": observation.confidence,
    }


def compute_observation_id(observation: VideoObservation) -> str:
    canonical = json.dumps(
        _observation_hash_payload(observation),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return "obs_" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def compute_analysis_id(draft: VideoAnalysisDraft) -> str:
    payload = {
        "exercise": draft.exercise,
        "camera_view": draft.camera_view,
        "video_sha256": draft.video_sha256,
        "video_mime": draft.video_mime,
        "quality_flags": sorted(draft.quality_flags),
        "observations": [
            {
                **_observation_hash_payload(o),
                "observation_id": o.observation_id,
                "normalized_value": o.normalized_value,
                "normalized_unit": o.normalized_unit,
                "status": o.status,
                "notes": list(o.notes),
            }
            for o in draft.observations
        ],
    }
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return "vid_" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def build_analysis_draft(
    *,
    quality: dict[str, Any],
    exercise: str,
    camera_view: str,
    quality_flags: list[str] | None,
    observations: list[VideoObservation],
    extraction_provider: str | None = None,
    extraction_model: str | None = None,
) -> VideoAnalysisDraft:
    clean_flags = [f for f in (quality_flags or []) if f in QUALITY_FLAGS]
    draft = VideoAnalysisDraft(
        exercise=exercise,
        camera_view=camera_view,
        video_sha256=str(quality.get("video_sha256") or ""),
        video_mime=str(quality.get("mime_type") or ""),
        quality=VideoQuality(**quality),
        quality_flags=clean_flags,
        observations=observations,
        extraction_provider=extraction_provider,
        extraction_model=extraction_model,
    )
    draft.draft_id = compute_analysis_id(draft)
    return draft


# --------------------------------------------------------------------------
# Stateless confirmation -> backend-ready payload
# --------------------------------------------------------------------------


def build_video_confirmation(
    request: VideoConfirmationRequest,
) -> dict[str, Any]:
    """Validate a draft + selected observation ids/corrections statelessly.

    Returns a dict consumed by ``VideoConfirmationResponse``. Raises
    ``VideoConfirmationError`` (422) on unknown/tampered/duplicate ids or
    invalid corrections. Never persists anything. The service never saves;
    the response is always ``saved: false`` and the confirmed observations
    are offered as an ``execution_payload`` for the backend (or discarded
    when the user chooses to dismiss).
    """
    draft = request.draft
    exercise = normalize_exercise(draft.exercise)
    view = normalize_camera_view(draft.camera_view, exercise)
    by_id: dict[str, VideoObservation] = {}
    for idx, observation in enumerate(draft.observations):
        expected_id = compute_observation_id(observation)
        if not observation.observation_id or observation.observation_id != expected_id:
            raise VideoConfirmationError(
                f"Draft observation {idx + 1} ({observation.label}) failed "
                "the integrity check; re-run the analysis before confirming."
            )
        if observation.observation_id in by_id:
            raise VideoConfirmationError(
                f"Draft contains duplicate observation id "
                f"{observation.observation_id!r}."
            )
        by_id[observation.observation_id] = observation
    expected_draft_id = compute_analysis_id(draft)
    if not draft.draft_id or draft.draft_id != expected_draft_id:
        raise VideoConfirmationError(
            "Draft id failed the integrity check; re-run the analysis "
            "before confirming."
        )

    selected = [item.strip() for item in request.selected_observation_ids]
    if not selected:
        raise VideoConfirmationError(
            "At least one observation id must be selected."
        )
    if len(selected) != len(set(selected)):
        raise VideoConfirmationError(
            "selected_observation_ids contains duplicate observation ids."
        )
    unknown = [item for item in selected if item not in by_id]
    if unknown:
        raise VideoConfirmationError(
            "Selected observation id(s) are not part of this draft: "
            + ", ".join(unknown)
        )

    corrections: dict[str, VideoCorrection] = {}
    for correction in request.corrections:
        oid = correction.observation_id.strip()
        if oid in corrections:
            raise VideoConfirmationError(
                f"Duplicate correction for observation id {oid!r}."
            )
        if oid not in by_id:
            raise VideoConfirmationError(
                f"Correction refers to unknown observation id {oid!r}."
            )
        if oid not in selected:
            raise VideoConfirmationError(
                f"Correction refers to unselected observation id {oid!r}."
            )
        corrections[oid] = correction

    confirmed: list[VideoObservation] = []
    for oid in selected:
        original = by_id[oid]
        correction = corrections.get(oid)
        if correction is not None:
            raw_value = correction.raw_value.strip()
            raw_unit = correction.raw_unit.strip()
            if not raw_value:
                raise VideoConfirmationError(
                    f"Correction for observation {original.label!r} is empty."
                )
            (
                normalized_value,
                normalized_unit,
                notes,
            ) = _normalize_feature_raw(
                original.feature,
                raw_value,
                raw_unit,
                exercise,
                view,
            )
            blocking = [
                note
                for note in notes
                if note != "value_out_of_reference_range"
            ]
            if blocking or normalized_value is None:
                raise VideoConfirmationError(
                    f"Correction for observation {original.label!r} is not "
                    "valid: " + (", ".join(notes) or "unparseable value")
                )
            if "value_out_of_reference_range" in notes:
                raise VideoConfirmationError(
                    f"Correction for observation {original.label!r} is "
                    "outside the exercise reference range; check the value "
                    "and unit."
                )
            updated_notes = list(original.notes)
            updated_notes.append(
                "original_extracted:" + original.raw_value.replace(",", " ")
            )
            updated_notes.append("user_corrected")
            observation = original.model_copy(
                update={
                    "raw_value": raw_value,
                    "raw_unit": raw_unit,
                    "normalized_value": normalized_value,
                    "normalized_unit": normalized_unit,
                    "confidence": 1.0,
                    "status": "extracted",
                    "notes": updated_notes,
                    "user_confirmed": True,
                    "user_corrected": True,
                }
            )
        else:
            observation = original.model_copy(
                update={
                    "user_confirmed": True,
                    "user_corrected": False,
                }
            )
        confirmed.append(observation)

    limitations = [
        "Confirmation is stateless: nothing has been saved, persisted, or "
        "sent to FormaBackend. The app must send execution_payload to the "
        "backend workout-log endpoint after the user confirms saving, or "
        "discard the analysis.",
        "The original video bytes are not included in this payload; only "
        "the SHA-256 digest is preserved for provenance. Video retention "
        "and deletion remain explicit product/backend policy; the user "
        "consented to processing only for this analysis.",
        "Movement observations are approximate, confidence-tagged "
        "estimates from a single camera view; they are not a biomechanics "
        "assessment. No muscle activation, joint force, or injury-risk "
        "claims are made.",
    ]
    reference = reference_range(exercise, view)
    limitations.append(
        f"Range-of-motion values compare to the {exercise} "
        f"({view} view) exercise-specific reference "
        f"({reference['feature']}, {reference['range'][0]:.0f}–"
        f"{reference['range'][1]:.0f} {reference['unit']}); there is no "
        "universal ROM standard and this is not a measurement of the user's "
        "actual joints."
    )
    uncertain = [o for o in confirmed if o.status == "uncertain"]
    if uncertain:
        limitations.append(
            "Confirmed observation(s) still marked uncertain from "
            "analysis: "
            + ", ".join(o.label for o in uncertain)
            + ". Review them before relying on the saved analysis."
        )

    def _format_observation(o: VideoObservation) -> str:
        if o.normalized_value is not None:
            value = f"{o.normalized_value} {o.normalized_unit or ''}".strip()
        else:
            value = f"{o.raw_value} {o.raw_unit}".strip()
        suffix = (
            f" ({'uncertain' if o.status == 'uncertain' else 'extracted'}"
            + (", user-corrected" if o.user_corrected else "")
            + f", confidence {o.confidence:.2f})"
        )
        return f"{o.label}: {value}{suffix}."

    observations = [_format_observation(o) for o in confirmed]
    return {
        "summary": (
            f"Confirmed {len(confirmed)} observation(s) for possible saving "
            "to the workout log; nothing has been saved yet."
        ),
        "observations": observations,
        "recommendations": [
            "Send execution_payload to FormaBackend's workout-log endpoint "
            "only after the user confirms the save action; otherwise "
            "discard the analysis.",
        ],
        "limitations": limitations,
        "source_record_ids": [draft.video_sha256] if draft.video_sha256 else [],
        "selected_observation_ids": selected,
        "confirmed_observations": confirmed,
        "execution_payload": {
            "action": "save_video_analysis",
            "video_sha256": draft.video_sha256,
            "exercise": exercise,
            "camera_view": view,
            "observations": confirmed,
            "user_confirmed": True,
            "video_data_included": False,
        },
    }
