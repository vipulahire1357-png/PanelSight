"""Deterministic association decision engine.

Stages: (1) candidate generation, (2) hard gates, (3) geometric cost, (4) ranking,
(5) separation between the best and the best competing device / row, (6) consistency
with physical evidence (row visibility states, boundary zones, device reliability) and
with the provider-reported association, (7) acceptance or retained uncertainty.

The provider association is supporting evidence only: agreement relaxes the absolute
cost limit (max_accept_cost_corroborated) but never affects ranking or margins, so it
cannot resolve a geometric tie. Disagreement with decisive geometry yields CONFLICTING,
never a silent reassignment. OCR text is never read by this module.
"""
from __future__ import annotations

from .config import SpatialConfig
from .candidates import FerruleItem
from .device_regions import DeviceContext
from .schemas import (
    AssociationCandidate, AssociationStatus as S, BoundaryZone, FerruleAssociation, Reason,
)
from inspection_engine.v2_schemas import IssueCode


def _in_zone(box, zone: BoundaryZone) -> bool:
    cx, cy = (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0
    z = zone.box_px
    return z[0] <= cx <= z[2] and z[1] <= cy <= z[3]


def decide(item: FerruleItem, candidates: list[AssociationCandidate], by_id: dict[str, DeviceContext],
           zones: list[BoundaryZone], cfg: SpatialConfig) -> FerruleAssociation:
    obs = item.obs
    dc = cfg.decision
    reasons: list[Reason] = []
    if item.obs.association == "uncertain":
        reasons.append(Reason.PHASE1_UNCERTAIN_ASSOCIATION)
    if IssueCode.DUPLICATE_DETECTION in obs.issues:
        reasons.append(Reason.PHASE1_DUPLICATE_DETECTION)

    passing = [c for c in candidates if c.passed_gates]
    if len(candidates) > dc.max_candidates_per_ferrule:
        keep = candidates[:dc.max_candidates_per_ferrule]
        provider = next((c for c in candidates if c.provider_parent_match), None)
        if provider is not None and provider not in keep:
            keep[-1] = provider
        candidates = keep
        reasons.append(Reason.CANDIDATE_LIMIT_APPLIED)

    base = dict(obs_id=obs.obs_id, location=item.location, source_path=obs.provenance.source_path,
                ocr_text=obs.text, phase1_association=obs.association,
                original_parent_device_id=obs.parent_device_id, provider_parent_device_id=item.provider_parent,
                provider_row=item.provider_row, ferrule_box_px=list(obs.box_px) if obs.box_px else None,
                candidates=candidates,
                candidate_parent_device_ids=sorted({c.device_obs_id for c in passing},
                                                   key=lambda d: by_id[d].order),
                candidate_rows=[r for r in ("upper", "lower") if any(c.row == r for c in passing)])

    def result(status, best=None, device_margin=None, row_margin=None, selected=False):
        uniq = list(dict.fromkeys(reasons))
        provider_candidate = next((c for c in candidates if c.provider_parent_match and c.features), None)
        rel_source = best or provider_candidate
        return FerruleAssociation(
            **base, status=status, reasons=uniq,
            best_device_obs_id=best.device_obs_id if best else None, best_row=best.row if best else None,
            selected_parent_device_id=best.device_obs_id if selected else None,
            selected_row=best.row if selected else None,
            cost=best.cost if best else None, components=best.components if best else None,
            device_margin=device_margin, row_margin=row_margin,
            relative=rel_source.features if rel_source else None, needs_review=not selected)

    if obs.box_px is None:
        reasons.insert(0, Reason.FERRULE_BOX_INVALID)
        return result(S.INVALID_GEOMETRY)
    if not passing:
        if item.provider_parent is not None:
            reasons.insert(0, Reason.PROVIDER_PARENT_REJECTED_BY_GATES)
            return result(S.CONFLICTING)
        reasons.insert(0, Reason.NO_PLAUSIBLE_DEVICE)
        return result(S.UNASSIGNED)

    best = passing[0]
    ctx = by_id[best.device_obs_id]
    other_device = next((c for c in passing if c.device_obs_id != best.device_obs_id), None)
    other_row = next((c for c in passing if c.device_obs_id == best.device_obs_id and c.row != best.row), None)
    device_margin = round(other_device.cost - best.cost, 6) if other_device else None
    row_margin = round(other_row.cost - best.cost, 6) if other_row else None
    if len(base["candidate_parent_device_ids"]) > 1:
        reasons.append(Reason.OVERLAPPING_DEVICE_REGIONS)

    ambiguous = insufficient = conflicting = not_eligible = False
    if device_margin is not None and device_margin < dc.min_device_margin:
        ambiguous = True
        reasons.append(Reason.DEVICE_MARGIN_TOO_SMALL)
        if by_id[other_device.device_obs_id].eligibility != "eligible":
            reasons.append(Reason.COMPETING_PARTIAL_DEVICE)
    if row_margin is not None and row_margin < dc.min_row_margin:
        ambiguous = True
        reasons.append(Reason.ROW_MARGIN_TOO_SMALL)
    if dc.boundary_zone_forces_ambiguity:
        ids = set(base["candidate_parent_device_ids"])
        hits = [z for z in zones if best.device_obs_id in z.device_obs_ids and set(z.device_obs_ids) <= ids
                and _in_zone(obs.box_px, z)]
        if hits:
            ambiguous = True
            reasons.append(Reason.BOUNDARY_ZONE)
            if any(by_id[d].eligibility != "eligible" for z in hits for d in z.device_obs_ids):
                reasons.append(Reason.COMPETING_PARTIAL_DEVICE)
    if ctx.eligibility != "eligible":
        not_eligible = True
        reasons.append(Reason.BEST_DEVICE_NOT_ELIGIBLE)
    if ctx.ambiguous_boundary:
        reasons.append(Reason.AMBIGUOUS_DEVICE_BOUNDARY)
        insufficient |= not dc.accept_on_ambiguous_boundary
    if ctx.uncertain_visibility:
        reasons.append(Reason.UNCERTAIN_DEVICE_VISIBILITY)
        insufficient |= not dc.accept_on_uncertain_visibility
    parent_agrees = item.provider_parent == best.device_obs_id
    corroborated = parent_agrees and obs.association == "provider_observed" and obs.parent_device_id is not None
    limit = dc.max_accept_cost_corroborated if corroborated else dc.max_accept_cost
    if best.cost > limit:
        insufficient = True
        reasons.append(Reason.COST_ABOVE_LIMIT)
    row_state = getattr(ctx.device.rows, best.row)
    if row_state in ("not_visible", "empty"):
        conflicting = True
        reasons.append(Reason.ROW_STATE_CONFLICT)
    elif row_state in ("partial", "uncertain"):
        insufficient = True
        reasons.append(Reason.ROW_VISIBILITY_UNCERTAIN)
    if IssueCode.DUPLICATE_DETECTION in obs.issues:
        insufficient = True
    if item.provider_parent is not None and not parent_agrees:
        conflicting = True
        reasons.append(Reason.PROVIDER_PARENT_CONFLICT)
    if item.provider_row in ("upper", "lower") and item.provider_row != best.row:
        conflicting = True
        reasons.append(Reason.PROVIDER_ROW_CONFLICT)

    if ambiguous:
        status = S.AMBIGUOUS
    elif not_eligible:
        status = S.INSUFFICIENT_EVIDENCE
    elif conflicting:
        status = S.CONFLICTING
    elif insufficient:
        status = S.INSUFFICIENT_EVIDENCE
    else:
        status = S.PROVIDER_SUPPORTED if corroborated else S.GEOMETRY_SUPPORTED
    return result(status, best, device_margin, row_margin,
                  selected=status in (S.PROVIDER_SUPPORTED, S.GEOMETRY_SUPPORTED))
