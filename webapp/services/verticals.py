from django.db import IntegrityError, transaction
from ..models import Project, Vertical
from .database import retry_locked

@retry_locked
def create_vertical(project_id, panel_id, vertical_id, admin_name, description=""):
    values = [panel_id, vertical_id, admin_name]
    if any(not v.strip() or len(v) > 120 for v in values) or len(description) > 2000:
        raise ValueError("Panel ID, Vertical ID and Admin Name are required, with a maximum of 120 characters each.")
    try:
        with transaction.atomic():
            project = Project.objects.select_for_update().get(pk=project_id, is_archived=False)
            return Vertical.objects.create(project=project, panel_id=panel_id, vertical_id=vertical_id,
                                           admin_name=admin_name.strip(), description=description.strip())
    except Project.DoesNotExist:
        raise ValueError("Select an active project.") from None
    except IntegrityError:
        raise ValueError("This panel and vertical already exist in the selected project.") from None

