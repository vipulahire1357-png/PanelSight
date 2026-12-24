# Electrical comparison update

## Findings and evidence

Source inspection confirmed that the inspection worker used the recapture quality gate, ran spatial and adaptive processing before comparison, and treated exceptions from those stages as image failures. Device correspondence required a clear boundary and fully visible body. Partial devices were excluded from comparison, and unassigned reference observations created a global unresolved requirement. Spatial association could also reject primary associations on visibility diagnostics. Coverage and the results page then summarized unresolved scope with generic photograph advice.

The supplied screenshot shows the NVIDIA / PNL-02 / V-01 pending result and visible X1, X2 and X9 markings. It does not expose the underlying provider response, segmentation, or association decisions. The local database contains zero projects, references and inspection batches. The specific cause for that stored inspection therefore remains unverified. No real inspection evidence was available for comparison with the synthetic fixture.

## Processing changes

Inspection now permits quality warnings on manually cropped images. Technical image, provider, truncation and source-hash checks remain. Primary electrical comparison runs first. Spatial analysis runs for unresolved scope, and adaptive planning is restricted to relevant unresolved observation IDs. Optional spatial, adaptive or absence failures retain the primary result. Any optional evidence used is integrity checked and bound to its source. Missing-object findings still require verified absence.

Correspondence uses valid boxes and local arrangement without requiring full-body visibility. Ambiguous boundaries need independent local structure and terminal signatures. Global alignment remains available for unresolved correspondence and absence localization. Primary ferrules can be compared without a spatial approval when their parent, side and box agree, with existing device-relative gates checking contradictory geometry. Explicit conflicts remain unresolved or targeted for verification.

Confirmed background and duplicate filtering continues through the existing effective evidence projection. Relevant unassigned observations remain visible and required within their scope. Partial terminal regions cannot establish full coverage until a corresponding view covers them. Unresolved extra observations cannot be hidden by another complete view. Conflicting photographs remain unresolved. Confirmed defects take precedence over incomplete coverage.

The existing results table retains matched and defective rows, with specific not-evaluated reasons and source boxes where available. Device coverage is aggregated across views. The existing project and panel aggregation continues to account for uninspected scope.

## Files

- `webapp/services/inspection_worker.py` and `evidence_comparison.py` — primary-first processing, scoped verification and source checks.
- `webapp/services/correspondence.py`, `comparison.py` and `coverage.py` — local correspondence, association checks, scoped coverage and result aggregation.
- `inspection_engine/v2_devices.py` — retain reported visibility while recording fraction diagnostics.
- `adaptive_verification/planner.py` — optionally limit planning to material observation IDs.
- `webapp/services/perception.py` — project accepted associations for partial devices as well.
- `webapp/services/recomparison.py` — validate available optional evidence and reuse primary evidence offline.
- `webapp/inspection_views.py`, `webapp/templates/webapp/inspection.html` and `inspection_results.html` — scoped status and observation presentation.
- `webapp/tests/test_correspondence.py` and `test_primary_comparison.py` — local structure, uncertainty, failure fallback and offline regressions.

The existing alignment, assignment, sequence, OCR normalization, spatial and absence components are reused. No new model, database migration or dependency was added.

## Defect and coverage safeguards

The comparison retains the existing 13 codes: WRONG_DEVICE_TYPE, WRONG_DEVICE_LABEL, SWAPPED_DEVICE_LABELS, MISSING_DEVICE_LABEL, MISSING_DEVICE, EXTRA_DEVICE, WRONG_FERRULE_ID, SWAPPED_FERRULES, INCORRECT_FERRULE_POSITION, EXTRA_FERRULE, MISSING_FERRULE, UNREADABLE_OCR and OCCLUDED_FERRULE. Unknown OCR cannot establish a wrong ID or a Match. Missing detections alone cannot establish absence. Confirmed defects retain priority in aggregation.

## Offline recovery

Use the existing batch UUID from the inspection results URL. In PowerShell, from the project directory, replace the placeholder with that UUID.

```powershell
$batch = 'YOUR-BATCH-UUID'
.\.venv\Scripts\python.exe manage.py recompare_inspection $batch
.\.venv\Scripts\python.exe manage.py recompare_inspection $batch --apply
```

The first command is a dry run. The second explicitly publishes the recalculated result and stores the previous report in the existing revision mechanism. The command checks the report and snapshot hashes, crop hashes, primary image identity and the binding of optional evidence used. It does not call ABBY or rewrite the Golden Reference or stored primary evidence. Invalid optional evidence is rejected. Missing or invalid essential evidence requires a new inspection through the existing workflow.

## Verification

The full Django suite passed 86 tests. One earlier run timed out in the Chromium form test; the isolated test and the subsequent full run passed. Django checks and migration checks passed. The command syntax was verified with `recompare_inspection --help`.

Synthetic X1/X2/X9 fixtures cover 3 devices, 3 types, 3 labels and 20 ferrules, giving 26 matched observations. Tests also cover changed crops and angles, partial visibility, ambiguous associations, missing middle ferrules, duplicate and background observations, all 13 defect categories, conflicting views, optional failures and explicit offline publication. Mocked ABBY responses exercise the worker and inspection workflow, including blur and lighting warnings.

No live ABBY request was made because no API key is configured. No NVIDIA batch was republished. Real extraction quality, grouping and association for the reported panel still require the stored response or a live inspection. Ambiguous physical identity and genuinely uncaptured regions remain unevaluated until supported evidence is available.

