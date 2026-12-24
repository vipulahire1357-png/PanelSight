"""Logical device grouping, visibility and duplicate assessment."""
from __future__ import annotations

from collections import Counter

from .coordinates import iou
from .v2_labels import has_visible_label
from .v2_schemas import IssueCode as C, V2Device

GROUPING_EVIDENCE = {
    "terminal_block": {"physical_structure", "separator_or_marker"},
    "mcb": {"physical_structure", "integrated_poles"},
    "fuse": {"physical_structure", "independent_holder"},
    "vmr": {"physical_structure"},
}


def assess_device(device: V2Device, issue) -> None:
    path = device.source_path
    if (device.boundary != "clear" or device.boundary_evidence == "uncertain" or
            device.device_type in GROUPING_EVIDENCE and
            device.boundary_evidence not in GROUPING_EVIDENCE[device.device_type]):
        issue(C.AMBIGUOUS_DEVICE_BOUNDARY, path)
    if device.device_type in ("unknown", "other"):
        issue(C.UNCERTAIN_DEVICE_TYPE, path, "Device type is unknown or outside the supported profiles")
    fraction = device.visibility.estimated_fraction
    if device.visibility.status == "uncertain" or fraction is None:
        issue(C.UNCERTAIN_VISIBILITY, path)
    if device.visibility.status == "visible" and fraction is not None and fraction < 1:
        issue(C.UNCERTAIN_VISIBILITY, path, "Visibility status conflicts with the estimated fraction")
        # The fraction describes the body, while labels and terminals have their own evidence.
    if fraction is None:
        device.visibility.status = "uncertain"
    if device.visibility.status == "partial" or (fraction is not None and fraction < 1):
        issue(C.PARTIAL_DEVICE, path)


def assess_device_set(devices: list[V2Device], duplicate_iou: float, issue) -> None:
    for i, device in enumerate(devices):
        for other in devices[i + 1:]:
            if (device.device.box_px and other.device.box_px and
                    iou(device.device.box_px, other.device.box_px) >= duplicate_iou):
                issue(C.AMBIGUOUS_DEVICE_BOUNDARY, device.source_path)
                issue(C.AMBIGUOUS_DEVICE_BOUNDARY, other.source_path)
    counts = Counter(d.device_id.text for d in devices if d.device_id.status == "ok" and d.device_id.text)
    for device in devices:
        if device.device_id.text and counts[device.device_id.text] > 1:
            issue(C.DUPLICATE_DEVICE_ID, device.device_id.provenance.source_path)


def is_partial_device(device: V2Device, threshold: float) -> bool:
    fraction = device.visibility.estimated_fraction
    if device.device.box_px is None and device.device_id.text is None:
        return True
    return (not has_visible_label(device.device_id) and device.visibility.status != "uncertain"
            and fraction is not None and fraction < threshold)
