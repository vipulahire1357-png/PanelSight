"""Ferrule collection and candidate (device, row) generation with hard geometric gates."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from inspection_engine.v2_schemas import PerceptionV2, V2Observation

from .config import SpatialConfig
from .device_regions import DeviceContext
from .geometry import compute_features, r6, row_costs
from .schemas import AssociationCandidate, CostComponents, Reason

ROWS = ("upper", "lower")


@dataclass(frozen=True)
class FerruleItem:
    obs: V2Observation
    location: str
    provider_parent: str | None
    provider_row: str | None

    @property
    def obs_id(self) -> str:
        return self.obs.obs_id


def collect_ferrules(perception: PerceptionV2) -> list[FerruleItem]:
    """Every ferrule observation, in PerceptionV2 order. Device labels are not associated."""
    items = []
    for prefix, devices in (("device", perception.devices), ("partial", perception.partial_devices)):
        for d in devices:
            for row in ("upper", "lower", "unassigned"):
                for o in getattr(d, row):
                    items.append(FerruleItem(o, f"{prefix}.{row}", o.parent_device_id or o.candidate_parent_device_id,
                                             o.row))
    for o in perception.unassigned:
        if o.kind == "ferrule":
            items.append(FerruleItem(o, "global.unassigned", o.candidate_parent_device_id, o.row))
    return items


class CandidateIndex:
    """Vectorized horizontal prefilter: O(D) per ferrule with NumPy, exact evaluation afterwards."""

    def __init__(self, contexts: list[DeviceContext], cfg: SpatialConfig) -> None:
        self.contexts = contexts
        usable = [c for c in contexts if c.frame is not None]
        self.usable = usable
        lo, hi = [], []
        for c in usable:
            p = cfg.profile_for(c.device.device_type)
            f = c.frame
            # The rotated gate rectangle can extend sideways beyond the axis-aligned body.
            bounds = f.from_rel_box([-p.max_horizontal_outside, -p.upper_reach,
                                     1 + p.max_horizontal_outside, 1 + p.lower_reach])
            lo.append(bounds[0] - 1e-6)
            hi.append(bounds[2] + 1e-6)
        self.lo, self.hi = np.asarray(lo, float), np.asarray(hi, float)

    def nearby(self, x: float) -> list[DeviceContext]:
        if not self.usable:
            return []
        mask = (self.lo <= x) & (x <= self.hi)
        return [self.usable[i] for i in np.flatnonzero(mask)]


def evaluate_candidates(item: FerruleItem, index: CandidateIndex, by_id: dict[str, DeviceContext],
                        cfg: SpatialConfig) -> tuple[list[AssociationCandidate], int]:
    """Return all evaluated candidates (gate-passing ranked first) and the number of pairs evaluated."""
    w = cfg.weights
    box = item.obs.box_px
    provider = by_id.get(item.provider_parent) if item.provider_parent else None
    out: list[tuple[tuple, AssociationCandidate]] = []

    def row_match(row):
        return None if item.provider_row not in ROWS else item.provider_row == row

    if box is None:
        if provider is not None:
            for row in ROWS:
                out.append(((1, provider.order, ROWS.index(row)), AssociationCandidate(
                    device_obs_id=provider.obs_id, row=row, device_eligibility=provider.eligibility,
                    passed_gates=False, rejection_reasons=[Reason.FERRULE_BOX_INVALID], provider_parent_match=True,
                    provider_row_match=row_match(row))))
        return [c for _, c in sorted(out, key=lambda t: t[0])], 0
    cx = (box[0] + box[2]) / 2.0
    contexts = index.nearby(cx)
    if provider is not None and provider not in contexts:
        contexts = [*contexts, provider]
    pairs = 0
    for ctx in sorted(contexts, key=lambda c: c.order):
        is_provider = provider is not None and ctx is provider
        if ctx.frame is None:
            for row in ROWS:
                out.append(((1, ctx.order, ROWS.index(row)), AssociationCandidate(
                    device_obs_id=ctx.obs_id, row=row, device_eligibility=ctx.eligibility, passed_gates=False,
                    rejection_reasons=[Reason.DEVICE_BOX_INVALID], provider_parent_match=is_provider,
                    provider_row_match=row_match(row))))
            continue
        profile = cfg.profile_for(ctx.device.device_type)
        features = compute_features(ctx.frame, box, profile)
        for row in ROWS:
            pairs += 1
            comps, reasons = row_costs(features, row, profile)
            if comps is None:
                out.append(((1, ctx.order, ROWS.index(row)), AssociationCandidate(
                    device_obs_id=ctx.obs_id, row=row, device_eligibility=ctx.eligibility, passed_gates=False,
                    rejection_reasons=[Reason(r) for r in reasons], provider_parent_match=is_provider,
                    provider_row_match=row_match(row), features=features)))
                continue
            weighted = CostComponents(horizontal=r6(w.horizontal * comps["horizontal"]),
                                      boundary=r6(w.boundary * comps["boundary"]),
                                      row=r6(w.row * comps["row"]), overlap=r6(w.overlap * comps["overlap"]),
                                      uncertainty=r6(w.uncertainty * ctx.uncertainty))
            cost = r6(weighted.horizontal + weighted.boundary + weighted.row + weighted.overlap + weighted.uncertainty)
            out.append(((0, cost, ctx.order, ROWS.index(row)), AssociationCandidate(
                device_obs_id=ctx.obs_id, row=row, device_eligibility=ctx.eligibility, passed_gates=True,
                rank=0, provider_parent_match=is_provider, provider_row_match=row_match(row), features=features,
                components=weighted, cost=cost)))
    # Deterministic order: passing by (cost, device spatial order, row); rejected by (device order, row).
    out.sort(key=lambda t: t[0])
    ranked = []
    rank = 0
    for _, c in out:
        if c.passed_gates:
            rank += 1
            c = c.model_copy(update={"rank": rank})
        ranked.append(c)
    return ranked, pairs
