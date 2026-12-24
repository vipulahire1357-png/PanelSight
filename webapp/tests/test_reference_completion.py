"""Reference processing, optional verification and explicit retry regressions."""
import asyncio
import copy
import io
import json
import tempfile
import uuid
from unittest.mock import AsyncMock, patch

import httpx
from PIL import Image, ImageFilter
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TransactionTestCase, override_settings

from inspection_engine.abby_client import AbbyClient
from inspection_engine import PerceptionV2
from webapp.services import perception, projects, verticals, references, worker
from webapp.models import ReferenceImage, ProcessingJob
from .fixtures import image_bytes, primary_response
from .test_inspection import client_for, config


async def generate(raw, data=None, **kwargs):
    async with client_for(raw) as client:
        return await perception.generate_reference(data or image_bytes(), client, config(), **kwargs)


def group_response(count, device_type):
    base = primary_response()["devices"][0]
    devices = []
    for i in range(count):
        d = copy.deepcopy(base)
        left = 30 + i * (940 // count)
        right = min(980, left + int(700 / count))
        mid = (left + right) // 2
        name = f"Q{i+1}"
        d.update(type=device_type, box=[250,left,750,right], boundary_evidence="physical_structure")
        d["label"].update(text=name,box=[420,mid-15,580,mid+15],label_surface="device")
        d["upper"][0].update(text=name+"-1",box=[50,left,200,right])
        d["lower"][0].update(text=name+"-2",box=[800,left,950,right])
        devices.append(d)
    return dict(devices=devices,unassigned=[],issues=[])


class ReferenceCompletionTests(SimpleTestCase):
    def test_blur_partial_and_unreadable_evidence_are_nonblocking(self):
        raw=primary_response()
        raw["devices"][0]["visibility"]="partial"
        raw["devices"][0]["fraction"]=0.5
        raw["devices"][0]["upper"][0].update(text=None,status="unreadable")
        image=Image.open(io.BytesIO(image_bytes())).filter(ImageFilter.GaussianBlur(5))
        buf=io.BytesIO(); image.save(buf,format="PNG")
        p,v,annotation,incomplete=asyncio.run(generate(raw,buf.getvalue()))
        self.assertFalse(incomplete)
        self.assertEqual(len(p["partial_devices"])+len(p["devices"]),1)
        d=(p["devices"]+p["partial_devices"])[0]
        self.assertIsNone(d["upper"][0]["text"])
        self.assertEqual(d["upper"][0]["status"],"unreadable")
        self.assertTrue(p["image_quality"]["warnings"] or p["image_quality"]["blur_score"] < 20)
        self.assertTrue(annotation.startswith(bytes.fromhex("ffd8")))

    def test_optional_verification_failure_and_review_do_not_block(self):
        with patch.object(perception,"verify_existing",new=AsyncMock(side_effect=RuntimeError("optional"))):
            p,v,_,incomplete=asyncio.run(generate(primary_response(),verify=True))
        self.assertFalse(incomplete)
        self.assertTrue(v["spatial"])
        self.assertEqual(v["adaptive"],{})
        self.assertTrue(perception.reference_complete(PerceptionV2.model_validate(p)))
        with patch.object(perception,"analyze_spatial",side_effect=RuntimeError("optional")):
            p,v,_,incomplete=asyncio.run(generate(primary_response(),verify=True))
        self.assertFalse(incomplete)
        self.assertEqual(v["spatial"],{})
        # Real optional verification can require review without rejecting extraction.
        raw=primary_response()
        raw["devices"][0]["upper"][0].update(text=None,status="unreadable")
        p,v,_,incomplete=asyncio.run(generate(raw,verify=True))
        self.assertFalse(incomplete)
        self.assertTrue(v["adaptive"]["needs_review"])

    def test_invalid_response_and_no_device_fail(self):
        with self.assertRaisesRegex(perception.ReferenceGenerationError,"No electrical device"):
            asyncio.run(generate(dict(devices=[],unassigned=[],issues=[])))
        async def invalid():
            async def handler(request):
                return httpx.Response(200,json={"choices":[{"message":{"content":"not json"},"finish_reason":"stop"}]})
            async with AbbyClient(config(),transport=httpx.MockTransport(handler)) as client:
                await perception.generate_reference(image_bytes(),client,config())
        with self.assertRaisesRegex(perception.ReferenceGenerationError,"Unable to process"):
            asyncio.run(invalid())


class ReferenceWorkerTests(TransactionTestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=self.temp.name))
        self.project=projects.create_project("AMD test")
        self.vertical=verticals.create_vertical(self.project.id,"PNL-01","V-01","Admin")

    def prepare(self,name="Group"):
        return references.prepare_image(vertical_id=self.vertical.id,device_name=name,
            upload=SimpleUploadedFile("panel.png",image_bytes()),
            box=dict(x=0,y=0,width=900,height=600),submission_key=uuid.uuid4())

    def run_job(self,job,raw=None,open_client=None):
        async def mock_open(cfg):
            return await client_for(raw or primary_response()).open()
        with patch.object(worker,"engine_settings",return_value=config()), \
             patch.object(worker,"open_client",open_client or mock_open):
            worker.run_job(job.id)
        job.refresh_from_db()

    def test_retry_recovers_stored_evidence_without_opening_abby(self):
        ref=self.prepare()
        job=references.freeze_batch(self.vertical.id,uuid.uuid4())
        self.run_job(job)
        ref.refresh_from_db()
        original=copy.deepcopy(ref.metadata)
        ref.state="failed"; ref.error="Evidence requires review."; ref.save(update_fields=["state","error"])
        job.state="failed"; job.save(update_fields=["state"])
        references.retry_job(job.id,self.vertical.id)
        async def no_network(cfg):
            raise AssertionError("Recovery must not open ABBY")
        self.run_job(job,open_client=no_network)
        ref.refresh_from_db()
        self.assertEqual(ref.state,"completed")
        self.assertEqual(job.state,"completed")
        self.assertEqual(ref.metadata,original)
        from webapp.services.inspection import eligible_sets
        self.assertEqual(eligible_sets(self.project)["v-01"][0].id,ref.id)

    def test_retry_without_evidence_runs_inference(self):
        ref=self.prepare()
        job=references.freeze_batch(self.vertical.id,uuid.uuid4())
        ref.state="failed"; ref.save(update_fields=["state"])
        job.state="failed"; job.save(update_fields=["state"])
        references.retry_job(job.id,self.vertical.id)
        calls=[]
        async def open_mock(cfg):
            calls.append(True)
            return await client_for(primary_response()).open()
        self.run_job(job,open_client=open_mock)
        self.assertEqual(len(calls),1)
        self.assertEqual(job.state,"completed")

    def test_required_storage_failure_and_api_failure_remain_failed(self):
        a=self.prepare("Storage"); b=self.prepare("API")
        job=references.freeze_batch(self.vertical.id,uuid.uuid4())
        with patch.object(worker,"write_evidence",side_effect=OSError("disk")):
            self.run_job(job)
        self.assertEqual(job.state,"failed")
        self.assertEqual(job.images.filter(state="failed",error="Unable to save Golden Reference.").count(),2)
        references.retry_job(job.id,self.vertical.id)
        async def fail_open(cfg):
            raise RuntimeError("API unavailable")
        self.run_job(job,open_client=fail_open)
        self.assertEqual(job.state,"failed")
        self.assertEqual(job.images.filter(error="ABBY inference failed. Retry reference generation.").count(),2)

    def test_reported_three_five_one_groups_complete_and_are_inspectable(self):
        from webapp.services.inspection import eligible_sets
        groups=[("Terminal Block",3,"terminal_block"),("Fuse",5,"fuse"),("VMR",1,"vmr")]
        refs=[self.prepare(name) for name,_,_ in groups]
        job=references.freeze_batch(self.vertical.id,uuid.uuid4())
        responses=iter(group_response(n,t) for _,n,t in groups)
        async def open_mock(cfg):
            async def handler(request):
                return httpx.Response(200,json={"choices":[{"message":{"content":json.dumps(next(responses))},
                    "finish_reason":"stop"}]})
            return await AbbyClient(cfg,transport=httpx.MockTransport(handler)).open()
        cfg=config().model_copy(update={"max_concurrency":1})
        with patch.object(worker,"engine_settings",return_value=cfg), patch.object(worker,"open_client",open_mock):
            worker.run_job(job.id)
        job.refresh_from_db()
        self.assertEqual(job.state,"completed")
        self.assertEqual([ReferenceImage.objects.get(pk=r.id).metadata["device_count"] for r in refs],[3,5,1])
        self.assertEqual({r.id for r in eligible_sets(self.project)["v-01"]},{r.id for r in refs})
        from webapp.services import inspection, inspection_worker
        session=inspection.start_session(self.project.id,"PNL-02","Inspector")
        prepared=[]
        for ref in refs:
            prepared.append(inspection.prepare(session,"v-01",ref.id,
                SimpleUploadedFile("panel.png",image_bytes()),dict(x=0,y=0,width=900,height=600),uuid.uuid4()))
        batch=inspection.submit(session,prepared[0].batch_id,uuid.uuid4())
        responses=iter(group_response(n,t) for _,n,t in groups)
        with patch.object(inspection_worker,"engine_settings",return_value=cfg), \
             patch.object(inspection_worker,"open_client",open_mock):
            inspection_worker.run(batch.id)
        batch.refresh_from_db()
        self.assertEqual(batch.verdict,"MATCH")
        self.assertEqual(len(batch.comparison.report["images"]),3)

    def test_completed_reference_with_unknown_ocr_cannot_false_match(self):
        from webapp.services.evidence_comparison import compare_evidence
        from webapp.services.coverage import aggregate_evidence
        raw=primary_response()
        raw["devices"][0]["upper"][0].update(text=None,status="unreadable")
        metadata,verification,_,incomplete=asyncio.run(generate(raw))
        self.assertFalse(incomplete)
        primary=PerceptionV2.model_validate(metadata)
        observed,ev,_,_=asyncio.run(generate(primary_response()))
        result,_=compare_evidence(dict(id="ref",metadata=metadata,verification=verification),
            PerceptionV2.model_validate(observed),ev["adaptive"],ev["spatial"],"image")
        self.assertEqual(result["findings"],[])
        report=aggregate_evidence([dict(image_id="image",reference_id="ref",state="completed",comparison=result)],
                                  [dict(id="ref")])
        self.assertNotEqual(report["verdict"],"MATCH")
