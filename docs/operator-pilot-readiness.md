# Operator experience and pilot validation

## A. Implementation summary

PanelSight now shares a bounded image workspace across cropping, reference evidence, prepared previews and inspection comparisons. Operators can fit, zoom, pan and expand images. Crops remain in orientation-corrected source pixels. Evidence selection focuses the stored coordinates independently on each image.

The interaction layer adds request locking, actionable errors, draft navigation warnings, temporary success notices and non-overlapping status polling. The existing Django views and inspection workflows remain in use.

## B. Phase status

| Phase | Status | Notes |
| --- | --- | --- |
| 1. Universal Image Workspace | Completed | Shared fit, zoom, pan, crop handles, keyboard crop adjustment and expandable views. |
| 2. Inspection Evidence Optimization | Completed | Independent source mapping, selected evidence focus and comparison expansion. Position synchronization uses corresponding stored boxes when available. |
| 3. UI/UX Consistency | Completed | Targeted responsive styling, restrained status treatment, focus and validation feedback. Existing page structure retained. |
| 4. Interaction Reliability | Completed | Request locks, draft warnings, targeted polling, camera lifecycle guards and export feedback. |
| 5. Pilot Validation | Partially completed | Automated and simulated viewport tests and LAN smoke tests completed. Physical device and live ABBY validation remain outstanding. |

## C. Problems and verification

| Problem and cause | Resolution | Verification |
| --- | --- | --- |
| Width-only sizing made tall images extend the page | Fit against both viewport dimensions inside a bounded workspace | Synthetic portrait, landscape, square, tall, wide, small and large images in Edge |
| Crop coordinates depended on display sizing | Map pointer positions through the displayed layer into source pixels; preserve the crop during view changes | Eight handles, movement, reset, zoom, pan, fit, resize, expansion and EXIF rotation in Edge |
| Evidence zoom enlarged the page and highlights could be off screen | Layer overlays on the image and focus selected stored boxes | Reference switching and two differently sized comparison images in Edge |
| Polling could replace active work | Update status text in place and require explicit reopening for refreshed details | Browser polling with an active draft |
| Repeated requests and ambiguous failures were difficult to interpret | Lock submissions while pending, retain request keys, report uncertain outcomes and warn before discarding drafts | Existing browser form tests and synthetic workflow regression tests |
| Camera responses could arrive after closing or switching | Ignore stale streams and release tracks and object URLs | Code review and existing upload regression tests; physical camera testing remains manual |
| Export button stayed disabled after download | Show progress, restore controls and report download failures | Existing export regression tests; physical download validation remains manual |

## D. Files

Created:

- webapp/static/webapp/js/workspace.js — shared image viewport, controls and expansion.
- webapp/static/webapp/js/interaction.js — request handling, navigation guards, polling and export feedback.
- webapp/tests/test_browser_workspace.py — headless browser test runner.
- webapp/tests/browser/workspace.html — synthetic crop, evidence, draft and polling tests.
- webapp/tests/browser/workspace_layout.html — responsive layout fixture.
- docs/operator-pilot-readiness.md — this report.

Modified:

- webapp/templates/webapp/base.html — load shared scripts.
- webapp/templates/webapp/setup/reference_detail.html — use shared viewing controls.
- webapp/templates/webapp/inspection_results.html — group comparison panes for expansion.
- webapp/templates/webapp/inspection.html — identify the start form for confirmation.
- webapp/templates/webapp/inspection_history.html — remove the old permanently disabled export handler.
- webapp/static/webapp/css/inspection.css — bounded viewports, responsive controls, status and focus styling.
- webapp/static/webapp/js/crop.js — source-coordinate cropping and camera lifecycle handling.
- webapp/static/webapp/js/viewer.js — shared evidence rendering and observation focus.
- webapp/static/webapp/js/setup.js — guarded submissions and targeted job updates.
- webapp/static/webapp/js/inspection.js — guarded inspection actions and targeted status updates.
- webapp/tests/test_browser_forms.py — load shared interaction code and prefer the available Edge browser after repeated Chrome timeouts.
- webapp/tests/browser/setup_forms.html — exercise the shared interaction code.

No files were removed.

## E. Visible changes

- Inspection Setup — fitted crop preview, compact controls, expandable reference and prepared-image views, and clearer request feedback.
- Inspection — the same crop controls and draft protections, with status updates that leave the page in place.
- Inspection Results — paired bounded images, expanded comparison, selected observation highlighting and restrained result colors. Narrow screens stack the images.
- Inspection History — existing navigation and export remain, with download progress and reusable controls. Open a historical inspection to inspect its evidence.

## F. Internal behavior

The viewport tracks zoom and a normalized view center independently of the crop rectangle. Pointer positions are mapped through the displayed image bounds into original oriented pixels. The preview bitmap is bounded for display while the original upload remains the source for the existing server crop and inference pipeline.

Evidence marks use the dimensions of their own image. Paired stored observation boxes allow local pan synchronization. Without corresponding boxes, zoom is shared and positions remain independent. No registration is inferred from equal dimensions.

Form requests retain existing keys and prevent overlapping submissions. Polling waits for each cycle to finish and pauses in hidden tabs. Camera generations prevent stale streams from taking ownership after a switch or close. Responsive styles bound image height and allow normal form scrolling.

The interaction patterns were informed by [CVAT controls](https://docs.cvat.ai/docs/annotation/annotation-editor/controls-sidebar/), [Label Studio image controls](https://labelstud.io/tags/image) and [FiftyOne image visualization](https://docs.voxel51.com/user_guide/app.html). No reference application was installed.

## G. Testing

- Baseline — 102 tests, 101 passed and one Chrome headless timeout. The timeout reproduced in a focused rerun.
- Final — 103 tests passed with Edge headless available. Two browser tests cover the form handlers and image workspace.
- Browser validation — synthetic pointer and keyboard-capable controls, crop handles, source mapping, image shapes, EXIF orientation, expansion, evidence selection, draft guards and polling. Layouts were simulated in browser frames at 1366×768, 1920×1080, 1024×768, 768×1024 and 390×844.
- Django system checks, migration consistency and migration-state checks passed. No migrations were created.
- LAN smoke test — batch launched from a different working directory using a temporary database. All four pages and static workspace code returned HTTP 200 via the laptop LAN address. Synthetic project, vertical and image upload succeeded and the stored crop returned HTTP 200.
- Existing synthetic and mocked tests cover inspection, comparison, history and dataset export. No live ABBY calls were authorized or made.
- Physical touch gestures, real cameras, iPad Safari, Android Chrome, corporate Wi-Fi and smartphone hotspot remain untested.

## H. Preservation

ABB branding, sidebar, page names, existing forms and fields, business logic, inspection and comparison engines, defect rules, ABBY integration, database schema, records, dataset export and LAN batch startup remain in place. UI styling and image presentation changed where described. Testing used temporary data.

## I. Remaining limitations

The prototype still has no authentication or RBAC. HTTP LAN traffic is unencrypted, and network isolation or firewall policy can prevent access. Use only on an authorized trusted network. Browser camera streaming requires a secure context, so HTTP LAN pages retain the native image-picker fallback. Browser decoding support varies by image format and device. Large ZIP downloads are buffered in browser memory for feedback. A network failure after a non-idempotent operation requires checking the record before retrying.

## J. Manual pilot checklist

1. Double-click Start PanelSight LAN.bat on the host. Open the local URL and a reachable LAN URL.
2. On the tablet, check portrait and landscape layouts. Fit, zoom, pan, expand and close a tall and wide image.
3. Create a test project and vertical. Upload and take a photo, resize all crop handles, move the selection, fit and reset. Submit and generate a reference with authorized ABBY access.
4. Open the submitted vertical, switch original and annotated crops, and select device and ferrule observations.
5. Start an inspection, select the vertical and device, prepare a crop and inspect. Confirm status updates do not interrupt another draft.
6. Filter results, expand the hierarchy, select observations with and without evidence, and verify both images. Open history and download the project ZIP.
7. Test a disconnected network, a failed request and repeated clicks using test records. Check feedback and confirm record counts before retrying.
8. Repeat on approved corporate Wi-Fi and an authorized smartphone hotspot. Check firewall rules, peer isolation and ABBY connectivity with IT.
