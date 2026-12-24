"""Preparation and batch state transitions. Inference runs only in the worker."""
import io
import uuid
from django.db import IntegrityError, transaction
from django.utils import timezone
from inspection_engine import load_settings
from inspection_engine.image_processing import load_image
from inspection_engine.exceptions import ImageValidationError
from ..models import Project, Vertical, ReferenceImage, ProcessingJob
from .storage import digest, evidence_path, write_evidence
from .database import retry_locked

def engine_settings():
    return load_settings()

def crop_png(loaded, box):
    try:
        vals = [box[k] for k in ("x", "y", "width", "height")]
    except (KeyError, TypeError):
        raise ValueError("Invalid crop coordinates.") from None
    if any(type(v) is not int for v in vals):
        raise ValueError("Crop coordinates must be integer pixels.")
    x, y, w, h = vals
    iw, ih = loaded.size
    if x < 0 or y < 0 or w < 32 or h < 32 or x+w > iw or y+h > ih:
        raise ValueError("Crop must be at least 32 × 32 pixels and inside the image.")
    buffer = io.BytesIO()
    loaded.rgb.crop((x, y, x+w, y+h)).save(buffer, format="PNG")
    return buffer.getvalue()

@retry_locked
def prepare_image(*, vertical_id, device_name, upload, box, submission_key, replace_id=None):
    if not device_name.strip() or len(device_name) > 120:
        raise ValueError("Device Name is required and must be at most 120 characters.")
    cfg = engine_settings()
    if upload.size > cfg.max_file_bytes:
        raise ValueError("Image exceeds the configured upload limit.")
    upload.seek(0)
    data = upload.read(cfg.max_file_bytes + 1)
    try:
        loaded = load_image(data, settings=cfg, name="upload")
    except (ImageValidationError, ValueError, OSError) as exc:
        raise ValueError(str(exc)) from None
    crop = crop_png(loaded, box)
    ext = {"JPEG":"jpg","PNG":"png","BMP":"bmp","TIFF":"tif","WEBP":"webp"}[loaded.source_format]
    ref_id = uuid.uuid4()
    prefix = f"{ref_id}/"
    original_path, crop_path = prefix + "original." + ext, prefix + "crop.png"
    written = []
    try:
        with transaction.atomic():
            vertical = Vertical.objects.select_for_update().select_related("project").get(pk=vertical_id)
            if vertical.project.is_archived:
                raise ValueError("Archived projects cannot receive references.")
            existing = ReferenceImage.objects.filter(submission_key=submission_key).first()
            if existing:
                if existing.vertical_id != vertical.id:
                    raise ValueError("Submission belongs to another vertical.")
                return existing
            old = None
            if replace_id:
                old = ReferenceImage.objects.select_for_update().get(pk=replace_id, vertical=vertical,
                                                                     state=ReferenceImage.State.PREPARED, job__isnull=True)
            for path, content in [(original_path, data), (crop_path, crop)]:
                write_evidence(path, content)
                written.append(path)
            ref = ReferenceImage.objects.create(id=ref_id, submission_key=submission_key, vertical=vertical,
                device_name=device_name.strip(), original_path=original_path, crop_path=crop_path,
                crop_box={k: box[k] for k in ("x","y","width","height")},
                original_sha256=digest(data), crop_sha256=digest(crop))
            if old:
                paths = [old.original_path, old.crop_path]
                old.delete()
                transaction.on_commit(lambda: remove_files(paths))
            return ref
    except Exception:
        remove_files(written)
        raise

def remove_files(paths):
    for path in paths:
        try:
            evidence_path(path).unlink(missing_ok=True)
        except OSError:
            pass

@retry_locked
def remove_prepared(vertical_id, ref_id):
    with transaction.atomic():
        ref = ReferenceImage.objects.select_for_update().get(pk=ref_id, vertical_id=vertical_id,
            state=ReferenceImage.State.PREPARED, job__isnull=True)
        paths = [ref.original_path, ref.crop_path]
        ref.delete()
        transaction.on_commit(lambda: remove_files(paths))

@retry_locked
def freeze_batch(vertical_id, request_key):
    with transaction.atomic():
        vertical = Vertical.objects.select_for_update().select_related("project").get(pk=vertical_id)
        prior = ProcessingJob.objects.filter(request_key=request_key).first()
        if prior:
            if prior.vertical_id != vertical.id:
                raise ValueError("Batch belongs to another vertical.")
            return prior
        if vertical.project.is_archived:
            raise ValueError("Archived projects cannot generate references.")
        pending = ReferenceImage.objects.filter(vertical=vertical, state=ReferenceImage.State.PREPARED, job__isnull=True)
        if not pending.exists():
            raise ValueError("Prepare at least one image before generating references.")
        job = ProcessingJob.objects.create(vertical=vertical, request_key=request_key)
        count = pending.update(job=job, state=ReferenceImage.State.QUEUED)
        if not count:
            raise ValueError("The prepared batch has already been submitted.")
        return job

@retry_locked
def retry_job(job_id, vertical_id):
    with transaction.atomic():
        job = ProcessingJob.objects.select_for_update().get(pk=job_id, vertical_id=vertical_id)
        if job.state not in (ProcessingJob.State.FAILED, ProcessingJob.State.PARTIAL):
            raise ValueError("Only failed batches can be retried.")
        job.images.filter(state=ReferenceImage.State.FAILED).update(state=ReferenceImage.State.QUEUED, error="")
        job.state = ProcessingJob.State.QUEUED
        job.finished_at = None
        job.claim_token = None
        job.lease_until = None
        job.save()
    return job

