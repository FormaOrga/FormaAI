"""DEV/DEMO ONLY simulated FormaBackend for endpoints that are not ready yet.

The real FormaBackend owns authorization, persistence, retention, and
deletion. Until those endpoints ship, this module provides a deliberately
small process-local in-memory stand-in so the app can exercise complete
flows (InBody save -> list -> compare -> delete, training-plan apply)
without waiting on the .NET side.

Rules:
- Disabled unless ``FORMA_DEV_MOCK_BACKEND=true``; the API returns 404
  otherwise.
- Every response carries ``simulated: true`` so callers cannot mistake it
  for real persistence.
- State is keyed by the authenticated user id (or the dev fallback when
  JWT enforcement is off).
- No image bytes are ever stored; only the SHA-256 digest and the
  user-confirmed fields.
- Process-local and resets completely on restart. Never enable in a
  deployed environment.
- Validation repeats confirmation/integrity checks because earlier AI-side
  checks are not an authorization boundary.
"""

from __future__ import annotations

import copy
import hashlib
import json
import threading
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any

from app.plans import compute_change_id
from app.schemas import (
    InBodyExecutionPayload,
    PlanExecutionPayload,
    VideoExecutionPayload,
)
from app.settings import get_forma_settings


class SimulatedBackendError(ValueError):
    """Invalid simulated-backend request (mapped to an HTTP error)."""

    def __init__(self, message: str, *, status_code: int = 422):
        super().__init__(message)
        self.status_code = status_code


@dataclass
class _UserState:
    reports: list[dict[str, Any]] = field(default_factory=list)
    # idempotency/dedupe key -> {"report_id": ..., "fingerprint": ...}
    report_keys: dict[str, dict[str, str]] = field(default_factory=dict)
    applied_changes: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Idempotency-Key -> {"response": ..., "fingerprint": ...}
    plan_applications: dict[str, dict[str, Any]] = field(default_factory=dict)
    plan_version: int = 0
    # Confirmed video analyses (no video bytes; digest only).
    video_analyses: list[dict[str, Any]] = field(default_factory=list)
    # idempotency/dedupe key -> {"analysis_id": ..., "fingerprint": ...}
    video_keys: dict[str, dict[str, str]] = field(default_factory=dict)


_LOCK = threading.RLock()
_USERS: dict[str, _UserState] = {}


def is_simulated_backend_enabled() -> bool:
    return bool(get_forma_settings().dev_mock_backend)


def reset_simulated_backend() -> None:
    """Clear all in-memory simulated state (tests, local resets)."""
    with _LOCK:
        _USERS.clear()


def _state_for(user_id: str) -> _UserState:
    key = str(user_id or "dev-user")
    state = _USERS.get(key)
    if state is None:
        state = _UserState()
        _USERS[key] = state
    return state


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _fingerprint(payload: Any) -> str:
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _clean_idempotency_key(raw: str | None) -> str | None:
    if raw is None:
        return None
    key = raw.strip()
    if not key:
        return None
    if len(key) > 128:
        raise SimulatedBackendError(
            "Idempotency-Key must be at most 128 characters."
        )
    return key


def _normalize_report_date(raw: str | None) -> str | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        parsed = date.fromisoformat(text[:10])
    except ValueError as exc:
        raise SimulatedBackendError(
            "report_date must be an ISO date (YYYY-MM-DD)."
        ) from exc
    return parsed.isoformat()


# --------------------------------------------------------------------------
# InBody reports: POST / GET / DELETE mimic
# --------------------------------------------------------------------------


def save_inbody_report(
    user_id: str,
    payload: InBodyExecutionPayload,
    *,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Mimic ``POST /api/inbody/reports`` with in-memory storage."""
    if payload.action != "save_inbody_report":
        raise SimulatedBackendError("Unexpected action for saving an InBody report.")
    if payload.user_confirmed is not True:
        raise SimulatedBackendError(
            "The report must be explicitly confirmed by the user before saving."
        )
    if payload.image_data_included is not False:
        raise SimulatedBackendError(
            "The simulated backend never accepts or stores report image bytes."
        )
    image_sha = (payload.image_sha256 or "").strip()
    if not image_sha:
        raise SimulatedBackendError(
            "image_sha256 is required for report provenance."
        )
    if not payload.fields:
        raise SimulatedBackendError(
            "At least one user-confirmed field is required to save a report."
        )

    report_date = _normalize_report_date(payload.report_date)
    seen_ids: set[str] = set()
    fields: list[dict[str, Any]] = []
    for idx, item in enumerate(payload.fields):
        if item.user_confirmed is not True:
            raise SimulatedBackendError(
                f"Field {idx + 1} ({item.field}) is not user-confirmed."
            )
        if item.normalized_value is None:
            raise SimulatedBackendError(
                f"Field {idx + 1} ({item.field}) has no normalized value."
            )
        if item.field_id:
            if item.field_id in seen_ids:
                raise SimulatedBackendError(
                    "Report contains duplicate field_id values."
                )
            seen_ids.add(item.field_id)
        fields.append(item.model_dump(mode="json"))

    key = _clean_idempotency_key(idempotency_key)
    fingerprint = _fingerprint(
        {
            "image_sha256": image_sha,
            "report_date": report_date,
            "device_model": payload.device_model,
            "fields": fields,
        }
    )
    dedupe_key = (
        f"idem:{key}"
        if key
        else f"digest:{image_sha}:{report_date or ''}:{fingerprint[:16]}"
    )
    with _LOCK:
        state = _state_for(user_id)
        if key:
            existing_key = state.report_keys.get(dedupe_key)
            if existing_key is not None:
                if existing_key["fingerprint"] != fingerprint:
                    raise SimulatedBackendError(
                        "Idempotency-Key was already used with a different "
                        "InBody report payload.",
                        status_code=409,
                    )
                existing = next(
                    (
                        report
                        for report in state.reports
                        if report["id"] == existing_key["report_id"]
                    ),
                    None,
                )
                if existing is not None:
                    return {
                        "simulated": True,
                        "saved": True,
                        "created": False,
                        "report": copy.deepcopy(existing),
                    }
        else:
            # Dedupe by (user, image digest, report date), mirroring the
            # backend contract; conflicting fields require explicit deletion.
            conflict = next(
                (
                    report
                    for report in state.reports
                    if report["image_sha256"] == image_sha
                    and report["report_date"] == report_date
                ),
                None,
            )
            if conflict is not None:
                stored_fp = _fingerprint(
                    {
                        "image_sha256": conflict["image_sha256"],
                        "report_date": conflict["report_date"],
                        "device_model": conflict["device_model"],
                        "fields": conflict["fields"],
                    }
                )
                if stored_fp != fingerprint:
                    raise SimulatedBackendError(
                        "A report for this image and date is already saved "
                        "with different fields; delete the saved report "
                        "before saving corrections.",
                        status_code=409,
                    )
                return {
                    "simulated": True,
                    "saved": True,
                    "created": False,
                    "report": copy.deepcopy(conflict),
                }

        report = {
            "id": f"sim_inb_{uuid.uuid4().hex[:12]}",
            "report_date": report_date,
            "device_model": payload.device_model,
            "image_sha256": image_sha,
            "fields": fields,
            "created_at": _now_iso(),
            "simulated": True,
        }
        state.reports.append(report)
        state.report_keys[dedupe_key] = {
            "report_id": report["id"],
            "fingerprint": fingerprint,
        }
        return {
            "simulated": True,
            "saved": True,
            "created": True,
            "report": copy.deepcopy(report),
        }


def list_inbody_reports(user_id: str) -> dict[str, Any]:
    """Mimic ``GET /api/inbody/reports`` scoped to the user."""
    with _LOCK:
        state = _state_for(user_id)
        reports = sorted(
            (copy.deepcopy(report) for report in state.reports),
            key=lambda r: (r.get("report_date") or "", r.get("created_at") or ""),
        )
        return {"simulated": True, "reports": reports}


def delete_inbody_report(
    user_id: str, report_id: str
) -> dict[str, Any]:
    """Mimic ``DELETE /api/inbody/reports/{id}`` with explicit removal."""
    target = str(report_id or "").strip()
    with _LOCK:
        state = _state_for(user_id)
        before = len(state.reports)
        state.reports = [
            report for report in state.reports if report["id"] != target
        ]
        deleted = len(state.reports) != before
        if deleted:
            state.report_keys = {
                key: value
                for key, value in state.report_keys.items()
                if value["report_id"] != target
            }
        return {
            "simulated": True,
            "deleted": deleted,
            "report_id": target,
        }


# --------------------------------------------------------------------------
# Training-plan apply mimic
# --------------------------------------------------------------------------


def apply_training_plan(
    user_id: str,
    payload: PlanExecutionPayload,
    *,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Mimic ``POST /api/training-plan/apply`` with in-memory state.

    Re-validates the content-addressed change ids because the AI-side
    confirmation check is not an authorization boundary.
    """
    if payload.action != "apply_training_plan_adjustment":
        raise SimulatedBackendError("Unexpected action for applying a plan.")
    if payload.user_confirmed is not True:
        raise SimulatedBackendError(
            "The plan adjustment must be explicitly confirmed by the user."
        )
    selected = [str(item).strip() for item in payload.selected_change_ids]
    if not selected:
        raise SimulatedBackendError(
            "At least one confirmed change_id is required."
        )
    if any(not item for item in selected):
        raise SimulatedBackendError("selected_change_ids contains an empty id.")
    if len(selected) != len(set(selected)):
        raise SimulatedBackendError(
            "selected_change_ids contains duplicate change ids."
        )
    if not payload.changes:
        raise SimulatedBackendError(
            "At least one confirmed change must be included."
        )

    by_id: dict[str, Any] = {}
    for idx, change in enumerate(payload.changes):
        change_id = str(change.change_id or "").strip()
        if not change_id:
            raise SimulatedBackendError(
                f"Change {idx + 1} has no stable change_id."
            )
        if change_id in by_id:
            raise SimulatedBackendError(
                "changes contains duplicate change_id values."
            )
        if change_id != compute_change_id(change):
            raise SimulatedBackendError(
                f"Change {change_id!r} failed the content integrity check."
            )
        if change_id not in selected:
            raise SimulatedBackendError(
                f"Change {change_id!r} was included but not selected."
            )
        by_id[change_id] = change
    if set(by_id) != set(selected):
        raise SimulatedBackendError(
            "changes must match selected_change_ids exactly."
        )

    key = _clean_idempotency_key(idempotency_key)
    fingerprint = _fingerprint(payload.model_dump(mode="json"))
    with _LOCK:
        state = _state_for(user_id)
        if key and key in state.plan_applications:
            existing = state.plan_applications[key]
            if existing["fingerprint"] != fingerprint:
                raise SimulatedBackendError(
                    "Idempotency-Key was already used with a different "
                    "plan-apply payload.",
                    status_code=409,
                )
            replay = copy.deepcopy(existing["response"])
            replay["deduplicated"] = True
            return replay

        already = sorted(
            change_id
            for change_id in selected
            if change_id in state.applied_changes
        )
        if already:
            raise SimulatedBackendError(
                "One or more selected change(s) were already applied: "
                + ", ".join(already),
                status_code=409,
            )

        state.plan_version += 1
        applied_at = _now_iso()
        response = {
            "simulated": True,
            "applied": True,
            "applied_change_ids": list(selected),
            "plan_version": state.plan_version,
            "applied_at": applied_at,
            "deduplicated": False,
        }
        for change_id in selected:
            state.applied_changes[change_id] = {
                "plan_version": state.plan_version,
                "applied_at": applied_at,
            }
        if key:
            state.plan_applications[key] = {
                "fingerprint": fingerprint,
                "response": copy.deepcopy(response),
            }
        return response


# --------------------------------------------------------------------------
# Video movement analyses: save / list / delete mimic
# --------------------------------------------------------------------------


def save_video_analysis(
    user_id: str,
    payload: VideoExecutionPayload,
    *,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Mimic ``POST /api/video/analyses`` with in-memory storage.

    Validates the same invariants the real backend must enforce:
    explicit confirmation, no video bytes in the request, and a SHA-256
    digest for provenance. Dedupes by (video digest, exercise, view) like
    the InBody report dedupe does.
    """
    if payload.action != "save_video_analysis":
        raise SimulatedBackendError(
            "Unexpected action for saving a video analysis."
        )
    if payload.user_confirmed is not True:
        raise SimulatedBackendError(
            "The analysis must be explicitly confirmed by the user before "
            "saving."
        )
    if payload.video_data_included is not False:
        raise SimulatedBackendError(
            "The simulated backend never accepts or stores video bytes."
        )
    video_sha = str(payload.video_sha256 or "").strip().lower()
    if not video_sha:
        raise SimulatedBackendError(
            "video_sha256 is required for analysis provenance."
        )
    if not payload.observations:
        raise SimulatedBackendError(
            "At least one confirmed observation is required to save an "
            "analysis."
        )
    seen_ids: set[str] = set()
    for idx, observation in enumerate(payload.observations):
        if observation.user_confirmed is not True:
            raise SimulatedBackendError(
                f"Observation {idx + 1} ({observation.label}) is not "
                "user-confirmed."
            )
        if not observation.observation_id:
            raise SimulatedBackendError(
                f"Observation {idx + 1} ({observation.label}) has no "
                "content-addressed id."
            )
        if observation.observation_id in seen_ids:
            raise SimulatedBackendError(
                "Analysis contains duplicate observation id values."
            )
        seen_ids.add(observation.observation_id)

    key = _clean_idempotency_key(idempotency_key)
    fingerprint = _fingerprint(
        {
            "video_sha256": video_sha,
            "exercise": payload.exercise,
            "camera_view": payload.camera_view,
            "observations": [
                item.model_dump(mode="json")
                for item in payload.observations
            ],
        }
    )
    dedupe_key = (
        f"idem:{key}"
        if key
        else f"digest:{video_sha}:{payload.exercise}:{payload.camera_view}:{fingerprint[:16]}"
    )
    with _LOCK:
        state = _state_for(user_id)
        if key:
            existing_key = state.video_keys.get(dedupe_key)
            if existing_key is not None:
                if existing_key["fingerprint"] != fingerprint:
                    raise SimulatedBackendError(
                        "Idempotency-Key was already used with a different "
                        "video analysis payload.",
                        status_code=409,
                    )
                existing = next(
                    (
                        analysis
                        for analysis in state.video_analyses
                        if analysis["id"] == existing_key["analysis_id"]
                    ),
                    None,
                )
                if existing is not None:
                    return {
                        "simulated": True,
                        "saved": True,
                        "created": False,
                        "analysis": copy.deepcopy(existing),
                    }
        else:
            conflict = next(
                (
                    analysis
                    for analysis in state.video_analyses
                    if analysis["video_sha256"] == video_sha
                    and analysis["exercise"] == payload.exercise
                    and analysis["camera_view"] == payload.camera_view
                ),
                None,
            )
            if conflict is not None:
                stored_fp = _fingerprint(
                    {
                        "video_sha256": conflict["video_sha256"],
                        "exercise": conflict["exercise"],
                        "camera_view": conflict["camera_view"],
                        "observations": conflict["observations"],
                    }
                )
                if stored_fp != fingerprint:
                    raise SimulatedBackendError(
                        "An analysis for this video, exercise and view is "
                        "already saved with different observations; delete "
                        "the saved analysis before saving corrections.",
                        status_code=409,
                    )
                return {
                    "simulated": True,
                    "saved": True,
                    "created": False,
                    "analysis": copy.deepcopy(conflict),
                }

        analysis = {
            "id": f"sim_vid_{uuid.uuid4().hex[:12]}",
            "exercise": payload.exercise,
            "camera_view": payload.camera_view,
            "video_sha256": video_sha,
            "observations": [
                item.model_dump(mode="json")
                for item in payload.observations
            ],
            "created_at": _now_iso(),
            "simulated": True,
        }
        state.video_analyses.append(analysis)
        state.video_keys[dedupe_key] = {
            "analysis_id": analysis["id"],
            "fingerprint": fingerprint,
        }
        return {
            "simulated": True,
            "saved": True,
            "created": True,
            "analysis": copy.deepcopy(analysis),
        }


def list_video_analyses(user_id: str) -> dict[str, Any]:
    """Mimic ``GET /api/video/analyses`` scoped to the user."""
    with _LOCK:
        state = _state_for(user_id)
        analyses = sorted(
            (copy.deepcopy(analysis) for analysis in state.video_analyses),
            key=lambda a: a.get("created_at", ""),
        )
        return {"simulated": True, "analyses": analyses}


def delete_video_analysis(
    user_id: str, analysis_id: str
) -> dict[str, Any]:
    """Mimic ``DELETE /api/video/analyses/{id}`` with explicit removal."""
    target = str(analysis_id or "").strip()
    with _LOCK:
        state = _state_for(user_id)
        before = len(state.video_analyses)
        state.video_analyses = [
            analysis
            for analysis in state.video_analyses
            if analysis["id"] != target
        ]
        deleted = len(state.video_analyses) != before
        if deleted:
            state.video_keys = {
                key: value
                for key, value in state.video_keys.items()
                if value["analysis_id"] != target
            }
        return {
            "simulated": True,
            "deleted": deleted,
            "analysis_id": target,
        }
