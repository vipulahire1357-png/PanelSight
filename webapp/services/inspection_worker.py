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
from .perception import open_client
from .storage import read_evidence
from .inspection import hash_json
from .comparison import verify_absences, apply_absences
from .coverage import aggregate_evidence
from .evidence_comparison import compare_evidence, checked_optional, safe_optional, checked_reference

log = logging.getLogger(__name__)
LEASE = timedelta(minutes=2)

def verification_targets(report, primary, spatial=None):
    """Select only unresolved observations in the compared electrical scope."""
    unresolved={r["device"] for r in report["rows"] if r["result"]=="Incomplete"}
    mapped={v for k,v in report["correspondence"].items() if k in unresolved}
    targets=set(); tasks={}
    associations={a["obs_id"]:a for a in (spatial or {}).get("associations",[])}
    for d in [*primary.devices,*primary.partial_devices]:
        if d.obs_id not in mapped:
            continue
        for o in d.observations():
            association=associations.get(o.obs_id,{})
            if o.kind=="ferrule" and association.get("status") in ("conflicting","ambiguous"):
                targets.add(o.obs_id)
                tasks[o.obs_id]=("association",)
            if (o.status!="ok" or not o.text or not o.box_valid or
                o.association!="provider_observed" or (o.kind=="device_label" and o.label_visibility!="present")):
                targets.add(o.obs_id)
    for o in primary.unassigned:
        if o.candidate_parent_device_id in mapped or (not o.candidate_parent_device_id and unresolved):
            targets.add(o.obs_id)
    return targets,tasks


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
        report=aggregate_evidence(reports,batch.reference_snapshot)
        complete=report["complete"]; verdict=report["verdict"]; summary=report["summary"]
        state="completed" if complete else "failed" if all(i.state=="failed" for i in images) else "incomplete"
        report["reference_snapshot_sha256"]=hash_json(batch.reference_snapshot)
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
                    ref=checked_reference(snapshots[str(image.reference_id)])
                    await asyncio.to_thread(read_evidence, ref["crop_path"], ref["crop_sha256"])
                    await asyncio.to_thread(read_evidence,image.original_path,image.original_sha256)
                    data=await asyncio.to_thread(read_evidence,image.crop_path,image.crop_sha256)
                    internal=cfg.model_copy(update={"max_file_mb":max(cfg.max_file_mb,(len(data)+1024)/1024**2)})
                    engine=AdvancedInspectionEngine(internal,client=client)
                    deadline=time.monotonic()+cfg.total_deadline_s
                    result=await engine.inspect(data,AdvancedInspectionOptions(name="crop.png",annotate=False,allow_quality_warnings=True))
                    p=PerceptionV2.model_validate(result.perception.model_dump(mode="json"))
                    if (p.status==ProcessingStatus.ERROR or not p.image or p.image.sha256 != image.crop_sha256 or
                        not p.raw_provider_evidence.parsed or p.raw_provider_evidence.truncated or
                        any(i.code.value in {"RESPONSE_TRUNCATED","LIMIT_EXCEEDED"} for i in p.issues)):
                        raise ValueError("Invalid primary evidence.")
                    spatial=None; evidence={}; absence=None
                    # Compare primary observations first. Supporting work is limited to unresolved scope.
                    report,observed=compare_evidence(ref,p,evidence,spatial,str(image.id))
                    if report["pending"] or report["gaps"] or report["unmatched_observed_blocker"]:
                        try:
                            candidate=await asyncio.to_thread(analyze_spatial,p,image=data)
                            spatial,_=checked_optional(p,candidate.model_dump(mode="json"))
                        except Exception as exc:
                            log.warning("Optional spatial analysis failed (%s)",type(exc).__name__)
                        targets,tasks=verification_targets(report,p,spatial)
                        if spatial and targets:
                            try:
                                adaptive=await verify_existing(p,spatial,data,AdaptiveConfig(enabled=True),client=client,
                                    deadline=deadline,secrets=cfg.secrets(),target_obs_ids=targets,required_tasks=tasks)
                                adaptive.require_integrity()
                                spatial,evidence=checked_optional(p,spatial,adaptive.model_dump(mode="json"))
                            except Exception as exc:
                                log.warning("Optional adaptive verification failed (%s)",type(exc).__name__)
                        report,observed=compare_evidence(ref,p,evidence,spatial,str(image.id))
                    if report["pending"]:
                        try:
                            candidate=await verify_absences(report,data,observed.model_dump(mode="json"),
                                ref["id"],ref["crop_sha256"],client,deadline)
                            candidate.require_integrity()
                            apply_absences(report,candidate,ref["id"],str(image.id))
                            absence=candidate
                        except Exception as exc:
                            log.warning("Optional absence verification failed (%s)",type(exc).__name__)
                    report["diagnostics"]["targeted_verification"]=[
                        {"kind":d.kind,"outcome":d.outcome} for d in absence.decisions] if absence else []
                    ev=dict(primary=p.model_dump(mode="json"),spatial=spatial,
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
