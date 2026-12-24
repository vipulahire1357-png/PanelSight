"""Lossless ROI preparation and reversible pixel-edge transforms."""
from __future__ import annotations

import hashlib
import math

import cv2
import numpy as np

from .schemas import AdaptiveConfig, PixelBox, Quality, Roi

def mark_localization_targets(data, roi, targets):
    """Add numbered outlines for spatial tasks without covering target pixels."""
    selected = []
    for index, obs_id in enumerate(roi.target_ids, 1):
        target = targets[obs_id]
        if not set(target.tasks).intersection({"association", "localization", "duplicate_check", "device_structure"}):
            continue
        box = map_box(target.anchor_px, roi.source_to_roi, roi.width, roi.height)
        if box:
            selected.append((index, box))
    if not selected:
        return data
    image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("Invalid ROI image")
    h, w = image.shape[:2]
    boxes = [box for obs_id in roi.target_ids
             if (box := map_box(targets[obs_id].anchor_px, roi.source_to_roi, roi.width, roi.height))]
    used = []
    for index, box in selected:
        x0, y0, x1, y1 = box
        if x0 > 1 and y0 > 1 and x1 < w-1 and y1 < h-1:
            cv2.rectangle(image, (x0-1,y0-1), (x1,y1), (0,220,255), 1)
        label = f"[{index}]"
        (tw, th), base = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, .45, 1)
        lw, lh = tw+6, th+base+6
        for x, y in [(x0,y0-lh-3), (x1+3,y0), (x0,y1+3), (x0-lw-3,y0)]:
            label_box = (x,y,x+lw,y+lh)
            if x < 0 or y < 0 or x+lw > w or y+lh > h:
                continue
            if any(area((max(x,b[0]),max(y,b[1]),min(x+lw,b[2]),min(y+lh,b[3]))) > 0 for b in [*boxes,*used]):
                continue
            cv2.rectangle(image, (x,y), (x+lw-1,y+lh-1), (0,220,255), -1)
            cv2.putText(image, label, (x+3,y+th+3), cv2.FONT_HERSHEY_SIMPLEX, .45, (0,0,0), 1, cv2.LINE_AA)
            used.append(label_box)
            break
    ok, encoded = cv2.imencode(".png", image)
    if not ok:
        raise ValueError("Could not encode marked ROI")
    return encoded.tobytes()


def area(box) -> float:
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def union(boxes) -> PixelBox:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def padded(box, width: int, height: int, fraction: float, minimum: int) -> PixelBox | None:
    if box is None or len(box) != 4 or not all(math.isfinite(v) for v in box) or area(box) <= 0:
        return None
    dx = max(minimum, (box[2] - box[0]) * fraction)
    dy = max(minimum, (box[3] - box[1]) * fraction)
    b = (max(0, math.floor(box[0] - dx)), max(0, math.floor(box[1] - dy)),
         min(width, math.ceil(box[2] + dx)), min(height, math.ceil(box[3] + dy)))
    return b if area(b) > 0 else None


def assess_quality(rgb: np.ndarray, box: PixelBox, cfg: AdaptiveConfig) -> Quality:
    x0, y0, x1, y1 = box
    crop = rgb[y0:y1, x0:x1]
    # Bound measurement cost. The transmitted image is prepared separately.
    if max(crop.shape[:2]) > 512:
        factor = 512 / max(crop.shape[:2])
        crop = cv2.resize(crop, (max(1, round(crop.shape[1] * factor)),
                                 max(1, round(crop.shape[0] * factor))), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
    blur = float(cv2.Laplacian(gray, cv2.CV_64F).var()) if min(gray.shape) >= 3 else 0.0
    dark, bright = float(np.mean(gray <= 12)), float(np.mean(gray >= 243))
    warnings = []
    if blur < cfg.min_blur_score:
        warnings.append("low_detail")
    if dark > cfg.max_dark_fraction:
        warnings.append("too_dark")
    if bright > cfg.max_bright_fraction:
        warnings.append("too_bright")
    return Quality(blur_score=round(blur, 4), mean_brightness=round(float(gray.mean()), 4),
                   dark_fraction=round(dark, 6), bright_fraction=round(bright, 6), warnings=tuple(warnings))


def map_box(box, matrix, width: int, height: int) -> PixelBox | None:
    """Map all four corners and outward-round the enclosing box."""
    if box is None or len(box) != 4 or not all(math.isfinite(v) for v in box) or area(box) <= 0:
        return None
    x0, y0, x1, y1 = box
    points = np.array([[x0, y0, 1], [x1, y0, 1], [x1, y1, 1], [x0, y1, 1]], dtype=float)
    transformed = points @ np.asarray(matrix, dtype=float).T
    if not np.isfinite(transformed).all():
        return None
    b = (max(0, math.floor(float(transformed[:, 0].min()) + 1e-7)),
         max(0, math.floor(float(transformed[:, 1].min()) + 1e-7)),
         min(width, math.ceil(float(transformed[:, 0].max()) - 1e-7)),
         min(height, math.ceil(float(transformed[:, 1].max()) - 1e-7)))
    return b if area(b) > 0 else None


def source_box_for(roi: Roi, box, width: int, height: int) -> PixelBox | None:
    if box is None or not (0 <= box[0] < box[2] <= roi.width and 0 <= box[1] < box[3] <= roi.height):
        return None
    mapped = map_box(box, np.linalg.inv(np.asarray(roi.source_to_roi)), width, height)
    if not mapped:
        return None
    b = (max(mapped[0], roi.source_box[0]), max(mapped[1], roi.source_box[1]),
         min(mapped[2], roi.source_box[2]), min(mapped[3], roi.source_box[3]))
    return b if area(b) > 0 and area(b) / area(mapped) >= .5 else None


def render_roi(rgb: np.ndarray, box: PixelBox, angle: float, cfg: AdaptiveConfig,
               roi_id: str, target_ids: tuple[str, ...]) -> tuple[Roi, bytes]:
    """Rotate in source resolution, then resize only for configured presentation limits."""
    if area(box) > cfg.max_source_pixels:
        raise ValueError("source_region_too_large")
    x0, y0, x1, y1 = box
    crop = np.ascontiguousarray(rgb[y0:y1, x0:x1])
    h, w = crop.shape[:2]
    if min(w, h) < cfg.min_side_px:
        raise ValueError("region_too_small")
    radians = math.radians(angle)
    c, s = round(math.cos(radians), 12), round(math.sin(radians), 12)
    rotation = np.array([[c, s, 0], [-s, c, 0], [0, 0, 1]], dtype=float)
    corners = np.array([[0, 0, 1], [w, 0, 1], [w, h, 1], [0, h, 1]]) @ rotation.T
    lo, hi = corners[:, :2].min(axis=0), corners[:, :2].max(axis=0)
    rw, rh = max(1, math.ceil(hi[0] - lo[0] - 1e-7)), max(1, math.ceil(hi[1] - lo[1] - 1e-7))
    rotation[0, 2], rotation[1, 2] = -lo
    if angle % 360:
        # OpenCV uses pixel centres while our transforms use pixel edges.
        plus = np.array([[1, 0, .5], [0, 1, .5], [0, 0, 1]])
        minus = np.array([[1, 0, -.5], [0, 1, -.5], [0, 0, 1]])
        centre = minus @ rotation @ plus
        crop = cv2.warpAffine(crop, centre[:2], (rw, rh), flags=cv2.INTER_LINEAR,
                              borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0))
    factor = min(cfg.upscale, cfg.max_side_px / max(rw, rh), math.sqrt(cfg.max_roi_pixels / (rw * rh)))
    ow, oh = max(1, math.floor(rw * factor)), max(1, math.floor(rh * factor))
    if min(ow, oh) < cfg.min_side_px:
        raise ValueError("region_too_small_after_resize")
    if (ow, oh) != (rw, rh):
        crop = cv2.resize(crop, (ow, oh), interpolation=cv2.INTER_AREA if factor < 1 else cv2.INTER_CUBIC)
    translate = np.array([[1, 0, -x0], [0, 1, -y0], [0, 0, 1]], dtype=float)
    scale = np.diag([ow / rw, oh / rh, 1.0])
    transform = scale @ rotation @ translate
    ok, encoded = cv2.imencode(".png", cv2.cvtColor(crop, cv2.COLOR_RGB2BGR))
    if not ok:
        raise ValueError("png_encoding_failed")
    data = encoded.tobytes()
    if len(data) > cfg.max_png_bytes:
        raise ValueError("png_payload_limit")
    record = Roi(roi_id=roi_id, source_box=box, width=ow, height=oh,
                 source_to_roi=tuple(tuple(float(x) for x in row) for row in transform),
                 png_sha256=hashlib.sha256(data).hexdigest(), png_bytes=len(data),
                 quality=assess_quality(rgb, box, cfg), target_ids=target_ids, angle_deg=angle,
                 scale=(ow / rw, oh / rh))
    return record, data
