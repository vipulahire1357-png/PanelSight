# Inspection History and project dataset export

## Implementation

Inspection History is available from the sidebar. The first card selects an active or archived project by UUID and displays its creation date. When two options share a name, status and date, their UUIDs distinguish them. The second card shows project dates, counts from stored records and all submitted attempts, newest first. Drafts are excluded. Current and previous attempts are distinguished by normalized panel and vertical identity. Open links to the existing Inspection Results page with the exact batch ID.

The Download Project ZIP action generates an archive for the selected project using stored evidence. It does not run ABBY, inference or electrical comparison. It validates file ownership and hashes, streams image bytes into a ZIP64-capable temporary archive, and serves the result using Django FileResponse. The response closes the temporary archive. Missing optional evidence is recorded in the manifest. Required evidence or integrity failures stop the export and display an error.

## Files

- webapp/history_views.py — history retrieval and download views.
- webapp/services/project_export.py — archive generation, indexing, validation and sanitization.
- webapp/templates/webapp/inspection_history.html — two-card history page.
- webapp/urls.py and webapp/templates/webapp/base.html — routes and sidebar link.
- webapp/tests/history_fixtures.py and webapp/tests/test_history_export.py — synthetic evidence and regression tests.
- docs/samples/ — synthetic ZIP, verified inventory and page screenshot.

No database migrations were added. No login, authentication, session management, user management, role-based access control, permissions or deployment settings were added or modified. The inspection and comparison engines are unchanged.

## Archive layout

The archive root is PanelSight_PROJECT/. Vertical, panel, reference and attempt names use stored identifiers. File extensions follow the actual image format. Identical image bytes share an archive path, with separate indexed source identities.

~~~text
PanelSight_PROJECT/
  README.md
  project.json
  manifest.json
  verticals/<vertical>_<uuid>/
    golden_references/<panel>/reference_set_<job>/
      <device_group>/reference_<id>_<version>/
        original.<ext>
        crop.png
        annotated.<ext>                 when available
        metadata.json
        verification.json
        effective_configuration.json
    inspections/<panel>/attempt_<id>/
      inspection.json
      reference_snapshot.json
      comparison.json
      defects.json
      artifact_mapping.json
      <device_group>/image_<id>/
        original.<ext>
        crop.png
        evidence.json
        effective_configuration.json
  dataset/schema/
    object_classes.json
    defect_classes.json
    coordinate_conventions.json
  dataset/
    images.jsonl
    devices.jsonl
    observations.jsonl
    connections.jsonl
    comparison_pairs.jsonl
    defects.jsonl
    inspection_results.jsonl
    annotation_status.jsonl
  reports/
    inspection_history.csv
    defect_records.csv
    dataset_summary.json
~~~

Content deduplication can place the bytes for an image at another indexed path. Resolve the path through images.jsonl. The manifest inventories exported bytes and excludes itself. It includes counts, reference mappings, versions, unavailable artifacts and limitations.

## Dataset schemas

All JSONL files are UTF-8 with one JSON object per line. IDs are stable within the project and paths are relative to the archive root.

| Index | Contents |
| --- | --- |
| images | Artifact and capture identity, source, parent, relative path, format, dimensions, SHA-256, crop metadata and provenance. Annotated images are for visualization. |
| devices | Physical device observations, type, label text, box, label observation ID and visibility evidence. |
| observations | Device labels and ferrules with parent identity, OCR status and text, boxes, side, position and association evidence. |
| connections | Stored ferrule-to-device associations, including uncertain associations and verification status. |
| comparison_pairs | Expected and observed objects, values, positions, boxes, outcome, limitations and defect event IDs. |
| defects | One event per stored consolidated finding, with class, participants, supporting images and available absence regions. |
| inspection_results | One record per submitted attempt, with dates, status, verdict, reference snapshot hash, revision, counts and associated IDs. |
| annotation_status | Machine provenance, verification status, limitations and suggested preprocessing eligibility. |

Object classes are electrical device, device identification label and ferrule. Device type remains a structured field using the existing supported types. Text such as X1 is OCR data. Pixel boxes use top-left, half-open xyxy coordinates in the orientation-corrected crop. Normalized boxes use yxyx on a 0–1000 scale. Original encoded dimensions, crop rectangles and EXIF orientation are recorded where available. No segmentation masks are generated.

## Permanent defect classes

| ID | Code | Level |
| ---: | --- | --- |
| 1 | WRONG_DEVICE_TYPE | Device |
| 2 | WRONG_DEVICE_LABEL | Device |
| 3 | SWAPPED_DEVICE_LABELS | Device |
| 4 | MISSING_DEVICE_LABEL | Device |
| 5 | MISSING_DEVICE | Device |
| 6 | EXTRA_DEVICE | Device |
| 7 | WRONG_FERRULE_ID | Ferrule |
| 8 | SWAPPED_FERRULES | Ferrule |
| 9 | INCORRECT_FERRULE_POSITION | Ferrule |
| 10 | EXTRA_FERRULE | Ferrule |
| 11 | MISSING_FERRULE | Ferrule |
| 12 | UNREADABLE_OCR | Ferrule |
| 13 | OCCLUDED_FERRULE | Ferrule |

Match and Incomplete remain outcomes. Missing objects have null observed counterparts and no invented observed box. Extras have null expected counterparts. Swaps retain participating pairs in one event. Unreadable or occluded physical ferrules retain their recorded status without invented text or masks. Multiple supporting views remain attached to one finding.

## Historical references

Each attempt retains its stored reference snapshot. Reference identity, generation job, snapshot hash, image hashes, metadata, verification and version information are exported. The archive maps snapshot versions to image IDs and shares identical bytes. The comparison JSON retains stored previous revisions and their hashes. The JSONL comparison and defect indexes describe the latest stored revision for each attempt.

Metadata copies are sanitized for credentials and server paths. Stored hashes refer to original evidence, while manifest hashes describe exported bytes. Original database records and evidence files remain unchanged.

## Preprocessing guidance

Validate the manifest and joins before conversion to COCO, YOLO, OCR or relationship formats. Review machine annotations and evidence limitations before training. Incomplete observations are not negative labels. Completed references are not automatically human-verified. Group related captures, physical panels, reference families and duplicate hashes when splitting datasets to prevent leakage. The exporter creates no splits or training pipelines.

## Regression results

The full Django suite passed 98 tests, including seven history/export tests. The existing inspection, reference, comparison and recomparison tests ran with their test fixtures and mocked provider transport. Django system checks passed and the migration check reported no changes.

## Verification and limitations

The synthetic archive and screenshot are in [docs/samples](samples/). The [inventory](samples/synthetic-inventory.md) lists actual files and sizes. The sample uses fabricated test evidence and includes a match, a swapped-label defect and an incomplete attempt. ZIP integrity, JSON and JSONL parsing, image dimensions and formats, image joins, manifest hashes and agreement with stored finding counts were checked.

Export is synchronous and needs temporary disk space. Machine annotations require review. Optional artifacts may be unavailable and are listed in the manifest. Historical revisions are preserved in comparison JSON and the latest revision is indexed in JSONL. Inspector names appear in the history CSV and inspection JSON and are omitted from the training indexes.
