# Synthetic archive inventory

The sample contains fabricated test evidence, one archived project and three submitted attempts.

ZIP integrity, JSON and JSONL parsing, image dimensions and formats, image joins, manifest hashes and stored comparison finding counts were verified.
The manifest excludes its own hash.

## Record counts

- images - 9
- devices - 12
- observations - 92
- connections - 80
- comparison_pairs - 78
- defects - 1
- inspection_results - 3
- annotation_status - 4

## Files

| Relative path | Bytes |
| --- | ---: |
| `README.md` | 2618 |
| `dataset/annotation_status.jsonl` | 4177 |
| `dataset/comparison_pairs.jsonl` | 121747 |
| `dataset/connections.jsonl` | 104812 |
| `dataset/defects.jsonl` | 3540 |
| `dataset/devices.jsonl` | 16170 |
| `dataset/images.jsonl` | 12581 |
| `dataset/inspection_results.jsonl` | 5646 |
| `dataset/observations.jsonl` | 144399 |
| `dataset/schema/coordinate_conventions.json` | 730 |
| `dataset/schema/defect_classes.json` | 3264 |
| `dataset/schema/object_classes.json` | 472 |
| `manifest.json` | 13572 |
| `project.json` | 278 |
| `reports/dataset_summary.json` | 866 |
| `reports/defect_records.csv` | 368 |
| `reports/inspection_history.csv` | 830 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/golden_references/PNL-01/reference_set_fd2881b0-ac75-4ad4-9ad0-411bb0b5a4f6/Terminal_Block/reference_01980ad8-39f8-4858-8715-e2621ea37912_01c64374-6870-5c68-a05a-972d9bd061e1/annotated.jpg` | 368623 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/golden_references/PNL-01/reference_set_fd2881b0-ac75-4ad4-9ad0-411bb0b5a4f6/Terminal_Block/reference_01980ad8-39f8-4858-8715-e2621ea37912_01c64374-6870-5c68-a05a-972d9bd061e1/effective_configuration.json` | 27126 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/golden_references/PNL-01/reference_set_fd2881b0-ac75-4ad4-9ad0-411bb0b5a4f6/Terminal_Block/reference_01980ad8-39f8-4858-8715-e2621ea37912_01c64374-6870-5c68-a05a-972d9bd061e1/metadata.json` | 29393 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/golden_references/PNL-01/reference_set_fd2881b0-ac75-4ad4-9ad0-411bb0b5a4f6/Terminal_Block/reference_01980ad8-39f8-4858-8715-e2621ea37912_01c64374-6870-5c68-a05a-972d9bd061e1/original.png` | 1622702 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/golden_references/PNL-01/reference_set_fd2881b0-ac75-4ad4-9ad0-411bb0b5a4f6/Terminal_Block/reference_01980ad8-39f8-4858-8715-e2621ea37912_01c64374-6870-5c68-a05a-972d9bd061e1/verification.json` | 3 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/inspections/PNL-02/attempt_150bfc81-8b01-45e7-a1b7-28cd182713da/Terminal_Block/image_b4595cbd-aeb6-4134-acd3-34d378bfdf18/effective_configuration.json` | 27126 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/inspections/PNL-02/attempt_150bfc81-8b01-45e7-a1b7-28cd182713da/Terminal_Block/image_b4595cbd-aeb6-4134-acd3-34d378bfdf18/evidence.json` | 45469 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/inspections/PNL-02/attempt_150bfc81-8b01-45e7-a1b7-28cd182713da/artifact_mapping.json` | 1066 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/inspections/PNL-02/attempt_150bfc81-8b01-45e7-a1b7-28cd182713da/comparison.json` | 16900 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/inspections/PNL-02/attempt_150bfc81-8b01-45e7-a1b7-28cd182713da/defects.json` | 3 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/inspections/PNL-02/attempt_150bfc81-8b01-45e7-a1b7-28cd182713da/inspection.json` | 2068 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/inspections/PNL-02/attempt_150bfc81-8b01-45e7-a1b7-28cd182713da/reference_snapshot.json` | 34772 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/inspections/PNL-02/attempt_acfdd286-3e6f-45f7-9623-2e31c89cc78c/Terminal_Block/image_62c60a79-c289-4353-b8b9-337fd08c3b5b/effective_configuration.json` | 27126 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/inspections/PNL-02/attempt_acfdd286-3e6f-45f7-9623-2e31c89cc78c/Terminal_Block/image_62c60a79-c289-4353-b8b9-337fd08c3b5b/evidence.json` | 46495 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/inspections/PNL-02/attempt_acfdd286-3e6f-45f7-9623-2e31c89cc78c/artifact_mapping.json` | 1066 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/inspections/PNL-02/attempt_acfdd286-3e6f-45f7-9623-2e31c89cc78c/comparison.json` | 18968 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/inspections/PNL-02/attempt_acfdd286-3e6f-45f7-9623-2e31c89cc78c/defects.json` | 803 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/inspections/PNL-02/attempt_acfdd286-3e6f-45f7-9623-2e31c89cc78c/inspection.json` | 2115 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/inspections/PNL-02/attempt_acfdd286-3e6f-45f7-9623-2e31c89cc78c/reference_snapshot.json` | 34772 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/inspections/PNL-02/attempt_ef9d0151-a647-4ab9-bfd2-181dd3a40ea7/Terminal_Block/image_48ee36e1-ae7e-47e9-837f-90272794b31a/effective_configuration.json` | 27121 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/inspections/PNL-02/attempt_ef9d0151-a647-4ab9-bfd2-181dd3a40ea7/Terminal_Block/image_48ee36e1-ae7e-47e9-837f-90272794b31a/evidence.json` | 45711 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/inspections/PNL-02/attempt_ef9d0151-a647-4ab9-bfd2-181dd3a40ea7/artifact_mapping.json` | 1066 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/inspections/PNL-02/attempt_ef9d0151-a647-4ab9-bfd2-181dd3a40ea7/comparison.json` | 17324 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/inspections/PNL-02/attempt_ef9d0151-a647-4ab9-bfd2-181dd3a40ea7/defects.json` | 3 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/inspections/PNL-02/attempt_ef9d0151-a647-4ab9-bfd2-181dd3a40ea7/inspection.json` | 2065 |
| `verticals/V-01_578b5ea7-a41d-4fec-ba39-9a172271e6ca/inspections/PNL-02/attempt_ef9d0151-a647-4ab9-bfd2-181dd3a40ea7/reference_snapshot.json` | 34772 |
