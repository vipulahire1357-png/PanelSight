"""Shared offline comparison of validated, bound evidence."""
from inspection_engine import PerceptionV2, ProcessingStatus
from .comparison import compare_image
from .perception import display_perception

def compare_evidence(ref, primary, adaptive, spatial, image_id):
    observed=display_perception(primary,adaptive,spatial)
    expected=display_perception(ref["metadata"],ref["verification"].get("adaptive",{}),ref["verification"].get("spatial"))
    report=compare_image(expected.model_dump(mode="json"),observed.model_dump(mode="json"),ref["id"],image_id,
        adaptive,ref["verification"].get("spatial"),spatial,ref["verification"].get("adaptive"))
    issues={i.code.value for i in primary.issues}
    reference=PerceptionV2.model_validate(ref["metadata"])
    reference_issues={i.code.value for i in reference.issues}
    fatal_codes={"RESPONSE_TRUNCATED","RESPONSE_PARSE_WARNING","LIMIT_EXCEEDED"}
    fatal=bool((issues | reference_issues) & fatal_codes or
               primary.raw_provider_evidence.truncated or reference.raw_provider_evidence.truncated or
               not primary.raw_provider_evidence.parsed or not reference.raw_provider_evidence.parsed or
               primary.status == ProcessingStatus.ERROR or reference.status == ProcessingStatus.ERROR)
    if fatal:
        report["invalid"]=True
        report["findings"]=[]; report["pending"]=[]
        for row in report["rows"]:
            row.update(code=None,result="Incomplete")
        report["gaps"].append("Provide a clearer photograph.")
    report["diagnostics"]["provider_issues"]=sorted(issues)
    return report,observed
