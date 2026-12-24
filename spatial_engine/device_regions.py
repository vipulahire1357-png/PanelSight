"""Device eligibility, local frames, inspection regions and boundary ambiguity zones."""
from __future__ import annotations

from dataclasses import dataclass, field

from inspection_engine.v2_schemas import IssueCode, PerceptionV2, V2Device

from .config import SpatialConfig
from .geometry import DeviceFrame, r6
from .schemas import BoundaryZone, DeviceFrameRecord, DeviceRegions, RegionBox

SUPPORTED_TYPES = ("terminal_block", "mcb", "fuse", "vmr")
GROUPING_EVIDENCE = {
    "terminal_block": {"physical_structure", "separator_or_marker"},
    "mcb": {"physical_structure", "integrated_poles"},
    "fuse": {"physical_structure", "independent_holder"},
    "vmr": {"physical_structure"},
}


@dataclass
class DeviceContext:
    """Working state for one device. Never mutates the source V2Device."""
    device: V2Device
    location: str
    order: int
    frame: DeviceFrame | None
    eligibility: str
    eligibility_reasons: list[str]
    uncertainty: float
    uncertainty_reasons: list[str]
    ambiguous_boundary: bool
    uncertain_visibility: bool
    neighbours: list[str] = field(default_factory=list)

    @property
    def obs_id(self) -> str:
        return self.device.obs_id


def _clip(box, width, height):
    if width is None or height is None:
        return [r6(v) for v in box]
    return [r6(min(max(box[0], 0), width)), r6(min(max(box[1], 0), height)),
            r6(min(max(box[2], 0), width)), r6(min(max(box[3], 0), height))]


def build_contexts(perception: PerceptionV2, cfg: SpatialConfig,
                   angles: dict[str, tuple[float, str]] | None = None) -> list[DeviceContext]:
    angles = angles or {}
    out: list[DeviceContext] = []
    pen = cfg.uncertainty
    for location, devices in (("devices", perception.devices), ("partial_devices", perception.partial_devices)):
        for d in devices:
            reasons, ureasons, g = [], [], 0.0
            frame = None
            if d.device.box_px is not None:
                angle, source = angles.get(d.obs_id, (0.0, "none"))
                frame = DeviceFrame.from_box(d.device.box_px, angle, source)
            ambiguous = (d.boundary != "clear" or d.boundary_evidence == "uncertain" or
                         IssueCode.AMBIGUOUS_DEVICE_BOUNDARY in d.issues or
                         (d.device_type in GROUPING_EVIDENCE and
                          d.boundary_evidence not in GROUPING_EVIDENCE[d.device_type]))
            uncertain_vis = d.visibility.status == "uncertain" or d.visibility.estimated_fraction is None
            partial_vis = d.visibility.status == "partial" or (
                d.visibility.estimated_fraction is not None and d.visibility.estimated_fraction < 1)
            if ambiguous:
                g += pen.ambiguous_boundary
                ureasons.append("ambiguous_boundary")
            if uncertain_vis:
                g += pen.uncertain_visibility
                ureasons.append("uncertain_visibility")
            if partial_vis:
                g += pen.partial_visibility
                ureasons.append("partial_visibility")
            if d.device_type not in SUPPORTED_TYPES:
                g += pen.unsupported_type
                ureasons.append("unsupported_type")
            if d.needs_review and pen.device_needs_review:
                g += pen.device_needs_review
                ureasons.append("device_needs_review")
            if frame is None:
                eligibility = "unusable"
                reasons.append("device_box_invalid")
            else:
                if location == "partial_devices":
                    reasons.append("partial_device")
                elif partial_vis and (d.visibility.estimated_fraction is None or
                                      d.visibility.estimated_fraction <= perception.visibility_threshold):
                    reasons.append("insufficient_partial_visibility")
                if d.device_type not in SUPPORTED_TYPES:
                    reasons.append("unsupported_device_type")
                eligibility = "competitor_only" if reasons else "eligible"
            out.append(DeviceContext(d, location, len(out), frame, eligibility, reasons, min(1.0, r6(g)), ureasons,
                                     ambiguous, uncertain_vis))
    return out


def device_regions(ctx: DeviceContext, cfg: SpatialConfig, width: int | None, height: int | None
                   ) -> DeviceRegions | None:
    if ctx.frame is None:
        return None
    p = cfg.profile_for(ctx.device.device_type)
    f = ctx.frame

    def region(rel):
        return RegionBox(box_px=_clip(f.from_rel_box(rel), width, height), box_rel=[r6(v) for v in rel])

    label = None
    if ctx.device.device_id.box_px is not None:
        rel = f.to_rel_box(ctx.device.device_id.box_px)
        m = p.label_region_margin
        label = region([rel[0] - m, rel[1] - m, rel[2] + m, rel[3] + m])
    hx = p.max_horizontal_outside
    return DeviceRegions(
        body=region([0.0, 0.0, 1.0, 1.0]), label=label,
        upper=region([-hx, -p.upper_reach, 1 + hx, p.row_split + p.row_ambiguity_band]),
        lower=region([-hx, p.row_split - p.row_ambiguity_band, 1 + hx, 1 + p.lower_reach]),
        upper_row_limit_v=r6(p.row_split - p.row_ambiguity_band),
        lower_row_limit_v=r6(p.row_split + p.row_ambiguity_band))


def boundary_zones(contexts: list[DeviceContext], cfg: SpatialConfig) -> list[BoundaryZone]:
    """Zones around shared edges or overlapping bodies of horizontally adjacent devices.

    Two devices are adjacent when their bodies overlap vertically by at least
    adjacency_min_vertical_overlap of the smaller height and their horizontal gap is at
    most adjacency_max_gap of the smaller width. The zone half-width is
    max(gap / 2, boundary_zone_fraction * min(W_a, W_b)); the more conservative profile wins.
    """
    usable = sorted((c for c in contexts if c.frame is not None), key=lambda c: (c.frame.x0, c.frame.y0, c.order))
    zones = []
    for i, a in enumerate(usable):
        for b in usable[i + 1:]:
            fa, fb = a.frame, b.frame
            pa, pb = cfg.profile_for(a.device.device_type), cfg.profile_for(b.device.device_type)
            min_h, min_w = min(fa.h, fb.h), min(fa.w, fb.w)
            vy = max(0.0, min(fa.y0 + fa.h, fb.y0 + fb.h) - max(fa.y0, fb.y0))
            if vy < max(pa.adjacency_min_vertical_overlap, pb.adjacency_min_vertical_overlap) * min_h:
                continue
            left, right = (fa, fb) if fa.x0 <= fb.x0 else (fb, fa)
            gap = right.x0 - (left.x0 + left.w)
            frac = max(pa.boundary_zone_fraction, pb.boundary_zone_fraction)
            top = min(fa.y0 - pa.upper_reach * fa.h, fb.y0 - pb.upper_reach * fb.h)
            bottom = max(fa.y0 + fa.h * (1 + pa.lower_reach), fb.y0 + fb.h * (1 + pb.lower_reach))
            if gap < 0:
                ox0, ox1 = max(fa.x0, fb.x0), min(fa.x0 + fa.w, fb.x0 + fb.w)
                half = frac * min_w
                box, kind = [ox0 - half, top, ox1 + half, bottom], "body_overlap"
            elif gap <= max(pa.adjacency_max_gap, pb.adjacency_max_gap) * min_w:
                mid = left.x0 + left.w + gap / 2.0
                half = max(gap / 2.0, frac * min_w)
                box, kind = [mid - half, top, mid + half, bottom], "shared_edge"
            else:
                continue
            if box[2] - box[0] <= 0:
                continue
            ids = sorted([a.obs_id, b.obs_id])
            zones.append(BoundaryZone(device_obs_ids=ids, kind=kind, box_px=[r6(v) for v in box]))
            a.neighbours.append(b.obs_id)
            b.neighbours.append(a.obs_id)
    for c in contexts:
        c.neighbours = sorted(set(c.neighbours))
    zones.sort(key=lambda z: (z.box_px[0], z.device_obs_ids))
    return zones


def frame_record(ctx: DeviceContext, cfg: SpatialConfig, width, height) -> DeviceFrameRecord:
    reliability = "unusable" if ctx.frame is None else ("degraded" if ctx.uncertainty_reasons else "reliable")
    return DeviceFrameRecord(
        device_obs_id=ctx.obs_id, location=ctx.location, device_type=ctx.device.device_type,
        box_px=list(ctx.device.device.box_px) if ctx.device.device.box_px else None,
        eligibility=ctx.eligibility, eligibility_reasons=list(ctx.eligibility_reasons), reliability=reliability,
        uncertainty=ctx.uncertainty, uncertainty_reasons=list(ctx.uncertainty_reasons),
        transform=ctx.frame.transform() if ctx.frame else None,
        regions=device_regions(ctx, cfg, width, height), neighbours=list(ctx.neighbours))
