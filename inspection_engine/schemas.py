"""Pydantic data contracts.

Two layers:
1. Provider models: the compact JSON the model returns (validated leniently, then
   semantically checked in validation.py so malformed items are preserved and flagged).
2. Application models: the versioned result `panelsight.perception.v1`.
"""
from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .coordinates import AI_BOX_FORMAT, PIXEL_BOX_FORMAT

SCHEMA_VERSION = "panelsight.perception.v1"

ObservationStatus = Literal["ok", "unreadable", "ambiguous", "occluded"]
OBSERVATION_STATUSES: tuple[str, ...] = ("ok", "unreadable", "ambiguous", "occluded")
RowState = Literal["present", "empty", "not_visible", "partial"]
ROW_STATES: tuple[str, ...] = ("present", "empty", "not_visible", "partial")
Severity = Literal["info", "review", "error"]


# --------------------------------------------------------------------------
# Provider (model) response - compact
# --------------------------------------------------------------------------
class ProviderObservation(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str | None = None
    box: list[float] | None = None
    status: ObservationStatus = "ok"


class ProviderDevice(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str | None = None
    box: list[float] | None = None
    id_box: list[float] | None = None
    status: ObservationStatus = "ok"


class ProviderRows(BaseModel):
    model_config = ConfigDict(extra="ignore")
    upper: RowState | None = None
    lower: RowState | None = None


class ProviderResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")
    device: ProviderDevice | None = None
    upper: list[ProviderObservation] = Field(default_factory=list)
    lower: list[ProviderObservation] = Field(default_factory=list)
    unassigned: list[ProviderObservation] = Field(default_factory=list)
    rows: ProviderRows | None = None
    devices: int | None = None
    issues: list[str] = Field(default_factory=list)


class VerificationResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str | None = None
    status: ObservationStatus


# --------------------------------------------------------------------------
# Application result - panelsight.perception.v1
# --------------------------------------------------------------------------
class ProcessingStatus(str, Enum):
    COMPLETE = "COMPLETE"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    ERROR = "ERROR"


class VerificationRecord(BaseModel):
    outcome: Literal["confirmed", "resolved", "conflict", "unresolved", "failed", "skipped"]
    reason: str | None = None
    response_text: str | None = None
    response_status: str | None = None
    error: str | None = None
    crop_box_px: list[int] | None = None
    latency_s: float | None = None
    prompt_version: str | None = None


class Provenance(BaseModel):
    source: Literal["primary_extraction"] = "primary_extraction"
    primary_text: str | None = None
    primary_status: ObservationStatus | None = None
    verification: VerificationRecord | None = None


class Observation(BaseModel):
    """A single localized observation (device ID label or ferrule)."""

    obs_id: str
    kind: Literal["device_id", "ferrule"]
    row: Literal["upper", "lower", "unassigned"] | None = None
    text: str | None = None
    status: ObservationStatus
    box_px: list[int] | None = None
    box_ai: list[float] | None = None
    raw_box: list | None = None
    box_valid: bool = False
    candidates: list[str] = Field(default_factory=list)
    extraction_flags: list[str] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)
    needs_review: bool = False
    provenance: Provenance = Field(default_factory=Provenance)


class DeviceRecord(BaseModel):
    obs_id: str = "DEVICE"
    name: str | None = None
    status: ObservationStatus = "ok"
    box_px: list[int] | None = None
    box_ai: list[float] | None = None
    raw_box: list | None = None
    box_valid: bool = False
    extraction_flags: list[str] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)
    needs_review: bool = False


class Issue(BaseModel):
    code: str
    severity: Severity
    message: str
    obs_id: str | None = None


class ImageInfo(BaseModel):
    name: str
    sha256: str
    source_format: str | None = None
    original_width: int
    original_height: int
    sent_width: int | None = None
    sent_height: int | None = None
    scale_x: float | None = None
    scale_y: float | None = None
    exif_orientation: int | None = None
    transforms: list[str] = Field(default_factory=list)


class ImageQuality(BaseModel):
    blur_score: float | None = None
    mean_brightness: float | None = None
    clipped_fraction: float | None = None
    dark_fraction: float | None = None
    warnings: list[str] = Field(default_factory=list)
    thresholds_provisional: bool = True


class CoordinateConventions(BaseModel):
    ai_box: str = AI_BOX_FORMAT
    box_px: str = PIXEL_BOX_FORMAT
    sort_order: str = "upper and lower rows independently left-to-right by box center x"


class ProviderInfo(BaseModel):
    name: Literal["ABBY"] = "ABBY"
    model: str
    endpoint_path: str
    prompt_version: str
    verify_prompt_version: str | None = None
    json_mode_used: bool | None = None
    strict_schema_used: bool = False
    reasoning_effort: str | None = None
    response_model: str | None = None
    finish_reason: str | None = None


class VerificationSummary(BaseModel):
    enabled: bool = False
    candidates: int = 0
    calls: int = 0
    resolved: int = 0
    confirmed: int = 0
    conflicts: int = 0
    unresolved: int = 0
    failed: int = 0
    skipped: int = 0


class Metrics(BaseModel):
    image_load_s: float | None = None
    preprocess_s: float | None = None
    primary_api_s: float | None = None
    json_parse_s: float | None = None
    coordinates_s: float | None = None
    verification_api_s: float | None = None
    annotation_s: float | None = None
    export_s: float | None = None
    total_s: float | None = None
    api_requests: int = 0
    successful_api_requests: int = 0
    failed_api_requests: int = 0
    retries: int = 0
    verification_calls: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_tokens: int | None = None
    reasoning_tokens: int | None = None
    total_tokens: int | None = None
    token_usage_coverage: dict[str, int] = Field(default_factory=dict)
    token_usage_source: Literal["provider_reported", "partially_reported", "unavailable"] = "unavailable"


class ErrorInfo(BaseModel):
    code: str
    message: str


class RowStates(BaseModel):
    upper: RowState | None = None
    lower: RowState | None = None


class PerceptionResult(BaseModel):
    schema_version: Literal["panelsight.perception.v1"] = SCHEMA_VERSION
    inspection_id: str
    timestamp: str
    status: ProcessingStatus
    image: ImageInfo | None = None
    coordinates: CoordinateConventions = Field(default_factory=CoordinateConventions)
    device: DeviceRecord | None = None
    device_id: Observation | None = None
    upper: list[Observation] = Field(default_factory=list)
    lower: list[Observation] = Field(default_factory=list)
    unassigned: list[Observation] = Field(default_factory=list)
    rows: RowStates = Field(default_factory=RowStates)
    devices_reported: int | None = None
    model_issues: list[str] = Field(default_factory=list)
    response_flags: list[str] = Field(default_factory=list)
    issues: list[Issue] = Field(default_factory=list)
    image_quality: ImageQuality = Field(default_factory=ImageQuality)
    verification: VerificationSummary = Field(default_factory=VerificationSummary)
    provider: ProviderInfo
    metrics: Metrics = Field(default_factory=Metrics)
    error: ErrorInfo | None = None

    def observations(self) -> list[Observation]:
        """All text observations in deterministic order."""
        out: list[Observation] = []
        if self.device_id is not None:
            out.append(self.device_id)
        return out + list(self.upper) + list(self.lower) + list(self.unassigned)

    def ferrules(self) -> list[Observation]:
        return list(self.upper) + list(self.lower) + list(self.unassigned)
