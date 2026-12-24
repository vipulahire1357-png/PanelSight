# Unified electrical extraction and inspection results

## Outcome

Golden Reference and inspection crops now enter the same primary electrical extraction function. The reference workflow stores the extraction and produces its annotation. The inspection workflow compares its independent extraction against the frozen reference snapshot. The 13 electrical defect codes remain unchanged.

The local database contained zero projects, references and inspection batches at verification time. The reported X1/X2 evidence was therefore unavailable. The regression reproduces the restrictive code path using synthetic terminal blocks and verifies all 26 electrical observations. The actual cause in the reported photographs remains unverified.

## Root cause

The previous `supported_ferrule()` required a primary parent and side, then applied device-profile geometry gates when spatial evidence was unavailable. The `ROW_SIDE_GATE` and `HORIZONTAL_GATE` checks could reject a valid provider-associated ferrule. With spatial evidence present, its selected parent, side or status could also veto the primary observation. The comparison filtered both rows and emitted Upper association or Lower association diagnostic rows when the counts changed. These rows and incomplete electrical slots could leave the device and batch incomplete even when the extracted IDs agreed.

The new check accepts a valid boxed, provider-observed ferrule with the stated physical parent and side. Spatial geometry alone cannot veto it. A source-bound, accepted visual association finding can contradict the primary association. Unestablished associations remain unresolved on their electrical slots. The original provider evidence is preserved.

The synthetic X1/X2/X9 fixture includes 3 devices, 3 labels and 20 ferrules. Tests verify 26 matches, zero findings and a complete Match, including deliberately displaced X1/X2 boxes that would fail the old horizontal gate. This establishes the code-path regression, not the geometry of the unavailable real inspection.

## Extraction and validation

`webapp/services/perception.py` supplies `extract_electrical()` to both workflows. It calls the existing Advanced Inspection Engine with the same crop name, options and non-blocking quality warnings. The engine supplies the shared image processing, prompt, response schema, normalization, boxes and observation handling. No expected configuration is sent to ABBY. A mocked transport test compares the complete primary requests and electrical observations.

The shared technical checks require a usable image with the correct SHA-256, parsed provider evidence, no truncation or limit failure, and no processing error. Reference generation additionally requires a detected physical device to establish an expected configuration. Inspection permits zero detected devices so absence can be evaluated. Storage and API failures remain workflow failures. Quality warnings and optional verification failures do not invalidate usable primary evidence.

The derived view filters confirmed background labels and physical duplicates while retaining the original evidence. Identical text on distinct physical ferrules remains distinct. Unassigned electrical evidence is preserved for targeted resolution and can prevent a false Match.

## Comparison and supporting algorithms

- Physical device order, local structure and one-to-one correspondence are evaluated independently of device label and type. Global alignment runs only when local correspondence leaves unmatched devices. Assignment proposes remaining correspondences when a reliable projection exists. An unsuccessful global fit does not erase established local pairs.
- Ferrules are ordered within their physical device side. Equal, locally aligned rows take the direct path. Sequence alignment handles shifted, missing or extra positions without shifting all later comparisons. Text is compared after physical correspondence.
- The inspection worker compares primary evidence first. Spatial analysis runs when the comparison has unresolved rows, gaps or unassigned electrical evidence. Adaptive verification is limited to selected unresolved observations. Optional failures are logged and primary comparisons survive.
- Absence verification runs only for pending physically projected locations. A missing detection alone does not confirm absence. OCR normalization and comparison run on readable evidence; targeted OCR evidence can resolve uncertain text. Occlusion requires visual evidence.
- Original evidence and source-bound optional evidence are validated before optional findings affect the derived view. Historical evidence remains available for debugging.

The deterministic registry retains all 13 codes, in order

1. WRONG_DEVICE_TYPE
2. WRONG_DEVICE_LABEL
3. SWAPPED_DEVICE_LABELS
4. MISSING_DEVICE_LABEL
5. MISSING_DEVICE
6. EXTRA_DEVICE
7. WRONG_FERRULE_ID
8. SWAPPED_FERRULES
9. INCORRECT_FERRULE_POSITION
10. EXTRA_FERRULE
11. MISSING_FERRULE
12. UNREADABLE_OCR
13. OCCLUDED_FERRULE

Existing finding precedence and physical-identity deduplication remain in use. A confirmed defect takes priority over incomplete coverage. Missing objects require positive absence evidence. Swaps are established after physical correspondence.

## Coverage and results

Required electrical slots remain in coverage even when association is unresolved. Internal association rows no longer appear as electrical observations. Coverage combines photographs of the same reference and preserves conflicting readings as unresolved. Terminal visibility and relevant unassigned observations can still prevent a complete Match.

Inspection retains its three cards. Submitted records have full status fills, text, summaries and an Open link bound to the exact attempt. Results retain the filter and results cards, with expandable project, panel, vertical, device group and device records. Parent statuses reflect confirmed defects and incomplete scope, while matched siblings retain their own green status. Known uninspected scope prevents a project from being marked complete.

Observation tables show expected and observed values and the specific defect name. The results display expected, matched, confirmed-finding and unresolved counts for the vertical. Reference and inspected crops appear side by side once per image group. Selecting a row highlights its available evidence boxes. A missing box is never invented.

### Screenshots

These are actual rendered pages using an isolated synthetic database and schematic images.

![Inspection records](images/inspection-demo.png)

![Results hierarchy and electrical observations](images/inspection-results-demo.png)

## Offline recomparison

Use the batch UUID from Inspection Results. From the project directory in PowerShell

```powershell
$batch = "YOUR-BATCH-UUID"
.\.venv\Scripts\python.exe manage.py recompare_inspection $batch
.\.venv\Scripts\python.exe manage.py recompare_inspection $batch --apply
```

The first command is a dry run. The second explicitly publishes the recalculation and retains the previous report and its hash in `previous_result`. The command validates stored report, reference snapshot and crop hashes, reconstructs effective evidence and reuses valid optional evidence. It does not call ABBY. Invalid evidence is rejected or optional evidence is discarded as appropriate. No real historical batch was modified during this work.

Both commands were executed against the isolated synthetic batch. Both reported 26/26 resolved observations and one confirmed finding. The test suite also checks that a dry run preserves the original report and that publication retains it.

## Files changed

| File | Purpose |
| --- | --- |
| `webapp/services/perception.py` | Shared primary extraction and technical validation |
| `webapp/services/inspection_worker.py` | Reuse extraction and limit optional verification to unresolved scope |
| `webapp/services/comparison.py` | Remove geometry veto and technical rows, preserve affected electrical slots and use direct sequence matching where appropriate |
| `webapp/inspection_views.py` | Hierarchical status, summaries and observation counts |
| `webapp/templates/webapp/inspection.html` | Filled submitted inspection records |
| `webapp/templates/webapp/inspection_results.html` | Expandable hierarchy, electrical tables and paired images |
| `webapp/static/webapp/css/inspection.css` | Status fills, borders, responsive image layout and row styling |
| `webapp/tests/test_unified_extraction.py` | Shared request and empty-inspection regression |
| `webapp/tests/test_primary_comparison.py` | Geometry, coverage, hierarchy and optional failure regressions |
| `webapp/tests/test_electrical_evidence.py` | Update optional spatial fixture setup |
| `webapp/tests/test_inspection.py` | Update primary association expectations |
| `webapp/tests/test_reference_completion.py` | Exercise explicitly enabled optional reference verification |
| `docs/images/inspection-demo.png` and `docs/images/inspection-results-demo.png` | Synthetic rendered UI screenshots |

## Verification and limitations

- Django suite passed 91 tests. The suite includes mocked full HTTP reference-to-inspection workflows, all 13 defect categories, physical correspondence, absence safeguards, multi-image coverage, duplicate and background handling, and offline revision preservation.
- Django system check passed. The migration check reported no changes.
- Headless Chrome rendered the synthetic results at 1440 pixels and checked 1024- and 768-pixel layouts. The results contained 25 matched rows and one defect row, with both images loaded and no horizontal page overflow at the checked widths.
- Live ABBY verification was not run. No ABBY API key was configured in the local environment. Provider behavior on the reported real photographs remains unverified.
- The local database had no stored inspection evidence for the reported X1/X2 case. The screenshots and fixture results are synthetic. Recompare the selected real batch after checking its dry-run output.
- No database migrations, Git commits, pushes, branches, resets or merges were performed.
