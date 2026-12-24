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
        limited_rows=set(); visible_rows=set()
        for view in views:
            devices=view["required_slots"]
            slots={s for values in devices.values() for s in values}
            required.update(slots)
            local=set()
            for row in view.get("rows",[]):
                slot=row.get("slot")
                if row.get("reason")=="Photographs contain conflicting observations." and slot: disputed.add(slot)
                if slot and (row["result"]=="Match" or row.get("code")):
                    local.add(slot)
                    if row.get("code")=="MISSING_DEVICE":
                        local.update(devices.get(row["device"],[]))
            resolved.update(local)
            for key,visible in view.get("terminal_coverage",{}).items():
                (visible_rows if visible else limited_rows).add(key)
        blockers=any(v.get("unmatched_observed_blocker") for v in views)
        missing_rows=limited_rows-visible_rows
        complete=bool(required) and required<=resolved and not disputed and not blockers and not missing_rows
        bad_devices={row["device"] for view in views for row in view.get("rows",[]) if row.get("code")}
        device_coverage={}
        for view in views:
            for device, device_slots in view["required_slots"].items():
                needed=set(device_slots)
                device_coverage[device]=("defect" if device in bad_devices else
                    "match" if needed and needed<=resolved and not needed & disputed and
                    not any(k.startswith(device+":") for k in missing_rows) else "unknown")
        coverage[rid]=dict(complete=complete,required=len(required),resolved=len(resolved),
                           unresolved=sorted((required-resolved)|disputed|{k+":visibility" for k in missing_rows}),devices=device_coverage)
    complete=bool(coverage) and all(c["complete"] for c in coverage.values())
    verdict="DEFECT" if findings else "MATCH" if complete else ""
    counts={}
    for f in findings: counts[f["name"]]=counts.get(f["name"],0)+1
    summary=", ".join(f"{name} ({n})" for name,n in sorted(counts.items())) if findings else (
        "No defects detected." if complete else "Material electrical observations remain unevaluated.")
    return dict(images=images,findings=findings,coverage=coverage,complete=complete,verdict=verdict,summary=summary)
