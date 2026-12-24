"""Versioned spatial evidence contract: panelsight.spatial.v1.

The contract is additive. It references PerceptionV2 observation identifiers and
never modifies the PerceptionV2 result. Physical association is derived from
geometry only; OCR text is carried for traceability and is never an input.
"""
from __future__ import annotations

import hashlib
import json
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

SPATIAL_SCHEMA_VERSION = "panelsight.spatial.v1"
SPATIAL_ALGORITHM_VERSION = "panelsight.spatial.algorithm.1.0.0"

Row = Literal["upper", "lower"]
Location = Literal["device.upper", "device.lower", "device.unassigned", "partial.upper", "partial.lower",
                   "partial.unassigned", "global.unassigned"]


class SpatialModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class AssociationStatus(str, Enum):
    PROVIDER_SUPPORTED = "provider_supported"
    GEOMETRY_SUPPORTED = "geometry_supported"
    CONFLICTING = "conflicting"
    AMBIGUOUS = "ambiguous"
    UNASSIGNED = "unassigned"
    INVALID_GEOMETRY = "invalid_geometry"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


ACCEPTED_STATUSES = frozenset({AssociationStatus.PROVIDER_SUPPORTED, AssociationStatus.GEOMETRY_SUPPORTED})


class Reason(str, Enum):
    FERRULE_BOX_INVALID = "FERRULE_BOX_INVALID"
    DEVICE_BOX_INVALID = "DEVICE_BOX_INVALID"
    NO_PLAUSIBLE_DEVICE = "NO_PLAUSIBLE_DEVICE"
    HORIZONTAL_GATE = "HORIZONTAL_GATE"
    VERTICAL_GATE = "VERTICAL_GATE"
    ROW_SIDE_GATE = "ROW_SIDE_GATE"
    DEVICE_MARGIN_TOO_SMALL = "DEVICE_MARGIN_TOO_SMALL"
    ROW_MARGIN_TOO_SMALL = "ROW_MARGIN_TOO_SMALL"
    BOUNDARY_ZONE = "BOUNDARY_ZONE"
    COST_ABOVE_LIMIT = "COST_ABOVE_LIMIT"
    BEST_DEVICE_NOT_ELIGIBLE = "BEST_DEVICE_NOT_ELIGIBLE"
    COMPETING_PARTIAL_DEVICE = "COMPETING_PARTIAL_DEVICE"
    AMBIGUOUS_DEVICE_BOUNDARY = "AMBIGUOUS_DEVICE_BOUNDARY"
    UNCERTAIN_DEVICE_VISIBILITY = "UNCERTAIN_DEVICE_VISIBILITY"
    PROVIDER_PARENT_CONFLICT = "PROVIDER_PARENT_CONFLICT"
    PROVIDER_ROW_CONFLICT = "PROVIDER_ROW_CONFLICT"
    PROVIDER_PARENT_REJECTED_BY_GATES = "PROVIDER_PARENT_REJECTED_BY_GATES"
    ROW_STATE_CONFLICT = "ROW_STATE_CONFLICT"
    ROW_VISIBILITY_UNCERTAIN = "ROW_VISIBILITY_UNCERTAIN"
    PHASE1_UNCERTAIN_ASSOCIATION = "PHASE1_UNCERTAIN_ASSOCIATION"
    PHASE1_DUPLICATE_DETECTION = "PHASE1_DUPLICATE_DETECTION"
    OVERLAPPING_DEVICE_REGIONS = "OVERLAPPING_DEVICE_REGIONS"
    CANDIDATE_LIMIT_APPLIED = "CANDIDATE_LIMIT_APPLIED"


class SpatialIssueCode(str, Enum):
    PERCEPTION_ERROR = "PERCEPTION_ERROR"
    NO_ELIGIBLE_DEVICES = "NO_ELIGIBLE_DEVICES"
    DEVICE_BOX_INVALID = "DEVICE_BOX_INVALID"
    DEVICE_NOT_ELIGIBLE = "DEVICE_NOT_ELIGIBLE"
    OVERLAPPING_DEVICES = "OVERLAPPING_DEVICES"
    ASSOCIATION_REVIEW = "ASSOCIATION_REVIEW"
    ORIENTATION_NOT_APPLIED = "ORIENTATION_NOT_APPLIED"
    IMAGE_MISMATCH = "IMAGE_MISMATCH"
    MISSING_IMAGE_IDENTITY = "MISSING_IMAGE_IDENTITY"


class SpatialIssue(SpatialModel):
    code: SpatialIssueCode
    message: str
    obs_id: str | None = None
    severity: Literal["info", "review"] = "review"


class SourcePerceptionRef(SpatialModel):
    """Exact identity of the consumed PerceptionV2 result."""
    schema_version: Literal["panelsight.perception.v2"] = "panelsight.perception.v2"
    inspection_id: str
    timestamp: str
    image_name: str | None = None
    image_sha256: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    image_width: int | None = Field(None, ge=1)
    image_height: int | None = Field(None, ge=1)
    perception_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class Transform(SpatialModel):
    method: Literal["axis_aligned_bbox", "rotation_about_box_centre"]
    angle_deg: float = 0.0
    angle_source: Literal["none", "supplied", "opencv_line_estimate"] = "none"
    limitations: list[str] = Field(default_factory=list)


class RegionBox(SpatialModel):
    """Float pixel box [x0, y0, x1, y1] (clipped to the image when known) plus device-relative form."""
    box_px: list[float] = Field(min_length=4, max_length=4)
    box_rel: list[float] = Field(min_length=4, max_length=4)


class DeviceRegions(SpatialModel):
    body: RegionBox
    label: RegionBox | None = None
    upper: RegionBox
    lower: RegionBox
    upper_row_limit_v: float
    lower_row_limit_v: float


class DeviceFrameRecord(SpatialModel):
    device_obs_id: str
    location: Literal["devices", "partial_devices"]
    device_type: str
    box_px: list[int] | None = None
    eligibility: Literal["eligible", "competitor_only", "unusable"]
    eligibility_reasons: list[str] = Field(default_factory=list)
    reliability: Literal["reliable", "degraded", "unusable"]
    uncertainty: float = Field(ge=0, le=1)
    uncertainty_reasons: list[str] = Field(default_factory=list)
    transform: Transform | None = None
    regions: DeviceRegions | None = None
    neighbours: list[str] = Field(default_factory=list)


class BoundaryZone(SpatialModel):
    device_obs_ids: list[str] = Field(min_length=2, max_length=2)
    kind: Literal["shared_edge", "body_overlap"]
    box_px: list[float] = Field(min_length=4, max_length=4)


class Features(SpatialModel):
    """Device-relative measurements of one ferrule against one device."""
    u: float
    v: float
    box_rel: list[float] = Field(min_length=4, max_length=4)
    horizontal_overlap: float = Field(ge=0, le=1)
    horizontal_displacement: float = Field(ge=0)
    signed_displacement_u: float
    distance_upper_boundary: float
    distance_lower_boundary: float
    row_side: Literal["upper", "lower", "ambiguous"]


class CostComponents(SpatialModel):
    """Weighted contributions; cost = sum of these values."""
    horizontal: float
    boundary: float
    row: float
    overlap: float
    uncertainty: float


class AssociationCandidate(SpatialModel):
    device_obs_id: str
    row: Row
    device_eligibility: Literal["eligible", "competitor_only", "unusable"]
    passed_gates: bool
    rejection_reasons: list[Reason] = Field(default_factory=list)
    rank: int | None = None
    provider_parent_match: bool
    provider_row_match: bool | None = None
    features: Features | None = None
    components: CostComponents | None = None
    cost: float | None = None

    @model_validator(mode="after")
    def _consistency(self):
        if self.passed_gates != (self.cost is not None):
            raise ValueError("Exactly the gate-passing candidates carry a cost")
        if self.passed_gates and self.rejection_reasons:
            raise ValueError("Gate-passing candidates cannot have rejection reasons")
        if (self.rank is not None) != self.passed_gates:
            raise ValueError("Only gate-passing candidates are ranked")
        return self


class FerruleAssociation(SpatialModel):
    obs_id: str
    location: Location
    source_path: str
    ocr_text: str | None = Field(None, description="Informational only; never used for association")
    ocr_used_for_association: Literal[False] = False
    phase1_association: Literal["provider_observed", "uncertain", "unassigned"]
    original_parent_device_id: str | None = None
    provider_parent_device_id: str | None = None
    provider_row: Literal["upper", "lower", "unassigned"] | None = None
    ferrule_box_px: list[int] | None = None
    candidates: list[AssociationCandidate] = Field(default_factory=list, max_length=256)
    candidate_parent_device_ids: list[str] = Field(default_factory=list)
    candidate_rows: list[Row] = Field(default_factory=list)
    best_device_obs_id: str | None = None
    best_row: Row | None = None
    selected_parent_device_id: str | None = None
    selected_row: Row | None = None
    status: AssociationStatus
    cost: float | None = None
    components: CostComponents | None = None
    device_margin: float | None = None
    row_margin: float | None = None
    relative: Features | None = None
    reasons: list[Reason] = Field(default_factory=list)
    needs_review: bool
    evidence_basis: Literal["label_box_geometry"] = "label_box_geometry"
    connectivity_proven: Literal[False] = False

    @model_validator(mode="after")
    def _consistency(self):
        accepted = self.status in ACCEPTED_STATUSES
        if accepted != (self.selected_parent_device_id is not None and self.selected_row is not None):
            raise ValueError("Selected parent and row are present exactly for accepted associations")
        if (self.selected_parent_device_id is None) != (self.selected_row is None):
            raise ValueError("Selected parent and row must be set together")
        if accepted:
            if self.needs_review:
                raise ValueError("Accepted associations cannot require review")
            if (self.selected_parent_device_id != self.best_device_obs_id or self.selected_row != self.best_row):
                raise ValueError("Selection must equal the best ranked candidate")
            if self.status == AssociationStatus.PROVIDER_SUPPORTED and (
                    self.provider_parent_device_id != self.selected_parent_device_id):
                raise ValueError("Provider-supported status requires provider agreement")
        elif not self.needs_review:
            raise ValueError("Unresolved associations require review")
        if self.status == AssociationStatus.INVALID_GEOMETRY and self.ferrule_box_px is not None:
            raise ValueError("Invalid geometry requires a missing ferrule box")
        ids = [c.device_obs_id + ":" + c.row for c in self.candidates]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate candidates")
        return self


class AssociationSummary(SpatialModel):
    ferrules: int = 0
    accepted: int = 0
    by_status: dict[str, int] = Field(default_factory=dict)
    review_required: int = 0


class SpatialMetrics(SpatialModel):
    processing_s: float | None = None
    candidate_pairs_evaluated: int = 0


class SpatialEvidence(SpatialModel):
    schema_version: Literal["panelsight.spatial.v1"] = SPATIAL_SCHEMA_VERSION
    algorithm_version: str = SPATIAL_ALGORITHM_VERSION
    config_version: str
    config_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    spatial_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source: SourcePerceptionRef
    frames: list[DeviceFrameRecord] = Field(default_factory=list, max_length=128)
    boundary_zones: list[BoundaryZone] = Field(default_factory=list, max_length=8128)
    associations: list[FerruleAssociation] = Field(default_factory=list, max_length=1024)
    summary: AssociationSummary = Field(default_factory=AssociationSummary)
    issues: list[SpatialIssue] = Field(default_factory=list)
    needs_review: bool = False
    connectivity_proven: Literal[False] = False
    additional_ai_requests: Literal[0] = 0
    metrics: SpatialMetrics = Field(default_factory=SpatialMetrics)

    @model_validator(mode="after")
    def _identity(self):
        ids = [a.obs_id for a in self.associations]
        if len(ids) != len(set(ids)):
            raise ValueError("Association observation identifiers must be unique")
        frames = {f.device_obs_id: f for f in self.frames}
        if len(frames) != len(self.frames):
            raise ValueError("Device frames must be unique")
        for a in self.associations:
            for c in a.candidates:
                if c.device_obs_id not in frames:
                    raise ValueError("Candidate references an unknown device")
            if a.selected_parent_device_id is not None:
                frame = frames.get(a.selected_parent_device_id)
                if frame is None or frame.eligibility != "eligible":
                    raise ValueError("Only eligible devices can be selected")
                if not any(c.passed_gates and c.rank == 1 and c.device_obs_id == frame.device_obs_id
                           and c.row == a.selected_row for c in a.candidates):
                    raise ValueError("Selection must be the first gate-passing candidate")
        if self.summary.ferrules != len(self.associations) or self.summary.accepted != sum(
                a.status in ACCEPTED_STATUSES for a in self.associations):
            raise ValueError("Association summary does not match the evidence")
        for zone in self.boundary_zones:
            if any(d not in frames for d in zone.device_obs_ids):
                raise ValueError("Boundary zone references an unknown device")
        return self

    def canonical_dict(self) -> dict:
        """Deterministic content, excluding run-time metrics and the digest itself."""
        return self.model_dump(mode="json", exclude={"metrics", "spatial_sha256", "record_sha256"})

    def content_sha256(self) -> str:
        return sha256_json(self.canonical_dict())

    def verify_integrity(self) -> bool:
        return (self.spatial_sha256 == self.content_sha256() and
                self.record_sha256 == self.record_content_sha256())

    def record_content_sha256(self) -> str:
        """Digest of the complete record, including runtime metrics."""
        return sha256_json(self.model_dump(mode="json", exclude={"record_sha256"}))

    def association_for(self, obs_id: str) -> FerruleAssociation | None:
        return next((a for a in self.associations if a.obs_id == obs_id), None)


def sha256_json(data) -> str:
    text = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
