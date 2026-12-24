import uuid
from django.db import models

def normalized(value):
    return " ".join(value.split()).casefold()

class Project(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    name_key = models.CharField(max_length=240, editable=False)
    description = models.TextField(blank=True, max_length=2000)
    reference_choices = models.JSONField(default=dict, blank=True)
    is_archived = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    archived_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["name_key"], condition=models.Q(is_archived=False), name="active_project_name_unique")]

    def save(self, *args, **kwargs):
        self.name = " ".join(self.name.split())
        self.name_key = normalized(self.name)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name

class Vertical(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="verticals")
    panel_id = models.CharField(max_length=120)
    vertical_id = models.CharField(max_length=120)
    panel_key = models.CharField(max_length=240, editable=False)
    vertical_key = models.CharField(max_length=240, editable=False)
    admin_name = models.CharField(max_length=120)
    description = models.TextField(blank=True, max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["project", "panel_key", "vertical_key"], name="vertical_identity_unique")]

    def save(self, *args, **kwargs):
        self.panel_id = " ".join(self.panel_id.split())
        self.vertical_id = " ".join(self.vertical_id.split())
        self.panel_key = normalized(self.panel_id)
        self.vertical_key = normalized(self.vertical_id)
        super().save(*args, **kwargs)

class ProcessingJob(models.Model):
    class State(models.TextChoices):
        QUEUED = "queued", "Queued"
        PROCESSING = "processing", "Processing"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"
        PARTIAL = "partial", "Partially failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request_key = models.UUIDField(unique=True)
    vertical = models.ForeignKey(Vertical, on_delete=models.PROTECT, related_name="jobs")
    state = models.CharField(max_length=20, choices=State.choices, default=State.QUEUED, db_index=True)
    claim_token = models.UUIDField(null=True, editable=False)
    lease_until = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True)

class ReferenceImage(models.Model):
    class State(models.TextChoices):
        PREPARED = "prepared", "Prepared"
        QUEUED = "queued", "Queued"
        PROCESSING = "processing", "Processing"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    submission_key = models.UUIDField(unique=True)
    vertical = models.ForeignKey(Vertical, on_delete=models.PROTECT, related_name="references")
    job = models.ForeignKey(ProcessingJob, null=True, blank=True, on_delete=models.PROTECT, related_name="images")
    device_name = models.CharField(max_length=120)
    original_path = models.CharField(max_length=500)
    crop_path = models.CharField(max_length=500)
    annotated_path = models.CharField(max_length=500, blank=True)
    crop_box = models.JSONField()
    original_sha256 = models.CharField(max_length=64)
    crop_sha256 = models.CharField(max_length=64)
    annotated_sha256 = models.CharField(max_length=64, blank=True)
    metadata = models.JSONField(default=dict)
    verification = models.JSONField(default=dict)
    engine_version = models.CharField(max_length=80, blank=True)
    schema_version = models.CharField(max_length=80, blank=True)
    state = models.CharField(max_length=20, choices=State.choices, default=State.PREPARED, db_index=True)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    generated_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ["created_at"]


from .inspection_models import InspectionSession, InspectionBatch, InspectionImage, InspectionComparison
