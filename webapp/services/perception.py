"""Reference generation using the reference hierarchical and adaptive engines."""
import asyncio
import time
import cv2
from adaptive_verification import AdaptiveConfig, verify_existing
from inspection_engine import AdvancedInspectionEngine, AdvancedInspectionOptions, PerceptionV2, ProcessingStatus
from inspection_engine.abby_client import AbbyClient
from inspection_engine.annotation import annotate_v2
from inspection_engine.coordinates import pixels_to_ai, iou
from inspection_engine.issue_policy import background_label_ids, physical_duplicates
from spatial_engine import analyze_spatial
from .references import engine_settings

ENGINE_VERSION = "panelsight.hierarchical.v2-adaptive.v2"

def display_perception(primary, adaptive, spatial=None):
    """Project accepted OCR decisions for display, keeping primary evidence immutable."""
    data = primary.model_dump(mode="json") if isinstance(primary, PerceptionV2) else primary
    p = PerceptionV2.model_validate(data)
    data = p.model_dump(mode="json")
    background = background_label_ids(data)
    all_obs = p.observations()
    duplicates = physical_duplicates(o for o in all_obs if o.obs_id not in background)
    by_id = {o.obs_id: o for o in all_obs}
    # A verified visual duplicate can have slightly different boxes.
    for decision in adaptive.get("decisions", []):
        f = decision.get("finding") or {}
        if not (f.get("duplicate_status") == "same" and any(
                t["task"] == "duplicate_check" and t["outcome"] in ("resolved", "confirmed")
                and not t["review_required"] for t in decision.get("tasks", []))):
            continue
        a, b = by_id.get(decision["obs_id"]), by_id.get(f.get("duplicate_of"))
        if not a or not b or a.kind != b.kind or not a.box_px or not b.box_px or not iou(a.box_px,b.box_px):
            continue
        if a.parent_device_id and b.parent_device_id and (a.parent_device_id,a.row)!=(b.parent_device_id,b.row):
            continue
        if a.status == b.status == "ok" and a.text != b.text:
            continue
        keep, drop = sorted((a,b),key=lambda o:(not bool(o.parent_device_id),o.status!="ok",o.obs_id))
        duplicates[drop.obs_id] = keep.obs_id
    uncertain_labels = {i.obs_id for i in p.issues if i.obs_id and i.message == "label_surface:uncertain"}
    excluded = background | set(duplicates)
    # Remove only from the derived view. Primary evidence remains unchanged.
    for device in [*data["devices"], *data["partial_devices"]]:
        label = device["device_id"]
        if label["obs_id"] in excluded | uncertain_labels:
            label.update(text=None, status="unavailable", box_px=None, box_ai=None, raw_box=None,
                         box_valid=False, candidates=[], label_visibility="uncertain",
                         expected_area="uncertain", absence_evidence=False)
        for field in ("upper", "lower", "unassigned"):
            device[field] = [o for o in device[field] if o["obs_id"] not in excluded]
    data["unassigned"] = [o for o in data["unassigned"] if o["obs_id"] not in excluded]
    retained = set(duplicates.values()) - excluded
    for obs in [o for d in [*data["devices"], *data["partial_devices"]] for o in
                [d["device_id"], *d["upper"], *d["lower"], *d["unassigned"]]] + data["unassigned"]:
        if obs["obs_id"] in retained:
            obs["issues"] = [i for i in obs["issues"] if i != "DUPLICATE_DETECTION"]
    observations = {}
    for device in [*data["devices"], *data["partial_devices"]]:
        for obs in [device["device_id"], *device["upper"], *device["lower"], *device["unassigned"]]:
            observations[obs["obs_id"]] = obs
    for obs in data["unassigned"]:
        observations[obs["obs_id"]] = obs
    # A coincident duplicate may carry the readable OCR for the same physical sleeve.
    for dropped, kept in duplicates.items():
        target, source = observations.get(kept), by_id.get(dropped)
        if target and source and target["status"] != "ok" and source.status == "ok" and source.text:
            target.update(text=source.text, status="ok")
    for decision in adaptive.get("decisions", []):
        if decision["obs_id"] in excluded | uncertain_labels: continue
        obs = observations.get(decision["obs_id"])
        finding = decision.get("finding") or {}
        tasks = decision.get("tasks", [])
        accepted = next((t for t in tasks if t["task"] in ("device_label", "ferrule_ocr")
                         and t["outcome"] in ("resolved", "confirmed") and not t["review_required"]), None)
        if not obs or not accepted or finding.get("ocr_status") != "ok" or not finding.get("text"):
            continue
        box = accepted.get("source_box_px")
        if not box or not p.image:
            continue
        obs.update(text=finding["text"], status="ok", box_px=list(box), box_valid=True,
                   box_ai=pixels_to_ai(box, p.image.original_width, p.image.original_height))
        if obs["kind"] == "device_label":
            obs.update(label_visibility="present", absence_evidence=False)
    # Project accepted structure/association checks into this derived view only.
    # The original extraction remains unchanged in storage.
    devices={d["obs_id"]:d for d in [*data["devices"],*data["partial_devices"]]}
    for decision in adaptive.get("decisions",[]):
        if decision["obs_id"] in excluded: continue
        finding=decision.get("finding") or {}
        tasks=decision.get("tasks",[])
        accepted={t["task"] for t in tasks if t["outcome"] in ("resolved","confirmed") and not t["review_required"]}
        d=devices.get(decision["obs_id"])
        if d and "device_structure" in accepted and finding.get("device_visibility")=="visible" and finding.get("boundary")=="clear":
            d["visibility"]["status"]="visible"; d["boundary"]="clear"; d["boundary_evidence"]="physical_structure"
            d["issues"]=[i for i in d["issues"] if i!="AMBIGUOUS_DEVICE_BOUNDARY"]
        obs=observations.get(decision["obs_id"])
        parent=finding.get("parent_device_obs_id"); side=finding.get("row")
        if not (obs and obs["kind"]=="ferrule" and "association" in accepted and finding.get("connection_visible")
                and parent in devices and side in ("upper","lower")):
            continue
        if obs.get("parent_device_id") not in (None,parent): continue
        for device in [*data["devices"],*data["partial_devices"]]:
            for field in ("upper","lower","unassigned"):
                device[field]=[v for v in device[field] if v["obs_id"]!=obs["obs_id"]]
        data["unassigned"]=[v for v in data["unassigned"] if v["obs_id"]!=obs["obs_id"]]
        obs.update(parent_device_id=parent,candidate_parent_device_id=None,row=side,association="provider_observed")
        devices[parent][side].append(obs)
    # Provider-supported associations can resolve an initially unassigned row.
    # Geometry alone cannot establish a physical wire connection.
    spatial_data = spatial.model_dump(mode="json") if hasattr(spatial, "model_dump") else spatial or {}
    devices = {d["obs_id"]: d for d in [*data["devices"],*data["partial_devices"]]}
    for association in spatial_data.get("associations", []):
        if association["status"] != "provider_supported":
            continue
        parent, side = association.get("selected_parent_device_id"), association.get("selected_row")
        obs = next((o for o in data["unassigned"] if o["obs_id"] == association["obs_id"]), None)
        if not obs:
            obs = next((o for d in [*data["devices"],*data["partial_devices"]] for o in d["unassigned"]
                        if o["obs_id"] == association["obs_id"]), None)
        if not (obs and obs["kind"] == "ferrule" and parent in devices and side in ("upper", "lower")):
            continue
        if obs.get("parent_device_id") not in (None, parent):
            continue
        data["unassigned"] = [o for o in data["unassigned"] if o["obs_id"] != obs["obs_id"]]
        for device in [*data["devices"],*data["partial_devices"]]:
            device["unassigned"] = [o for o in device["unassigned"] if o["obs_id"] != obs["obs_id"]]
        obs.update(parent_device_id=parent, candidate_parent_device_id=None, row=side, association="provider_observed")
        devices[parent][side].append(obs)
    return PerceptionV2.model_validate(data)

class ElectricalExtractionError(ValueError):
    """Essential electrical extraction could not be completed."""


# Existing reference retry code also handles these errors.
ReferenceGenerationError = ElectricalExtractionError


async def extract_electrical(data, client, config):
    """Common primary extraction for reference and inspection crops."""
    from .storage import digest
    internal = config.model_copy(update={"max_file_mb": max(config.max_file_mb, (len(data) + 1024) / 1024**2)})
    engine = AdvancedInspectionEngine(internal, client=client)
    result = await engine.inspect(data, AdvancedInspectionOptions(
        name="crop.png", annotate=False, allow_quality_warnings=True))
    p = PerceptionV2.model_validate(result.perception.model_dump(mode="json"))
    if p.status == ProcessingStatus.ERROR or not p.image:
        code = p.error.code if p.error else ""
        if code.startswith("abby_") or code == "config_error":
            raise ElectricalExtractionError("ABBY inference failed. Retry extraction.")
        if code.startswith("image_") or code == "recapture_required":
            raise ElectricalExtractionError("Unable to read submitted image.")
        raise ElectricalExtractionError("Unable to process electrical extraction.")
    if (p.image.sha256 != digest(data) or not p.raw_provider_evidence.parsed or
        p.raw_provider_evidence.truncated or any(
            i.code.value in {"RESPONSE_TRUNCATED", "LIMIT_EXCEEDED"} for i in p.issues)):
        raise ElectricalExtractionError("Unable to process electrical extraction.")
    # An inspection can legitimately contain no detected devices.
    return result, p


def reference_complete(primary):
    """Check essential extraction only. Uncertain observations remain in the evidence."""
    if (primary.status == ProcessingStatus.ERROR or not primary.image or
            not primary.raw_provider_evidence.parsed or primary.raw_provider_evidence.truncated or
            any(i.code.value in {"RESPONSE_TRUNCATED", "LIMIT_EXCEEDED"} for i in primary.issues)):
        return False
    return any(d.device.box_valid and (d.device_type != "unknown" or
               d.boundary_evidence in {"physical_structure", "integrated_poles", "independent_holder"})
               for d in [*primary.devices, *primary.partial_devices])


async def generate_reference(data, client, config, *, verify=False):
    """Extract storable reference data. Extra verification is optional."""
    deadline = time.monotonic() + config.total_deadline_s
    result, p = await extract_electrical(data, client, config)
    if not reference_complete(p):
        raise ReferenceGenerationError("No electrical device detected.")
    verification = {"spatial": {}, "adaptive": {}}
    spatial = None
    # Spatial analysis and targeted verification may improve later comparison.
    # Their failure cannot invalidate the primary extraction.
    try:
        if verify:
            spatial = await asyncio.to_thread(analyze_spatial, p, image=data)
            verification["spatial"] = spatial.model_dump(mode="json")
            adaptive = await verify_existing(p, spatial, data, AdaptiveConfig(enabled=True),
                client=client, deadline=deadline, secrets=config.secrets())
            adaptive.require_integrity()
            verification["adaptive"] = adaptive.model_dump(mode="json")
    except Exception as exc:
        import logging
        logging.getLogger(__name__).warning("Optional reference verification failed (%s)", type(exc).__name__)
    try:
        effective = display_perception(p, verification["adaptive"], verification["spatial"])
    except (ValueError, KeyError, TypeError) as exc:
        import logging
        logging.getLogger(__name__).warning("Optional reference projection failed (%s)", type(exc).__name__)
        effective = p
    annotated = await asyncio.to_thread(annotate_v2, result.original_rgb, effective)
    ok, buf = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 94])
    if not ok:
        raise ReferenceGenerationError("Unable to save Golden Reference.")
    return p.model_dump(mode="json"), verification, buf.tobytes(), False


async def recover_reference(data, metadata, verification, config):
    """Reuse a usable stored extraction during an explicit failed-reference retry."""
    from inspection_engine.image_processing import load_image
    from .storage import digest
    try:
        p = PerceptionV2.model_validate(metadata)
        if not reference_complete(p) or p.image.sha256 != digest(data):
            return None
        loaded = await asyncio.to_thread(load_image, data, settings=config, name="crop.png")
    except (ValueError, TypeError, OSError):
        return None
    # Keep the original extraction and optional evidence. Only use sealed,
    # source-bound verification for the derived annotation.
    effective = p
    try:
        if verification and verification.get("adaptive") and not verification.get("spatial"):
            raise ValueError("Adaptive evidence has no spatial source")
        if verification and verification.get("spatial"):
            from spatial_engine.engine import load_spatial_evidence, source_ref
            spatial = load_spatial_evidence(verification["spatial"])
            if spatial.source != source_ref(p):
                raise ValueError("Spatial source mismatch")
            adaptive = verification.get("adaptive") or {}
            if adaptive:
                from adaptive_verification.schemas import VerificationEvidence
                from adaptive_verification.reconcile import validate_plan_source
                evidence = VerificationEvidence.model_validate(adaptive)
                evidence.require_integrity()
                validate_plan_source(evidence.plan, p, spatial)
            effective = display_perception(p, adaptive, spatial)
    except Exception as exc:
        import logging
        logging.getLogger(__name__).warning("Stored optional reference evidence unavailable (%s)", type(exc).__name__)
        # Preserve the unusable optional evidence without exposing it to comparison.
        verification = {"spatial": {}, "adaptive": {}, "previous_optional_evidence": verification}
    annotated = await asyncio.to_thread(annotate_v2, loaded.as_array(), effective)
    ok, buf = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 94])
    if not ok:
        raise ReferenceGenerationError("Unable to save Golden Reference.")
    return p.model_dump(mode="json"), verification or {"spatial": {}, "adaptive": {}}, buf.tobytes(), False


async def open_client(config):
    return await AbbyClient(config).open()
