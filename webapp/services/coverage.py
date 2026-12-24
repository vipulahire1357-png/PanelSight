"""Aggregate verified observation slots across photographs of the same reference."""
from copy import deepcopy
from .comparison import reconcile_photographs, consolidate

def aggregate_evidence(images, snapshots):
    images=reconcile_photographs(deepcopy(images))
    findings=consolidate(images)
    coverage={}
    for ref in snapshots:
        rid=ref["id"]
        views=[i["comparison"] for i in images if i["reference_id"]==rid and i["state"]=="completed"
               and i["comparison"].get("required_slots") and not i["comparison"].get("invalid")]
        required=set(); resolved=set(); disputed=set()
        complete_view=False
        for view in views:
            devices=view["required_slots"]
            slots={s for values in devices.values() for s in values}
            required.update(slots)
            local=set()
            for row in view.get("rows",[]):
                slot=row.get("slot")
                if row["result"]=="Additional evidence required" and slot: disputed.add(slot)
                if slot and (row["result"]=="Match" or row.get("code")):
                    local.add(slot)
                    if row.get("code")=="MISSING_DEVICE":
                        local.update(devices.get(row["device"],[]))
            resolved.update(local)
            if slots and slots<=local and not view.get("unmatched_observed_blocker"):
                complete_view=True
        blockers=any(v.get("unmatched_observed_blocker") for v in views)
        complete=bool(required) and required<=resolved and not disputed and (not blockers or complete_view)
        coverage[rid]=dict(complete=complete,required=len(required),resolved=len(resolved),
                           unresolved=sorted((required-resolved)|disputed))
    complete=bool(coverage) and all(c["complete"] for c in coverage.values())
    verdict="DEFECT" if findings else "MATCH" if complete else ""
    counts={}
    for f in findings: counts[f["name"]]=counts.get(f["name"],0)+1
    summary=", ".join(f"{name} ({n})" for name,n in sorted(counts.items())) if findings else (
        "No defects detected." if complete else "Provide clearer or additional photographs.")
    return dict(images=images,findings=findings,coverage=coverage,complete=complete,verdict=verdict,summary=summary)
