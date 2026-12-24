"""Load optional images with the same orientation and hashing rules as Phase 1."""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np

from inspection_engine.config import Settings
from inspection_engine.exceptions import PanelSightError
from inspection_engine.image_processing import load_image

from .exceptions import ReferenceMismatchError, SpatialInputError


def rgb_sha256(image: np.ndarray) -> str:
    if (not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.ndim != 3
            or image.shape[2] != 3 or not image.size or image.shape[0] * image.shape[1] > 80_000_000):
        raise SpatialInputError("Expected a bounded uint8 RGB image")
    height, width = image.shape[:2]
    digest = hashlib.sha256(f"{width}x{height}:RGB:".encode())
    digest.update(np.ascontiguousarray(image).tobytes())
    return digest.hexdigest()


def load_bound_image(value: str | Path | bytes | np.ndarray, source) -> np.ndarray:
    """Require the exact source-byte hash, or the Phase 1 RGB-array hash for arrays."""
    digest_expected = getattr(source, "sha256", None) or getattr(source, "image_sha256", None)
    width = getattr(source, "original_width", None) or getattr(source, "image_width", None)
    height = getattr(source, "original_height", None) or getattr(source, "image_height", None)
    if source is None or not digest_expected:
        raise ReferenceMismatchError("Image evidence requires a source image hash")
    if isinstance(value, np.ndarray):
        if value.ndim == 2 and value.dtype == np.uint8 and value.size and value.size <= 80_000_000:
            value = np.repeat(value[:, :, None], 3, axis=2)
        digest, rgb = rgb_sha256(value), value
    else:
        if not isinstance(value, (str, Path, bytes)):
            raise SpatialInputError("Expected an image path, bytes or RGB array")
        try:
            loaded = load_image(value, settings=Settings(max_file_mb=60, min_side_px=1))
        except (PanelSightError, OSError, ValueError) as exc:
            raise SpatialInputError("Image is missing, invalid or exceeds safety limits") from exc
        digest, rgb = loaded.sha256, loaded.as_array()
    if digest != digest_expected or (rgb.shape[1], rgb.shape[0]) != (width, height):
        raise ReferenceMismatchError("Image hash or dimensions do not match perception evidence")
    return rgb
