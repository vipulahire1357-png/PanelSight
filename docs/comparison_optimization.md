# Comparison engine correction

## Scope and evidence

The project was updated in place at `D:\ABB\PanelSight`. No database records, reference images, inspection images or raw ABBY responses were changed. No Git commit, push or branch was created.

The configured local database contained no inspection batches or projects. The requested batch `92dbd682-921f-4475-bc39-5b0bb36ba28d` and its frozen evidence were unavailable. Other local candidate databases inspected also had no inspection batch records. The screenshots show the reported symptom, but cannot establish the actual provider observations or verdict. The actual META / PNL-02 / V-01 failure has therefore not been verified or re-compared.

## Cause and correction

The former correspondence path required a reliable global similarity transform. Its early return produced an empty device map when alignment failed. Comparison then skipped each unmatched device after emitting a generic incomplete row, so device labels and ferrules were never compared. The former configuration used an unreachable OCR vote threshold of 9999 and did not populate reliable label evidence. These are code-confirmed failure mechanisms. Which one occurred in the requested batch remains unknown.

The corrected workflow first establishes one-to-one physical correspondence using ordered device arrangement and local boundaries. For unequal counts it evaluates bounded ordered subsets using terminal structure and relative spacing. OCR can corroborate a physically supported choice, while label agreement never overrides contradictory physical order. Device type is compared after correspondence. Ambiguous devices remain unresolved without discarding other matches.

Global alignment is attempted when local correspondence leaves unmatched objects. Its projection is checked against established local matches before use. Assignment is limited to remaining candidates and requires a separation margin. An OCR-only global tie is not accepted as physical proof. Global failure cannot create a defect or cancel local matches.

Each matched device produces device type, device label and terminal rows. Device-relative terminal alignment preserves later observations around a missing terminal. Accepted adaptive evidence can support structure and association in the derived comparison view. Conflicting or insufficient spatial evidence stays unresolved. Missing-object findings require sealed targeted absence evidence in an adequately covered region.

Coverage is aggregated by reference observation slots across photographs. Conflicting readings are held for additional evidence, repeated findings are consolidated, and confirmed defects take precedence. Incomplete coverage without findings remains operationally incomplete. The existing 13 defect codes and result presentation are retained. Opening Results no longer resumes pending inference.

## Verification

The synthetic terminal-block fixture contains three devices with 2/2, 2/2 and 6/6 upper/lower ferrules. A fully supported match produces 3 device correspondences, 3 device-type rows, 3 device-label rows and 20 ferrule rows, for 26 resolved observations and a MATCH verdict. The tests exercise varying box sizes, translation, scale, rotation and perspective, failed global alignment, partial coverage, swapped labels, wrong types, sequence gaps, spatial conflicts, invalid provider evidence and overlapping photographs. Existing tests cover all 13 authorized defect categories and the submission and results workflows using mocked ABBY responses.

These are simulated tests. The offline re-comparison integration test uses generated evidence and a mocked ABBY transport, and verifies preservation of the original report and image evidence. No live ABBY request was made for this work. The full Django suite passed 46 tests. Django system checks and the migration drift check also passed.

## Controlled offline re-comparison

Use the original authorized database and media directory. Set these environment variables in PowerShell if the evidence lives elsewhere.

```powershell
Set-Location D:\ABB\PanelSight
$env:PANEL_DB_PATH = 'D:\path\to\original.sqlite3'
$env:PANEL_MEDIA_ROOT = 'D:\path\to\original-media'
.\.venv\Scripts\python.exe manage.py recompare_inspection 92dbd682-921f-4475-bc39-5b0bb36ba28d
```

This is a dry run. It validates the stored comparison and snapshot hashes, image hashes, perception and spatial/adaptive bindings. It uses the frozen reference and existing validated evidence, without calling ABBY. It reuses sealed absence decisions only when the target and bindings match. If the evidence is unavailable or fails integrity validation, the command stops. The current local database cannot run this batch.

After reviewing the dry run, explicitly add `--apply` to publish the recomputed report. The previous report, its hash and creation time are retained in the new report for provenance. Original image files and raw observations remain unchanged. No batch is automatically reprocessed. New inference may be needed when original evidence is absent, invalid or insufficient for a newly required targeted absence region.

## Live workflow

Start the existing Django application with its normal ABBY configuration and authorized database/media. Open Inspection Setup and select the existing project and vertical. Submit the inspection crops through Inspection, then open Inspection Results after processing completes. Check device labels and every upper/lower ferrule row against the reference. For the example configuration, a fully validated match should show 3 devices and 20 ferrules. Actual live extraction and targeted verification depend on image quality and provider output.

## Files

- `webapp/services/correspondence.py` implements local correspondence and conditional global support with internal diagnostics.
- `webapp/services/comparison.py` builds complete comparison rows, preserves defect rules and reconciles overlapping readings.
- `webapp/services/sequence.py` adds device-relative terminal row alignment.
- `webapp/services/perception.py` projects accepted adaptive evidence into a derived view.
- `webapp/services/evidence_comparison.py` shares validation and comparison between live and offline paths.
- `webapp/services/coverage.py` aggregates verified observation coverage and verdicts.
- `webapp/services/inspection_worker.py` integrates the shared comparison and coverage logic.
- `webapp/inspection_views.py` keeps Results read-only with respect to inference.
- `webapp/services/recomparison.py` and `webapp/management/commands/recompare_inspection.py` implement explicit offline recomparison.
- `webapp/tests/test_correspondence.py` and `webapp/tests/test_inspection.py` contain the regression tests.

## Limitations

Local ordering assumes a reasonably consistent physical arrangement. Ambiguous layouts, severe crops or rotations, unclear boundaries, contradictory observations and insufficient absence evidence can remain incomplete. The requested real batch and live ABBY behavior still require verification with the original authorized evidence and provider access. No schema migration or extraction prompt change was introduced.
