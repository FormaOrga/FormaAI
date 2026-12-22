"""Deterministic InBody report analyzer helpers (spec §10, Phase 3 prototype).

Scope of this prototype:
- Supported upload formats: JPEG and PNG (base64 JSON, size-limited).
- Deterministic image preflight (magic bytes, dimensions, resolution/aspect).
- Extraction normalization: every model-proposed field keeps its original
  label/raw value/raw unit plus a safely normalized value/unit, confidence and
  extraction status. Low-confidence, out-of-range or unparseable values are
  marked ``uncertain`` and never guessed. Missing fields are never invented.
- Stateless confirmation: validates content-addressed field ids, applies
  user corrections deterministically, and returns a backend-ready payload.
  Nothing is persisted or sent to FormaBackend by this service.
- Deterministic comparison of *confirmed*, dated reports with equivalent
  normalized units. Non-confirmed/ambiguous/mismatched rows are skipped and
  disclosed, never coerced.

No image bytes are ever logged, stored, or echoed back; only a SHA-256 digest
is preserved for provenance.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from datetime import date
from typing import Any

from app.schemas import (
    ConfirmedInBodyReport,
    InBodyConfirmationRequest,
    InBodyCorrection,
    InBodyExtractedField,
    InBodyQuality,
    InBodyReportDraft,
)

ALLOWED_MIME_TYPES = frozenset({"image/jpeg", "image/png"})
MAX_IMAGE_BYTES = 6 * 1024 * 1024
MIN_DIMENSION = 600
MIN_PIXELS = 480_000
MAX_DIMENSION = 8000
MAX_PIXELS = 40_000_000
MIN_ASPECT = 0.35
MAX_ASPECT = 2.85
CONFIDENCE_THRESHOLD = 0.75

SUPPORTED_FIELDS = (
    "report_date",
    "device_model",
    "weight_kg",
    "total_body_water_l",
    "protein_kg",
    "mineral_kg",
    "body_fat_mass_kg",
    "skeletal_muscle_mass_kg",
    "percent_body_fat",
    "bmi",
    "segmental_lean_kg",
    "segmental_fat_kg",
    "other_printed_metric",
)

SEGMENTS = frozenset(
    {
        "arm_left",
        "arm_right",
        "leg_left",
        "leg_right",
        "trunk",
    }
)

QUALITY_FLAGS = (
    "blurry",
    "glare",
    "cropped",
    "unreadable",
    "rotated",
    "shadow",
    "low_light",
)
SEVERE_QUALITY_FLAGS = frozenset({"blurry", "glare", "cropped", "unreadable"})

# canonical unit + conversion factors to that unit + plausible range
_METRICS: dict[str, dict[str, Any]] = {
    "weight_kg": {
        "unit": "kg",
        "factors": {"kg": 1.0, "lb": 0.45359237, "g": 0.001},
        "range": (20.0, 400.0),
    },
    "total_body_water_l": {
        "unit": "L",
        "factors": {"l": 1.0, "ml": 0.001},
        "range": (10.0, 80.0),
    },
    "protein_kg": {
        "unit": "kg",
        "factors": {"kg": 1.0, "g": 0.001, "lb": 0.45359237},
        "range": (1.0, 30.0),
    },
    "mineral_kg": {
        "unit": "kg",
        "factors": {"kg": 1.0, "g": 0.001, "lb": 0.45359237},
        "range": (0.5, 15.0),
    },
    "body_fat_mass_kg": {
        "unit": "kg",
        "factors": {"kg": 1.0, "g": 0.001, "lb": 0.45359237},
        "range": (1.0, 150.0),
    },
    "skeletal_muscle_mass_kg": {
        "unit": "kg",
        "factors": {"kg": 1.0, "g": 0.001, "lb": 0.45359237},
        "range": (5.0, 100.0),
    },
    "percent_body_fat": {
        "unit": "%",
        "factors": {"%": 1.0, "percent": 1.0},
        "range": (3.0, 70.0),
    },
    "bmi": {
        "unit": "",
        "factors": {"": 1.0, "kg/m2": 1.0, "kg/m²": 1.0},
        "range": (10.0, 80.0),
    },
    "segmental_lean_kg": {
        "unit": "kg",
        "factors": {"kg": 1.0, "g": 0.001, "lb": 0.45359237},
        "range": (0.5, 40.0),
        "requires_region": True,
    },
    "segmental_fat_kg": {
        "unit": "kg",
        "factors": {"kg": 1.0, "g": 0.001, "lb": 0.45359237},
        "range": (0.1, 40.0),
        "requires_region": True,
    },
}

_UNIT_ALIASES = {
    "kgs": "kg",
    "kilogram": "kg",
    "kilograms": "kg",
    "lbs": "lb",
    "pound": "lb",
    "pounds": "lb",
    "grams": "g",
    "gram": "g",
    "l": "l",
    "liter": "l",
    "liters": "l",
    "litre": "l",
    "litres": "l",
    "ml": "ml",
    "milliliter": "ml",
    "milliliters": "ml",
    "millilitre": "ml",
    "millilitres": "ml",
    "%": "%",
    "percent": "%",
    "percentage": "%",
    "kg/m2": "kg/m2",
    "kg/m²": "kg/m2",
}

_NUMBER_RE = re.compile(r"^\s*([+-]?\d+(?:[.,]\d+)?)\s*(.*?)\s*$")


class InBodyImageError(ValueError):
    """Invalid/unsupported image upload (mapped to an HTTP error)."""

    def __init__(self, message: str, *, status_code: int = 422):
        super().__init__(message)
        self.status_code = status_code


class InBodyConfirmationError(ValueError):
    """Invalid InBody confirmation request (mapped to an HTTP error)."""

    def __init__(self, message: str, *, status_code: int = 422):
        super().__init__(message)
        self.status_code = status_code


# --------------------------------------------------------------------------
# Image preflight (deterministic; no external imaging dependency)
# --------------------------------------------------------------------------


def _png_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise InBodyImageError(
            "Image bytes do not match the declared PNG format."
        )
    if data[12:16] != b"IHDR":
        raise InBodyImageError("PNG image is missing its IHDR header.")
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    return width, height


def _jpeg_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        raise InBodyImageError(
            "Image bytes do not match the declared JPEG format."
        )
    sof_markers = {
        0xC0,
        0xC1,
        0xC2,
        0xC3,
        0xC5,
        0xC6,
        0xC7,
        0xC9,
        0xCA,
        0xCB,
        0xCD,
        0xCE,
        0xCF,
    }
    i = 2
    n = len(data)
    while i + 1 < n:
        if data[i] != 0xFF:
            i += 1
            continue
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            break
        marker = data[i]
        i += 1
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            continue
        if marker == 0xDA:  # start of scan data: no SOF after this
            break
        if i + 2 > n:
            break
        segment_length = int.from_bytes(data[i : i + 2], "big")
        if segment_length < 2 or i + segment_length > n:
            break
        if marker in sof_markers:
            if i + 7 > n:
                break
            height = int.from_bytes(data[i + 3 : i + 5], "big")
            width = int.from_bytes(data[i + 5 : i + 7], "big")
            return width, height
        i += segment_length
    raise InBodyImageError(
        "Could not read JPEG dimensions; upload a clear, unmodified JPEG."
    )


def inspect_image(data_base64: str, mime_type: str) -> tuple[bytes, dict[str, Any]]:
    """Decode and preflight an uploaded report image.

    Returns ``(raw_bytes, quality)`` where ``quality`` matches
    ``InBodyQuality``. Invalid bytes/mime/oversize raise
    ``InBodyImageError`` (422/413). Image bytes are held only in memory.
    """
    if mime_type not in ALLOWED_MIME_TYPES:
        raise InBodyImageError(
            f"Unsupported image type {mime_type!r}; supported: JPEG, PNG."
        )
    payload = (data_base64 or "").strip()
    if not payload:
        raise InBodyImageError("Image data is empty.")
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise InBodyImageError("Image data is not valid base64.") from exc
    if not raw:
        raise InBodyImageError("Image data is empty.")
    if len(raw) > MAX_IMAGE_BYTES:
        raise InBodyImageError(
            f"Image exceeds the {MAX_IMAGE_BYTES // (1024 * 1024)} MB limit.",
            status_code=413,
        )
    if mime_type == "image/png":
        width, height = _png_dimensions(raw)
    else:
        width, height = _jpeg_dimensions(raw)

    issues: list[str] = []
    if width <= 0 or height <= 0:
        raise InBodyImageError("Image has invalid dimensions.")
    pixels = width * height
    if (
        width < MIN_DIMENSION
        or height < MIN_DIMENSION
        or pixels < MIN_PIXELS
    ):
        issues.append("resolution_too_low")
    if (
        width > MAX_DIMENSION
        or height > MAX_DIMENSION
        or pixels > MAX_PIXELS
    ):
        issues.append("resolution_too_high")
    aspect = width / height
    if aspect < MIN_ASPECT or aspect > MAX_ASPECT:
        issues.append("unusual_aspect_ratio")

    quality = InBodyQuality(
        passed=not issues,
        width=width,
        height=height,
        image_bytes=len(raw),
        image_sha256=hashlib.sha256(raw).hexdigest(),
        mime_type=mime_type,
        issues=issues,
    )
    return raw, quality.model_dump()


def quality_issue_notes(issues: list[str]) -> list[str]:
    mapping = {
        "resolution_too_low": (
            "Image resolution is too low to read report values reliably; "
            "upload a larger photo where text is sharp."
        ),
        "resolution_too_high": (
            "Image dimensions are unusually large; upload a smaller copy "
            "where text is still readable."
        ),
        "unusual_aspect_ratio": (
            "Image aspect ratio is unusual for a report photo; capture the "
            "full report straight-on without extreme cropping."
        ),
    }
    return [mapping.get(issue, f"Image quality issue: {issue}") for issue in issues]


# --------------------------------------------------------------------------
# Extraction normalization
# --------------------------------------------------------------------------


def extraction_json_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "summary": {"type": "string"},
            "quality_flags": {
                "type": "array",
                "items": {"type": "string", "enum": list(QUALITY_FLAGS)},
            },
            "fields": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "field": {
                            "type": "string",
                            "enum": list(SUPPORTED_FIELDS),
                        },
                        "region": {"type": "string"},
                        "label": {"type": "string"},
                        "raw_value": {"type": "string"},
                        "raw_unit": {"type": "string"},
                        "confidence": {"type": "number"},
                    },
                    "required": [
                        "field",
                        "label",
                        "raw_value",
                        "confidence",
                    ],
                },
            },
        },
        "required": ["summary", "fields"],
    }


def _normalize_unit(unit: str) -> str:
    return _UNIT_ALIASES.get(unit.strip().lower(), unit.strip().lower())


def _normalize_region(region: Any) -> str | None:
    if region is None:
        return None
    cleaned = re.sub(r"[\s-]+", "_", str(region).strip().lower())
    return cleaned or None


def _normalize_date(raw: str) -> tuple[str | None, list[str]]:
    text = raw.strip()
    if len(text) >= 10:
        candidate = text[:10]
        try:
            parsed = date.fromisoformat(candidate)
            return parsed.isoformat(), []
        except ValueError:
            pass
    return None, ["unrecognized_date_format"]


def _parse_number(raw: str) -> tuple[float | None, str]:
    match = _NUMBER_RE.match(raw)
    if not match:
        return None, ""
    number_text, trailing = match.group(1), match.group(2).strip()
    try:
        return float(number_text.replace(",", ".")), trailing
    except ValueError:
        return None, ""


def _normalize_raw(
    field_name: str, raw_value: str, raw_unit: str, region: str | None
) -> tuple[float | str | None, str | None, list[str]]:
    raw = raw_value.strip()
    if field_name == "report_date":
        normalized, notes = _normalize_date(raw)
        return normalized, None, notes
    if field_name == "device_model":
        return raw[:120], None, []
    if field_name == "other_printed_metric":
        value, trailing = _parse_number(raw)
        if value is None:
            return None, None, ["unparseable_value"]
        unit = _normalize_unit(raw_unit or trailing) or None
        return value, unit, []

    spec = _METRICS.get(field_name)
    if spec is None:
        return None, None, ["unsupported_field"]
    notes: list[str] = []
    if spec.get("requires_region") and region not in SEGMENTS:
        notes.append("missing_or_invalid_region")
    value, trailing = _parse_number(raw)
    if value is None:
        return None, spec["unit"], notes + ["unparseable_value"]
    unit_text = (raw_unit or trailing).strip()
    if raw_unit and trailing:
        if _normalize_unit(trailing) != _normalize_unit(raw_unit):
            notes.append("conflicting_units")
            return None, spec["unit"], notes
    unit = _normalize_unit(unit_text) if unit_text else spec["unit"]
    factor = spec["factors"].get(unit)
    if factor is None:
        notes.append(f"unsupported_unit:{unit or 'none'}")
        return None, spec["unit"], notes
    normalized = round(value * factor, 2)
    low, high = spec["range"]
    if not (low <= normalized <= high):
        notes.append("value_out_of_plausible_range")
    return normalized, spec["unit"], notes


def normalize_confidence(value: Any) -> float:
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        return 0.0
    if confidence != confidence:  # NaN
        return 0.0
    return round(min(1.0, max(0.0, confidence)), 4)


def normalize_extracted_fields(
    items: Any,
    quality_flags: list[str] | None = None,
) -> tuple[list[InBodyExtractedField], list[str]]:
    """Turn model-proposed raw fields into validated candidate fields.

    Returns ``(fields, notes)`` where ``notes`` describes ignored or
    malformed model rows for disclosure in limitations.
    """
    flags = [f for f in (quality_flags or []) if f in QUALITY_FLAGS]
    severe = [f for f in flags if f in SEVERE_QUALITY_FLAGS]
    fields: list[InBodyExtractedField] = []
    notes: list[str] = []
    if not isinstance(items, list):
        return fields, ["Extraction output did not contain a field list."]

    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            notes.append(f"Extraction row {idx + 1} was not an object and was ignored.")
            continue
        field_name = str(item.get("field") or "").strip().lower()
        if field_name not in SUPPORTED_FIELDS:
            notes.append(
                f"Unsupported extracted field {field_name!r} was ignored."
            )
            continue
        label = str(item.get("label") or "").strip()[:120] or field_name
        raw_value = str(item.get("raw_value") or "").strip()[:120]
        raw_unit = str(item.get("raw_unit") or "").strip()[:40]
        if not raw_value:
            notes.append(f"Field {label!r} had no raw value and was skipped.")
            continue
        region = _normalize_region(item.get("region"))
        confidence = normalize_confidence(item.get("confidence"))
        normalized_value, normalized_unit, field_notes = _normalize_raw(
            field_name, raw_value, raw_unit, region
        )
        if confidence <= 0:
            field_notes.append("missing_confidence")
        elif confidence < CONFIDENCE_THRESHOLD:
            field_notes.append("low_confidence")
        for flag in severe:
            field_notes.append(f"image_quality_flag:{flag}")
        status = "uncertain" if field_notes else "extracted"
        field = InBodyExtractedField(
            field=field_name,  # type: ignore[arg-type]
            region=region,
            label=label,
            raw_value=raw_value,
            raw_unit=raw_unit,
            normalized_value=normalized_value,
            normalized_unit=normalized_unit,
            confidence=confidence,
            status=status,
            notes=field_notes,
        )
        field.field_id = compute_field_id(field)
        fields.append(field)

    fields.sort(
        key=lambda f: (
            f.field,
            f.region or "",
            f.label.lower(),
            f.raw_value,
            f.field_id,
        )
    )
    return fields, notes


def _field_hash_payload(field: InBodyExtractedField) -> dict[str, Any]:
    return {
        "field": field.field,
        "region": field.region,
        "label": field.label,
        "raw_value": field.raw_value,
        "raw_unit": field.raw_unit,
        "confidence": field.confidence,
    }


def compute_field_id(field: InBodyExtractedField) -> str:
    canonical = json.dumps(
        _field_hash_payload(field),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return "fld_" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def compute_draft_id(draft: InBodyReportDraft) -> str:
    payload = {
        "image_sha256": draft.image_sha256,
        "image_mime": draft.image_mime,
        "quality_flags": sorted(draft.quality_flags),
        "fields": [
            {
                **_field_hash_payload(field),
                "field_id": field.field_id,
                "normalized_value": field.normalized_value,
                "normalized_unit": field.normalized_unit,
                "status": field.status,
                "notes": list(field.notes),
            }
            for field in draft.fields
        ],
    }
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return "inb_" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def build_draft(
    *,
    quality: dict[str, Any],
    quality_flags: list[str] | None,
    fields: list[InBodyExtractedField],
    extraction_provider: str | None = None,
    extraction_model: str | None = None,
) -> InBodyReportDraft:
    clean_flags = [f for f in (quality_flags or []) if f in QUALITY_FLAGS]
    draft = InBodyReportDraft(
        image_sha256=str(quality.get("image_sha256") or ""),
        image_mime=str(quality.get("mime_type") or ""),
        quality=InBodyQuality(**quality),
        quality_flags=clean_flags,
        fields=fields,
        extraction_provider=extraction_provider,
        extraction_model=extraction_model,
    )
    draft.draft_id = compute_draft_id(draft)
    return draft


# --------------------------------------------------------------------------
# Stateless confirmation -> backend-ready payload
# --------------------------------------------------------------------------


def build_report_confirmation(
    request: InBodyConfirmationRequest,
) -> dict[str, Any]:
    """Validate a draft + selected field ids/corrections statelessly.

    Returns a dict consumed by ``InBodyConfirmationResponse``. Raises
    ``InBodyConfirmationError`` (422) on unknown/tampered/duplicate ids or
    invalid corrections. Never persists anything.
    """
    draft = request.draft
    by_id: dict[str, InBodyExtractedField] = {}
    for idx, field in enumerate(draft.fields):
        expected_id = compute_field_id(field)
        if not field.field_id or field.field_id != expected_id:
            raise InBodyConfirmationError(
                f"Draft field {idx + 1} ({field.field}) failed the integrity "
                "check; re-run the analysis before confirming."
            )
        if field.field_id in by_id:
            raise InBodyConfirmationError(
                f"Draft contains duplicate field id {field.field_id!r}."
            )
        by_id[field.field_id] = field
    expected_draft_id = compute_draft_id(draft)
    if not draft.draft_id or draft.draft_id != expected_draft_id:
        raise InBodyConfirmationError(
            "Draft id failed the integrity check; re-run the analysis "
            "before confirming."
        )

    selected = [item.strip() for item in request.selected_field_ids]
    if not selected:
        raise InBodyConfirmationError("At least one field id must be selected.")
    if len(selected) != len(set(selected)):
        raise InBodyConfirmationError(
            "selected_field_ids contains duplicate field ids."
        )
    unknown = [item for item in selected if item not in by_id]
    if unknown:
        raise InBodyConfirmationError(
            "Selected field id(s) are not part of this draft: "
            + ", ".join(unknown)
        )

    corrections: dict[str, InBodyCorrection] = {}
    for correction in request.corrections:
        fid = correction.field_id.strip()
        if fid in corrections:
            raise InBodyConfirmationError(
                f"Duplicate correction for field id {fid!r}."
            )
        if fid not in by_id:
            raise InBodyConfirmationError(
                f"Correction refers to unknown field id {fid!r}."
            )
        if fid not in selected:
            raise InBodyConfirmationError(
                f"Correction refers to unselected field id {fid!r}."
            )
        corrections[fid] = correction

    confirmed: list[InBodyExtractedField] = []
    for fid in selected:
        original = by_id[fid]
        correction = corrections.get(fid)
        if correction is not None:
            raw_value = correction.raw_value.strip()
            raw_unit = correction.raw_unit.strip()
            if not raw_value:
                raise InBodyConfirmationError(
                    f"Correction for field {original.field!r} is empty."
                )
            normalized_value, normalized_unit, notes = _normalize_raw(
                original.field,
                raw_value,
                raw_unit,
                original.region,
            )
            blocking = [
                note
                for note in notes
                if note != "value_out_of_plausible_range"
            ]
            if blocking or normalized_value is None:
                raise InBodyConfirmationError(
                    f"Correction for field {original.field!r} is not valid: "
                    + (", ".join(notes) or "unparseable value")
                )
            if "value_out_of_plausible_range" in notes:
                raise InBodyConfirmationError(
                    f"Correction for field {original.field!r} is outside the "
                    "plausible range; check the value and unit."
                )
            updated_notes = list(original.notes)
            updated_notes.append(
                f"original_extracted:{original.raw_value} {original.raw_unit}".strip()
            )
            updated_notes.append("user_corrected")
            field = original.model_copy(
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
            # Keep the stable draft field id as identity; original raw value
            # is preserved in notes for audit.
        else:
            if original.normalized_value is None:
                raise InBodyConfirmationError(
                    f"Field {original.field!r} has no valid normalized value; "
                    "correct it or leave it unselected before confirming."
                )
            if original.field in _METRICS:
                spec = _METRICS[original.field]
                low, high = spec["range"]
                value = original.normalized_value
                if (
                    isinstance(value, (int, float))
                    and not (low <= float(value) <= high)
                ):
                    raise InBodyConfirmationError(
                        f"Field {original.field!r} is outside the plausible "
                        "range; provide a correction or leave it unselected."
                    )
            field = original.model_copy(
                update={
                    "user_confirmed": True,
                    "user_corrected": False,
                }
            )
        confirmed.append(field)

    report_date = next(
        (
            str(f.normalized_value)
            for f in confirmed
            if f.field == "report_date" and isinstance(f.normalized_value, str)
        ),
        None,
    )
    device_model = next(
        (
            str(f.normalized_value)
            for f in confirmed
            if f.field == "device_model" and isinstance(f.normalized_value, str)
        ),
        None,
    )

    uncertain_confirmed = [
        f.field for f in confirmed if f.status == "uncertain"
    ]
    limitations = [
        "Confirmation is stateless: nothing has been saved, persisted, or "
        "sent to FormaBackend. The app must send execution_payload to the "
        "backend, which owns authorization and storage.",
        "The original image bytes are not included in this payload; only "
        "the SHA-256 digest is preserved for provenance. Image retention "
        "and deletion remain explicit product/backend policy.",
        "Body-composition devices provide estimates, not diagnoses; "
        "hydration, food, exercise, and measurement conditions can shift "
        "readings. This is not medical advice.",
    ]
    if uncertain_confirmed:
        limitations.append(
            "Confirmed field(s) still marked uncertain from extraction: "
            + ", ".join(uncertain_confirmed)
            + ". Review them before relying on the saved report."
        )
    if report_date is None:
        limitations.append(
            "No confirmed report date was included; dated comparisons need "
            "a confirmed report date."
        )

    observations = [
        f"{f.label}: {_format_value(f)} "
        f"({'uncertain' if f.status == 'uncertain' else 'extracted'}"
        + (", user-corrected" if f.user_corrected else "")
        + ")."
        for f in confirmed
    ]
    return {
        "summary": (
            f"Confirmed {len(confirmed)} field(s) for saving; nothing has "
            "been saved yet."
        ),
        "observations": observations,
        "recommendations": [
            "Send execution_payload to FormaBackend's InBody report "
            "endpoint only after the user confirms the save action."
        ],
        "limitations": limitations,
        "source_record_ids": [draft.image_sha256] if draft.image_sha256 else [],
        "selected_field_ids": selected,
        "confirmed_fields": confirmed,
        "execution_payload": {
            "action": "save_inbody_report",
            "image_sha256": draft.image_sha256,
            "report_date": report_date,
            "device_model": device_model,
            "fields": confirmed,
            "user_confirmed": True,
            "image_data_included": False,
        },
    }


def _format_value(field: InBodyExtractedField) -> str:
    value = field.normalized_value
    if value is None:
        return f"{field.raw_value} {field.raw_unit}".strip()
    unit = field.normalized_unit or ""
    return f"{value} {unit}".strip()


# --------------------------------------------------------------------------
# Deterministic comparison of confirmed reports
# --------------------------------------------------------------------------


def _report_date(raw: str) -> date | None:
    text = str(raw).strip()
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def compare_confirmed_reports(
    reports: list[ConfirmedInBodyReport],
) -> dict[str, Any]:
    """Compare equivalent metrics across confirmed dated reports.

    Only fields flagged ``user_confirmed`` with a normalized numeric value
    and unit are compared; rows that cannot be compared safely are listed
    in ``skipped`` rather than coerced.
    """
    limitations = [
        "Only user-confirmed fields with compatible normalized units and "
        "distinct report dates are compared; unconfirmed, mismatched, or "
        "same-date rows are skipped and listed in facts.skipped.",
        "Body-composition devices provide estimates; different devices, "
        "hydration, food intake, exercise, and measurement timing can "
        "affect readings. This comparison is not medical advice or a "
        "diagnosis.",
        "Comparison is stateless: reports were supplied by the caller and "
        "nothing is stored or modified by this service.",
    ]
    if len(reports) < 2:
        limitations.append(
            "Only one report was supplied; no dated comparison could be "
            "computed."
        )

    report_rows: list[dict[str, Any]] = []
    grouped: dict[tuple[str, str, str], list[tuple[date, str, float]]] = {}
    skipped: list[dict[str, Any]] = []
    invalid_dates = 0

    for idx, report in enumerate(reports):
        parsed_date = _report_date(report.report_date)
        label = report.id or f"report#{idx + 1}"
        if parsed_date is None:
            invalid_dates += 1
            skipped.append(
                {
                    "report": label,
                    "field": "*",
                    "reason": "invalid_report_date",
                }
            )
            continue
        report_rows.append(
            {
                "id": report.id,
                "report_date": parsed_date.isoformat(),
                "device_model": report.device_model,
                "field_count": len(report.fields),
            }
        )
        for field in report.fields:
            if not field.user_confirmed:
                skipped.append(
                    {
                        "report": label,
                        "field": field.field,
                        "region": field.region,
                        "reason": "not_user_confirmed",
                    }
                )
                continue
            value = field.normalized_value
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                skipped.append(
                    {
                        "report": label,
                        "field": field.field,
                        "region": field.region,
                        "reason": "not_numeric",
                    }
                )
                continue
            if field.field in ("report_date", "device_model"):
                continue
            unit = field.normalized_unit or ""
            key = (field.field, field.region or "", unit)
            grouped.setdefault(key, []).append(
                (parsed_date, label, float(value))
            )

    metrics: dict[str, dict[str, Any]] = {}
    for (field_name, region, unit), readings in sorted(grouped.items()):
        unique_dates = sorted({reading[0] for reading in readings})
        metric_key = f"{field_name}:{region or 'overall'}"
        if len(unique_dates) < 2:
            skipped.append(
                {
                    "field": field_name,
                    "region": region or None,
                    "unit": unit,
                    "reason": "no_distinct_dates",
                }
            )
            continue
        ordered = sorted(readings, key=lambda r: (r[0], r[1], r[2]))
        earlier = ordered[0]
        latest = ordered[-1]
        delta = round(latest[2] - earlier[2], 2)
        delta_pct = (
            round(delta / earlier[2] * 100.0, 1) if earlier[2] != 0 else None
        )
        metrics[metric_key] = {
            "field": field_name,
            "region": region or None,
            "unit": unit,
            "earlier_date": earlier[0].isoformat(),
            "earlier_value": earlier[2],
            "latest_date": latest[0].isoformat(),
            "latest_value": latest[2],
            "delta": delta,
            "delta_pct": delta_pct,
            "readings": len(readings),
        }

    if invalid_dates:
        limitations.append(
            f"{invalid_dates} report(s) had an invalid or missing report date "
            "and were skipped."
        )
    device_models = sorted(
        {r["device_model"] for r in report_rows if r.get("device_model")}
    )
    if len(device_models) > 1:
        limitations.append(
            "Reports came from different device models ("
            + ", ".join(device_models)
            + "); compare trends cautiously."
        )

    observations: list[str] = []
    for metric in metrics.values():
        change = (
            f"{metric['delta']:+.2f} {metric['unit']}".strip()
            if metric["unit"]
            else f"{metric['delta']:+.2f}"
        )
        pct = (
            f" ({metric['delta_pct']:+.1f}%)"
            if metric["delta_pct"] is not None
            else ""
        )
        name = metric["field"] + (
            f"[{metric['region']}]" if metric.get("region") else ""
        )
        observations.append(
            f"{name}: {metric['earlier_value']} -> "
            f"{metric['latest_value']} {metric['unit']} "
            f"from {metric['earlier_date']} to {metric['latest_date']} "
            f"(change {change}{pct})."
        )

    if len(reports) < 2:
        summary = (
            "Only one confirmed report was supplied, so no dated comparison "
            "was computed."
        )
    elif not metrics:
        summary = (
            f"Compared {len(report_rows)} confirmed report(s), but no "
            "equivalent metric had readings on distinct dates."
        )
    else:
        summary = (
            f"Compared {len(report_rows)} confirmed report(s) across "
            f"{len(metrics)} equivalent metric(s)."
        )

    return {
        "summary": summary,
        "observations": observations,
        "recommendations": [
            "Treat device readings as estimates and track trends under "
            "similar conditions; discuss persistent changes or concerns "
            "with a qualified professional."
        ]
        if metrics
        else [],
        "limitations": limitations,
        "source_record_ids": [
            report.id for report in reports if report.id
        ],
        "facts": {
            "report_count": len(reports),
            "report_dates": [r["report_date"] for r in report_rows],
            "reports": report_rows,
            "metric_count": len(metrics),
            "metrics": metrics,
            "skipped": skipped,
            "device_models": device_models,
        },
    }
