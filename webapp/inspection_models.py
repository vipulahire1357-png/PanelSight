import uuid
from django.db import models
from .models import Project, Vertical, ReferenceImage, normalized

class InspectionSession(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.PROTECT)
    panel_id = models.CharField(max_length=120)
    inspector_name = models.CharField(max_length=120)
    created_at = models.DateTimeField(auto_now_add=True)

class InspectionBatch(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    session = models.ForeignKey(InspectionSession, on_delete=models.PROTECT, related_name="batches")
    reference_vertical = models.ForeignKey(Vertical, on_delete=models.PROTECT)
    request_key = models.UUIDField(unique=True, null=True)
    reference_snapshot = models.JSONField(default=list)
    state = models.CharField(max_length=20, default="prepared", db_index=True)
    verdict = models.CharField(max_length=10, blank=True)
    summary = models.TextField(blank=True)
    claim_token = models.UUIDField(null=True)
    lease_until = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    submitted_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["session", "reference_vertical"],
            condition=models.Q(state="prepared"), name="one_prepared_inspection_vertical")]

class InspectionImage(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    batch = models.ForeignKey(InspectionBatch, on_delete=models.PROTECT, related_name="images")
    reference = models.ForeignKey(ReferenceImage, on_delete=models.PROTECT)
    submission_key = models.UUIDField(unique=True)
    original_path = models.CharField(max_length=500)
    crop_path = models.CharField(max_length=500)
    original_sha256 = models.CharField(max_length=64)
    crop_sha256 = models.CharField(max_length=64)
    crop_box = models.JSONField()
    state = models.CharField(max_length=20, default="prepared")
    evidence = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

class InspectionComparison(models.Model):
    batch = models.OneToOneField(InspectionBatch, on_delete=models.PROTECT, related_name="comparison")
    report = models.JSONField(default=dict)
    sha256 = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)


