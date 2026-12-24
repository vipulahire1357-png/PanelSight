"""Shared comparison of primary evidence and source-bound optional verification."""
import logging
from inspection_engine import PerceptionV2, ProcessingStatus
from spatial_engine.exceptions import SpatialError
from .comparison import compare_image
from .perception import display_perception

log = logging.getLogger(__name__)


def checked_optional(primary, spatial=None, adaptive=None):
    """Validate any optional evidence before it can influence a comparison."""
    if not spatial:
        if adaptive:
            raise ValueError("Adaptive evidence requires spatial source.")
        return None, {}
    from spatial_engine.engine import load_spatial_evidence, source_ref
    s = load_spatial_evidence(spatial)
    if s.source != source_ref(primary):
        raise ValueError("Spatial source mismatch.")
    if adaptive:
        from adaptive_verification.schemas import VerificationEvidence
        from adaptive_verification.reconcile import validate_plan_source
        a = VerificationEvidence.model_validate(adaptive)
        a.require_integrity()
        validate_plan_source(a.plan, primary, s)
        return s.model_dump(mode="json"), a.model_dump(mode="json")
    return s.model_dump(mode="json"), {}


def safe_optional(primary, spatial=None, adaptive=None):
    try:
        return checked_optional(primary, spatial, adaptive)
    except (ValueError, TypeError, KeyError, SpatialError) as exc:
        log.warning("Optional evidence rejected (%s)", type(exc).__name__)
        return None, {}


def checked_reference(ref):
    p = PerceptionV2.model_validate(ref["metadata"])
    from .perception import reference_complete
    if not reference_complete(p):
        raise ValueError("Invalid stored reference.")
    if not p.image or p.image.sha256 != ref["crop_sha256"]:
        raise ValueError("Reference image identity mismatch.")
    v = ref.get("verification") or {}
    spatial, adaptive = safe_optional(p, v.get("spatial"), v.get("adaptive"))
    return dict(ref, verification=dict(spatial=spatial, adaptive=adaptive))


def compare_evidence(ref, primary, adaptive, spatial, image_id):
    observed = display_perception(primary, adaptive or {}, spatial)
    v = ref.get("verification") or {}
    expected = display_perception(ref["metadata"], v.get("adaptive") or {}, v.get("spatial") or None)
    report = compare_image(expected.model_dump(mode="json"), observed.model_dump(mode="json"),
        ref["id"], image_id, adaptive, v.get("spatial") or None, spatial, v.get("adaptive"))
    issues = {i.code.value for i in primary.issues}
    reference = PerceptionV2.model_validate(ref["metadata"])
    reference_issues = {i.code.value for i in reference.issues}
    fatal_codes = {"RESPONSE_TRUNCATED", "LIMIT_EXCEEDED"}
    fatal = bool((issues | reference_issues) & fatal_codes or
        primary.raw_provider_evidence.truncated or reference.raw_provider_evidence.truncated or
        not primary.raw_provider_evidence.parsed or not reference.raw_provider_evidence.parsed or
        primary.status == ProcessingStatus.ERROR or reference.status == ProcessingStatus.ERROR)
    if fatal:
        report["invalid"] = True
        report["findings"] = []; report["pending"] = []
        for row in report["rows"]:
            row.update(code=None, result="Incomplete")
        report["gaps"].append("Provider evidence is unavailable.")
    report["diagnostics"]["provider_issues"] = sorted(issues)
    return report, observed
