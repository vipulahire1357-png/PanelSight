"""Versioned terminal slot contract: panelsight.terminal_slots.v1.

Identifier kinds are never interchangeable:
  * observation ID (e.g. "D01-U01") identifies one detection in one image;
  * device identification label (e.g. "X1") is OCR text, informational only;
  * reference slot ID (e.g. "REF-D01-U01") identifies an expected physical terminal
    position inside one exact Golden Reference version.
"""
from __future__ import annotations

import re
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .schemas import SourcePerceptionRef, sha256_json

SLOT_SCHEMA_VERSION = "panelsight.terminal_slots.v1"
SLOT_ALGORITHM_VERSION = "panelsight.terminal_slots.algorithm.1.0.0"
SLOT_ID_RE = re.compile(r"^[A-Z][A-Z0-9]{0,15}-D\d{2,}-[UL]\d{2,}$")
DEVICE_KEY_RE = re.compile(r"^[A-Z][A-Z0-9]{0,15}-D\d{2,}$")
Row = Literal["upper", "lower"]


class SlotModelBase(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)


# ----------------------------------------------------------------------------------- inputs
class TerminalInterval(StrictInput):
    """Horizontal extent of one physical terminal, device-relative (u) or pixel x."""
    start: float
    end: float

    @model_validator(mode="after")
    def _order(self):
        if not self.end > self.start:
            raise ValueError("Terminal interval end must exceed start")
        return self


class VerifiedTerminalGeometry(StrictInput):
    """Manually verified (or reviewed OpenCV-measured) terminal positions for one device row."""
    reference_device_obs_id: str
    row: Row
    coordinate_space: Literal["device_relative", "pixel"]
    terminals: list[TerminalInterval] = Field(min_length=1, max_length=64)
    method: Literal["manual_measurement", "reviewed_opencv_measurement"]
    verified_by: str = Field(min_length=1)
    verified_at: str = Field(min_length=1)


class AdminTerminal(StrictInput):
    start: float
    end: float
    capacity: int | None = Field(None, ge=1, le=8)
    expected_ferrule_count: int | None = Field(None, ge=0, le=8)

    @model_validator(mode="after")
    def _check(self):
        if not self.end > self.start:
            raise ValueError("Terminal interval end must exceed start")
        if self.capacity is not None and self.expected_ferrule_count is not None and \
                self.expected_ferrule_count > self.capacity:
            raise ValueError("Expected ferrule count exceeds capacity")
        return self


class AdminSlotDefinition(StrictInput):
    """Administrator-confirmed terminal positions for one device row (device-relative u)."""
    reference_device_obs_id: str
    row: Row
    terminals: list[AdminTerminal] = Field(min_length=0, max_length=64)
    confirmed_by: str = Field(min_length=1)
    confirmed_at: str = Field(min_length=1)


class ReferenceIdentity(SlotModelBase):
    reference_id: str = Field(min_length=1, max_length=200)
    reference_version: str = Field(min_length=1, max_length=100)
    perception_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    spatial_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    image_sha256: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    image_name: str | None = None

    @model_validator(mode="after")
    def _nonblank(self):
        if not self.reference_id.strip() or not self.reference_version.strip():
            raise ValueError("Reference identity and version must be nonblank")
        return self


# ---------------------------------------------------------------------------------- outputs
class SlotIssueCode(str, Enum):
    REFERENCE_PERCEPTION_ERROR = "REFERENCE_PERCEPTION_ERROR"
    NO_ELIGIBLE_DEVICES = "NO_ELIGIBLE_DEVICES"
    DEVICE_BOX_INVALID = "DEVICE_BOX_INVALID"
    PARTIAL_DEVICE_EXCLUDED = "PARTIAL_DEVICE_EXCLUDED"
    UNSUPPORTED_DEVICE_EXCLUDED = "UNSUPPORTED_DEVICE_EXCLUDED"
    MISSING_DEVICE_LABEL = "MISSING_DEVICE_LABEL"
    AMBIGUOUS_DEVICE_BOUNDARY = "AMBIGUOUS_DEVICE_BOUNDARY"
    UNRELIABLE_DEVICE_GEOMETRY = "UNRELIABLE_DEVICE_GEOMETRY"
    POOR_IMAGE_QUALITY = "POOR_IMAGE_QUALITY"
    REFERENCE_IMAGE_MISMATCH = "REFERENCE_IMAGE_MISMATCH"
    MISSING_GEOMETRY = "MISSING_GEOMETRY"
    UNVERIFIED_SLOT_POSITIONS = "UNVERIFIED_SLOT_POSITIONS"
    UNCERTAIN_FERRULE_OWNERSHIP = "UNCERTAIN_FERRULE_OWNERSHIP"
    OVERLAPPING_SLOT_REGIONS = "OVERLAPPING_SLOT_REGIONS"
    AMBIGUOUS_SLOT_CLUSTER = "AMBIGUOUS_SLOT_CLUSTER"
    INCOMPLETE_ROW_VISIBILITY = "INCOMPLETE_ROW_VISIBILITY"
    NO_SLOTS_FOR_PRESENT_ROW = "NO_SLOTS_FOR_PRESENT_ROW"
    UNLOCALIZED_FERRULE = "UNLOCALIZED_FERRULE"
    CAPACITY_EXCEEDED = "CAPACITY_EXCEEDED"
    ROW_COUNT_ASYMMETRY = "ROW_COUNT_ASYMMETRY"
    DEFINITION_FOR_EXCLUDED_DEVICE = "DEFINITION_FOR_EXCLUDED_DEVICE"
    NONUNIFORM_SPACING = "NONUNIFORM_SPACING"


class SlotIssue(SlotModelBase):
    code: SlotIssueCode
    severity: Literal["info", "provisional", "review", "invalid"]
    message: str
    reference_device_key: str | None = None
    row: Row | None = None
    slot_ids: list[str] = Field(default_factory=list)
    obs_ids: list[str] = Field(default_factory=list)


class SpacingStats(SlotModelBase):
    pitches_u: list[float] = Field(default_factory=list)
    mean_pitch_u: float | None = None
    coefficient_of_variation: float | None = None
    uniform: bool | None = None


class TerminalSlot(SlotModelBase):
    slot_id: str
    reference_device_key: str
    reference_device_obs_id: str
    row: Row
    position_index: int = Field(ge=1)
    u_center: float
    u_min: float
    u_max: float
    tolerance_u_min: float
    tolerance_u_max: float
    v_min: float
    v_max: float
    connection_region_px: list[float] = Field(min_length=4, max_length=4)
    expected_ferrule_obs_ids: list[str] = Field(default_factory=list)
    observed_ferrule_count: int = Field(0, ge=0)
    expected_ferrule_count: int | None = Field(None, ge=0)
    capacity: int | None = Field(None, ge=1)
    visibility: Literal["visible", "partial", "uncertain"]
    evidence_source: Literal["administrator", "verified_geometry", "observed_ferrules"]
    verification_status: Literal["admin_confirmed", "geometry_verified", "provisional"]
    physical_terminal: bool
    uncertainty: list[str] = Field(default_factory=list)
    needs_review: bool = False

    @model_validator(mode="after")
    def _check(self):
        if not SLOT_ID_RE.match(self.slot_id):
            raise ValueError(f"Invalid reference slot ID {self.slot_id!r}")
        if not self.slot_id.startswith(self.reference_device_key + "-"):
            raise ValueError("Slot ID must be scoped by its reference device key")
        if (self.row == "upper") != (self.slot_id.rsplit("-", 1)[1][0] == "U"):
            raise ValueError("Slot ID row marker disagrees with the row")
        if int(self.slot_id.rsplit("-", 1)[1][1:]) != self.position_index:
            raise ValueError("Slot ID position disagrees with its index")
        if not (self.u_min < self.u_max and self.tolerance_u_min <= self.u_min and
                self.u_max <= self.tolerance_u_max and self.u_min <= self.u_center <= self.u_max and
                self.v_min < self.v_max):
            raise ValueError("Inconsistent slot interval")
        expected = {"administrator": "admin_confirmed", "verified_geometry": "geometry_verified",
                    "observed_ferrules": "provisional"}[self.evidence_source]
        if self.verification_status != expected:
            raise ValueError("Verification status must match the evidence source")
        if self.verification_status == "provisional":
            if self.physical_terminal or self.expected_ferrule_count is not None or self.capacity is not None:
                raise ValueError("Provisional slots are not verified physical terminals")
        elif not self.physical_terminal:
            raise ValueError("Verified slots describe physical terminals")
        if len(set(self.expected_ferrule_obs_ids)) != len(self.expected_ferrule_obs_ids):
            raise ValueError("Duplicate expected ferrule observation IDs")
        if self.observed_ferrule_count != len(self.expected_ferrule_obs_ids):
            raise ValueError("Observed ferrule count must match its observation IDs")
        return self


class DefinitionProvenance(SlotModelBase):
    method: Literal["administrator", "manual_measurement", "reviewed_opencv_measurement"]
    reviewed_by: str = Field(min_length=1)
    reviewed_at: str = Field(min_length=1)

    @model_validator(mode="after")
    def _nonblank(self):
        if not self.reviewed_by.strip() or not self.reviewed_at.strip():
            raise ValueError("Definition reviewer and review date must be nonblank")
        return self


class RowSlotModel(SlotModelBase):
    row: Row
    row_visibility: Literal["present", "empty", "not_visible", "partial", "uncertain"]
    slot_source: Literal["administrator", "verified_geometry", "observed_ferrules", "none"]
    slots: list[TerminalSlot] = Field(default_factory=list, max_length=64)
    spacing: SpacingStats = Field(default_factory=SpacingStats)
    uncertain_ferrule_obs_ids: list[str] = Field(default_factory=list)
    definition_provenance: DefinitionProvenance | None = None

    @model_validator(mode="after")
    def _order(self):
        if [s.position_index for s in self.slots] != list(range(1, len(self.slots) + 1)):
            raise ValueError("Slot positions must be consecutive from 1")
        if any(s.row != self.row for s in self.slots):
            raise ValueError("Slot row mismatch")
        if self.slot_source in ("administrator", "verified_geometry") and self.definition_provenance is None:
            raise ValueError("Verified slot definitions require review provenance")
        if any(s.evidence_source != self.slot_source for s in self.slots):
            raise ValueError("Slot evidence source must match its row")
        if any(a.u_center > b.u_center for a, b in zip(self.slots, self.slots[1:])):
            raise ValueError("Slots must be ordered left to right in the device frame")
        return self


class DeviceSlotModel(SlotModelBase):
    reference_device_key: str
    reference_device_obs_id: str
    device_type: str
    topology_profile: str
    device_label_text: str | None = Field(None, description="OCR text, informational; not an identity key")
    device_label_status: str
    box_px: list[int] = Field(min_length=4, max_length=4)
    frame_angle_deg: float = 0.0
    upper: RowSlotModel
    lower: RowSlotModel

    @model_validator(mode="after")
    def _key(self):
        if not DEVICE_KEY_RE.match(self.reference_device_key):
            raise ValueError("Invalid reference device key")
        if self.upper.row != "upper" or self.lower.row != "lower":
            raise ValueError("Row models misplaced")
        if any(s.reference_device_key != self.reference_device_key or
               s.reference_device_obs_id != self.reference_device_obs_id for s in self.slots()):
            raise ValueError("Slot device identity mismatch")
        return self

    def slots(self) -> list[TerminalSlot]:
        return [*self.upper.slots, *self.lower.slots]


class ExcludedDevice(SlotModelBase):
    reference_device_obs_id: str
    reasons: list[str]


class ReferenceQuality(SlotModelBase):
    status: Literal["verified", "provisional", "needs_review", "invalid"]
    issues: list[SlotIssue] = Field(default_factory=list)
    auto_approved: Literal[False] = False
    counts: dict[str, int] = Field(default_factory=dict)


class TerminalSlotModel(SlotModelBase):
    schema_version: Literal["panelsight.terminal_slots.v1"] = SLOT_SCHEMA_VERSION
    algorithm_version: str = SLOT_ALGORITHM_VERSION
    config_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    reference: ReferenceIdentity
    source: SourcePerceptionRef
    devices: list[DeviceSlotModel] = Field(default_factory=list, max_length=128)
    excluded_devices: list[ExcludedDevice] = Field(default_factory=list, max_length=128)
    quality: ReferenceQuality
    observation_ids: list[str] = Field(default_factory=list, max_length=1280,
                                       description="Reference observation IDs, kept to prevent identifier reuse")
    model_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _identity(self):
        ids = [s.slot_id for d in self.devices for s in d.slots()]
        if len(ids) != len(set(ids)):
            raise ValueError("Reference slot IDs must be unique")
        if set(ids) & set(self.observation_ids):
            raise ValueError("Reference slot IDs must differ from observation IDs")
        keys = [d.reference_device_key for d in self.devices]
        if len(keys) != len(set(keys)):
            raise ValueError("Reference device keys must be unique")
        if self.source.perception_sha256 != self.reference.perception_sha256:
            raise ValueError("Source perception hash must match the reference identity")
        if self.source.image_sha256 != self.reference.image_sha256 or self.source.image_name != self.reference.image_name:
            raise ValueError("Source image must match the reference identity")
        known = set(self.observation_ids)
        if len(known) != len(self.observation_ids) or any(
                d.reference_device_obs_id not in known or any(
                    oid not in known for s in d.slots() for oid in s.expected_ferrule_obs_ids)
                for d in self.devices):
            raise ValueError("Slot model references unknown or duplicate observations")
        return self

    def content_sha256(self) -> str:
        return sha256_json(self.model_dump(mode="json", exclude={"model_sha256"}))

    def verify_integrity(self) -> bool:
        return self.content_sha256() == self.model_sha256

    def device(self, key: str) -> DeviceSlotModel | None:
        return next((d for d in self.devices if d.reference_device_key == key), None)

    def slot(self, slot_id: str) -> TerminalSlot | None:
        return next((s for d in self.devices for s in d.slots() if s.slot_id == slot_id), None)


# ----------------------------------------------------------------------------- localization
class SlotCandidate(SlotModelBase):
    slot_id: str
    normalized_distance: float = Field(ge=0, description="|u - u_center| / slot half-width")
    overlap: float = Field(ge=0, le=1, description="Fraction of the ferrule width inside the slot interval")
    inside_tolerance: bool
    verification_status: Literal["admin_confirmed", "geometry_verified", "provisional"]


class SlotLocalization(SlotModelBase):
    obs_id: str | None = None
    reference_device_key: str
    inspection_device_obs_id: str | None = None
    row: Row
    u: float | None = None
    candidates: list[SlotCandidate] = Field(default_factory=list)
    selected_slot_id: str | None = None
    confirmed: bool = False
    margin: float | None = None
    status: Literal["localized", "candidate_only", "ambiguous", "outside_slots", "invalid_geometry",
                    "association_not_confirmed", "no_slots"]
    geometry_reliability: Literal["reliable", "degraded", "unusable"]
    reasons: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self):
        if self.confirmed and (self.status != "localized" or self.selected_slot_id is None):
            raise ValueError("Only localized observations can be confirmed")
        if self.status == "localized" and not self.confirmed:
            raise ValueError("Localized status requires confirmation")
        if self.status in ("ambiguous", "outside_slots", "invalid_geometry", "no_slots",
                           "association_not_confirmed") and self.selected_slot_id is not None:
            raise ValueError("Unresolved localizations cannot select a slot")
        return self


class SlotLocalizationResult(SlotModelBase):
    schema_version: Literal["panelsight.terminal_slots.v1"] = SLOT_SCHEMA_VERSION
    record_type: Literal["slot_localization"] = "slot_localization"
    reference: ReferenceIdentity
    reference_model_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    inspection_source: SourcePerceptionRef
    device_mapping: dict[str, str]
    localizations: list[SlotLocalization] = Field(default_factory=list)
    slots_without_observation: list[str] = Field(default_factory=list)
    absence_confirmed: Literal[False] = False
    defects_determined: Literal[False] = False
