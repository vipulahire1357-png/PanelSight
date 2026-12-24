"""Validate preliminary ferrule observations without assigning new parents."""
from __future__ import annotations

from .coordinates import center, iou
from .v2_schemas import IssueCode as C, V2Device, V2Observation


def assess_device_rows(device: V2Device, issue) -> None:
    for row in ("upper", "lower"):
        items = getattr(device, row)
        state = getattr(device.rows, row)
        path = device.source_path + ".rows." + row
        if state == "not_visible":
            issue(C.ROW_NOT_VISIBLE, path)
        elif state in ("partial", "uncertain"):
            issue(C.ROW_PARTIAL, path)
        if (state == "empty" and items) or (state == "present" and not items) or (state == "not_visible" and items):
            issue(C.ROW_CONFLICT, path)
    body = device.device.box_px
    if not body:
        return
    x0, y0, x1, y1 = body
    bw, bh = x1 - x0, y1 - y0
    for obs in [*device.upper, *device.lower, *device.unassigned]:
        if not obs.box_px:
            continue
        x, y = center(obs.box_px)
        path = obs.provenance.source_path
        if (obs.row == "upper" and y > (y0 + y1) / 2 or
                obs.row == "lower" and y < (y0 + y1) / 2):
            issue(C.ROW_CONFLICT, path)
        if x < x0 - bw * .5 or x > x1 + bw * .5 or y < y0 - bh or y > y1 + bh:
            issue(C.IMPLAUSIBLE_ASSOCIATION, path)


def assess_ferrules(ferrules: list[V2Observation], duplicate_iou: float, issue) -> None:
    for obs in ferrules:
        path = obs.provenance.source_path
        if obs.status in ("unreadable", "unavailable") or obs.text is None:
            issue(C.UNREADABLE_FERRULE, path)
        elif obs.status != "ok":
            issue(C.AMBIGUOUS_FERRULE, path)
        if obs.row == "unassigned" or obs.parent_device_id is None:
            issue(C.UNASSIGNED, path)
    for i, obs in enumerate(ferrules):
        if obs.box_px:
            for other in ferrules[i + 1:]:
                if other.box_px and iou(obs.box_px, other.box_px) >= duplicate_iou:
                    issue(C.DUPLICATE_DETECTION, obs.provenance.source_path)
                    issue(C.DUPLICATE_DETECTION, other.provenance.source_path)
