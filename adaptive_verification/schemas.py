"""Versioned Phase 3 contracts. Coordinates are half-open pixel edges."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

from spatial_engine.schemas import SourcePerceptionRef, sha256_json

Task = Literal["device_label", "device_structure", "ferrule_ocr", "association", "localization", "duplicate_check"]
Box = tuple[float, float, float, float]
PixelBox = tuple[int, int, int, int]
Row = Literal["upper", "lower"]
Outcome = Literal["confirmed", "resolved", "conflict", "unresolved", "failed", "skipped"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, frozen=True)


class AdaptiveConfig(Model):
    """Limits apply per crop; completion limits exclude the primary completion."""
    enabled: bool = False
    max_calls: int = Field(2, ge=0, le=20)
    max_http_attempts: int = Field(4, ge=0, le=100)
    max_targets: int = Field(24, ge=0, le=256)
    max_targets_per_batch: int = Field(12, ge=1, le=64)
    max_images_per_batch: int = Field(4, ge=1, le=16)
    max_output_tokens: int = Field(1800, ge=128, le=16384)
    max_total_output_tokens: int = Field(3600, ge=0, le=65536)
    timeout_s: float = Field(60, gt=0, le=600)
    max_source_pixels: int = Field(8_000_000, ge=256, le=80_000_000)
    min_side_px: int = Field(12, ge=1, le=512)
    max_side_px: int = Field(1600, ge=16, le=8192)
    max_roi_pixels: int = Field(1_500_000, ge=256, le=80_000_000)
    max_png_bytes: int = Field(2_000_000, ge=256, le=30_000_000)
    max_batch_bytes: int = Field(6_000_000, ge=256, le=60_000_000)
    max_batch_pixels: int = Field(4_000_000, ge=256, le=80_000_000)
    padding_fraction: float = Field(0.18, ge=0, le=1)
    min_padding_px: int = Field(6, ge=0, le=256)
    context_padding_fraction: float = Field(0.08, ge=0, le=1)
    group_gap_px: int = Field(16, ge=0, le=512)
    max_group_area_ratio: float = Field(1.6, ge=1, le=10)
    min_blur_score: float = Field(8, ge=0)
    max_dark_fraction: float = Field(0.95, ge=0, le=1)
    max_bright_fraction: float = Field(0.98, ge=0, le=1)
    upscale: float = Field(1, ge=1, le=2)

    @model_validator(mode="after")
    def dimensions(self):
        if self.min_side_px > self.max_side_px:
            raise ValueError("Minimum side exceeds maximum side")
        return self


class Quality(Model):
    blur_score: float
    mean_brightness: float
    dark_fraction: float
    bright_fraction: float
    warnings: tuple[str, ...] = ()


class Target(Model):
    obs_id: str
    tasks: tuple[Task, ...]
    reasons: tuple[str, ...]
    priority: int
    anchor_px: PixelBox | None = None
    search_px: PixelBox | None = None
    region_px: PixelBox | None = None
    quality: Quality | None = None
    estimated_source_pixels: int = 0
    angle_deg: float = 0
    candidate_devices: tuple[str, ...] = ()
    related_observations: tuple[str, ...] = ()
    reference_slots: tuple[str, ...] = ()
    decision: Literal["verify", "skip"] = "skip"
    skip_reason: str | None = None
    roi_id: str | None = None
    estimated_output_tokens: int = 0


class Roi(Model):
    roi_id: str
    source_box: PixelBox
    width: int
    height: int
    # Homogeneous transform from original pixel edges to ROI pixel edges.
    source_to_roi: tuple[tuple[float, float, float], ...]
    png_sha256: str
    png_bytes: int
    quality: Quality
    target_ids: tuple[str, ...]
    angle_deg: float
    scale: tuple[float, float]


class Batch(Model):
    batch_id: str
    roi_ids: tuple[str, ...]
    target_ids: tuple[str, ...]
    max_output_tokens: int


class Plan(Model):
    schema_version: Literal["panelsight.adaptive_plan.v1"] = "panelsight.adaptive_plan.v1"
    source: SourcePerceptionRef
    spatial_sha256: str
    config: AdaptiveConfig
    reference_model_sha256: str | None = None
    targets: tuple[Target, ...] = Field(max_length=1280)
    rois: tuple[Roi, ...] = Field(max_length=256)
    batches: tuple[Batch, ...] = Field(max_length=20)
    clean_observations: int
    plan_sha256: str = ""

    def digest(self) -> str:
        return sha256_json(self.model_dump(mode="json", exclude={"plan_sha256"}))

    def require_integrity(self) -> None:
        if self.plan_sha256 != self.digest():
            raise ValueError("Adaptive plan integrity mismatch")
        targets = {t.obs_id: t for t in self.targets}
        rois = {r.roi_id: r for r in self.rois}
        if len(targets) != len(self.targets) or len(rois) != len(self.rois):
            raise ValueError("Duplicate adaptive target or ROI")
        selected = {t.obs_id for t in self.targets if t.decision == "verify"}
        if any(not t.tasks or len(set(t.tasks)) != len(t.tasks)
               or (t.decision == "skip" and (not t.skip_reason or t.roi_id is not None))
               or (t.decision == "verify" and (not t.region_px or not t.roi_id or t.skip_reason))
               for t in self.targets):
            raise ValueError("Adaptive target decisions are inconsistent")
        if len({b.batch_id for b in self.batches}) != len(self.batches):
            raise ValueError("Duplicate adaptive batch IDs")
        if (not self.config.enabled and (selected or self.batches)) or len(selected) > self.config.max_targets:
            raise ValueError("Adaptive target budget exceeded")
        roi_targets = [i for r in self.rois for i in r.target_ids]
        batch_targets = [i for b in self.batches for i in b.target_ids]
        batch_rois = [i for b in self.batches for i in b.roi_ids]
        if (len(roi_targets) != len(set(roi_targets)) or set(roi_targets) != selected
                or len(batch_targets) != len(set(batch_targets)) or set(batch_targets) != selected
                or len(batch_rois) != len(set(batch_rois)) or set(batch_rois) != set(rois)
                or any(targets[i].roi_id != r.roi_id for r in self.rois for i in r.target_ids)):
            raise ValueError("Adaptive target and ROI references disagree")
        cfg = self.config
        if (len(self.batches) > min(cfg.max_calls, cfg.max_http_attempts)
                or sum(b.max_output_tokens for b in self.batches) > cfg.max_total_output_tokens):
            raise ValueError("Adaptive request budget exceeded")
        for b in self.batches:
            if (not b.roi_ids or len(b.roi_ids) > cfg.max_images_per_batch
                    or not b.target_ids or len(b.target_ids) > cfg.max_targets_per_batch
                    or not 128 <= b.max_output_tokens <= cfg.max_output_tokens
                    or set(b.target_ids) != {i for rid in b.roi_ids for i in rois[rid].target_ids}
                    or sum(rois[rid].png_bytes for rid in b.roi_ids) > cfg.max_batch_bytes
                    or sum(rois[rid].width * rois[rid].height for rid in b.roi_ids) > cfg.max_batch_pixels):
                raise ValueError("Adaptive batch limits or references are invalid")
        for r in self.rois:
            x0, y0, x1, y1 = r.source_box
            if (not self.source.image_width or not self.source.image_height
                    or not 0 <= x0 < x1 <= self.source.image_width
                    or not 0 <= y0 < y1 <= self.source.image_height
                    or not cfg.min_side_px <= min(r.width, r.height)
                    or max(r.width, r.height) > cfg.max_side_px
                    or r.width * r.height > cfg.max_roi_pixels or r.png_bytes > cfg.max_png_bytes
                    or (x1 - x0) * (y1 - y0) > cfg.max_source_pixels):
                raise ValueError("Adaptive ROI limits are invalid")
            if not r.target_ids or any(not targets[i].region_px or
                    not (x0 <= targets[i].region_px[0] < targets[i].region_px[2] <= x1
                         and y0 <= targets[i].region_px[1] < targets[i].region_px[3] <= y1) for i in r.target_ids):
                raise ValueError("Adaptive ROI does not contain its target regions")


class Finding(Model):
    """Untrusted model output. Boxes are in the named ROI's pixel coordinates."""
    obs_id: str = Field(max_length=200)
    roi_id: str = Field(max_length=100)
    text: str | None = Field(default=None, max_length=256)
    ocr_status: Literal["ok", "unreadable", "ambiguous", "occluded", "unavailable"] | None = None
    box: Box | None = None
    visibility: Literal["readable", "unreadable", "empty", "occluded", "inconclusive"] | None = None
    expected_area: Literal["visible", "partial", "not_visible", "uncertain"] | None = None
    absence_evidence: StrictBool = False
    parent_device_obs_id: str | None = Field(default=None, max_length=200)
    row: Row | None = None
    connection_visible: StrictBool = False
    device_visibility: Literal["visible", "partial", "uncertain"] | None = None
    boundary: Literal["clear", "ambiguous", "uncertain"] | None = None
    duplicate_status: Literal["same", "distinct", "uncertain"] | None = None
    duplicate_of: str | None = Field(default=None, max_length=200)

    @field_validator("box", mode="before")
    @classmethod
    def numeric_box(cls, value):
        if value is not None and (not isinstance(value, (list, tuple)) or len(value) != 4
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in value)):
            raise ValueError("Box must contain four numbers")
        return value


class Findings(Model):
    findings: tuple[Finding, ...] = Field(max_length=64)


class TaskDecision(Model):
    task: Task
    outcome: Outcome
    reason: str
    source_box_px: PixelBox | None = None
    review_required: bool = True


class Decision(Model):
    obs_id: str
    outcome: Outcome
    reason: str
    finding: Finding | None = None
    source_box_px: PixelBox | None = None
    review_required: bool = True
    tasks: tuple[TaskDecision, ...] = ()


class CallRecord(Model):
    batch_id: str
    outcome: Literal["ok", "failed", "invalid", "deadline", "budget"]
    attempts: int = 0
    attempts_reported: bool = True
    retries: int = 0
    latency_s: float = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_tokens: int | None = None
    reasoning_tokens: int | None = None
    total_tokens: int | None = None
    error_code: str | None = None


class VerificationMetrics(Model):
    planning_s: float | None = None
    roi_preparation_s: float = 0
    reconciliation_s: float = 0
    execution_s: float = 0


class VerificationEvidence(Model):
    schema_version: Literal["panelsight.adaptive_verification.v1"] = "panelsight.adaptive_verification.v1"
    source: SourcePerceptionRef
    spatial_sha256: str
    plan: Plan
    decisions: tuple[Decision, ...] = Field(max_length=1280)
    calls: tuple[CallRecord, ...] = Field(max_length=20)
    source_review_reasons: tuple[str, ...] = ()
    needs_review: bool
    metrics: VerificationMetrics = Field(default_factory=VerificationMetrics)
    evidence_sha256: str = ""

    def digest(self) -> str:
        return sha256_json(self.model_dump(mode="json", exclude={"evidence_sha256"}))

    def require_integrity(self) -> None:
        self.plan.require_integrity()
        if self.evidence_sha256 != self.digest() or self.source != self.plan.source or (
                self.spatial_sha256 != self.plan.spatial_sha256):
            raise ValueError("Adaptive evidence integrity mismatch")
        targets = {t.obs_id: t for t in self.plan.targets}
        if len(self.decisions) != len(targets) or {d.obs_id for d in self.decisions} != set(targets):
            raise ValueError("Adaptive decision references disagree")
        if any(tuple(t.task for t in d.tasks) != targets[d.obs_id].tasks for d in self.decisions):
            raise ValueError("Adaptive decision tasks disagree")
        if (len(self.calls) != len(self.plan.batches)
                or {c.batch_id for c in self.calls} != {b.batch_id for b in self.plan.batches}
                or self.needs_review != (bool(self.source_review_reasons) or any(d.review_required for d in self.decisions))):
            raise ValueError("Adaptive diagnostics disagree")
