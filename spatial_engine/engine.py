"""Public spatial association interface. Offline, deterministic, no AI requests."""
from __future__ import annotations

import json
import math
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any, Mapping

import numpy as np
from pydantic import ValidationError

from inspection_engine.v2_schemas import PerceptionV2
from inspection_engine.coordinates import AI_BOX_FORMAT, PIXEL_BOX_FORMAT, ai_to_pixels

from .association import decide
from .candidates import CandidateIndex, collect_ferrules, evaluate_candidates
from .config import SpatialConfig, load_spatial_config
from .device_regions import boundary_zones, build_contexts, frame_record
from .exceptions import IntegrityError, SpatialInputError
from .geometry import measure_orientation
from .images import load_bound_image
from .io import MAX_PERCEPTION_BYTES, parse_json, read_json, write_json_new
from .schemas import (
    ACCEPTED_STATUSES, AssociationSummary, SourcePerceptionRef, SpatialEvidence, SpatialIssue,
    SpatialIssueCode as IC, SpatialMetrics, sha256_json,
)


def coerce_perception(perception: PerceptionV2 | Mapping[str, Any] | str | bytes) -> PerceptionV2:
    """Validate input as PerceptionV2. A validated model is re-validated from a dump so that
    contract invariants hold even if the caller mutated it after construction."""
    try:
        if isinstance(perception, PerceptionV2):
            perception = perception.model_dump(mode="json")
        if isinstance(perception, (str, bytes)):
            data = parse_json(perception, limit=MAX_PERCEPTION_BYTES)
        elif isinstance(perception, Mapping):
            data = parse_json(json.dumps(dict(perception), allow_nan=False), limit=MAX_PERCEPTION_BYTES)
        else:
            raise SpatialInputError("PerceptionV2 model, mapping or JSON text required")
        p = PerceptionV2.model_validate(data)
        if len(p.devices) + len(p.partial_devices) > 128 or len(
                [o for o in p.observations() if o.kind == "ferrule"]) > 1024:
            raise SpatialInputError("Perception exceeds the Phase 1 device or ferrule limit")
        if p.image and (p.image.original_width < 1 or p.image.original_height < 1 or
                        p.image.original_width * p.image.original_height > 80_000_000):
            raise SpatialInputError("Image dimensions exceed the supported limits")
        if p.image:
            if not re.fullmatch(r"[0-9a-f]{64}", p.image.sha256):
                raise SpatialInputError("Perception image hash must be a SHA-256 digest")
            for box in [d.device for d in [*p.devices, *p.partial_devices]] + p.observations():
                if box.box_px is not None:
                    expected = ai_to_pixels(box.box_ai, p.image.original_width, p.image.original_height)
                    if any(abs(a - b) > 1 for a, b in zip(box.box_px, expected)):
                        raise SpatialInputError("Pixel and normalized coordinates disagree")
        if p.coordinates.box_px != PIXEL_BOX_FORMAT or p.coordinates.ai_box != AI_BOX_FORMAT:
            raise SpatialInputError("Unsupported perception coordinate conventions")
        return p
    except ValidationError as exc:
        raise SpatialInputError(f"Invalid panelsight.perception.v2 evidence: {exc.error_count()} error(s)") from exc
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise SpatialInputError("Invalid panelsight.perception.v2 evidence") from exc


def perception_sha256(perception: PerceptionV2) -> str:
    return sha256_json(perception.model_dump(mode="json"))


def source_ref(perception: PerceptionV2) -> SourcePerceptionRef:
    img = perception.image
    return SourcePerceptionRef(inspection_id=perception.inspection_id, timestamp=perception.timestamp,
                               image_name=img.name if img else None, image_sha256=img.sha256 if img else None,
                               image_width=img.original_width if img else None,
                               image_height=img.original_height if img else None,
                               perception_sha256=perception_sha256(perception))


class SpatialAssociationEngine:
    """Deterministic spatial association over a committed PerceptionV2 result."""

    def __init__(self, config: SpatialConfig | Mapping[str, Any] | str | Path | None = None) -> None:
        self.config = load_spatial_config(config)

    def analyze(self, perception: PerceptionV2 | Mapping[str, Any] | str | bytes, *,
                image: np.ndarray | str | Path | bytes | None = None,
                orientations: Mapping[str, float] | None = None) -> SpatialEvidence:
        start = time.perf_counter()
        cfg = load_spatial_config(self.config)
        p = coerce_perception(perception)
        issues: list[SpatialIssue] = []
        width = p.image.original_width if p.image else None
        height = p.image.original_height if p.image else None
        if image is not None and not isinstance(image, np.ndarray):
            image = load_bound_image(image, p.image)
        if image is not None:
            if (not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.ndim not in (2, 3)
                    or (image.ndim == 3 and image.shape[2] != 3) or not image.size
                    or image.shape[0] * image.shape[1] > 80_000_000):
                raise SpatialInputError("Image must be a bounded uint8 grayscale or RGB NumPy array")
            if width is not None and (image.shape[1], image.shape[0]) != (width, height):
                issues.append(SpatialIssue(code=IC.IMAGE_MISMATCH, message="Image dimensions differ from the "
                                           "perception evidence; visual measurements were skipped"))
                image = None
            elif cfg.orientation.enabled:
                image = load_bound_image(image, p.image)
        angles = self._angles(p, cfg, image, orientations, issues)
        contexts = build_contexts(p, cfg, angles)
        if p.status.value == "ERROR" or p.image is None:
            for ctx in contexts:
                if ctx.eligibility == "eligible":
                    ctx.eligibility = "competitor_only"
                    ctx.eligibility_reasons.append("perception_error" if p.status.value == "ERROR"
                                                   else "missing_image_identity")
        by_id = {c.obs_id: c for c in contexts}
        zones = boundary_zones(contexts, cfg)
        if p.status.value == "ERROR":
            issues.append(SpatialIssue(code=IC.PERCEPTION_ERROR, message="Source perception has ERROR status"))
        if p.image is None:
            issues.append(SpatialIssue(code=IC.MISSING_IMAGE_IDENTITY, message="Source image identity is missing"))
        if not any(c.eligibility == "eligible" for c in contexts):
            issues.append(SpatialIssue(code=IC.NO_ELIGIBLE_DEVICES, message="No device is eligible as a "
                                       "confirmed association target"))
        for c in contexts:
            if c.eligibility == "unusable":
                issues.append(SpatialIssue(code=IC.DEVICE_BOX_INVALID, obs_id=c.obs_id,
                                           message="Device has no valid box and cannot anchor a frame"))
            elif c.eligibility == "competitor_only":
                issues.append(SpatialIssue(code=IC.DEVICE_NOT_ELIGIBLE, obs_id=c.obs_id, severity="info",
                                           message="Device can compete for ferrules but cannot be confirmed: " +
                                           ", ".join(c.eligibility_reasons)))
        for z in zones:
            if z.kind == "body_overlap":
                issues.append(SpatialIssue(code=IC.OVERLAPPING_DEVICES, obs_id=z.device_obs_ids[0],
                                           message="Device bodies overlap: " + " / ".join(z.device_obs_ids)))
        index = CandidateIndex(contexts, cfg)
        associations, pairs = [], 0
        for item in collect_ferrules(p):
            cands, n = evaluate_candidates(item, index, by_id, cfg)
            pairs += n
            if pairs > 100_000:
                raise SpatialInputError("Crop exceeds the supported spatial candidate evaluation limit")
            a = decide(item, cands, by_id, zones, cfg)
            associations.append(a)
            if a.needs_review:
                issues.append(SpatialIssue(code=IC.ASSOCIATION_REVIEW, obs_id=a.obs_id,
                                           message=f"Association {a.status.value}: " +
                                           ", ".join(r.value for r in a.reasons)))
        counts = Counter(a.status.value for a in associations)
        summary = AssociationSummary(ferrules=len(associations),
                                     accepted=sum(a.status in ACCEPTED_STATUSES for a in associations),
                                     by_status=dict(sorted(counts.items())),
                                     review_required=sum(a.needs_review for a in associations))
        evidence = SpatialEvidence(
            config_version=cfg.config_version, config_sha256=cfg.sha256(), source=source_ref(p),
            spatial_sha256="0" * 64, record_sha256="0" * 64,
            frames=[frame_record(c, cfg, width, height) for c in contexts], boundary_zones=zones,
            associations=associations, summary=summary, issues=issues,
            needs_review=any(i.severity == "review" for i in issues),
            metrics=SpatialMetrics(processing_s=round(time.perf_counter() - start, 6),
                                   candidate_pairs_evaluated=pairs))
        evidence = evidence.model_copy(update={"spatial_sha256": evidence.content_sha256()})
        return evidence.model_copy(update={"record_sha256": evidence.record_content_sha256()})

    @staticmethod
    def _angles(p, cfg, image, orientations, issues) -> dict[str, tuple[float, str]]:
        angles: dict[str, tuple[float, str]] = {}
        known = {d.obs_id: d for d in [*p.devices, *p.partial_devices]}
        for obs_id, angle in (orientations or {}).items():
            if obs_id not in known:
                raise SpatialInputError(f"Orientation supplied for unknown device {obs_id!r}")
            if isinstance(angle, bool) or not isinstance(angle, (int, float)) or not math.isfinite(angle) or \
                    abs(angle) > 45:
                raise SpatialInputError("Supplied orientation must be a finite angle within +/-45 degrees")
            angles[obs_id] = (float(angle), "supplied")
        if cfg.orientation.enabled and image is not None:
            for obs_id, d in known.items():
                if obs_id in angles or d.device.box_px is None:
                    continue
                m = measure_orientation(image, d.device.box_px, cfg.orientation)
                if m["reliable"] and m["angle_deg"] != 0:
                    angles[obs_id] = (m["angle_deg"], "opencv_line_estimate")
                elif not m["reliable"]:
                    issues.append(SpatialIssue(code=IC.ORIENTATION_NOT_APPLIED, obs_id=obs_id, severity="info",
                                               message=f"Orientation estimate unreliable ({m['reason']}); "
                                                       "axis-aligned frame used"))
        return angles


def analyze_spatial(perception, config=None, *, image=None, orientations=None) -> SpatialEvidence:
    """Convenience wrapper: analyze spatial associations for one PerceptionV2 result."""
    return SpatialAssociationEngine(config).analyze(perception, image=image, orientations=orientations)


def verify_spatial_source(evidence: SpatialEvidence, perception) -> bool:
    """True when the evidence was produced from exactly this perception result."""
    validated = require_spatial_integrity(evidence)
    return validated.source == source_ref(coerce_perception(perception))


def require_spatial_integrity(evidence: SpatialEvidence) -> SpatialEvidence:
    """Revalidate mutable in-memory models and verify their stored content digest."""
    try:
        validated = SpatialEvidence.model_validate(evidence.model_dump(mode="json"))
    except (ValidationError, TypeError, ValueError) as exc:
        raise SpatialInputError("Invalid spatial evidence structure") from exc
    if not validated.verify_integrity():
        raise IntegrityError("Spatial evidence content does not match its integrity hash")
    return validated


def save_spatial_evidence(evidence: SpatialEvidence, path: str | Path) -> Path:
    validated = require_spatial_integrity(evidence)
    return write_json_new(path, validated.model_dump(mode="json"))


def load_spatial_evidence(source: str | Path | Mapping[str, Any]) -> SpatialEvidence:
    try:
        if isinstance(source, Mapping):
            data = parse_json(json.dumps(dict(source), allow_nan=False))
        else:
            data = read_json(source)
        return require_spatial_integrity(SpatialEvidence.model_validate(data))
    except (ValidationError, IntegrityError, TypeError, ValueError) as exc:
        raise SpatialInputError("Invalid or corrupted panelsight.spatial.v1 evidence") from exc
