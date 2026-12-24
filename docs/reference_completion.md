# Golden Reference completion

## Cause

The previous `reference_complete` required a clear, fully visible device boundary, a readable and associated device label, complete terminal rows, readable and spatially supported ferrules, and no partial devices or unassigned observations. It also rejected several structural diagnostics and parse warnings. The worker converted the resulting incomplete flag into Failed even when extraction and annotation succeeded. The generation path always ran adaptive verification, and the image engine could stop at its recapture quality gate.

These are code-confirmed failure paths. The local database contains no projects or references, so the specific AMD records and their individual failure reasons could not be inspected.

## Completion and status

Generation now checks that the image and structured provider evidence are usable, the response is not truncated or over limits, and at least one valid physical device is present. It stores the processed evidence and required annotation before marking the reference Completed. Quality warnings, partial visibility, unassigned observations, uncertain associations, OCR warnings, duplicates and optional verification outcomes do not independently fail generation. Original evidence and uncertainty remain available.

Missing or corrupt images, unusable responses, no valid device, essential processing errors and required storage or database failures remain failures. Setup shows a concise cause when known. The existing worker aggregates completed and failed images into Completed, Partially failed or Failed jobs. Inspection retains the existing completed-set eligibility rule, so a partially failed batch remains unavailable as a whole until its failed members are recovered.

## Retry and API use

An explicit retry checks stored primary evidence against the crop hash and technical completion rules. Usable evidence is reused and the annotation is regenerated locally. Unusable or missing primary evidence triggers inference. Source-bound optional evidence is retained when valid; unusable optional evidence is preserved separately during recovery. Completed references and historical inspection snapshots are not silently rewritten.

New generation uses primary inference without targeted adaptive requests by default. Spatial analysis remains best effort. Existing adaptive verification remains available for explicit use and inspection. Accepted decisions are projected into the effective evidence view while the primary extraction stays intact.

## Inspection safeguards

The existing 13 defect codes and comparison architecture remain. Unknown expected OCR is not compared as a valid ID. Unassigned or incomplete reference evidence is retained, and uncertain associations cannot establish missing or extra findings. Missing findings continue to require absence evidence. Incomplete coverage cannot become Match, and confirmed findings retain priority in aggregation.

## Files

- `inspection_engine/v2_engine.py` — allow manual reference generation to retain quality warnings.
- `webapp/services/perception.py` — technical completion, optional verification and offline recovery.
- `webapp/services/worker.py` — lazy ABBY connection, recovery, persistence and failure messages.
- `webapp/services/comparison.py`, `evidence_comparison.py`, `recomparison.py` — conservative comparison and optional reference evidence.
- `webapp/setup_views.py`, `webapp/templates/webapp/setup/reference_detail.html` — status and failure display.
- `webapp/management/commands/abby_smoke_test.py` — updated completion reporting.
- `webapp/tests/test_reference_completion.py`, `test_correspondence.py`, `test_electrical_evidence.py`, `test_engine_details.py` — regression coverage and updated expectations.

## Verification

All 71 Django tests passed. Django system checks and migration checks passed with no migrations required. The regression suite exercises the 3 Terminal Block, 5 Fuse and 1 VMR fixture through the worker, eligibility and inspection comparison using mocked ABBY responses. Existing tests cover all 13 defect categories. Tests also cover warnings, uncertain OCR, optional failures, technical failures, partial jobs and offline retry.

Live ABBY integration was not run because no API key is configured. No local AMD records were present. The representative fixture verifies application behavior, and live extraction quality remains unverified. To recover an affected real batch, use the existing Retry action after deploying the changes. References with usable stored evidence are processed without a new ABBY request.

