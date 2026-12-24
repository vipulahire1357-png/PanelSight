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
    devices={d["obs_id"]:d for d in data["devices"]}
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
    devices = {d["obs_id"]: d for d in data["devices"]}
    for association in spatial_data.get("associations", []):
        if association["status"] != "provider_supported":
            continue
        parent, side = association.get("selected_parent_device_id"), association.get("selected_row")
        obs = next((o for o in data["unassigned"] if o["obs_id"] == association["obs_id"]), None)
        if not obs:
            obs = next((o for d in data["devices"] for o in d["unassigned"]
                        if o["obs_id"] == association["obs_id"]), None)
        if not (obs and obs["kind"] == "ferrule" and parent in devices and side in ("upper", "lower")):
            continue
        if obs.get("parent_device_id") not in (None, parent):
            continue
        data["unassigned"] = [o for o in data["unassigned"] if o["obs_id"] != obs["obs_id"]]
        for device in data["devices"]:
            device["unassigned"] = [o for o in device["unassigned"] if o["obs_id"] != obs["obs_id"]]
        obs.update(parent_device_id=parent, candidate_parent_device_id=None, row=side, association="provider_observed")
        devices[parent][side].append(obs)
    return PerceptionV2.model_validate(data)

def reference_complete(primary, verified, spatial=None, adaptive=None):
    """Validate the effective electrical configuration without discarding source evidence."""
    fatal = {"RESPONSE_TRUNCATED", "RESPONSE_PARSE_WARNING", "LIMIT_EXCEEDED"}
    if (primary.status == ProcessingStatus.ERROR or not primary.image or
            primary.raw_provider_evidence.truncated or not primary.raw_provider_evidence.parsed or
            any(i.code.value in fatal for i in primary.issues)):
        return False
    structural_paths = {"devices", "unassigned", "issues"}
    for d in primary.devices + primary.partial_devices:
        structural_paths.add(d.source_path)
        structural_paths.update(d.source_path + "." + field for field in ("rows", "upper", "lower", "unassigned"))
    if any(i.code.value in ("MISSING_FIELD", "INVALID_FIELD", "MALFORMED_OBSERVATION")
           and i.source_path in structural_paths for i in primary.issues):
        return False
    if not verified.devices or verified.partial_devices or verified.unassigned:
        return False
    from inspection_engine.v2_devices import GROUPING_EVIDENCE
    from .comparison import supported_ferrule
    spatial = spatial.model_dump(mode="json") if hasattr(spatial, "model_dump") else spatial
    for d in verified.devices:
        label = d.device_id
        if (not d.device.box_valid or d.boundary != "clear" or d.visibility.status != "visible" or
                d.device_type in ("unknown", "other") or d.unassigned or
                d.boundary_evidence not in GROUPING_EVIDENCE.get(d.device_type, ()) or
                any(i.value=="AMBIGUOUS_DEVICE_BOUNDARY" for i in d.issues) or
                label.association != "provider_observed" or label.label_visibility != "present" or
                not label.box_valid or label.status != "ok" or not label.text):
            return False
        for side in ("upper", "lower"):
            ferrules, state = getattr(d, side), getattr(d.rows, side)
            if state not in ("present", "empty") or (state == "present") != bool(ferrules):
                return False
            if any(not f.box_valid or f.status != "ok" or not f.text or
                   not supported_ferrule(f,d.obs_id,side,spatial,adaptive)
                   for f in ferrules):
                return False
    return True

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
    verified = display_perception(p, verification.model_dump(mode="json"), spatial)
    annotated = await asyncio.to_thread(annotate_v2, result.original_rgb, verified)
    ok, buf = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 94])
    if not ok:
        raise ValueError("Could not encode the reference annotation.")
    incomplete = not reference_complete(p, verified, spatial, verification.model_dump(mode="json"))
    return (p.model_dump(mode="json"), {"spatial": spatial.model_dump(mode="json"),
            "adaptive": verification.model_dump(mode="json")}, buf.tobytes(), incomplete)

async def open_client(config):
    return await AbbyClient(config).open()
