"""Shared operator issue policy. Technical observations remain available for audit."""

POLICY_VERSION = "panelsight.issue_policy.2"

TECHNICAL_CODES = frozenset({
    "AMBIGUOUS_DEVICE_MAPPING", "AMBIGUOUS_DEVICE_TYPE", "UNCERTAIN_FERRULE_ASSOCIATION",
    "UNCERTAIN_LABEL_ASSOCIATION", "UNCERTAIN_FERRULE_LOCALIZATION", "PARTIAL_VISIBILITY",
    "UNRELIABLE_ALIGNMENT", "SUSPECTED_MISSING_DEVICE", "SUSPECTED_MISSING_DEVICE_LABEL",
    "SUSPECTED_EXTRA_FERRULE", "SUSPECTED_FERRULE_DEVIATION", "SUSPECTED_EXTRA_DEVICE",
    "SUSPECTED_LABEL_DEVIATION", "DUPLICATE_DETECTION", "DUPLICATE_DEVICE_LABEL",
    "DUPLICATE_FERRULE_ID", "CONFLICTING_VERIFICATION_EVIDENCE", "INCOMPLETE_INSPECTION_COVERAGE",
    "UNVERIFIED_SLOT_POSITIONS", "REFERENCE_INCOMPLETE", "IMAGE_QUALITY_WARNING", "EVIDENCE_NOT_VERIFIED", "PERCEPTION_WARNING",
})

# Phase 1 uses these extraction names before comparison assigns issue codes.
PERCEPTION_DIAGNOSTICS = {
    "unresolved_localization": "UNCERTAIN_FERRULE_LOCALIZATION",
    "row_assignment_suspect": "UNCERTAIN_FERRULE_ASSOCIATION",
    "unassigned_observation": "UNCERTAIN_FERRULE_ASSOCIATION",
    "overlaps_device_id": "UNCERTAIN_LABEL_ASSOCIATION",
    "duplicate_detection": "DUPLICATE_DETECTION",
    "partial_device": "PARTIAL_VISIBILITY",
    "uncertain_visibility": "PARTIAL_VISIBILITY",
    "ambiguous_device_boundary": "AMBIGUOUS_DEVICE_MAPPING",
    "uncertain_device_type": "AMBIGUOUS_DEVICE_TYPE",
    "duplicate_device_id": "DUPLICATE_DEVICE_LABEL",
    "unassigned": "UNCERTAIN_FERRULE_ASSOCIATION",
    "implausible_association": "UNCERTAIN_FERRULE_ASSOCIATION",
    "row_conflict": "UNCERTAIN_FERRULE_ASSOCIATION",
    "row_partial": "PARTIAL_VISIBILITY",
    "row_not_visible": "PARTIAL_VISIBILITY",
}


def is_technical(code: str) -> bool:
    return code in TECHNICAL_CODES


def perception_diagnostic(code: str) -> str | None:
    normalized = code.strip().upper()
    return normalized if is_technical(normalized) else PERCEPTION_DIAGNOSTICS.get(code.strip().lower())


def operator_category(code: str, category: str) -> str:
    """A technical diagnostic cannot itself contribute to an operator verdict."""
    return "diagnostic" if is_technical(code) else category


def operator_finding(finding) -> bool:
    hidden = {"UNREADABLE_DEVICE_LABEL", "UNREADABLE_DEVICE_ID", "UNREADABLE_FERRULE_ID", "OCR_CONFUSABLE", "OCCLUSION"}
    return not is_technical(finding.code) and finding.code not in hidden


def redundant_ferrule_observations(observations) -> dict[str, str]:
    """Identify unreadable repeats of an identically boxed, consistently readable ferrule."""
    def value(o, key):
        return o.get(key) if isinstance(o, dict) else getattr(o, key, None)
    ferrules = [o for o in observations if value(o, "kind") == "ferrule" and value(o, "box_valid") and value(o, "box_px")]
    readable = {}
    for o in ferrules:
        if value(o, "status") == "ok" and value(o, "text"):
            readable.setdefault(tuple(value(o, "box_px")), []).append(o)
    result = {}
    for o in ferrules:
        candidates = readable.get(tuple(value(o, "box_px")), [])
        if (value(o, "status") in ("unreadable", "ambiguous") and not value(o, "text") and candidates and
                len({" ".join(value(c, "text").casefold().split()) for c in candidates}) == 1):
            result[value(o, "obs_id")] = min(value(c, "obs_id") for c in candidates)
    return result


def operator_perception_notes(perception: dict) -> dict:
    """Show processing completeness without turning diagnostic flags into classifications."""
    status = ("ERROR" if perception.get("status") == "ERROR" else
              "COMPLETE" if _positive_perception(perception) else "INCOMPLETE")
    return {"status": status}


def _positive_perception(perception: dict) -> bool:
    devices = ([*perception.get("devices", []), *perception.get("partial_devices", [])]
               if perception.get("schema_version") == "panelsight.perception.v2" else [perception])
    if not devices:
        return False
    observations = [o for d in devices for key in ("upper", "lower", "unassigned") for o in d.get(key, [])]
    observations.extend(perception.get("unassigned", []))
    redundant = redundant_ferrule_observations(observations)
    for d in devices:
        body, label = d.get("device"), d.get("device_id")
        if not body or not body.get("box_valid") or not label or not label.get("box_valid") or not (
                label.get("status") == "ok" and label.get("text")):
            return False
        for row in ("upper", "lower"):
            items = [o for o in d.get(row, []) if o.get("obs_id") not in redundant]
            state = (d.get("rows") or {}).get(row)
            if state not in ("present", "empty") or (state == "present" and not items) or (state == "empty" and items):
                return False
            if any(not o.get("box_valid") or o.get("status") != "ok" or not o.get("text") for o in items):
                return False
    return all(o.get("box_valid") and o.get("status") == "ok" and o.get("text")
               for o in perception.get("unassigned", []) if o.get("obs_id") not in redundant)


def perception_attention(perception: dict) -> tuple[int, int]:
    """Count actual unreadable/occluded OCR and invalid geometry before comparison.

    Model review flags, quality estimates and association warnings alone carry no
    operator attention. Comparison decides whether required evidence is missing.
    """
    if perception.get("schema_version") == "panelsight.perception.v2":
        devices = [*perception.get("devices", []), *perception.get("partial_devices", [])]
        observations = [o for d in devices for o in [d.get("device_id"), *d.get("upper", []),
                        *d.get("lower", []), *d.get("unassigned", [])] if o]
        observations.extend(perception.get("unassigned", []))
    else:
        devices = [{"device": perception.get("device")}]
        observations = [o for o in [perception.get("device_id"), *perception.get("upper", []),
                        *perception.get("lower", []), *perception.get("unassigned", [])] if o]
    redundant = redundant_ferrule_observations(observations)
    observations = [o for o in observations if o.get("obs_id") not in redundant]
    ocr = {o.get("obs_id") for o in observations if o.get("status") in ("unreadable", "ambiguous")}
    warnings = {o.get("obs_id") for o in observations if o.get("status") == "occluded" or (
        o.get("status") == "ok" and not o.get("box_valid"))}
    warnings.update(d.get("obs_id") for d in devices if d.get("device") and not d["device"].get("box_valid"))
    return len(ocr - {None}), len((warnings | ocr) - {None})

def background_label_ids(perception) -> set[str]:
    """Only an explicit provider assessment of a background surface excludes a label."""
    def value(obj, key):
        return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)
    issues = value(perception, "issues") or []
    return {value(i, "obs_id") for i in issues
            if value(i, "obs_id") and value(i, "message") == "label_surface:background"
            and value(i, "code") in ("PROVIDER_ISSUE",)}


def physical_duplicates(observations) -> dict[str, str]:
    """Collapse coincident, compatible detections; text alone never establishes identity."""
    def value(o, key):
        return o.get(key) if isinstance(o, dict) else getattr(o, key, None)
    groups = {}
    for o in observations:
        if value(o, "box_valid") and value(o, "box_px"):
            groups.setdefault((value(o, "kind"), tuple(value(o, "box_px"))), []).append(o)
    result = {}
    for group in groups.values():
        if len(group) < 2:
            continue
        owners = {(value(o, "parent_device_id"), value(o, "row")) for o in group
                  if value(o, "parent_device_id")}
        texts = {" ".join(value(o, "text").casefold().split()) for o in group
                 if value(o, "status") == "ok" and value(o, "text")}
        if len(owners) > 1 or len(texts) > 1:
            continue
        keep = min(group, key=lambda o: (not bool(value(o, "parent_device_id")),
                                         value(o, "status") != "ok", value(o, "obs_id")))
        for o in group:
            if value(o, "obs_id") != value(keep, "obs_id"):
                result[value(o, "obs_id")] = value(keep, "obs_id")
    return result
