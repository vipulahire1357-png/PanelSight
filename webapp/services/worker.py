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
    from .perception import recover_reference, ReferenceGenerationError
    cfg = engine_settings()
    semaphore = asyncio.Semaphore(cfg.max_concurrency)
    client = None
    client_error = None
    client_lock = asyncio.Lock()

    async def db(fn, *args):
        return await sync_to_async(fn, thread_sensitive=True)(*args)

    async def get_client():
        nonlocal client, client_error
        async with client_lock:
            if client_error:
                raise client_error
            if client is None:
                try:
                    client = await open_client(cfg)
                except Exception as exc:
                    client_error = exc
                    raise
            return client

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
            stage = "read"
            try:
                data = await asyncio.to_thread(read_evidence, ref.crop_path, ref.crop_sha256)
                stage = "process"
                result = None
                if ref.metadata:
                    result = await recover_reference(data, ref.metadata, ref.verification, cfg)
                if result is None:
                    try:
                        active_client = await get_client()
                    except Exception as exc:
                        raise ReferenceGenerationError("ABBY inference failed. Retry reference generation.") from exc
                    result = await generate_reference(data, active_client, cfg)
                metadata, verification, annotation, _ = result
                stage = "save"
                path = f"{ref.id}/annotated-{uuid.uuid4().hex}.jpg"
                await asyncio.to_thread(write_evidence, path, annotation)
                values = dict(metadata=metadata, verification=verification, annotated_path=path,
                    annotated_sha256=digest(annotation), engine_version=ENGINE_VERSION,
                    schema_version=metadata["schema_version"], state=ReferenceImage.State.COMPLETED,
                    error="", generated_at=timezone.now())
                await db(save_result, ref_id, job_id, token, values)
            except Exception as exc:
                log.warning("Reference %s failed at %s (%s)", ref_id, stage, type(exc).__name__)
                message = (str(exc) if isinstance(exc, ReferenceGenerationError) else
                           "Unable to read submitted image." if stage == "read" else
                           "Unable to save Golden Reference." if stage == "save" else
                           "Unable to process reference data.")
                await db(save_result, ref_id, job_id, token,
                         dict(state=ReferenceImage.State.FAILED, error=message))

    task = asyncio.create_task(pulse())
    try:
        ids = await db(queued_ids, job_id)
        await asyncio.gather(*(process(i) for i in ids))
        await db(finish, job_id, token)
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        if client:
            await client.aclose()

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
