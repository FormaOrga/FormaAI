"""Dev-only simulated backend mimic tests (offline, opt-in flag)."""

from __future__ import annotations

import asyncio

import pytest

from app import settings as settings_module
from app.context import FormaClient
from app.dev_backend import (
    delete_inbody_report,
    delete_video_analysis,
    list_inbody_reports,
    list_video_analyses,
    save_inbody_report,
    save_video_analysis,
)
from app.plans import compute_change_id
from app.schemas import (
    InBodyExecutionPayload,
    ProposedChange,
    VideoExecutionPayload,
)
from app.video import normalize_observations


def _enable_mock_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FORMA_DEV_MOCK_BACKEND", "true")
    settings_module.get_forma_settings.cache_clear()


def _confirmed_field(**overrides):
    field = {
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
        "user_confirmed": True,
        "user_corrected": False,
    }
    field.update(overrides)
    return field


def _inbody_payload(**overrides):
    body = {
        "action": "save_inbody_report",
        "image_sha256": "a" * 64,
        "report_date": "2026-12-20",
        "device_model": "InBody 270",
        "fields": [_confirmed_field()],
        "user_confirmed": True,
        "image_data_included": False,
    }
    body.update(overrides)
    return body


def _plan_change(area: str = "consistency") -> dict:
    change = ProposedChange(
        area=area,
        current="2 sessions logged in the window",
        proposed="Keep a consistent weekly routine that fits your schedule.",
        rationale="A steady routine supports progress over time.",
        grounded_on=["workout_count"],
    )
    change.change_id = compute_change_id(change)
    return change.model_dump()


def _plan_payload(**overrides):
    change = _plan_change()
    body = {
        "action": "apply_training_plan_adjustment",
        "proposal_type": "training_plan_adjustment",
        "selected_change_ids": [change["change_id"]],
        "changes": [change],
        "source_record_ids": ["eval-w1"],
        "facts": {"workout_count": 1},
        "user_confirmed": True,
    }
    body.update(overrides)
    return body


def _video_observation(feature: str, label: str, raw: str, unit: str = ""):
    """A normalized (content-addressed), user-confirmed observation."""
    observed, _ = normalize_observations(
        [{"feature": feature, "label": label, "raw_value": raw,
          "raw_unit": unit, "confidence": 0.9}],
        exercise="squat",
        view="side",
    )
    assert len(observed) == 1
    return observed[0].model_copy(update={"user_confirmed": True})


def _video_payload(**overrides):
    body = {
        "action": "save_video_analysis",
        "video_sha256": "c" * 64,
        "exercise": "squat",
        "camera_view": "side",
        "observations": [
            _video_observation("reps", "squat_reps", "8", "reps")
            .model_dump(mode="json")
        ],
        "user_confirmed": True,
        "video_data_included": False,
    }
    body.update(overrides)
    return body


# --------------------------------------------------------------------------
# Disabled by default
# --------------------------------------------------------------------------


def test_simulated_backend_endpoints_are_disabled_by_default(client):
    r = client.post(
        "/api/ai/dev/backend/inbody/reports", json=_inbody_payload()
    )
    assert r.status_code == 404
    assert "FORMA_DEV_MOCK_BACKEND" in r.json()["detail"]

    r2 = client.get("/api/ai/dev/backend/inbody/reports")
    assert r2.status_code == 404
    r3 = client.post(
        "/api/ai/dev/backend/training-plan/apply", json=_plan_payload()
    )
    assert r3.status_code == 404
    assert client.get("/health").json()["simulated_backend"] is False
    r4 = client.post(
        "/api/ai/dev/backend/video/analyses", json=_video_payload()
    )
    assert r4.status_code == 404
    assert "FORMA_DEV_MOCK_BACKEND" in r4.json()["detail"]
    assert client.get("/api/ai/dev/backend/video/analyses").status_code == 404


# --------------------------------------------------------------------------
# InBody mimic endpoints
# --------------------------------------------------------------------------


def test_simulated_inbody_save_list_delete_flow(client, monkeypatch):
    _enable_mock_backend(monkeypatch)
    assert client.get("/health").json()["simulated_backend"] is True

    saved = client.post(
        "/api/ai/dev/backend/inbody/reports", json=_inbody_payload()
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["simulated"] is True
    assert body["saved"] is True
    assert body["created"] is True
    report_id = body["report"]["id"]
    assert report_id.startswith("sim_inb_")
    assert body["report"]["simulated"] is True
    assert body["report"]["report_date"] == "2026-12-20"
    assert body["report"]["fields"][0]["raw_value"] == "176.37"
    assert body["report"]["fields"][0]["normalized_value"] == 80.0
    assert "a" * 64 in saved.text
    assert "data_base64" not in saved.text

    listed = client.get("/api/ai/dev/backend/inbody/reports")
    assert listed.status_code == 200
    list_body = listed.json()
    assert list_body["simulated"] is True
    assert [r["id"] for r in list_body["reports"]] == [report_id]

    # Identical retry without a key is deduplicated (created false).
    again = client.post(
        "/api/ai/dev/backend/inbody/reports", json=_inbody_payload()
    )
    assert again.status_code == 200
    assert again.json()["created"] is False
    assert again.json()["report"]["id"] == report_id

    # Conflicting fields for the same image/date require deleting first.
    changed = _inbody_payload(fields=[_confirmed_field(normalized_value=81.0)])
    conflict = client.post(
        "/api/ai/dev/backend/inbody/reports", json=changed
    )
    assert conflict.status_code == 409
    assert "different fields" in conflict.json()["detail"]

    deleted = client.delete(f"/api/ai/dev/backend/inbody/reports/{report_id}")
    assert deleted.status_code == 200
    assert deleted.json()["simulated"] is True
    assert deleted.json()["deleted"] is True
    assert client.get("/api/ai/dev/backend/inbody/reports").json()["reports"] == []

    deleted_again = client.delete(
        f"/api/ai/dev/backend/inbody/reports/{report_id}"
    )
    assert deleted_again.status_code == 200
    assert deleted_again.json()["deleted"] is False


def test_simulated_inbody_rejects_unconfirmed_or_invalid_payloads(client, monkeypatch):
    _enable_mock_backend(monkeypatch)

    unconfirmed_field = _inbody_payload(
        fields=[_confirmed_field(user_confirmed=False)]
    )
    r = client.post(
        "/api/ai/dev/backend/inbody/reports", json=unconfirmed_field
    )
    assert r.status_code == 422
    assert "not user-confirmed" in r.json()["detail"]

    r2 = client.post(
        "/api/ai/dev/backend/inbody/reports",
        json=_inbody_payload(report_date="not-a-date"),
    )
    assert r2.status_code == 422
    assert "ISO date" in r2.json()["detail"]

    r3 = client.post(
        "/api/ai/dev/backend/inbody/reports", json=_inbody_payload(fields=[])
    )
    assert r3.status_code == 422

    r4 = client.post(
        "/api/ai/dev/backend/inbody/reports",
        json=_inbody_payload(image_data_included=True),
    )
    assert r4.status_code == 422


def test_simulated_inbody_idempotency_and_user_scoping(client, monkeypatch):
    _enable_mock_backend(monkeypatch)
    headers = {"Idempotency-Key": "idem-inbody-1"}
    first = client.post(
        "/api/ai/dev/backend/inbody/reports",
        json=_inbody_payload(),
        headers=headers,
    )
    assert first.status_code == 200
    assert first.json()["created"] is True
    replay = client.post(
        "/api/ai/dev/backend/inbody/reports",
        json=_inbody_payload(),
        headers=headers,
    )
    assert replay.status_code == 200
    assert replay.json()["created"] is False
    assert replay.json()["report"]["id"] == first.json()["report"]["id"]

    different = _inbody_payload(
        image_sha256="b" * 64,
        fields=[_confirmed_field(normalized_value=79.0)],
    )
    reused = client.post(
        "/api/ai/dev/backend/inbody/reports",
        json=different,
        headers=headers,
    )
    assert reused.status_code == 409
    assert "Idempotency-Key" in reused.json()["detail"]

    payload = InBodyExecutionPayload.model_validate(_inbody_payload())
    save_inbody_report("user-a", payload)
    assert len(list_inbody_reports("user-a")["reports"]) == 1
    assert list_inbody_reports("user-b")["reports"] == []
    report_id = list_inbody_reports("user-a")["reports"][0]["id"]
    # Another user cannot delete user-a's report.
    assert delete_inbody_report("user-b", report_id)["deleted"] is False
    assert len(list_inbody_reports("user-a")["reports"]) == 1


# --------------------------------------------------------------------------
# Video-analysis mimic endpoints
# --------------------------------------------------------------------------


def test_simulated_video_save_list_delete_flow(client, monkeypatch):
    _enable_mock_backend(monkeypatch)

    saved = client.post(
        "/api/ai/dev/backend/video/analyses", json=_video_payload()
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["simulated"] is True
    assert body["saved"] is True
    assert body["created"] is True
    analysis_id = body["analysis"]["id"]
    assert analysis_id.startswith("sim_vid_")
    assert body["analysis"]["simulated"] is True
    assert body["analysis"]["exercise"] == "squat"
    assert body["analysis"]["camera_view"] == "side"
    assert body["analysis"]["video_sha256"] == "c" * 64
    assert body["analysis"]["observations"][0]["user_confirmed"] is True
    assert "data_base64" not in saved.text

    listed = client.get("/api/ai/dev/backend/video/analyses")
    assert listed.status_code == 200
    list_body = listed.json()
    assert list_body["simulated"] is True
    assert [a["id"] for a in list_body["analyses"]] == [analysis_id]

    again = client.post(
        "/api/ai/dev/backend/video/analyses", json=_video_payload()
    )
    assert again.status_code == 200
    assert again.json()["created"] is False
    assert again.json()["analysis"]["id"] == analysis_id

    changed = _video_payload(
        observations=[
            _video_observation("reps", "squat_reps", "9", "reps")
            .model_dump(mode="json")
        ]
    )
    conflict = client.post(
        "/api/ai/dev/backend/video/analyses", json=changed
    )
    assert conflict.status_code == 409
    assert "different observations" in conflict.json()["detail"]

    deleted = client.delete(
        f"/api/ai/dev/backend/video/analyses/{analysis_id}"
    )
    assert deleted.status_code == 200
    assert deleted.json()["simulated"] is True
    assert deleted.json()["deleted"] is True
    assert client.get("/api/ai/dev/backend/video/analyses").json()["analyses"] == []

    deleted_again = client.delete(
        f"/api/ai/dev/backend/video/analyses/{analysis_id}"
    )
    assert deleted_again.status_code == 200
    assert deleted_again.json()["deleted"] is False


def test_simulated_video_rejects_invalid_payloads(client, monkeypatch):
    _enable_mock_backend(monkeypatch)

    wrong_action = _video_payload(action="save_inbody_report")
    r = client.post("/api/ai/dev/backend/video/analyses", json=wrong_action)
    assert r.status_code == 422
    assert "save_video_analysis" in str(r.json()["detail"])

    r = client.post(
        "/api/ai/dev/backend/video/analyses",
        json=_video_payload(user_confirmed=False),
    )
    assert r.status_code == 422
    assert "explicitly confirmed" in r.json()["detail"]

    r = client.post(
        "/api/ai/dev/backend/video/analyses",
        json=_video_payload(video_data_included=True),
    )
    assert r.status_code == 422
    assert "never accepts" in r.json()["detail"]

    r = client.post(
        "/api/ai/dev/backend/video/analyses",
        json=_video_payload(video_sha256=""),
    )
    assert r.status_code == 422
    assert "video_sha256" in r.json()["detail"]

    r = client.post(
        "/api/ai/dev/backend/video/analyses",
        json=_video_payload(observations=[]),
    )
    assert r.status_code == 422
    assert "At least one" in r.json()["detail"]


def test_simulated_video_observation_validation_and_idempotency(client, monkeypatch):
    _enable_mock_backend(monkeypatch)

    unconfirmed = _video_payload()
    unconfirmed["observations"][0]["user_confirmed"] = False
    r = client.post("/api/ai/dev/backend/video/analyses", json=unconfirmed)
    assert r.status_code == 422
    assert "not user-confirmed" in r.json()["detail"]

    missing_id = _video_payload()
    missing_id["observations"][0]["observation_id"] = ""
    r = client.post("/api/ai/dev/backend/video/analyses", json=missing_id)
    assert r.status_code == 422
    assert "no" in r.json()["detail"].lower()
    assert "id" in r.json()["detail"].lower()

    duplicate = _video_payload()
    duplicate["observations"] = [
        duplicate["observations"][0],
        dict(duplicate["observations"][0]),
    ]
    r = client.post("/api/ai/dev/backend/video/analyses", json=duplicate)
    assert r.status_code == 422
    assert "duplicate observation id" in r.json()["detail"]

    headers = {"Idempotency-Key": "idem-video-1"}
    first = client.post(
        "/api/ai/dev/backend/video/analyses",
        json=_video_payload(),
        headers=headers,
    )
    assert first.status_code == 200
    assert first.json()["created"] is True

    replay = client.post(
        "/api/ai/dev/backend/video/analyses",
        json=_video_payload(),
        headers=headers,
    )
    assert replay.status_code == 200
    assert replay.json()["created"] is False
    assert replay.json()["analysis"]["id"] == first.json()["analysis"]["id"]

    different = _video_payload(video_sha256="d" * 64)
    reused = client.post(
        "/api/ai/dev/backend/video/analyses",
        json=different,
        headers=headers,
    )
    assert reused.status_code == 409
    assert "Idempotency-Key" in reused.json()["detail"]


def test_simulated_video_user_scoping(client, monkeypatch):
    _enable_mock_backend(monkeypatch)

    payload = _video_payload()
    save_video_analysis("user-a", VideoExecutionPayload.model_validate(payload))
    assert len(list_video_analyses("user-a")["analyses"]) == 1
    assert list_video_analyses("user-b")["analyses"] == []

    analysis_id = list_video_analyses("user-a")["analyses"][0]["id"]
    assert delete_video_analysis("user-b", analysis_id)["deleted"] is False
    assert len(list_video_analyses("user-a")["analyses"]) == 1


# --------------------------------------------------------------------------
# Training-plan apply mimic
# --------------------------------------------------------------------------


def test_simulated_plan_apply_flow_idempotency_and_integrity(client, monkeypatch):
    _enable_mock_backend(monkeypatch)
    headers = {"Idempotency-Key": "idem-plan-1"}
    first = client.post(
        "/api/ai/dev/backend/training-plan/apply",
        json=_plan_payload(),
        headers=headers,
    )
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["simulated"] is True
    assert body["applied"] is True
    assert body["plan_version"] == 1
    assert len(body["applied_change_ids"]) == 1
    assert body["deduplicated"] is False

    replay = client.post(
        "/api/ai/dev/backend/training-plan/apply",
        json=_plan_payload(),
        headers=headers,
    )
    assert replay.status_code == 200
    assert replay.json()["deduplicated"] is True
    assert replay.json()["plan_version"] == 1

    duplicate_without_key = client.post(
        "/api/ai/dev/backend/training-plan/apply", json=_plan_payload()
    )
    assert duplicate_without_key.status_code == 409
    assert "already applied" in duplicate_without_key.json()["detail"]

    second_change = _plan_change("progression")
    second = client.post(
        "/api/ai/dev/backend/training-plan/apply",
        json=_plan_payload(
            selected_change_ids=[second_change["change_id"]],
            changes=[second_change],
        ),
    )
    assert second.status_code == 200
    assert second.json()["plan_version"] == 2


def test_simulated_plan_apply_rejects_tampered_and_unconfirmed(client, monkeypatch):
    _enable_mock_backend(monkeypatch)
    tampered = _plan_payload()
    tampered["changes"][0]["proposed"] += " Do 100 kg squats instead."
    r = client.post(
        "/api/ai/dev/backend/training-plan/apply", json=tampered
    )
    assert r.status_code == 422
    assert "integrity" in r.json()["detail"]

    unconfirmed = _plan_payload(user_confirmed=False)
    r2 = client.post(
        "/api/ai/dev/backend/training-plan/apply", json=unconfirmed
    )
    assert r2.status_code == 422
    assert "confirmed" in r2.json()["detail"].lower()

    mismatch = _plan_payload(selected_change_ids=["chg_0000000000000000"])
    r3 = client.post(
        "/api/ai/dev/backend/training-plan/apply", json=mismatch
    )
    assert r3.status_code == 422


# --------------------------------------------------------------------------
# Context umbrella flag
# --------------------------------------------------------------------------


def test_mock_backend_flag_enables_flagged_preview_context(monkeypatch):
    _enable_mock_backend(monkeypatch)

    async def fake_get(self, client, path, token):
        return None

    monkeypatch.setattr(FormaClient, "_get", fake_get)
    ctx = asyncio.run(
        FormaClient().gather(
            token="Bearer test",
            recent_workouts=True,
            progress=True,
            exercises=False,
            user_profile=True,
        )
    )
    assert ctx.workouts_is_preview is True
    assert ctx.progress_is_preview is True
    assert ctx.workouts
    assert ctx.progress
    assert ctx.user is not None
    assert ctx.user.goal == 3
    joined = " ".join(ctx.limitations)
    assert "PREVIEW sample data" in joined
    assert "simulated dev backend" in joined


def test_default_context_does_not_fake_user_or_progress(client):
    async def fake_get(self, client, path, token):
        return None

    import app.context as context_module

    original = context_module.FormaClient._get
    context_module.FormaClient._get = fake_get
    try:
        ctx = asyncio.run(
            context_module.FormaClient().gather(
                token="Bearer test",
                recent_workouts=True,
                progress=True,
                exercises=False,
                user_profile=True,
            )
        )
    finally:
        context_module.FormaClient._get = original
    assert ctx.workouts == []
    assert ctx.progress == []
    assert ctx.user is None
    assert not any("PREVIEW" in note for note in ctx.limitations)
