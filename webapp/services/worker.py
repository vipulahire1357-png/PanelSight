"""Persistent, leased batch processing with a shared bounded ABBY connection pool."""
import asyncio
import logging
import threading
import uuid
from datetime import timedelta
from asgiref.sync import sync_to_async
from django.db import close_old_connections, transaction
from django.db.models import Q
from django.utils import timezone
from ..models import ProcessingJob, ReferenceImage
from .perception import generate_reference, open_client, ENGINE_VERSION
from .references import engine_settings
from .storage import read_evidence, write_evidence, digest

log = logging.getLogger(__name__)
LEASE = timedelta(minutes=2)

def claim(job_id, token):
    now = timezone.now()
    with transaction.atomic():
        changed = ProcessingJob.objects.filter(pk=job_id).filter(
            Q(state=ProcessingJob.State.QUEUED) |
            Q(state=ProcessingJob.State.PROCESSING, lease_until__lt=now)
        ).update(state=ProcessingJob.State.PROCESSING, claim_token=token, lease_until=now+LEASE)
        if changed:
            ReferenceImage.objects.filter(job_id=job_id, state=ReferenceImage.State.PROCESSING).update(
                state=ReferenceImage.State.QUEUED)
    return bool(changed)

def heartbeat(job_id, token):
    return ProcessingJob.objects.filter(pk=job_id, claim_token=token, state=ProcessingJob.State.PROCESSING).update(
        lease_until=timezone.now()+LEASE)

def queued_ids(job_id):
    return list(ReferenceImage.objects.filter(job_id=job_id, state=ReferenceImage.State.QUEUED).values_list("id", flat=True))

def begin_image(ref_id, job_id, token):
    if not heartbeat(job_id, token):
        return None
    ReferenceImage.objects.filter(pk=ref_id, job_id=job_id).update(state=ReferenceImage.State.PROCESSING)
    return ReferenceImage.objects.get(pk=ref_id)

def save_result(ref_id, job_id, token, values):
    with transaction.atomic():
        if not heartbeat(job_id, token):
            return
        ReferenceImage.objects.filter(pk=ref_id, job_id=job_id).update(**values)

def finish(job_id, token):
    with transaction.atomic():
        job = ProcessingJob.objects.filter(pk=job_id, claim_token=token).first()
        if not job:
            return
        states = list(job.images.values_list("state", flat=True))
        successes = states.count(ReferenceImage.State.COMPLETED)
        job.state = (ProcessingJob.State.COMPLETED if successes == len(states) else
                     ProcessingJob.State.PARTIAL if successes else ProcessingJob.State.FAILED)
        job.finished_at = timezone.now()
        job.claim_token = None
        job.lease_until = None
        job.save()

async def run_job_async(job_id, token):
    cfg = engine_settings()
    semaphore = asyncio.Semaphore(cfg.max_concurrency)
    client = None
    async def db(fn, *args):
        return await sync_to_async(fn, thread_sensitive=True)(*args)
    async def pulse():
        while True:
            await asyncio.sleep(20)
            if not await db(heartbeat, job_id, token):
                return
    async def process(ref_id):
        async with semaphore:
            ref = await db(begin_image, ref_id, job_id, token)
            if not ref:
                return
            try:
                data = await asyncio.to_thread(read_evidence, ref.crop_path, ref.crop_sha256)
                metadata, verification, annotation, incomplete = await generate_reference(data, client, cfg)
                path = f"{ref.id}/annotated-{uuid.uuid4().hex}.jpg"
                await asyncio.to_thread(write_evidence, path, annotation)
                values = dict(metadata=metadata, verification=verification, annotated_path=path,
                    annotated_sha256=digest(annotation), engine_version=ENGINE_VERSION,
                    schema_version=metadata["schema_version"],
                    state=ReferenceImage.State.FAILED if incomplete else ReferenceImage.State.COMPLETED,
                    error="Evidence requires review. Retry with a clearer crop if needed." if incomplete else "",
                    generated_at=timezone.now())
            except Exception as exc:
                from inspection_engine.redaction import redact
                log.warning("Reference %s failed (%s)", ref_id, type(exc).__name__)
                values = dict(state=ReferenceImage.State.FAILED, error=redact(str(exc), cfg.secrets())[:500])
            await db(save_result, ref_id, job_id, token, values)
    task = asyncio.create_task(pulse())
    try:
        ids = await db(queued_ids, job_id)
        try:
            client = await open_client(cfg)
            await asyncio.gather(*(process(i) for i in ids))
        except Exception as exc:
            from inspection_engine.redaction import redact
            for ref_id in ids:
                await db(save_result, ref_id, job_id, token, dict(state=ReferenceImage.State.FAILED,
                    error=redact(str(exc), cfg.secrets())[:500]))
        finally:
            if client:
                await client.aclose()
        await db(finish, job_id, token)
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

def run_job(job_id):
    close_old_connections()
    try:
        token = uuid.uuid4()
        if claim(job_id, token):
            asyncio.run(run_job_async(job_id, token))
    finally:
        close_old_connections()

def dispatch(job_id):
    def work():
        try:
            run_job(job_id)
        except Exception:
            log.exception("Reference worker failed for %s", job_id)
    threading.Thread(target=work, daemon=True, name="reference-worker").start()

def resume_pending():
    ids = ProcessingJob.objects.filter(Q(state=ProcessingJob.State.QUEUED) |
        Q(state=ProcessingJob.State.PROCESSING, lease_until__lt=timezone.now())).values_list("id", flat=True)
    for job_id in ids:
        dispatch(job_id)

