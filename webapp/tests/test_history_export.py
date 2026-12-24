import hashlib
import io
import json
import tempfile
import uuid
import zipfile
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse

from webapp.inspection_models import InspectionBatch, InspectionComparison, InspectionImage
from webapp.models import Project, ReferenceImage
from webapp.services import projects, verticals
from webapp.services.project_export import CLASSES, ExportError, clean, csv_cell, export_project, safe_part
from .history_fixtures import create_reference, submit_attempt


class HistoryExportTests(TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=self.temp.name))
        self.project = projects.create_project("Synthetic", "Example project")
        self.vertical = verticals.create_vertical(self.project.id, "PNL-01", "V-01", "Synthetic admin")
        self.ref = create_reference(self.project, self.vertical)

    def archive(self):
        with export_project(self.project) as stream:
            data = stream.read()
        return zipfile.ZipFile(io.BytesIO(data))

    def test_history_selection_and_exact_navigation(self):
        old = submit_attempt(self.project, self.ref)
        new = submit_attempt(self.project, self.ref, mode="defect")
        draft = InspectionBatch.objects.create(session=old.session, reference_vertical=self.vertical)
        projects.archive_project(self.project)
        active = projects.create_project("Synthetic")
        page = self.client.get(reverse("inspection-history"), {"project": self.project.id})
        self.assertContains(page, f'value="{active.id}"')
        self.assertContains(page, f'value="{self.project.id}"')
        self.assertContains(page, "Created " + self.project.created_at.strftime("%d %b %Y"))
        self.assertEqual(page.context["info"]["panels"], 1)
        self.assertEqual(page.context["info"]["attempts"], 2)
        self.assertEqual(page.context["info"]["images"], 2)
        rows = page.context["info"]["rows"]
        self.assertEqual([r["batch"].id for r in rows], [new.id, old.id])
        self.assertEqual([r["current"] for r in rows], [True, False])
        for row in rows:
            result = self.client.get(row["url"])
            self.assertEqual(result.status_code, 200)
            self.assertIn(str(row["batch"].id), row["url"])
            selected = [r["batch"].id for g in result.context["groups"] for p in g["panels"] for r in p["rows"]]
            self.assertEqual(selected, [row["batch"].id])
        self.assertNotIn(str(draft.id), str(rows))
        empty = self.client.get(reverse("inspection-history"), {"project": active.id})
        self.assertContains(empty, "No submitted inspections")
        self.assertEqual(self.client.get(reverse("inspection-history"), {"project":"bad"}).status_code, 404)

    def test_archive_integrity_provenance_and_read_only(self):
        first = submit_attempt(self.project, self.ref)
        second = submit_attempt(self.project, self.ref, mode="defect", image_count=2)
        submit_attempt(self.project, self.ref, mode="incomplete")
        InspectionBatch.objects.create(session=first.session, reference_vertical=self.vertical)
        other = projects.create_project("Other")
        ov = verticals.create_vertical(other.id, "OTHER", "V-99", "Admin")
        other_ref = create_reference(other, ov)
        before = list(InspectionComparison.objects.order_by("pk").values())
        images_before = list(InspectionImage.objects.order_by("id").values())
        with patch("webapp.services.comparison.compare_image", side_effect=AssertionError("comparison")), \
             patch("webapp.services.inspection_worker.open_client", side_effect=AssertionError("network")):
            with self.archive() as archive:
                self.assertIsNone(archive.testzip())
                root = "PanelSight_PROJECT/"
                manifest = json.loads(archive.read(root + "manifest.json"))
                for item in manifest["inventory"]:
                    data = archive.read(root + item["path"])
                    self.assertEqual(len(data), item["size"])
                    self.assertEqual(hashlib.sha256(data).hexdigest(), item["sha256"])
                for name in archive.namelist():
                    if name.endswith(".json"):
                        json.loads(archive.read(name))
                    if name.endswith(".jsonl"):
                        for line in archive.read(name).splitlines():
                            json.loads(line)
                def records(name):
                    return [json.loads(line) for line in archive.read(root + "dataset/" + name + ".jsonl").splitlines()]
                images = records("images")
                for image in images:
                    self.assertIn(root + image["path"], archive.namelist())
                    self.assertEqual(hashlib.sha256(archive.read(root + image["path"])).hexdigest(), image["sha256"])
                    self.assertEqual(image["project_id"], str(self.project.id))
                self.assertNotIn(str(other_ref.id), archive.read(root + "manifest.json").decode())
                results = records("inspection_results")
                self.assertEqual(len(results), 3)
                self.assertEqual(len(records("defects")), 1)
                defect = records("defects")[0]
                self.assertEqual(defect["defect_code"], "SWAPPED_DEVICE_LABELS")
                self.assertEqual(len(defect["participants"]), 4)
                self.assertEqual(len({s["inspection_image_id"] for s in defect["supporting_images"]}), 2)
                self.assertFalse(defect["human_verified"])
                self.assertTrue(any(p["result"] == "Match" for p in records("comparison_pairs")))
                self.assertTrue(any(r["processing_status"] == "incomplete" for r in results))
                self.assertTrue(all(not r["human_verified"] for r in records("annotation_status")))
                classes = json.loads(archive.read(root + "dataset/schema/defect_classes.json"))["classes"]
                self.assertEqual(len(classes), 13)
                self.assertEqual({c["code"]:c["id"] for c in classes}, CLASSES)
                image_ids = {i["image_id"] for i in images}
                for p in records("comparison_pairs"):
                    self.assertIn(p["reference_image_id"], image_ids)
                    self.assertIn(p["inspection_image_id"], image_ids)
        self.assertEqual(before, list(InspectionComparison.objects.order_by("pk").values()))
        self.assertEqual(images_before, list(InspectionImage.objects.order_by("id").values()))

    def test_historical_snapshot_and_revision(self):
        batch = submit_attempt(self.project, self.ref)
        original = batch.reference_snapshot
        self.ref.metadata["issues"].append(dict(code="SYNTHETIC_CHANGE"))
        self.ref.save(update_fields=["metadata"])
        comparison = batch.comparison
        previous = comparison.report
        from webapp.services.inspection import hash_json
        comparison.report = dict(previous, previous_result=dict(report=previous, sha256=hash_json(previous)))
        comparison.sha256 = hash_json(comparison.report)
        comparison.save()
        with self.archive() as archive:
            root = "PanelSight_PROJECT/"
            snapshots = [n for n in archive.namelist() if n.endswith("/reference_snapshot.json")]
            self.assertEqual(len(snapshots), 1)
            from webapp.services.project_export import clean
            self.assertEqual(json.loads(archive.read(snapshots[0])), clean(original))
            self.assertEqual(json.loads(archive.read(snapshots[0]))[0]["metadata"]["devices"], original[0]["metadata"]["devices"])
            reports = [n for n in archive.namelist() if n.endswith("/comparison.json")]
            self.assertIn("previous_result", json.loads(archive.read(reports[0])))
            manifest = json.loads(archive.read(root + "manifest.json"))
            self.assertEqual(len(manifest["reference_versions"]), 2)

    def test_corruption_and_ownership_fail_closed(self):
        batch = submit_attempt(self.project, self.ref)
        image = batch.images.first()
        image.crop_sha256 = "0" * 64
        image.save(update_fields=["crop_sha256"])
        response = self.client.post(reverse("project-export", args=[self.project.id]))
        self.assertEqual(response.status_code, 422)
        self.assertContains(response, "integrity", status_code=422)
        image.crop_path = "../outside.png"
        image.save(update_fields=["crop_path"])
        with self.assertRaises(ExportError):
            export_project(self.project)
        self.assertEqual(self.client.get(reverse("project-export", args=[self.project.id])).status_code, 405)
        self.assertEqual(self.client.post(reverse("project-export", args=[uuid.uuid4()])).status_code, 404)

    def test_special_defect_objects(self):
        for mode in ("swap_ferrules", "missing", "extra", "occluded"):
            submit_attempt(self.project, self.ref, mode=mode)
        with self.archive() as archive:
            root = "PanelSight_PROJECT/dataset/"
            defects = [json.loads(line) for line in archive.read(root + "defects.jsonl").splitlines()]
            by_code = {d["defect_code"]:d for d in defects}
            self.assertIn("SWAPPED_FERRULES", by_code)
            self.assertIn("MISSING_FERRULE", by_code)
            self.assertIn("EXTRA_FERRULE", by_code)
            self.assertIn("OCCLUDED_FERRULE", by_code)
            self.assertIsNone(by_code["MISSING_FERRULE"]["observed"])
            self.assertEqual(len(by_code["SWAPPED_FERRULES"]["participants"]), 2)
            self.assertIsNone(by_code["EXTRA_FERRULE"]["expected"])
            self.assertIsNotNone(by_code["EXTRA_FERRULE"]["observed"])
            self.assertIsNotNone(by_code["OCCLUDED_FERRULE"]["observed"])

    def test_empty_optional_and_csv_sanitization(self):
        empty = projects.create_project("Empty")
        with export_project(empty) as stream, zipfile.ZipFile(stream) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.read("PanelSight_PROJECT/dataset/defects.jsonl"), b"")
        self.ref.annotated_path = ""
        self.ref.annotated_sha256 = ""
        self.ref.save()
        with self.archive() as archive:
            manifest = json.loads(archive.read("PanelSight_PROJECT/manifest.json"))
            self.assertEqual(manifest["status"], "complete_with_unavailable_artifacts")
        self.assertEqual(csv_cell("=1+1"), "'=1+1")
        self.assertEqual(csv_cell("  @SUM(A1)"), "'  @SUM(A1)")
        self.assertEqual(safe_part("CON"), "_CON")
        self.assertEqual(clean({"api_key": "secret", "access_token": "secret", "text": "Bearer abc123"}),
                         {"text": "[redacted]"})

    def test_failed_attempt_and_download_cleanup(self):
        batch = submit_attempt(self.project, self.ref)
        batch.comparison.delete()
        batch.state, batch.verdict, batch.summary = "failed", "", ""
        batch.save(update_fields=["state", "verdict", "summary"])
        batch.images.update(state="failed", evidence={"error": "Processing failed."})
        response = self.client.post(reverse("project-export", args=[self.project.id]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/zip")
        stream = response._resource_closers[0].__self__
        with zipfile.ZipFile(io.BytesIO(b"".join(response.streaming_content))) as archive:
            result = json.loads(archive.read("PanelSight_PROJECT/dataset/inspection_results.jsonl"))
            self.assertEqual(result["processing_status"], "failed")
            self.assertIsNone(result["verdict"])
            self.assertIsNone(result["matched_observations"])
        response.close()
        self.assertTrue(stream.closed)
