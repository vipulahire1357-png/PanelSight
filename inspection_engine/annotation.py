"""OpenCV annotation of validated observations (no AI calls).

Colors (BGR): blue = device, cyan = device ID label, green = readable ferrule,
gray (dashed) = unresolved observation.
Green means successful extraction only, never electrical correctness.
Boxes are half-open pixels; drawn from (x0, y0) to (x1-1, y1-1).
"""
from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

from .config import Settings
from .schemas import Observation, PerceptionResult

FONT = cv2.FONT_HERSHEY_SIMPLEX
COLOR_DEVICE = (255, 96, 0)
COLOR_DEVICE_ID = (255, 255, 0)
COLOR_OK = (0, 190, 0)
COLOR_UNRESOLVED = (160, 160, 160)
COLOR_ATTENTION = COLOR_UNRESOLVED  # Compatibility for historical annotation callers.
COLOR_DEFECT = (0, 0, 255)
TEXT_DARK = (0, 0, 0)
TEXT_LIGHT = (255, 255, 255)


class _Style:
    def __init__(self, width: int, height: int) -> None:
        base = min(width, height)
        self.thickness = max(1, round(base / 700))
        self.font_scale = float(np.clip(base / 1400, 0.35, 1.1))
        self.text_thickness = max(1, round(self.font_scale * 1.4))
        self.pad = max(2, round(self.font_scale * 4))
        self.gap = max(2, self.thickness + 1)


def ascii_label(text: str) -> str:
    """Hershey fonts render ASCII only; metadata keeps the exact text."""
    return "".join(c if 32 <= ord(c) < 127 else "?" for c in text)


def _dashed_rect(img: np.ndarray, p0: tuple[int, int], p1: tuple[int, int], color, thickness: int) -> None:
    x0, y0 = p0
    x1, y1 = p1
    dash = max(4, thickness * 4)
    for x in range(x0, x1 + 1, dash * 2):
        cv2.line(img, (x, y0), (min(x + dash, x1), y0), color, thickness)
        cv2.line(img, (x, y1), (min(x + dash, x1), y1), color, thickness)
    for y in range(y0, y1 + 1, dash * 2):
        cv2.line(img, (x0, y), (x0, min(y + dash, y1)), color, thickness)
        cv2.line(img, (x1, y), (x1, min(y + dash, y1)), color, thickness)


def draw_box(img: np.ndarray, box_px: list[int], color, thickness: int, dashed: bool = False) -> None:
    x0, y0, x1, y1 = box_px
    p0, p1 = (int(x0), int(y0)), (int(x1) - 1, int(y1) - 1)
    if dashed:
        _dashed_rect(img, p0, p1, color, thickness)
    else:
        cv2.rectangle(img, p0, p1, color, thickness)


def _overlaps(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def _place_label(img, text, box, color, style: _Style, prefer_above: bool, occupied: list, avoid: list) -> tuple:
    h, w = img.shape[:2]
    (tw, th), base = cv2.getTextSize(text, FONT, style.font_scale, style.text_thickness)
    lw, lh = tw + 2 * style.pad, th + base + 2 * style.pad
    x0, y0, x1, y1 = box
    above = (x0, y0 - style.gap - lh)
    below = (x0, y1 + style.gap)
    order = [above, below] if prefer_above else [below, above]
    order.append((x1 + style.gap, y0))
    order.append((x0 - style.gap - lw, y0))
    best = None
    for lx, ly in order:
        lx = int(min(max(lx, 0), max(0, w - lw)))
        rect = (lx, int(ly), lx + lw, int(ly) + lh)
        if rect[1] < 0 or rect[3] > h:
            continue
        if best is None:
            best = rect
        if not any(_overlaps(rect, o) for o in occupied + avoid):
            best = rect
            break
    if best is None:
        lx = int(min(max(x0, 0), max(0, w - lw)))
        ly = int(min(max(y0, 0), max(0, h - lh)))
        best = (lx, ly, lx + lw, ly + lh)
    cv2.rectangle(img, (best[0], best[1]), (best[2] - 1, best[3] - 1), color, -1)
    text_color = TEXT_LIGHT if color == COLOR_DEVICE else TEXT_DARK
    cv2.putText(img, text, (best[0] + style.pad, best[3] - style.pad - base), FONT, style.font_scale,
                text_color, style.text_thickness, cv2.LINE_AA)
    occupied.append(best)
    return best


def observation_color(obs: Observation) -> tuple[int, int, int]:
    return COLOR_OK if (obs.status == "ok" and obs.text is not None and not obs.needs_review) else COLOR_UNRESOLVED


def observation_label(obs: Observation) -> str:
    text = obs.text if obs.text is not None else "?"
    return ascii_label(f"{obs.obs_id} {text}")


def annotate(image_rgb: np.ndarray, result: PerceptionResult) -> np.ndarray:
    """Draw overlays on a copy of the original RGB image; returns a BGR image."""
    if image_rgb.ndim != 3 or image_rgb.shape[2] != 3:
        raise ValueError("annotate() expects an RGB image array of shape HxWx3")
    h, w = image_rgb.shape[:2]
    if result.image is not None and (result.image.original_width, result.image.original_height) != (w, h):
        raise ValueError(
            f"Image size {w}x{h} does not match metadata "
            f"{result.image.original_width}x{result.image.original_height}")
    img = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2BGR)
    style = _Style(w, h)
    occupied: list = []
    text_boxes = [tuple(o.box_px) for o in result.observations() if o.box_px is not None]

    dev = result.device
    if dev is not None and dev.box_px is not None:
        draw_box(img, dev.box_px, COLOR_DEVICE, style.thickness, dashed=dev.needs_review)
    did = result.device_id
    if did is not None and did.box_px is not None:
        draw_box(img, did.box_px, COLOR_DEVICE_ID, style.thickness, dashed=did.status != "ok")
    for obs in result.ferrules():
        if obs.box_px is not None:
            color = observation_color(obs)
            draw_box(img, obs.box_px, color, style.thickness, dashed=color == COLOR_ATTENTION)

    # Labels after boxes so they stay readable; avoid covering any text box.
    if dev is not None and dev.box_px is not None:
        name = dev.name if dev.name is not None else "?"
        _place_label(img, ascii_label(f"DEVICE {name}"), dev.box_px,
                     COLOR_DEVICE, style, True, occupied, text_boxes)
    if did is not None and did.box_px is not None:
        _place_label(img, observation_label(did), did.box_px, COLOR_DEVICE_ID, style, True, occupied,
                     [b for b in text_boxes if b != tuple(did.box_px)])
    for obs in result.ferrules():
        if obs.box_px is None:
            continue
        others = [b for b in text_boxes if b != tuple(obs.box_px)]
        _place_label(img, observation_label(obs), obs.box_px, observation_color(obs), style,
                     obs.row != "lower", occupied, others)
    return img


def load_metadata(path: str | Path) -> PerceptionResult:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return PerceptionResult.model_validate(data)


def annotate_from_files(image_path: str | Path, metadata_path: str | Path, settings: Settings) -> tuple[np.ndarray, list[str]]:
    """Regenerate annotations from an image and validated metadata JSON without calling ABBY."""
    from .image_processing import load_image

    result = load_metadata(metadata_path)
    loaded = load_image(image_path, settings=settings)
    warnings: list[str] = []
    if result.image is not None and loaded.sha256 != result.image.sha256:
        warnings.append("image_hash_mismatch: image differs from the one recorded in metadata")
    return annotate(loaded.as_array(), result), warnings


def annotate_v2(image_rgb: np.ndarray, result) -> np.ndarray:
    """Draw hierarchical observations on a copy. Green indicates readable OCR only."""
    from .v2_labels import label_assessment
    if image_rgb.ndim != 3 or image_rgb.shape[2] != 3:
        raise ValueError("annotate_v2() expects an RGB image array of shape HxWx3")
    h, w = image_rgb.shape[:2]
    if result.image and (result.image.original_width, result.image.original_height) != (w, h):
        raise ValueError("Image size does not match perception metadata")
    img = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2BGR)
    style = _Style(w, h)
    occupied: list = []
    observations = result.observations()
    text_boxes = [tuple(o.box_px) for o in observations if o.box_px]
    devices = [*result.devices, *result.partial_devices]
    partial_ids = {d.obs_id for d in result.partial_devices}
    missing_labels = {d.obs_id for d in result.devices if label_assessment(d) == "missing"}

    def color(obs):
        if obs.needs_review or obs.association != "provider_observed" or obs.status != "ok":
            return COLOR_ATTENTION
        return COLOR_DEVICE_ID if obs.kind == "device_label" else COLOR_OK

    for device in devices:
        if device.device.box_px:
            draw_box(img, device.device.box_px, COLOR_DEFECT if device.obs_id in missing_labels else COLOR_DEVICE, style.thickness,
                     dashed=device.needs_review or device.obs_id in partial_ids)
    for obs in observations:
        if obs.box_px:
            draw_box(img, obs.box_px, color(obs), style.thickness, dashed=color(obs) == COLOR_ATTENTION)
    for device in devices:
        if device.device.box_px:
            label_warning = " label " + str(device.device_id.label_visibility) if not device.device_id.text else ""
            title = (f"{device.obs_id} MISSING DEVICE LABEL" if device.obs_id in missing_labels else
                     f"{device.obs_id} {device.device_type}{label_warning}")
            body_color = COLOR_DEFECT if device.obs_id in missing_labels else COLOR_DEVICE
            _place_label(img, ascii_label(title), device.device.box_px, body_color, style, True, occupied, text_boxes)
    for obs in observations:
        if not obs.box_px:
            continue
        label = f"{obs.obs_id} {obs.text if obs.text is not None else '?'}"
        _place_label(img, ascii_label(label), obs.box_px, color(obs), style, obs.row != "lower", occupied,
                     [b for b in text_boxes if b != tuple(obs.box_px)])
    return img
