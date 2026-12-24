import json
import uuid
from functools import wraps
from django.utils import timezone
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST
from .models import Project, Vertical, ReferenceImage, ProcessingJob
from .services import projects, verticals, references, worker
from .services.storage import evidence_path
from .services.perception import display_perception

def api_errors(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (ValueError, KeyError, TypeError) as exc:
            return JsonResponse({"ok": False, "error": str(exc) or "Invalid input."}, status=400)
        except (Project.DoesNotExist, Vertical.DoesNotExist, ReferenceImage.DoesNotExist, ProcessingJob.DoesNotExist):
            return JsonResponse({"ok": False, "error": "The selected record is unavailable or has changed."}, status=404)
    return wrapped

def value(request, key, limit=2000):
    val = request.POST.get(key, "")
    if len(val) > limit:
        raise ValueError("A field exceeds its maximum length.")
    return val.strip()

@require_GET
def setup(request):
    worker.resume_pending()
    active = projects.active_projects()
    selected = None
    selected_project = None
    try:
        if request.GET.get("project"):
            selected_project = active.filter(pk=uuid.UUID(request.GET["project"])).first()
    except ValueError:
        pass
    try:
        if request.GET.get("vertical"):
            selected = Vertical.objects.select_related("project").filter(pk=uuid.UUID(request.GET["vertical"]),
                project__is_archived=False).first()
    except ValueError:
        pass
    pending = selected.references.filter(state=ReferenceImage.State.PREPARED) if selected else []
    filter_id = request.GET.get("filter", "")
    history = Vertical.objects.filter(jobs__isnull=False).select_related("project").distinct()
    try:
        if filter_id:
            history = history.filter(project_id=uuid.UUID(filter_id))
    except ValueError:
        history = history.none()
    history = history.prefetch_related("references", "jobs")
    rows = []
    for v in history:
        jobs = list(v.jobs.all())
        latest = max(jobs, key=lambda j: j.created_at)
        rows.append({"vertical": v, "job": latest, "count": sum(r.job_id is not None for r in v.references.all())})
    from .services.inspection import reference_options
    choices=[dict(project=p,options=reference_options(p)) for p in active]
    return render(request, "webapp/inspection_setup.html", {"projects": active, "all_projects": Project.objects.all(),
        "selected_project": selected.project if selected else selected_project,
        "active_verticals": Vertical.objects.filter(project__is_archived=False).select_related("project"),
        "selected": selected, "pending": pending, "rows": rows, "filter": filter_id,
        "reference_choices": [c for c in choices if c["options"]],
        "generation_key": uuid.uuid4(), "submission_key": uuid.uuid4()})

@require_POST
@api_errors
def project_create(request):
    project = projects.create_project(value(request, "name", 120), value(request, "description"))
    return JsonResponse({"ok": True, "id": str(project.id)})

@require_POST
@api_errors
def project_archive(request, pk):
    project = get_object_or_404(Project, pk=pk)
    projects.archive_project(project)
    return JsonResponse({"ok": True})

@require_POST
@api_errors
def vertical_create(request):
    v = verticals.create_vertical(uuid.UUID(value(request, "project", 40)), value(request, "panel_id", 120),
        value(request, "vertical_id", 120), value(request, "admin_name", 120), value(request, "description"))
    return JsonResponse({"ok": True, "id": str(v.id)})

@require_POST
@api_errors
def image_prepare(request, pk):
    upload = request.FILES.get("image")
    if not upload:
        raise ValueError("Choose an image first.")
    try:
        box = json.loads(value(request, "crop"))
    except json.JSONDecodeError:
        raise ValueError("Invalid crop coordinates.") from None
    replace = value(request, "replace", 40)
    ref = references.prepare_image(vertical_id=pk, device_name=value(request, "device_name", 120),
        upload=upload, box=box, submission_key=uuid.UUID(value(request, "submission_key", 40)),
        replace_id=uuid.UUID(replace) if replace else None)
    return JsonResponse({"ok": True, "id": str(ref.id)})

@require_POST
@api_errors
def image_remove(request, pk, ref_id):
    references.remove_prepared(pk, ref_id)
    return JsonResponse({"ok": True})

@require_POST
@api_errors
def generate(request, pk):
    job = references.freeze_batch(pk, uuid.UUID(value(request, "request_key", 40)))
    if job.state == ProcessingJob.State.QUEUED:
        worker.dispatch(job.id)
    return JsonResponse({"ok": True, "job": str(job.id)})

@require_POST
@api_errors
def retry(request, pk, job_id):
    job = references.retry_job(job_id, pk)
    worker.dispatch(job.id)
    return JsonResponse({"ok": True})

@require_GET
def job_status(request, pk):
    job = get_object_or_404(ProcessingJob, pk=pk)
    if job.state == ProcessingJob.State.QUEUED or (
        job.state == ProcessingJob.State.PROCESSING and job.lease_until and job.lease_until < timezone.now()
    ):
        worker.dispatch(job.id)
    return JsonResponse({"state": job.state, "images": list(job.images.values("id", "state"))})

@require_GET
def vertical_detail(request, pk):
    v = get_object_or_404(Vertical.objects.select_related("project"), pk=pk)
    refs = list(v.references.exclude(state=ReferenceImage.State.PREPARED).order_by("created_at"))
    for ref in refs:
        messages = {"ABBY inference failed. Retry reference generation.", "Unable to read submitted image.",
                    "No electrical device detected.", "Unable to process reference data.",
                    "Unable to save Golden Reference."}
        ref.failure_message = ref.error if ref.error in messages else "Reference generation failed. Retry reference generation."
        if ref.metadata and (ref.verification.get("adaptive") or ref.verification.get("spatial")):
            try:
                ref.metadata = display_perception(ref.metadata, ref.verification.get("adaptive") or {},
                                                  ref.verification.get("spatial") or None).model_dump(mode="json")
            except (ValueError, KeyError, TypeError):
                # A failed legacy record may contain incomplete evidence.
                pass
        ref.detected_count = len(ref.metadata.get("devices", [])) + len(ref.metadata.get("partial_devices", []))
    return render(request, "webapp/setup/vertical_detail.html", {"vertical": v, "references": refs,
        "jobs": v.jobs.filter(state__in=[ProcessingJob.State.PARTIAL, ProcessingJob.State.FAILED])})

@require_GET
def image_file(request, pk, kind):
    ref = get_object_or_404(ReferenceImage, pk=pk)
    field = {"original": ref.original_path, "crop": ref.crop_path, "annotated": ref.annotated_path}.get(kind)
    if not field:
        raise Http404
    try:
        stream = evidence_path(field).open("rb")
    except (OSError, ValueError):
        raise Http404 from None
    content_type = {".png":"image/png", ".jpg":"image/jpeg", ".tif":"image/tiff", ".bmp":"image/bmp",
                    ".webp":"image/webp"}.get(evidence_path(field).suffix.lower(), "application/octet-stream")
    response = FileResponse(stream, content_type=content_type)
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


@require_POST
@api_errors
def reference_choice(request, pk):
    from .services.inspection import choose_reference
    choose_reference(pk,value(request,"vertical",240),uuid.UUID(value(request,"job",40)))
    return JsonResponse({"ok":True})
