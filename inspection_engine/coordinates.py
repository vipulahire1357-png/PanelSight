"""Coordinate contract and conversions.

AI coordinates (model output):
    [y_min, x_min, y_max, x_max], normalized 0-1000 relative to the image sent to ABBY.
    Because the sent image is a uniformly scaled copy of the original, the same
    normalized values describe the orientation-corrected original image.

Canonical application coordinates:
    [x_min, y_min, x_max, y_max] integer pixels of the orientation-corrected original
    cropped image, half-open: x_min <= x < x_max, y_min <= y < y_max.
    Width = x_max - x_min. Conversion uses floor for min edges and ceil for max edges
    so a box never shrinks. OpenCV drawing uses (x_min, y_min) to (x_max - 1, y_max - 1).
"""
from __future__ import annotations

import math
from typing import Any, Sequence

AI_SCALE = 1000.0
AI_BOX_FORMAT = "[y_min, x_min, y_max, x_max] normalized 0-1000 relative to the sent image"
PIXEL_BOX_FORMAT = "[x_min, y_min, x_max, y_max] integer pixels, half-open, orientation-corrected original image"


def _num(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        f = float(v)
    elif isinstance(v, str):
        try:
            f = float(v.strip())
        except ValueError:
            return None
    else:
        return None
    return f if math.isfinite(f) else None


def validate_ai_box(box: Any, tolerance: float = 10.0) -> tuple[tuple[float, float, float, float] | None, list[str]]:
    """Validate a raw model box. Returns (clean_box_yx, flags). Never invents coordinates.

    Values slightly outside 0-1000 (within `tolerance`) are clamped and flagged.
    Inverted or zero-area boxes are rejected (not swapped), because swapping is a guess.
    """
    if box is None:
        return None, ["box_missing"]
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        return None, ["box_wrong_length"]
    values = [_num(v) for v in box]
    if any(v is None for v in values):
        return None, ["box_non_numeric"]
    vals = [float(v) for v in values]  # type: ignore[arg-type]
    flags: list[str] = []
    if any(v < -tolerance or v > AI_SCALE + tolerance for v in vals):
        return None, ["box_out_of_range"]
    if any(v < 0 or v > AI_SCALE for v in vals):
        vals = [min(AI_SCALE, max(0.0, v)) for v in vals]
        flags.append("box_clamped")
    y0, x0, y1, x1 = vals
    if y0 >= y1 or x0 >= x1:
        return None, flags + ["box_inverted_or_empty"]
    return (y0, x0, y1, x1), flags


def ai_to_pixels(box_yx: Sequence[float], width: int, height: int) -> list[int]:
    """Normalized [ymin,xmin,ymax,xmax] (0-1000) -> half-open pixel [x0,y0,x1,y1]."""
    y0, x0, y1, x1 = (float(v) for v in box_yx)
    px0 = math.floor(round(x0 * width / AI_SCALE, 6))
    py0 = math.floor(round(y0 * height / AI_SCALE, 6))
    px1 = math.ceil(round(x1 * width / AI_SCALE, 6))
    py1 = math.ceil(round(y1 * height / AI_SCALE, 6))
    px0 = min(max(px0, 0), width - 1)
    py0 = min(max(py0, 0), height - 1)
    px1 = min(max(px1, px0 + 1), width)
    py1 = min(max(py1, py0 + 1), height)
    return [px0, py0, px1, py1]


def pixels_to_ai(box_px: Sequence[float], width: int, height: int) -> list[float]:
    """Half-open pixel [x0,y0,x1,y1] -> normalized [ymin,xmin,ymax,xmax]."""
    x0, y0, x1, y1 = (float(v) for v in box_px)
    return [
        round(y0 * AI_SCALE / height, 6),
        round(x0 * AI_SCALE / width, 6),
        round(y1 * AI_SCALE / height, 6),
        round(x1 * AI_SCALE / width, 6),
    ]


def scale_pixels(box_px: Sequence[float], sx: float, sy: float) -> list[float]:
    """Map a pixel box between original and sent image (sx, sy = target/source)."""
    x0, y0, x1, y1 = box_px
    return [x0 * sx, y0 * sy, x1 * sx, y1 * sy]


def area(box: Sequence[float]) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def iou(a: Sequence[float], b: Sequence[float]) -> float:
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
    union = area(a) + area(b) - inter
    return inter / union if union > 0 else 0.0


def center(box: Sequence[float]) -> tuple[float, float]:
    return ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)
