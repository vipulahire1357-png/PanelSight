"""Physical correspondence using local arrangement, with optional global alignment."""
from statistics import median
import math
from itertools import combinations
from math import comb
from types import SimpleNamespace
from .alignment import DeviceGeom, estimate_alignment
from .assignment import assign
from .text import compare

def geom(d):
    label=d.device_id
    return DeviceGeom(d.obs_id,d.device_type,tuple(d.device.box_px),label_text=label.text,
                      label_reliable=label.status=="ok" and label.box_valid and bool(label.text))

def usable(d):
    # Whole-body visibility is diagnostic. Electrical features are evaluated separately.
    return (d.device.box_valid and (d.boundary == "clear" or d.boundary_evidence in
             ("physical_structure", "integrated_poles", "independent_holder", "separator_or_marker")))

def layout(devices,axis=None):
    if not devices: return None
    gs=[geom(d) for d in devices]
    if axis is None:
        dx=max(g.cx for g in gs)-min(g.cx for g in gs)
        dy=max(g.cy for g in gs)-min(g.cy for g in gs)
        axis=0 if dx/max(1,median(g.w for g in gs)) >= dy/max(1,median(g.h for g in gs)) else 1
    def center(g): return g.cx if axis==0 else g.cy
    ordered=sorted(gs,key=lambda g:(center(g),g.obs_id))
    for a,b in zip(ordered,ordered[1:]):
        aw=a.w if axis==0 else a.h
        bw=b.w if axis==0 else b.h
        if center(b)-center(a) < .25*min(aw,bw): return None
        overlap=min(a.box[axis+2],b.box[axis+2])-max(a.box[axis],b.box[axis])
        if overlap > .35*min(aw,bw): return None
    # Permit a tilted row. Reject layouts that cannot be represented by one row.
    if len(ordered)>2:
        a,b=ordered[0],ordered[-1]
        u0,u1=center(a),center(b)
        v0,v1=(a.cy,b.cy) if axis==0 else (a.cx,b.cx)
        thickness=median(g.h if axis==0 else g.w for g in ordered)
        for g in ordered[1:-1]:
            v=g.cy if axis==0 else g.cx
            predicted=v0+(v1-v0)*(center(g)-u0)/max(1,u1-u0)
            if abs(v-predicted)>.65*thickness: return None
    return axis,[g.obs_id for g in ordered]

def terminal_signature(d):
    return tuple(sum(o.box_valid for o in getattr(d,side)) for side in ("upper","lower"))

def partial_order(ref,obs):
    """Find a uniquely supported ordered subset using terminal layout and relative geometry."""
    if min(len(ref),len(obs))<2 or len(ref)==len(obs): return []
    lr=layout(ref); lo=layout(obs,lr[0]) if lr else None
    if not lr or not lo: return []
    rmap={d.obs_id:d for d in ref}; omap={d.obs_id:d for d in obs}
    rr=[rmap[k] for k in lr[1]]; oo=[omap[k] for k in lo[1]]
    n=min(len(rr),len(oo)); total=comb(max(len(rr),len(oo)),n)
    if total>2000: return []
    axis=lr[0]
    def size(d):
        g=geom(d)
        return g.w if axis==0 else g.h
    def center(d):
        g=geom(d)
        return g.cx if axis==0 else g.cy
    def score(pairs):
        rs=[size(r) for r,o in pairs]; os=[size(o) for r,o in pairs]
        rm,om=median(rs),median(os)
        signature=sum(sum(abs(a-b) for a,b in zip(terminal_signature(r),terminal_signature(o)))
                      for r,o in pairs)/n
        shape=sum(min(2,abs(math.log((a/rm)/(b/om)))) for a,b in zip(rs,os))/n
        spacing=0
        for (r,o),(r2,o2) in zip(pairs,pairs[1:]):
            dr=(center(r2)-center(r))/rm; do=(center(o2)-center(o))/om
            spacing+=min(2,abs(math.log(max(.01,dr)/max(.01,do))))
        return 1.1*signature+.5*shape+.35*spacing/max(1,n-1)
    if len(rr)>len(oo):
        choices=[list(zip(subset,oo)) for subset in combinations(rr,n)]
    else:
        choices=[list(zip(rr,subset)) for subset in combinations(oo,n)]
    ranked=sorted(((score(p),i,p) for i,p in enumerate(choices)),key=lambda v:(v[0],v[1]))
    best,_,pairs=ranked[0]
    exact=sum(terminal_signature(r)==terminal_signature(o) and sum(terminal_signature(r))>0 for r,o in pairs)
    if best>1.1 or exact<2: return []
    margin=ranked[1][0]-best if len(ranked)>1 else float("inf")
    # OCR only corroborates a physically better subset with distinctive terminal
    # structure. It cannot select a geometrically tied or contradictory subset.
    labels=sum(geom(r).label_reliable and geom(o).label_reliable and
               compare(r.device_id.text,o.device_id.text)=="match" for r,o in pairs)
    distinctive=any(sum(terminal_signature(r)==terminal_signature(x) for x in rr)==1 for r,o in pairs)
    if margin<.3 and not (margin>=.1 and labels==n and distinctive): return []
    return [(r.obs_id,o.obs_id) for r,o in pairs]

def correspondence(ref,obs,diagnostics=None):
    """Preserve independent, one-to-one local matches even when a global fit fails."""
    diag=diagnostics if diagnostics is not None else {}
    diag.update(reference_devices=len(ref),observed_devices=len(obs),
                usable_reference=sum(usable(d) for d in ref),usable_observed=sum(usable(d) for d in obs),
                methods={},candidate_rejections=[],alignment_attempted=False,alignment_reliable=False,
                alignment_reasons=[])
    if not ref or not obs:
        diag.update(established=0,unmatched_reference=[d.obs_id for d in ref],
                    unmatched_observed=[d.obs_id for d in obs])
        return {},None,False
    cfg=SimpleNamespace(inlier_tolerance=.35,max_size_log_ratio=.5,max_rms_residual=.2,
        min_inlier_fraction=.5,max_rotation_deg=30,min_scale=.05,max_scale=20,
        tie_residual_margin=.04,ocr_tiebreak_min_votes=2)
    sim=None; reliable=False
    refs={d.obs_id:d for d in ref}; obsids={d.obs_id:d for d in obs}
    pairs={}; used=set()
    def accept(a,b,method):
        if a in pairs or b in used: return False
        if not usable(refs[a]) or not usable(obsids[b]):
            diag["candidate_rejections"].append([a,b,"unclear_boundary_or_visibility"])
            return False
        if refs[a].boundary == "ambiguous" or obsids[b].boundary == "ambiguous":
            signature=terminal_signature(refs[a])
            if (method not in ("local_order","local_neighbours","local_partial_order") or
                min(len(ref),len(obs))<2 or not sum(signature) or signature!=terminal_signature(obsids[b])):
                diag["candidate_rejections"].append([a,b,"ambiguous_physical_identity"])
                return False
        pairs[a]=b; used.add(b); diag["methods"][a]=method
        return True
    lr=layout(ref)
    lo=layout(obs,lr[0]) if lr else None
    if lr and not lo and len(ref)==len(obs) and len(ref)>1:
        axis=lr[0]
        ordered=sorted(obs,key=lambda d:((geom(d).cx if axis==0 else geom(d).cy),d.obs_id))
        def isolated(device,group):
            g=geom(device)
            for other in group:
                if other.obs_id==device.obs_id: continue
                h=geom(other)
                overlap=min(g.box[axis+2],h.box[axis+2])-max(g.box[axis],h.box[axis])
                size=min(g.w,h.w) if axis==0 else min(g.h,h.h)
                if overlap>.35*size: return False
            return True
        for a,b in zip(lr[1],[d.obs_id for d in ordered]):
            if isolated(refs[a],ref) and isolated(obsids[b],obs):
                accept(a,b,"local_neighbours")
    if lr and lo and len(ref)==len(obs):
        ordered=list(zip(lr[1],lo[1]))
        # Equal ordered arrangements supply physical evidence independent of labels.
        # Require a second physical cue for a lone device.
        for a,b in ordered:
            r,o=refs[a],obsids[b]
            signature=terminal_signature(r)==terminal_signature(o) and sum(terminal_signature(r))>0
            rg,og=geom(r),geom(o)
            shape=abs(math.log((rg.w/rg.h)/(og.w/og.h)))<=.5
            if len(ref)>1 or signature or shape:
                accept(a,b,"local_order" if len(ref)>1 else "local_single")
    for a,b in partial_order(ref,obs):
        accept(a,b,"local_partial_order")
    if len(pairs)<len(ref) or len(used)<len(obs):
        try:
            diag["alignment_attempted"]=True
            sim,quality=estimate_alignment([geom(d) for d in ref],[geom(d) for d in obs],cfg)
            reliable=bool(sim and quality.reliable and quality.method!="similarity_ocr_tiebreak")
            diag.update(alignment_reliable=reliable,alignment_reasons=list(quality.reasons),
                        alignment_method=quality.method)
            if quality.method=="similarity_ocr_tiebreak":
                diag["alignment_reasons"].append("OCR tie requires independent physical corroboration")
        except (ValueError,ArithmeticError) as exc:
            diag["alignment_reasons"]=[type(exc).__name__]
    if reliable:
        for a,b in pairs.items():
            r=geom(refs[a]); o=geom(obsids[b]); x,y=sim.point(r.cx,r.cy)
            if math.hypot(x-o.cx,y-o.cy)>.65*max(1,sim.scale*min(r.w,r.h)):
                reliable=False
                diag["alignment_reasons"].append("Projection disagrees with local correspondence")
                break
    if reliable:
        # A global projection can propose additional matches. Size is supporting
        # information only, and already established local matches are protected.
        remaining_r=[d for d in ref if d.obs_id not in pairs and usable(d)]
        remaining_o=[d for d in obs if d.obs_id not in used and usable(d)]
        costs=[]
        for r in remaining_r:
            g=geom(r); x,y=sim.point(g.cx,g.cy); row=[]
            for o in remaining_o:
                h=geom(o)
                distance=math.hypot(x-h.cx,y-h.cy)/max(1,sim.scale*min(g.w,g.h))
                size=abs(math.log(h.w/(sim.scale*g.w)))+abs(math.log(h.h/(sim.scale*g.h)))
                row.append(distance+.08*min(size,3) if distance<.65 else None)
            costs.append(row)
        proposals=assign(costs,1) if len(remaining_r)>1 and len(remaining_o)>1 else [
            (a,b) for a,row in enumerate(costs) for b,c in enumerate(row) if c is not None]
        for a,b in proposals:
            c=costs[a][b]
            others=[v for j,v in enumerate(costs[a]) if j!=b and v is not None]
            others += [row[b] for i,row in enumerate(costs) if i!=a and row[b] is not None]
            if c is not None and (not others or min(others)-c>=.15):
                accept(remaining_r[a].obs_id,remaining_o[b].obs_id,"global_projection")
            else:
                diag["candidate_rejections"].append([remaining_r[a].obs_id,remaining_o[b].obs_id,"ambiguous_projection"])
    diag["alignment_reliable"]=reliable
    diag.update(established=len(pairs),unmatched_reference=[d.obs_id for d in ref if d.obs_id not in pairs],
                unmatched_observed=[d.obs_id for d in obs if d.obs_id not in used])
    return pairs,sim,reliable
