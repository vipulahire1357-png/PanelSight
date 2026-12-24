"""HTTP workflow with the existing workers and mocked ABBY transport."""
import json
import tempfile
import uuid
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TransactionTestCase, override_settings
from django.urls import reverse

from webapp.models import ReferenceImage, ProcessingJob
from webapp.inspection_models import InspectionBatch
from webapp.services import worker, inspection_worker
from .fixtures import image_bytes, primary_response
from .test_inspection import client_for, config


class ElectricalWorkflowTests(TransactionTestCase):
    def test_multiple_reference_and_inspection_images(self):
        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            def upload():
                return SimpleUploadedFile("panel.png", image_bytes(), content_type="image/png")
            def post(name, args=(), data=None):
                response=self.client.post(reverse(name,args=args),data or {})
                self.assertEqual(response.status_code,200,response.content[:300])
                self.assertTrue(response.json()["ok"])
                return response.json()
            project=post("project-create",data={"name":"Workflow"})
            vertical=post("vertical-create",data={"project":project["id"],"panel_id":"P1",
                "vertical_id":"V1","admin_name":"Admin"})
            crop=json.dumps(dict(x=0,y=0,width=900,height=600))
            refs=[]
            for name in ("Group A","Group B"):
                refs.append(post("image-prepare",[vertical["id"]],dict(device_name=name,
                    submission_key=uuid.uuid4(),crop=crop,image=upload()))["id"])
            async def open_mock(cfg):
                return await client_for(primary_response()).open()
            with patch.object(worker,"dispatch"), patch.object(worker,"engine_settings",return_value=config()), \
                    patch.object(worker,"open_client",open_mock):
                job=post("generate",[vertical["id"]],{"request_key":uuid.uuid4()})["job"]
                worker.run_job(job)
            self.assertEqual(ProcessingJob.objects.get(pk=job).state,"completed")
            self.assertEqual(ReferenceImage.objects.filter(job_id=job,state="completed").count(),2)
            start=self.client.post(reverse("inspection-start"),dict(project=project["id"],panel_id="P2",
                inspector_name="Inspector"))
            self.assertEqual(start.status_code,302)
            from webapp.inspection_models import InspectionSession, InspectionImage
            session=InspectionSession.objects.get(project_id=project["id"],panel_id="P2")
            images=[]
            for ref in refs:
                images.append(post("inspection-prepare",[session.id],dict(vertical="v1",reference=ref,
                    submission_key=uuid.uuid4(),crop=crop,image=upload()))["id"])
            batch_id=InspectionImage.objects.get(pk=images[0]).batch_id
            with patch.object(inspection_worker,"dispatch"), \
                    patch.object(inspection_worker,"engine_settings",return_value=config()), \
                    patch.object(inspection_worker,"open_client",open_mock):
                post("inspection-submit",[session.id,batch_id],{"request_key":uuid.uuid4()})
                inspection_worker.run(batch_id)
            batch=InspectionBatch.objects.get(pk=batch_id)
            self.assertEqual(batch.verdict,"MATCH")
            self.assertEqual({r["id"] for r in batch.reference_snapshot},set(refs))
            self.assertEqual(len(batch.comparison.report["images"]),2)
            page=self.client.get(reverse("inspection-results"),{"batch":batch_id})
            self.assertContains(page,"Group A")
            self.assertContains(page,"Group B")
            self.assertContains(page,"No defects detected.")

