import asyncio
import copy
import json
import tempfile
import uuid
from unittest.mock import patch
import httpx
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.urls import reverse
from inspection_engine import load_settings
from inspection_engine.abby_client import AbbyClient
from inspection_engine.coordinates import pixels_to_ai
from webapp.models import Project
from webapp.inspection_models import InspectionBatch, InspectionImage
from webapp.services import projects, verticals, references, perception, inspection, inspection_worker
from webapp.services.comparison import compare_image, apply_absences, CODES
from .fixtures import image_bytes, primary_response

def config():
    return load_settings(use_dotenv=False,api_key="test-only-key",max_concurrency=2,max_retries=0)

def client_for(payload):
    async def handler(request):
        return httpx.Response(200,json={"choices":[{"message":{"content":json.dumps(payload)},"finish_reason":"stop"}]})
    return AbbyClient(config(),transport=httpx.MockTransport(handler))

async def metadata(two=False):
    async with client_for(primary_response(two)) as client:
        p,v,_,_=await perception.generate_reference(image_bytes(),client,config())
        return p

def set_box(obj,box,w=900,h=600):
    obj.update(box_px=box,box_ai=pixels_to_ai(box,w,h),box_valid=True)

class ComparisonTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.base=asyncio.run(metadata())
        cls.two=asyncio.run(metadata(True))

    def single(self):
        p=copy.deepcopy(self.base)
        d=p["devices"][0]
        template=d["upper"][0]
        d["upper"]=[]
        for i,x in enumerate((250,400,550)):
            obs=copy.deepcopy(template)
            obs.update(obs_id="F"+str(i+1),text="F"+str(i+11),status="ok")
            set_box(obs,[x,25,x+90,95])
            d["upper"].append(obs)
        d["lower"][0]["text"]="F21"
        return p

    def compare(self,r,o,verification=None):
        return compare_image(r,o,"reference","image",verification)

    def codes(self,result):
        return [f["code"] for f in result["findings"]]

    def assert_complete_match(self,r,o):
        from webapp.services.coverage import aggregate_evidence
        result=self.compare(r,o)
        self.assertEqual(len(result["correspondence"]),len(r["devices"]))
        self.assertEqual(result["findings"],[])
        self.assertEqual(result["gaps"],[])
        expected=2*len(r["devices"])+sum(len(d["upper"])+len(d["lower"]) for d in r["devices"])
        self.assertEqual(len(result["rows"]),expected)
        self.assertTrue(all(x["result"]=="Match" and x["expected"]==x["observed"] for x in result["rows"]))
        report=aggregate_evidence([dict(image_id="image",reference_id="reference",state="completed",comparison=result)],[dict(id="reference")])
        self.assertEqual(report["verdict"],"MATCH")
        self.assertEqual(report["coverage"]["reference"]["resolved"],expected)

    def test_match_and_independent_defects(self):
        r=self.single(); o=copy.deepcopy(r)
        self.assert_complete_match(r,o)
        d=o["devices"][0]; d["device_type"]="fuse"; d["device_id"]["text"]="Q9"
        d["upper"][1]["text"]="F99"
        self.assertCountEqual(self.codes(self.compare(r,o)),["WRONG_DEVICE_TYPE","WRONG_DEVICE_LABEL","WRONG_FERRULE_ID"])

    def test_swapped_labels(self):
        r=self.two; o=copy.deepcopy(r)
        a,b=o["devices"]
        a["device_id"]["text"],b["device_id"]["text"]=b["device_id"]["text"],a["device_id"]["text"]
        self.assertEqual(self.codes(self.compare(r,o)),["SWAPPED_DEVICE_LABELS"])

    def test_swapped_ferrules(self):
        r=self.single(); o=copy.deepcopy(r); a,b=o["devices"][0]["upper"][:2]
        a["text"],b["text"]=b["text"],a["text"]
        self.assertEqual(self.codes(self.compare(r,o)),["SWAPPED_FERRULES"])

    def test_missing_label(self):
        r=self.single(); o=copy.deepcopy(r); a=o["devices"][0]["device_id"]
        a.update(text=None,status="unavailable",label_visibility="absent",expected_area="visible",absence_evidence=True,
                 box_px=None,box_ai=None,box_valid=False)
        result=self.compare(r,o)
        self.assertEqual(self.codes(result),[])
        from types import SimpleNamespace
        apply_absences(result,SimpleNamespace(require_integrity=lambda:None,decisions=[
            SimpleNamespace(target_id="0",outcome="confirmed_empty")]),"reference","image")
        self.assertEqual(self.codes(result),["MISSING_DEVICE_LABEL"])

    def test_missing_ferrule_does_not_shift_sequence(self):
        r=self.single(); o=copy.deepcopy(r); del o["devices"][0]["upper"][1]
        result=self.compare(r,o)
        self.assertEqual(self.codes(result),[])
        self.assertEqual(len(result["pending"]),1)
        self.assertEqual(result["pending"][0]["expected"],"F12")
        self.assertEqual(sum(r["result"]=="Match" for r in result["rows"]),5)

    def test_extra_ferrule(self):
        r=self.single(); o=copy.deepcopy(r)
        extra=copy.deepcopy(o["devices"][0]["upper"][0]); extra.update(obs_id="EX",text="F19")
        set_box(extra,[690,25,780,95]); o["devices"][0]["upper"].append(extra)
        self.assertEqual(self.codes(self.compare(r,o)),["EXTRA_FERRULE"])

    def test_occluded_and_verified_unreadable(self):
        r=self.single(); o=copy.deepcopy(r); a=o["devices"][0]["upper"][0]
        a.update(text=None,status="occluded")
        self.assertEqual(self.codes(self.compare(r,o)),["OCCLUDED_FERRULE"])
        a["status"]="unreadable"
        self.assertEqual(self.codes(self.compare(r,o)),[])
        v={"decisions":[{"obs_id":a["obs_id"],"outcome":"unresolved","finding":{"ocr_status":"unreadable","visibility":"unreadable"},
                          "tasks":[{"task":"ferrule_ocr","outcome":"unresolved"}]}]}
        self.assertEqual(self.codes(self.compare(r,o,v)),["UNREADABLE_OCR"])

    def test_wrong_physical_position(self):
        r=self.single(); o=copy.deepcopy(r)
        o["devices"][0]["upper"][0]["text"]="F21"
        o["devices"][0]["lower"]=[]
        result=self.compare(r,o)
        self.assertEqual(self.codes(result),[])
        from types import SimpleNamespace
        apply_absences(result,SimpleNamespace(require_integrity=lambda:None,decisions=[
            SimpleNamespace(target_id="0",outcome="confirmed_empty")]),"reference","image")
        self.assertEqual(self.codes(result),["INCORRECT_FERRULE_POSITION"])

    def test_extra_device_and_missing_device_candidates(self):
        r=copy.deepcopy(self.two); o=copy.deepcopy(r)
        # A third device inside the original frame, away from the two anchors.
        d=copy.deepcopy(o["devices"][0]); d["obs_id"]="D099"
        for n,obs in enumerate([d["device_id"],*d["upper"],*d["lower"],*d["unassigned"]]):
            obs.update(obs_id="EX"+str(n),parent_device_id="D099")
        set_box(d["device"],[400,260,500,340])
        o["devices"].append(d); o["device_count"]=3
        result=self.compare(r,o)
        self.assertIn("EXTRA_DEVICE",self.codes(result))
        o=copy.deepcopy(r); o["devices"].pop(); o["device_count"]=1
        result=self.compare(r,o)
        self.assertNotIn("MISSING_DEVICE",self.codes(result))
        self.assertTrue(result["gaps"] or result["pending"])

    def test_positive_absence_only_and_no_cascade(self):
        from types import SimpleNamespace
        r=self.single(); o=copy.deepcopy(r); del o["devices"][0]["upper"][1]
        result=self.compare(r,o)
        evidence=SimpleNamespace(require_integrity=lambda:None,decisions=[
            SimpleNamespace(target_id="0",outcome="confirmed_empty")])
        apply_absences(result,evidence,"reference","image")
        self.assertEqual(self.codes(result),["MISSING_FERRULE"])
        result=self.compare(r,o)
        evidence.decisions[0].outcome="inconclusive"
        apply_absences(result,evidence,"reference","image")
        self.assertEqual(self.codes(result),[])
        self.assertTrue(result["gaps"])
        result=dict(rows=[],findings=[],gaps=[],pending=[dict(kind="device",key="D1",device="D1",
            expected="mcb",expected_box=[1,2,3,4],region=[1,2,3,4],label="Device")])
        evidence.decisions[0].outcome="confirmed_empty"
        apply_absences(result,evidence,"reference","image")
        self.assertEqual(self.codes(result),["MISSING_DEVICE"])

    def test_translation_scale_and_confusable_text(self):
        r=self.single(); o=copy.deepcopy(r)
        # Transform all boxes uniformly, keeping the evidence inside the image.
        for d in o["devices"]:
            for obj in [d["device"],d["device_id"],*d["upper"],*d["lower"]]:
                if obj["box_px"]:
                    x,y,xx,yy=obj["box_px"]
                    set_box(obj,[int(x*.8+35),int(y*.8+25),int(xx*.8+35),int(yy*.8+25)])
        self.assert_complete_match(r,o)
        o=copy.deepcopy(r); o["devices"][0]["upper"][0]["text"]="FII"
        result=self.compare(r,o)
        self.assertEqual(self.codes(result),[])
        self.assertTrue(result["gaps"])
        self.assertEqual(len(CODES),13)

    def test_targeted_absence_transport_and_failure(self):
        from types import SimpleNamespace
        from webapp.services.comparison import verify_absences
        import time
        r=self.single(); o=copy.deepcopy(r); del o["devices"][0]["upper"][1]
        result=self.compare(r,o)
        class Client:
            def __init__(self,answer): self.answer=answer
            async def complete(self,**kwargs):
                return SimpleNamespace(text=self.answer,truncated=False)
        answer=json.dumps({"answers":[{"target_id":"0","region_visible":"fully_visible",
            "occupancy":"empty","obstruction":False}]})
        evidence=asyncio.run(verify_absences(result,image_bytes(),o,"reference","v1",Client(answer),time.monotonic()+10))
        apply_absences(result,evidence,"reference","image")
        self.assertEqual(self.codes(result),["MISSING_FERRULE"])
        result=self.compare(r,o)
        evidence=asyncio.run(verify_absences(result,image_bytes(),o,"reference","v1",Client("invalid"),time.monotonic()+10))
        apply_absences(result,evidence,"reference","image")
        self.assertEqual(self.codes(result),[])
        self.assertTrue(result["gaps"])

    def test_overlapping_photographs_and_conflicting_readings(self):
        from webapp.services.comparison import consolidate, reconcile_photographs
        r=self.single(); o=copy.deepcopy(r); o["devices"][0]["upper"][0]["text"]="F99"
        a=compare_image(r,o,"ref","a"); b=compare_image(r,o,"ref","b")
        reports=[dict(reference_id="ref",image_id="a",comparison=a),dict(reference_id="ref",image_id="b",comparison=b)]
        self.assertEqual(len(consolidate(reports)),1)
        self.assertEqual(len(consolidate(reports)[0]["support"]),2)
        reports[1]["comparison"]=compare_image(r,r,"ref","b")
        reconcile_photographs(reports)
        self.assertEqual(consolidate(reports),[])
        self.assertTrue(reports[0]["comparison"]["gaps"])

    def test_rotation_and_localization_do_not_create_defects(self):
        import math
        r=self.single(); o=copy.deepcopy(r)
        angle=.08; c=math.cos(angle); s=math.sin(angle)
        for d in o["devices"]:
            for obj in [d["device"],d["device_id"],*d["upper"],*d["lower"]]:
                if not obj["box_px"]: continue
                x,y,xx,yy=obj["box_px"]
                pts=[(c*a-s*b+60,s*a+c*b+5) for a,b in ((x,y),(xx,y),(xx,yy),(x,yy))]
                box=[int(min(a for a,b in pts)),int(min(b for a,b in pts)),
                     int(max(a for a,b in pts)),int(max(b for a,b in pts))]
                if box[3]>600: box[3]=600
                set_box(obj,box)
        self.assert_complete_match(r,o)

    def test_missing_device_with_two_anchors_has_no_cascading_findings(self):
        from webapp.services.comparison import project_box
        from types import SimpleNamespace
        r=copy.deepcopy(self.base); template=r["devices"][0]; source=template["device"]["box_px"]
        r["devices"]=[]
        for n,x in enumerate((60,300,680)):
            d=copy.deepcopy(template); did="D0"+str(n+1); d["obs_id"]=did
            for k,obs in enumerate([d["device_id"],*d["upper"],*d["lower"]]):
                obs.update(obs_id=did+"F"+str(k),parent_device_id=did,text="Q"+str(n+1)+str(k))
            dest=[x,150,x+100,450]
            for obj in [d["device"],d["device_id"],*d["upper"],*d["lower"]]:
                if obj["box_px"]: set_box(obj,project_box(obj["box_px"],source,dest))
            r["devices"].append(d)
        r["device_count"]=3
        o=copy.deepcopy(r); del o["devices"][1]; o["device_count"]=2
        result=self.compare(r,o)
        self.assertEqual([p["kind"] for p in result["pending"]],["device"])
        apply_absences(result,SimpleNamespace(require_integrity=lambda:None,decisions=[
            SimpleNamespace(target_id="0",outcome="confirmed_empty")]),"reference","image")
        self.assertEqual(self.codes(result),["MISSING_DEVICE"])

    def test_verified_physical_conflict_cannot_confirm_a_ferrule_mismatch(self):
        r=self.single(); o=copy.deepcopy(r); ferrule=o["devices"][0]["upper"][0]
        ferrule["text"]="F99"
        spatial={"associations":[{"obs_id":ferrule["obs_id"],"status":"conflicting"}]}
        primary=compare_image(r,o,"ref","image",observed_spatial=spatial)
        self.assertIn("WRONG_FERRULE_ID",self.codes(primary))
        visual={"decisions":[{"obs_id":ferrule["obs_id"],
            "finding":{"connection_visible":True,"parent_device_obs_id":"D99","row":"lower"},
            "tasks":[{"task":"association","outcome":"confirmed","review_required":False}]}]}
        result=compare_image(r,o,"ref","image",verification=visual,observed_spatial=spatial)
        self.assertNotIn("WRONG_FERRULE_ID",self.codes(result))
        self.assertTrue(result["gaps"])

class WorkflowTests(TransactionTestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=self.temp.name))
        self.enterContext(patch.object(inspection_worker,"resume_pending"))
        self.enterContext(patch("webapp.services.worker.resume_pending"))
        self.project=projects.create_project("Amazon")
        self.vertical=verticals.create_vertical(self.project.id,"P-001","V-01","Admin")
        self.meta=asyncio.run(metadata())
        self.ref=references.prepare_image(vertical_id=self.vertical.id,device_name="Main",
            upload=SimpleUploadedFile("panel.png",image_bytes()),box=dict(x=0,y=0,width=900,height=600),
            submission_key=uuid.uuid4())
        job=references.freeze_batch(self.vertical.id,uuid.uuid4())
        job.state="completed"; job.save()
        self.ref.refresh_from_db()
        self.ref.state="completed"; self.ref.metadata=self.meta; self.ref.annotated_path=self.ref.crop_path
        self.ref.save()
        self.session=inspection.start_session(self.project.id,"P-002","Inspector")

    def prepare(self,session=None,ref=None,replace=None):
        return inspection.prepare(session or self.session,"v-01",(ref or self.ref).id,
            SimpleUploadedFile("panel.png",image_bytes()),dict(x=0,y=0,width=900,height=600),uuid.uuid4(),replace)

    def test_preparation_isolation_binding_and_exact_open(self):
        with patch.object(inspection_worker,"dispatch") as dispatch:
            a=self.prepare(); b=self.prepare(); c=self.prepare(replace=a.id)
            self.assertFalse(InspectionImage.objects.filter(pk=a.id).exists())
            inspection.remove(self.session,b.id)
            dispatch.assert_not_called()
        key=uuid.uuid4(); batch=inspection.submit(self.session,c.batch_id,key)
        self.assertEqual(inspection.submit(self.session,c.batch_id,key).id,batch.id)
        self.assertEqual(batch.reference_snapshot[0]["id"],str(self.ref.id))
        with self.assertRaises(InspectionImage.DoesNotExist): inspection.remove(self.session,c.id)
        other=inspection.start_session(self.project.id,"P-003","Other")
        with self.assertRaises(InspectionImage.DoesNotExist): inspection.remove(other,c.id)
        with patch.object(inspection_worker,"dispatch"):
            response=self.client.get(reverse("inspection"))
            self.assertEqual(response.status_code,200)
            url=__import__("webapp.inspection_views",fromlist=["batch_url"]).batch_url(batch)
            self.assertContains(self.client.get(url),"P-002")
        self.assertEqual(self.client.get(reverse("inspection-results"),{"batch":"invalid"}).status_code,404)

    def test_worker_mocked_inference_and_results(self):
        image=self.prepare(); batch=inspection.submit(self.session,image.batch_id,uuid.uuid4())
        async def open_mock(cfg): return await client_for(primary_response()).open()
        with patch.object(inspection_worker,"engine_settings",return_value=config()), patch.object(inspection_worker,"open_client",open_mock):
            inspection_worker.run(batch.id)
        batch.refresh_from_db()
        self.assertEqual(batch.state,"completed")
        self.assertEqual(batch.verdict,"MATCH")
        self.assertEqual(batch.comparison.report["summary"],"No defects detected.")
        self.assertContains(self.client.get(reverse("inspection-results"),{"batch":batch.id}),"No defects detected.")
        self.assertContains(self.client.get(reverse("inspection"),{"session":self.session.id,"vertical":"v-01"}),"V-01")

    def test_conflicting_reference_sets_and_cross_project(self):
        other=projects.create_project("Other")
        ov=verticals.create_vertical(other.id,"P-001","V-01","Admin")
        self.assertEqual(inspection.eligible_sets(other),{})
        with self.assertRaises(ValueError):
            inspection.prepare(self.session,"v-01",uuid.uuid4(),SimpleUploadedFile("p.png",image_bytes()),{},uuid.uuid4())
        from webapp.models import ProcessingJob, ReferenceImage
        second=ProcessingJob.objects.create(vertical=self.vertical,request_key=uuid.uuid4(),state="completed")
        ReferenceImage.objects.create(vertical=self.vertical,job=second,submission_key=uuid.uuid4(),
            device_name="Conflict",original_path="x",crop_path="x",crop_box={},original_sha256="a"*64,
            crop_sha256="a"*64,annotated_path="x",metadata=self.meta,state="completed")
        self.assertNotIn("v-01",inspection.eligible_sets(self.project))
        with self.assertRaises(ValueError): self.prepare()







    def test_http_workflow_and_reference_choice(self):
        response=self.client.post(reverse("inspection-start"),{"project":self.project.id,
            "panel_id":"P-009","inspector_name":"Alex"})
        self.assertEqual(response.status_code,302)
        from webapp.inspection_models import InspectionSession
        session=InspectionSession.objects.get(panel_id="P-009")
        response=self.client.post(reverse("inspection-prepare",args=[session.id]),{
            "vertical":"v-01","reference":self.ref.id,"submission_key":uuid.uuid4(),
            "crop":json.dumps(dict(x=10,y=20,width=800,height=500)),
            "image":SimpleUploadedFile("panel.png",image_bytes(),content_type="image/png")})
        self.assertEqual(response.status_code,200)
        image=InspectionImage.objects.get(pk=response.json()["id"])
        self.assertEqual(image.crop_box["width"],800)
        with patch.object(inspection_worker,"dispatch") as dispatch:
            response=self.client.post(reverse("inspection-submit",args=[session.id,image.batch_id]),
                {"request_key":uuid.uuid4()})
            self.assertTrue(response.json()["ok"]); dispatch.assert_called_once()
        batch=InspectionBatch.objects.get(pk=image.batch_id)
        self.assertEqual(self.client.post(reverse("inspection-remove",args=[session.id,image.id])).status_code,400)
        self.assertEqual(self.client.get(reverse("inspection-results"),{"batch":batch.id,"project":uuid.uuid4()}).status_code,404)
        from webapp.models import ProcessingJob,ReferenceImage
        job=ProcessingJob.objects.create(vertical=self.vertical,request_key=uuid.uuid4(),state="completed")
        ReferenceImage.objects.create(vertical=self.vertical,job=job,submission_key=uuid.uuid4(),
            device_name="Conflict",original_path="x",crop_path="x",crop_box={},original_sha256="a"*64,
            crop_sha256="a"*64,annotated_path="x",metadata=self.meta,state="completed")
        self.assertNotIn("v-01",inspection.eligible_sets(self.project))
        self.assertContains(self.client.get(reverse("setup")),"Canonical Golden Reference")
        response=self.client.post(reverse("reference-choice",args=[self.project.id]),
            {"vertical":"v-01","job":self.ref.job_id})
        self.assertTrue(response.json()["ok"])
        self.project.refresh_from_db()
        self.assertEqual(inspection.eligible_sets(self.project)["v-01"][0].id,self.ref.id)
        self.assertEqual(batch.reference_snapshot[0]["id"],str(self.ref.id))
        projects.archive_project(self.project)
        self.assertEqual(self.client.get(reverse("inspection-results"),{"batch":batch.id}).status_code,200)

    def test_failure_retry_and_frozen_reference(self):
        image=self.prepare(); batch=inspection.submit(self.session,image.batch_id,uuid.uuid4())
        async def bad_open(cfg):
            async def fail(request): return httpx.Response(503,json={"error":{"message":"temporary"}})
            return await AbbyClient(cfg,transport=httpx.MockTransport(fail)).open()
        async def good_open(cfg): return await client_for(primary_response()).open()
        with patch.object(inspection_worker,"engine_settings",return_value=config()):
            with patch.object(inspection_worker,"open_client",bad_open):
                inspection_worker.run(batch.id)
            batch.refresh_from_db()
            self.assertEqual(batch.state,"failed")
            self.assertEqual(batch.verdict,"")
            original=batch.reference_snapshot
            self.ref.metadata={}; self.ref.save(update_fields=["metadata"])
            inspection_worker.retry(batch.id)
            with patch.object(inspection_worker,"open_client",good_open):
                inspection_worker.run(batch.id)
        batch.refresh_from_db()
        self.assertEqual(batch.verdict,"MATCH")
        self.assertEqual(batch.reference_snapshot,original)




    def test_offline_recomparison_preserves_original_and_evidence(self):
        from webapp.services.recomparison import recompute
        from webapp.services.inspection import hash_json
        async def reference_evidence():
            async with client_for(primary_response()) as client:
                return await perception.generate_reference(image_bytes(),client,config())
        primary,verification,_,_=asyncio.run(reference_evidence())
        self.ref.metadata=primary; self.ref.verification=verification
        self.ref.save(update_fields=["metadata","verification"])
        image=self.prepare(); batch=inspection.submit(self.session,image.batch_id,uuid.uuid4())
        async def open_mock(cfg): return await client_for(primary_response()).open()
        with patch.object(inspection_worker,"engine_settings",return_value=config()), patch.object(inspection_worker,"open_client",open_mock):
            inspection_worker.run(batch.id)
        batch.refresh_from_db(); image.refresh_from_db()
        old=batch.comparison.report; old_hash=batch.comparison.sha256
        original_evidence=copy.deepcopy(image.evidence)
        self.assertEqual(hash_json(old),old_hash)
        with patch.object(inspection_worker,"open_client",side_effect=AssertionError("No network")):
            result=recompute(batch.id)
            self.assertEqual(result["verdict"],"MATCH")
            batch.comparison.refresh_from_db()
            self.assertEqual(batch.comparison.sha256,old_hash)
            result=recompute(batch.id,apply=True)
        self.assertEqual(result["previous_result"]["report"],old)
        self.assertEqual(result["previous_result"]["sha256"],old_hash)
        image.refresh_from_db()
        self.assertEqual(image.evidence,original_evidence)

    def test_recomparison_rejects_corrupted_report(self):
        from webapp.services.recomparison import recompute
        image=self.prepare(); batch=inspection.submit(self.session,image.batch_id,uuid.uuid4())
        async def open_mock(cfg): return await client_for(primary_response()).open()
        with patch.object(inspection_worker,"engine_settings",return_value=config()), patch.object(inspection_worker,"open_client",open_mock):
            inspection_worker.run(batch.id)
        batch.refresh_from_db()
        from webapp.inspection_models import InspectionComparison
        InspectionComparison.objects.filter(batch=batch).update(sha256="0"*64)
        with self.assertRaisesRegex(ValueError,"integrity"):
            recompute(batch.id,apply=True)
