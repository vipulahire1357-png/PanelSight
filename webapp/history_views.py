"""Read-only project history and dataset downloads."""
import uuid
from collections import Counter

from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET, require_POST

from .inspection_models import InspectionBatch
from .inspection_views import batch_row
from .models import Project, ReferenceImage, normalized
from .services.project_export import ExportError, export_filename, export_project


def history_context(project=None, export_error=None):
    projects = list(Project.objects.order_by("is_archived", "-created_at", "id"))
    def option_key(project):
        return (normalized(project.name), project.is_archived, project.created_at.date())
    labels = Counter(option_key(p) for p in projects)
    ambiguous_ids = {p.id for p in projects if labels[option_key(p)] > 1}
    info = None
    if project:
        batches = list(InspectionBatch.objects.filter(session__project=project, submitted_at__isnull=False)
            .select_related("session", "reference_vertical").order_by("-submitted_at", "-id"))
        seen, rows = set(), []
        for batch in batches:
            key = (normalized(batch.session.panel_id), normalized(batch.reference_vertical.vertical_id))
            row = batch_row(batch)
            if batch.state != "completed":
                row["quality"] = "unknown"
                row["history_status"] = row["state"] + (" · Defect detected" if batch.verdict == "DEFECT" else "")
            else:
                row["history_status"] = row["status"] if batch.verdict else row["state"]
            if not batch.summary and batch.state == "failed":
                row["summary"] = "Processing failed. Electrical evidence is unavailable."
            elif not batch.summary and batch.state == "incomplete":
                row["summary"] = "Material electrical evidence remains unevaluated."
            rows.append(dict(**row, current=key not in seen))
            seen.add(key)
        info = dict(rows=rows, references=ReferenceImage.objects.filter(vertical__project=project,
            state="completed").count(), panels=len({normalized(b.session.panel_id) for b in batches}),
            attempts=len(batches), images=sum(b.images.count() for b in batches))
    return dict(projects=projects, project=project, info=info, export_error=export_error, ambiguous_ids=ambiguous_ids)


@require_GET
def history(request):
    project = None
    if request.GET.get("project"):
        try:
            project_id = uuid.UUID(request.GET["project"])
        except (ValueError, TypeError):
            raise Http404 from None
        project = get_object_or_404(Project, pk=project_id)
    return render(request, "webapp/inspection_history.html", history_context(project))


@require_POST
def download(request, project_id):
    project = get_object_or_404(Project, pk=project_id)
    try:
        stream = export_project(project)
    except ExportError as exc:
        return render(request, "webapp/inspection_history.html", history_context(project, str(exc)), status=422)
    response = FileResponse(stream, as_attachment=True, filename=export_filename(project), content_type="application/zip")
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response
