"""Phase 3 orchestration over the existing Phase 1 and Phase 2 engines."""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

from inspection_engine import AdvancedInspectionEngine, AdvancedInspectionOptions, ProcessingStatus
from inspection_engine.engine import InspectionEngine
from spatial_engine import analyze_spatial, load_spatial_config

from .inference import execute_plan
from .planner import build_plan
from .schemas import AdaptiveConfig, VerificationEvidence


async def verify_existing(perception, spatial, image, config=None, *, client=None, deadline=None,
                          secrets=(), **planning_options) -> VerificationEvidence:
    """Verify committed evidence; makes no call when disabled or no targets fit."""
    start = time.monotonic()
    plan = await asyncio.to_thread(build_plan, perception, spatial, image, config,
                                   **planning_options)
    return await execute_plan(plan, perception, spatial, image, client, deadline=deadline, secrets=secrets,
                              planning_s=round(time.monotonic() - start, 6))


@dataclass
class AdaptiveInspectionResult:
    primary: object
    spatial: object | None
    verification: VerificationEvidence | None

    @property
    def needs_review(self) -> bool:
        return (self.primary.status != ProcessingStatus.COMPLETE or self.spatial is None
                or self.spatial.needs_review or self.verification is None or self.verification.needs_review)


class AdaptiveInspectionEngine:
    """One primary inference followed by optional targeted verification.

    The existing transport can be injected for offline tests. A shared async context
    keeps the connection pool open across inspections.
    """

    def __init__(self, settings=None, *, config: AdaptiveConfig | None = None, spatial_config=None, client=None):
        self.primary = AdvancedInspectionEngine(settings, client=client)
        self.config = config or AdaptiveConfig()
        self.spatial_config = load_spatial_config(spatial_config)

    async def __aenter__(self):
        await self.primary.__aenter__()
        return self

    async def __aexit__(self, *exc):
        await self.primary.aclose()

    async def inspect(self, image, options: AdvancedInspectionOptions | None = None, *, orientations=None,
                      reference_model=None, device_mapping=None, expected_reference=None):
        if self.primary._client is None:
            async with self:
                return await self._inspect(image, options, orientations, reference_model, device_mapping,
                                           expected_reference)
        return await self._inspect(image, options, orientations, reference_model, device_mapping, expected_reference)

    async def _inspect(self, image, options, orientations, reference_model, device_mapping, expected_reference):
        deadline = time.monotonic() + self.primary.settings.total_deadline_s
        primary = await self.primary.inspect(image, options)
        if primary.status == ProcessingStatus.ERROR or primary.original_rgb is None:
            return AdaptiveInspectionResult(primary, None, None)
        original = primary.source_bytes if primary.source_bytes is not None else primary.original_rgb
        spatial = await asyncio.to_thread(analyze_spatial, primary.perception, self.spatial_config,
                                          image=original, orientations=orientations)
        evidence = await verify_existing(primary.perception, spatial, original, self.config,
            client=self.primary._client, deadline=deadline, secrets=self.primary.settings.secrets(),
            reference_model=reference_model, device_mapping=device_mapping, expected_reference=expected_reference,
            spatial_config=self.spatial_config)
        return AdaptiveInspectionResult(primary, spatial, evidence)

    def inspect_sync(self, image, options: AdvancedInspectionOptions | None = None, **kwargs):
        InspectionEngine._ensure_no_running_loop("inspect_sync", "await engine.inspect(...)")
        return asyncio.run(self.inspect(image, options, **kwargs))
