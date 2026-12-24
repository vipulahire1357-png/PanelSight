"""Read-only, disk-backed export of one project's stored evidence."""
import csv
import hashlib
import io
import json
import logging
import ntpath
import os
import re
import tempfile
import uuid
import zipfile
from collections import Counter
from contextlib import ExitStack
from datetime import date, datetime
from pathlib import Path, PurePosixPath

from django.conf import settings
from django.utils import timezone
from PIL import Image

from ..inspection_models import InspectionBatch, InspectionComparison
from ..models import ReferenceImage, normalized
from .comparison import CODES
from .inspection import hash_json, snapshot
from .storage import evidence_path

log = logging.getLogger(__name__)
VERSION = "panelsight.dataset.v1"
ROOT = "PanelSight_PROJECT"
INDEXES = ("images", "devices", "observations", "connections", "comparison_pairs",
           "defects", "inspection_results", "annotation_status")
DEFECT_CODES = (
    "WRONG_DEVICE_TYPE", "WRONG_DEVICE_LABEL", "SWAPPED_DEVICE_LABELS", "MISSING_DEVICE_LABEL",
    "MISSING_DEVICE", "EXTRA_DEVICE", "WRONG_FERRULE_ID", "SWAPPED_FERRULES",
    "INCORRECT_FERRULE_POSITION", "EXTRA_FERRULE", "MISSING_FERRULE", "UNREADABLE_OCR", "OCCLUDED_FERRULE",
)
CLASSES = {code: i for i, code in enumerate(DEFECT_CODES, 1)}
DESCRIPTIONS = (
    "Physical device type differs from the expected type.", "Readable device-mounted label differs.",
    "Two devices carry each other's expected labels.", "Expected device-mounted label is confirmed absent.",
    "Expected physical device is confirmed absent.", "Unexpected physical device is confirmed present.",
    "Readable ferrule ID differs at the corresponding terminal.", "Two ferrules occupy each other's expected positions.",
    "Ferrule is connected to an incorrect terminal or side.", "Unexpected physical ferrule is confirmed present.",
    "Expected ferrule is confirmed absent.", "Physical ferrule is present but its OCR cannot be read.",
    "Visual evidence supports obstruction of a physical ferrule.",
)
SENSITIVE = re.compile(r"api.?key|password|passwd|secret|authorization|credential|cookie|private.?key|access.?key|"
                       r"(?:^|[_-])(?:access|refresh|auth|session|bearer|id)[_-]?token(?:$|[_-])|^token$", re.I)
SECRET_VALUE = re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]+|sk-[A-Za-z0-9_-]{12,}")
ASSIGNMENT = re.compile(r"(?i)((?:api.?key|password|secret|token|authorization)\s*[:=]\s*)[^\s,;]+")
SERVER_PATH = re.compile(r'(?i)\b[A-Z]:[\\/][^\s"<>|]+|\\\\[^\s\\]+\\[^\s"<>|]+|'
                         r'/(?:home|tmp|var|etc|Users|mnt|opt|srv|app|workspace)/[^\s"<>|]+')
FORMATS = {"JPEG": (".jpg", ".jpeg"), "PNG": (".png",), "WEBP": (".webp",),
           "BMP": (".bmp",), "TIFF": (".tif", ".tiff")}


class ExportError(ValueError):
    """Stored evidence cannot safely be exported."""


def clean(value):
    """Sanitize export copies, never the stored evidence."""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if SENSITIVE.search(str(key)) or str(key).lower() in ("logs", "debug", "endpoint_path"):
                continue
            if key == "raw_provider_evidence" and isinstance(item, dict):
                item = dict(item)
                if isinstance(item.get("text"), str):
                    try:
                        parsed = json.loads(item["text"])
                        sanitized = clean(parsed)
                        if sanitized != parsed:
                            item["text"] = json.dumps(sanitized, ensure_ascii=False)
                    except (TypeError, ValueError):
                        item["text"] = None
            result[key] = clean(item)
        return result
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if isinstance(value, str):
        if ntpath.isabs(value):
            return "[server path removed]"
        for secret in (settings.SECRET_KEY, os.environ.get("ABBY_API_KEY", "")):
            if secret:
                value = value.replace(secret, "[redacted]")
        value = SECRET_VALUE.sub("[redacted]", value)
        value = SERVER_PATH.sub("[server path removed]", value)
        return ASSIGNMENT.sub(r"\1[redacted]", value)
    return value


def safe_part(value):
    part = re.sub(r"[^A-Za-z0-9_-]+", "_", str(value)).strip("_")[:80] or "unnamed"
    if re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", part, re.I):
        return "_" + part
    return part


def export_filename(project):
    return f"PanelSight_{safe_part(clean(project.name))}_{project.created_at:%Y-%m-%d}_{project.id}.zip"


def uid(project, *parts):
    return str(uuid.uuid5(project.id, ":".join(str(p) for p in parts)))


def json_bytes(data):
    return (json.dumps(clean(data), ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def csv_cell(value):
    if value is None:
        return ""
    text = str(clean(value))
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r", "\n")) else text


def require_owned_path(path, owner):
    if not path:
        return
    try:
        resolved = evidence_path(path)
        resolved.relative_to(Path(settings.MEDIA_ROOT).resolve().joinpath(*owner))
    except (ValueError, OSError):
        raise ExportError("Stored evidence is outside its owning record.") from None


def defect_schema():
    return dict(schema_version=VERSION, classes=[
        dict(id=i, code=code, name=CODES[code], level="device" if i <= 6 else "ferrule",
             description=DESCRIPTIONS[i-1], schema_version=VERSION)
        for i, code in enumerate(DEFECT_CODES, 1)])


class Archive:
    def __init__(self, project, archive, directory):
        self.project, self.zip, self.directory = project, archive, directory
        self.inventory, self.missing = [], []
        self.artifacts, self.versions = {}, {}
        self.counts = Counter()
        self.engine_versions, self.schema_versions = set(), set()
        self.files = ExitStack()
        try:
            self.indexes = {name: self.files.enter_context(open(os.path.join(directory, name + ".jsonl"),
                "w", encoding="utf-8", newline="\n")) for name in INDEXES}
            self.history = self.files.enter_context(open(os.path.join(directory, "history.csv"), "w", encoding="utf-8", newline=""))
            self.defects_csv = self.files.enter_context(open(os.path.join(directory, "defects.csv"), "w", encoding="utf-8", newline=""))
        except Exception:
            self.files.close()
            raise
        self.hw, self.dw = csv.writer(self.history), csv.writer(self.defects_csv)
        self.hw.writerow(("project_id", "project_name", "panel_id", "vertical_id", "inspector", "attempt_id",
            "submitted_at", "completed_at", "processing_status", "verdict", "images", "matched", "defects", "unevaluated"))
        self.dw.writerow(("defect_id", "class_id", "code", "project", "panel", "vertical", "attempt", "device",
                          "position", "expected", "observed", "supporting_image_ids", "verification_status"))

    def close(self):
        self.files.close()

    def record(self, index, data):
        self.indexes[index].write(json.dumps(clean(data), ensure_ascii=False, allow_nan=False) + "\n")
        self.counts[index] += 1
        if index == "observations":
            self.counts[data["object_kind"]] += 1
        if index == "connections" and data.get("device_observation_id") and data.get("association_status") == "provider_observed":
            self.counts["established_connections"] += 1
        if index == "defects":
            self.counts[data["defect_code"]] += 1
        if index == "annotation_status" and data.get("machine_generated"):
            self.counts["machine_annotations"] += 1

    def add_stream(self, name, stream, expected=None):
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts or any(c in name for c in ("\\", ":", "\0")) or not path.parts:
            raise ExportError("Unsafe archive entry.")
        checksum, size = hashlib.sha256(), 0
        with self.zip.open(f"{ROOT}/{path}", "w", force_zip64=True) as out:
            while chunk := stream.read(1024 * 1024):
                checksum.update(chunk); size += len(chunk); out.write(chunk)
        sha = checksum.hexdigest()
        if expected and sha != expected:
            raise ExportError("Stored evidence changed during export.")
        self.inventory.append(dict(path=str(path), size=size, sha256=sha))

    def add_json(self, path, data):
        self.add_stream(path, io.BytesIO(json_bytes(data)))

    def unavailable(self, identity, kind, reason):
        self.missing.append(dict(source_id=str(identity), artifact_type=kind, reason=reason))

    def artifact(self, source_id, kind, stored_path, sha, directory, context, parent=None,
                 crop_box=None, timestamp=None, optional=False):
        if not stored_path or not sha:
            if optional:
                self.unavailable(source_id, kind, "Artifact or stored hash unavailable.")
                return None
            raise ExportError("Required image artifact or hash is missing.")
        writing = False
        try:
            path = evidence_path(stored_path)
            with path.open("rb") as stream:
                checksum = hashlib.sha256()
                while chunk := stream.read(1024 * 1024):
                    checksum.update(chunk)
                if checksum.hexdigest() != sha:
                    raise ValueError("Evidence integrity check failed.")
                stream.seek(0)
                with Image.open(stream) as image:
                    width, height, fmt = *image.size, image.format
                    exif = Image.Exif()
                    if image.info.get("exif"):
                        exif.load(image.info["exif"])
                    orientation = exif.get(274) or getattr(image, "tag_v2", {}).get(274)
                if fmt not in FORMATS:
                    raise ValueError("Unsupported image format.")
                stream.seek(0)
                if sha in self.artifacts:
                    archive_path = self.artifacts[sha]
                else:
                    suffix = ntpath.splitext(stored_path)[1].lower()
                    archive_path = directory + "/" + kind + (suffix if suffix in FORMATS[fmt] else FORMATS[fmt][0])
                    writing = True
                    self.add_stream(archive_path, stream, sha)
                    self.artifacts[sha] = archive_path
        except (OSError, ValueError) as exc:
            if optional and not writing:
                self.unavailable(source_id, kind, "Optional artifact missing or failed integrity validation.")
                return None
            raise ExportError("Required image artifact is missing or failed integrity validation.") from exc
        image_id = uid(self.project, "image", source_id, kind)
        self.record("images", dict(context, image_id=image_id, artifact_type=kind, parent_image_id=parent,
            path=archive_path, width=width, height=height, format=fmt, sha256=sha, created_at=timestamp,
            crop_metadata=crop_box, exif_orientation=orientation,
            coordinate_space="orientation_corrected_crop" if kind == "crop" else "visualization" if kind == "annotated" else "original_file",
            annotation_available=kind == "crop" and bool(context.get("metadata_available")),
            training_eligibility="visualization_only" if kind == "annotated" else "requires_review"))
        return image_id

    def annotations(self, metadata, verification, crop_id, context, directory):
        """Index the stored effective view once; retain the raw view in the evidence JSON."""
        try:
            if not metadata:
                raise ValueError("No primary evidence")
            from inspection_engine import PerceptionV2
            from .perception import display_perception
            from .evidence_comparison import safe_optional
            primary = PerceptionV2.model_validate(metadata)
            if not primary.image or primary.image.sha256 != context.get("crop_sha256"):
                raise ValueError("Perception image identity mismatch.")
            verification = verification or {}
            spatial, adaptive = safe_optional(primary, verification.get("spatial"), verification.get("adaptive"))
            effective = display_perception(primary, adaptive, spatial).model_dump(mode="json")
        except (ValueError, TypeError, KeyError):
            self.unavailable(context.get("source_id"), "annotations", "Stored perception unavailable or invalid.")
            self.add_json(directory + "/effective_configuration.json", None)
            self.record("annotation_status", dict(context, image_id=crop_id, annotation_source=None,
                machine_generated=False, human_verified=False, human_verification_status="not_recorded",
                verification_status="unavailable", annotation_revision=None,
                limitations=["Primary annotations unavailable."], suggested_eligibility="exclude"))
            return {}, {}
        self.add_json(directory + "/effective_configuration.json", {
            k: effective.get(k) for k in ("schema_version", "image", "coordinates", "devices",
                                         "partial_devices", "unassigned")})
        devices, lookup = {}, {}
        common = dict(context, image_id=crop_id)
        decisions = {d["obs_id"]: d for d in adaptive.get("decisions", [])} if adaptive else {}

        def verification_status(oid):
            decision = decisions.get(oid)
            return ("not_recorded" if not decision else "review_required"
                    if decision.get("review_required", True) else "machine_checked")

        all_devices = [*effective.get("devices", []), *effective.get("partial_devices", [])]
        for d in all_devices:
            did = uid(self.project, crop_id, "device", d["obs_id"])
            devices[d["obs_id"]] = did
            label, box = d["device_id"], d["device"].get("box_px")
            if box:
                lookup.setdefault(("device", tuple(box)), []).append(
                    dict(id=did, device_id=did, source_id=d["obs_id"], device_label=label.get("text"),
                         device_type=d["device_type"]))
            self.record("devices", dict(common, device_observation_id=did, source_observation_id=d["obs_id"],
                device_type=d["device_type"], identification_text=label.get("text"), bbox_xyxy_pixels=box,
                bbox_normalized_yxyx=d["device"].get("box_ai"),
                label_observation_id=uid(self.project, crop_id, "observation", label["obs_id"]),
                visibility=d.get("visibility"), boundary=d.get("boundary"), boundary_evidence=d.get("boundary_evidence"),
                evidence_source="effective_machine", annotation_source="ABBY",
                verification_status=verification_status(d["obs_id"]), human_verified=False))
        items = []
        for d in all_devices:
            items.append((d["device_id"], None))
            for side in ("upper", "lower"):
                objects = d.get(side, [])
                located = [o for o in objects if o.get("box_valid") and o.get("association") == "provider_observed"]
                center = lambda o: (o["box_px"][0] + o["box_px"][2]) / 2
                ordered = sorted(located, key=lambda o: (center(o), o["obs_id"]))
                centers = Counter(center(o) for o in ordered)
                # Rank only a fully associated, visible row. This is an observed
                # left-to-right rank, not a manufacturer terminal number.
                complete_row = ((d.get("visibility") or {}).get("status") == "visible" and d.get("boundary") == "clear"
                    and (d.get("rows") or {}).get(side) == "present" and len(located) == len(objects))
                positions = {o["obs_id"]: i for i, o in enumerate(ordered, 1)
                             if complete_row and centers[center(o)] == 1}
                items.extend((o, positions.get(o["obs_id"])) for o in objects)
            items.extend((o, None) for o in d.get("unassigned", []))
        items.extend((o, None) for o in effective.get("unassigned", []))
        dmap = {d["obs_id"]: d for d in all_devices}
        for o, position in items:
            oid = uid(self.project, crop_id, "observation", o["obs_id"])
            parent = o.get("parent_device_id") if o.get("association") == "provider_observed" else None
            d = dmap.get(parent, {})
            label = (d.get("device_id") or {}).get("text")
            if o.get("box_px"):
                lookup.setdefault((o["kind"], tuple(o["box_px"])), []).append(
                    dict(id=oid, device_id=devices.get(parent), source_id=o["obs_id"], side=o.get("row"), position=position,
                         device_label=label, device_type=d.get("device_type"), ocr_status=o.get("status")))
            self.record("observations", dict(common, observation_id=oid, source_observation_id=o["obs_id"],
                object_kind=o["kind"], parent_device_observation_id=devices.get(parent),
                candidate_device_observation_id=devices.get(o.get("candidate_parent_device_id")),
                device_type=d.get("device_type"), device_label=label, side=o.get("row"),
                terminal_position=position if parent else None, text=o.get("text"), ocr_status=o.get("status"),
                position_source="observed_left_to_right_rank" if parent and position else None,
                bbox_xyxy_pixels=o.get("box_px"), bbox_normalized_yxyx=o.get("box_ai"),
                association_status=o.get("association"), visibility=o.get("label_visibility"),
                expected_area=o.get("expected_area"), provenance=o.get("provenance"),
                evidence_source="effective_machine", annotation_source="ABBY",
                verification_status=verification_status(o["obs_id"]), human_verified=False))
            if o["kind"] == "ferrule":
                self.record("connections", dict(common, connection_id=uid(self.project, crop_id, "connection", o["obs_id"]),
                    device_observation_id=devices.get(parent), ferrule_observation_id=oid,
                    candidate_device_observation_id=devices.get(o.get("candidate_parent_device_id")),
                    device_label=label, ferrule_text=o.get("text"), side=o.get("row"),
                    terminal_position=position if parent else None, association_evidence=o.get("provenance"),
                    position_source="observed_left_to_right_rank" if parent and position else None,
                    association_status=o.get("association"), verification_status=verification_status(o["obs_id"]),
                    human_verified=False))
        self.record("annotation_status", dict(common, annotation_source="ABBY", machine_generated=True,
            human_verified=False, human_verification_status="not_recorded",
            verification_status="available" if adaptive else "not_recorded",
            annotation_revision=metadata.get("schema_version"),
            limitations=["Machine-generated annotations require review before training."],
            suggested_eligibility="review_required"))
        return devices, lookup

    def reference(self, ref, snap, vertical):
        if (not ref.job_id or ref.vertical.project_id != self.project.id or ref.vertical_id != vertical.id
            or snap.get("id") != str(ref.id) or snap.get("vertical") != str(vertical.id)
            or snap.get("job") != str(ref.job_id) or snap.get("crop_path") != ref.crop_path
            or snap.get("crop_sha256") != ref.crop_sha256):
            raise ExportError("Reference snapshot ownership or image identity mismatch.")
        for path in (ref.original_path, snap.get("crop_path"), snap.get("annotated_path")):
            require_owned_path(path, (str(ref.id),))
        version = uid(self.project, "reference-version", hash_json(snap))
        if version in self.versions:
            with open(os.path.join(self.directory, version + ".json"), encoding="utf-8") as stream:
                cache = json.load(stream)
            return dict(self.versions[version], devices=cache["devices"], lookup={
                (kind, tuple(box)): items for kind, box, items in cache["lookup"]})
        directory = ("verticals/" + safe_part(vertical.vertical_id) + "_" + str(vertical.id) +
            "/golden_references/" + safe_part(vertical.panel_id) + "/reference_set_" + str(ref.job_id) +
            "/" + safe_part(snap.get("name") or ref.device_name) + "/reference_" + str(ref.id) + "_" + version)
        context = dict(project_id=str(self.project.id), panel_id=vertical.panel_id, vertical_id=vertical.vertical_id,
            vertical_uuid=str(vertical.id), source="reference", source_id=str(ref.id), device_group=snap.get("name"),
            reference_version_id=version, reference_family_id=str(ref.job_id), inspection_attempt_id=None,
            capture_id=str(ref.id), metadata_available=bool(snap.get("metadata")), processing_status=ref.state)
        context["crop_sha256"] = snap["crop_sha256"]
        original = self.artifact(version, "original", ref.original_path, ref.original_sha256, directory, context,
                                 crop_box=ref.crop_box, timestamp=ref.created_at.isoformat())
        crop = self.artifact(version, "crop", snap["crop_path"], snap["crop_sha256"], directory, context,
                             parent=original, crop_box=ref.crop_box, timestamp=ref.created_at.isoformat())
        annotated = self.artifact(version, "annotated", snap.get("annotated_path"), snap.get("annotated_sha256"),
            directory, context, parent=crop, optional=True, timestamp=ref.generated_at.isoformat() if ref.generated_at else None)
        self.add_json(directory + "/metadata.json", snap.get("metadata"))
        self.add_json(directory + "/verification.json", snap.get("verification"))
        devices, lookup = self.annotations(snap.get("metadata"), snap.get("verification"), crop, context, directory)
        if snap.get("engine_version"): self.engine_versions.add(snap["engine_version"])
        if snap.get("schema_version"): self.schema_versions.add(snap["schema_version"])
        mapping = dict(reference_id=str(ref.id), version_id=version, job_id=str(ref.job_id), name=snap.get("name"),
            crop_sha256=snap["crop_sha256"], original_sha256=ref.original_sha256, annotated_sha256=snap.get("annotated_sha256"),
            snapshot_sha256=hash_json(snap), metadata_sha256=hash_json(snap.get("metadata")),
            verification_sha256=hash_json(snap.get("verification")), engine_version=snap.get("engine_version"),
            schema_version=snap.get("schema_version"), original_image_id=original, crop_image_id=crop,
            annotated_image_id=annotated)
        with open(os.path.join(self.directory, version + ".json"), "w", encoding="utf-8") as stream:
            json.dump(dict(devices=devices, lookup=[(kind, box, items) for (kind, box), items in lookup.items()]), stream)
        self.versions[version] = mapping
        return dict(mapping, devices=devices, lookup=lookup)

    @staticmethod
    def locate(lookup, box, kind, device=None):
        matches = lookup.get((kind, tuple(box)), []) if box else []
        if device:
            associated = [m for m in matches if m.get("device_id") == device]
            # A misplaced ferrule may belong to a different observed device.
            matches = associated or (matches if len(matches) == 1 else [])
        return matches[0] if len(matches) == 1 else None

    def attempt(self, batch, current):
        vertical = batch.reference_vertical
        if vertical.project_id != self.project.id or batch.session.project_id != self.project.id:
            raise ExportError("Inspection ownership mismatch.")
        refs = {}
        for snap in batch.reference_snapshot:
            ref = ReferenceImage.objects.select_related("vertical", "job").filter(
                pk=snap.get("id"), vertical__project=self.project).first()
            if not ref:
                raise ExportError("Historical reference is unavailable.")
            refs[str(ref.id)] = self.reference(ref, snap, vertical)
        directory = ("verticals/" + safe_part(vertical.vertical_id) + "_" + str(vertical.id) +
            "/inspections/" + safe_part(batch.session.panel_id) + "/attempt_" + str(batch.id))
        comparison = InspectionComparison.objects.filter(batch=batch).first()
        report = comparison.report if comparison else {}
        revision = comparison.sha256 if comparison else None
        if comparison and hash_json(report) != revision:
            raise ExportError("Stored comparison integrity check failed.")
        if report.get("reference_snapshot_sha256") and report["reference_snapshot_sha256"] != hash_json(batch.reference_snapshot):
            raise ExportError("Stored reference snapshot integrity check failed.")
        previous = report.get("previous_result")
        while previous:
            if hash_json(previous.get("report")) != previous.get("sha256"):
                raise ExportError("Previous comparison revision integrity check failed.")
            previous = previous.get("report", {}).get("previous_result")
        self.add_json(directory + "/reference_snapshot.json", batch.reference_snapshot)
        self.add_json(directory + "/comparison.json", report if comparison else None)
        self.add_json(directory + "/defects.json", report.get("findings", []))
        image_maps = {}
        for image in batch.images.select_related("reference").order_by("created_at", "id"):
            rid, source_id = str(image.reference_id), str(image.id)
            if rid not in refs:
                raise ExportError("Inspection image is not bound to its reference snapshot.")
            for path in (image.original_path, image.crop_path):
                require_owned_path(path, ("inspections", source_id))
            refmap = refs[rid]
            imgdir = directory + "/" + safe_part(refmap.get("name")) + "/image_" + source_id
            evidence = image.evidence or {}
            context = dict(project_id=str(self.project.id), panel_id=batch.session.panel_id,
                vertical_id=vertical.vertical_id, vertical_uuid=str(vertical.id), source="inspection",
                source_id=source_id, device_group=refmap.get("name"), reference_version_id=refmap["version_id"],
                reference_family_id=refmap["job_id"], inspection_attempt_id=str(batch.id), capture_id=source_id,
                metadata_available=bool(evidence.get("primary")), processing_status=image.state)
            context["crop_sha256"] = image.crop_sha256
            original = self.artifact(source_id, "original", image.original_path, image.original_sha256, imgdir,
                                     context, crop_box=image.crop_box, timestamp=image.created_at.isoformat())
            crop = self.artifact(source_id, "crop", image.crop_path, image.crop_sha256, imgdir, context,
                                 parent=original, crop_box=image.crop_box, timestamp=image.created_at.isoformat())
            self.counts["inspection_captures"] += 1
            self.add_json(imgdir + "/evidence.json", evidence)
            _, lookup = self.annotations(evidence.get("primary"),
                dict(spatial=evidence.get("spatial"), adaptive=evidence.get("adaptive")), crop, context, imgdir)
            absences = {}
            if evidence.get("absence"):
                from adaptive_verification.absence import AbsenceVerificationEvidence
                try:
                    from inspection_engine import PerceptionV2
                    from .perception import display_perception
                    from .evidence_comparison import safe_optional
                    absence = AbsenceVerificationEvidence.model_validate(evidence["absence"])
                    absence.require_integrity()
                    primary = PerceptionV2.model_validate(evidence["primary"])
                    spatial, adaptive = safe_optional(primary, evidence.get("spatial"), evidence.get("adaptive"))
                    observed = display_perception(primary, adaptive, spatial)
                    if (absence.plan.reference_id != rid or absence.plan.reference_version != refmap["crop_sha256"]
                        or absence.plan.inspection_id != primary.inspection_id
                        or absence.plan.inspection_image_sha256 != image.crop_sha256
                        or absence.plan.signature_sha256 != hash_json([rid, refmap["crop_sha256"]])
                        or absence.plan.inspection_perception_sha256 != hash_json(observed.model_dump(mode="json"))):
                        raise ValueError("Absence binding mismatch.")
                    targets = {t.target_id: t for t in absence.plan.targets}
                    for decision in absence.decisions:
                        if decision.outcome == "confirmed_empty":
                            target = targets[decision.target_id]
                            absences[target.finding_id] = dict(image_id=crop, region_xyxy_pixels=list(decision.region_px),
                                evidence_sha256=absence.evidence_sha256, kind=decision.kind)
                except (ValueError, TypeError, KeyError):
                    self.unavailable(source_id, "absence_verification", "Stored absence evidence failed validation.")
            image_maps[source_id] = dict(crop=crop, lookup=lookup, ref=refmap, absences=absences,
                                         evidence_sha256=hash_json(evidence))
        events = {}
        for finding in report.get("findings", []):
            if finding.get("code") not in CLASSES or finding.get("reference_id") not in refs:
                raise ExportError("Unknown or unbound electrical finding.")
            events[finding["id"]] = dict(event_id=uid(self.project, "defect", batch.id, revision, finding["id"]),
                finding=finding, participants=[], absence_regions=[])
        matched = set()
        for view in report.get("images", []):
            source_id, rid = view["image_id"], view["reference_id"]
            if source_id not in image_maps or rid not in refs or image_maps[source_id]["ref"]["version_id"] != refs[rid]["version_id"]:
                raise ExportError("Comparison references an unrelated image or reference.")
            im, refmap = image_maps[source_id], refs[rid]
            comp = view.get("comparison") or {}
            for row in comp.get("rows", []):
                label, code = row.get("observation", ""), row.get("code")
                if label in ("Upper association", "Lower association", "Ferrule association"):
                    continue
                kind = ("device" if label in ("Device", "Device Type") else
                        "device_label" if label == "Device Label" else "ferrule")
                expected = self.locate(refmap["lookup"], row.get("expected_box"), kind, refmap["devices"].get(row.get("device")))
                observed_source = comp.get("correspondence", {}).get(row.get("device"), row.get("device"))
                observed_device = uid(self.project, im["crop"], "device", observed_source) if observed_source else None
                observed = self.locate(im["lookup"], row.get("observed_box"), kind, observed_device)
                if code in ("MISSING_DEVICE", "MISSING_DEVICE_LABEL", "MISSING_FERRULE") or (
                        row.get("observed") is None and code not in ("UNREADABLE_OCR", "OCCLUDED_FERRULE")):
                    observed = None
                if code in ("EXTRA_DEVICE", "EXTRA_FERRULE"):
                    expected = None
                linked = []
                for event in events.values():
                    f = event["finding"]
                    if f["code"] != code or f["reference_id"] != rid:
                        continue
                    if (row.get("expected_box") and row["expected_box"] == f.get("expected_box") or
                        any(s.get("image_id") == source_id and s.get("box") is not None and
                            s["box"] == row.get("observed_box") for s in f.get("support", []))):
                        linked.append(event)

                def object_data(obj, crop, box, value):
                    if not obj:
                        return None
                    return dict(observation_id=None if kind == "device" else obj["id"],
                        device_observation_id=obj.get("device_id"), image_id=crop, text=value,
                        device_label=obj.get("device_label"), device_type=obj.get("device_type"),
                        ocr_status=obj.get("ocr_status"), side=obj.get("side"),
                        terminal_position=obj.get("position"),
                        position_source="observed_left_to_right_rank" if obj.get("position") else None,
                        bbox_xyxy_pixels=box)

                pair_id = uid(self.project, "pair", batch.id, revision, source_id, row.get("slot") or hash_json(row))
                pair = dict(pair_id=pair_id, project_id=str(self.project.id), panel_id=batch.session.panel_id,
                    vertical_id=vertical.vertical_id, inspection_attempt_id=str(batch.id), comparison_revision=revision,
                    reference_version_id=refmap["version_id"], reference_image_id=refmap["crop_image_id"],
                    inspection_image_id=im["crop"], observation=label, expected_value=row.get("expected"),
                    observed_value=row.get("observed"),
                    expected=object_data(expected, refmap["crop_image_id"], row.get("expected_box"), row.get("expected")),
                    observed=object_data(observed, im["crop"], row.get("observed_box"), row.get("observed")),
                    expected_bbox_xyxy_pixels=row.get("expected_box"),
                    observed_bbox_xyxy_pixels=row.get("observed_box") if observed else None,
                    result=row.get("result"), defect_ids=[e["event_id"] for e in linked],
                    unresolved=row.get("reason"), slot=row.get("slot"))
                self.record("comparison_pairs", pair)
                for event in linked:
                    event["participants"].append(dict(pair_id=pair_id, expected=pair["expected"], observed=pair["observed"],
                        expected_value=pair["expected_value"], observed_value=pair["observed_value"], observation=label,
                        reference_image_id=refmap["crop_image_id"], inspection_image_id=im["crop"]))
                    parts = (row.get("slot") or "").split(":", 2)
                    key = row.get("device") if kind in ("device", "device_label") else (
                        [row.get("device"), "upper" if label.startswith("Upper") else "lower", parts[2]]
                        if len(parts) == 3 else None)
                    region = im["absences"].get(hash_json(key)) if key is not None else None
                    if region and region not in event["absence_regions"]:
                        event["absence_regions"].append(region)
                if row.get("slot") and row.get("result") == "Match" and not code:
                    matched.add((rid, row["slot"]))
        for event in events.values():
            f, participants = event["finding"], event["participants"]
            support = [dict(inspection_image_id=image_maps.get(s.get("image_id"), {}).get("crop"),
                source_image_id=s.get("image_id"), bbox_xyxy_pixels=s.get("box")) for s in f.get("support", [])]
            if any(s["inspection_image_id"] is None for s in support):
                raise ExportError("Defect references an unrelated inspection image.")
            single = participants[0] if len(participants) == 1 else {}
            affected = sorted({obj["device_observation_id"] for p in participants
                for obj in (p.get("expected"), p.get("observed")) if obj and obj.get("device_observation_id")})
            defect = dict(defect_id=event["event_id"], source_finding_id=f["id"], defect_class_id=CLASSES[f["code"]],
                defect_code=f["code"], defect_level="device" if CLASSES[f["code"]] <= 6 else "ferrule",
                project_id=str(self.project.id), panel_id=batch.session.panel_id, vertical_id=vertical.vertical_id,
                inspection_attempt_id=str(batch.id), comparison_revision=revision,
                reference_version_id=refs[f["reference_id"]]["version_id"], affected_device=f.get("device"),
                affected_device_observation_ids=affected, observation=f.get("observation"),
                expected=single.get("expected"), observed=single.get("observed"),
                expected_value=f.get("expected"), observed_value=f.get("observed"), participants=participants,
                supporting_images=support, expected_bbox_xyxy_pixels=f.get("expected_box"), reference_anchor=f.get("anchor"),
                verified_absence_regions=event["absence_regions"], result="DEFECT",
                decision_source="deterministic_comparison", annotation_source="ABBY", human_verified=False)
            self.record("defects", defect)
            position = next((p.get("observed") or p.get("expected") for p in participants
                             if p.get("observed") or p.get("expected")), {}) or {}
            self.dw.writerow(map(csv_cell, (event["event_id"], CLASSES[f["code"]], f["code"], self.project.name,
                batch.session.panel_id, vertical.vertical_id, batch.id, f.get("device"), position.get("terminal_position"),
                f.get("expected"), f.get("observed"), ";".join(s["inspection_image_id"] for s in support), "machine_generated")))
        mappings = [{k:v for k,v in r.items() if k not in ("devices", "lookup")} for r in refs.values()]
        self.add_json(directory + "/artifact_mapping.json", mappings)
        required = sum(v.get("required", 0) for v in report.get("coverage", {}).values())
        unresolved = sum(max(0, v.get("required", 0)-v.get("resolved", 0)) for v in report.get("coverage", {}).values())
        self.counts["matched"] += len(matched)
        self.counts["unevaluated"] += unresolved
        inspection = dict(project_id=str(self.project.id), panel_id=batch.session.panel_id, vertical_id=vertical.vertical_id,
            inspection_attempt_id=str(batch.id), inspector=batch.session.inspector_name, submitted_at=batch.submitted_at,
            completed_at=batch.finished_at, processing_status=batch.state, verdict=batch.verdict or None, current=current,
            comparison_revision=revision, reference_snapshot_sha256=hash_json(batch.reference_snapshot),
            reference_versions=mappings, image_ids=[i["crop"] for i in image_maps.values()],
            image_evidence_sha256={k:v["evidence_sha256"] for k,v in image_maps.items()},
            defect_ids=[e["event_id"] for e in events.values()], required_observations=required if comparison else None,
            matched_observations=len(matched) if comparison else None, confirmed_defects=len(events),
            unevaluated_observations=unresolved if comparison else None)
        self.add_json(directory + "/inspection.json", inspection)
        self.record("inspection_results", {k:v for k,v in inspection.items() if k != "inspector"})
        self.hw.writerow(map(csv_cell, (self.project.id, self.project.name, batch.session.panel_id, vertical.vertical_id,
            batch.session.inspector_name, batch.id, batch.submitted_at, batch.finished_at, batch.state,
            batch.verdict or "Not evaluated", len(image_maps), len(matched) if comparison else None, len(events),
            unresolved if comparison else None)))

    def build(self):
        project = self.project
        self.add_json("project.json", dict(id=project.id.__str__(), name=project.name,
            description=project.description, created_at=project.created_at,
            status="Archived" if project.is_archived else "Active", archived_at=project.archived_at))
        families, reference_ids, panels = set(), set(), set()
        references = ReferenceImage.objects.filter(vertical__project=project, state="completed").select_related(
            "vertical", "job").order_by("created_at", "id")
        for ref in references.iterator():
            self.reference(ref, snapshot([ref])[0], ref.vertical)
            families.add(str(ref.job_id))
            reference_ids.add(str(ref.id))
        seen = set()
        batches = InspectionBatch.objects.filter(session__project=project, submitted_at__isnull=False).select_related(
            "session", "reference_vertical").order_by("-submitted_at", "-id")
        for batch in batches.iterator():
            panel = normalized(batch.session.panel_id)
            key = (panel, normalized(batch.reference_vertical.vertical_id))
            panels.add(panel)
            self.attempt(batch, key not in seen)
            seen.add(key)
        for stream in [*self.indexes.values(), self.history, self.defects_csv]:
            stream.flush()
        for name in INDEXES:
            with open(os.path.join(self.directory, name + ".jsonl"), "rb") as stream:
                self.add_stream("dataset/" + name + ".jsonl", stream)
        for name, target in (("history.csv", "inspection_history.csv"), ("defects.csv", "defect_records.csv")):
            with open(os.path.join(self.directory, name), "rb") as stream:
                self.add_stream("reports/" + target, stream)
        self.add_json("dataset/schema/object_classes.json", dict(schema_version=VERSION, classes=[
            dict(id=1, name="Electrical device", kind="device",
                 device_types=["terminal_block", "mcb", "fuse", "vmr", "other", "unknown"]),
            dict(id=2, name="Device identification label", kind="device_label"),
            dict(id=3, name="Ferrule", kind="ferrule")]))
        self.add_json("dataset/schema/defect_classes.json", defect_schema())
        self.add_json("dataset/schema/coordinate_conventions.json", dict(schema_version=VERSION,
            origin="top-left", pixel_boxes="xyxy, half-open [x1,y1,x2,y2)",
            normalized_boxes="yxyx, integer 0–1000 in the orientation-corrected crop",
            dimensions="Image index dimensions describe encoded files. Perception image dimensions describe the orientation-corrected crop.",
            crop="crop_metadata is the stored crop rectangle in orientation-corrected original coordinates. EXIF orientation is recorded where available.",
            device_relative="Upper/lower rows and left-to-right terminal positions are provided only for established associations.",
            limitations="No segmentation masks are provided. Crop boxes cannot be applied directly to encoded originals."))
        summary = dict(golden_reference_sets=len(families), reference_images=len(reference_ids),
            inspected_panels=len(panels), submitted_inspection_attempts=self.counts["inspection_results"],
            inspection_images=self.counts["inspection_captures"], device_observations=self.counts["devices"],
            device_label_observations=self.counts["device_label"], ferrule_observations=self.counts["ferrule"],
            established_connections=self.counts["established_connections"], matched_observations=self.counts["matched"],
            unevaluated_observations=self.counts["unevaluated"], confirmed_defects=self.counts["defects"],
            defects_by_class={code:self.counts[code] for code in DEFECT_CODES},
            machine_generated_annotations=self.counts["machine_annotations"], human_verified_annotations=0,
            missing_or_unavailable_artifacts=len(self.missing))
        self.add_json("reports/dataset_summary.json", summary)
        self.add_stream("README.md", io.BytesIO(README.encode("utf-8")))
        self.add_json("manifest.json", dict(schema_version=VERSION, exported_at=timezone.now(),
            project_id=str(project.id), status="complete_with_unavailable_artifacts" if self.missing else "complete",
            inventory=self.inventory.copy(), inventory_note="Manifest excludes itself.",
            record_counts={name:self.counts[name] for name in INDEXES}, summary=summary,
            reference_versions=list(self.versions.values()), engine_versions=sorted(self.engine_versions),
            annotation_schema_versions=sorted(self.schema_versions), missing_or_excluded=self.missing,
            limitations=LIMITATIONS))


LIMITATIONS = [
    "Annotations are machine-generated and require review before training.",
    "Metadata is sanitized for credentials and server paths; stored hashes describe the original evidence.",
    "Only the latest comparison is indexed in JSONL; stored prior revisions are retained in comparison.json.",
    "Unresolved observations are not negative training examples. No masks or data splits are generated.",
]
README = """# PanelSight project dataset

This archive contains stored project evidence. No inference or comparison is run during export.
The manifest lists relative paths and SHA-256 hashes of exported bytes, excluding itself.
Missing optional artifacts are listed in the manifest. Sanitized metadata can differ from its stored hash.

## Organization

verticals/ groups Golden Reference sets and inspection attempts by vertical and panel.
Each reference or capture contains original and crop images, evidence JSON, and an annotated
visualization where available. Attempts include their exact reference_snapshot.json, comparison.json,
defects.json and artifact_mapping.json. Immutable image bytes are shared by hash.
dataset/schema/ describes the stable object and 13 defect classes and coordinate conventions.
The UTF-8 JSONL files index images, devices, observations, connections, comparison pairs,
defects, inspection results and annotation status. Join using the IDs and relative paths.
reports/ contains CSV history, defect records and a JSON summary. JSONL is authoritative
for multi-object events. Inspection inspector names appear in the history report and inspection.json.

## Evidence and provenance

Image boxes are crop-relative pixel xyxy, with a half-open upper edge. Normalized boxes
are yxyx on a 0–1000 scale. Encoded originals and orientation-corrected crops occupy
different coordinate spaces. Use stored crop and EXIF information for any transformation.
Annotated images are visualizations. Device and ferrule IDs are OCR values, while
observation IDs identify physical observations. Null indicates unavailable evidence.
Connections retain association status. Missing objects have no observed object; extras
have no expected object. Swaps retain participants in one defect event. Supporting images
and verified absence regions remain associated with that event.

References are identified by immutable snapshot hashes and generation job IDs.
Historical attempts retain their own snapshots and comparison revisions. Machine
annotations and verification evidence are preserved. Human verification is not inferred
from reference completion or machine checks.

## Future preprocessing

Validate manifest hashes and JSONL joins first. Review machine annotations and evidence
limitations before converting eligible crops to COCO, YOLO, OCR or relationship datasets.
Exclude unresolved observations from negative labels. Group by project, physical panel,
reference family and related image hashes when splitting data to prevent leakage.
This export creates no training splits, segmentation masks or trained models.
"""


def export_project(project):
    """Return a seekable temporary ZIP, owned and closed by the Django FileResponse."""
    stream = tempfile.TemporaryFile(mode="w+b")
    try:
        with tempfile.TemporaryDirectory(prefix="panelsight-export-") as directory:
            with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
                builder = Archive(project, archive, directory)
                try:
                    builder.build()
                finally:
                    builder.close()
        stream.seek(0)
        return stream
    except Exception as exc:
        stream.close()
        if isinstance(exc, ExportError):
            raise
        log.exception("Project dataset export failed for %s", project.id)
        raise ExportError("The project dataset could not be exported. Stored evidence may be unavailable.") from exc
