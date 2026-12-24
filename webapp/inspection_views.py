"""Inspection pages and record-bound evidence endpoints."""
import io
import json
from django.utils import timezone
import uuid
from collections import defaultdict
from urllib.parse import urlencode
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST
from .models import Project, ReferenceImage, normalized
from .inspection_models import InspectionSession, InspectionBatch, InspectionImage
from .setup_views import api_errors, value
from .services import inspection as service, inspection_worker as worker
from .services.storage import read_evidence

def uid(raw):
    try:
        return uuid.UUID(str(raw))
    except (ValueError, TypeError, AttributeError):
        raise ValueError("Invalid record identifier.") from None

def query_id(request, key):
    raw=request.GET.get(key)
    if not raw: return None
    try: return uid(raw)
    except ValueError: raise Http404 from None

def batch_url(batch):
    return reverse("inspection-results")+"?"+urlencode(dict(project=batch.session.project_id,
        panel=batch.session.panel_id, vertical=batch.reference_vertical.vertical_id, batch=batch.id))

def state_name(state):
    return {"prepared":"Prepared","queued":"Queued","processing":"Processing","completed":"Completed",
            "incomplete":"Incomplete","failed":"Processing Failed"}.get(state,state)

def batch_row(b):
    return dict(batch=b, quality=quality(b.verdict), status=status_label(b.verdict), state=state_name(b.state), url=batch_url(b), count=b.images.count(),
                summary=b.summary or "Processing is pending.", can_retry=b.images.filter(state="failed").exists())

@require_GET
def inspection_page(request):
    session_id=query_id(request,"session")
    session=get_object_or_404(InspectionSession.objects.select_related("project"),pk=session_id) if session_id else None
    sets=service.eligible_sets(session.project) if session else {}
    selected=request.GET.get("vertical","")
    if selected and selected not in sets: selected=""
    verticals=[dict(key=k,name=v[0].vertical.vertical_id) for k,v in sorted(sets.items())]
    refs=[dict(id=str(r.id),name=r.device_name) for r in sets.get(selected,[])]
    prepared=[]
    if session and selected:
        prepared=list(InspectionImage.objects.filter(batch__session=session,batch__state="prepared",
            batch__reference_vertical__vertical_key=selected,state="prepared").select_related("reference","batch"))
    valid_refs={r.id for r in sets.get(selected,[])}
    prepared_batch=prepared[0].batch_id if prepared and all(
        i.reference_id in valid_refs and i.batch_id==prepared[0].batch_id for i in prepared) else None
    filter_project=query_id(request,"filter")
    batches=InspectionBatch.objects.exclude(state="prepared").select_related("session__project","reference_vertical")
    if filter_project:
        if not batches.filter(session__project_id=filter_project).exists(): raise Http404
        batches=batches.filter(session__project_id=filter_project)
    rows=[batch_row(b) for b in batches.order_by("-submitted_at")]
    return render(request,"webapp/inspection.html",dict(projects=Project.objects.filter(is_archived=False),
        all_projects=Project.objects.filter(inspectionsession__batches__submitted_at__isnull=False).distinct(),
        session=session,verticals=verticals,ambiguous=service.ambiguous_verticals(session.project) if session else [],
        selected=selected,refs=refs,prepared=prepared,prepared_batch=prepared_batch,rows=rows,
        filter_project=str(filter_project or ""),submission_key=uuid.uuid4(),request_key=uuid.uuid4()))

@require_POST
def start(request):
    try:
        s=service.start_session(uid(value(request,"project",40)),value(request,"panel_id",120),
                                value(request,"inspector_name",120))
    except (ValueError,Project.DoesNotExist):
        return render(request,"webapp/inspection_error.html",{"message":"Select an active project and enter a panel ID and inspector name."},status=400)
    return redirect(reverse("inspection")+"?"+urlencode({"session":s.id}))

@require_POST
@api_errors
def prepare(request, session_id):
    s=get_object_or_404(InspectionSession,pk=session_id,project__is_archived=False)
    upload=request.FILES.get("image")
    if not upload: raise ValueError("Choose an image first.")
    box=json.loads(value(request,"crop"))
    replace=value(request,"replace",40)
    try:
        i=service.prepare(s,value(request,"vertical",240),uid(value(request,"reference",40)),upload,box,
            uid(value(request,"submission_key",40)),uid(replace) if replace else None)
    except (InspectionImage.DoesNotExist, ReferenceImage.DoesNotExist):
        raise ValueError("The prepared image is no longer available.") from None
    except Exception as exc:
        from inspection_engine.exceptions import ImageValidationError
        if isinstance(exc, ImageValidationError): raise ValueError("Invalid image.") from None
        raise
    return JsonResponse({"ok":True,"id":str(i.id)})

@require_POST
@api_errors
def remove(request, session_id, image_id):
    s=get_object_or_404(InspectionSession,pk=session_id)
    try: service.remove(s,image_id)
    except InspectionImage.DoesNotExist: raise ValueError("Only prepared images can be removed.") from None
    return JsonResponse({"ok":True})

@require_POST
@api_errors
def submit(request, session_id, batch_id):
    s=get_object_or_404(InspectionSession,pk=session_id,project__is_archived=False)
    try: b=service.submit(s,batch_id,uid(value(request,"request_key",40)))
    except InspectionBatch.DoesNotExist: raise ValueError("This batch has already changed.") from None
    if b.state=="queued": worker.dispatch(b.id)
    return JsonResponse({"ok":True,"batch":str(b.id)})

@require_POST
@api_errors
def retry(request, batch_id):
    get_object_or_404(InspectionBatch,pk=batch_id)
    try: b=worker.retry(batch_id)
    except ValueError: raise
    worker.dispatch(b.id)
    return JsonResponse({"ok":True})

@require_GET
def status(request,batch_id):
    b=get_object_or_404(InspectionBatch,pk=batch_id)
    if b.state=="queued" or b.state=="processing" and b.lease_until and b.lease_until < timezone.now():
        worker.dispatch(b.id)
    return JsonResponse({"state":b.state,"verdict":b.verdict,"summary":b.summary})

def file_response(path,sha,content_type="image/png"):
    try: data=read_evidence(path,sha)
    except (OSError,ValueError): raise Http404 from None
    response=FileResponse(io.BytesIO(data),content_type=content_type)
    response["X-Content-Type-Options"]="nosniff"
    response["Cache-Control"]="private, no-store"
    return response

@require_GET
def image_file(request,image_id):
    i=get_object_or_404(InspectionImage,pk=image_id)
    return file_response(i.crop_path,i.crop_sha256)

@require_GET
def reference_file(request,batch_id,ref_id):
    b=get_object_or_404(InspectionBatch,pk=batch_id)
    r=next((r for r in b.reference_snapshot if r["id"]==str(ref_id)),None)
    if not r: raise Http404
    return file_response(r["crop_path"],r["crop_sha256"])

def quality(verdict):
    return {"MATCH":"match","DEFECT":"defect"}.get(verdict,"unknown")

def status_label(verdict):
    return {"MATCH":"Match","DEFECT":"Defect"}.get(verdict,"Not evaluated")


def aggregate(verdicts):
    if "DEFECT" in verdicts: return "DEFECT"
    if verdicts and all(v=="MATCH" for v in verdicts): return "MATCH"
    return ""

def observation_counts(report):
    """Count electrical slots once across photographs, excluding diagnostic slots."""
    required=set(); matched=set(); defective=set(); resolved=set()
    for image in report.get("images",[]):
        view=image.get("comparison") or {}
        rid=image["reference_id"]
        slots={slot for values in view.get("required_slots",{}).values() for slot in values
               if not (slot.endswith(":unknown") or ":unassigned:" in slot or
                       slot.startswith(("unassigned:","unlocated:")))}
        required.update((rid,slot) for slot in slots)
        for row in view.get("rows",[]):
            slot=row.get("slot")
            if not slot or slot not in slots: continue
            key=(rid,slot)
            if row.get("code"):
                defective.add(key); resolved.add(key)
                if row["code"]=="MISSING_DEVICE":
                    resolved.update((rid,s) for s in view["required_slots"].get(row["device"],[]) if s in slots)
            elif row["result"]=="Match":
                matched.add(key); resolved.add(key)
    return dict(total=len(required),matched=len(matched-defective),
                defects=len(report.get("findings",[])),unresolved=len(required-resolved))

def batch_counts(b):
    from .inspection_models import InspectionComparison
    try: comparison=b.comparison
    except InspectionComparison.DoesNotExist: return None
    if comparison.sha256 != service.hash_json(comparison.report): return None
    return observation_counts(comparison.report)

def details(b):
    try: report=b.comparison.report
    except Exception as exc:
        from .inspection_models import InspectionComparison
        if isinstance(exc,InspectionComparison.DoesNotExist): return []
        raise
    if b.comparison.sha256 != service.hash_json(report): return []
    groups={}
    for im in report["images"]:
        ref_id=im["reference_id"]; image_id=im["image_id"]
        ref=next(r for r in b.reference_snapshot if r["id"]==ref_id)
        coverage=report.get("coverage",{}).get(ref_id,{})
        findings=[f for f in report.get("findings",[]) if f["reference_id"]==ref_id]
        counts={}
        for f in findings: counts[f["name"]]=counts.get(f["name"],0)+1
        verdict="DEFECT" if findings else "MATCH" if coverage.get("complete") else ""
        g=groups.setdefault(ref_id,dict(name=ref["name"],images=[],quality=quality(verdict),
            status=status_label(verdict),summary=", ".join(f"{n} ({c})" for n,c in sorted(counts.items())) or
                ("No defects detected." if verdict=="MATCH" else "Electrical evidence remains unevaluated.")))
        devices={}
        for row in im.get("comparison",{}).get("rows",[]):
            if row["observation"] in ("Upper association","Lower association","Ferrule association"):
                continue
            row=dict(row)
            if row["observation"]=="Device": row["observation"]="Device Type"
            d=devices.setdefault(row["device"],dict(name=row["device"],rows=[],bad=False))
            d["rows"].append(row)
            if row.get("code"): d["bad"]=True
        for d in devices.values():
            label=next((r["expected"] for r in d["rows"] if r["observation"]=="Device Label" and r["expected"]),None)
            if label: d["name"]=label
            combined=report.get("coverage",{}).get(ref_id,{}).get("devices",{}).get(
                next((r["device"] for r in d["rows"]),""))
            d["quality"]="defect" if d["bad"] else combined or (
                "match" if all(r["result"]=="Match" for r in d["rows"]) else "unknown")
            d["status"]={"match":"Match","defect":"Defect","unknown":"Not evaluated"}[d["quality"]]
            device_id=d["rows"][0]["device"]
            codes={r["result"] for other in report["images"] if other["reference_id"]==ref_id
                   for r in other.get("comparison",{}).get("rows",[]) if r["device"]==device_id and r.get("code")}
            d["summary"]=", ".join(sorted(codes)) if d["quality"]=="defect" else (
                "No defects detected." if d["quality"]=="match" else "Electrical observations remain unevaluated.")
        selected=next((d for d in devices.values() if d["quality"]=="defect"),next(iter(devices.values()),None))
        if selected: selected["open"]=True
        g["images"].append(dict(id=image_id,devices=list(devices.values()),
            reference_url=reverse("inspection-reference-file",args=[b.id,ref_id]),
            image_url=reverse("inspection-image-file",args=[image_id])))
    return list(groups.values())

@require_GET
def results_page(request):
    project_id=query_id(request,"project"); batch_id=query_id(request,"batch")
    panel=request.GET.get("panel",""); vertical=request.GET.get("vertical","")
    if len(panel)>120 or len(vertical)>120: raise Http404
    all_batches=list(InspectionBatch.objects.exclude(state="prepared").select_related(
        "session__project","reference_vertical","comparison").order_by("-submitted_at","-id"))
    projects={str(b.session.project_id):b.session.project for b in all_batches}
    if project_id and str(project_id) not in projects: raise Http404
    if batch_id:
        exact=next((b for b in all_batches if b.id==batch_id),None)
        if not exact or project_id and exact.session.project_id!=project_id or panel and normalized(panel)!=normalized(exact.session.panel_id) or vertical and normalized(vertical)!=normalized(exact.reference_vertical.vertical_id):
            raise Http404
        project_id=exact.session.project_id; panel=exact.session.panel_id; vertical=exact.reference_vertical.vertical_id
    panels=sorted({b.session.panel_id for b in all_batches if not project_id or b.session.project_id==project_id})
    if panel and normalized(panel) not in {normalized(p) for p in panels}: raise Http404
    verticals=sorted({b.reference_vertical.vertical_id for b in all_batches if
        (not project_id or b.session.project_id==project_id) and (not panel or normalized(b.session.panel_id)==normalized(panel))})
    if vertical and normalized(vertical) not in {normalized(v) for v in verticals}: raise Http404
    # Current means the newest submitted attempt for each physical panel and vertical.
    current={}
    for b in all_batches:
        key=(b.session.project_id,normalized(b.session.panel_id),normalized(b.reference_vertical.vertical_id))
        current.setdefault(key,b)
    project_status={}
    panel_status={}
    for pid,project in projects.items():
        attempts=[b for b in current.values() if str(b.session.project_id)==pid]
        known=list(project.verticals.values_list("panel_key","vertical_key"))
        panels_known={p for p,v in known} | {normalized(b.session.panel_id) for b in attempts}
        verticals_known={v for p,v in known} | {normalized(b.reference_vertical.vertical_id) for b in attempts}
        lookup={(normalized(b.session.panel_id),normalized(b.reference_vertical.vertical_id)):b.verdict for b in attempts}
        statuses=[]
        for p in panels_known:
            values=[lookup.get((p,v),"") for v in verticals_known]
            panel_status[(pid,p)]=aggregate(values)
            statuses.extend(values)
        project_status[pid]=aggregate(statuses)
    visible=[b for b in all_batches if (not project_id or b.session.project_id==project_id)
        and (not panel or normalized(b.session.panel_id)==normalized(panel))
        and (not vertical or normalized(b.reference_vertical.vertical_id)==normalized(vertical))
        and (not batch_id or b.id==batch_id)]
    groups={}
    for b in visible:
        pid=str(b.session.project_id)
        g=groups.setdefault(pid,dict(project=b.session.project,quality=quality(project_status[pid]),
            verdict=project_status[pid],summary=", ".join(sorted({b.summary for b in current.values() if str(b.session.project_id)==pid and b.verdict=="DEFECT"})),rows=[]))
        g["rows"].append(dict(**batch_row(b),details=details(b),counts=batch_counts(b),
            panel_verdict=panel_status.get((pid,normalized(b.session.panel_id)),""),
            current=current[(b.session.project_id,normalized(b.session.panel_id),normalized(b.reference_vertical.vertical_id))].id==b.id))
    for pid,g in groups.items():
        panels_by_name={}
        for row in g["rows"]:
            name=row["batch"].session.panel_id
            verdict=panel_status.get((pid,normalized(name)),"")
            panel_group=panels_by_name.setdefault(name,dict(name=name,rows=[],quality=quality(verdict),
                status=status_label(verdict)))
            panel_group["rows"].append(row)
        for name,panel_group in panels_by_name.items():
            summaries=[b.summary for b in current.values() if str(b.session.project_id)==pid
                and normalized(b.session.panel_id)==normalized(name) and b.verdict=="DEFECT"]
            panel_group["summary"]=", ".join(sorted(set(summaries))) or (
                "No defects detected." if panel_group["quality"]=="match" else "Electrical evidence remains unevaluated.")
        g["panels"]=list(panels_by_name.values())
        g["status"]=status_label(g["verdict"])
        if not g["summary"]:
            g["summary"]="No defects detected." if g["verdict"]=="MATCH" else "Electrical evidence remains unevaluated."
    return render(request,"webapp/inspection_results.html",dict(projects=projects.values(),panels=panels,
        verticals=verticals,project_id=str(project_id or ""),panel=panel,vertical=vertical,
        filter_data=[dict(project=str(b.session.project_id),panel=b.session.panel_id,vertical=b.reference_vertical.vertical_id) for b in all_batches],
        batch_id=batch_id,groups=groups.values()))
