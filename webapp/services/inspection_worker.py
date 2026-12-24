"""Leased inspection processing. Each image uses the existing hierarchical pipeline."""
import asyncio
import logging
import threading
import time
import uuid
from datetime import timedelta
from asgiref.sync import sync_to_async
from django.db import close_old_connections, transaction
from django.db.models import Q
from django.utils import timezone
from adaptive_verification import AdaptiveConfig, verify_existing
from inspection_engine import AdvancedInspectionEngine, AdvancedInspectionOptions, PerceptionV2, ProcessingStatus
from spatial_engine import analyze_spatial
from ..inspection_models import InspectionBatch, InspectionImage, InspectionComparison
from .references import engine_settings
from .perception import open_client, display_perception
from .storage import read_evidence
from .inspection import hash_json
from .comparison import compare_image, verify_absences, apply_absences, consolidate, reconcile_photographs

log = logging.getLogger(__name__)
LEASE = timedelta(minutes=2)

def claim(batch_id, token):
    return InspectionBatch.objects.filter(pk=batch_id).filter(
        Q(state="queued") | Q(state="processing", lease_until__lt=timezone.now())
    ).update(state="processing", claim_token=token, lease_until=timezone.now()+LEASE)

def heartbeat(batch_id, token):
    return InspectionBatch.objects.filter(pk=batch_id, claim_token=token, state="processing").update(
        lease_until=timezone.now()+LEASE)

def save_image(batch_id, token, image_id, state, evidence):
    with transaction.atomic():
        if heartbeat(batch_id, token):
            InspectionImage.objects.filter(pk=image_id, batch_id=batch_id).update(state=state, evidence=evidence)

def finalize(batch_id, token):
    with transaction.atomic():
        batch=InspectionBatch.objects.filter(pk=batch_id, claim_token=token).first()
        if not batch:
            return
        images=list(batch.images.order_by("created_at", "id"))
        reports=[{"image_id":str(i.id), "reference_id":str(i.reference_id), "state":i.state,
                  "comparison":i.evidence.get("comparison", {})} for i in images]
        reports=reconcile_photographs(reports)
        findings=consolidate(reports)
        covered={str(i.reference_id) for i in images if i.state=="completed" and
                 not i.evidence.get("comparison", {}).get("gaps")}
        required={r["id"] for r in batch.reference_snapshot}
        complete=bool(required) and required <= covered and all(i.state=="completed" for i in images)
        # Repeated photos with conflicting outcomes cannot establish a clean match.
        for image in reports:
            if image["comparison"].get("gaps"):
                complete=False
        verdict="DEFECT" if findings else "MATCH" if complete else ""
        state="completed" if complete else "failed" if all(i.state=="failed" for i in images) else "incomplete"
        counts={}
        for f in findings:
            counts[f["name"]]=counts.get(f["name"],0)+1
        summary=", ".join(f"{name} ({n})" for name,n in sorted(counts.items())) if findings else (
            "No defects detected." if complete else "Provide clearer or additional photographs.")
        report=dict(images=reports, findings=findings, complete=complete, verdict=verdict,
                    summary=summary, reference_snapshot_sha256=hash_json(batch.reference_snapshot))
        InspectionComparison.objects.update_or_create(batch=batch, defaults={"report":report,"sha256":hash_json(report)})
        batch.state=state; batch.verdict=verdict; batch.summary=summary
        batch.finished_at=timezone.now(); batch.claim_token=None; batch.lease_until=None
        batch.save()

async def run_async(batch_id, token):
    cfg=engine_settings()
    sem=asyncio.Semaphore(cfg.max_concurrency)
    async def db(fn,*args):
        return await sync_to_async(fn,thread_sensitive=True)(*args)
    def load():
        batch=InspectionBatch.objects.get(pk=batch_id)
        return batch.reference_snapshot, list(batch.images.order_by("created_at","id"))
    async def pulse():
        while True:
            await asyncio.sleep(20)
            if not await db(heartbeat,batch_id,token):
                return
    pulse_task=asyncio.create_task(pulse())
    client=None
    try:
        refs, images=await db(load)
        snapshots={r["id"]:r for r in refs}
        async def process(image):
            if image.state=="completed":
                return
            async with sem:
                try:
                    ref=snapshots[str(image.reference_id)]
                    await asyncio.to_thread(read_evidence, ref["crop_path"], ref["crop_sha256"])
                    await asyncio.to_thread(read_evidence,image.original_path,image.original_sha256)
                    data=await asyncio.to_thread(read_evidence,image.crop_path,image.crop_sha256)
                    internal=cfg.model_copy(update={"max_file_mb":max(cfg.max_file_mb,(len(data)+1024)/1024**2)})
                    engine=AdvancedInspectionEngine(internal,client=client)
                    deadline=time.monotonic()+cfg.total_deadline_s
                    result=await engine.inspect(data,AdvancedInspectionOptions(name="crop.png",annotate=False))
                    p=PerceptionV2.model_validate(result.perception.model_dump(mode="json"))
                    if p.status==ProcessingStatus.ERROR or not p.image or p.raw_provider_evidence.truncated:
                        raise ValueError("Invalid or incomplete provider response.")
                    spatial=await asyncio.to_thread(analyze_spatial,p,image=data)
                    adaptive=await verify_existing(p,spatial,data,AdaptiveConfig(enabled=True),client=client,
                        deadline=deadline,secrets=cfg.secrets())
                    adaptive.require_integrity()
                    evidence=adaptive.model_dump(mode="json")
                    observed=display_perception(p,evidence)
                    expected=display_perception(ref["metadata"],ref["verification"].get("adaptive",{}))
                    report=compare_image(expected.model_dump(mode="json"),observed.model_dump(mode="json"),
                                         ref["id"],str(image.id),evidence,
                                         ref["verification"].get("spatial"),spatial.model_dump(mode="json"))
                    absence=None
                    if report["pending"]:
                        absence=await verify_absences(report,data,observed.model_dump(mode="json"),
                            ref["id"],ref["crop_sha256"],client,deadline)
                        apply_absences(report,absence,ref["id"],str(image.id))
                    blocking={"INVALID_BOX","MISSING_BOX","MALFORMED_OBSERVATION","MISSING_FIELD",
                              "INVALID_FIELD","RESPONSE_TRUNCATED","LIMIT_EXCEEDED",
                              "AMBIGUOUS_DEVICE_BOUNDARY","IMPLAUSIBLE_ASSOCIATION","ROW_CONFLICT",
                              "DUPLICATE_DETECTION","RESPONSE_PARSE_WARNING"}
                    if any(i.code.value in blocking for i in p.issues):
                        report["gaps"].append("Provide a clearer photograph.")
                    ev=dict(primary=p.model_dump(mode="json"),spatial=spatial.model_dump(mode="json"),
                            adaptive=evidence,absence=absence.model_dump(mode="json") if absence else None,
                            comparison=report)
                    await db(save_image,batch_id,token,image.id,"completed",ev)
                except Exception as exc:
                    log.warning("Inspection image %s failed (%s)",image.id,type(exc).__name__)
                    await db(save_image,batch_id,token,image.id,"failed",{"error":"Processing failed. Retry this batch."})
        try:
            client=await open_client(cfg)
            await asyncio.gather(*(process(i) for i in images))
        except Exception as exc:
            log.warning("Inspection batch %s failed (%s)",batch_id,type(exc).__name__)
            for i in images:
                if i.state!="completed":
                    await db(save_image,batch_id,token,i.id,"failed",{"error":"Processing failed. Retry this batch."})
        finally:
            if client:
                await client.aclose()
        await db(finalize,batch_id,token)
    finally:
        pulse_task.cancel()
        try:
            await pulse_task
        except asyncio.CancelledError:
            pass

def run(batch_id):
    close_old_connections()
    try:
        token=uuid.uuid4()
        if claim(batch_id,token):
            asyncio.run(run_async(batch_id,token))
    finally:
        close_old_connections()

def dispatch(batch_id):
    def work():
        try:
            run(batch_id)
        except Exception as exc:
            log.warning("Inspection worker %s stopped (%s)",batch_id,type(exc).__name__)
    threading.Thread(target=work,daemon=True,name="inspection-worker").start()

def resume_pending():
    ids=InspectionBatch.objects.filter(Q(state="queued") | Q(state="processing",
        lease_until__lt=timezone.now())).values_list("id",flat=True)
    for batch_id in ids:
        dispatch(batch_id)

def retry(batch_id):
    with transaction.atomic():
        batch=InspectionBatch.objects.select_for_update().get(pk=batch_id)
        if batch.state not in ("failed","incomplete") or not batch.images.filter(state="failed").exists():
            raise ValueError("Only failed image processing can be retried.")
        batch.images.filter(state="failed").update(state="queued",evidence={})
        batch.state="queued"; batch.verdict=""; batch.summary=""
        batch.finished_at=None; batch.claim_token=None; batch.lease_until=None
        batch.save()
        InspectionComparison.objects.filter(batch=batch).delete()
    return batch






