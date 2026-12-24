"""Reference generation using the reference hierarchical and adaptive engines."""
import asyncio
import time
import cv2
from adaptive_verification import AdaptiveConfig, verify_existing
from inspection_engine import AdvancedInspectionEngine, AdvancedInspectionOptions, PerceptionV2, ProcessingStatus
from inspection_engine.abby_client import AbbyClient
from inspection_engine.annotation import annotate_v2
from inspection_engine.coordinates import pixels_to_ai
from spatial_engine import analyze_spatial
from .references import engine_settings

ENGINE_VERSION = "panelsight.hierarchical.v2-adaptive.v1"

def display_perception(primary, adaptive):
    """Project accepted OCR decisions for display, keeping primary evidence immutable."""
    data = primary.model_dump(mode="json") if isinstance(primary, PerceptionV2) else primary
    p = PerceptionV2.model_validate(data)
    data = p.model_dump(mode="json")
    observations = {}
    for device in [*data["devices"], *data["partial_devices"]]:
        for obs in [device["device_id"], *device["upper"], *device["lower"], *device["unassigned"]]:
            observations[obs["obs_id"]] = obs
    for obs in data["unassigned"]:
        observations[obs["obs_id"]] = obs
    for decision in adaptive.get("decisions", []):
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
    devices={d["obs_id"]:d for d in data["devices"]}
    for decision in adaptive.get("decisions",[]):
        finding=decision.get("finding") or {}
        tasks=decision.get("tasks",[])
        accepted={t["task"] for t in tasks if t["outcome"] in ("resolved","confirmed") and not t["review_required"]}
        d=devices.get(decision["obs_id"])
        if d and "device_structure" in accepted and finding.get("device_visibility")=="visible" and finding.get("boundary")=="clear":
            d["visibility"]["status"]="visible"; d["boundary"]="clear"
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
    return PerceptionV2.model_validate(data)

async def generate_reference(data, client, config):
    """Return validated evidence, verification and a deterministic JPEG annotation."""
    # A lossless internal PNG can exceed the original upload's byte limit.
    internal = config.model_copy(update={"max_file_mb": max(config.max_file_mb, (len(data) + 1024) / 1024**2)})
    engine = AdvancedInspectionEngine(internal, client=client)
    deadline = time.monotonic() + config.total_deadline_s
    result = await engine.inspect(data, AdvancedInspectionOptions(name="crop.png", annotate=False))
    p = PerceptionV2.model_validate(result.perception.model_dump(mode="json"))
    if p.status == ProcessingStatus.ERROR or not p.image or not (p.devices or p.partial_devices):
        raise ValueError(p.error.message if p.error else "No valid device evidence was returned.")
    spatial = await asyncio.to_thread(analyze_spatial, p, image=data)
    verification = await verify_existing(p, spatial, data, AdaptiveConfig(enabled=True),
        client=client, deadline=deadline, secrets=config.secrets())
    verification.require_integrity()
    verified = display_perception(p, verification.model_dump(mode="json"))
    annotated = await asyncio.to_thread(annotate_v2, result.original_rgb, verified)
    ok, buf = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 94])
    if not ok:
        raise ValueError("Could not encode the reference annotation.")
    # Preserve all evidence even when it needs another attempt.
    blocking = {"INVALID_BOX", "MISSING_BOX", "MALFORMED_OBSERVATION", "MISSING_FIELD", "INVALID_FIELD",
                "RESPONSE_TRUNCATED", "LIMIT_EXCEEDED", "AMBIGUOUS_DEVICE_BOUNDARY", "IMPLAUSIBLE_ASSOCIATION",
                "ROW_CONFLICT", "DUPLICATE_DETECTION", "DEVICE_NOT_DETECTED"}
    incomplete = (not p.devices or bool(p.partial_devices) or bool(p.unassigned) or
                  any(d.unassigned for d in p.devices) or
                  any(o.association != "provider_observed" for o in p.observations()) or
                  any(i.code.value in blocking for i in p.issues) or
                  any(d.device.box_px is None for d in p.devices) or
                  any(d.review_required for d in verification.decisions))
    return (p.model_dump(mode="json"), {"spatial": spatial.model_dump(mode="json"),
            "adaptive": verification.model_dump(mode="json")}, buf.tobytes(), incomplete)

async def open_client(config):
    return await AbbyClient(config).open()
