"""Synthetic stored evidence for history/export tests and the documented sample."""
import asyncio
import copy
import io
import uuid

from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from webapp.inspection_models import InspectionComparison
from webapp.services import inspection, projects, references, verticals
from webapp.services.comparison import compare_image, apply_absences
from webapp.services.coverage import aggregate_evidence
from webapp.services.storage import digest, read_evidence, write_evidence
from webapp.services import perception
from .fixtures import image_bytes, primary_response
from .test_inspection import client_for, config
from .test_correspondence import terminal_fixture


def create_reference(project, vertical):
    box = dict(x=0, y=0, width=900, height=600)
    ref = references.prepare_image(vertical_id=vertical.id, device_name="Terminal Block",
        upload=SimpleUploadedFile("synthetic.png", image_bytes()), box=box, submission_key=uuid.uuid4())
    job = references.freeze_batch(vertical.id, uuid.uuid4())
    job.state = "completed"
    job.save(update_fields=["state"])

    async def make_metadata():
        async with client_for(primary_response()) as client:
            p, _, _, _ = await perception.generate_reference(
                read_evidence(ref.crop_path, ref.crop_sha256), client, config())
            return terminal_fixture(p)

    ref.refresh_from_db()
    ref.metadata = asyncio.run(make_metadata())
    from PIL import Image, ImageDraw
    canvas = Image.open(io.BytesIO(read_evidence(ref.crop_path, ref.crop_sha256))).convert("RGB")
    draw = ImageDraw.Draw(canvas)
    for device in ref.metadata["devices"]:
        for obj in [device["device"], device["device_id"], *device["upper"], *device["lower"]]:
            if obj.get("box_px"):
                draw.rectangle(obj["box_px"], outline="red", width=2)
    buffer = io.BytesIO()
    canvas.save(buffer, format="JPEG", quality=85)
    ref.annotated_path = f"{ref.id}/annotated-{uuid.uuid4().hex}.jpg"
    ref.annotated_sha256 = digest(buffer.getvalue())
    write_evidence(ref.annotated_path, buffer.getvalue())
    ref.engine_version = perception.ENGINE_VERSION
    ref.schema_version = ref.metadata["schema_version"]
    ref.state = "completed"
    ref.generated_at = timezone.now()
    ref.save()
    return ref


def submit_attempt(project, ref, panel="PNL-02", mode="match", image_count=1):
    session = inspection.start_session(project.id, panel, "Synthetic inspector")
    for _ in range(image_count):
        image = inspection.prepare(session, ref.vertical.vertical_id, ref.id,
            SimpleUploadedFile("synthetic.png", image_bytes()), dict(x=0,y=0,width=900,height=600), uuid.uuid4())
    batch = inspection.submit(session, image.batch_id, uuid.uuid4())
    views = []
    for image in batch.images.all():
        primary = copy.deepcopy(ref.metadata)
        if mode == "defect":
            primary["devices"][0]["device_id"]["text"] = "X2"
            primary["devices"][1]["device_id"]["text"] = "X1"
        elif mode == "extra":
            primary["devices"][0]["upper"][0]["text"] = "F99"
        elif mode == "incomplete":
            primary["devices"][0]["boundary"] = "ambiguous"
            primary["devices"][0]["boundary_evidence"] = "uncertain"
        elif mode == "swap_ferrules":
            a, b = primary["devices"][0]["upper"]
            a["text"], b["text"] = b["text"], a["text"]
        elif mode == "missing":
            primary["devices"][0]["upper"].pop()
        elif mode == "extra":
            from .test_correspondence import box
            obs = copy.deepcopy(primary["devices"][-1]["upper"][0])
            obs.update(obs_id="EXTRA", text="F99")
            box(obs, [808, 120, 816, 155])
            primary["devices"][-1]["upper"].append(obs)
        elif mode == "occluded":
            primary["devices"][0]["upper"][0].update(text=None, status="occluded")
        comparison = compare_image(ref.metadata, primary, str(ref.id), str(image.id))
        if mode == "extra":
            # Explicit stored extra-event fixture isolates export from alignment heuristics.
            from webapp.services.comparison import Registry
            comparison = compare_image(ref.metadata, ref.metadata, str(ref.id), str(image.id))
            extra = primary["devices"][-1]["upper"][-1]
            registry = Registry()
            registry.add("EXTRA_FERRULE", "synthetic-extra", "Extra Ferrule", None, extra["text"],
                str(ref.id), str(image.id), "D3", "Upper Ferrule 07", None, extra["box_px"])
            comparison["findings"].extend(registry.items.values())
            comparison["rows"].append(dict(device="D3", observation="Upper Ferrule 07", expected=None,
                observed=extra["text"], result="Extra Ferrule", reason=None, expected_box=None,
                observed_box=extra["box_px"], code="EXTRA_FERRULE", slot=None))
        if mode == "missing":
            from types import SimpleNamespace
            apply_absences(comparison, SimpleNamespace(require_integrity=lambda: None, decisions=[
                SimpleNamespace(target_id="0", outcome="confirmed_empty")]), str(ref.id), str(image.id))
        image.evidence = dict(primary=primary, spatial=None, adaptive={}, absence=None, comparison=comparison)
        image.state = "completed"
        image.save(update_fields=["evidence", "state"])
        views.append(dict(image_id=str(image.id), reference_id=str(ref.id), state="completed", comparison=comparison))
    report = aggregate_evidence(views, batch.reference_snapshot)
    report["reference_snapshot_sha256"] = inspection.hash_json(batch.reference_snapshot)
    InspectionComparison.objects.create(batch=batch, report=report, sha256=inspection.hash_json(report))
    batch.state = "completed" if report["complete"] else "incomplete"
    batch.verdict = report["verdict"]
    batch.summary = report["summary"]
    batch.finished_at = timezone.now()
    batch.save()
    return batch
