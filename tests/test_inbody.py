"""InBody report analyzer prototype tests (offline, no keys/network)."""

from __future__ import annotations

import base64
import json
import struct
import zlib

import pytest

from app.inbody import (
    InBodyConfirmationError,
    InBodyImageError,
    build_draft,
    build_report_confirmation,
    compare_confirmed_reports,
    compute_draft_id,
    compute_field_id,
    inspect_image,
    normalize_extracted_fields,
)
from app.orchestrator import Orchestrator
from app.providers.base import BaseProvider, ProviderResponse
from app.schemas import (
    ConfirmedInBodyReport,
    InBodyConfirmationRequest,
    InBodyCorrection,
)


def make_png(width: int, height: int) -> str:
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    chunk = b"IHDR" + ihdr_data
    raw = (
        sig
        + struct.pack(">I", len(ihdr_data))
        + chunk
        + struct.pack(">I", zlib.crc32(chunk))
    )
    return base64.b64encode(raw).decode()


def make_jpeg(width: int, height: int) -> str:
    sof = (
        b"\xff\xc0\x00\x11\x08"
        + struct.pack(">HH", height, width)
        + b"\x03"
        + b"\x00" * 10
    )
    raw = b"\xff\xd8" + sof
    return base64.b64encode(raw).decode()


class FakeVisionProvider(BaseProvider):
    name = "fake-vision"
    supports_vision = True

    def __init__(self, fields: list[dict] | None = None, flags: list[str] | None = None):
        super().__init__(api_key=None)
        self.fields = fields if fields is not None else []
        self.flags = flags or []
        self.requests = []

    async def complete(self, req, *, model, temperature):
        self.requests.append(req)
        return ProviderResponse(
            text=json.dumps(
                {
                    "summary": "Extracted visible report values for review.",
                    "quality_flags": self.flags,
                    "fields": self.fields,
                }
            ),
            input_tokens=100,
            output_tokens=50,
            latency_ms=5,
            model=model,
        )


def _quality_base() -> dict:
    _, quality = inspect_image(make_png(800, 1200), "image/png")
    return quality


def _sample_draft():
    _, quality = inspect_image(make_png(800, 1200), "image/png")
    fields, _ = normalize_extracted_fields(
        [
            {
                "field": "report_date",
                "label": "Test Date",
                "raw_value": "2026-12-20",
                "confidence": 0.98,
            },
            {
                "field": "weight_kg",
                "label": "Weight",
                "raw_value": "80.0",
                "raw_unit": "kg",
                "confidence": 0.96,
            },
            {
                "field": "percent_body_fat",
                "label": "Percent Body Fat",
                "raw_value": "22.0",
                "raw_unit": "%",
                "confidence": 0.5,
            },
        ]
    )
    return build_draft(quality=quality, quality_flags=[], fields=fields)


# --------------------------------------------------------------------------
# Image preflight
# --------------------------------------------------------------------------


def test_inspect_image_png_and_jpeg_dimensions_and_hash():
    raw_png, quality = inspect_image(make_png(800, 1200), "image/png")
    assert quality["width"] == 800
    assert quality["height"] == 1200
    assert quality["image_bytes"] == len(raw_png)
    assert len(quality["image_sha256"]) == 64
    assert quality["passed"] is True
    assert quality["issues"] == []

    _, jpeg_quality = inspect_image(make_jpeg(1000, 1400), "image/jpeg")
    assert jpeg_quality["width"] == 1000
    assert jpeg_quality["height"] == 1400
    assert jpeg_quality["passed"] is True


def test_inspect_image_low_resolution_and_aspect_issue():
    _, quality = inspect_image(make_png(320, 480), "image/png")
    assert quality["passed"] is False
    assert "resolution_too_low" in quality["issues"]

    _, quality2 = inspect_image(make_png(600, 2400), "image/png")
    assert "unusual_aspect_ratio" in quality2["issues"]


def test_inspect_image_rejects_bad_inputs():
    with pytest.raises(InBodyImageError):
        inspect_image("not-base64!!!", "image/png")
    with pytest.raises(InBodyImageError):
        inspect_image(make_png(800, 1200), "image/jpeg")  # mime mismatch
    with pytest.raises(InBodyImageError):
        inspect_image(base64.b64encode(b"tiny").decode(), "image/png")
    with pytest.raises(InBodyImageError) as exc:
        inspect_image(make_png(800, 1200), "image/webp")
    assert exc.value.status_code == 422


# --------------------------------------------------------------------------
# Extraction normalization
# --------------------------------------------------------------------------


def test_normalize_fields_units_confidence_and_no_fabrication():
    fields, notes = normalize_extracted_fields(
        [
            {
                "field": "weight_kg",
                "label": "Weight",
                "raw_value": "176.37",
                "raw_unit": "lb",
                "confidence": 0.95,
            },
            {
                "field": "total_body_water_l",
                "label": "TBW",
                "raw_value": "3500",
                "raw_unit": "mL",
                "confidence": 0.9,
            },
            {
                "field": "percent_body_fat",
                "label": "PBF",
                "raw_value": "22.0",
                "raw_unit": "%",
                "confidence": 0.4,
            },
            {
                "field": "weight_kg",
                "label": "Weight (bad)",
                "raw_value": "900",
                "raw_unit": "kg",
                "confidence": 0.99,
            },
            {
                "field": "segmental_lean_kg",
                "label": "Left Arm Lean",
                "raw_value": "3.1",
                "raw_unit": "kg",
                "confidence": 0.95,
            },
            {
                "field": "not_a_field",
                "label": "Mystery",
                "raw_value": "1",
                "confidence": 0.9,
            },
            {
                "field": "bmi",
                "label": "EMPTY",
                "raw_value": "",
                "confidence": 0.9,
            },
        ]
    )
    assert notes and any("Unsupported" in n for n in notes)
    by_key = {(f.field, f.label): f for f in fields}
    assert len(fields) == 5

    weight = by_key[("weight_kg", "Weight")]
    assert weight.normalized_value == 80.0
    assert weight.normalized_unit == "kg"
    assert weight.status == "extracted"
    assert weight.field_id.startswith("fld_")

    water = by_key[("total_body_water_l", "TBW")]
    assert water.normalized_value == 3.5
    assert water.normalized_unit == "L"

    pbf = by_key[("percent_body_fat", "PBF")]
    assert pbf.status == "uncertain"
    assert "low_confidence" in pbf.notes

    bad = by_key[("weight_kg", "Weight (bad)")]
    assert bad.status == "uncertain"
    assert "value_out_of_plausible_range" in bad.notes

    segmented = by_key[("segmental_lean_kg", "Left Arm Lean")]
    assert segmented.status == "uncertain"
    assert "missing_or_invalid_region" in segmented.notes

    # No fabricated field for empty/unknown input.
    assert all(f.label not in {"Mystery", "EMPTY"} for f in fields)


def test_severe_quality_flag_marks_fields_uncertain():
    fields, _ = normalize_extracted_fields(
        [
            {
                "field": "weight_kg",
                "label": "Weight",
                "raw_value": "80",
                "raw_unit": "kg",
                "confidence": 0.99,
            }
        ],
        ["blurry"],
    )
    assert fields[0].status == "uncertain"
    assert "image_quality_flag:blurry" in fields[0].notes


# --------------------------------------------------------------------------
# Orchestrator analyze
# --------------------------------------------------------------------------


def test_analyze_inbody_uses_vision_provider_without_leaking_image():
    provider = FakeVisionProvider(
        fields=[
            {
                "field": "weight_kg",
                "label": "Weight",
                "raw_value": "78.4",
                "raw_unit": "kg",
                "confidence": 0.97,
            },
            {
                "field": "percent_body_fat",
                "label": "PBF",
                "raw_value": "21.0",
                "raw_unit": "%",
                "confidence": 0.82,
            },
            {
                "field": "report_date",
                "label": "Date",
                "raw_value": "2026-12-20",
                "confidence": 0.95,
            },
        ]
    )
    image_b64 = make_png(800, 1200)
    orch = Orchestrator(provider=provider, model="vision-test")
    import asyncio

    result = asyncio.run(
        orch.analyze_inbody(data_base64=image_b64, mime_type="image/png")
    )
    assert result.feature == "inbody_analysis"
    assert result.status == "ready_for_review"
    assert result.saved is False
    assert result.requires_user_confirmation is True
    assert result.diagnostics is not None
    assert result.diagnostics.provider == "fake-vision"
    assert len(result.draft.fields) == 3
    assert result.draft.draft_id.startswith("inb_")
    assert all(f.field_id.startswith("fld_") for f in result.draft.fields)
    assert provider.requests[0].images[0].mime_type == "image/png"
    assert provider.requests[0].images[0].data_base64 == image_b64
    # Image bytes must never be echoed in the response.
    assert image_b64 not in result.model_dump_json()
    assert result.source_record_ids == [result.draft.image_sha256]


def test_analyze_inbody_mock_provider_degrades_without_model_call(client):
    image_b64 = make_png(800, 1200)
    r = client.post(
        "/api/ai/inbody/analyze",
        json={
            "image": {"mime_type": "image/png", "data_base64": image_b64},
            "consent": True,
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["feature"] == "inbody_analysis"
    assert body["status"] == "vision_unavailable"
    assert body["saved"] is False
    assert body["requires_user_confirmation"] is False
    assert body["draft"]["fields"] == []
    assert body["diagnostics"] is None
    assert any("does not support image input" in n for n in body["limitations"])
    assert image_b64 not in r.text


def test_analyze_inbody_requires_consent(client):
    r = client.post(
        "/api/ai/inbody/analyze",
        json={
            "image": {"mime_type": "image/png", "data_base64": make_png(800, 1200)},
            "consent": False,
        },
    )
    assert r.status_code == 422
    assert "consent" in str(r.json()["detail"]).lower()


def test_analyze_inbody_low_quality_returns_honest_status(client):
    r = client.post(
        "/api/ai/inbody/analyze",
        json={
            "image": {"mime_type": "image/png", "data_base64": make_png(320, 480)},
            "consent": True,
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "quality_insufficient"
    assert body["saved"] is False
    assert body["draft"]["fields"] == []
    assert body["draft"]["quality"]["passed"] is False
    assert "resolution_too_low" in body["draft"]["quality"]["issues"]
    assert any("resolution" in n.lower() for n in body["limitations"])


def test_analyze_inbody_invalid_image_is_422(client):
    r = client.post(
        "/api/ai/inbody/analyze",
        json={
            "image": {"mime_type": "image/png", "data_base64": "nonsense-base64!!!"},
            "consent": True,
        },
    )
    assert r.status_code == 422


# --------------------------------------------------------------------------
# Confirmation contract
# --------------------------------------------------------------------------


def test_report_confirmation_selects_and_corrects_fields():
    draft = _sample_draft()
    by_field = {f.field: f for f in draft.fields}
    weight = by_field["weight_kg"]
    pbf = by_field["percent_body_fat"]
    date_field = by_field["report_date"]
    request = InBodyConfirmationRequest(
        draft=draft,
        selected_field_ids=[
            date_field.field_id,
            weight.field_id,
            pbf.field_id,
        ],
        corrections=[
            InBodyCorrection(
                field_id=pbf.field_id,
                raw_value="205",  # wrong-looking percent: out of range
                raw_unit="%",
            )
        ],
    )
    with pytest.raises(InBodyConfirmationError):
        build_report_confirmation(request)

    request = InBodyConfirmationRequest(
        draft=draft,
        selected_field_ids=[date_field.field_id, weight.field_id, pbf.field_id],
        corrections=[
            InBodyCorrection(
                field_id=pbf.field_id,
                raw_value="21.5",
                raw_unit="%",
            )
        ],
    )
    result = build_report_confirmation(request)
    assert result["selected_field_ids"] == [
        date_field.field_id,
        weight.field_id,
        pbf.field_id,
    ]
    confirmed = {f.field: f for f in result["confirmed_fields"]}
    assert set(confirmed) == {"report_date", "weight_kg", "percent_body_fat"}
    assert confirmed["weight_kg"].user_confirmed is True
    assert confirmed["weight_kg"].user_corrected is False
    assert confirmed["percent_body_fat"].user_corrected is True
    assert confirmed["percent_body_fat"].normalized_value == 21.5
    assert confirmed["percent_body_fat"].confidence == 1.0
    assert confirmed["percent_body_fat"].status == "extracted"
    payload = result["execution_payload"]
    assert payload["action"] == "save_inbody_report"
    assert payload["report_date"] == "2026-12-20"
    assert payload["image_data_included"] is False
    assert payload["user_confirmed"] is True
    assert {f.field for f in payload["fields"]} == set(confirmed)
    assert any("stateless" in n.lower() for n in result["limitations"])


def test_report_confirmation_rejects_unknown_duplicate_tampered_and_empty():
    draft = _sample_draft()
    ids = [f.field_id for f in draft.fields]
    with pytest.raises(InBodyConfirmationError):
        build_report_confirmation(
            InBodyConfirmationRequest(
                draft=draft,
                selected_field_ids=[ids[0], ids[0]],
            )
        )
    with pytest.raises(InBodyConfirmationError):
        build_report_confirmation(
            InBodyConfirmationRequest(
                draft=draft,
                selected_field_ids=["fld_0000000000000000"],
            )
        )

    tampered = draft.model_copy(deep=True)
    tampered.fields[0].raw_value = "999"
    with pytest.raises(InBodyConfirmationError):
        build_report_confirmation(
            InBodyConfirmationRequest(
                draft=tampered,
                selected_field_ids=[tampered.fields[0].field_id],
            )
        )

    tampered_id = draft.model_copy(deep=True)
    tampered_id.draft_id = "inb_0000000000000000"
    with pytest.raises(InBodyConfirmationError):
        build_report_confirmation(
            InBodyConfirmationRequest(
                draft=tampered_id,
                selected_field_ids=[ids[0]],
            )
        )

    with pytest.raises(InBodyConfirmationError):
        build_report_confirmation(
            InBodyConfirmationRequest(
                draft=draft,
                selected_field_ids=[ids[0]],
                corrections=[
                    InBodyCorrection(
                        field_id=ids[1],
                        raw_value="80",
                        raw_unit="kg",
                    )
                ],
            )
        )


def test_report_confirmation_rejects_field_without_valid_value():
    _, quality = inspect_image(make_png(800, 1200), "image/png")
    fields, _ = normalize_extracted_fields(
        [
            {
                "field": "weight_kg",
                "label": "Weight",
                "raw_value": "unreadable",
                "raw_unit": "kg",
                "confidence": 0.99,
            }
        ]
    )
    assert fields[0].normalized_value is None
    draft = build_draft(quality=quality, quality_flags=[], fields=fields)
    with pytest.raises(InBodyConfirmationError):
        build_report_confirmation(
            InBodyConfirmationRequest(
                draft=draft,
                selected_field_ids=[fields[0].field_id],
            )
        )
    # A user correction makes the field confirmable.
    result = build_report_confirmation(
        InBodyConfirmationRequest(
            draft=draft,
            selected_field_ids=[fields[0].field_id],
            corrections=[
                InBodyCorrection(
                    field_id=fields[0].field_id,
                    raw_value="78.4",
                    raw_unit="kg",
                )
            ],
        )
    )
    assert result["confirmed_fields"][0].normalized_value == 78.4


def test_confirmation_endpoint_returns_unapplied_payload(client):
    draft = _sample_draft()
    weight = next(f for f in draft.fields if f.field == "weight_kg")
    r = client.post(
        "/api/ai/inbody/confirm",
        json={
            "draft": draft.model_dump(),
            "selected_field_ids": [weight.field_id],
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["feature"] == "inbody_confirmation"
    assert body["saved"] is False
    assert body["requires_user_confirmation"] is False
    assert body["diagnostics"] is None
    assert [f["field"] for f in body["confirmed_fields"]] == ["weight_kg"]
    assert body["execution_payload"]["action"] == "save_inbody_report"
    assert len(body["execution_payload"]["fields"]) == 1
    assert "data_base64" not in r.text

    r2 = client.post(
        "/api/ai/inbody/confirm",
        json={
            "draft": draft.model_dump(),
            "selected_field_ids": ["fld_ffffffffffffffff"],
        },
    )
    assert r2.status_code == 422


# --------------------------------------------------------------------------
# Deterministic comparison
# --------------------------------------------------------------------------


def _confirmed(field: str, value: float, unit: str, **extra):
    return {
        "field": field,
        "label": field,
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


def test_compare_confirmed_reports_computes_deltas_and_skips_unsafe_rows():
    reports = [
        ConfirmedInBodyReport(
            id="r1",
            report_date="2026-11-01",
            device_model="InBody 270",
            fields=[_confirmed("weight_kg", 80.0, "kg")],
        ),
        ConfirmedInBodyReport(
            id="r2",
            report_date="2026-12-01",
            device_model="InBody 270",
            fields=[
                _confirmed("weight_kg", 78.0, "kg"),
                _confirmed("percent_body_fat", 22.0, "%"),
                {
                    **_confirmed("bmi", 24.0, ""),
                    "user_confirmed": False,
                },
                _confirmed("protein_kg", 11.0, "kg"),
            ],
        ),
    ]
    result = compare_confirmed_reports(reports)
    facts = result["facts"]
    assert facts["report_count"] == 2
    assert facts["metric_count"] == 1
    weight = facts["metrics"]["weight_kg:overall"]
    assert weight["earlier_value"] == 80.0
    assert weight["latest_value"] == 78.0
    assert weight["delta"] == -2.0
    assert weight["delta_pct"] == -2.5
    assert weight["earlier_date"] == "2026-11-01"
    assert weight["latest_date"] == "2026-12-01"
    skipped_reasons = {row["reason"] for row in facts["skipped"]}
    assert "not_user_confirmed" in skipped_reasons
    assert "no_distinct_dates" in skipped_reasons
    assert any("weight_kg" in line for line in result["observations"])


def test_compare_skips_same_date_unit_mismatch_and_invalid_date():
    reports = [
        ConfirmedInBodyReport(
            id="a",
            report_date="2026-12-01",
            fields=[_confirmed("weight_kg", 80.0, "kg")],
        ),
        ConfirmedInBodyReport(
            id="b",
            report_date="2026-12-01",
            fields=[_confirmed("weight_kg", 79.0, "kg")],
        ),
        ConfirmedInBodyReport(
            id="c",
            report_date="2026-11-01",
            fields=[_confirmed("weight_kg", 176.0, "lb")],
        ),
        ConfirmedInBodyReport(
            id="d",
            report_date="not-a-date",
            fields=[_confirmed("weight_kg", 78.0, "kg")],
        ),
    ]
    result = compare_confirmed_reports(reports)
    facts = result["facts"]
    assert facts["metric_count"] == 0
    reasons = [row["reason"] for row in facts["skipped"]]
    assert "invalid_report_date" in reasons
    assert reasons.count("no_distinct_dates") >= 1
    assert any("invalid or missing report date" in n for n in result["limitations"])


def test_compare_endpoint(client):
    r = client.post(
        "/api/ai/inbody/compare",
        json={
            "reports": [
                {
                    "id": "r1",
                    "report_date": "2026-11-01",
                    "fields": [_confirmed("weight_kg", 80.0, "kg")],
                },
                {
                    "id": "r2",
                    "report_date": "2026-12-01",
                    "fields": [_confirmed("weight_kg", 78.0, "kg")],
                },
            ]
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["feature"] == "inbody_comparison"
    assert body["facts"]["metrics"]["weight_kg:overall"]["delta"] == -2.0
    assert body["diagnostics"] is None
    assert body["source_record_ids"] == ["r1", "r2"]
