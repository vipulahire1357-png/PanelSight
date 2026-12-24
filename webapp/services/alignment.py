"""Module D (global part) - reference-to-inspection similarity from device geometry.

A similarity transform x' = s R(theta) x + t is estimated from device box centres and
sizes. Hypotheses come from geometrically compatible device pairs and are refined by a least-squares
(Umeyama) fit on its inliers. OCR is not used, except to break an exact geometric tie
between periodic arrangements when label agreement is decisive. Perspective is not
modelled globally; moderate local perspective is absorbed by device-relative frames.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

@dataclass
class AlignmentResult:
    method: str
    reliable: bool
    scale: float | None = None
    rotation_deg: float | None = None
    translation: list | None = None
    inliers: int = 0
    reference_devices: int = 0
    inspection_devices: int = 0
    rms_residual: float | None = None
    hypotheses_evaluated: int = 0
    reasons: list = field(default_factory=list)
from .text import normalize


@dataclass(frozen=True)
class DeviceGeom:
    obs_id: str
    device_type: str
    box: tuple[float, float, float, float]
    key: str | None = None
    label_text: str | None = None
    label_reliable: bool = False
    location: str = "devices"
    eligible: bool = True
    reliable: bool = True
    angle_deg: float = 0.0
    has_box: bool = True

    @property
    def cx(self) -> float:
        return (self.box[0] + self.box[2]) / 2.0

    @property
    def cy(self) -> float:
        return (self.box[1] + self.box[3]) / 2.0

    @property
    def w(self) -> float:
        return self.box[2] - self.box[0]

    @property
    def h(self) -> float:
        return self.box[3] - self.box[1]


@dataclass(frozen=True)
class Similarity:
    scale: float = 1.0
    theta: float = 0.0
    tx: float = 0.0
    ty: float = 0.0

    def point(self, x: float, y: float) -> tuple[float, float]:
        c, s = math.cos(self.theta), math.sin(self.theta)
        return self.scale * (c * x - s * y) + self.tx, self.scale * (s * x + c * y) + self.ty

    def box(self, box) -> list[float]:
        pts = [self.point(x, y) for x, y in ((box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3]))]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return [min(xs), min(ys), max(xs), max(ys)]


@dataclass
class _Hypothesis:
    sim: Similarity
    pairs: list[tuple[int, int, float]] = field(default_factory=list)

    @property
    def inliers(self) -> int:
        return len(self.pairs)

    @property
    def rms(self) -> float:
        return math.sqrt(sum(r * r for _, _, r in self.pairs) / len(self.pairs)) if self.pairs else math.inf

    def signature(self) -> tuple:
        return tuple(sorted((a, b) for a, b, _ in self.pairs))


def size_log_ratio(r: DeviceGeom, i: DeviceGeom, scale: float) -> float:
    return max(abs(math.log(i.w / (scale * r.w))), abs(math.log(i.h / (scale * r.h))))


def _inliers(sim: Similarity, ref, insp, cfg) -> list[tuple[int, int, float]]:
    cands = []
    for a, r in enumerate(ref):
        px, py = sim.point(r.cx, r.cy)
        for b, i in enumerate(insp):
            res = math.hypot(px - i.cx, py - i.cy) / (sim.scale * r.w)
            if res <= cfg.inlier_tolerance and size_log_ratio(r, i, sim.scale) <= cfg.max_size_log_ratio:
                cands.append((res, a, b))
    cands.sort()
    used_a, used_b, out = set(), set(), []
    for res, a, b in cands:
        if a not in used_a and b not in used_b:
            used_a.add(a)
            used_b.add(b)
            out.append((a, b, round(res, 9)))
    return sorted(out)


def umeyama(src: np.ndarray, dst: np.ndarray) -> Similarity:
    mu_s, mu_d = src.mean(axis=0), dst.mean(axis=0)
    s0, d0 = src - mu_s, dst - mu_d
    var = (s0 ** 2).sum() / len(src)
    cov = d0.T @ s0 / len(src)
    u, d, vt = np.linalg.svd(cov)
    sign = np.eye(2)
    if np.linalg.det(u) * np.linalg.det(vt) < 0:
        sign[1, 1] = -1
    rot = u @ sign @ vt
    scale = float(np.trace(np.diag(d) @ sign) / var) if var > 0 else 1.0
    t = mu_d - scale * rot @ mu_s
    return Similarity(scale, math.atan2(rot[1, 0], rot[0, 0]), float(t[0]), float(t[1]))


def _refine(h: _Hypothesis, ref, insp, cfg) -> _Hypothesis:
    for _ in range(3):
        if h.inliers < 2:
            return h
        src = np.array([[ref[a].cx, ref[a].cy] for a, _, _ in h.pairs], float)
        dst = np.array([[insp[b].cx, insp[b].cy] for _, b, _ in h.pairs], float)
        sim = umeyama(src, dst)
        if not math.isfinite(sim.scale) or not cfg.min_scale <= sim.scale <= cfg.max_scale:
            return h
        new = _Hypothesis(sim, _inliers(sim, ref, insp, cfg))
        if new.inliers > h.inliers or (new.inliers == h.inliers and new.rms < h.rms - 1e-12):
            h = new
        else:
            return h
    return h


def label_votes(h: _Hypothesis, ref, insp) -> int:
    return sum(1 for a, b, _ in h.pairs if ref[a].label_reliable and insp[b].label_reliable and
               normalize(ref[a].label_text) and normalize(ref[a].label_text) == normalize(insp[b].label_text))


def estimate_alignment(ref: list[DeviceGeom], insp: list[DeviceGeom], cfg) -> tuple[Similarity | None, AlignmentResult]:
    base = dict(reference_devices=len(ref), inspection_devices=len(insp))
    if not ref or not insp:
        return None, AlignmentResult(method="none", reliable=False, reasons=["no_devices_to_align"], **base)
    single_device = len(ref) == 1 and len(insp) == 1
    hyps: dict[tuple, _Hypothesis] = {}
    evaluated = 0
    for a, r in enumerate(ref):
        for b, i in enumerate(insp):
            scale = math.sqrt((i.w * i.h) / (r.w * r.h))
            if not cfg.min_scale <= scale <= cfg.max_scale or size_log_ratio(r, i, scale) > cfg.max_size_log_ratio:
                continue
            evaluated += 1
            sim = Similarity(scale, 0.0, i.cx - scale * r.cx, i.cy - scale * r.cy)
            h = _refine(_Hypothesis(sim, _inliers(sim, ref, insp, cfg)), ref, insp, cfg)
            if h.inliers:
                sig = h.signature()
                if sig not in hyps or h.rms < hyps[sig].rms:
                    hyps[sig] = h
    if not hyps:
        return None, AlignmentResult(method="none", reliable=False, hypotheses_evaluated=evaluated,
                                     reasons=["no_consistent_device_hypothesis"], **base)
    ranked = sorted(hyps.values(), key=lambda h: (-h.inliers, round(h.rms, 9), h.signature()))
    best = ranked[0]
    ties = [h for h in ranked[1:] if h.inliers == best.inliers and h.rms <= best.rms + cfg.tie_residual_margin]
    reasons: list[str] = []
    method = "single_device" if single_device else "similarity_from_devices"
    if ties:
        group = [best, *ties]
        votes = sorted(((label_votes(h, ref, insp), idx) for idx, h in enumerate(group)), key=lambda t: (-t[0], t[1]))
        top, second = votes[0][0], votes[1][0]
        if top >= cfg.ocr_tiebreak_min_votes and top > second and top * 2 >= group[votes[0][1]].inliers:
            best = group[votes[0][1]]
            method = "similarity_ocr_tiebreak"
            reasons.append("geometric_tie_resolved_by_label_agreement")
        else:
            reasons.append("ambiguous_geometric_hypotheses")
    frac = best.inliers / min(len(ref), len(insp))
    angle = math.degrees(best.sim.theta)
    reliable = not (ties and method != "similarity_ocr_tiebreak")
    if best.inliers < 2 and not (min(len(ref), len(insp)) == 1 and not ties):
        reliable = False
        reasons.append("insufficient_inliers")
    if frac < cfg.min_inlier_fraction:
        reliable = False
        reasons.append("low_inlier_fraction")
    if best.rms > cfg.max_rms_residual:
        reliable = False
        reasons.append("high_residual")
    if abs(angle) > cfg.max_rotation_deg:
        reliable = False
        reasons.append("rotation_out_of_range")
    return best.sim, AlignmentResult(
        method=method, reliable=reliable, scale=round(best.sim.scale, 6), rotation_deg=round(angle, 4),
        translation=[round(best.sim.tx, 3), round(best.sim.ty, 3)], inliers=best.inliers,
        rms_residual=round(best.rms, 6), hypotheses_evaluated=evaluated, reasons=reasons, **base)
