"""Normalize one hierarchical response without inferring missing observations."""
from __future__ import annotations

import math
from typing import Any

from .coordinates import ai_to_pixels, center, validate_ai_box
from .exceptions import ResponseParseError
from .schemas import ProcessingStatus
from .v2_devices import assess_device, assess_device_set, is_partial_device
from .v2_ferrules import assess_device_rows, assess_ferrules
from .v2_labels import assess_device_label, label_evidence
from .v2_schemas import (
    BoxEvidence, DeviceVisibility, IssueCode as C, ObservationProvenance, PerceptionV2,
    V2Device, V2Issue, V2Observation, V2Rows,
)

MAX_DEVICES = 128
MAX_OBSERVATIONS = 256
MAX_TOTAL_FERRULES_AND_UNASSIGNED = 1024


def finite_number(value):
    try:
        return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
    except OverflowError:
        return False


def process_hierarchy(data: dict[str, Any], result: PerceptionV2, width: int, height: int,
                      duplicate_iou: float, registered_device_name: str | None = None) -> None:
    """Populate result in place. Source paths retain the provider's original ordering."""
    if "devices" not in data or not isinstance(data["devices"], list):
        raise ResponseParseError("Hierarchical response must contain a devices array")
    issues = result.issues
    remaining_observations = MAX_TOTAL_FERRULES_AND_UNASSIGNED

    def issue(code, path=None, message=None, severity="review"):
        issues.append(V2Issue(code=code, message=message or code.value.replace("_", " ").capitalize(),
                              source_path=path, severity=severity))

    def enum(raw, allowed, default, path):
        if isinstance(raw, str) and raw in allowed:
            return raw
        issue(C.INVALID_FIELD, path)
        return default

    def array(raw, path, limit=MAX_OBSERVATIONS):
        if not isinstance(raw, list):
            issue(C.MISSING_FIELD if raw is None else C.INVALID_FIELD, path)
            return []
        if len(raw) > limit:
            issue(C.LIMIT_EXCEEDED, path)
        return raw[:limit]

    def box(raw, path, required=True):
        if raw is None:
            if required:
                issue(C.MISSING_BOX, path)
            return BoxEvidence()
        # The v1 converter accepts numeric strings and tolerates rounding outside the range.
        # V2 requires actual numbers and rejects out-of-range coordinates without repair.
        if (not isinstance(raw, list) or len(raw) != 4 or any(not finite_number(v) for v in raw)):
            issue(C.INVALID_BOX, path)
            safe_raw = (raw if isinstance(raw, list) and len(raw) <= 8 and
                        all(v is None or isinstance(v, str) or finite_number(v) for v in raw) else None)
            return BoxEvidence(raw_box=safe_raw)
        clean, flags = validate_ai_box(raw, tolerance=0)
        if clean is None or flags:
            issue(C.INVALID_BOX, path)
            return BoxEvidence(raw_box=raw)
        return BoxEvidence(raw_box=raw, box_ai=list(clean), box_px=ai_to_pixels(clean, width, height),
                           box_valid=True)

    def observation(raw, path, kind, row=None, assigned=True):
        if not isinstance(raw, dict):
            issue(C.MALFORMED_OBSERVATION, path)
            raw = {}
        for field in ("text", "box", "status", "candidates"):
            if field not in raw:
                issue(C.MISSING_FIELD, path, f"Missing {field}")
        text = raw.get("text")
        if text is not None and not isinstance(text, str):
            issue(C.INVALID_FIELD, path, "OCR text must be a string or null")
            text = None
        if isinstance(text, str) and not text.strip():
            text = None
        raw_status = raw.get("status")
        status = enum(raw_status, ("ok", "unreadable", "ambiguous", "occluded", "unavailable"),
                      "ambiguous", path)
        if status == "ok" and text is None:
            issue(C.INVALID_FIELD, path, "Readable status has no text")
            status = "unreadable"
        elif status in ("unreadable", "unavailable") and text is not None:
            issue(C.INVALID_FIELD, path, "OCR status conflicts with supplied text")
            status = "ambiguous"
        candidates = raw.get("candidates", [])
        if not isinstance(candidates, list) or any(not isinstance(c, str) for c in candidates):
            issue(C.INVALID_FIELD, path, "OCR candidates must be strings")
            candidates = [c for c in candidates if isinstance(c, str)] if isinstance(candidates, list) else []
        visibility = area = None
        absence = False
        if kind == "device_label":
            visibility, area, absence = label_evidence(raw, text, path, issue, enum)
            # Retain the provider's physical-surface assessment in existing issue evidence.
            # Source paths are resolved to observation IDs after parsing.
            surface = raw.get("label_surface")
            if surface in ("background", "uncertain"):
                issue(C.PROVIDER_ISSUE, path, "label_surface:" + surface, severity="info")
            elif surface not in (None, "device"):
                issue(C.INVALID_FIELD, path, "Invalid label surface")
        required_box = kind == "ferrule" or visibility == "present" or text is not None
        evidence = box(raw.get("box"), path, required_box)
        return V2Observation(
            **evidence.model_dump(), obs_id="TEMP", kind=kind, row=row,
            association=("unassigned" if not assigned else "provider_observed"),
            text=text, status=status, candidates=candidates, label_visibility=visibility,
            expected_area=area, absence_evidence=absence,
            provenance=ObservationProvenance(source_path=path, raw_text=text,
                                           raw_status=raw_status if isinstance(raw_status, str) else None),
        )

    def budgeted(raw, path):
        nonlocal remaining_observations
        values = array(raw, path)
        if len(values) > remaining_observations:
            issue(C.LIMIT_EXCEEDED, path, "Total observation limit exceeded; see raw provider evidence")
        values = values[:remaining_observations]
        remaining_observations -= len(values)
        return values

    # Some responses place a full physical device in the unassigned list.
    # Parse it through the same device validation path, retaining its source path.
    raw_devices = array(data["devices"], "devices", MAX_DEVICES)
    raw_unassigned = array(data.get("unassigned"), "unassigned")
    device_sources = [(f"devices[{i}]", raw) for i, raw in enumerate(raw_devices)]
    device_sources += [(f"unassigned[{i}]", raw) for i, raw in enumerate(raw_unassigned)
                       if isinstance(raw, dict) and raw.get("kind") == "device"]
    if len(device_sources) > MAX_DEVICES:
        issue(C.LIMIT_EXCEEDED, "devices")
        device_sources = device_sources[:MAX_DEVICES]
    devices = []
    for path, raw in device_sources:
        if not isinstance(raw, dict):
            issue(C.MALFORMED_OBSERVATION, path)
            raw = {}
        for field in ("type", "box", "fraction", "visibility", "boundary", "boundary_evidence", "label", "upper", "lower",
                      "unassigned", "rows"):
            if field not in raw:
                issue(C.MISSING_FIELD, path, f"Missing {field}")
        fraction = raw.get("fraction")
        if fraction is not None and (not finite_number(fraction) or not 0 <= fraction <= 1):
            issue(C.INVALID_FIELD, path, "Visibility fraction must be between zero and one")
            fraction = None
        vis = enum(raw.get("visibility"), ("visible", "partial", "uncertain"), "uncertain", path)
        boundary = enum(raw.get("boundary"), ("clear", "ambiguous", "uncertain"), "uncertain", path)
        dev = V2Device(
            obs_id="TEMP", device_type=enum(raw.get("type"), ("terminal_block", "mcb", "fuse", "vmr", "other", "unknown"),
                                            "unknown", path),
            registered_device_name=registered_device_name, visibility=DeviceVisibility(
                estimated_fraction=fraction, status=vis), boundary=boundary, device=box(raw.get("box"), path),
            boundary_evidence=enum(raw.get("boundary_evidence"),
                                   ("physical_structure", "separator_or_marker", "integrated_poles",
                                    "independent_holder", "uncertain"), "uncertain", path),
            device_id=observation(raw.get("label"), path + ".label", "device_label"), source_path=path,
        )
        rows = raw.get("rows")
        if not isinstance(rows, dict):
            issue(C.MISSING_FIELD if rows is None else C.INVALID_FIELD, path + ".rows")
            rows = {}
        dev.rows = V2Rows(**{r: enum(rows.get(r), ("present", "empty", "not_visible", "partial", "uncertain"),
                                    "uncertain", path + ".rows." + r) for r in ("upper", "lower")})
        for row in ("upper", "lower", "unassigned"):
            values = budgeted(raw.get(row), path + "." + row)
            setattr(dev, row, [observation(v, f"{path}.{row}[{i}]", "ferrule", row)
                               for i, v in enumerate(values)])
        devices.append(dev)

    global_obs = []
    remaining_global = [(i, raw) for i, raw in enumerate(raw_unassigned)
                        if not (isinstance(raw, dict) and raw.get("kind") == "device")]
    limited_global = budgeted([raw for _, raw in remaining_global], "unassigned")
    for (i, _), raw in zip(remaining_global, limited_global):
        path = f"unassigned[{i}]"
        if not isinstance(raw, dict):
            issue(C.MALFORMED_OBSERVATION, path)
            raw = {}
        kind = enum(raw.get("kind"), ("device_label", "ferrule"), "ferrule", path)
        row = enum(raw.get("row"), ("upper", "lower", "unassigned"), "unassigned", path)
        global_obs.append(observation(raw, path, kind, row if kind == "ferrule" else None, False))

    def spatial(item):
        b = item.box_px if isinstance(item, V2Observation) else item.device.box_px
        return (0, *center(b)) if b else (1, 0, 0)

    devices.sort(key=spatial)
    global_obs.sort(key=spatial)
    for index, dev in enumerate(devices, 1):
        dev.obs_id = f"D{index:02d}"
        dev.device_id.obs_id = dev.obs_id + "-ID"
        for row, prefix in (("upper", "U"), ("lower", "L"), ("unassigned", "X")):
            items = getattr(dev, row)
            items.sort(key=spatial)
            for n, obs in enumerate(items, 1):
                obs.obs_id = f"{dev.obs_id}-{prefix}{n:02d}"
        for obs in dev.observations():
            obs.parent_device_id = dev.obs_id
    for index, obs in enumerate(global_obs, 1):
        obs.obs_id = f"X{index:02d}"

    for dev in devices:
        assess_device(dev, issue)
        assess_device_label(dev, issue)
        assess_device_rows(dev, issue)
    assess_device_set(devices, duplicate_iou, issue)

    ferrules = [o for d in devices for o in [*d.upper, *d.lower, *d.unassigned]] + [
        o for o in global_obs if o.kind == "ferrule"]
    assess_ferrules(ferrules, duplicate_iou, issue)
    for obs in global_obs:
        if obs.kind != "ferrule":
            issue(C.UNASSIGNED, obs.provenance.source_path)

    if not devices:
        issue(C.DEVICE_NOT_DETECTED, "devices")
    for value in array(data.get("issues"), "issues", 20):
        if isinstance(value, str):
            issue(C.PROVIDER_ISSUE, "issues", value[:200])
        else:
            issue(C.INVALID_FIELD, "issues")

    # Resolve source paths after assigning IDs. Row-level issues belong to the device.
    paths = {d.source_path: d.obs_id for d in devices}
    for d in devices:
        for row in ("upper", "lower"):
            paths[d.source_path + ".rows." + row] = d.obs_id
        paths[d.source_path + ".rows"] = d.obs_id
        paths[d.source_path + ".type"] = d.obs_id
        paths[d.source_path + ".box"] = d.obs_id
        paths[d.source_path + ".visibility"] = d.obs_id
        paths[d.source_path + ".boundary"] = d.obs_id
        for row in ("upper", "lower", "unassigned"):
            paths[d.source_path + "." + row] = d.obs_id
    observations = [o for d in devices for o in d.observations()] + global_obs
    paths.update({o.provenance.source_path: o.obs_id for o in observations})
    for item in issues:
        item.obs_id = paths.get(item.source_path)
    by_id = {d.obs_id: d for d in devices}
    by_id.update({o.obs_id: o for o in observations})
    for item in issues:
        target = by_id.get(item.obs_id)
        if target is not None:
            if item.code not in target.issues:
                target.issues.append(item.code)
            target.needs_review |= item.severity == "review"
            if isinstance(target, V2Observation) and item.code == C.IMPLAUSIBLE_ASSOCIATION:
                target.association = "uncertain"
                target.candidate_parent_device_id = target.parent_device_id
                target.parent_device_id = None
    for d in devices:
        d.needs_review |= any(o.needs_review for o in d.observations())
        if is_partial_device(d, result.visibility_threshold):
            result.partial_devices.append(d)
        else:
            result.devices.append(d)
    result.unassigned = global_obs
    result.device_count = len(result.devices)
    result.status = (ProcessingStatus.NEEDS_REVIEW if any(i.severity == "review" for i in issues)
                     else ProcessingStatus.COMPLETE)
