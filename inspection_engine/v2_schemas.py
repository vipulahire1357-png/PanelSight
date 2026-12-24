"""Versioned hierarchical perception contract. V1 remains unchanged."""
from __future__ import annotations

from enum import Enum
import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, model_validator

from .schemas import (
    CoordinateConventions, ErrorInfo, ImageInfo, ImageQuality, Metrics, ProcessingStatus, ProviderInfo,
)

SCHEMA_VERSION_V2 = "panelsight.perception.v2"
DeviceProfile = Literal["terminal_block", "mcb", "fuse", "auto"]
DeviceType = Literal["terminal_block", "mcb", "fuse", "vmr", "other", "unknown"]
OCRStatus = Literal["ok", "unreadable", "ambiguous", "occluded", "unavailable"]
LabelVisibility = Literal["present", "absent", "not_visible", "uncertain"]
AreaVisibility = Literal["visible", "partial", "not_visible", "uncertain"]
RowVisibility = Literal["present", "empty", "not_visible", "partial", "uncertain"]
Row = Literal["upper", "lower", "unassigned"]


class IssueCode(str, Enum):
    NO_LABEL = "NO_LABEL"
    UNREADABLE_LABEL = "UNREADABLE_LABEL"
    AMBIGUOUS_LABEL = "AMBIGUOUS_LABEL"
    LABEL_NOT_VISIBLE = "LABEL_NOT_VISIBLE"
    UNCERTAIN_LABEL = "UNCERTAIN_LABEL"
    PARTIAL_DEVICE = "PARTIAL_DEVICE"
    UNCERTAIN_VISIBILITY = "UNCERTAIN_VISIBILITY"
    AMBIGUOUS_DEVICE_BOUNDARY = "AMBIGUOUS_DEVICE_BOUNDARY"
    UNCERTAIN_DEVICE_TYPE = "UNCERTAIN_DEVICE_TYPE"
    DUPLICATE_DEVICE_ID = "DUPLICATE_DEVICE_ID"
    DUPLICATE_DETECTION = "DUPLICATE_DETECTION"
    INVALID_BOX = "INVALID_BOX"
    MISSING_BOX = "MISSING_BOX"
    MALFORMED_OBSERVATION = "MALFORMED_OBSERVATION"
    MISSING_FIELD = "MISSING_FIELD"
    INVALID_FIELD = "INVALID_FIELD"
    UNREADABLE_FERRULE = "UNREADABLE_FERRULE"
    AMBIGUOUS_FERRULE = "AMBIGUOUS_FERRULE"
    UNASSIGNED = "UNASSIGNED"
    IMPLAUSIBLE_ASSOCIATION = "IMPLAUSIBLE_ASSOCIATION"
    ROW_CONFLICT = "ROW_CONFLICT"
    ROW_NOT_VISIBLE = "ROW_NOT_VISIBLE"
    ROW_PARTIAL = "ROW_PARTIAL"
    DEVICE_NOT_DETECTED = "DEVICE_NOT_DETECTED"
    PROVIDER_ISSUE = "PROVIDER_ISSUE"
    RESPONSE_TRUNCATED = "RESPONSE_TRUNCATED"
    RESPONSE_PARSE_WARNING = "RESPONSE_PARSE_WARNING"
    LIMIT_EXCEEDED = "LIMIT_EXCEEDED"


class V2Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class V2Issue(V2Model):
    code: IssueCode
    message: str
    severity: Literal["info", "review"] = "review"
    obs_id: str | None = None
    source_path: str | None = None


class BoxEvidence(V2Model):
    box_px: list[StrictInt] | None = None
    box_ai: list[StrictFloat] | None = None
    raw_box: list | None = None
    box_valid: bool = False

    @model_validator(mode="after")
    def check_box(self):
        if (self.box_px is None) != (self.box_ai is None):
            raise ValueError("Pixel and normalized coordinates must be provided together")
        if self.box_valid != (self.box_px is not None and self.box_ai is not None):
            raise ValueError("box_valid must agree with canonical coordinates")
        if self.box_px is not None:
            b = self.box_px
            if len(b) != 4 or min(b) < 0 or b[0] >= b[2] or b[1] >= b[3]:
                raise ValueError("Invalid pixel box")
        if self.box_ai is not None:
            b = self.box_ai
            if (len(b) != 4 or any(not math.isfinite(v) or not 0 <= v <= 1000 for v in b)
                    or b[0] >= b[2] or b[1] >= b[3]):
                raise ValueError("Invalid normalized box")
        return self


class ObservationProvenance(V2Model):
    source: Literal["primary_extraction"] = "primary_extraction"
    source_path: str
    raw_text: str | None = None
    raw_status: str | None = None


class V2Observation(BoxEvidence):
    obs_id: str
    kind: Literal["device_label", "ferrule"]
    parent_device_id: str | None = None
    candidate_parent_device_id: str | None = None
    row: Row | None = None
    association: Literal["provider_observed", "uncertain", "unassigned"]
    text: str | None = None
    status: OCRStatus
    candidates: list[str] = Field(default_factory=list)
    label_visibility: LabelVisibility | None = None
    expected_area: AreaVisibility | None = None
    absence_evidence: bool = False
    provenance: ObservationProvenance
    issues: list[IssueCode] = Field(default_factory=list)
    needs_review: bool = False

    @model_validator(mode="after")
    def check_label_absence(self):
        if self.label_visibility == "absent" and (
                self.expected_area != "visible" or not self.absence_evidence or
                self.text is not None or self.box_px is not None):
            raise ValueError("Absent labels require visible-area evidence")
        return self


class DeviceVisibility(V2Model):
    estimated_fraction: float | None = Field(default=None, ge=0, le=1)
    status: Literal["visible", "partial", "uncertain"]
    method: Literal["model_estimate"] = "model_estimate"
    calibrated: Literal[False] = False


class V2Rows(V2Model):
    upper: RowVisibility = "uncertain"
    lower: RowVisibility = "uncertain"


class V2Device(V2Model):
    obs_id: str
    device_type: DeviceType
    registered_device_name: str | None = None
    visibility: DeviceVisibility
    boundary: Literal["clear", "ambiguous", "uncertain"]
    boundary_evidence: Literal["physical_structure", "separator_or_marker", "integrated_poles",
                               "independent_holder", "uncertain"]
    device: BoxEvidence
    device_id: V2Observation
    upper: list[V2Observation] = Field(default_factory=list)
    lower: list[V2Observation] = Field(default_factory=list)
    unassigned: list[V2Observation] = Field(default_factory=list)
    rows: V2Rows = Field(default_factory=V2Rows)
    issues: list[IssueCode] = Field(default_factory=list)
    needs_review: bool = False
    source_path: str

    def observations(self) -> list[V2Observation]:
        return [self.device_id, *self.upper, *self.lower, *self.unassigned]


class ProviderEvidence(V2Model):
    """Untrusted provider text, redacted for configured credentials before storage."""
    text: str | None = None
    truncated: bool = False
    parsed: bool = False


class PerceptionV2(V2Model):
    schema_version: Literal["panelsight.perception.v2"] = SCHEMA_VERSION_V2
    inspection_id: str
    timestamp: str
    status: ProcessingStatus = ProcessingStatus.ERROR
    image: ImageInfo | None = None
    coordinates: CoordinateConventions = Field(default_factory=CoordinateConventions)
    profile: DeviceProfile = "auto"
    visibility_threshold: float = Field(default=0.75, ge=0, le=1)
    device_count: int = Field(default=0, ge=0)
    devices: list[V2Device] = Field(default_factory=list)
    partial_devices: list[V2Device] = Field(default_factory=list)
    unassigned: list[V2Observation] = Field(default_factory=list)
    issues: list[V2Issue] = Field(default_factory=list)
    raw_provider_evidence: ProviderEvidence = Field(default_factory=ProviderEvidence)
    provider: ProviderInfo
    image_quality: ImageQuality = Field(default_factory=ImageQuality)
    metrics: Metrics = Field(default_factory=Metrics)
    error: ErrorInfo | None = None

    def observations(self) -> list[V2Observation]:
        return [o for d in [*self.devices, *self.partial_devices] for o in d.observations()] + self.unassigned

    @model_validator(mode="after")
    def check_identity(self):
        if self.device_count != len(self.devices):
            raise ValueError("device_count must equal the number of detected devices")
        devices = [*self.devices, *self.partial_devices]
        ids = [d.obs_id for d in devices] + [o.obs_id for o in self.observations()]
        if len(ids) != len(set(ids)):
            raise ValueError("observation identifiers must be globally unique")
        for device in devices:
            if any(not (o.parent_device_id == device.obs_id and o.association == "provider_observed" and
                        o.candidate_parent_device_id is None or
                        o.parent_device_id is None and o.association == "uncertain" and
                        o.candidate_parent_device_id == device.obs_id) for o in device.observations()):
                raise ValueError("device observation parent mismatch")
            if device.device_id.kind != "device_label" or device.device_id.row is not None:
                raise ValueError("Invalid device label placement")
            for row in ("upper", "lower", "unassigned"):
                if any(o.kind != "ferrule" or o.row != row for o in getattr(device, row)):
                    raise ValueError("Invalid ferrule placement")
        if any(o.parent_device_id is not None for o in self.unassigned):
            raise ValueError("global observations must have no parent")
        if any(o.association not in ("unassigned", "uncertain") for o in self.unassigned):
            raise ValueError("global observations must be unassigned")
        device_ids = {d.obs_id for d in devices}
        if any(o.candidate_parent_device_id is not None and o.candidate_parent_device_id not in device_ids
               for o in self.observations()):
            raise ValueError("Unknown candidate device")
        if self.image:
            w, h = self.image.original_width, self.image.original_height
            for box in [d.device for d in devices] + self.observations():
                if box.box_px and (box.box_px[2] > w or box.box_px[3] > h):
                    raise ValueError("Pixel box exceeds image dimensions")
        return self
