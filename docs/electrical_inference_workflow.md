# Electrical inference and inspection workflow

## Root causes

The Setup retry listener is delegated to document. Its shared submit helper previously read event.currentTarget, which is document in that listener. Passing it to FormData caused the HTMLFormElement exception. The handler now receives the actual submitted form and validates its type.

Reference generation previously rejected any unassigned observation and several review flags on the original perception. That rejected background labels and duplicates even when the electrical configuration was valid, and ignored accepted adaptive evidence. The worker then marked the reference failed. This is a code-confirmed failure path. A specific failing provider response was not available to establish the cause of every reported failure.

## Changes

The common hierarchical prompt is now version 5. Both workflows use the same physical-device inventory, attached-label rules and connected-ferrule rules. Device name and profile never determine observed type or count. VMR is an explicit type using the existing spatial defaults. The existing response structure gained a label-surface field and an optional full device alternative in unassigned.

The parser records explicit background and uncertain surface assessments in existing issue evidence. Only explicitly identified background labels are excluded. An overlapping box or identical text cannot establish attachment. An uncertain label remains unresolved. A label on the wall cannot replace a device-mounted label or establish a physical device.

The existing derived perception view excludes confirmed duplicates and background labels while retaining the original provider evidence. Exact coincident compatible observations can be collapsed when ownership does not conflict. A visual duplicate decision must be accepted and supported by overlapping physical evidence. Equal text on different physical ferrules remains separate. Unassigned electrical observations are retained. Existing spatial evidence and bounded adaptive association can resolve ferrules; geometry alone does not establish an initially unassigned wire connection. A full device returned in unassigned passes through the same device parser as other devices.

Reference eligibility now validates the effective configuration, including physical structure, attached readable labels, supported ferrule associations and row coverage. Invalid, truncated or structurally incomplete responses still fail. Material unresolved evidence prevents approval. Inspection uses the same effective view and the existing 13 defect rules. Unassociated electrical evidence in an expected region prevents a missing-ferrule or missing-label request until association is resolved. Confirmed defects retain priority.

The Setup form helper captures the submitted form and submitter, respects action and method, retains CSRF handling, blocks duplicate in-flight submissions and restores button state after failure. Dynamically inserted retry forms remain supported.

## Files

- inspection_engine/prompts.py, v2_processing.py and v2_schemas.py update the common prompt, parse surface evidence and recognize full devices returned as unassigned.
- inspection_engine/v2_devices.py, v2_labels.py and spatial_engine/device_regions.py recognize VMR using existing geometry handling.
- inspection_engine/issue_policy.py identifies explicitly marked background labels and physically coincident duplicates.
- adaptive_verification/planner.py avoids redundant work and requests bounded association verification for relevant unassigned ferrules.
- webapp/services/perception.py builds the effective view and validates reference eligibility. Original evidence remains stored.
- webapp/services/comparison.py and evidence_comparison.py share supported-association checks and reject invalid evidence or unsupported absence claims.
- webapp/setup_views.py displays the same effective evidence. webapp/static/webapp/js/setup.js fixes direct and delegated form submission.
- webapp/tests/test_electrical_evidence.py, test_electrical_workflow.py, test_browser_forms.py and browser/setup_forms.html add regression and workflow coverage.

## Verification

The full Django suite passed 63 tests, and system and migration checks passed. A Chromium browser test exercised the real Setup script with direct and dynamically inserted forms, CSRF, failed request recovery, submitter values and duplicate prevention. The browser test is skipped when a supported local Chromium installation is unavailable.

The electrical tests use mocked ABBY transport and synthetic observations. They exercise identical and different wall labels, overlap, missing and wrong attached labels, missing physical devices, duplicates, unassigned expected and extra ferrules, unresolved evidence, an unassigned extra physical device and VMRs. Existing comparison tests cover all 13 defect categories, swaps, photographic variation and incomplete coverage. The HTTP workflow test creates a project and vertical, generates two references, submits two inspection images and checks the bound reference snapshots and Results page.

No live ABBY call was made. The local configuration has no API key. Actual visual classification and live provider behavior remain unverified. No database migration, historical result rewrite or reference regeneration was performed.

## Manual verification

1. Configure the existing ABBY credentials locally using the documented environment settings.
2. Start Django with `.\.venv\Scripts\python.exe manage.py runserver`.
3. Create a test project and vertical, prepare crops containing attached labels and visible wall markers, and generate references.
4. Check the completed reference observations. Retry a failed batch from the dynamically loaded vertical details if needed.
5. Start an inspection for the same project and vertical, prepare the corresponding device groups, submit Inspect and open Results.
6. Check attached label and ferrule rows, side-by-side images, and confirmed findings. Verify a genuinely uncertain connection remains incomplete. Use a separately authorized test crop to check an actual missing or wrong label.

## Limitations

The provider must correctly recognize physical attachment and visible connections. Legacy responses without a surface assessment cannot reliably distinguish a wall label from a device label from OCR or box overlap alone. Such records are left unchanged and may require deliberate regeneration. Unresolved device types outside the supported enum remain incomplete. No new model, reconciliation service, migration or UI redesign was introduced.
