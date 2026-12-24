"""JSON parsing, semantic validation and deterministic quality assessment.

Malformed detections are never silently discarded: they are kept with
`box_valid=False` / flags, and the result is marked NEEDS_REVIEW.
No coordinates or OCR values are ever fabricated.
"""
from __future__ import annotations

import json
import re
import statistics
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from .config import Settings
from .coordinates import ai_to_pixels, center, iou, validate_ai_box
from .exceptions import ResponseParseError
from .schemas import (
    OBSERVATION_STATUSES,
    ROW_STATES,
    DeviceRecord,
    Issue,
    Observation,
    PerceptionResult,
    ProcessingStatus,
    Provenance,
    ProviderDevice,
    ProviderObservation,
    RowStates,
)

MAX_TEXT_LEN = 64
MAX_MODEL_ISSUES = 20
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_PLACEHOLDERS = {"null", "none", "n/a", "na", "unknown", "unreadable", "?", "-"}

INFO_FLAGS = {
    "box_clamped",
    "status_corrected_null_id",
    "status_text_conflict",
    "id_placeholder",
    "json_extracted_from_text",
    "verification_resolved",
    "verification_confirmed",
}

ISSUE_MESSAGES: dict[str, str] = {
    "device_not_detected": "No target device was detected.",
    "device_malformed": "Device record in the response is malformed.",
    "device_name_unreadable": "Device name/type could not be read.",
    "device_id_not_found": "No device ID label was reported.",
    "multiple_devices": "More than one device is visible; the target may be ambiguous.",
    "model_reported_issue": "The model reported an issue.",
    "duplicate_detection": "Heavily overlapping detections (possible duplicate).",
    "overlaps_device_id": "Ferrule box overlaps the device ID label.",
    "row_assignment_suspect": "Upper/lower assignment is spatially inconsistent.",
    "row_empty_unconfirmed": "Row has no detections and was not confirmed empty.",
    "row_not_visible": "Row is not visible in the image.",
    "row_partial": "Row is only partially visible.",
    "row_state_conflict": "Reported row state contradicts the detections.",
    "unassigned_observation": "Ferrule could not be assigned to the upper or lower row.",
    "observation_unreadable": "Text is unreadable.",
    "observation_ambiguous": "Observation is ambiguous.",
    "observation_occluded": "Observation is occluded.",
    "verification_conflict": "Primary and verification readings conflict.",
    "verification_failed": "Targeted verification request failed.",
    "verification_not_possible_no_box": "Cannot verify: no valid bounding box.",
    "box_missing": "Bounding box missing.",
    "box_wrong_length": "Bounding box does not have 4 values.",
    "box_non_numeric": "Bounding box contains non-numeric values.",
    "box_out_of_range": "Bounding box outside the 0-1000 range.",
    "box_inverted_or_empty": "Bounding box min/max are inverted or zero-area.",
    "box_clamped": "Bounding box slightly outside range; clamped.",
    "schema_violation": "Record does not match the response schema.",
    "malformed_record": "Record is not a JSON object.",
    "status_invalid": "Unknown status value; treated as ambiguous.",
    "id_invalid_type": "ID has an invalid type; treated as unreadable.",
    "id_coerced": "Numeric ID converted to text; leading zeros may be lost.",
    "id_too_long": "ID text unusually long; possibly not a label.",
    "non_ascii_text": "ID contains non-ASCII characters (e.g. typographic dashes).",
    "response_truncated": "Model response was truncated.",
    "upper_missing": "Response lacks the 'upper' list.",
    "lower_missing": "Response lacks the 'lower' list.",
    "upper_malformed": "'upper' is not a list.",
    "lower_malformed": "'lower' is not a list.",
    "unassigned_malformed": "'unassigned' is not a list.",
    "issues_malformed": "'issues' is not a list.",
}


def flag_severity(code: str) -> str:
    return "info" if code in INFO_FLAGS else "review"


# --------------------------------------------------------------------------
# JSON parsing
# --------------------------------------------------------------------------
def parse_model_json(text: str) -> tuple[dict[str, Any], list[str]]:
    """Parse the model's JSON text. Raises ResponseParseError if not a JSON object."""
    flags: list[str] = []
    if text is None or not str(text).strip():
        raise ResponseParseError("Empty model response")
    cleaned = _FENCE.sub("", str(text).strip()).strip()
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = value
        return result

    def reject_constant(value):
        raise ValueError("Non-finite JSON value")

    def parse(value):
        return json.loads(value, object_pairs_hook=unique, parse_constant=reject_constant)

    try:
        data = parse(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start < 0 or end <= start:
            raise ResponseParseError("Model response is not valid JSON") from None
        try:
            data = parse(cleaned[start : end + 1])
        except (ValueError, RecursionError):
            raise ResponseParseError("Model response is not valid JSON") from None
        flags.append("json_extracted_from_text")
    except (ValueError, RecursionError):
        raise ResponseParseError("Model response contains invalid JSON values") from None
    if not isinstance(data, dict):
        raise ResponseParseError("Model response JSON is not an object")
    return data, flags


# --------------------------------------------------------------------------
# Field cleaning
# --------------------------------------------------------------------------
def clean_text(value: Any) -> tuple[str | None, list[str]]:
    """Return the text exactly as reported (outer whitespace removed) and flags."""
    if value is None:
        return None, []
    if isinstance(value, bool):
        return None, ["id_invalid_type"]
    if isinstance(value, (int, float)):
        return str(value), ["id_coerced"]
    if not isinstance(value, str):
        return None, ["id_invalid_type"]
    text = value.strip()
    if not text:
        return None, []
    if text.lower() in _PLACEHOLDERS:
        return None, ["id_placeholder"]
    flags: list[str] = []
    if len(text) > MAX_TEXT_LEN:
        flags.append("id_too_long")
        text = text[: MAX_TEXT_LEN * 2]
    if not text.isascii():
        flags.append("non_ascii_text")
    return text, flags


def clean_status(value: Any) -> tuple[str, list[str]]:
    if value is None:
        return "ambiguous", ["status_missing"]
    if isinstance(value, str) and value.strip().lower() in OBSERVATION_STATUSES:
        return value.strip().lower(), []
    return "ambiguous", ["status_invalid"]


def _raw_box(value: Any) -> list | None:
    if isinstance(value, (list, tuple)) and len(value) <= 8:
        return [v if isinstance(v, (int, float, str)) and not isinstance(v, bool) else str(v) for v in value]
    return None


def _reconcile(text: str | None, status: str, flags: list[str]) -> str:
    if status == "ok" and text is None:
        flags.append("status_corrected_null_id")
        return "unreadable"
    if status == "unreadable" and text is not None:
        flags.append("status_text_conflict")
        return "ambiguous"
    return status


def build_observation(raw: Any, *, kind: str, row: str | None, width: int, height: int, tolerance: float) -> Observation:
    if not isinstance(raw, dict):
        return Observation(obs_id="TMP", kind=kind, row=row, status="ambiguous", extraction_flags=["malformed_record"],
                           provenance=Provenance(primary_status="ambiguous"))
    flags: list[str] = []
    try:
        ProviderObservation.model_validate(raw)
    except ValidationError:
        flags.append("schema_violation")
    text, tflags = clean_text(raw.get("id"))
    status, sflags = clean_status(raw.get("status"))
    flags += tflags + sflags
    status = _reconcile(text, status, flags)
    box_yx, bflags = validate_ai_box(raw.get("box"), tolerance)
    flags += bflags
    return Observation(
        obs_id="TMP",
        kind=kind,
        row=row,
        text=text,
        status=status,
        box_px=ai_to_pixels(box_yx, width, height) if box_yx else None,
        box_ai=[round(v, 3) for v in box_yx] if box_yx else None,
        raw_box=_raw_box(raw.get("box")),
        box_valid=box_yx is not None,
        extraction_flags=sorted(set(flags), key=flags.index),
        provenance=Provenance(primary_text=text, primary_status=status),
    )


@dataclass
class Extraction:
    device: DeviceRecord | None = None
    device_id: Observation | None = None
    upper: list[Observation] = field(default_factory=list)
    lower: list[Observation] = field(default_factory=list)
    unassigned: list[Observation] = field(default_factory=list)
    rows: RowStates = field(default_factory=RowStates)
    devices_reported: int | None = None
    model_issues: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)


def build_extraction(data: dict[str, Any], width: int, height: int, settings: Settings) -> Extraction:
    """Convert the parsed provider JSON into validated observations (pixel coordinates)."""
    if not any(k in data for k in ("device", "upper", "lower", "unassigned")):
        raise ResponseParseError("Model response does not match the expected structure")
    tol = settings.coord_tolerance
    ex = Extraction()

    dev_raw = data.get("device")
    if dev_raw is None:
        ex.flags.append("device_not_detected")
    elif not isinstance(dev_raw, dict):
        ex.flags.append("device_malformed")
    else:
        dflags: list[str] = []
        try:
            ProviderDevice.model_validate(dev_raw)
        except ValidationError:
            dflags.append("schema_violation")
        status, sflags = clean_status(dev_raw.get("status"))
        box_yx, bflags = validate_ai_box(dev_raw.get("box"), tol)
        dflags += sflags + bflags
        ex.device = DeviceRecord(
            name=None,
            status=status,
            box_px=ai_to_pixels(box_yx, width, height) if box_yx else None,
            box_ai=[round(v, 3) for v in box_yx] if box_yx else None,
            raw_box=_raw_box(dev_raw.get("box")),
            box_valid=box_yx is not None,
            extraction_flags=dflags,
        )
        id_text, _ = clean_text(dev_raw.get("id"))
        if id_text is not None or dev_raw.get("id_box") is not None:
            raw_id = {"id": dev_raw.get("id"), "box": dev_raw.get("id_box"),
                      "status": "ok" if id_text is not None else "unreadable"}
            obs = build_observation(raw_id, kind="device_id", row=None, width=width, height=height, tolerance=tol)
            obs.obs_id = "DEVICE_ID"
            ex.device_id = obs

    for key in ("upper", "lower", "unassigned"):
        value = data.get(key)
        if value is None:
            ex.flags.append(f"{key}_missing")
            continue
        if not isinstance(value, list):
            ex.flags.append(f"{key}_malformed")
            continue
        if len(value) > 128:
            raise ResponseParseError("The response exceeds the supported observation limit.")
        observations = [
            build_observation(item, kind="ferrule", row=key, width=width, height=height, tolerance=tol)
            for item in value
        ]
        setattr(ex, key, observations)

    rows = data.get("rows")
    if isinstance(rows, dict):
        states = {}
        for key in ("upper", "lower"):
            v = rows.get(key)
            if isinstance(v, str) and v.strip().lower() in ROW_STATES:
                states[key] = v.strip().lower()
            elif v is not None:
                ex.flags.append("row_state_invalid")
        ex.rows = RowStates(**states)
    elif rows is not None:
        ex.flags.append("row_state_invalid")

    devices = data.get("devices")
    if isinstance(devices, int) and not isinstance(devices, bool) and devices >= 0:
        ex.devices_reported = devices
    elif devices is not None:
        ex.flags.append("devices_invalid")

    issues = data.get("issues")
    if isinstance(issues, list):
        ex.model_issues = [str(i).strip()[:100] for i in issues if isinstance(i, str) and i.strip()][:MAX_MODEL_ISSUES]
    elif issues is not None:
        ex.flags.append("issues_malformed")
    return ex


def apply_extraction(result: PerceptionResult, ex: Extraction) -> None:
    result.device = ex.device
    result.device_id = ex.device_id
    result.upper, result.lower, result.unassigned = ex.upper, ex.lower, ex.unassigned
    result.rows = ex.rows
    result.devices_reported = ex.devices_reported
    result.model_issues = ex.model_issues
    for f in ex.flags:
        if f not in result.response_flags:
            result.response_flags.append(f)


# --------------------------------------------------------------------------
# Assessment (re-runnable after verification)
# --------------------------------------------------------------------------
def assess(result: PerceptionResult, settings: Settings) -> None:
    """Recompute issues, per-observation review flags and processing status."""
    if result.error is not None:
        result.status = ProcessingStatus.ERROR
        return
    issues: list[Issue] = []

    def add(code: str, severity: str, obs_id: str | None = None, message: str | None = None) -> None:
        issues.append(Issue(code=code, severity=severity, obs_id=obs_id,
                            message=message or ISSUE_MESSAGES.get(code, code)))

    for f in result.response_flags:
        add(f, flag_severity(f))

    dev = result.device
    if dev is not None:
        codes = [(f, flag_severity(f)) for f in dev.extraction_flags]
        if dev.status != "ok":
            codes.append((f"observation_{dev.status}", "review"))
        dev.issues = list(dict.fromkeys(c for c, _ in codes))
        dev.needs_review = any(s == "review" for _, s in codes)
        for c, s in dict.fromkeys(codes):
            add(c, s, dev.obs_id)
        if result.device_id is None:
            add("device_id_not_found", "review")
    if result.devices_reported is not None and result.devices_reported > 1:
        add("multiple_devices", "review")
    for m in result.model_issues:
        add("model_reported_issue", "review", message=f"Model reported: {m}")

    per_obs: dict[int, list[tuple[str, str]]] = {}
    observations = result.observations()
    for obs in observations:
        codes = [(f, flag_severity(f)) for f in obs.extraction_flags]
        if obs.status != "ok":
            codes.append((f"observation_{obs.status}", "review"))
        if obs.row == "unassigned":
            codes.append(("unassigned_observation", "review"))
        v = obs.provenance.verification
        if v is not None:
            if v.outcome == "conflict":
                codes.append(("verification_conflict", "review"))
            elif v.outcome == "failed":
                codes.append(("verification_failed", "info"))
            elif v.outcome == "skipped" and v.reason == "no_valid_box":
                codes.append(("verification_not_possible_no_box", "info"))
            elif v.outcome in ("resolved", "confirmed"):
                codes.append((f"verification_{v.outcome}", "info"))
        per_obs[id(obs)] = codes

    ferrules = [o for o in result.ferrules() if o.box_px is not None]
    for i in range(len(ferrules)):
        for j in range(i + 1, len(ferrules)):
            if iou(ferrules[i].box_px, ferrules[j].box_px) >= settings.duplicate_iou:
                per_obs[id(ferrules[i])].append(("duplicate_detection", "review"))
                per_obs[id(ferrules[j])].append(("duplicate_detection", "review"))
    did = result.device_id
    if did is not None and did.box_px is not None:
        for f in ferrules:
            if iou(f.box_px, did.box_px) >= settings.duplicate_iou:
                per_obs[id(f)].append(("overlaps_device_id", "review"))

    upper = [o for o in result.upper if o.box_px is not None]
    lower = [o for o in result.lower if o.box_px is not None]
    suspect: set[int] = set()
    if dev is not None and dev.box_px is not None:
        dcy = center(dev.box_px)[1]
        suspect |= {id(o) for o in upper if center(o.box_px)[1] > dcy}
        suspect |= {id(o) for o in lower if center(o.box_px)[1] < dcy}
    if upper and lower:
        med_lower = statistics.median(center(o.box_px)[1] for o in lower)
        med_upper = statistics.median(center(o.box_px)[1] for o in upper)
        suspect |= {id(o) for o in upper if center(o.box_px)[1] >= med_lower}
        suspect |= {id(o) for o in lower if center(o.box_px)[1] <= med_upper}
    for key in suspect:
        per_obs[key].append(("row_assignment_suspect", "review"))

    for obs in observations:
        codes = list(dict.fromkeys(per_obs[id(obs)]))
        obs.issues = list(dict.fromkeys(c for c, _ in codes))
        obs.needs_review = any(s == "review" for _, s in codes)
        for c, s in codes:
            add(c, s, obs.obs_id)

    for row in ("upper", "lower"):
        state = getattr(result.rows, row)
        items = getattr(result, row)
        if state in ("not_visible", "partial"):
            add(f"row_{state}", "review", message=f"{row}: {ISSUE_MESSAGES[f'row_{state}']}")
        if not items and state is None and f"{row}_missing" not in result.response_flags:
            add("row_empty_unconfirmed", "review", message=f"{row}: {ISSUE_MESSAGES['row_empty_unconfirmed']}")
        if (not items and state == "present") or (items and state == "empty"):
            add("row_state_conflict", "review", message=f"{row}: {ISSUE_MESSAGES['row_state_conflict']}")

    result.issues = issues
    needs_review = any(i.severity in ("review", "error") for i in issues)
    result.status = ProcessingStatus.NEEDS_REVIEW if needs_review else ProcessingStatus.COMPLETE
