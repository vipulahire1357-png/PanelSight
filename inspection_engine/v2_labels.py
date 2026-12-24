"""Device identification label evidence and assessment."""
from __future__ import annotations

from .coordinates import center
from .v2_schemas import IssueCode as C, V2Device, V2Observation


def label_evidence(raw, text, path, issue, enum):
    for field in ("visibility", "area", "absence_evidence"):
        if field not in raw:
            issue(C.MISSING_FIELD, path, f"Missing {field}")
    if "absence_evidence" in raw and not isinstance(raw["absence_evidence"], bool):
        issue(C.INVALID_FIELD, path, "Absence evidence must be boolean")
    visibility = enum(raw.get("visibility"), ("present", "absent", "not_visible", "uncertain"),
                      "uncertain", path)
    area = enum(raw.get("area"), ("visible", "partial", "not_visible", "uncertain"), "uncertain", path)
    absence = raw.get("absence_evidence") is True
    if visibility == "absent" and (area != "visible" or not absence or text is not None
                                   or raw.get("box") is not None):
        issue(C.UNCERTAIN_LABEL, path, "Absence lacks visible evidence or conflicts with a label")
        visibility = "uncertain"
    if visibility == "present" and raw.get("box") is None and text is None:
        issue(C.UNCERTAIN_LABEL, path, "Present label has no localization or text")
    if visibility in ("absent", "not_visible") and text is not None:
        issue(C.UNCERTAIN_LABEL, path, "Label visibility conflicts with supplied text")
        visibility = "uncertain"
    return visibility, area, absence


def assess_device_label(device: V2Device, issue) -> None:
    label = device.device_id
    path = label.provenance.source_path
    if label.label_visibility == "absent":
        issue(C.NO_LABEL, path)
    elif label.label_visibility == "not_visible":
        issue(C.LABEL_NOT_VISIBLE, path)
    elif label.label_visibility == "uncertain":
        issue(C.UNCERTAIN_LABEL, path)
    elif label.status == "occluded":
        issue(C.LABEL_NOT_VISIBLE, path)
    elif label.status in ("unreadable", "unavailable"):
        issue(C.UNREADABLE_LABEL, path)
    elif label.status != "ok":
        issue(C.AMBIGUOUS_LABEL, path)
    body = device.device.box_px
    if body and label.box_px:
        x0, y0, x1, y1 = body
        bw, bh = x1 - x0, y1 - y0
        x, y = center(label.box_px)
        if x < x0 - bw * .2 or x > x1 + bw * .2 or y < y0 - bh * .2 or y > y1 + bh * .2:
            issue(C.IMPLAUSIBLE_ASSOCIATION, path)


def has_visible_label(label: V2Observation) -> bool:
    return label.association == "provider_observed" and (
        label.label_visibility == "present" and label.box_valid or
        label.status == "ok" and label.text is not None
    )


def label_assessment(device: V2Device, *, partial: bool = False) -> str | None:
    """Classify label evidence without inferring absence from failed OCR."""
    label = device.device_id
    if (not partial and device.device.box_valid and device.boundary == "clear" and
            device.boundary_evidence != "uncertain" and device.device_type in GROUPED_TYPES and
            C.AMBIGUOUS_DEVICE_BOUNDARY not in device.issues and
            label.association == "provider_observed" and label.label_visibility == "absent" and
            label.expected_area == "visible" and label.absence_evidence and label.text is None and
            not label.box_valid and label.status == "unavailable" and
            C.INVALID_FIELD not in label.issues and C.IMPLAUSIBLE_ASSOCIATION not in label.issues):
        return "missing"
    if (label.label_visibility != "present" or label.status != "ok" or not label.text or
            not label.box_valid or label.association != "provider_observed"):
        return "review"
    return None


GROUPED_TYPES = {"terminal_block", "mcb", "fuse", "vmr"}
