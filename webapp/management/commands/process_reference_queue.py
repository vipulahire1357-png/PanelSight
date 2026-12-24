from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone
from webapp.models import ProcessingJob
from webapp.services.worker import run_job

class Command(BaseCommand):
    help = "Process queued and abandoned reference batches once."
    def handle(self, *args, **options):
        ids = ProcessingJob.objects.filter(Q(state=ProcessingJob.State.QUEUED) |
            Q(state=ProcessingJob.State.PROCESSING, lease_until__lt=timezone.now())).values_list("id", flat=True)
        for job_id in list(ids):
            run_job(job_id)

