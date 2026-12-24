"""Device-relative geometric modelling.

Given a validated device box B = (x_min, y_min, x_max, y_max) with W = x_max - x_min and
H = y_max - y_min, an observed point (x, y) maps to

    u = (x - x_min) / W,    v = (y - y_min) / H.

Coordinates outside [0, 1] are preserved because ferrule labels normally sit above or
below the device body. When a reliable in-plane rotation is available (supplied or
measured), points are first rotated by -angle about the box centre. An axis-aligned
box alone never implies a rotation or perspective correction.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

import numpy as np

from inspection_engine.coordinates import center, iou  # re-exported for package users

from .config import DeviceGeometryProfile, OrientationConfig
from .schemas import Features, Transform

__all__ = ["DeviceFrame", "center", "iou", "compute_features", "row_costs", "interval_overlap",
           "measure_orientation", "r6"]

AXIS_ALIGNED_LIMITATIONS = [
    "Axis-aligned device box; in-plane rotation and perspective are not modelled.",
    "Ferrule label centres are used; they are not necessarily wire connection points.",
]


def r6(value: float) -> float:
    """Round for deterministic serialization; -0.0 is normalized to 0.0."""
    out = round(float(value), 6)
    return 0.0 if out == 0 else out


@dataclass(frozen=True)
class DeviceFrame:
    x0: float
    y0: float
    w: float
    h: float
    angle_deg: float = 0.0
    angle_source: str = "none"

    @classmethod
    def from_box(cls, box: Sequence[float], angle_deg: float = 0.0, angle_source: str = "none") -> "DeviceFrame":
        x0, y0, x1, y1 = (float(v) for v in box)
        if not (x1 > x0 and y1 > y0) or not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
            raise ValueError("Device frame requires a positive-area finite box")
        if not math.isfinite(angle_deg):
            raise ValueError("Angle must be finite")
        return cls(x0, y0, x1 - x0, y1 - y0, float(angle_deg), angle_source)

    @property
    def centre(self) -> tuple[float, float]:
        return self.x0 + self.w / 2.0, self.y0 + self.h / 2.0

    def _derotate(self, x: float, y: float) -> tuple[float, float]:
        if self.angle_deg == 0:
            return x, y
        t = math.radians(-self.angle_deg)
        cx, cy = self.centre
        dx, dy = x - cx, y - cy
        return cx + dx * math.cos(t) - dy * math.sin(t), cy + dx * math.sin(t) + dy * math.cos(t)

    def _rotate(self, x: float, y: float) -> tuple[float, float]:
        if self.angle_deg == 0:
            return x, y
        t = math.radians(self.angle_deg)
        cx, cy = self.centre
        dx, dy = x - cx, y - cy
        return cx + dx * math.cos(t) - dy * math.sin(t), cy + dx * math.sin(t) + dy * math.cos(t)

    def to_rel_point(self, x: float, y: float) -> tuple[float, float]:
        x, y = self._derotate(x, y)
        return (x - self.x0) / self.w, (y - self.y0) / self.h

    def from_rel_point(self, u: float, v: float) -> tuple[float, float]:
        return self._rotate(self.x0 + u * self.w, self.y0 + v * self.h)

    def to_rel_box(self, box: Sequence[float]) -> list[float]:
        pts = [self.to_rel_point(x, y) for x, y in ((box[0], box[1]), (box[2], box[1]),
                                                     (box[2], box[3]), (box[0], box[3]))]
        us, vs = [p[0] for p in pts], [p[1] for p in pts]
        return [min(us), min(vs), max(us), max(vs)]

    def from_rel_box(self, rel: Sequence[float]) -> list[float]:
        pts = [self.from_rel_point(u, v) for u, v in ((rel[0], rel[1]), (rel[2], rel[1]),
                                                       (rel[2], rel[3]), (rel[0], rel[3]))]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return [min(xs), min(ys), max(xs), max(ys)]

    def transform(self) -> Transform:
        if self.angle_deg == 0:
            return Transform(method="axis_aligned_bbox", angle_deg=0.0, angle_source="none",
                             limitations=list(AXIS_ALIGNED_LIMITATIONS))
        return Transform(method="rotation_about_box_centre", angle_deg=r6(self.angle_deg),
                         angle_source=self.angle_source,  # type: ignore[arg-type]
                         limitations=["Rotation is applied about the axis-aligned box centre; W and H are the "
                                      "axis-aligned extents, so normalization is approximate for large angles.",
                                      "Perspective distortion is not modelled.",
                                      AXIS_ALIGNED_LIMITATIONS[1]])


def interval_overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def compute_features(frame: DeviceFrame, box: Sequence[float], profile: DeviceGeometryProfile) -> Features:
    cx, cy = center(box)
    u, v = frame.to_rel_point(cx, cy)
    rel = frame.to_rel_box(box)
    width = rel[2] - rel[0]
    overlap = interval_overlap(rel[0], rel[2], 0.0, 1.0) / width if width > 0 else 0.0
    displacement = max(0.0, -u, u - 1.0)
    low, high = profile.row_split - profile.row_ambiguity_band, profile.row_split + profile.row_ambiguity_band
    side = "upper" if v < low else "lower" if v > high else "ambiguous"
    return Features(u=r6(u), v=r6(v), box_rel=[r6(x) for x in rel], horizontal_overlap=r6(min(1.0, overlap)),
                    horizontal_displacement=r6(displacement), signed_displacement_u=r6(u - 0.5),
                    distance_upper_boundary=r6(v), distance_lower_boundary=r6(v - 1.0), row_side=side)


def row_costs(f: Features, row: str, profile: DeviceGeometryProfile) -> tuple[dict[str, float] | None, list[str]]:
    """Unweighted geometric components for one row, or gate rejection reasons.

    h: centre displacement outside the device x-span, in device widths.
    b: distance from the expected connection edge (v=0 upper, v=1 lower), normalized by the
       admissible reach on that side, so 0 <= b <= 1 for gate-passing candidates.
    r: penetration into the row ambiguity band towards the opposite side, 0..1.
    o: fraction of the ferrule width outside the device x-span.
    """
    reasons = []
    split, band = profile.row_split, profile.row_ambiguity_band
    if f.horizontal_displacement > profile.max_horizontal_outside:
        reasons.append("HORIZONTAL_GATE")
    v = f.v
    if row == "upper":
        if v < -profile.upper_reach:
            reasons.append("VERTICAL_GATE")
        if v > split + band:
            reasons.append("ROW_SIDE_GATE")
        b = -v / profile.upper_reach if v <= 0 else v / split
        r = (v - (split - band)) / (2 * band)
    else:
        if v > 1 + profile.lower_reach:
            reasons.append("VERTICAL_GATE")
        if v < split - band:
            reasons.append("ROW_SIDE_GATE")
        b = (v - 1) / profile.lower_reach if v >= 1 else (1 - v) / (1 - split)
        r = ((split + band) - v) / (2 * band)
    if reasons:
        return None, reasons
    return {"horizontal": f.horizontal_displacement, "boundary": min(1.0, max(0.0, b)),
            "row": min(1.0, max(0.0, r)), "overlap": 1.0 - f.horizontal_overlap}, []


def measure_orientation(image: np.ndarray, box: Sequence[int], cfg: OrientationConfig) -> dict:
    """Optional, explainable OpenCV estimate of in-plane device rotation.

    Edges inside the device body are detected with Canny; HoughLinesP segments that are
    within max_abs_angle_deg of vertical or horizontal vote for an angle. The estimate is
    reported as reliable only when enough segments agree within max_angle_spread_deg
    (median absolute deviation). The result is never used when unreliable.
    """
    import cv2

    out = {"reliable": False, "angle_deg": 0.0, "lines": 0, "spread_deg": None, "reason": None}
    x0, y0, x1, y1 = (int(v) for v in box)
    h_img, w_img = image.shape[:2]
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w_img, x1), min(h_img, y1)
    if x1 - x0 < 16 or y1 - y0 < 16:
        out["reason"] = "device_too_small"
        return out
    crop = image[y0:y1, x0:x1]
    gray = crop if crop.ndim == 2 else cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
    edges = cv2.Canny(gray, 50, 150)
    min_len = max(8, int(0.3 * min(x1 - x0, y1 - y0)))
    lines = cv2.HoughLinesP(edges, 1, np.pi / 360, threshold=max(8, min_len // 2), minLineLength=min_len,
                            maxLineGap=3)
    angles = []
    for line in ([] if lines is None else np.asarray(lines).reshape(-1, 4)):
        dx, dy = float(line[2] - line[0]), float(line[3] - line[1])
        if abs(dy) >= abs(dx):
            if dy < 0:
                dx, dy = -dx, -dy
            a = -math.degrees(math.atan2(dx, dy))
        else:
            if dx < 0:
                dx, dy = -dx, -dy
            a = math.degrees(math.atan2(dy, dx))
        if abs(a) <= cfg.max_abs_angle_deg:
            angles.append(a)
    out["lines"] = len(angles)
    if len(angles) < cfg.min_lines:
        out["reason"] = "insufficient_lines"
        return out
    med = float(np.median(angles))
    spread = float(np.median(np.abs(np.asarray(angles) - med)))
    out["spread_deg"] = round(spread, 4)
    if spread > cfg.max_angle_spread_deg:
        out["reason"] = "inconsistent_lines"
        return out
    out["reliable"] = True
    out["angle_deg"] = round(med, 4) if abs(med) >= cfg.min_apply_angle_deg else 0.0
    return out
