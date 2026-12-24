"""Opt-in hierarchical perception engine using the existing ABBY transport."""
from __future__ import annotations

from .exceptions import ImageRecaptureRequired

import asyncio
import logging
import math
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Sequence

import numpy as np

from .abby_client import ImagePart
from .engine import InspectionEngine
from .exceptions import AbbyError, PanelSightError, ResponseParseError
from .image_processing import load_image, preprocess
from .metrics import MetricsRecorder, Stopwatch
from .prompts import HIERARCHICAL_PROMPT_VERSION, SYSTEM_PROMPT, hierarchical_json_schema, hierarchical_prompt
from .redaction import redact
from .schemas import ErrorInfo, ImageInfo, ImageQuality, ProcessingStatus, ProviderInfo
from .v2_processing import process_hierarchy
from .v2_schemas import DeviceProfile, IssueCode, PerceptionV2, V2Issue
from .validation import parse_model_json

log = logging.getLogger(__name__)


@dataclass
class AdvancedInspectionOptions:
    profile: DeviceProfile = "auto"
    registered_device_name: str | None = None
    visibility_threshold: float | None = None
    color_space: str | None = None
    name: str | None = None
    annotate: bool = True
    allow_quality_warnings: bool = False
    ignore_regions: tuple[tuple[float, float, float, float], ...] = ()

    def __post_init__(self) -> None:
        if self.profile not in ("auto", "terminal_block", "mcb", "fuse"):
            raise ValueError("Unsupported inspection profile")
        t = self.visibility_threshold
        if t is not None and (isinstance(t, bool) or not math.isfinite(t) or not 0 <= t <= 1):
            raise ValueError("Visibility threshold must be between 0 and 1")
        for box in self.ignore_regions:
            if (len(box) != 4 or any(isinstance(v, bool) or not math.isfinite(v) or not 0 <= v <= 1000 for v in box)
                    or box[0] >= box[2] or box[1] >= box[3]):
                raise ValueError("Ignore regions must be valid normalized boxes")


@dataclass
class AdvancedInspectionResult:
    perception: PerceptionV2
    original_rgb: np.ndarray | None = field(default=None, repr=False)
    annotated_bgr: np.ndarray | None = field(default=None, repr=False)
    source_bytes: bytes | None = field(default=None, repr=False)
    source_format: str | None = None

    @property
    def status(self) -> ProcessingStatus:
        return self.perception.status

    def to_dict(self) -> dict[str, Any]:
        return self.perception.model_dump(mode="json")


class AdvancedInspectionEngine(InspectionEngine):
    """One primary completion per crop. This interface has no verification option."""

    async def inspect(self, image: Any, options: AdvancedInspectionOptions | None = None) -> AdvancedInspectionResult:
        options = self._advanced_options(options)
        return await super().inspect(image, options)

    def inspect_sync(self, image: Any, options: AdvancedInspectionOptions | None = None) -> AdvancedInspectionResult:
        self._ensure_no_running_loop("inspect_sync", "await engine.inspect(...)")
        return asyncio.run(self.inspect(image, options))

    async def inspect_batch(self, images: Sequence[Any], options: AdvancedInspectionOptions | None = None,
                            on_result: Callable[[int, AdvancedInspectionResult], None] | None = None
                            ) -> list[AdvancedInspectionResult]:
        return await super().inspect_batch(images, self._advanced_options(options), on_result)

    def inspect_batch_sync(self, images: Sequence[Any], options: AdvancedInspectionOptions | None = None,
                           on_result: Callable[[int, AdvancedInspectionResult], None] | None = None
                           ) -> list[AdvancedInspectionResult]:
        self._ensure_no_running_loop("inspect_batch_sync", "await engine.inspect_batch(...)")
        return asyncio.run(self.inspect_batch(images, options, on_result))

    @staticmethod
    def _advanced_options(options: AdvancedInspectionOptions | None) -> AdvancedInspectionOptions:
        if options is None:
            return AdvancedInspectionOptions()
        if not isinstance(options, AdvancedInspectionOptions):
            raise TypeError("AdvancedInspectionOptions required for the v2 engine")
        return options

    async def _inspect(self, image: Any, options: AdvancedInspectionOptions) -> AdvancedInspectionResult:
        s = self.settings
        rec = MetricsRecorder()
        deadline = time.monotonic() + s.total_deadline_s
        result = PerceptionV2(
            inspection_id=uuid.uuid4().hex, timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            profile=options.profile,
            visibility_threshold=(s.device_visibility_threshold if options.visibility_threshold is None
                                  else options.visibility_threshold),
            provider=ProviderInfo(model=s.model, endpoint_path=s.chat_path, prompt_version=HIERARCHICAL_PROMPT_VERSION,
                                  reasoning_effort=s.reasoning_effort),
        )
        out = AdvancedInspectionResult(result)
        try:
            with Stopwatch() as sw:
                loaded = await asyncio.to_thread(load_image, image, settings=s, color_space=options.color_space,
                                                 name=options.name)
            rec.set("image_load_s", sw.elapsed)
            rgb = loaded.as_array()
            out.original_rgb, out.source_bytes, out.source_format = rgb, loaded.source_bytes, loaded.source_format
            w, h = loaded.size
            result.image = ImageInfo(name=loaded.name, sha256=loaded.sha256, source_format=loaded.source_format,
                                     original_width=w, original_height=h, exif_orientation=loaded.exif_orientation,
                                     transforms=list(loaded.transforms))
            if all(low == high for low, high in loaded.rgb.getextrema()):
                from .exceptions import ImageValidationError
                raise ImageValidationError("The image is uniform. Recapture the device or adjust the crop.")
            with Stopwatch() as sw:
                prepared = await asyncio.to_thread(preprocess, loaded, s, rgb=rgb)
            rec.set("preprocess_s", sw.elapsed)
            result.image.sent_width, result.image.sent_height = prepared.sent_size
            result.image.scale_x, result.image.scale_y = round(prepared.scale_x, 6), round(prepared.scale_y, 6)
            result.image.transforms = prepared.transforms
            q = prepared.quality
            result.image_quality = ImageQuality(blur_score=q.blur_score, mean_brightness=q.mean_brightness,
                                                clipped_fraction=q.clipped_fraction, dark_fraction=q.dark_fraction,
                                                warnings=q.warnings)
            from .quality_policy import recapture_reason
            if not options.allow_quality_warnings and (reason := recapture_reason(result.image_quality)):
                raise ImageRecaptureRequired(reason)
            if self._client is None:
                raise RuntimeError("Engine client not initialized")
            try:
                response = await self._client.complete(
                    system=SYSTEM_PROMPT, text=hierarchical_prompt(
                        options.profile, result.visibility_threshold, options.ignore_regions),
                    images=[ImagePart(prepared.data, prepared.mime_type, prepared.filename)],
                    json_schema=hierarchical_json_schema(), deadline=deadline)
            except AbbyError as exc:
                rec.record_error(exc)
                rec.set("primary_api_s", exc.latency_s)
                raise
            rec.record_response(response)
            rec.set("primary_api_s", response.latency_s)
            result.provider.json_mode_used = response.json_mode_used
            result.provider.strict_schema_used = bool(s.strict_schema and response.json_mode_used)
            result.provider.response_model = response.model
            result.provider.finish_reason = response.finish_reason
            result.raw_provider_evidence.text = redact(response.text, s.secrets())
            result.raw_provider_evidence.truncated = response.truncated
            with Stopwatch() as sw:
                try:
                    data, flags = parse_model_json(result.raw_provider_evidence.text)
                except ResponseParseError as exc:
                    if response.truncated:
                        raise ResponseParseError("Hierarchical response was truncated and is not valid JSON") from exc
                    raise
                result.raw_provider_evidence.parsed = True
            rec.set("json_parse_s", sw.elapsed)
            with Stopwatch() as sw:
                process_hierarchy(data, result, w, h, s.duplicate_iou, options.registered_device_name)
                if flags:
                    result.issues.append(V2Issue(code=IssueCode.RESPONSE_PARSE_WARNING,
                                                 message="JSON was extracted from surrounding text."))
                if response.truncated:
                    result.issues.append(V2Issue(code=IssueCode.RESPONSE_TRUNCATED,
                                                 message="Provider reported a truncated response."))
                if any(i.severity == "review" for i in result.issues):
                    result.status = ProcessingStatus.NEEDS_REVIEW
            rec.set("coordinates_s", sw.elapsed)
            if options.annotate:
                from .annotation import annotate_v2
                with Stopwatch() as sw:
                    out.annotated_bgr = await asyncio.to_thread(annotate_v2, rgb, result)
                rec.set("annotation_s", sw.elapsed)
        except ImageRecaptureRequired as exc:
            result.status = ProcessingStatus.ERROR
            result.issues = [V2Issue(code=IssueCode.PROVIDER_ISSUE, message=str(exc))]
        except PanelSightError as exc:
            result.status = ProcessingStatus.ERROR
            result.error = ErrorInfo(code=exc.code, message=redact(exc, s.secrets())[:1000])
        except Exception as exc:
            result.status = ProcessingStatus.ERROR
            result.error = ErrorInfo(code="internal_error", message=redact(f"{type(exc).__name__}: {exc}", s.secrets())[:1000])
            log.error("Advanced inspection %s failed", result.inspection_id)
        finally:
            result.metrics = rec.finalize()
        return out
