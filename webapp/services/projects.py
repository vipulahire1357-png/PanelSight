from django.db import IntegrityError, transaction
from django.utils import timezone
from ..models import Project, normalized
from .database import retry_locked

def active_projects():
    return Project.objects.filter(is_archived=False)

@retry_locked
def create_project(name, description=""):
    name = " ".join(name.split())
    if not name or len(name) > 120 or len(description) > 2000:
        raise ValueError("Enter a project name up to 120 characters and a description up to 2000 characters.")
    try:
        with transaction.atomic():
            return Project.objects.create(name=name, description=description.strip())
    except IntegrityError:
        raise ValueError("An active project with this name already exists.") from None

@retry_locked
def archive_project(project):
    with transaction.atomic():
        project = Project.objects.select_for_update().get(pk=project.pk)
        if not project.is_archived:
            project.is_archived = True
            project.archived_at = timezone.now()
            project.save(update_fields=["is_archived", "archived_at"])
    return project

