"""Primary electrical comparison, optional fallback and offline recovery."""
import asyncio
import copy
import io
from PIL import Image, ImageFilter, ImageEnhance
import tempfile
import uuid
from unittest.mock import AsyncMock, patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from inspection_engine import PerceptionV2
from spatial_engine import analyze_spatial
from webapp.services import inspection, inspection_worker, projects, references, verticals
from webapp.services.comparison import compare_image, supported_ferrule
from webapp.services.coverage import aggregate_evidence
from webapp.services.evidence_comparison import safe_optional
from webapp.services.recomparison import recompute
from .fixtures import image_bytes, primary_response
from .test_correspondence import terminal_fixture, box
from .test_inspection import client_for, config, metadata


class PrimaryComparisonTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ref=terminal_fixture(asyncio.run(metadata()))

    def report(self, observed, reference=None):
        return compare_image(reference or self.ref,observed,"ref","image")

    def verdict(self, result):
        return aggregate_evidence([dict(image_id="image",reference_id="ref",state="completed",
            comparison=result)],[dict(id="ref")])["verdict"]

    def test_terminal_blocks_outside_secondary_geometry_gate_match(self):
        reference=copy.deepcopy(self.ref)
        for d,dx in zip(reference["devices"][:2],(100,110)):
            for f in [*d["upper"],*d["lower"]]:
                x,y,r,b=f["box_px"]
                box(f,[x+dx,y,r+dx,b])
        result=self.report(copy.deepcopy(reference),reference)
        self.assertEqual(len(result["rows"]),26)
        self.assertTrue(all(r["result"]=="Match" for r in result["rows"]))
        self.assertEqual(result["findings"],[])
        self.assertEqual(self.verdict(result),"MATCH")
        self.assertFalse(any("association" in r["observation"].lower() for r in result["rows"]))

    def test_partial_body_with_visible_features_is_compared(self):
        observed=copy.deepcopy(self.ref)
        d=observed["devices"].pop(1)
        d["visibility"].update(status="partial",estimated_fraction=.5)
        d["boundary"]="uncertain"
        observed["partial_devices"].append(d)
        observed["device_count"]=len(observed["devices"])
        result=self.report(observed)
        self.assertEqual(len(result["correspondence"]),3)
        self.assertEqual(sum(r["result"]=="Match" for r in result["rows"]),26)
        self.assertEqual(self.verdict(result),"MATCH")

    def test_boundary_warning_can_be_resolved_by_local_structure(self):
        observed=copy.deepcopy(self.ref)
        observed["devices"][1]["boundary"]="ambiguous"
        result=self.report(observed)
        self.assertEqual(len(result["correspondence"]),3)
        self.assertEqual(self.verdict(result),"MATCH")

    def test_unresolved_extra_cannot_be_hidden_by_a_complete_view(self):
        good=self.report(self.ref)
        observed=copy.deepcopy(self.ref)
        extra=copy.deepcopy(observed["devices"][0]["upper"][0])
        extra.update(obs_id="extra",parent_device_id=None,candidate_parent_device_id=None,
            association="unassigned",row="unassigned",box_px=[20,20,40,40],
            box_ai=[22,33,44,67])
        observed["unassigned"].append(extra)
        uncertain=self.report(observed)
        result=aggregate_evidence([dict(image_id="a",reference_id="ref",state="completed",comparison=good),
            dict(image_id="b",reference_id="ref",state="completed",comparison=uncertain)],[dict(id="ref")])
        self.assertNotEqual(result["verdict"],"MATCH")

    def test_partial_terminal_region_does_not_pass_as_complete(self):
        observed=copy.deepcopy(self.ref)
        observed["devices"][1]["rows"]["upper"]="partial"
        result=self.report(observed)
        self.assertFalse(result["terminal_coverage"]["D2:upper"])
        self.assertNotEqual(self.verdict(result),"MATCH")
        self.assertEqual(sum(r["result"]=="Match" for r in result["rows"]),26)
        full=self.report(self.ref)
        combined=aggregate_evidence([dict(image_id="a",reference_id="ref",state="completed",comparison=result),
            dict(image_id="b",reference_id="ref",state="completed",comparison=full)],[dict(id="ref")])
        self.assertEqual(combined["verdict"],"MATCH")

    def test_one_unresolved_ferrule_preserves_other_matches_and_defects(self):
        observed=copy.deepcopy(self.ref)
        observed["devices"][0]["upper"][0].update(association="uncertain",parent_device_id=None,
            candidate_parent_device_id="D1")
        observed["devices"][2]["lower"][0]["text"]="WRONG-42"
        result=self.report(observed)
        self.assertIn("WRONG_FERRULE_ID",[f["code"] for f in result["findings"]])
        self.assertGreater(sum(r["result"]=="Match" for r in result["rows"]),20)
        self.assertEqual(self.verdict(result),"DEFECT")

    def test_primary_association_ignores_geometry_only_disagreement(self):
        p=PerceptionV2.model_validate(self.ref)
        f=p.devices[0].upper[0]
        spatial=dict(associations=[dict(obs_id=f.obs_id,status="conflicting")])
        self.assertTrue(supported_ferrule(f,"D1","upper"))
        result=compare_image(self.ref,self.ref,"ref","image",observed_spatial=spatial)
        self.assertEqual(self.verdict(result),"MATCH")
        visual=dict(decisions=[dict(obs_id=f.obs_id, finding=dict(connection_visible=True,
            parent_device_obs_id="D2",row="lower"),tasks=[dict(task="association",
            outcome="confirmed",review_required=False)])])
        self.assertFalse(supported_ferrule(f,"D1","upper",visual))

    def test_unverified_primary_association_stays_unresolved(self):
        observed=copy.deepcopy(self.ref)
        d=observed["devices"][0]
        d["upper"][0].update(association="uncertain",parent_device_id=None,candidate_parent_device_id="D1")
        d["upper"][0]["text"]="WRONG-42"
        result=self.report(observed)
        self.assertNotIn("WRONG_FERRULE_ID",[f["code"] for f in result["findings"]])
        self.assertNotEqual(self.verdict(result),"MATCH")
        self.assertFalse(any(r["observation"] in ("Upper association","Lower association") for r in result["rows"]))

    def test_invalid_optional_evidence_is_discarded(self):
        p=PerceptionV2.model_validate(self.ref)
        spatial=analyze_spatial(p).model_dump(mode="json")
        spatial["integrity_sha256"]="0"*64
        self.assertEqual(safe_optional(p,spatial,{}),(None,{}))
        self.assertEqual(safe_optional(p,None,{"decisions":[{}]}),(None,{}))

    def test_conflicting_photographs_cannot_be_covered_by_another_match(self):
        good=self.report(self.ref)
        other=copy.deepcopy(self.ref)
        other["devices"][0]["device_id"]["text"]="BAD-42"
        bad=self.report(other)
        result=aggregate_evidence([dict(image_id="a",reference_id="ref",state="completed",comparison=good),
            dict(image_id="b",reference_id="ref",state="completed",comparison=bad)],[dict(id="ref")])
        self.assertNotEqual(result["verdict"],"MATCH")
        self.assertEqual(result["findings"],[])
        self.assertTrue(result["coverage"]["ref"]["unresolved"])


class PrimaryWorkflowTests(TransactionTestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=temp.name))
        self.enterContext(patch.object(inspection_worker,"resume_pending"))
        self.enterContext(patch("webapp.services.worker.resume_pending"))
        self.project=projects.create_project("NVIDIA")
        self.vertical=verticals.create_vertical(self.project.id,"PNL-01","V-01","Admin")
        self.ref=references.prepare_image(vertical_id=self.vertical.id,device_name="Terminal Block",
            upload=SimpleUploadedFile("panel.png",image_bytes()),box=dict(x=0,y=0,width=900,height=600),
            submission_key=uuid.uuid4())
        job=references.freeze_batch(self.vertical.id,uuid.uuid4())
        job.state="completed"; job.save()
        self.ref.refresh_from_db()
        self.ref.state="completed"; self.ref.metadata=asyncio.run(metadata())
        self.ref.annotated_path=self.ref.crop_path; self.ref.save()
        self.session=inspection.start_session(self.project.id,"PNL-02","Inspector")

    def batch(self, data=None):
        image=inspection.prepare(self.session,"v-01",self.ref.id,SimpleUploadedFile("panel.png",data or image_bytes()),
            dict(x=0,y=0,width=900,height=600),uuid.uuid4())
        return inspection.submit(self.session,image.batch_id,uuid.uuid4())

    def run_batch(self,batch,raw):
        async def open_mock(cfg): return await client_for(raw).open()
        with patch.object(inspection_worker,"engine_settings",return_value=config()), \
             patch.object(inspection_worker,"open_client",open_mock):
            inspection_worker.run(batch.id)
        batch.refresh_from_db()

    def test_uninspected_panel_keeps_project_neutral(self):
        batch=self.batch()
        self.run_batch(batch,primary_response())
        page=self.client.get(reverse("inspection-results"),{"batch":batch.id})
        group=list(page.context["groups"])[0]
        self.assertEqual(group["quality"],"unknown")
        self.assertEqual(group["panels"][0]["quality"],"match")

    def test_result_hierarchy_preserves_sibling_status_and_uninspected_scope(self):
        from webapp.inspection_models import InspectionComparison
        self.ref.metadata=terminal_fixture(self.ref.metadata); self.ref.save()
        batch=self.batch()
        image=batch.images.get()
        observed=copy.deepcopy(self.ref.metadata)
        observed["devices"][1]["lower"][1]["text"]="WRONG-42"
        comparison=compare_image(self.ref.metadata,observed,str(self.ref.id),str(image.id))
        report=aggregate_evidence([dict(image_id=str(image.id),reference_id=str(self.ref.id),
            state="completed",comparison=comparison)],batch.reference_snapshot)
        report["reference_snapshot_sha256"]=inspection.hash_json(batch.reference_snapshot)
        InspectionComparison.objects.create(batch=batch,report=report,sha256=inspection.hash_json(report))
        batch.state="completed"; batch.verdict=report["verdict"]; batch.summary=report["summary"]
        batch.finished_at=timezone.now(); batch.save()
        page=self.client.get(reverse("inspection-results"),{"batch":batch.id})
        self.assertEqual(page.status_code,200)
        group=list(page.context["groups"])[0]
        self.assertEqual(group["quality"],"defect")
        panel=group["panels"][0]
        self.assertEqual(panel["quality"],"defect")
        vertical=panel["rows"][0]
        self.assertEqual(vertical["quality"],"defect")
        devices=vertical["details"][0]["images"][0]["devices"]
        self.assertEqual([d["quality"] for d in devices],["match","defect","match"])
        self.assertEqual(sum(bool(r["code"]) for d in devices for r in d["rows"]),1)
        self.assertContains(page,"Wrong Ferrule ID")
        self.assertContains(page,'class="match"')
        self.assertContains(page,'class="defect"')
        self.assertContains(self.client.get(reverse("inspection")),"Wrong Ferrule ID (1)")

    def test_optional_failure_keeps_confirmed_results_and_offline_republication(self):
        batch=self.batch()
        raw=primary_response()
        raw["devices"][0]["type"]="fuse"
        raw["devices"][0]["upper"][0].update(text=None,status="unreadable")
        with patch.object(inspection_worker,"analyze_spatial",side_effect=RuntimeError("optional")):
            self.run_batch(batch,raw)
        self.assertEqual(batch.verdict,"DEFECT")
        image=batch.images.get()
        self.assertEqual(image.state,"completed")
        self.assertIsNone(image.evidence["spatial"])
        self.assertIn("WRONG_DEVICE_TYPE",[f["code"] for f in batch.comparison.report["findings"]])
        old=copy.deepcopy(batch.comparison.report)
        with patch.object(inspection_worker,"open_client",side_effect=AssertionError("No network")):
            dry=recompute(batch.id)
            self.assertEqual(dry["verdict"],"DEFECT")
            batch.comparison.refresh_from_db()
            self.assertEqual(batch.comparison.report,old)
            published=recompute(batch.id,apply=True)
        self.assertEqual(published["previous_result"]["report"],old)
        image.refresh_from_db()
        self.assertIsNone(image.evidence["spatial"])

    def test_adaptive_failure_keeps_primary_comparisons(self):
        batch=self.batch()
        raw=primary_response()
        raw["devices"][0]["type"]="fuse"
        raw["devices"][0]["upper"][0].update(text=None,status="unreadable")
        with patch.object(inspection_worker,"verify_existing",new=AsyncMock(side_effect=RuntimeError("optional"))):
            self.run_batch(batch,raw)
        self.assertEqual(batch.verdict,"DEFECT")
        self.assertIn("WRONG_DEVICE_TYPE",[f["code"] for f in batch.comparison.report["findings"]])
        self.assertFalse(batch.comparison.report["complete"])

    def test_primary_match_does_not_request_optional_processing(self):
        batch=self.batch()
        with patch.object(inspection_worker,"analyze_spatial",side_effect=AssertionError("unnecessary")) as spatial, \
             patch.object(inspection_worker,"verify_existing",new=AsyncMock()) as adaptive:
            self.run_batch(batch,primary_response())
        spatial.assert_not_called()
        adaptive.assert_not_awaited()
        self.assertEqual(batch.verdict,"MATCH")
        self.assertEqual(recompute(batch.id)["verdict"],"MATCH")

    def test_quality_warning_does_not_stop_inspection(self):
        img=Image.open(io.BytesIO(image_bytes())).filter(ImageFilter.GaussianBlur(5))
        img=ImageEnhance.Brightness(img).enhance(.65)
        buf=io.BytesIO(); img.save(buf,format="PNG")
        batch=self.batch(buf.getvalue())
        self.run_batch(batch,primary_response())
        self.assertEqual(batch.verdict,"MATCH")
        image=batch.images.get()
        self.assertEqual(image.state,"completed")
        self.assertTrue(image.evidence["primary"]["image_quality"]["warnings"])
        self.assertGreater(batch.comparison.report["coverage"][str(self.ref.id)]["resolved"],0)

    def test_failed_absence_verification_preserves_other_findings(self):
        batch=self.batch()
        raw=primary_response()
        raw["devices"][0]["type"]="fuse"
        raw["devices"][0]["upper"]=[]
        with patch.object(inspection_worker,"verify_absences",new=AsyncMock(side_effect=RuntimeError("optional"))):
            self.run_batch(batch,raw)
        self.assertEqual(batch.verdict,"DEFECT")
        self.assertIn("WRONG_DEVICE_TYPE",[f["code"] for f in batch.comparison.report["findings"]])

    def test_snapshot_identity_is_enforced(self):
        batch=self.batch()
        self.run_batch(batch,primary_response())
        batch.refresh_from_db()
        batch.reference_snapshot[0]["crop_sha256"]="0"*64
        batch.save(update_fields=["reference_snapshot"])
        with self.assertRaisesRegex(ValueError,"integrity"):
            recompute(batch.id,apply=True)
