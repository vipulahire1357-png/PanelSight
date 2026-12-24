"""Common Inspection Engine - the single perception pipeline used by both
Inspection Setup (Golden Reference generation) and regular inspection.

Pipeline: validate -> preprocess -> ABBY extraction -> JSON parse -> schema/semantic
validation -> coordinate conversion -> spatial sorting -> quality assessment ->
optional targeted verification -> OpenCV annotation -> structured result.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Sequence

import numpy as np

from .abby_client import AbbyClient, ImagePart
from .annotation import annotate
from .config import Settings, load_settings
from .exceptions import AbbyError, ImageValidationError, PanelSightError, ResponseParseError
from .exceptions import ImageRecaptureRequired
from .quality_policy import recapture_reason
from .image_processing import load_image, preprocess
from .metrics import MetricsRecorder, Stopwatch
from .prompts import EXTRACT_PROMPT, PROMPT_VERSION, SYSTEM_PROMPT, VERIFY_PROMPT_VERSION, extraction_json_schema
from .redaction import redact
from .schemas import ErrorInfo, ImageInfo, ImageQuality, PerceptionResult, ProcessingStatus, ProviderInfo
from .sorting import sort_and_number
from .validation import apply_extraction, assess, build_extraction, parse_model_json
from .verification import verify_observations

log = logging.getLogger(__name__)


@dataclass
class InspectionOptions:
    verify: bool = False
    color_space: str | None = None  # required for NumPy input: RGB, BGR, RGBA, BGRA or GRAY
    name: str | None = None
    annotate: bool = True
    device_name: str | None = None  # supplied by the operator or registered reference


@dataclass
class InspectionResult:
    perception: PerceptionResult
    original_rgb: np.ndarray | None = None
    annotated_bgr: np.ndarray | None = None
    source_bytes: bytes | None = field(default=None, repr=False)
    source_format: str | None = None

    @property
    def status(self) -> ProcessingStatus:
        return self.perception.status

    def to_dict(self) -> dict[str, Any]:
        return self.perception.model_dump(mode="json")


class InspectionEngine:
    """Reusable perception service.

    Usage (async, shared connection pool):
        async with InspectionEngine(settings) as engine:
            result = await engine.inspect("device.jpg", InspectionOptions(verify=True))

    Usage (sync, e.g. CLI or a synchronous Django view):
        result = InspectionEngine(settings).inspect_sync("device.jpg")

    A client implementing `complete(...)` can be injected for testing.
    """

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        client: Any | None = None,
        client_factory: Callable[[Settings], Any] | None = None,
    ) -> None:
        self.settings = settings or load_settings()
        self._client = client
        self._owns_client = False
        self._factory = client_factory or (lambda s: AbbyClient(s))

    async def __aenter__(self) -> "InspectionEngine":
        if self._client is None:
            client = self._factory(self.settings)
            if hasattr(client, "open"):
                await client.open()
            self._client = client
            self._owns_client = True
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            if hasattr(self._client, "aclose"):
                await self._client.aclose()
            self._client = None
            self._owns_client = False

    # ------------------------------------------------------------------
    async def inspect(self, image: Any, options: InspectionOptions | None = None) -> InspectionResult:
        """Inspect one cropped device image. Never raises for per-image failures."""
        options = options or InspectionOptions()
        if self._client is None:
            async with self:
                return await self._inspect(image, options)
        return await self._inspect(image, options)

    def inspect_sync(self, image: Any, options: InspectionOptions | None = None) -> InspectionResult:
        """Synchronous wrapper. Must not be called from a running event loop."""
        self._ensure_no_running_loop("inspect_sync", "await engine.inspect(...)")
        return asyncio.run(self.inspect(image, options))

    async def inspect_batch(
        self,
        images: Sequence[Any],
        options: InspectionOptions | None = None,
        on_result: Callable[[int, InspectionResult], None] | None = None,
    ) -> list[InspectionResult]:
        """Inspect several images; image-level concurrency is bounded by ABBY_MAX_CONCURRENCY
        and all requests share the client's concurrency limiter."""
        options = options or InspectionOptions()
        if self._client is None:
            async with self:
                return await self._batch(images, options, on_result)
        return await self._batch(images, options, on_result)

    def inspect_batch_sync(self, images: Sequence[Any], options: InspectionOptions | None = None,
                           on_result: Callable[[int, InspectionResult], None] | None = None) -> list[InspectionResult]:
        self._ensure_no_running_loop("inspect_batch_sync", "await engine.inspect_batch(...)")
        return asyncio.run(self.inspect_batch(images, options, on_result))

    @staticmethod
    def _ensure_no_running_loop(name: str, alternative: str) -> None:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        raise RuntimeError(f"{name}() cannot run inside an active event loop; use {alternative}")

    async def _batch(self, images, options, on_result) -> list[InspectionResult]:
        limiter = asyncio.Semaphore(self.settings.max_concurrency)
        results: list[InspectionResult | None] = [None] * len(images)

        async def one(i: int, img: Any) -> None:
            async with limiter:
                res = await self._inspect(img, options)
            results[i] = res
            if on_result is not None:
                on_result(i, res)

        await asyncio.gather(*(one(i, img) for i, img in enumerate(images)))
        return [r for r in results if r is not None]

    # ------------------------------------------------------------------
    def _new_result(self) -> PerceptionResult:
        s = self.settings
        return PerceptionResult(
            inspection_id=uuid.uuid4().hex,
            timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            status=ProcessingStatus.ERROR,
            provider=ProviderInfo(
                model=s.model, endpoint_path=s.chat_path, prompt_version=PROMPT_VERSION,
                strict_schema_used=s.strict_schema and s.json_mode, reasoning_effort=s.reasoning_effort,
            ),
        )

    async def _inspect(self, image: Any, options: InspectionOptions) -> InspectionResult:
        s = self.settings
        rec = MetricsRecorder()
        deadline = time.monotonic() + s.total_deadline_s
        result = self._new_result()
        out = InspectionResult(perception=result)
        try:
            with Stopwatch() as sw:
                loaded = await asyncio.to_thread(load_image, image, settings=s,
                                                 color_space=options.color_space, name=options.name)
            rec.set("image_load_s", sw.elapsed)
            rgb = loaded.as_array()
            out.original_rgb, out.source_bytes, out.source_format = rgb, loaded.source_bytes, loaded.source_format
            w, h = loaded.size
            result.image = ImageInfo(name=loaded.name, sha256=loaded.sha256, source_format=loaded.source_format,
                                     original_width=w, original_height=h,
                                     exif_orientation=loaded.exif_orientation, transforms=list(loaded.transforms))
            if all(low == high for low, high in loaded.rgb.getextrema()):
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
            if reason := recapture_reason(result.image_quality):
                raise ImageRecaptureRequired(reason)

            if self._client is None:  # pragma: no cover - guarded by inspect()
                raise RuntimeError("Engine client not initialised")
            try:
                response = await self._client.complete(
                    system=SYSTEM_PROMPT, text=EXTRACT_PROMPT,
                    images=[ImagePart(prepared.data, prepared.mime_type, prepared.filename)],
                    json_schema=extraction_json_schema(), deadline=deadline)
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

            with Stopwatch() as sw:
                try:
                    data, parse_flags = parse_model_json(response.text)
                except ResponseParseError as exc:
                    if response.truncated:
                        raise ResponseParseError(
                            "Model response was truncated and is not valid JSON; increase ABBY_MAX_OUTPUT_TOKENS"
                        ) from exc
                    raise
            rec.set("json_parse_s", sw.elapsed)
            if response.truncated:
                parse_flags.append("response_truncated")

            with Stopwatch() as sw:
                extraction = build_extraction(data, w, h, s)
                apply_extraction(result, extraction)
                if result.device is not None:
                    result.device.name = options.device_name
                result.response_flags = parse_flags + [f for f in result.response_flags if f not in parse_flags]
                sort_and_number(result)
            rec.set("coordinates_s", sw.elapsed)

            if options.verify and s.verify_max_calls > 0:
                result.provider.verify_prompt_version = VERIFY_PROMPT_VERSION
                with Stopwatch() as sw:
                    outcomes = await verify_observations(result, rgb, self._client, s, deadline=deadline)
                rec.set("verification_api_s", sw.elapsed)
                for o in outcomes:
                    if o.response is not None:
                        rec.record_response(o.response, verification=True)
                    elif o.error is not None:
                        rec.record_error(o.error, verification=True)

            assess(result, s)

            if options.annotate:
                with Stopwatch() as sw:
                    out.annotated_bgr = await asyncio.to_thread(annotate, rgb, result)
                rec.set("annotation_s", sw.elapsed)
        except PanelSightError as exc:
            self._set_error(result, exc.code, str(exc))
        except Exception as exc:  # unexpected: keep batch alive, never leak secrets
            log.exception("Unexpected inspection failure")
            self._set_error(result, "internal_error", f"{type(exc).__name__}: {exc}")
        finally:
            result.metrics = rec.finalize()
        return out

    def _set_error(self, result: PerceptionResult, code: str, message: str) -> None:
        result.error = ErrorInfo(code=code, message=redact(message, self.settings.secrets())[:1000])
        result.status = ProcessingStatus.ERROR
        log.error("Inspection %s failed with code %s", result.inspection_id, code)
