"""Exercise video movement analysis tests (offline, no keys/network).

Mirrors the InBody prototype tests: deterministic container preflight,
observation normalization, honest provider degradation, and a stateless,
content-addressed confirmation contract. No real video is ever uploaded.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json

import pytest

from app.video import (
    MAX_VIDEO_BYTES,
    VideoConfirmationError,
    VideoError,
    build_analysis_draft,
    build_video_confirmation,
    compute_analysis_id,
    compute_observation_id,
    inspect_video,
    normalize_camera_view,
    normalize_exercise,
    normalize_observations,
    reference_range,
)
from app.orchestrator import Orchestrator
from app.providers.base import BaseProvider, ProviderResponse
from app.schemas import (
    VideoConfirmationRequest,
    VideoCorrection,
    VideoObservation,
)


def make_mp4() -> str:
    """Minimal structurally valid MP4 (ISO base media 'ftyp' box at offset 4)."""
    box = (
        b"\x00\x00\x00\x14" + b"ftyp" + b"isom" + b"\x00\x00\x02\x00" + b"isom"
    )
    data = box + b"\x00" * 200
    return base64.b64encode(data).decode()


def make_webm() -> str:
    """Minimal structurally valid WebM (EBML magic at offset 0)."""
    data = bytes([0x1A, 0x45, 0xDF, 0xA3]) + b"\x00" * 200
    return base64.b64encode(data).decode()


def mp4_sha256() -> str:
    return hashlib.sha256(base64.b64decode(make_mp4())).hexdigest()


class FakeVideoProvider(BaseProvider):
    """Echoes a scripted extraction back as a JSON model response."""

    name = "fake-video"
    supports_video = True

    def __init__(
        self,
        observations: list[dict] | None = None,
        flags: list[str] | None = None,
        summary: str = "Visible movement estimated for review.",
    ):
        super().__init__(api_key=None)
        self.observations = observations
        self.flags = flags or []
        self.summary = summary
        self.requests = []

    async def complete(self, req, *, model, temperature):
        self.requests.append(req)
        return ProviderResponse(
            text=json.dumps(
                {
                    "summary": self.summary,
                    "quality_flags": list(self.flags),
                    "observations": self.observations or [],
                }
            ),
            input_tokens=100,
            output_tokens=50,
            latency_ms=5,
            model=model,
        )


def _video_obs(
    feature: str,
    label: str,
    raw: str,
    unit: str = "",
    conf: float = 0.9,
) -> VideoObservation:
    """Build a normalized observation (with its content-addressed id)."""
    observed, _ = normalize_observations(
        [{"feature": feature, "label": label, "raw_value": raw,
          "raw_unit": unit, "confidence": conf}],
        exercise="squat",
        view="side",
    )
    assert len(observed) == 1
    return observed[0]


def _sample_draft():
    """A real, consistency-valid draft built from normalized observations."""
    reps = _video_obs("reps", "squat_reps", "12", "reps", 0.82)
    rom = _video_obs("range_of_motion", "hip_flexion", "150", "deg", 0.88)
    comp = _video_obs(
        "possible_compensation", "knee cave-in", "front_knee_cave_in", "", 0.9
    )
    raw, quality = inspect_video(make_mp4(), "video/mp4")
    return build_analysis_draft(
        quality=quality,
        exercise="squat",
        camera_view="side",
        quality_flags=[],
        observations=[reps, rom, comp],
        extraction_provider="fake-video",
        extraction_model="test-model",
    )


# --------------------------------------------------------------------------
# Container preflight
# --------------------------------------------------------------------------


def test_inspect_video_rejects_bad_inputs():
    with pytest.raises(VideoError) as exc:
        inspect_video("@@not-base64@@", "video/mp4")
    assert exc.value.status_code == 422
    assert "base64" in str(exc.value).lower()

    with pytest.raises(VideoError) as exc:
        inspect_video(base64.b64encode(b"\x00" * 200).decode(), "video/x-msvideo")
    assert exc.value.status_code == 422
    assert "MP4, WebM" in str(exc.value)

    # Too-short MP4 fails the container check (same message as wrong bytes).
    with pytest.raises(VideoError) as exc:
        inspect_video(base64.b64encode(b"ftyp").decode(), "video/mp4")
    assert exc.value.status_code == 422
    assert "MP4 container" in str(exc.value)

    junk = base64.b64encode(b"JPEG" + b"\x00" * 200).decode()
    with pytest.raises(VideoError) as exc:
        inspect_video(junk, "video/mp4")
    assert exc.value.status_code == 422
    assert "declared MP4 container" in str(exc.value)

    with pytest.raises(VideoError) as exc:
        inspect_video(base64.b64encode(b"\x00" * 200).decode(), "video/webm")
    assert "WebM/EBML container" in str(exc.value)


def test_inspect_video_rejects_oversized_413():
    big = b"\x00\x00\x00\x14ftyp" + b"\x00" * (MAX_VIDEO_BYTES + 1024)
    assert len(big) > MAX_VIDEO_BYTES
    with pytest.raises(VideoError) as exc:
        inspect_video(base64.b64encode(big).decode(), "video/mp4")
    assert exc.value.status_code == 413
    assert "48 MB" in str(exc.value)


def test_inspect_video_minimal_mp4_and_webm():
    raw, quality = inspect_video(make_mp4(), "video/mp4")
    assert raw == base64.b64decode(make_mp4())
    assert quality["passed"] is True
    assert quality["video_bytes"] == len(raw)
    assert quality["mime_type"] == "video/mp4"
    assert quality["video_sha256"] == mp4_sha256()
    assert quality["issues"] == []

    raw_w, quality_w = inspect_video(make_webm(), "video/webm")
    assert quality_w["passed"] is True
    assert quality_w["video_sha256"] == hashlib.sha256(raw_w).hexdigest()
    assert quality_w["mime_type"] == "video/webm"


# --------------------------------------------------------------------------
# Exercise / view allowlists + ROM references
# --------------------------------------------------------------------------


def test_normalize_exercise_allowlist():
    assert normalize_exercise("Squat") == "squat"
    assert normalize_exercise("bench  press") == "bench_press"
    assert normalize_exercise("Overhead Press") == "overhead_press"
    assert normalize_exercise("shoulder press") == "overhead_press"
    with pytest.raises(VideoError) as exc:
        normalize_exercise("deadlift")
    assert "squat, bench_press, overhead_press" in str(exc.value)
    with pytest.raises(VideoError):
        normalize_exercise("")


def test_camera_view_allowlist_per_exercise():
    assert normalize_camera_view("side", "squat") == "side"
    assert normalize_camera_view("FRONT", "squat") == "front"
    assert normalize_camera_view("top", "bench_press") == "top"
    assert normalize_camera_view("side", "overhead_press") == "side"
    with pytest.raises(VideoError) as exc:
        normalize_camera_view("back", "squat")
    assert "back" in str(exc.value)
    with pytest.raises(VideoError):
        normalize_camera_view("top", "squat")
    with pytest.raises(VideoError):
        normalize_camera_view("side", "bench_press")


def test_reference_range_shape_and_missing_pairs():
    assert reference_range("squat", "side") == {
        "feature": "hip_flexion",
        "range": (0.0, 170.0),
        "unit": "deg",
    }
    assert reference_range("bench_press", "top")== {
        "feature": "elbow_flexion",
        "range": (0.0, 180.0),
        "unit": "deg",
    }
    with pytest.raises(KeyError):
        reference_range("squat", "top")
    with pytest.raises(KeyError):
        reference_range("deadlift", "side")


# --------------------------------------------------------------------------
# Observation normalization
# --------------------------------------------------------------------------


def _obs_dict(feature, label, raw, unit="", conf=0.9):
    return {
        "feature": feature,
        "label": label,
        "raw_value": raw,
        "raw_unit": unit,
        "confidence": conf,
    }


def test_normalize_drops_unsupported_features():
    out, notes = normalize_observations(
        [
            _obs_dict("muscle_activation", "quad", "high"),
            _obs_dict(
                "reps", "squat_reps", "8", "reps", 0.9
            ),
        ],
        exercise="squat",
        view="side",
        quality_flags=[],
    )
    assert [o.feature for o in out] == ["reps"]
    assert any(
        "Unsupported movement feature 'muscle_activation' was ignored" in n
        for n in notes
    )


def test_normalize_skips_empty_values():
    out, notes = normalize_observations(
        [_obs_dict("reps", "squat_reps", "   ")] + [
            _obs_dict("reps", "kept", "3", "reps")
        ],
        exercise="squat",
        view="side",
    )
    assert [o.raw_value for o in out] == ["3"]
    assert any("no value and was skipped" in n for n in notes)


def test_normalize_low_missing_confidence():
    out, _ = normalize_observations(
        [_obs_dict("reps", "squat_reps", "8", "reps", 0.61)],
        exercise="squat",
        view="side",
    )
    assert out[0].status == "uncertain"
    assert "low_confidence" in out[0].notes

    out, _ = normalize_observations(
        [_obs_dict("reps", "squat_reps", "8", "reps", None)],
        exercise="squat",
        view="side",
    )
    assert out[0].status == "uncertain"
    assert "missing_confidence" in out[0].notes


def test_normalize_rom_out_of_reference_range_only_flag():
    out, _ = normalize_observations(
        [_obs_dict("range_of_motion", "hip_flexion", "181", "deg", 0.9)],
        exercise="squat",
        view="side",
    )
    assert out[0].normalized_value == 181.0
    assert out[0].normalized_unit == "deg"
    assert out[0].status == "uncertain"
    assert out[0].notes == ["value_out_of_reference_range"]


def test_normalize_rom_bad_unit_and_parse():
    out, _ = normalize_observations(
        [_obs_dict("range_of_motion", "hip_flexion", "150", "radians", 0.9)],
        exercise="squat",
        view="side",
    )
    assert out[0].notes == ["unsupported_unit:radians"]

    out, _ = normalize_observations(
        [_obs_dict("range_of_motion", "hip_flexion", "150 deg", "", 0.9)],
        exercise="squat",
        view="side",
    )
    assert out[0].normalized_value == 150.0
    assert out[0].status == "extracted"

    out, _ = normalize_observations(
        [_obs_dict("range_of_motion", "hip_flexion", "unreadable", "deg", 0.9)],
        exercise="squat",
        view="side",
    )
    assert out[0].normalized_value is None
    assert "unparseable_value" in out[0].notes


def test_normalize_severe_quality_flag_per_observation():
    out, _ = normalize_observations(
        [_obs_dict("reps", "squat_reps", "8", "reps", 0.9)],
        exercise="squat",
        view="side",
        quality_flags=["low_light", "stable_camera"],  # second is not a flag
    )
    assert out[0].status == "uncertain"
    assert "video_quality_flag:low_light" in out[0].notes


def test_normalize_compensation_alias_and_prefix():
    out, _ = normalize_observations(
        [
            _obs_dict("possible_compensatory", "front knee cave-in", "cave"),
            _obs_dict("possible_compensation", "Already Possible", "x"),
        ],
        exercise="squat",
        view="side",
    )
    assert all(o.feature == "possible_compensation" for o in out)
    assert all(o.label.startswith("Possible") for o in out)


def test_normalize_reps_bounded():
    out, _ = normalize_observations(
        [_obs_dict("reps", "squat_reps", "900", "reps", 0.9)],
        exercise="squat",
        view="side",
    )
    assert out[0].raw_value == "900"
    assert out[0].normalized_value is None
    assert out[0].status == "uncertain"
    assert "unparseable_value" in out[0].notes

    out, _ = normalize_observations(
        [_obs_dict("reps", "squat_reps", "8 reps", "reps", 1)],
        exercise="squat",
        view="side",
    )
    assert out[0].normalized_value == 8
    assert out[0].status == "extracted"


def test_normalize_non_list_and_row_notes():
    out, notes = normalize_observations("no-list", exercise="squat", view="side")
    assert out == []
    assert notes == ["Analysis output did not contain an observation list."]

    out, notes = normalize_observations(
        ["junk-row", _obs_dict("reps", "squat_reps", "4", "reps")],
        exercise="squat",
        view="side",
    )
    assert len(out) == 1
    assert notes == ["Observation row 1 was not an object and was ignored."]


def test_normalize_ids_are_content_addressed_and_idempotent():
    out, _ = normalize_observations(
        [_obs_dict("reps", "squat_reps", "8", "reps", 0.9)],
        exercise="squat",
        view="side",
    )
    oid = out[0].observation_id
    assert oid.startswith("obs_") and len(oid) == 4 + 16
    assert out[0].raw_value  # raw_value is required and non-empty

    again, _ = normalize_observations(
        [_obs_dict("reps", "squat_reps", "8", "reps", 0.9)],
        exercise="squat",
        view="side",
    )
    assert again[0].observation_id == oid
    assert again[0].observation_id == compute_observation_id(again[0])

    different, _ = normalize_observations(
        [_obs_dict("reps", "squat_reps", "9", "reps", 0.9)],
        exercise="squat",
        view="side",
    )
    assert different[0].observation_id != oid


# --------------------------------------------------------------------------
# Analysis draft (deterministic, content-addressed)
# --------------------------------------------------------------------------


def _fixed_quality():
    return {
        "passed": True,
        "video_bytes": 220,
        "video_sha256": "ab" * 32,
        "mime_type": "video/mp4",
        "issues": [],
    }


def test_build_analysis_draft_is_deterministic():
    observed, _ = normalize_observations(
        [_obs_dict("reps", "squat_reps", "8", "reps", 0.9)],
        exercise="squat",
        view="side",
    )
    a = build_analysis_draft(
        quality=_fixed_quality(),
        exercise="squat",
        camera_view="side",
        quality_flags=["low_light"],
        observations=observed,
    )
    b = build_analysis_draft(
        quality=_fixed_quality(),
        exercise="squat",
        camera_view="side",
        quality_flags=["low_light"],
        observations=list(observed),
    )
    assert a.draft_id == b.draft_id
    assert a.draft_id.startswith("vid_")
    assert a.draft_id == compute_analysis_id(a)
    assert a.video_sha256 == "ab" * 32
    assert a.quality_flags == ["low_light"]
    assert a.observations[0].observation_id == observed[0].observation_id


# --------------------------------------------------------------------------
# Stateless confirmation
# --------------------------------------------------------------------------


def test_confirmation_validates_and_builds_payload():
    draft = _sample_draft()
    by_feature = {o.feature: o for o in draft.observations}
    request = VideoConfirmationRequest(
        draft=draft,
        selected_observation_ids=[
            by_feature["reps"].observation_id,
            by_feature["range_of_motion"].observation_id,
        ],
        corrections=[
            VideoCorrection(
                observation_id=by_feature["reps"].observation_id,
                raw_value="13",
                raw_unit="reps",
            )
        ],
    )
    out = build_video_confirmation(request)
    payload = out["execution_payload"]
    assert payload["action"] == "save_video_analysis"
    assert payload["video_sha256"] == mp4_sha256()
    assert payload["exercise"] == "squat"
    assert payload["camera_view"] == "side"
    assert payload["user_confirmed"] is True
    assert payload["video_data_included"] is False
    assert payload["observations"] == out["confirmed_observations"]
    kept = {o.feature: o for o in out["confirmed_observations"]}
    assert set(kept) == {"reps", "range_of_motion"}
    assert kept["reps"].user_confirmed is True
    assert kept["reps"].user_corrected is True
    assert kept["reps"].raw_value == "13"
    assert kept["reps"].confidence == 1.0
    assert kept["reps"].status == "extracted"
    assert kept["reps"].notes[-2:] == ["original_extracted:12", "user_corrected"]
    assert kept["range_of_motion"].user_corrected is False
    assert any("stateless" in n.lower() for n in out["limitations"])
    assert any("no universal ROM standard" in n for n in out["limitations"])
    # Text observations are formatted, not raw dicts/bytes.
    assert all(isinstance(t, str) for t in out["observations"])
    assert mp4_sha256() in out["source_record_ids"]


def test_confirmation_rejects_selection_errors():
    draft = _sample_draft()
    ids = [o.observation_id for o in draft.observations]
    with pytest.raises(VideoConfirmationError) as exc:
        build_video_confirmation(
            VideoConfirmationRequest(
                draft=draft,
                selected_observation_ids=ids[:2]
                + ["obs_" + "0" * 16,],
            )
        )
    assert exc.value.status_code == 422

    with pytest.raises(VideoConfirmationError):
        build_video_confirmation(
            VideoConfirmationRequest(
                draft=draft,
                selected_observation_ids=[ids[0], ids[0]],
            )
        )

    with pytest.raises(VideoConfirmationError):
        build_video_confirmation(
            VideoConfirmationRequest(
                draft=draft,
                selected_observation_ids=[ids[0]],
                corrections=[
                    VideoCorrection(
                        observation_id=ids[1], raw_value="5", raw_unit="reps"
                    )
                ],
            )
        )


def test_confirmation_rejects_tampered_draft():
    draft = _sample_draft()
    tampered = draft.model_copy(deep=True)
    tampered.observations[0].raw_value = "99"
    with pytest.raises(VideoConfirmationError) as exc:
        build_video_confirmation(
            VideoConfirmationRequest(
                draft=tampered,
                selected_observation_ids=[tampered.observations[0].observation_id],
            )
        )
    assert "integrity check" in str(exc.value)

    tampered_id = draft.model_copy(deep=True)
    tampered_id.draft_id = "vid_" + "0" * 16
    with pytest.raises(VideoConfirmationError):
        build_video_confirmation(
            VideoConfirmationRequest(
                draft=tampered_id,
                selected_observation_ids=[draft.observations[0].observation_id],
            )
        )


def test_confirmation_rejects_invalid_correction():
    draft = _sample_draft()
    rom = next(o for o in draft.observations if o.feature == "range_of_motion")
    with pytest.raises(VideoConfirmationError) as exc:
        build_video_confirmation(
            VideoConfirmationRequest(
                draft=draft,
                selected_observation_ids=[rom.observation_id],
                corrections=[
                    VideoCorrection(
                        observation_id=rom.observation_id,
                        raw_value="250",
                        raw_unit="deg",
                    )
                ],
            )
        )
    assert "reference range" in str(exc.value).lower()


# --------------------------------------------------------------------------
# Orchestrator analyze
# --------------------------------------------------------------------------


def test_analyze_video_sends_video_once_without_leaking_bytes():
    provider = FakeVideoProvider(
        observations=[
            _obs_dict("reps", "squat_reps", "10", "reps", 0.9),
            _obs_dict("range_of_motion", "hip_flexion", "140", "deg", 0.85),
        ]
    )
    orch = Orchestrator(provider=provider, model="video-test")
    b64 = make_mp4()
    res = asyncio.run(
        orch.analyze_video(
            data_base64=b64,
            mime_type="video/mp4",
            exercise="squat",
            camera_view="side",
        )
    )
    assert res.status == "ready_for_review"
    assert res.saved is False
    assert res.requires_user_confirmation is True
    assert res.source_record_ids == [mp4_sha256()]
    assert len(provider.requests) == 1
    req = provider.requests[0]
    assert len(req.videos) == 1
    assert req.videos[0].mime_type == "video/mp4"
    assert req.videos[0].data_base64 == b64
    assert res.draft.draft_id.startswith("vid_")
    assert {o.feature for o in res.draft.observations} == {
        "reps",
        "range_of_motion",
    }
    assert all(isinstance(t, str) for t in res.observations)
    # Video bytes must never be echoed in the response.
    assert b64 not in res.model_dump_json()
    assert any("no universal ROM standard" in n for n in res.limitations)


def test_analyze_video_no_observations_status():
    provider = FakeVideoProvider(observations=[])
    orch = Orchestrator(provider=provider)
    res = asyncio.run(
        orch.analyze_video(
            data_base64=make_mp4(),
            mime_type="video/mp4",
            exercise="squat",
            camera_view="side",
        )
    )
    assert res.status == "no_observations"
    assert res.requires_user_confirmation is False
    assert res.draft.observations == []
    assert res.source_record_ids == [mp4_sha256()]


# --------------------------------------------------------------------------
# API endpoints (mock provider, backend disabled)
# --------------------------------------------------------------------------


def test_analyze_video_requires_consent(client):
    r = client.post(
        "/api/ai/video/analyze",
        json={
            "video": {"mime_type": "video/mp4", "data_base64": make_mp4()},
            "exercise": "squat",
            "camera_view": "side",
            "consent": False,
        },
    )
    assert r.status_code == 422
    assert "consent" in str(r.json()["detail"]).lower()


def test_analyze_video_bad_container_is_422(client):
    junk = base64.b64encode(b"NOTMP4" + b"\x00" * 120).decode()
    r = client.post(
        "/api/ai/video/analyze",
        json={
            "video": {"mime_type": "video/mp4", "data_base64": junk},
            "exercise": "squat",
            "camera_view": "side",
            "consent": True,
        },
    )
    assert r.status_code == 422
    assert "container" in r.json()["detail"]


def test_analyze_video_webm_accepted_mock_degrades(client):
    b64 = make_webm()
    r = client.post(
        "/api/ai/video/analyze",
        json={
            "video": {"mime_type": "video/webm", "data_base64": b64},
            "exercise": "bench_press",
            "camera_view": "front",
            "consent": True,
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "pose_unavailable"
    assert body["saved"] is False
    assert body["draft"]["observations"] == []
    assert body["supported_exercises"]
    assert any("does not support video input" in n for n in body["limitations"])
    assert "'mock'" in " ".join(body["limitations"])
    assert b64 not in r.text


def test_analyze_video_unsupported_exercise_is_honest(client):
    r = client.post(
        "/api/ai/video/analyze",
        json={
            "video": {"mime_type": "video/mp4", "data_base64": make_mp4()},
            "exercise": "deadlift",
            "camera_view": "front",
            "consent": True,
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "unsupported_exercise"
    assert body["saved"] is False
    limitations = " | ".join(body["limitations"]).lower()
    assert "deadlift" in limitations
    assert "squat, bench_press, overhead_press" in limitations


def test_confirm_video_endpoint_returns_unapplied_payload(client):
    draft = _sample_draft()
    by_feature = {o.feature: o for o in draft.observations}
    r = client.post(
        "/api/ai/video/confirm",
        json={
            "draft": draft.model_dump(),
            "selected_observation_ids": [
                by_feature["reps"].observation_id
            ],
            "corrections": [],
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["feature"] == "video_confirmation"
    assert body["saved"] is False
    assert body["selected_observation_ids"] == [
        by_feature["reps"].observation_id
    ]
    assert len(body["confirmed_observations"]) == 1
    assert body["execution_payload"]["action"] == "save_video_analysis"
    assert body["execution_payload"]["video_sha256"] == mp4_sha256()
    assert body["execution_payload"]["video_data_included"] is False
    assert len(body["execution_payload"]["observations"]) == 1


def test_confirm_video_endpoint_rejects_bad_draft(client):
    r = client.post(
        "/api/ai/video/confirm",
        json={
            "draft": {"exercise": "squat", "camera_view": "side",
                      "video_sha256": "ab" * 32, "video_mime": "video/mp4",
                      "quality": {"passed": True},
                      "observations": []},
            "selected_observation_ids": ["obs_" + "f" * 16],
            "corrections": [],
        },
    )
    assert r.status_code == 422
