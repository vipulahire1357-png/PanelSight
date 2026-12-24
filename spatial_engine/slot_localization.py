"""Geometric localization of ferrule observations against a terminal slot model.

Distance metric: d = |u - u_center| / ((u_max - u_min) / 2), i.e. 0 at the slot centre and
1 at the slot edge. A slot is a candidate when u lies inside its tolerance interval.
Phase 2 localizes candidates only: a slot without an observation is never declared
empty and no defect is classified here.
"""
from __future__ import annotations

from typing import Iterable, Mapping, Sequence

from .config import SlotConfig, SpatialConfig, load_spatial_config
from .engine import require_spatial_integrity
from .exceptions import IntegrityError, ReferenceMismatchError, SpatialInputError
from .geometry import DeviceFrame, center, interval_overlap, r6
from .schemas import ACCEPTED_STATUSES, FerruleAssociation, SpatialEvidence
from .slot_schemas import (
    ReferenceIdentity, SlotCandidate, SlotLocalization, SlotLocalizationResult, TerminalSlot, TerminalSlotModel,
)


def rank_slots(u: float, rel_interval: Sequence[float], slots: Iterable[TerminalSlot]) -> list[SlotCandidate]:
    out = []
    width = rel_interval[1] - rel_interval[0]
    for s in slots:
        half = (s.u_max - s.u_min) / 2.0
        overlap = interval_overlap(rel_interval[0], rel_interval[1], s.u_min, s.u_max) / width if width > 0 else 0.0
        out.append((abs(u - s.u_center) / half, s.position_index, SlotCandidate(
            slot_id=s.slot_id, normalized_distance=r6(abs(u - s.u_center) / half), overlap=r6(min(1.0, overlap)),
            inside_tolerance=s.tolerance_u_min <= u <= s.tolerance_u_max,
            verification_status=s.verification_status)))
    out.sort(key=lambda t: (t[0], t[1]))
    return [c for _, _, c in out]


def localize_ferrule(slots: list[TerminalSlot], *, reference_device_key: str, row: str,
                     ferrule_box_px: Sequence[float] | None, device_box_px: Sequence[float] | None,
                     angle_deg: float = 0.0, association: FerruleAssociation | None = None,
                     inspection_device_obs_id: str | None = None, geometry_reliability: str = "reliable",
                     cfg: SlotConfig | None = None, obs_id: str | None = None) -> SlotLocalization:
    """Localize one ferrule against one device row. Confirmation requires a verified slot, an
    accepted spatial association to the same device and row, and reliable device geometry."""
    cfg = cfg or SlotConfig()
    base = dict(obs_id=obs_id or (association.obs_id if association else None),
                reference_device_key=reference_device_key, inspection_device_obs_id=inspection_device_obs_id,
                row=row)
    if ferrule_box_px is None or device_box_px is None:
        return SlotLocalization(**base, status="invalid_geometry", geometry_reliability="unusable",
                                reasons=["missing_ferrule_or_device_box"])
    if any(s.reference_device_key != reference_device_key or s.row != row for s in slots):
        raise SpatialInputError("Slot list must belong to the requested reference device and row")
    try:
        DeviceFrame.from_box(ferrule_box_px)
        frame = DeviceFrame.from_box(device_box_px, angle_deg)
        if abs(angle_deg) > 45:
            raise ValueError("Angle exceeds supported range")
    except (TypeError, ValueError, OverflowError):
        return SlotLocalization(**base, status="invalid_geometry", geometry_reliability="unusable",
                                reasons=["invalid_ferrule_or_device_box"])
    u, _ = frame.to_rel_point(*center(ferrule_box_px))
    rel = frame.to_rel_box(ferrule_box_px)
    reliability = geometry_reliability if geometry_reliability in ("reliable", "degraded") else "unusable"
    if not slots:
        return SlotLocalization(**base, u=r6(u), status="no_slots", geometry_reliability=reliability,
                                reasons=["row_has_no_slots"])
    cands = rank_slots(u, (rel[0], rel[2]), slots)
    cands = [c.model_copy(update={"inside_tolerance": False})
             if c.normalized_distance > 1 + cfg.max_localization_distance else c for c in cands]
    by_id = {s.slot_id: s for s in slots}
    inside = [c for c in cands if c.inside_tolerance]
    common = dict(base, u=r6(u), candidates=cands, geometry_reliability=reliability)
    if not inside:
        return SlotLocalization(**common, status="outside_slots", reasons=["outside_all_slot_tolerances"])
    best = inside[0]
    margin = r6(inside[1].normalized_distance - best.normalized_distance) if len(inside) > 1 else None
    reasons = []
    if margin is not None and margin < cfg.localization_min_margin:
        reasons.append("slot_margin_too_small")
    if len(inside) > 1 and "overlapping_region" in by_id[best.slot_id].uncertainty:
        reasons.append("overlapping_slot_regions")
    if reasons:
        return SlotLocalization(**common, margin=margin, status="ambiguous", reasons=reasons)
    if (association is None or association.status not in ACCEPTED_STATUSES or association.selected_row != row
            or inspection_device_obs_id is None or association.selected_parent_device_id != inspection_device_obs_id
            or association.ferrule_box_px != list(ferrule_box_px) or base["obs_id"] != association.obs_id
            or association.relative is None or abs(association.relative.u - u) > 1e-5
            or abs(association.relative.v - frame.to_rel_point(*center(ferrule_box_px))[1]) > 1e-5):
        return SlotLocalization(**common, margin=margin, status="association_not_confirmed",
                                reasons=["spatial_association_not_accepted"])
    slot = by_id[best.slot_id]
    if slot.verification_status == "provisional":
        reasons.append("provisional_slot")
    if reliability != "reliable":
        reasons.append("degraded_device_geometry")
    if slot.uncertainty or slot.needs_review or slot.visibility != "visible":
        reasons.append("slot_uncertain")
    if reasons:
        return SlotLocalization(**common, margin=margin, selected_slot_id=best.slot_id, status="candidate_only",
                                reasons=reasons)
    return SlotLocalization(**common, margin=margin, selected_slot_id=best.slot_id, confirmed=True,
                            status="localized")


def check_reference(model: TerminalSlotModel, expected: ReferenceIdentity | tuple[str, str] | None) -> None:
    """Raise unless the model is intact and belongs to the expected Golden Reference version."""
    if not model.verify_integrity():
        raise IntegrityError("Terminal slot model content does not match its integrity hash")
    try:
        TerminalSlotModel.model_validate(model.model_dump(mode="json"))
    except ValueError as exc:
        raise IntegrityError("Terminal slot model structure is invalid") from exc
    if expected is None:
        return
    if isinstance(expected, tuple):
        ok = (model.reference.reference_id, model.reference.reference_version) == expected
    else:
        ok = model.reference == expected
    if not ok:
        raise ReferenceMismatchError("Slot model belongs to a different Golden Reference or version")


def project_slots(model: TerminalSlotModel, reference_device_key: str, target_device_box_px: Sequence[float],
                  angle_deg: float = 0.0) -> list[dict]:
    """Project slot regions into another crop of the same device using device-relative geometry.

    Provisional slots are projected with provisional=True; they are label-derived positions,
    not verified terminals."""
    check_reference(model, None)
    device = model.device(reference_device_key)
    if device is None:
        raise SpatialInputError(f"Unknown reference device {reference_device_key!r}")
    frame = DeviceFrame.from_box(target_device_box_px, angle_deg)
    out = []
    for s in device.slots():
        out.append({"slot_id": s.slot_id, "row": s.row, "verification_status": s.verification_status,
                    "provisional": s.verification_status == "provisional",
                    "box_px": [r6(v) for v in frame.from_rel_box([s.u_min, s.v_min, s.u_max, s.v_max])],
                    "tolerance_box_px": [r6(v) for v in frame.from_rel_box(
                        [s.tolerance_u_min, s.v_min, s.tolerance_u_max, s.v_max])]})
    return out


def localize_inspection(model: TerminalSlotModel, inspection: SpatialEvidence, device_mapping: Mapping[str, str], *,
                        expected_reference: ReferenceIdentity | tuple[str, str] | None = None,
                        config: SpatialConfig | None = None) -> SlotLocalizationResult:
    """Localize inspection ferrules against reference slots.

    device_mapping maps reference device keys (e.g. "REF-D01") to inspection device
    observation IDs. It must come from a verified source; Phase 2 does not match devices.
    """
    check_reference(model, expected_reference)
    inspection = require_spatial_integrity(inspection)
    full_config = load_spatial_config(config)
    if full_config.sha256() != model.config_sha256 or inspection.config_sha256 != model.config_sha256:
        raise ReferenceMismatchError("Slot model and inspection spatial configurations must match")
    cfg = full_config.slots
    frames = {f.device_obs_id: f for f in inspection.frames}
    mapped = set()
    for key, dev_id in device_mapping.items():
        if model.device(key) is None:
            raise SpatialInputError(f"Unknown reference device key {key!r}")
        if dev_id not in frames or frames[dev_id].box_px is None or frames[dev_id].eligibility != "eligible":
            raise SpatialInputError(f"Inspection device {dev_id!r} has no eligible frame")
        if model.device(key).device_type != frames[dev_id].device_type:
            raise SpatialInputError("Mapped devices must have the same device type")
        if dev_id in mapped:
            raise SpatialInputError("Each inspection device can be mapped once")
        mapped.add(dev_id)
    locs: list[SlotLocalization] = []
    for key, dev_id in sorted(device_mapping.items()):
        device, frame = model.device(key), frames[dev_id]
        angle = frame.transform.angle_deg if frame.transform else 0.0
        reliability = frame.reliability if frame.eligibility == "eligible" else "degraded"
        for a in inspection.associations:
            target = a.selected_parent_device_id or a.best_device_obs_id
            row = a.selected_row or a.best_row
            if target != dev_id or row is None:
                continue
            slots = device.upper.slots if row == "upper" else device.lower.slots
            locs.append(localize_ferrule(slots, reference_device_key=key, row=row, ferrule_box_px=a.ferrule_box_px,
                                         device_box_px=frame.box_px, angle_deg=angle, association=a,
                                         inspection_device_obs_id=dev_id, geometry_reliability=reliability, cfg=cfg))
    observed = {x.selected_slot_id for x in locs if x.selected_slot_id} | {
        c.slot_id for x in locs if x.status == "ambiguous" for c in x.candidates if c.inside_tolerance}
    missing = [s.slot_id for key in sorted(device_mapping) for s in model.device(key).slots()
               if s.slot_id not in observed]
    return SlotLocalizationResult(reference=model.reference, reference_model_sha256=model.model_sha256,
                                  inspection_source=inspection.source, device_mapping=dict(sorted(
                                      device_mapping.items())), localizations=locs,
                                  slots_without_observation=missing)
