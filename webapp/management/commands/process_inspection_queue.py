from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone
from webapp.inspection_models import InspectionBatch
from webapp.services.inspection_worker import run

class Command(BaseCommand):
    help = "Process queued or abandoned inspection batches once."

    def handle(self, *args, **options):
        ids=InspectionBatch.objects.filter(Q(state="queued") |
            Q(state="processing",lease_until__lt=timezone.now())).values_list("id",flat=True)
        for batch_id in list(ids):
            run(batch_id)

