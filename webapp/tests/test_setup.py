import asyncio
import io
import json
import tempfile
import uuid
from unittest.mock import patch
import httpx
import numpy as np
from PIL import Image
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from inspection_engine import load_settings, PerceptionV2
from inspection_engine.abby_client import AbbyClient
from inspection_engine.coordinates import ai_to_pixels
from webapp.models import Project, Vertical, ReferenceImage, ProcessingJob
from webapp.services import projects, verticals, references, worker, perception
from webapp.services.storage import read_evidence, evidence_path
from .fixtures import image_bytes, primary_response

def upload():
    return SimpleUploadedFile("panel.png", image_bytes(), content_type="image/png")

def prepare(v, **kw):
    args = dict(vertical_id=v.id, device_name="Operator name", upload=upload(),
                box=dict(x=10,y=20,width=800,height=500), submission_key=uuid.uuid4())
    args.update(kw)
    return references.prepare_image(**args)

class SetupTests(TestCase):
    def setUp(self):
        self.enterContext(patch.object(worker, "resume_pending"))
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=self.temp.name))
        self.project = projects.create_project("  Line   One ", "Test")
        self.vertical = verticals.create_vertical(self.project.id, "P1", "V1", "Operator")

    def test_project_normalization_archive_and_history(self):
        self.assertEqual(self.project.name, "Line One")
        with self.assertRaises(ValueError):
            projects.create_project("line  one")
        ref = prepare(self.vertical)
        job = references.freeze_batch(self.vertical.id, uuid.uuid4())
        projects.archive_project(self.project)
        self.project.refresh_from_db()
        self.assertIsNotNone(self.project.archived_at)
        self.assertFalse(projects.active_projects().exists())
        self.assertTrue(ReferenceImage.objects.filter(pk=ref.id, job=job).exists())
        with self.assertRaises(ValueError):
            verticals.create_vertical(self.project.id, "P2", "V2", "Operator")
        self.assertContains(self.client.get("/"), "Line One")
        self.assertTrue(projects.create_project("LINE ONE").id)

    def test_vertical_identity_and_required_fields(self):
        with self.assertRaises(ValueError):
            verticals.create_vertical(self.project.id, " p1 ", "v1", "A")
        other = verticals.create_vertical(self.project.id, "P2", "V1", "A")
        third = verticals.create_vertical(self.project.id, "P1", "V2", "A")
        self.assertNotEqual(other.id, third.id)
        with self.assertRaises(ValueError):
            verticals.create_vertical(self.project.id, "", "V", "A")

    def test_project_dropdown_and_csrf(self):
        r = self.client.post(reverse("project-create"), {"name":"Second"})
        self.assertEqual(r.status_code, 200)
        self.assertContains(self.client.get("/"), "Second")
        self.client.post(reverse("project-archive", args=[self.project.id]))
        page = self.client.get("/").content.decode()
        self.assertNotIn('value="'+str(self.project.id)+'">Line One</option>', page)
        from django.test import Client
        self.assertEqual(Client(enforce_csrf_checks=True).post(reverse("project-create"), {"name":"X"}).status_code, 403)
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertNotIn("django.contrib.auth", __import__("django.conf", fromlist=["settings"]).settings.INSTALLED_APPS)

    def test_crop_integrity_and_validation(self):
        ref = prepare(self.vertical)
        self.assertEqual(read_evidence(ref.original_path, ref.original_sha256), image_bytes())
        crop = read_evidence(ref.crop_path, ref.crop_sha256)
        with Image.open(io.BytesIO(crop)) as im:
            self.assertEqual(im.size, (800,500))
        with Image.open(io.BytesIO(image_bytes())) as im:
            expected = np.asarray(im)[20:520,10:810]
        with Image.open(io.BytesIO(crop)) as im:
            np.testing.assert_array_equal(np.asarray(im), expected)
        for box in [dict(x=-1,y=0,width=40,height=40), dict(x=0,y=0,width=901,height=40),
                    dict(x=True,y=0,width=40,height=40), dict(x=0,y=0,width=1,height=40)]:
            with self.assertRaises(ValueError):
                prepare(self.vertical, box=box)
        with self.assertRaises(ValueError):
            prepare(self.vertical, upload=SimpleUploadedFile("bad.png", b"not an image"))
        with self.assertRaises(ValueError):
            evidence_path("../outside")
        response = self.client.get(reverse("image-file", args=[ref.id,"crop"]))
        self.assertEqual(response.status_code, 200)
        response.close()

    def test_prepare_replace_remove_no_inference_and_frozen_identity(self):
        with patch("webapp.services.worker.dispatch") as dispatch:
            a = prepare(self.vertical)
            b = prepare(self.vertical)
            key = uuid.uuid4()
            c = prepare(self.vertical, replace_id=a.id, submission_key=key)
            self.assertEqual(prepare(self.vertical, submission_key=key).id, c.id)
            references.remove_prepared(self.vertical.id, b.id)
            self.assertFalse(ReferenceImage.objects.filter(pk=a.id).exists())
            dispatch.assert_not_called()
            other = verticals.create_vertical(self.project.id, "P1", "V2", "A")
            with self.assertRaises(ReferenceImage.DoesNotExist):
                references.remove_prepared(other.id, c.id)
            with self.assertRaises(ValueError):
                prepare(other, submission_key=key)
            request_key = uuid.uuid4()
            job = references.freeze_batch(self.vertical.id, request_key)
            self.assertEqual(references.freeze_batch(self.vertical.id, request_key).id, job.id)
            with self.assertRaises(ValueError):
                references.freeze_batch(self.vertical.id, uuid.uuid4())
            with self.assertRaises(ReferenceImage.DoesNotExist):
                references.remove_prepared(self.vertical.id, c.id)

    def test_history_filter_and_detail(self):
        prepare(self.vertical)
        references.freeze_batch(self.vertical.id, uuid.uuid4())
        other = projects.create_project("Other")
        self.assertContains(self.client.get("/", {"filter":self.project.id}), "P1")
        self.assertNotContains(self.client.get("/", {"filter":other.id}), "Operator name")
        self.assertContains(self.client.get(reverse("vertical-detail", args=[self.vertical.id])), "Operator name")

class EngineTests(TransactionTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=self.temp.name))
        self.project = projects.create_project("Engine test")
        self.vertical = verticals.create_vertical(self.project.id, "P", "V", "Operator")
        self.cfg = load_settings(use_dotenv=False, api_key="test-only-key", max_concurrency=2, max_retries=0)

    def test_hierarchical_transport_payload_annotation(self):
        calls = []
        async def run():
            async def handler(request):
                calls.append(json.loads(request.content))
                return httpx.Response(200, json={"choices":[{"message":{"content":json.dumps(primary_response(True))},
                    "finish_reason":"stop"}], "usage":{"prompt_tokens":12,"completion_tokens":34}})
            async with AbbyClient(self.cfg, transport=httpx.MockTransport(handler)) as client:
                return await perception.generate_reference(image_bytes(), client, self.cfg)
        metadata, verification, annotated, incomplete = asyncio.run(run())
        p = PerceptionV2.model_validate(metadata)
        self.assertEqual(p.device_count, 2)
        self.assertNotEqual(p.devices[0].obs_id, p.devices[1].obs_id)
        self.assertEqual(p.devices[0].upper[0].parent_device_id, p.devices[0].obs_id)
        self.assertEqual(p.devices[0].device.box_px, ai_to_pixels(p.devices[0].device.box_ai,900,600))
        self.assertIn("adaptive", verification)
        self.assertTrue(annotated.startswith(bytes.fromhex("ffd8")))
        self.assertEqual(calls[0]["model"], self.cfg.model)
        self.assertEqual(calls[0]["response_format"], {"type":"json_object"})
        self.assertEqual(calls[0]["messages"][1]["content"][1]["type"], "file")
        self.assertEqual(len(calls), 1)
        self.assertFalse(incomplete)

    def test_batch_concurrency_partial_retry_and_restart(self):
        refs = [prepare(self.vertical, device_name=f"Name {i}") for i in range(5)]
        job = references.freeze_batch(self.vertical.id, uuid.uuid4())
        active = peak = count = 0
        fail = True
        async def handler(request):
            nonlocal active, peak, count
            count += 1
            number = count
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(.03)
            active -= 1
            if fail and number == 1:
                return httpx.Response(503, json={"error":{"message":"temporary"}})
            return httpx.Response(200, json={"choices":[{"message":{"content":json.dumps(primary_response())},
                "finish_reason":"stop"}]})
        async def open_mock(cfg):
            return await AbbyClient(cfg, transport=httpx.MockTransport(handler)).open()
        with (patch.object(worker, "engine_settings", return_value=self.cfg),
              patch.object(worker, "open_client", open_mock)):
            worker.run_job(job.id)
            job.refresh_from_db()
            self.assertEqual(job.state, ProcessingJob.State.PARTIAL)
            self.assertEqual(peak, 2)
            self.assertEqual(count, 5)
            self.assertEqual(job.images.filter(state="completed").count(), 4)
            worker.run_job(job.id)
            self.assertEqual(count, 5)
            fail = False
            references.retry_job(job.id, self.vertical.id)
            worker.run_job(job.id)
            job.refresh_from_db()
            self.assertEqual(job.state, ProcessingJob.State.COMPLETED)
            self.assertEqual(count, 6)
            for ref in job.images.all():
                self.assertTrue(evidence_path(ref.annotated_path).is_file())
                self.assertEqual(ref.device_name[:4], "Name")
                self.assertTrue(ref.metadata["devices"])
                self.assertEqual(ref.schema_version, "panelsight.perception.v2")

