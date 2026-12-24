# Inspection Setup implementation

## Scope and workflow

The page contains Create Project, Create Vertical, References Preparation and Submitted Verticals. The other sidebar entries are inactive. The operator supplies Admin Name as attribution. No account models, authentication middleware, login routes or ownership dependencies are installed.

Project names are whitespace-normalized and case-folded for active uniqueness. Archival preserves records and evidence. Vertical identity combines project, normalized panel ID and normalized vertical ID. Select an existing active vertical to resume preparation. A reference image can contain multiple physical devices.

Upload or capture an image, select a crop and submit it to the prepared queue. The server validates the original and integer crop bounds, retains the original bytes, and writes a lossless orientation-corrected PNG crop. Replace and Remove apply only to unsubmitted prepared images. Generate References freezes the batch and queues it for processing. Only this action starts inference. Failed images can be retried without repeating completed images. Archived projects remain in the historical filter.

Camera capture requires localhost or a secure HTTPS context and browser permission. Capture, retake, cancel and stream cleanup are supported. Actual camera hardware and permission prompts require a device check.

## Data model

| Model | Purpose |
| --- | --- |
| Project | Name, normalized active key, description, creation and archival timestamps. |
| Vertical | Project, panel ID, vertical ID, normalized identity, manual attribution, description and creation time. |
| ReferenceImage | Immutable source and crop paths and hashes, crop bounds, operator name, batch relation, annotation hash and path, primary metadata, spatial and adaptive evidence, versions, status and error. |
| ProcessingJob | Frozen vertical batch, idempotency key, status, claim token, lease and timestamps. |

The source and crop are stored privately under UUID-derived paths. Images are served through record-bound views. SHA-256 is checked before inference. The original primary evidence remains unchanged when accepted adaptive OCR is projected into the viewer and deterministic annotation.

## Shared interfaces

| Interface | Input and output |
| --- | --- |
| `projects.create_project`, `archive_project`, `active_projects` | Name and description to Project, archival transition, or active queryset. |
| `verticals.create_vertical` | Project UUID, panel, vertical, attribution and description to Vertical. |
| `references.prepare_image` | Vertical UUID, uploaded file, crop dictionary and submission UUID to stored ReferenceImage. |
| `references.freeze_batch`, `retry_job` | Vertical and request key or job ID to persistent ProcessingJob. |
| `storage.read_evidence`, `write_evidence` | Private relative path and hash or bytes to verified bytes or an immutable file. |
| `perception.generate_reference` | Crop bytes, open ABBY client and settings to validated primary metadata, spatial/adaptive evidence, JPEG annotation and review flag. |
| `perception.display_perception` | Primary metadata and validated adaptive decisions to a display projection. |
| `AdvancedInspectionEngine.inspect` | Image bytes and options to hierarchical PerceptionV2 evidence. |
| `analyze_spatial` | PerceptionV2 and source image to deterministic spatial associations. |
| `verify_existing` | Primary and spatial evidence, source image and client to integrity-bound verification evidence. |
| `ai_to_pixels`, `pixels_to_ai` | Normalized or pixel boxes and image dimensions to converted coordinates. |
| `annotate_v2` | RGB image and validated perception to an OpenCV BGR image. |

The reusable base template, sidebar, styles, camera and crop workspace, viewer, observation templates and storage services support later pages. Pixel boxes use half-open edges in `[x_min, y_min, x_max, y_max]` order. Provider normalized boxes use the reference engine's `[y_min, x_min, y_max, x_max]` convention.

## Reference extraction

The read-only reference is branch `Optimization`, commit `8dcf1800e372831ee7057d21e57632278bca14cc`. The hierarchical prompt and schema preserve separate devices and their labels and ferrules. The copied processing modules normalize and spatially sort observations, validate boxes and detect ambiguity. The existing ABBY client supplies asynchronous HTTP pooling, concurrency limits, retries, deadlines, JSON mode and token usage reporting.

Spatial association uses the reference geometry and candidate gates. Adaptive planning selects targeted regions for unresolved observations. Numbered OpenCV marks are added for spatial verification tasks when space permits. OCR-only regions remain clean. Reconciliation accepts supported findings and preserves disagreements. The original evidence and verification decisions are retained separately. Final annotations use OpenCV. No comparison verdict is produced.

The comparison and hierarchical comparison directories were reviewed for future evidence contracts. Their decision, matching and wiring workflows are deferred. Legacy authentication, ownership, approval screens, inspection queues, account commands and unrelated CLI workflows were excluded. Some older extraction helpers remain as dependencies of the reused hierarchical engine. See the file inventory for exact provenance.

## Project structure

```text
manage.py
requirements.txt
.env.example
panelsight/                 Django settings and entry points
webapp/
  models.py                 Project, vertical, evidence and job records
  setup_views.py            Setup endpoints and evidence views
  services/                 Project, vertical, storage and batch services
  management/commands/      Queue recovery and opt-in live smoke test
  templates/webapp/         Shared shell and setup components
  static/webapp/            CSS, JavaScript and ABB logo
  migrations/               Initial schema
  tests/                    Workflow, engine and restart tests
inspection_engine/          Hierarchical extraction and ABBY transport
spatial_engine/             Spatial association and evidence contracts
adaptive_verification/      Target planning and reconciliation
docs/                       Implementation and file inventory
```

## Reused algorithms and functions

| Reference component | Use |
| --- | --- |
| `AbbyClient.complete`, `build_payload`, `extract_usage` | ABBY payloads, pooled HTTP, bounded retries and reported usage. |
| `load_image`, `preprocess` | Image decoding, orientation, validation and provider encoding. |
| `hierarchical_prompt`, `hierarchical_json_schema`, `process_hierarchy` | Versioned multi-device extraction, local validation and spatial ordering. |
| `assess_device`, `assess_device_label`, `assess_ferrules` | Boundary, label, row and duplicate evidence checks. |
| `ai_to_pixels`, `pixels_to_ai`, `validate_ai_box` | Coordinate validation and conversion. |
| `analyze_spatial`, `evaluate_candidates`, `decide` | Geometry-based association with uncertainty preserved. |
| `build_plan`, `render_roi`, `execute_plan`, `reconcile` | Bounded targeted verification and evidence reconciliation. |
| `annotate_v2`, `draw_box` | Deterministic OpenCV overlays. |
| `mark_localization_targets` | Added numbered marks for selected spatial verification regions. |

The prior project creation, crop and camera patterns were adapted to the four-model workflow. Session ownership, per-device approval, separate crop confirmation, legacy draft publication, account management and comparison verdicts were removed from the setup path.

## Testing and limitations

The Django suite covers project normalization and archival, vertical identity, dropdowns, CSRF, image validation, pixel-accurate crop persistence, replacement and removal, frozen batches, no inference during preparation, payload validation, multiple devices, annotations, targeted OCR, numbered marks, rate limits, concurrency and partial retry. Browser checks used an isolated SQLite database and synthetic image. They exercised creation, crop selection, preparation, opening a mocked generated reference, device expansion, zoom, crop view and highlighting.

Live ABBY behavior and real camera capture remain unverified. Strict schema, reasoning effort, implicit caching and actual OCR accuracy require a gateway and representative-image test. The default worker is a local daemon thread with a database lease. An interrupted in-flight request may be repeated after the lease expires. SQLite is intended for local development. Evidence needing review remains failed and can be retried or replaced with a new preparation batch.

## Verification results

Django system checks and migrations passed. The migration drift check found no changes. All 12 automated tests passed, including a separate-process persistence check. JavaScript syntax checks passed. Browser checks used synthetic images and mocked generated evidence. No live ABBY request was made.

## Page 2 readiness

Ready for review of the shared shell, project/vertical identity, image evidence storage, hierarchical schema, spatial association, adaptive verification and bounded ABBY client. Page 2 can consume validated primary metadata and separate verification evidence. Deterministic reference-to-inspection comparison, inspection capture, result verdicts, history pages and access control remain deferred. Validate live ABBY and representative images before relying on the output operationally.

