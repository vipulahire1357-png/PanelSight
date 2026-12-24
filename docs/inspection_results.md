# Inspection and Inspection Results

## Workflow

Open Inspection Setup to generate Golden References. When completed sets conflict for a project and normalized vertical ID, select the canonical set under Submitted Verticals using **Use Reference Set**. A set is one completed generation job. Its source panel remains provenance only.

Open Inspection, enter the actual panel ID and inspector name, then start a session. Choose a vertical and reference image by Device Name. Upload or capture, crop and submit any number of images. Replace or remove prepared images as needed. **Inspect** freezes the images and reference snapshot, queues ABBY processing, and runs comparison automatically. Start, upload and crop make no ABBY requests.

Open a submitted record to see the exact batch in Inspection Results. Filters use submitted records, including archived projects. Expand records and select an observation to highlight its evidence. Earlier attempts and their reference snapshots remain available.

## Reuse and adaptations

The existing Django shell, CSS, project and vertical records, reference preparation, crop and camera JavaScript, evidence storage and hashes, ABBY client, `AdvancedInspectionEngine.inspect`, `analyze_spatial` and `verify_existing` are reused. The existing viewer's coordinate overlay pattern is used for deterministic side-by-side evidence.

The previous repository's Optimization branch supplied the similarity alignment, assignment, sequence and OCR normalization algorithms and the targeted absence verifier. These were adapted to the current PerceptionV2 evidence. The comparison service provides physical correspondence, terminal comparisons and a central finding registry. The worker consolidates repeated findings and holds conflicting photographic readings as incomplete. Aggregation uses current attempts for each known panel and vertical, while retaining earlier results. No legacy authentication, approval or history workflow was imported.

## Authorized findings

| Code | Evidence required |
| --- | --- |
| WRONG_DEVICE_TYPE | Reliably corresponding device has a different observed type |
| WRONG_DEVICE_LABEL | Readable label differs on the corresponding device |
| SWAPPED_DEVICE_LABELS | Two corresponding devices have reciprocal unique labels |
| MISSING_DEVICE_LABEL | A visible expected label region is verified empty |
| MISSING_DEVICE | A reliably projected device region is verified empty |
| EXTRA_DEVICE | An additional visible device lies within supported reference coverage |
| WRONG_FERRULE_ID | Associated readable ferrule ID differs |
| SWAPPED_FERRULES | Two physical terminal slots have reciprocal IDs |
| INCORRECT_FERRULE_POSITION | A uniquely identified ferrule is observed at another slot and its source region is verified empty |
| EXTRA_FERRULE | An additional associated ferrule is observed on a verified side |
| MISSING_FERRULE | A fully visible expected terminal region is verified empty |
| UNREADABLE_OCR | A visible ferrule's OCR remains unreadable after targeted verification |
| OCCLUDED_FERRULE | An observed ferrule is explicitly obstructed |

Only these codes contribute findings. Alignment failure, ambiguous correspondence, invalid inference, incomplete coverage and unsuccessful absence checks cannot independently produce defects. Confusable OCR characters remain distinct and ambiguous comparisons remain incomplete. Swaps take precedence over individual ID mismatches. Missing devices do not cascade into label and ferrule findings. An incomplete batch cannot receive MATCH. A confirmed finding produces DEFECT even if other coverage remains incomplete.

## Files

New application files include `webapp/inspection_models.py`, `webapp/inspection_views.py`, `webapp/services/{inspection,inspection_worker,comparison,alignment,assignment,sequence,text}.py`, `adaptive_verification/absence.py`, `webapp/templates/webapp/{inspection,inspection_results,inspection_error}.html`, `webapp/static/webapp/{js/inspection.js,css/inspection.css}`, `webapp/management/commands/process_inspection_queue.py` and `webapp/tests/test_inspection.py`.

Modified files include `webapp/models.py`, `webapp/setup_views.py`, `webapp/urls.py`, `webapp/templates/webapp/{base,inspection_setup}.html` and `webapp/static/webapp/js/setup.js`. The Setup change adds optional canonical reference selection for conflicts.

## Migrations

Additive migrations 0002–0004 create inspection sessions, batches, images and comparisons, constrain one prepared batch per session and reference vertical, and add the project reference-choice map. Existing projects, verticals, reference images and jobs are retained. Submitted snapshots retain reference metadata, image paths and hashes. Evidence files remain under the existing private media root.

## Validation and limitations

The full suite passed 33 tests with 0 failures and 0 skips. Django checks and migration consistency checks passed, and migrations 0002–0004 were applied locally. Run `python manage.py test` to repeat the suite. Tests use synthetic images and mocked ABBY responses. They exercise the 13 classifications, positive and failed absence verification, spatial conflicts, sequence preservation, repeated photographs, geometry variation, preparation isolation, reference choice, exact navigation, failure and retry, and Setup regressions.

No live ABBY request was made. Real panel accuracy, camera permissions on the target tablet and corporate gateway behavior remain unverified. Geometry uses bounded similarity and device-relative matching, so strong perspective changes or ambiguous repetitive layouts may require additional photographs. Cross-reference overlap cannot always be established from separate reference crops. Project status covers known panels and verticals in the local records; the application has no independent manufactured-panel inventory.

## Start and smoke test

From PowerShell in the project directory

```powershell
Set-Location D:\ABB\PanelSight
# Set ABBY_API_KEY privately in the existing .env file.
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py test
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

Open http://127.0.0.1:8000/. Keep the prototype on loopback. Camera capture requires localhost or HTTPS. Use the existing ABBY settings and leave TLS verification enabled.

For a controlled live smoke test, obtain authorization for the image and then run

```powershell
.\.venv\Scripts\python.exe manage.py abby_smoke_test --allow-live --image C:\path\to\authorized-crop.png
```

For the full live workflow, generate a reference and submit an authorized inspection crop through the pages. Inspect explicitly sends the submitted images to ABBY. After a restart, pending work resumes when its status is polled, or run `manage.py process_inspection_queue` once. An interrupted request may be repeated if its result was not saved.


