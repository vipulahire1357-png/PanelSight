"""Deterministic, evidence-driven planning over Phase 1 and Phase 2 records."""
from __future__ import annotations

import math
from collections.abc import Mapping

from inspection_engine.coordinates import iou
from inspection_engine.issue_policy import redundant_ferrule_observations, background_label_ids, physical_duplicates
from inspection_engine.v2_schemas import IssueCode as C
from spatial_engine.engine import coerce_perception, require_spatial_integrity, source_ref
from spatial_engine.images import load_bound_image
from spatial_engine.schemas import ACCEPTED_STATUSES
from spatial_engine.slot_localization import localize_inspection

from .roi import area, assess_quality, padded, render_roi, union
from .schemas import AdaptiveConfig, Batch, Plan, Target

LABEL_CODES = {C.NO_LABEL, C.UNREADABLE_LABEL, C.AMBIGUOUS_LABEL, C.LABEL_NOT_VISIBLE, C.UNCERTAIN_LABEL}
STRUCTURE_CODES = {C.UNCERTAIN_VISIBILITY, C.AMBIGUOUS_DEVICE_BOUNDARY}
OCR_CODES = {C.UNREADABLE_FERRULE, C.AMBIGUOUS_FERRULE}
LOCATION_CODES = {C.INVALID_BOX, C.MISSING_BOX, C.DUPLICATE_DETECTION}


def _box(value):
    return tuple(value) if value is not None else None


def _slots(spatial, model, mapping, expected, spatial_config):
    if model is None:
        if mapping or expected is not None:
            raise ValueError("Reference mapping requires a slot model")
        return {}, None
    if not mapping or expected is None:
        raise ValueError("Reference slots require an expected identity and explicit device mapping")
    result = localize_inspection(model, spatial, mapping, expected_reference=expected, config=spatial_config)
    if model.quality.status == "invalid":
        raise ValueError("Invalid reference slot model")
    slots = {}
    for loc in result.localizations:
        if loc.obs_id and loc.status != "localized":
            ids = [c.slot_id for c in loc.candidates if c.inside_tolerance]
            if loc.selected_slot_id:
                ids.append(loc.selected_slot_id)
            verified = {s.slot_id for s in model.device(loc.reference_device_key).slots() if s.physical_terminal}
            if verified:
                slots[loc.obs_id] = tuple(sorted(set(ids) & verified))
    return slots, model.model_sha256


def build_plan(perception, spatial, image, config: AdaptiveConfig | None = None, *,
               orientations: Mapping[str, float] | None = None, reference_model=None,
               device_mapping=None, expected_reference=None, spatial_config=None,
               required_tasks: Mapping[str, tuple[str, ...]] | None = None,
               target_obs_ids: set[str] | None = None) -> Plan:
    """Plan OCR automatically and additional tasks explicitly needed by a comparison.

    A caller may request a task for a required observation after checking that
    its geometry cannot establish the match. Diagnostic flags alone never
    request a provider call.
    """
    cfg = config or AdaptiveConfig()
    p = coerce_perception(perception)
    s = require_spatial_integrity(spatial)
    if s.source != source_ref(p) or p.image is None:
        raise ValueError("Spatial evidence does not match the perception and image identity")
    rgb = load_bound_image(image, p.image)
    height, width = rgb.shape[:2]
    slots, ref_hash = _slots(s, reference_model, device_mapping, expected_reference, spatial_config)
    devices = {d.obs_id: d for d in [*p.devices, *p.partial_devices]}
    observations = {o.obs_id: o for o in p.observations()}
    background = background_label_ids(p)
    duplicates = physical_duplicates(o for o in observations.values() if o.obs_id not in background)
    readable_duplicates = {kept for dropped, kept in duplicates.items()
                           if observations[dropped].status == "ok" and observations[dropped].text}
    redundant = set(redundant_ferrule_observations(observations.values())) | set(duplicates)
    frames = {f.device_obs_id: f for f in s.frames}
    associations = {a.obs_id: a for a in s.associations}
    required = dict(required_tasks or {})
    allowed = {"device_structure", "association", "localization", "duplicate_check", "device_label", "ferrule_ocr"}
    if any(k not in (observations.keys() | devices.keys()) or not isinstance(v, (tuple, list, set, frozenset))
           or not v or not set(v) <= allowed for k, v in required.items()):
        raise ValueError("Required tasks must name known observations and supported tasks")
    if target_obs_ids is not None and not set(target_obs_ids) <= (observations.keys() | devices.keys()):
        raise ValueError("Verification targets must name known observations")
    hints = dict(orientations or {})
    if any(k not in observations or isinstance(v, bool) or not isinstance(v, (float, int))
           or not math.isfinite(v) or abs(v) > 180 for k, v in hints.items()):
        raise ValueError("Orientation hints require known observation IDs and finite angles within 180 degrees")
    targets = []

    def add(obs_id, tasks, reasons, priority, anchor, region, candidates=(), angle=0, reference_slots=(),
            related=(), force_skip=None):
        if not tasks or (target_obs_ids is not None and obs_id not in target_obs_ids):
            return
        if obs_id in hints:
            angle = float(hints[obs_id])
        elif anchor and tasks[0] in ("device_label", "ferrule_ocr") and anchor[3] - anchor[1] > 1.5 * (anchor[2] - anchor[0]):
            angle = 90.0
        search = padded(region, width, height, 0, 0)
        region = padded(search, width, height,
                        cfg.context_padding_fraction if any(t in tasks for t in ("association", "device_structure", "localization"))
                        else cfg.padding_fraction, cfg.min_padding_px)
        reason = force_skip
        quality = None
        if not cfg.enabled:
            reason = "disabled"
        elif p.status.value == "ERROR":
            reason = "perception_error"
        elif force_skip:
            reason = force_skip
        elif cfg.max_targets == 0:
            reason = "target_budget"
        elif not cfg.max_calls or not cfg.max_http_attempts or cfg.max_total_output_tokens < min(cfg.max_output_tokens, 280):
            reason = "request_or_token_budget"
        elif not region:
            reason = "no_safe_region"
        elif area(region) > cfg.max_source_pixels:
            reason = "source_region_too_large"
        elif min(region[2] - region[0], region[3] - region[1]) < cfg.min_side_px:
            reason = "region_too_small"
        else:
            quality = assess_quality(rgb, region, cfg)
            if quality.warnings:
                reason = "insufficient_image_quality"
        # Scores are ordering heuristics. Penalize low detail and expensive regions.
        pixels = int(area(region)) if region else 0
        penalty = min(12, round(max(0, 50 - quality.blur_score) / 5)) if quality else 0
        penalty += min(8, pixels // 100_000) + 2 * (len(tasks) - 1)
        target = Target(obs_id=obs_id, tasks=tuple(tasks), reasons=tuple(sorted(set(reasons))),
                        priority=priority - penalty, anchor_px=_box(anchor), search_px=search,
                        region_px=region, angle_deg=angle, quality=quality, estimated_source_pixels=pixels,
                        candidate_devices=tuple(sorted(set(candidates))), related_observations=tuple(related),
                        reference_slots=tuple(reference_slots),
                        estimated_output_tokens=120 + 40 * (len(tasks) - 1))
        if reason:
            target = target.model_copy(update={"skip_reason": reason})
        targets.append(target)

    for d in devices.values():
        o, body = d.device_id, _box(d.device.box_px)
        codes = set(o.issues)
        # A visible, explicitly absent label is absence evidence, not an OCR target.
        absent = o.label_visibility == "absent" and o.absence_evidence and o.expected_area == "visible"
        reasons = [] if absent or (o.status == "ok" and o.text) else ["device_label_uncertain"]
        if not absent and "device_label" in required.get(o.obs_id, ()):
            reasons.append("required_ocr_comparison")
        if reasons:
            reasons.extend(c.value for c in codes & LABEL_CODES)
        if reasons and o.obs_id not in background and o.obs_id not in redundant:
            anchor = _box(o.box_px)
            add(o.obs_id, ["device_label"], reasons, 1000, anchor, anchor or body)
        if "device_structure" in required.get(d.obs_id, ()) and (
                d.boundary != "clear" or d.visibility.status != "visible"):
            boxes = [body] if body else []
            neighbours = set()
            for zone in s.boundary_zones:
                if d.obs_id in zone.device_obs_ids:
                    neighbours.update(zone.device_obs_ids)
                    boxes.append(tuple(math.floor(v) if i < 2 else math.ceil(v)
                                       for i, v in enumerate(zone.box_px)))
            add(d.obs_id, ["device_structure"], ["required_device_structure"], 750,
                body, union(boxes) if boxes else None, neighbours)

    for o in observations.values():
        if o.kind != "ferrule" or o.obs_id in redundant:
            continue
        a = associations.get(o.obs_id)
        tasks, reasons = [], []
        codes = set(o.issues)
        if (o.status != "ok" or not o.text) and o.obs_id not in readable_duplicates:
            tasks.append("ferrule_ocr")
            reasons.extend(c.value for c in codes & OCR_CODES)
            reasons.append("ferrule_text_uncertain")
        if "ferrule_ocr" in required.get(o.obs_id, ()) and "ferrule_ocr" not in tasks:
            tasks.append("ferrule_ocr")
            reasons.append("required_ocr_comparison")
        if not o.box_px:
            tasks.append("localization")
            reasons.extend(c.value for c in codes & LOCATION_CODES)
            reasons.append("ferrule_geometry_uncertain")
        requested = required.get(o.obs_id, ())
        if (("association" in requested or not o.parent_device_id or o.row == "unassigned") and a
                and a.status != "provider_supported" and o.box_px and a.candidate_parent_device_ids):
            tasks.append("association")
            reasons.append("required_physical_association")
        if "localization" in requested and o.obs_id in slots and "localization" not in tasks:
            tasks.append("localization")
            reasons.append("required_terminal_localization")
        related = []
        if "duplicate_check" in requested and o.box_px:
            overlaps = [(iou(o.box_px, other.box_px), other) for other in observations.values()
                        if other.kind == "ferrule" and other.obs_id != o.obs_id and other.box_px]
            related = [other for overlap, other in sorted(overlaps, key=lambda pair: (-pair[0], pair[1].obs_id))
                       if overlap > 0][:4]
            if related:
                tasks.append("duplicate_check")
                reasons.append("required_detection_disambiguation")
        if not tasks:
            continue
        anchor = _box(o.box_px)
        region = anchor
        candidates = set(a.candidate_parent_device_ids if a else ())
        if a and a.best_device_obs_id:
            candidates.add(a.best_device_obs_id)
        parent = o.parent_device_id or o.candidate_parent_device_id
        if parent in frames:
            candidates.add(parent)
        if "association" in tasks:
            boxes = [anchor] if anchor else []
            boxes.extend(tuple(frames[k].box_px) for k in sorted(candidates) if k in frames and frames[k].box_px)
            region = union(boxes) if len(boxes) > 1 else None
        elif not anchor and parent in frames and o.row in ("upper", "lower"):
            siblings = [v for v in devices[parent].observations() if v.kind == "ferrule" and v.row == o.row and not v.box_px]
            frame = frames[parent]
            if len(siblings) == 1 and frame.regions and frame.eligibility == "eligible":
                b = getattr(frame.regions, o.row).box_px
                region = tuple(math.floor(v) if i < 2 else math.ceil(v) for i, v in enumerate(b))
        if related and region:
            region = union([region, *(tuple(other.box_px) for other in related)])
        priority = 900 if "association" in tasks else 800 if "localization" in tasks else 600
        add(o.obs_id, tasks, reasons, priority, anchor, region, candidates, reference_slots=slots.get(o.obs_id, ()),
            related=[other.obs_id for other in related])

    targets.sort(key=lambda t: (-t.priority, t.obs_id))
    token_estimates = {t.obs_id: t.estimated_output_tokens for t in targets}
    groups = []
    target_capacity_unlimited = cfg.max_targets >= sum(t.skip_reason is None for t in targets)
    for index, t in enumerate(targets):
        if t.skip_reason:
            continue
        for group in groups:
            members, box, angle = group
            combined = union([box, t.region_px])
            gap_x = max(0, box[0] - t.region_px[2], t.region_px[0] - box[2])
            gap_y = max(0, box[1] - t.region_px[3], t.region_px[1] - box[3])
            capacity = min(cfg.max_targets_per_batch, max(1, (cfg.max_output_tokens - 160) // 120))
            if ((target_capacity_unlimited or targets[members[0]].priority == t.priority)
                    and angle == t.angle_deg and len(members) < capacity
                    and 160 + sum(targets[i].estimated_output_tokens for i in [*members, index]) <= cfg.max_output_tokens
                    and max(gap_x, gap_y) <= cfg.group_gap_px and area(combined) <= cfg.max_source_pixels
                    and area(combined) <= cfg.max_group_area_ratio * (area(box) + area(t.region_px))):
                group[0].append(index)
                group[1] = combined
                break
        else:
            groups.append([[index], t.region_px, t.angle_deg])

    rois, batches = [], []
    remaining_tokens = cfg.max_total_output_tokens
    selected = 0
    for members, box, angle in groups:
        pending = [(members, box, angle)]
        while pending:
            ids, region, rotation = pending.pop(0)
            if selected + len(ids) > cfg.max_targets:
                # Retry individually so a rejected crop does not consume a target slot.
                if len(ids) > 1:
                    pending[0:0] = [([i], targets[i].region_px, targets[i].angle_deg) for i in ids]
                    continue
                targets[ids[0]] = targets[ids[0]].model_copy(update={"skip_reason": "target_budget"})
                continue
            rid = f"R{len(rois) + 1:03d}"
            try:
                roi, _ = render_roi(rgb, region, rotation, cfg, rid, tuple(targets[i].obs_id for i in ids))
                if roi.png_bytes > cfg.max_batch_bytes or roi.width * roi.height > cfg.max_batch_pixels:
                    raise ValueError("batch_payload_limit")
            except ValueError as exc:
                if len(ids) > 1:
                    pending[0:0] = [([i], targets[i].region_px, targets[i].angle_deg) for i in ids]
                    continue
                targets[ids[0]] = targets[ids[0]].model_copy(update={"skip_reason": str(exc)})
                continue
            current = batches[-1] if batches else None
            current_rois = [r for r in rois if current and r.roi_id in current.roi_ids]
            capacity = min(cfg.max_targets_per_batch, max(1, (cfg.max_output_tokens - 160) // 120))
            combined_tokens = (160 + sum(token_estimates[i] for i in current.target_ids)
                               + sum(targets[i].estimated_output_tokens for i in ids)) if current else 0
            fits = current and len(current.roi_ids) < cfg.max_images_per_batch and (
                len(current.target_ids) + len(ids) <= capacity and combined_tokens <= cfg.max_output_tokens) and (
                sum(r.png_bytes for r in current_rois) + roi.png_bytes <= cfg.max_batch_bytes) and (
                sum(r.width * r.height for r in current_rois) + roi.width * roi.height <= cfg.max_batch_pixels)
            needed = min(cfg.max_output_tokens, 160 + sum(targets[i].estimated_output_tokens for i in ids))
            if fits:
                new_tokens = combined_tokens
                extra = new_tokens - current.max_output_tokens
                fits = extra <= remaining_tokens
            if fits:
                batches[-1] = current.model_copy(update={"roi_ids": (*current.roi_ids, rid),
                    "target_ids": (*current.target_ids, *(targets[i].obs_id for i in ids)), "max_output_tokens": new_tokens})
                remaining_tokens -= extra
            elif len(batches) < min(cfg.max_calls, cfg.max_http_attempts) and remaining_tokens >= needed:
                tokens = needed
                batches.append(Batch(batch_id=f"B{len(batches) + 1:03d}", roi_ids=(rid,),
                                     target_ids=tuple(targets[i].obs_id for i in ids), max_output_tokens=tokens))
                remaining_tokens -= tokens
            else:
                if len(ids) > 1:
                    pending[0:0] = [([i], targets[i].region_px, targets[i].angle_deg) for i in ids]
                    continue
                for i in ids:
                    targets[i] = targets[i].model_copy(update={"skip_reason": "request_or_token_budget"})
                continue
            rois.append(roi)
            selected += len(ids)
            for i in ids:
                targets[i] = targets[i].model_copy(update={"decision": "verify", "skip_reason": None, "roi_id": rid})
    plan = Plan(source=s.source, spatial_sha256=s.spatial_sha256, config=cfg, reference_model_sha256=ref_hash,
                targets=tuple(targets), rois=tuple(rois), batches=tuple(batches),
                clean_observations=max(0, len(observations) + len(devices) - len(targets)))
    return plan.model_copy(update={"plan_sha256": plan.digest()})
