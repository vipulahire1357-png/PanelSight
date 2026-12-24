"""Externally configurable, validated thresholds and weights for Phase 2.

All geometric thresholds are normalized by device dimensions (device widths for
horizontal quantities, device heights for vertical quantities). No fixed pixel
thresholds are used. Values are engineering defaults, not calibrated
probabilities; see implementation.md for the calibration procedure.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .exceptions import SpatialConfigError, SpatialInputError
from .io import read_json

SPATIAL_CONFIG_VERSION = "panelsight.spatial.config.1"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, frozen=True, strict=True)


class CostWeights(_Strict):
    """Weights of the geometric association cost. Provider evidence is deliberately absent."""
    horizontal: float = Field(1.0, ge=0, le=100)
    boundary: float = Field(0.5, ge=0, le=100)
    row: float = Field(0.5, ge=0, le=100)
    overlap: float = Field(0.5, ge=0, le=100)
    uncertainty: float = Field(0.5, ge=0, le=100)

    @model_validator(mode="after")
    def _non_degenerate(self):
        if self.horizontal + self.overlap <= 0:
            raise ValueError("At least one horizontal weight must be positive")
        if self.boundary + self.row <= 0:
            raise ValueError("At least one vertical weight must be positive")
        return self


class DeviceGeometryProfile(_Strict):
    """Per-device-type normalized geometry.

    Coordinates: u = (x - x_min) / W, v = (y - y_min) / H. Upper connection edge v = 0,
    lower connection edge v = 1.
    """
    max_horizontal_outside: float = Field(0.5, gt=0, le=5,
                                          description="Gate: ferrule centre beyond device x-span, device widths")
    upper_reach: float = Field(1.0, gt=0, le=10, description="Gate: centre above top edge, device heights")
    lower_reach: float = Field(1.0, gt=0, le=10, description="Gate: centre below bottom edge, device heights")
    row_split: float = Field(0.5, gt=0, lt=1, description="v separating upper and lower connection sides")
    row_ambiguity_band: float = Field(0.1, gt=0, lt=0.5, description="Half-width of the row ambiguity band in v")
    boundary_zone_fraction: float = Field(0.1, ge=0, le=0.5,
                                          description="Half-width of shared-edge ambiguity zones, min device width")
    adjacency_max_gap: float = Field(0.25, ge=0, le=5, description="Max gap for adjacency, min device width")
    adjacency_min_vertical_overlap: float = Field(0.3, gt=0, le=1)
    label_region_margin: float = Field(0.05, ge=0, le=1)

    @model_validator(mode="after")
    def _band(self):
        if self.row_split - self.row_ambiguity_band <= 0 or self.row_split + self.row_ambiguity_band >= 1:
            raise ValueError("Row ambiguity band must stay inside the device body")
        return self


class DecisionConfig(_Strict):
    max_accept_cost: float = Field(0.8, gt=0, le=100, description="Geometry-only acceptance limit")
    max_accept_cost_corroborated: float = Field(1.2, gt=0, le=100,
                                                description="Limit when the provider association agrees")
    min_device_margin: float = Field(0.15, gt=0, le=100, description="Best vs best other-device geometric cost")
    min_row_margin: float = Field(0.15, gt=0, le=100, description="Best vs other row of the same device")
    accept_on_ambiguous_boundary: bool = False
    accept_on_uncertain_visibility: bool = False
    boundary_zone_forces_ambiguity: bool = True
    max_candidates_per_ferrule: int = Field(16, ge=2, le=256)

    @model_validator(mode="after")
    def _order(self):
        if self.max_accept_cost_corroborated < self.max_accept_cost:
            raise ValueError("Corroborated acceptance limit must not be stricter than the geometry-only limit")
        return self


class UncertaintyPenalties(_Strict):
    ambiguous_boundary: float = Field(0.5, ge=0, le=1)
    uncertain_visibility: float = Field(0.25, ge=0, le=1)
    partial_visibility: float = Field(0.25, ge=0, le=1)
    unsupported_type: float = Field(0.25, ge=0, le=1)
    device_needs_review: float = Field(0.0, ge=0, le=1)


class SlotConfig(_Strict):
    cluster_merge_overlap: float = Field(0.5, gt=0, le=1,
                                         description="1-D overlap ratio above which ferrules share a provisional slot")
    cluster_conflict_overlap: float = Field(0.15, ge=0, le=1,
                                            description="Overlap ratio above which separate slots are ambiguous")
    tolerance_fraction: float = Field(0.25, ge=0, le=2, description="Slot tolerance, fraction of slot width")
    localization_min_margin: float = Field(0.25, gt=0, le=10, description="Normalized distance margin")
    max_localization_distance: float = Field(1.0, gt=0, le=10, description="In slot half-widths beyond tolerance")
    nonuniform_spacing_cv: float = Field(0.15, gt=0, le=5)
    slot_id_prefix: str = Field("REF", pattern=r"^[A-Z][A-Z0-9]{0,15}$")

    @model_validator(mode="after")
    def _order(self):
        if self.cluster_conflict_overlap >= self.cluster_merge_overlap:
            raise ValueError("cluster_conflict_overlap must be below cluster_merge_overlap")
        return self


class OrientationConfig(_Strict):
    """Optional OpenCV orientation measurement. Disabled by default."""
    enabled: bool = False
    max_abs_angle_deg: float = Field(10.0, gt=0, le=45)
    min_lines: int = Field(4, ge=2, le=1000)
    max_angle_spread_deg: float = Field(1.5, gt=0, le=10)
    min_apply_angle_deg: float = Field(0.5, ge=0, le=10)

    @model_validator(mode="after")
    def _angle_order(self):
        if self.min_apply_angle_deg > self.max_abs_angle_deg:
            raise ValueError("Minimum applied angle must not exceed the maximum angle")
        return self


class SpatialConfig(_Strict):
    config_version: str = SPATIAL_CONFIG_VERSION
    weights: CostWeights = Field(default_factory=CostWeights)
    decision: DecisionConfig = Field(default_factory=DecisionConfig)
    uncertainty: UncertaintyPenalties = Field(default_factory=UncertaintyPenalties)
    default_profile: DeviceGeometryProfile = Field(default_factory=DeviceGeometryProfile)
    profiles: dict[str, DeviceGeometryProfile] = Field(default_factory=lambda: {
        "terminal_block": DeviceGeometryProfile(),
        "mcb": DeviceGeometryProfile(boundary_zone_fraction=0.08),
        "fuse": DeviceGeometryProfile(boundary_zone_fraction=0.12, max_horizontal_outside=0.4),
    })
    slots: SlotConfig = Field(default_factory=SlotConfig)
    orientation: OrientationConfig = Field(default_factory=OrientationConfig)

    @model_validator(mode="after")
    def _check(self):
        if self.config_version != SPATIAL_CONFIG_VERSION:
            raise ValueError(f"Unsupported spatial config version {self.config_version!r}")
        unknown = set(self.profiles) - {"terminal_block", "mcb", "fuse", "other", "unknown"}
        if unknown:
            raise ValueError(f"Unknown device type profiles: {sorted(unknown)}")
        return self

    def profile_for(self, device_type: str) -> DeviceGeometryProfile:
        return self.profiles.get(device_type, self.default_profile)

    def sha256(self) -> str:
        data = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(data.encode()).hexdigest()


def load_spatial_config(source: str | Path | dict[str, Any] | SpatialConfig | None = None) -> SpatialConfig:
    """Load and validate a configuration from a JSON file, a mapping, or defaults."""
    try:
        if source is None:
            return SpatialConfig()
        if isinstance(source, SpatialConfig):
            source = source.model_dump(mode="json", warnings=False)
        if isinstance(source, dict):
            return SpatialConfig.model_validate(source)
        return SpatialConfig.model_validate(read_json(source, limit=1024 * 1024))
    except (ValidationError, OSError, ValueError, SpatialInputError) as exc:
        raise SpatialConfigError("Invalid spatial configuration") from exc
