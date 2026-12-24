"""Conservative deterministic interpretation of visual findings."""
from __future__ import annotations

from spatial_engine.engine import coerce_perception, require_spatial_integrity, source_ref
from spatial_engine.schemas import ACCEPTED_STATUSES, AssociationStatus

from .roi import area, source_box_for
from .schemas import Decision, Finding, Plan, TaskDecision


def _text(value):
    return " ".join(value.casefold().split()) if value else ""


def _overlap(a, b):
    if not a or not b:
        return 0.0
    intersection = (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))
    return area(intersection) / max(1, min(area(a), area(b)))


def _intersection(a, b):
    return area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))


def _task(task, outcome, reason, box=None, review=None):
    if review is None:
        review = outcome in ("conflict", "unresolved", "failed", "skipped")
    return TaskDecision(task=task, outcome=outcome, reason=reason, source_box_px=box, review_required=review)


def validate_plan_source(plan: Plan, perception, spatial):
    """Validate source identities and task references before any network request."""
    plan.require_integrity()
    p, s = coerce_perception(perception), require_spatial_integrity(spatial)
    if s.source != source_ref(p) or plan.source != s.source or plan.spatial_sha256 != s.spatial_sha256:
        raise ValueError("Verification inputs do not share the same evidence")
    obs = {o.obs_id: o for o in p.observations()}
    devices = {d.obs_id for d in [*p.devices, *p.partial_devices]}
    frames = {f.device_obs_id: f for f in s.frames}
    for target in plan.targets:
        if any(d not in frames for d in target.candidate_devices):
            raise ValueError("Adaptive target references an unknown device")
        if any(i not in obs or obs[i].kind != "ferrule" or i == target.obs_id
               for i in target.related_observations):
            raise ValueError("Adaptive target references an invalid related observation")
        for task in target.tasks:
            if task == "device_structure":
                valid = target.obs_id in devices
            else:
                expected_kind = "device_label" if task == "device_label" else "ferrule"
                valid = target.obs_id in obs and obs[target.obs_id].kind == expected_kind
            if not valid:
                raise ValueError("Adaptive task references an incompatible observation")
    return p, s


def reconcile(plan: Plan, perception, spatial, findings: dict[str, Finding], *,
              failures: dict[str, str] | None = None) -> tuple[Decision, ...]:
    """Interpret findings without editing primary or spatial evidence."""
    p, s = validate_plan_source(plan, perception, spatial)
    obs = {o.obs_id: o for o in p.observations()}
    associations = {a.obs_id: a for a in s.associations}
    frames = {f.device_obs_id: f for f in s.frames}
    rois = {r.roi_id: r for r in plan.rois}
    failures = failures or {}
    selected = {t.obs_id for t in plan.targets if t.decision == "verify"}
    if set(findings) - selected or set(failures) - selected:
        raise ValueError("Finding or failure references an unplanned target")
    width, height = s.source.image_width, s.source.image_height
    decisions = []
    for t in plan.targets:
        f = findings.get(t.obs_id)
        if t.decision == "skip":
            tasks = tuple(_task(task, "skipped", t.skip_reason or "skipped") for task in t.tasks)
        elif t.obs_id in failures:
            tasks = tuple(_task(task, "failed", failures[t.obs_id]) for task in t.tasks)
        elif f is None or f.obs_id != t.obs_id or f.roi_id != t.roi_id:
            tasks = tuple(_task(task, "unresolved", "missing_or_mismatched_finding") for task in t.tasks)
        else:
            roi = rois[t.roi_id]
            box = source_box_for(roi, f.box, width, height) if f.box else None
            if f.box and (not box or _overlap(box, roi.source_box) < .9):
                tasks = tuple(_task(task, "unresolved", "invalid_roi_box") for task in t.tasks)
            else:
                tasks = tuple(_reconcile_task(task, t, f, box, obs, associations, frames) for task in t.tasks)
        outcomes = {d.outcome for d in tasks}
        outcome = next((v for v in ("conflict", "failed", "unresolved", "skipped", "resolved", "confirmed")
                        if v in outcomes), "unresolved")
        primary_box = next((d.source_box_px for d in tasks if d.source_box_px), None)
        decisions.append(Decision(obs_id=t.obs_id, outcome=outcome, reason=", ".join(d.reason for d in tasks),
                                  finding=f, source_box_px=primary_box,
                                  review_required=any(d.review_required for d in tasks), tasks=tasks))
    return tuple(decisions)


def _reconcile_task(task, t, f, box, obs, associations, frames):
    o = obs.get(t.obs_id)
    anchor = t.anchor_px
    aligned = bool(box and ((not anchor and t.search_px and _intersection(box, t.search_px) / area(box) >= .8) or
        (anchor and _intersection(box, anchor) / area(box) >= .6 and .1 <= area(box) / area(anchor) <= 2.5)))
    if task == "device_structure":
        intersection = _intersection(box, anchor) if box and anchor else 0
        if (not aligned or not anchor or intersection / max(1, area(box) + area(anchor) - intersection) < .5
                or not f.device_visibility or not f.boundary):
            return _task(task, "unresolved", "structure_evidence_incomplete")
        if f.device_visibility != "visible" or f.boundary != "clear":
            return _task(task, "unresolved", "device_structure_remains_uncertain", box)
        return _task(task, "resolved", "visual_structure_supported", box)
    if task == "device_label":
        if f.visibility == "empty" and f.expected_area == "visible" and f.absence_evidence and not f.text and not f.box:
            parent = (o.parent_device_id or o.candidate_parent_device_id) if o else None
            if (not parent or parent not in frames or frames[parent].eligibility != "eligible"
                    or frames[parent].reliability != "reliable"):
                return _task(task, "unresolved", "expected_area_not_fully_observed")
            if o and o.label_visibility == "present":
                return _task(task, "conflict", "visible_empty_area_conflicts_with_primary")
            return _task(task, "resolved", "visible_expected_area_empty")
        if f.visibility != "readable" or f.ocr_status != "ok" or not _text(f.text) or not aligned:
            return _task(task, "unresolved", "device_label_not_readable_or_localized", box)
        parent = (o.parent_device_id or o.candidate_parent_device_id) if o else None
        if not parent or parent not in frames or not frames[parent].box_px or (
                _overlap(box, frames[parent].box_px) < .7 or area(box) > area(frames[parent].box_px)):
            return _task(task, "unresolved", "label_outside_device", box)
    elif task == "ferrule_ocr":
        if f.ocr_status != "ok" or not _text(f.text) or not aligned:
            return _task(task, "unresolved", "ferrule_text_not_readable_or_localized", box)
    elif task == "localization":
        if not aligned:
            return _task(task, "unresolved", "localization_not_supported")
        if "DUPLICATE_DETECTION" in t.reasons:
            if f.duplicate_status == "distinct" and t.related_observations == (f.duplicate_of,):
                return _task(task, "confirmed", "distinct_localization_supported", box)
            return _task(task, "unresolved", "duplicate_localization_requires_review", box)
        if "reference_slot_uncertain" in t.reasons:
            return _task(task, "unresolved", "duplicate_or_slot_requires_review", box)
        return _task(task, "confirmed" if anchor else "resolved", "visual_localization_supported", box)
    elif task == "duplicate_check":
        if not aligned or f.duplicate_of not in t.related_observations or f.duplicate_status not in ("same", "distinct"):
            return _task(task, "unresolved", "duplicate_relationship_uncertain")
        return _task(task, "confirmed" if f.duplicate_status == "same" else "resolved",
                     "visual_duplicate_relationship_supported", box)
    elif task == "association":
        a = associations.get(t.obs_id)
        if not a or not f.connection_visible or not f.parent_device_obs_id or not f.row:
            return _task(task, "unresolved", "physical_connection_not_visible")
        parent, row = f.parent_device_obs_id, f.row
        if parent not in t.candidate_devices or parent not in frames or frames[parent].eligibility != "eligible":
            return _task(task, "unresolved", "unvalidated_device_candidate")
        if not any(c.device_obs_id == parent and c.row == row and c.passed_gates for c in a.candidates):
            return _task(task, "unresolved", "association_fails_geometry_gates")
        if a.status == AssociationStatus.CONFLICTING or (a.status in ACCEPTED_STATUSES and
                (a.selected_parent_device_id, a.selected_row) != (parent, row)) or (
                a.provider_parent_device_id and a.provider_parent_device_id != parent):
            return _task(task, "conflict", "visual_and_primary_association_disagree")
        return _task(task, "confirmed" if a.status in ACCEPTED_STATUSES else "resolved",
                     "visual_connection_and_geometry_support_candidate")
    if o and o.text and o.status == "ok" and _text(o.text) != _text(f.text):
        return _task(task, "conflict", "visual_text_disagrees_with_primary", box)
    if o and o.candidates and _text(f.text) not in {_text(v) for v in o.candidates}:
        return _task(task, "conflict", "visual_text_outside_primary_candidates", box)
    same = o and o.status == "ok" and _text(o.text) == _text(f.text)
    if task == "device_label" and "DUPLICATE_DEVICE_ID" in t.reasons:
        return _task(task, "confirmed" if same else "resolved", "duplicate_identity_supported", box)
    return _task(task, "confirmed" if same else "resolved", "visual_text_agrees" if same else "visual_text_read", box)
