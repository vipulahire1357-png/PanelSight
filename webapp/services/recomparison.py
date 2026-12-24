"""Explicit offline re-comparison of one immutable inspection batch."""
from types import SimpleNamespace
import logging

log=logging.getLogger(__name__)
from django.db import transaction
from django.utils import timezone
from inspection_engine import PerceptionV2, ProcessingStatus
from spatial_engine.engine import load_spatial_evidence, source_ref
from adaptive_verification.schemas import VerificationEvidence
from adaptive_verification.reconcile import validate_plan_source
from adaptive_verification.absence import AbsenceVerificationEvidence
from ..inspection_models import InspectionBatch, InspectionComparison
from .inspection import hash_json
from .storage import read_evidence
from .evidence_comparison import compare_evidence, safe_optional, checked_reference
from .comparison import apply_absences
from .coverage import aggregate_evidence

VERSION="primary-electrical-v3"

def validate_perception(primary, spatial=None, adaptive=None):
    p=PerceptionV2.model_validate(primary)
    if (p.status==ProcessingStatus.ERROR or not p.image or not p.raw_provider_evidence.parsed or
        p.raw_provider_evidence.truncated or
        any(i.code.value in {"RESPONSE_TRUNCATED","LIMIT_EXCEEDED"} for i in p.issues)):
        raise ValueError("Invalid stored perception.")
    s,a=safe_optional(p,spatial,adaptive)
    return p,s,a

def recompute(batch_id, apply=False):
    with transaction.atomic():
        batch=InspectionBatch.objects.select_for_update().get(pk=batch_id)
        if batch.state in ("prepared","queued","processing"):
            raise ValueError("Only finished batches can be re-compared.")
        old=InspectionComparison.objects.get(batch=batch)
        if hash_json(old.report)!=old.sha256:
            raise ValueError("Stored comparison integrity mismatch.")
        snapshot_hash=hash_json(batch.reference_snapshot)
        if old.report.get("reference_snapshot_sha256")!=snapshot_hash:
            raise ValueError("Reference snapshot integrity mismatch.")
        refs={r["id"]:r for r in batch.reference_snapshot}
        for ref in refs.values():
            read_evidence(ref["crop_path"],ref["crop_sha256"])
            p=PerceptionV2.model_validate(ref["metadata"])
            from .perception import reference_complete
            if not reference_complete(p): raise ValueError("Invalid stored reference.")
            if p.image.sha256!=ref["crop_sha256"]: raise ValueError("Reference image identity mismatch.")
        refs={rid:checked_reference(ref) for rid,ref in refs.items()}
        reports=[]
        for image in batch.images.order_by("created_at","id"):
            rid=str(image.reference_id)
            if rid not in refs: raise ValueError("Image is not bound to this snapshot.")
            read_evidence(image.original_path,image.original_sha256)
            read_evidence(image.crop_path,image.crop_sha256)
            report={}
            if image.state=="completed":
                e=image.evidence
                p,s,a=validate_perception(e["primary"],e.get("spatial"),e.get("adaptive"))
                if p.image.sha256!=image.crop_sha256: raise ValueError("Inspection image identity mismatch.")
                report,observed=compare_evidence(refs[rid],p,a,s,str(image.id))
                if report["pending"] and e.get("absence"):
                    try:
                        absence=AbsenceVerificationEvidence.model_validate(e["absence"])
                        absence.require_integrity()
                        plan=absence.plan
                        if (plan.inspection_id!=p.inspection_id or plan.inspection_image_sha256!=image.crop_sha256 or
                            plan.reference_id!=rid or plan.reference_version!=refs[rid]["crop_sha256"] or
                            plan.signature_sha256!=hash_json([rid,refs[rid]["crop_sha256"]]) or
                            plan.inspection_perception_sha256!=hash_json(observed.model_dump(mode="json"))):
                            raise ValueError("Absence evidence binding mismatch.")
                        targets={t.target_id:t for t in plan.targets}
                        decisions=[]
                        for i,pending in enumerate(report["pending"]):
                            target=next((t for t in targets.values() if t.kind==pending["kind"] and
                                t.finding_id==hash_json(pending["key"]) and list(t.region_px)==pending["region"]),None)
                            if target:
                                d=next((d for d in absence.decisions if d.target_id==target.target_id),None)
                                if d: decisions.append(SimpleNamespace(target_id=str(i),outcome=d.outcome))
                        apply_absences(report,SimpleNamespace(require_integrity=lambda:None,decisions=decisions),rid,str(image.id))
                        report["diagnostics"]["targeted_verification"]=[dict(outcome=d.outcome) for d in decisions]
                    except (ValueError,TypeError,KeyError) as exc:
                        log.warning("Stored absence evidence rejected (%s)",type(exc).__name__)
            reports.append(dict(image_id=str(image.id),reference_id=rid,state=image.state,comparison=report))
        result=aggregate_evidence(reports,batch.reference_snapshot)
        result["reference_snapshot_sha256"]=snapshot_hash
        result["comparison_version"]=VERSION
        result["recomputed_at"]=timezone.now().isoformat()
        if apply:
            result["previous_result"]=dict(sha256=old.sha256,created_at=old.created_at.isoformat(),report=old.report)
            old.report=result; old.sha256=hash_json(result); old.save(update_fields=["report","sha256"])
            batch.verdict=result["verdict"]; batch.summary=result["summary"]
            batch.state="completed" if result["complete"] else "failed" if all(i["state"]=="failed" for i in reports) else "incomplete"
            batch.finished_at=timezone.now()
            batch.save(update_fields=["verdict","summary","state","finished_at"])
        return result
