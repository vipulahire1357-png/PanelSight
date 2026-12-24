"""Shared deterministic policy for completed comparison and panel decisions.

PASS/FAIL are storage values. Operational states never imply a quality verdict.
"""

DEFECT_CODES = frozenset({
    "WRONG_DEVICE_TYPE", "WRONG_DEVICE_LABEL", "SWAPPED_DEVICE_LABELS", "MISSING_DEVICE_LABEL",
    "MISSING_DEVICE", "EXTRA_DEVICE", "WRONG_FERRULE_ID", "SWAPPED_FERRULES", "FERRULE_WRONG_DEVICE",
    "FERRULE_WRONG_ROW", "WRONG_TERMINAL_POSITION", "MISSING_FERRULE", "EXTRA_FERRULE",
})


def decision(*, error=False, defect=False, complete=False):
    """An integrity failure blocks publication; a confirmed defect beats uncertainty."""
    if error:
        return "ERROR"
    if defect:
        return "FAIL"
    return "PASS" if complete else "INCOMPLETE"


def panel_decision(states):
    """Aggregate only the caller's required, current attempts."""
    states = list(states)
    if "FAIL" in states:
        return "FAIL"
    if any(s in {"ERROR", "RETRY", "REPORT_UNAVAILABLE"} for s in states):
        return "ERROR"
    if "RECOMPARISON_REQUIRED" in states:
        return "RECOMPARISON_REQUIRED"
    if "PENDING_COMPARISON" in states:
        return "PENDING_COMPARISON"
    if not states or any(s != "PASS" for s in states):
        return "INCOMPLETE"
    return "PASS"


def quality_label(status):
    return {"PASS": "MATCH", "FAIL": "DEFECT"}.get(status)


def recapture_reason(quality, *, blur=20, dark=0.6, clipped=0.5):
    """Return an actionable quality failure for measured image values."""
    if quality.blur_score is not None and quality.blur_score < blur:
        return "Image is blurred. Hold the camera steady and capture again."
    if quality.dark_fraction is not None and quality.dark_fraction > dark:
        return "Image is too dark. Improve lighting and capture again."
    if quality.clipped_fraction is not None and quality.clipped_fraction > clipped:
        return "Image is overexposed or clipped. Adjust lighting and capture again."
    return None
