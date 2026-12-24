"""Image loading, validation, orientation correction, quality checks and encoding.

The original input is never modified. All coordinates in the application refer to the
orientation-corrected original image ("original" below). The image sent to ABBY is a
uniformly scaled copy (aspect ratio preserved), so normalized 0-1000 coordinates map
to the original image directly.
"""
from __future__ import annotations

import hashlib
import io
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from .config import Settings
from .exceptions import ImageValidationError

SUPPORTED_FORMATS: dict[str, str] = {"JPEG": ".jpg", "PNG": ".png", "BMP": ".bmp", "TIFF": ".tif", "WEBP": ".webp"}
SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}
ARRAY_COLOR_SPACES = {"RGB", "BGR", "RGBA", "BGRA", "GRAY"}
EXIF_ORIENTATION_TAG = 0x0112


@dataclass
class LoadedImage:
    """Orientation-corrected RGB original plus provenance."""

    rgb: Image.Image
    name: str
    sha256: str
    source_bytes: bytes | None
    source_format: str | None
    exif_orientation: int | None
    transforms: list[str] = field(default_factory=list)

    @property
    def size(self) -> tuple[int, int]:
        return self.rgb.size

    def as_array(self) -> np.ndarray:
        return np.asarray(self.rgb, dtype=np.uint8)


@dataclass
class QualityReport:
    blur_score: float
    mean_brightness: float
    clipped_fraction: float
    dark_fraction: float
    warnings: list[str]


@dataclass
class PreparedImage:
    """Encoded image sent to ABBY and the mapping back to the original."""

    data: bytes
    mime_type: str
    filename: str
    original_size: tuple[int, int]
    sent_size: tuple[int, int]
    transforms: list[str]
    quality: QualityReport

    @property
    def scale_x(self) -> float:
        return self.sent_size[0] / self.original_size[0]

    @property
    def scale_y(self) -> float:
        return self.sent_size[1] / self.original_size[1]


def _check_dimensions(width: int, height: int, settings: Settings) -> None:
    if width <= 0 or height <= 0:
        raise ImageValidationError("Image has empty dimensions")
    if min(width, height) < settings.min_side_px:
        raise ImageValidationError(f"Image too small ({width}x{height}); minimum side is {settings.min_side_px}px")
    if width * height > settings.max_pixels:
        raise ImageValidationError(f"Image too large ({width}x{height}); limit is {settings.max_pixels} pixels")


def _to_rgb(img: Image.Image, transforms: list[str]) -> Image.Image:
    mode = img.mode
    if mode == "RGB":
        return img.copy()
    has_alpha = mode in ("RGBA", "LA", "PA") or (mode == "P" and "transparency" in img.info)
    if has_alpha:
        rgba = img.convert("RGBA")
        background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        transforms.append(f"alpha_composited_on_white:{mode}")
        return Image.alpha_composite(background, rgba).convert("RGB")
    if mode in ("I;16", "I;16B", "I;16L", "I", "F"):
        arr = np.asarray(img).astype(np.float64)
        peak = 65535.0 if arr.max() > 255 else 255.0
        arr8 = np.clip(arr / peak * 255.0, 0, 255).astype(np.uint8)
        transforms.append(f"bit_depth_to_8:{mode}")
        return Image.fromarray(arr8).convert("RGB")
    if mode in ("L", "1"):
        transforms.append(f"grayscale_to_rgb:{mode}")
        return img.convert("L").convert("RGB")
    transforms.append(f"convert_to_rgb:{mode}")
    return img.convert("RGB")


def _decode_bytes(data: bytes, settings: Settings) -> tuple[Image.Image, str, int | None, list[str]]:
    if not data:
        raise ImageValidationError("Image data is empty")
    if len(data) > settings.max_file_bytes:
        raise ImageValidationError(f"Image file exceeds {settings.max_file_mb} MB limit")
    transforms: list[str] = []
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as probe:
                fmt = probe.format
                if fmt not in SUPPORTED_FORMATS:
                    raise ImageValidationError(f"Unsupported image format: {fmt}")
                _check_dimensions(probe.width, probe.height, settings)
                probe.verify()
            img = Image.open(io.BytesIO(data))
            img.load()
    except ImageValidationError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ImageValidationError(f"Unreadable or unsafe image: {type(exc).__name__}") from None
    except (OSError, SyntaxError, ValueError) as exc:
        raise ImageValidationError(f"Corrupted image: {exc}") from None
    if getattr(img, "n_frames", 1) > 1:
        img.seek(0)
        transforms.append("first_frame_only")
    orientation = None
    try:
        orientation = img.getexif().get(EXIF_ORIENTATION_TAG)
    except Exception:
        orientation = None
    if orientation and orientation != 1:
        img = ImageOps.exif_transpose(img)
        transforms.append(f"exif_orientation_corrected:{orientation}")
    return img, fmt, orientation, transforms


def _from_array(arr: np.ndarray, color_space: str | None, transforms: list[str]) -> Image.Image:
    if color_space is None or color_space.upper() not in ARRAY_COLOR_SPACES:
        raise ImageValidationError(
            f"NumPy input requires an explicit color_space: one of {sorted(ARRAY_COLOR_SPACES)}")
    cs = color_space.upper()
    if arr.dtype != np.uint8:
        raise ImageValidationError(f"NumPy image must be uint8, got {arr.dtype}")
    if arr.ndim == 2 or (arr.ndim == 3 and arr.shape[2] == 1):
        if cs != "GRAY":
            raise ImageValidationError("Single-channel array requires color_space='GRAY'")
        transforms.append("grayscale_to_rgb:array")
        return Image.fromarray(np.ascontiguousarray(arr.reshape(arr.shape[0], arr.shape[1]))).convert("RGB")
    if arr.ndim != 3 or arr.shape[2] not in (3, 4):
        raise ImageValidationError(f"Unsupported array shape {arr.shape}")
    channels = arr.shape[2]
    if channels == 3 and cs not in ("RGB", "BGR"):
        raise ImageValidationError("3-channel array requires color_space 'RGB' or 'BGR'")
    if channels == 4 and cs not in ("RGBA", "BGRA"):
        raise ImageValidationError("4-channel array requires color_space 'RGBA' or 'BGRA'")
    if cs == "BGR":
        arr = cv2.cvtColor(arr, cv2.COLOR_BGR2RGB)
        transforms.append("bgr_to_rgb")
    elif cs == "BGRA":
        arr = cv2.cvtColor(arr, cv2.COLOR_BGRA2RGBA)
        transforms.append("bgra_to_rgba")
    img = Image.fromarray(np.ascontiguousarray(arr))  # uint8 HxWx3 -> RGB, HxWx4 -> RGBA
    return _to_rgb(img, transforms)


def safe_display_name(name: str | None, default: str = "image") -> str:
    if not name:
        return default
    base = Path(str(name)).name
    return base[:200] or default


def load_image(
    source: Any,
    *,
    settings: Settings,
    color_space: str | None = None,
    name: str | None = None,
) -> LoadedImage:
    """Load and validate an image from a path, bytes, PIL image or NumPy array."""
    transforms: list[str] = []
    source_bytes: bytes | None = None
    source_format: str | None = None
    orientation: int | None = None

    if isinstance(source, (str, Path)):
        path = Path(source)
        if not path.is_file():
            raise ImageValidationError(f"Image file not found: {path.name}")
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            raise ImageValidationError(f"Unsupported file extension: {path.suffix}")
        size = path.stat().st_size
        if size == 0:
            raise ImageValidationError("Image file is empty")
        if size > settings.max_file_bytes:
            raise ImageValidationError(f"Image file exceeds {settings.max_file_mb} MB limit")
        source_bytes = path.read_bytes()
        img, source_format, orientation, transforms = _decode_bytes(source_bytes, settings)
        rgb = _to_rgb(img, transforms)
        name = name or path.name
    elif isinstance(source, (bytes, bytearray, memoryview)):
        source_bytes = bytes(source)
        img, source_format, orientation, transforms = _decode_bytes(source_bytes, settings)
        rgb = _to_rgb(img, transforms)
    elif isinstance(source, Image.Image):
        _check_dimensions(source.width, source.height, settings)
        img = source
        try:
            orientation = source.getexif().get(EXIF_ORIENTATION_TAG)
        except Exception:
            orientation = None
        if orientation and orientation != 1:
            img = ImageOps.exif_transpose(source)
            transforms.append(f"exif_orientation_corrected:{orientation}")
        rgb = _to_rgb(img, transforms)
    elif isinstance(source, np.ndarray):
        if source.size == 0:
            raise ImageValidationError("Image array is empty")
        _check_dimensions(int(source.shape[1]) if source.ndim >= 2 else 0, int(source.shape[0]), settings)
        rgb = _from_array(source, color_space, transforms)
    else:
        raise ImageValidationError(f"Unsupported image input type: {type(source).__name__}")

    _check_dimensions(rgb.width, rgb.height, settings)
    if source_bytes is not None:
        digest = hashlib.sha256(source_bytes).hexdigest()
    else:
        h = hashlib.sha256(f"{rgb.width}x{rgb.height}:RGB:".encode())
        h.update(rgb.tobytes())
        digest = h.hexdigest()
    return LoadedImage(
        rgb=rgb,
        name=safe_display_name(name),
        sha256=digest,
        source_bytes=source_bytes,
        source_format=source_format,
        exif_orientation=orientation,
        transforms=transforms,
    )


def assess_quality(rgb: np.ndarray, settings: Settings) -> QualityReport:
    """Provisional blur/exposure heuristics. Thresholds must be calibrated on real images."""
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    h, w = gray.shape
    long_side = max(h, w)
    if long_side > 1024:
        scale = 1024 / long_side
        gray = cv2.resize(gray, (max(1, round(w * scale)), max(1, round(h * scale))), interpolation=cv2.INTER_AREA)
    blur = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    mean = float(gray.mean())
    clipped = float((gray >= 250).mean())
    dark = float((gray <= 5).mean())
    warns: list[str] = []
    if blur < settings.blur_threshold:
        warns.append("possibly_blurry")
    if mean < settings.dark_threshold:
        warns.append("possibly_dark")
    if mean > settings.bright_threshold or clipped > settings.clipped_fraction_threshold:
        warns.append("possibly_overexposed")
    if min(h, w) < settings.low_resolution_side and long_side <= 1024:
        warns.append("low_resolution")
    return QualityReport(round(blur, 2), round(mean, 2), round(clipped, 4), round(dark, 4), warns)


def encode_jpeg(img: Image.Image, quality: int) -> bytes:
    buf = io.BytesIO()
    # 4:4:4 chroma (subsampling=0) preserves thin coloured text edges for OCR.
    # optimize=True is deliberately not used: Pillow can fail on high-entropy images.
    img.save(buf, format="JPEG", quality=quality, subsampling=0)
    return buf.getvalue()


def preprocess(loaded: LoadedImage, settings: Settings, *, rgb: np.ndarray | None = None) -> PreparedImage:
    """Resize (only if needed, never upscale) and encode the image for ABBY."""
    width, height = loaded.size
    transforms = list(loaded.transforms)
    img = loaded.rgb
    long_side = max(width, height)
    if long_side > settings.max_long_side:
        scale = settings.max_long_side / long_side
        new_size = (max(1, round(width * scale)), max(1, round(height * scale)))
        img = img.resize(new_size, Image.Resampling.LANCZOS)
        transforms.append(f"resize_lanczos:{width}x{height}->{new_size[0]}x{new_size[1]}")
    data = encode_jpeg(img, settings.jpeg_quality)
    transforms.append(f"jpeg_encode:q{settings.jpeg_quality}:444")
    quality = assess_quality(rgb if rgb is not None else loaded.as_array(), settings)
    return PreparedImage(
        data=data,
        mime_type="image/jpeg",
        filename="device.jpg",
        original_size=(width, height),
        sent_size=img.size,
        transforms=transforms,
        quality=quality,
    )
