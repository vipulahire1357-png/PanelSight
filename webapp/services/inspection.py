"""Inspection context, immutable evidence binding and preparation."""
import json
import uuid
from django.db import transaction
from django.utils import timezone
from ..inspection_models import InspectionSession, InspectionBatch, InspectionImage
from ..models import Project, ReferenceImage, normalized
from .references import crop_png, engine_settings, remove_files
from .storage import digest, write_evidence, read_evidence
from .database import retry_locked
from inspection_engine.image_processing import load_image

def hash_json(value):
    return digest(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())

def start_session(project_id, panel, inspector):
    panel = " ".join(panel.split())
    inspector = inspector.strip()
    if not panel or not inspector or max(len(panel), len(inspector)) > 120:
        raise ValueError("Enter a panel ID and inspector name (up to 120 characters).")
    project = Project.objects.get(pk=project_id, is_archived=False)
    return InspectionSession.objects.create(project=project, panel_id=panel, inspector_name=inspector)

def reference_groups(project):
    """Collect successfully generated sets by normalized vertical identity."""
    grouped = {}
    for ref in ReferenceImage.objects.filter(vertical__project=project, state="completed",
            job__state="completed").select_related("vertical", "job").order_by("created_at", "id"):
        key = normalized(ref.vertical.vertical_id)
        grouped.setdefault(key, []).append(ref)
    return grouped

def eligible_sets(project):
    result={}
    for key,refs in reference_groups(project).items():
        choice=project.reference_choices.get(key)
        if choice:
            refs=[r for r in refs if str(r.job_id)==choice]
        if (refs and len({r.vertical_id for r in refs})==1 and len({r.job_id for r in refs})==1
                and all(r.metadata and r.annotated_path for r in refs)):
            result[key]=refs
    return result

@retry_locked
def choose_reference(project_id, key, job_id):
    with transaction.atomic():
        project=Project.objects.select_for_update().get(pk=project_id,is_archived=False)
        refs=reference_groups(project).get(normalized(key),[])
        chosen=[r for r in refs if r.job_id==job_id]
        if not chosen or not all(r.metadata and r.annotated_path for r in chosen):
            raise ValueError("Select a completed reference set for this project and vertical.")
        project.reference_choices={**project.reference_choices,normalized(key):str(job_id)}
        project.save(update_fields=["reference_choices"])

def reference_options(project):
    options=[]
    for key,refs in reference_groups(project).items():
        jobs={r.job_id:r for r in refs}
        if len(jobs)>1 or key in project.reference_choices:
            options.append(dict(key=key,name=refs[0].vertical.vertical_id,
                selected=project.reference_choices.get(key,""),
                jobs=[dict(id=str(j),panel=r.vertical.panel_id,created=r.job.created_at) for j,r in jobs.items()]))
    return options

def ambiguous_verticals(project):
    eligible=eligible_sets(project)
    return [refs[0].vertical.vertical_id for key,refs in reference_groups(project).items()
            if key not in eligible and (len({r.vertical_id for r in refs}) > 1 or len({r.job_id for r in refs}) > 1)]

def resolve(project, vertical_key):
    refs = eligible_sets(project).get(normalized(vertical_key))
    if not refs:
        raise ValueError("No unambiguous completed Golden Reference set exists for this vertical.")
    return refs

def snapshot(refs):
    return [{"id":str(r.id), "vertical":str(r.vertical_id), "job":str(r.job_id),
             "name":r.device_name, "crop_path":r.crop_path, "crop_sha256":r.crop_sha256,
             "metadata":r.metadata, "verification":r.verification, "engine_version":r.engine_version,
             "schema_version":r.schema_version, "annotated_path":r.annotated_path,
             "annotated_sha256":r.annotated_sha256} for r in refs]

@retry_locked
def prepare(session, vertical_key, reference_id, upload, box, key, replace=None):
    refs = resolve(session.project, vertical_key)
    ref = next((r for r in refs if str(r.id) == str(reference_id)), None)
    if not ref:
        raise ValueError("Select a reference belonging to this project and vertical.")
    cfg = engine_settings()
    if upload.size > cfg.max_file_bytes:
        raise ValueError("Image exceeds the upload limit.")
    upload.seek(0)
    data = upload.read(cfg.max_file_bytes + 1)
    loaded = load_image(data, settings=cfg, name="upload")
    crop = crop_png(loaded, box)
    image_id = uuid.uuid4()
    ext = {"JPEG":"jpg","PNG":"png","BMP":"bmp","TIFF":"tif","WEBP":"webp"}[loaded.source_format]
    paths = [f"inspections/{image_id}/original.{ext}", f"inspections/{image_id}/crop.png"]
    written = []
    try:
        with transaction.atomic():
            from ..inspection_models import InspectionSession
            InspectionSession.objects.select_for_update().get(pk=session.pk)
            existing = InspectionImage.objects.filter(submission_key=key).first()
            if existing:
                if existing.batch.session_id != session.id or existing.reference_id != ref.id:
                    raise ValueError("Submission belongs to another inspection.")
                return existing
            batch = InspectionBatch.objects.filter(session=session, reference_vertical_id=ref.vertical_id,
                                                   state="prepared").first()
            if not batch:
                batch = InspectionBatch.objects.create(session=session, reference_vertical_id=ref.vertical_id)
            old = None
            if replace:
                old = InspectionImage.objects.get(pk=replace, batch=batch, state="prepared")
            for path, content in zip(paths, [data, crop]):
                write_evidence(path, content)
                written.append(path)
            image = InspectionImage.objects.create(id=image_id, batch=batch, reference=ref, submission_key=key,
                original_path=paths[0], crop_path=paths[1], original_sha256=digest(data),
                crop_sha256=digest(crop), crop_box=box)
            if old:
                old_paths = [old.original_path, old.crop_path]
                old.delete()
                transaction.on_commit(lambda: remove_files(old_paths))
            return image
    except Exception:
        remove_files(written)
        raise

@retry_locked
def remove(session, image_id):
    with transaction.atomic():
        image = InspectionImage.objects.get(pk=image_id, batch__session=session, batch__state="prepared", state="prepared")
        paths = [image.original_path, image.crop_path]
        image.delete()
        transaction.on_commit(lambda: remove_files(paths))

@retry_locked
def submit(session, batch_id, key):
    with transaction.atomic():
        from ..inspection_models import InspectionSession
        InspectionSession.objects.select_for_update().get(pk=session.pk)
        prior = InspectionBatch.objects.filter(request_key=key, session=session).first()
        if prior:
            if prior.id != batch_id:
                raise ValueError("Submission key belongs to another batch.")
            return prior
        batch = InspectionBatch.objects.get(pk=batch_id, session=session, state="prepared")
        refs = resolve(session.project, batch.reference_vertical.vertical_id)
        if refs[0].vertical_id != batch.reference_vertical_id:
            raise ValueError("Reference set changed.")
        ids = {r.id for r in refs}
        images = list(batch.images.all())
        if not images or any(i.reference_id not in ids or i.state != "prepared" for i in images):
            raise ValueError("Prepare valid images before inspecting.")
        from inspection_engine import PerceptionV2
        try:
            for image in images:
                read_evidence(image.original_path,image.original_sha256)
                read_evidence(image.crop_path,image.crop_sha256)
            for ref in refs:
                read_evidence(ref.crop_path,ref.crop_sha256)
                p=PerceptionV2.model_validate(ref.metadata)
                if not p.image or p.image.sha256!=ref.crop_sha256:
                    raise ValueError("Reference identity mismatch.")
        except (OSError, ValueError):
            raise ValueError("Evidence integrity check failed. Prepare the images again or check the reference set.") from None
        batch.reference_snapshot = snapshot(refs)
        batch.request_key = key
        batch.state = "queued"
        batch.submitted_at = timezone.now()
        batch.save()
        batch.images.update(state="queued")
        return batch










