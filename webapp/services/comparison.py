"""Conservative comparison of bound evidence. Geometry proposes correspondence only."""
import math
from functools import lru_cache
from spatial_engine.config import SpatialConfig
from spatial_engine.geometry import DeviceFrame, compute_features, row_costs
from inspection_engine.v2_schemas import PerceptionV2
from adaptive_verification.absence import (AbsenceConfig, AbsenceTarget, AbsencePlan, _roi,
                                            execute_absence_plan)
from .correspondence import correspondence, usable
from .sequence import align_terminal_row
from .text import compare, normalize
from .inspection import hash_json

CODES = {
 "WRONG_DEVICE_TYPE":"Wrong Device Type", "WRONG_DEVICE_LABEL":"Wrong Device Label",
 "SWAPPED_DEVICE_LABELS":"Swapped Device Labels", "MISSING_DEVICE_LABEL":"Missing Device Label",
 "MISSING_DEVICE":"Missing Device", "EXTRA_DEVICE":"Extra Device",
 "WRONG_FERRULE_ID":"Wrong Ferrule ID", "SWAPPED_FERRULES":"Swapped Ferrules",
 "INCORRECT_FERRULE_POSITION":"Incorrect Ferrule Position", "EXTRA_FERRULE":"Extra Ferrule",
 "MISSING_FERRULE":"Missing Ferrule", "UNREADABLE_OCR":"Unreadable OCR",
 "OCCLUDED_FERRULE":"Occluded Ferrule"
}

def inside(b, w, h):
    return bool(b and 0 <= b[0] < b[2] <= w and 0 <= b[1] < b[3] <= h)

def overlap(a,b):
    if not a or not b: return 0
    x=max(0,min(a[2],b[2])-max(a[0],b[0]))
    y=max(0,min(a[3],b[3])-max(a[1],b[1]))
    return x*y / max(1,min((a[2]-a[0])*(a[3]-a[1]),(b[2]-b[0])*(b[3]-b[1])))

def project_box(box, src, dst):
    if not box or not src or not dst: return None
    sx=(dst[2]-dst[0])/(src[2]-src[0]); sy=(dst[3]-dst[1])/(src[3]-src[1])
    return [round(dst[0]+(box[0]-src[0])*sx),round(dst[1]+(box[1]-src[1])*sy),
            round(dst[0]+(box[2]-src[0])*sx),round(dst[1]+(box[3]-src[1])*sy)]

def inverse_box(box,sim):
    c=math.cos(sim.theta); s=math.sin(sim.theta)
    points=[]
    for x,y in ((box[0],box[1]),(box[2],box[1]),(box[2],box[3]),(box[0],box[3])):
        x-=sim.tx; y-=sim.ty
        points.append(((c*x+s*y)/sim.scale,(-s*x+c*y)/sim.scale))
    return [round(min(p[0] for p in points)),round(min(p[1] for p in points)),
            round(max(p[0] for p in points)),round(max(p[1] for p in points))]

class Registry:
    def __init__(self): self.items={}
    def add(self,code,identity,description,expected,observed,ref_id,image_id,device,obs=None,
            expected_box=None,observed_box=None,anchor=None):
        assert code in CODES
        key=hash_json([code,ref_id,identity])
        entry=self.items.setdefault(key,dict(id=key,code=code,name=CODES[code],description=description,
            expected=expected,observed=observed,reference_id=ref_id,device=device,observation=obs,
            expected_box=expected_box,anchor=anchor,support=[]))
        if not any(s["image_id"]==image_id and s["box"]==observed_box for s in entry["support"]):
            entry["support"].append(dict(image_id=image_id,box=observed_box))
        return entry

@lru_cache(maxsize=1)
def geometry_config():
    return SpatialConfig()


def supported_ferrule(obs,device,side,spatial,adaptive,body=None,device_type=None):
    if not obs.box_valid: return False
    for decision in (adaptive or {}).get("decisions",[]):
        f=decision.get("finding") or {}
        if (decision["obs_id"]==obs.obs_id and f.get("connection_visible") and
            f.get("parent_device_obs_id")==device and f.get("row")==side and
            any(t["task"]=="association" and t["outcome"] in ("resolved","confirmed")
                and not t["review_required"] for t in decision.get("tasks",[]))):
            return True
    if obs.association!="provider_observed" or obs.parent_device_id!=device or obs.row!=side: return False
    def primary_geometry():
        if body and obs.box_px:
            profile=geometry_config().profile_for(device_type)
            features=compute_features(DeviceFrame.from_box(body),obs.box_px,profile)
            _, reasons=row_costs(features,side,profile)
            if "ROW_SIDE_GATE" in reasons or "HORIZONTAL_GATE" in reasons: return False
        return True
    if spatial is None: return primary_geometry()
    a=next((a for a in spatial.get("associations",[]) if a["obs_id"]==obs.obs_id),None)
    if not a: return primary_geometry()
    if a["status"] in ("provider_supported","geometry_supported"):
        return a["selected_parent_device_id"]==device and a["selected_row"]==side
    # Low whole-device visibility does not contradict a supported primary association.
    if a["status"] == "insufficient_evidence":
        conflicts={"PROVIDER_PARENT_CONFLICT","PROVIDER_ROW_CONFLICT","ROW_STATE_CONFLICT",
                   "DEVICE_MARGIN_TOO_SMALL","ROW_MARGIN_TOO_SMALL","BOUNDARY_ZONE",
                   "PHASE1_DUPLICATE_DETECTION"}
        if set(a.get("reasons",[])) & conflicts: return False
        passed=sorted((c for c in a.get("candidates",[]) if c.get("passed_gates")),key=lambda c:c["cost"])
        return (primary_geometry() if not passed else
                passed[0]["device_obs_id"]==device and passed[0]["row"]==side)
    return False

def compare_image(reference, observed, ref_id, image_id, verification=None, reference_spatial=None, observed_spatial=None, reference_verification=None):
    r=PerceptionV2.model_validate(reference); o=PerceptionV2.model_validate(observed)
    rd=[d for d in [*r.devices,*r.partial_devices] if d.device.box_valid]
    od=[d for d in [*o.devices,*o.partial_devices] if d.device.box_valid]
    diagnostics={}
    pairs,sim,reliable=correspondence(rd,od,diagnostics)
    byid={d.obs_id:d for d in od}
    reg=Registry(); rows=[]; pending=[]; gaps=[]
    w,h=o.image.original_width,o.image.original_height
    required={}; lookup={}
    for d in rd:
        slots=[("Device Type",d.obs_id,d.device.box_px),("Device Label",d.device_id.obs_id,d.device_id.box_px)]
        slots += [(side.title()+" Ferrule",v.obs_id,v.box_px) for side in ("upper","lower") for v in getattr(d,side)]
        slots += [(side.title()+" terminals",side,None) for side in ("upper","lower")
                  if getattr(d.rows,side)=="empty" and not getattr(d,side)]
        required[d.obs_id]=[]
        for kind,oid,box in slots:
            key=d.obs_id+":"+kind+":"+oid
            required[d.obs_id].append(key)
            lookup[(d.obs_id,kind,tuple(box or ()))]=key
    # Preserve unassigned electrical objects without blocking unrelated rows.
    for v in r.unassigned:
        required["unassigned:"+v.obs_id]=["unassigned:"+v.obs_id]
    for d in [*r.devices,*r.partial_devices]:
        if not d.device.box_valid:
            required["unlocated:"+d.obs_id]=["unlocated:"+d.obs_id]
        if d.obs_id in required:
            required[d.obs_id].extend(d.obs_id+":unassigned:"+v.obs_id for v in d.unassigned)
    def row(device,label,expected,actual,result,eb=None,ob=None,code=None):
        kind=("Device Type" if label=="Device" else "Upper Ferrule" if label.startswith("Upper Ferrule")
              else "Lower Ferrule" if label.startswith("Lower Ferrule") else label)
        slot=lookup.get((device,kind,tuple(eb or ())))
        reason=None
        if result=="Incomplete":
            reason=("Device correspondence could not be established." if label=="Device" else
                    "Device label could not be evaluated." if label=="Device Label" else
                    "Ferrule identification or association could not be evaluated." if "Ferrule" in label else
                    "Expected electrical evidence could not be evaluated.")
        rows.append(dict(device=device,observation=label,expected=expected,observed=actual,
                         result=result,reason=reason,expected_box=eb,observed_box=ob,code=code,slot=slot))
    for v in r.unassigned:
        row("Unassigned","Electrical observation",v.text,None,"Incomplete",v.box_px)
    for d in rd:
        for v in d.unassigned:
            row(d.obs_id,"Unassigned electrical observation",v.text,None,"Incomplete",v.box_px)
        for side in ("upper","lower"):
            if getattr(d.rows,side) not in ("present","empty") or (getattr(d.rows,side)=="present" and not getattr(d,side)):
                required[d.obs_id].append(d.obs_id+":"+side+":unknown")
    def uncertain_reference_at(device, region):
        candidates=[*device.unassigned,*r.unassigned]
        return any(v.kind=="ferrule" and (
            v.candidate_parent_device_id==device.obs_id or
            (not v.candidate_parent_device_id and (not v.box_px or overlap(v.box_px,region)>0)))
            for v in candidates)
    def finding(code,key,device,expected,actual,eb,ob,label,anchor=None):
        reg.add(code,key,CODES[code],expected,actual,ref_id,image_id,device,label,eb,ob,anchor)
    def absence(kind,key,device,expected,eb,projected,label):
        # An unassociated electrical observation may occupy this region.
        # Resolve it before asking for absence evidence.
        relevant = "ferrule" if kind=="ferrule_position" else "device_label" if kind=="device_label" else None
        unresolved = [*o.unassigned, *(v for d in [*o.devices,*o.partial_devices] for v in d.unassigned)]
        if relevant and any(v.kind==relevant and (not v.box_px or overlap(v.box_px,projected)>0)
                            for v in unresolved):
            gaps.append("Additional coverage or verification is required.")
            return
        if inside(projected,w,h):
            pending.append(dict(kind=kind,key=key,device=device,expected=expected,expected_box=eb,
                                region=projected,label=label))
        else:
            gaps.append("Additional coverage or verification is required.")
    # Establish terminal slots before comparing text, including across device sides.
    slots={}; terminal_coverage={}
    unmatched_observed_blocker=bool(o.unassigned or any(d.unassigned for d in od) or
        any(not d.device.box_valid for d in [*o.devices,*o.partial_devices]))
    for d in rd:
        if d.obs_id not in pairs: continue
        x=byid[pairs[d.obs_id]]
        for side in ("upper","lower"):
            er=[v for v in getattr(d,side) if supported_ferrule(v,d.obs_id,side,reference_spatial,reference_verification,d.device.box_px,d.device_type)]
            ob=[v for v in getattr(x,side) if supported_ferrule(v,x.obs_id,side,observed_spatial,verification,x.device.box_px,x.device_type)]
            if len(ob)!=len(getattr(x,side)): unmatched_observed_blocker=True
            if len(er)!=len(getattr(d,side)) or len(ob)!=len(getattr(x,side)):
                gaps.append("Ferrule association is incomplete.")
                row(d.obs_id,side.title()+" association",None,None,"Incomplete")
            def u(v,body):
                return ((v.box_px[0]+v.box_px[2])/2-body[0])/(body[2]-body[0])
            er.sort(key=lambda v:u(v,d.device.box_px)); ob.sort(key=lambda v:u(v,x.device.box_px))
            aligned,_=align_terminal_row([u(v,d.device.box_px) for v in er],
                [u(v,x.device.box_px) for v in ob])
            slots[(d.obs_id,side)]=(er,ob,aligned)
    slot_values={}
    for (did,side),(er,ob,aligned) in slots.items():
        for p in aligned:
            if p.expected is not None:
                a=er[p.expected]; b=ob[p.observed] if p.observed is not None else None
                slot_values[(did,side,a.obs_id)]=(a,b)
    terminal_codes={}
    entries=list(slot_values.items())
    for i,(ka,(a,b)) in enumerate(entries):
        if not b or a.status!="ok" or b.status!="ok" or not a.text or not b.text: continue
        for kb,(c,e) in entries[i+1:]:
            if (e and c.status==e.status=="ok" and c.text and e.text and normalize(a.text)!=normalize(c.text)
                and compare(a.text,e.text)=="match" and compare(c.text,b.text)=="match"):
                ident=tuple(sorted((ka,kb)))
                terminal_codes[ka]=terminal_codes[kb]=("SWAPPED_FERRULES",ident)
    for ka,(a,b) in entries:
        if not b or a.status!="ok" or b.status!="ok" or ka in terminal_codes or compare(a.text,b.text)!="mismatch": continue
        sources=[(kb,c,e) for kb,(c,e) in entries if c.status=="ok" and compare(c.text,b.text)=="match"]
        observations=[v for _,(_,v) in entries if v and v.status=="ok" and compare(v.text,b.text)=="match"]
        if len(sources)==len(observations)==1:
            kb,c,e=sources[0]
            if kb!=ka and e is None:
                ident=(kb,ka)
                terminal_codes[ka]=terminal_codes[kb]=("PENDING_POSITION",ident)
    # Device label swaps are detected only after physical correspondence.
    swaps={}
    for a in rd:
        if a.obs_id not in pairs: continue
        ao=byid[pairs[a.obs_id]]
        for b in rd:
            if b.obs_id<=a.obs_id or b.obs_id not in pairs: continue
            bo=byid[pairs[b.obs_id]]
            vals=[a.device_id, b.device_id, ao.device_id, bo.device_id]
            if (all(v.status=="ok" and v.text and v.box_valid and v.label_visibility=="present"
                    and v.association=="provider_observed" for v in vals) and
                normalize(a.device_id.text)!=normalize(b.device_id.text) and
                compare(a.device_id.text,bo.device_id.text)=="match" and
                compare(b.device_id.text,ao.device_id.text)=="match"):
                swaps[a.obs_id]=swaps[b.obs_id]=tuple(sorted((a.obs_id,b.obs_id)))
    for d in rd:
        if d.obs_id not in pairs:
            projected=None
            if usable(d) and d.device_type not in ("unknown","other") and reliable and len(pairs)>=2:
                projected=[round(v) for v in sim.box(d.device.box_px)]
                if any(overlap(projected,x.device.box_px)>.2 for x in od): projected=None
            absence("device",d.obs_id,d.obs_id,d.device_type,d.device.box_px,projected,"Device")
            row(d.obs_id,"Device",d.device_type,None,"Incomplete",d.device.box_px)
            continue
        x=byid[pairs[d.obs_id]]
        if d.device_type in ("unknown","other") or x.device_type in ("unknown","other"):
            gaps.append("Device type is unavailable.")
            row(d.obs_id,"Device Type",d.device_type,x.device_type,"Incomplete",d.device.box_px,x.device.box_px)
        elif d.device_type!=x.device_type:
            finding("WRONG_DEVICE_TYPE",d.obs_id,d.obs_id,d.device_type,x.device_type,
                    d.device.box_px,x.device.box_px,"Device Type")
            row(d.obs_id,"Device Type",d.device_type,x.device_type,"Wrong Device Type",d.device.box_px,x.device.box_px,"WRONG_DEVICE_TYPE")
        else:
            row(d.obs_id,"Device Type",d.device_type,x.device_type,"Match",d.device.box_px,x.device.box_px)
        a,b=d.device_id,x.device_id
        if d.obs_id in swaps:
            key=swaps[d.obs_id]
            finding("SWAPPED_DEVICE_LABELS",key,d.obs_id,a.text,b.text,a.box_px,b.box_px,"Device Label")
            row(d.obs_id,"Device Label",a.text,b.text,"Swapped Device Labels",a.box_px,b.box_px,"SWAPPED_DEVICE_LABELS")
        elif (not b.box_valid and a.status=="ok" and a.box_valid and
              a.label_visibility=="present" and a.association=="provider_observed"):
            projected=project_box(a.box_px,d.device.box_px,x.device.box_px)
            absence("device_label",d.obs_id,d.obs_id,a.text,a.box_px,projected,"Device Label")
            row(d.obs_id,"Device Label",a.text,None,"Incomplete",a.box_px)
        elif (a.status==b.status=="ok" and a.box_valid and b.box_valid and
              a.label_visibility==b.label_visibility=="present" and
              a.association==b.association=="provider_observed"):
            cmp=compare(a.text,b.text)
            code="WRONG_DEVICE_LABEL" if cmp=="mismatch" else None
            if code: finding(code,d.obs_id,d.obs_id,a.text,b.text,a.box_px,b.box_px,"Device Label")
            if cmp in ("confusable","unavailable"): gaps.append("Verify the device label.")
            row(d.obs_id,"Device Label",a.text,b.text,CODES[code] if code else "Match" if cmp=="match" else "Incomplete",a.box_px,b.box_px,code)
        else:
            gaps.append("Device label could not be evaluated.")
            row(d.obs_id,"Device Label",a.text,b.text,"Incomplete",a.box_px,b.box_px)
        for side in ("upper","lower"):
            er,ob,aligned=slots[(d.obs_id,side)]
            for p in aligned:
                a=er[p.expected] if p.expected is not None else None
                b=ob[p.observed] if p.observed is not None else None
                label=side.title()+" Ferrule "+(f"{p.expected+1:02d}" if p.expected is not None else "Extra")
                if a is None:
                    # Additional ferrule must be on a verified side with a complete expected row.
                    if (getattr(d.rows,side) in ("present","empty") and getattr(x.rows,side)=="present"
                        and len(er)==len(getattr(d,side)) and
                        not uncertain_reference_at(d,project_box(b.box_px,x.device.box_px,d.device.box_px)) and
                        len(ob)>len(er) and
                        all(q.observed is not None for q in aligned if q.expected is not None)):
                        finding("EXTRA_FERRULE",[d.obs_id,side,b.obs_id],d.obs_id,None,b.text,None,b.box_px,label,
                                project_box(b.box_px,x.device.box_px,d.device.box_px))
                        row(d.obs_id,label,None,b.text,"Extra Ferrule",None,b.box_px,"EXTRA_FERRULE")
                    else: gaps.append("Terminal association could not be established.")
                    continue
                if a.status!="ok" or not a.text:
                    row(d.obs_id,label,a.text,b.text if b else None,"Incomplete",a.box_px,b.box_px if b else None)
                    continue
                if b is None:
                    slot=(d.obs_id,side,a.obs_id)
                    if slot in terminal_codes:
                        code,ident=terminal_codes[slot]
                        if code=="PENDING_POSITION":
                            projected=project_box(a.box_px,d.device.box_px,x.device.box_px)
                            count=len(pending)
                            absence("ferrule_position",[d.obs_id,side,a.obs_id],d.obs_id,a.text,a.box_px,projected,label)
                            if len(pending)>count:
                                dest=ident[1]; dest_a,dest_b=slot_values[dest]
                                pending[-1]["position"]=dict(key=ident,device=dest[0],expected=dest_a.text,
                                    observed=dest_b.text,expected_box=dest_a.box_px,observed_box=dest_b.box_px)
                            row(d.obs_id,label,a.text,None,"Incomplete",a.box_px)
                        else:
                            row(d.obs_id,label,a.text,None,CODES[code],a.box_px,None,code)
                        continue
                    if (len(ob)!=len(getattr(x,side)) or len(er)!=len(getattr(d,side)) or d.unassigned):
                        row(d.obs_id,label,a.text,None,"Incomplete",a.box_px)
                        continue
                    projected=project_box(a.box_px,d.device.box_px,x.device.box_px)
                    absence("ferrule_position",[d.obs_id,side,a.obs_id],d.obs_id,a.text,a.box_px,projected,label)
                    row(d.obs_id,label,a.text,None,"Incomplete",a.box_px,projected)
                    continue
                code=None
                slot=(d.obs_id,side,a.obs_id)
                if slot in terminal_codes:
                    code,ident=terminal_codes[slot]
                    if code=="PENDING_POSITION":
                        row(d.obs_id,label,a.text,b.text,"Incomplete",a.box_px,b.box_px)
                        continue
                elif b.status=="occluded":
                    code="OCCLUDED_FERRULE"; ident=[d.obs_id,side,a.obs_id]
                elif b.status=="unreadable" and _verified_unreadable(b.obs_id,verification):
                    code="UNREADABLE_OCR"; ident=[d.obs_id,side,a.obs_id]
                elif a.status==b.status=="ok":
                    cmp=compare(a.text,b.text)
                    if cmp=="mismatch":
                        code="WRONG_FERRULE_ID"
                        ident=[d.obs_id,side,a.obs_id]
                    elif cmp!="match": gaps.append("Verify the ferrule identification.")
                else: gaps.append("Ferrule identification could not be evaluated.")
                if code:
                    finding(code,ident,d.obs_id,a.text,b.text,a.box_px,b.box_px,label)
                row(d.obs_id,label,a.text,b.text,CODES[code] if code else
                    "Match" if a.status==b.status=="ok" and compare(a.text,b.text)=="match" else "Incomplete",a.box_px,b.box_px,code)
        for v in x.unassigned:
            row(d.obs_id,"Unassigned ferrule",None,v.text,"Incomplete",None,v.box_px)
        if d.unassigned or x.unassigned:
            gaps.append("Ferrule association is incomplete.")
        for side in ("upper","lower"):
            expected_state=getattr(d.rows,side); observed_state=getattr(x.rows,side)
            if expected_state=="empty" and not getattr(d,side):
                if observed_state=="empty" and not getattr(x,side):
                    row(d.obs_id,side.title()+" terminals","Empty","Empty","Match")
                elif observed_state=="present" and getattr(x,side) and all(
                        supported_ferrule(v,x.obs_id,side,observed_spatial,verification,x.device.box_px,x.device_type) for v in getattr(x,side)):
                    row(d.obs_id,side.title()+" terminals","Empty","Extra","Extra Ferrule",code="EXTRA_FERRULE")
                else:
                    row(d.obs_id,side.title()+" terminals","Empty",None,"Incomplete")
            terminal_coverage[d.obs_id+":"+side]=observed_state in ("present","empty")
            if expected_state not in ("present","empty") or observed_state not in ("present","empty"):
                gaps.append("Expected terminal region was not fully observed.")
                row(d.obs_id,side.title()+" terminals",None,None,"Incomplete")
    reverse={v:k for k,v in pairs.items()}
    for v in o.unassigned:
        row(reverse.get(v.candidate_parent_device_id,"Unassigned"),"Unassigned electrical observation",
            None,v.text,"Incomplete",None,v.box_px)
    matched=set(pairs.values())
    for d in od:
        if d.obs_id in matched: continue
        # Only classify an extra device inside reliably projected reference coverage.
        if (reliable and len(pairs)>=2 and sim and usable(d) and d.boundary!="ambiguous" and
                d.device_type not in ("unknown","other") and
                all(dv.device.box_valid for dv in [*r.devices,*r.partial_devices]) and
                all(usable(v) and v.device_type not in ("unknown","other") for v in rd)):
            c=math.cos(sim.theta); s=math.sin(sim.theta)
            x=(d.device.box_px[0]+d.device.box_px[2])/2-sim.tx
            y=(d.device.box_px[1]+d.device.box_px[3])/2-sim.ty
            rx=(c*x+s*y)/sim.scale; ry=(-s*x+c*y)/sim.scale
            if 0<=rx<r.image.original_width and 0<=ry<r.image.original_height and all(
                overlap([rx-1,ry-1,rx+1,ry+1],v.device.box_px)==0 for v in rd):
                finding("EXTRA_DEVICE",["extra",round(rx/20),round(ry/20)],d.obs_id,None,d.device_type,None,d.device.box_px,"Device",
                        inverse_box(d.device.box_px,sim))
                row(d.obs_id,"Device",None,d.device_type,"Extra Device",None,d.device.box_px,"EXTRA_DEVICE")
                continue
        gaps.append("Device correspondence is incomplete.")
        unmatched_observed_blocker=True
    if r.unassigned or o.unassigned:
        gaps.append("Electrical observations could not be associated.")
    if not rd: gaps.append("Reference coverage is unavailable.")
    diagnostics.update(compared_ferrules=sum(r["observation"].startswith(("Upper Ferrule","Lower Ferrule"))
                       and (r["result"]=="Match" or bool(r["code"])) for r in rows),
                       unresolved_observations=sum(not r["code"] and r["result"]!="Match" for r in rows),
                       coverage_gaps=list(dict.fromkeys(gaps)))
    return dict(rows=rows,findings=list(reg.items.values()),pending=pending,gaps=list(dict.fromkeys(gaps)),
                correspondence=pairs,alignment_reliable=reliable,required_slots=required,terminal_coverage=terminal_coverage,diagnostics=diagnostics,
                unmatched_observed_blocker=unmatched_observed_blocker)

def _verified_unreadable(obs_id, verification):
    for d in (verification or {}).get("decisions",[]):
        if d["obs_id"]==obs_id and d.get("finding") and d["outcome"]=="unresolved":
            f=d["finding"]
            return (f.get("ocr_status")=="unreadable" and f.get("visibility")=="unreadable"
                    and any(t["task"]=="ferrule_ocr" and t["outcome"]=="unresolved" for t in d.get("tasks",[])))
    return False

async def verify_absences(result, data, metadata, ref_id, ref_version, client, deadline):
    p=PerceptionV2.model_validate(metadata)
    candidates=[x for x in result["pending"] if inside(x["region"],p.image.original_width,p.image.original_height)]
    cfg=AbsenceConfig(enabled=True)
    targets=[]
    for i,t in enumerate(candidates[:cfg.max_targets]):
        box=tuple(t["region"])
        targets.append(AbsenceTarget(target_id=str(i),kind=t["kind"],finding_id=hash_json(t["key"]),
            region_px=box,roi_box=_roi(box,p.image.original_width,p.image.original_height,cfg),roi_id=f"A{i}"))
    size=cfg.max_targets_per_batch
    batches=tuple(tuple(t.target_id for t in targets[i:i+size]) for i in range(0,len(targets),size))[:cfg.max_calls]
    keep={i for b in batches for i in b}; targets=tuple(t for t in targets if t.target_id in keep)
    plan=AbsencePlan(inspection_id=p.inspection_id,inspection_image_sha256=p.image.sha256,
        inspection_perception_sha256=hash_json(metadata),reference_id=ref_id,reference_version=str(ref_version),
        signature_sha256=hash_json([ref_id,ref_version]),image_width=p.image.original_width,
        image_height=p.image.original_height,config=cfg,targets=targets,batches=batches)
    plan=plan.model_copy(update={"plan_sha256":plan.digest()})
    evidence=await execute_absence_plan(plan,data,client,deadline=deadline)
    evidence.require_integrity()
    return evidence


def apply_absences(result, evidence, ref_id, image_id):
    """Only sealed, fully visible empty regions can produce missing findings."""
    evidence.require_integrity()
    reg=Registry()
    reg.items={f["id"]:f for f in result["findings"]}
    candidates=result["pending"]
    decisions={int(d.target_id):d for d in evidence.decisions}
    for i,t in enumerate(candidates):
        d=decisions.get(i)
        if not d or d.outcome!="confirmed_empty":
            result["gaps"].append("Absence could not be confirmed.")
            continue
        if t.get("position"):
            pos=t["position"]; code="INCORRECT_FERRULE_POSITION"
            reg.add(code,pos["key"],CODES[code],pos["expected"],pos["observed"],ref_id,image_id,
                    pos["device"],"Ferrule",pos["expected_box"],pos["observed_box"])
            for row in result["rows"]:
                if row["expected_box"] in (t["expected_box"],pos["expected_box"]):
                    row.update(result=CODES[code],code=code,reason=None)
            continue
        code={"device":"MISSING_DEVICE","device_label":"MISSING_DEVICE_LABEL",
              "ferrule_position":"MISSING_FERRULE"}[t["kind"]]
        reg.add(code,t["key"],CODES[code],t["expected"],None,ref_id,image_id,t["device"],
                t["label"],t["expected_box"],None)
        for row in result["rows"]:
            if row["device"]==t["device"] and row["observation"]==t["label"] and row["expected_box"]==t["expected_box"]:
                row.update(result=CODES[code],code=code,reason=None,observed=None,observed_box=None)
    result["findings"]=list(reg.items.values())
    result["gaps"]=list(dict.fromkeys(result["gaps"]))
    result["pending"]=[]





def consolidate(reports):
    """Merge repeated observations of the same bound physical discrepancy."""
    findings={}
    for image in reports:
        for f in image["comparison"].get("findings",[]):
            key=f["id"]
            if key not in findings and f.get("anchor"):
                candidates=[k for k,v in findings.items() if v.get("anchor") and
                    v["code"]==f["code"] and v["reference_id"]==f["reference_id"] and
                    v["observed"]==f["observed"] and overlap(v["anchor"],f["anchor"])>.6]
                if len(candidates)==1: key=candidates[0]
            if key not in findings:
                findings[key]=dict(f,support=[])
            for support in f["support"]:
                if support not in findings[key]["support"]:
                    findings[key]["support"].append(support)
    return list(findings.values())


def reconcile_photographs(reports):
    """Keep contradictory readings from overlapping crops out of confirmed findings."""
    readings={}
    for image in reports:
        for row in image["comparison"].get("rows",[]):
            if not row.get("expected_box") or (not row.get("code") and row["result"]!="Match"):
                continue
            key=(image["reference_id"],row.get("slot") or (row["device"],row["observation"],tuple(row["expected_box"])))
            value=(row.get("code") or "MATCH",normalize(row.get("observed")))
            readings.setdefault(key,[]).append((image["image_id"],value,row))
    disputed=set()
    for key,items in readings.items():
        if len({i for i,v,r in items})>1 and len({v for i,v,r in items})>1:
            disputed.add(key)
    rejected=set()
    for key in disputed:
        for image_id,value,row in readings[key]:
            if row.get("code"):
                for image in reports:
                    if image["image_id"]!=image_id: continue
                    for f in image["comparison"].get("findings",[]):
                        if f["code"]==row["code"] and (f.get("expected_box")==row.get("expected_box") or
                            row.get("observed_box") is not None and any(s["image_id"]==image_id and
                            s["box"]==row.get("observed_box") for s in f["support"])):
                            rejected.add(f["id"])
            row.update(code=None,result="Incomplete",reason="Photographs contain conflicting observations.")
            for image in reports:
                if image["image_id"]==image_id:
                    image["comparison"].setdefault("gaps",[]).append("Photographs contain conflicting observations.")
    for image in reports:
        comparison=image["comparison"]
        comparison["findings"]=[f for f in comparison.get("findings",[]) if f["id"] not in rejected]
    return reports
