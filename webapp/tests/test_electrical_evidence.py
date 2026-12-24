"""Electrical scope and reference validation using the existing mocked ABBY transport."""
import asyncio
import copy
from types import SimpleNamespace

from django.test import SimpleTestCase
from inspection_engine import PerceptionV2
from webapp.services.perception import generate_reference, display_perception, reference_complete
from webapp.services.evidence_comparison import compare_evidence
from webapp.services.comparison import apply_absences
from .fixtures import image_bytes, primary_response
from .test_inspection import client_for, config


def wall_label(text, box):
    return dict(kind="device_label", row="unassigned", text=text, box=box, status="ok", candidates=[],
                visibility="present", area="visible", absence_evidence=False, label_surface="background")


async def generate(raw):
    async with client_for(raw) as client:
        p,v,annotation,incomplete=await generate_reference(image_bytes(), client, config())
    from spatial_engine import analyze_spatial
    v["spatial"]=analyze_spatial(p,image=image_bytes()).model_dump(mode="json")
    return p,v,annotation,incomplete


def association_decision(obs_id, parent, side):
    return dict(obs_id=obs_id, finding=dict(parent_device_obs_id=parent, row=side, connection_visible=True),
                tasks=[dict(task="association", outcome="resolved", review_required=False)])


class ElectricalEvidenceTests(SimpleTestCase):
    def test_background_labels_do_not_block_reference_or_comparison(self):
        expected, verification, _, incomplete = asyncio.run(generate(primary_response()))
        self.assertFalse(incomplete)
        for labels in (["Q1"], ["OTHER"], ["Q1", "OTHER", "Q1"]):
            with self.subTest(labels=labels):
                raw=primary_response()
                raw["unassigned"]=[wall_label(t,[50,50+i*100,120,100+i*100]) for i,t in enumerate(labels)]
                observed, ev, _, incomplete=asyncio.run(generate(raw))
                self.assertFalse(incomplete)
                self.assertEqual(len(observed["unassigned"]),len(labels))
                effective=display_perception(observed,ev["adaptive"],ev["spatial"])
                self.assertEqual(effective.unassigned,[])
                result,_=compare_evidence(dict(id="ref",metadata=expected,verification=verification),
                    PerceptionV2.model_validate(observed),ev["adaptive"],ev["spatial"],"im")
                self.assertEqual(result["findings"],[])
                self.assertTrue(all(r["result"]=="Match" for r in result["rows"]))

    def test_wall_label_never_replaces_missing_or_wrong_device_label(self):
        ref, rv, _, _=asyncio.run(generate(primary_response()))
        for label, expected_code in (("absent","MISSING_DEVICE_LABEL"),("wrong","WRONG_DEVICE_LABEL")):
            raw=primary_response()
            raw["unassigned"]=[wall_label("Q1",[50,50,120,100])]
            d=raw["devices"][0]["label"]
            if label=="absent":
                d.update(text=None,box=None,status="unavailable",visibility="absent",area="visible",
                         absence_evidence=True,label_surface=None)
            else:
                d.update(text="Q9",label_surface="device")
            observed, ev, _, _=asyncio.run(generate(raw))
            result,_=compare_evidence(dict(id="ref",metadata=ref,verification=rv),
                PerceptionV2.model_validate(observed),ev["adaptive"],ev["spatial"],"im")
            if label=="absent":
                self.assertEqual(result["findings"],[])
                self.assertTrue(any(p["kind"]=="device_label" for p in result["pending"]))
                apply_absences(result,SimpleNamespace(require_integrity=lambda:None,
                    decisions=[SimpleNamespace(target_id="0",outcome="confirmed_empty")]),"ref","im")
            self.assertEqual([f["code"] for f in result["findings"]],[expected_code])

    def test_overlapping_wall_label_cannot_be_a_device_label(self):
        raw=primary_response()
        raw["devices"][0]["label"]["label_surface"]="background"
        primary, ev, _, incomplete=asyncio.run(generate(raw))
        self.assertFalse(incomplete)
        effective=display_perception(primary,ev["adaptive"],ev["spatial"])
        self.assertIsNone(effective.devices[0].device_id.text)
        self.assertEqual(effective.devices[0].device_id.label_visibility,"uncertain")
        self.assertEqual(primary["devices"][0]["device_id"]["text"],"Q1")

    def test_unresolved_electrical_observation_is_preserved_without_blocking_generation(self):
        raw=primary_response()
        extra=copy.deepcopy(raw["devices"][0]["upper"][0])
        extra.update(kind="ferrule",row="unassigned",text="EXTRA")
        extra["box"]=[20,20,70,80]
        raw["unassigned"]=[extra]
        p,ev,_,incomplete=asyncio.run(generate(raw))
        self.assertFalse(incomplete)
        self.assertTrue(display_perception(p,ev["adaptive"],ev["spatial"]).unassigned)

    def test_accepted_association_retains_expected_and_extra_ferrules(self):
        ref,rv,_,_=asyncio.run(generate(primary_response()))
        for extra in (False,True):
            raw=primary_response()
            if extra:
                ferrule=copy.deepcopy(raw["devices"][0]["upper"][0])
                ferrule.update(text="EXTRA",box=[20,720,100,790])
            else:
                ferrule=raw["devices"][0]["upper"].pop()
            ferrule.update(kind="ferrule",row="unassigned")
            raw["unassigned"]=[ferrule]
            p,ev,_,_=asyncio.run(generate(raw))
            obs=p["unassigned"][0]["obs_id"]
            adaptive=dict(decisions=[association_decision(obs,"D01","upper")])
            # Supply an accepted, source-bound decision as produced by the existing verifier.
            effective=display_perception(p,adaptive)
            self.assertEqual(effective.unassigned,[])
            self.assertEqual(len(effective.devices[0].upper),2 if extra else 1)
            result,_=compare_evidence(dict(id="ref",metadata=ref,verification=rv),
                PerceptionV2.model_validate(p),adaptive,ev["spatial"],"im")
            self.assertEqual([f["code"] for f in result["findings"]],["EXTRA_FERRULE"] if extra else [])
            self.assertFalse(any(t["kind"]=="ferrule_position" for t in result["pending"]))

    def test_duplicates_use_physical_identity_and_preserve_distinct_same_text(self):
        raw=primary_response()
        first=raw["devices"][0]["upper"][0]
        duplicate=copy.deepcopy(first); duplicate.update(kind="ferrule",row="unassigned")
        raw["unassigned"]=[duplicate]
        p,ev,_,incomplete=asyncio.run(generate(raw))
        self.assertFalse(incomplete)
        effective=display_perception(p,ev["adaptive"],ev["spatial"])
        self.assertEqual(len(effective.devices[0].upper),1)
        self.assertEqual(effective.unassigned,[])
        self.assertEqual(len(p["unassigned"]),1)
        distinct=copy.deepcopy(first); distinct["box"]=[20,720,100,790]
        raw["unassigned"]=[]
        raw["devices"][0]["upper"].append(distinct)
        p,ev,_,_=asyncio.run(generate(raw))
        self.assertEqual(len(display_perception(p,ev["adaptive"],ev["spatial"]).devices[0].upper),2)

    def test_reference_rejects_truncated_or_invalid_evidence(self):
        p,ev,_,_=asyncio.run(generate(primary_response()))
        primary=PerceptionV2.model_validate(p)
        effective=display_perception(primary,ev["adaptive"],ev["spatial"])
        self.assertTrue(reference_complete(primary))
        primary.raw_provider_evidence.truncated=True
        self.assertFalse(reference_complete(primary))
        primary.raw_provider_evidence.truncated=False
        primary.issues.append(type(primary.issues[0])(code="LIMIT_EXCEEDED",message="limit") if primary.issues else
            __import__("inspection_engine.v2_schemas",fromlist=["V2Issue"]).V2Issue(code="LIMIT_EXCEEDED",message="limit"))
        self.assertFalse(reference_complete(primary))

    def test_unassigned_physical_device_is_validated_as_a_device(self):
        raw=primary_response(True)
        device=raw["devices"].pop()
        device["kind"]="device"
        raw["unassigned"]=[device,wall_label("Q2",[20,20,70,80])]
        p,ev,_,incomplete=asyncio.run(generate(raw))
        self.assertFalse(incomplete)
        self.assertEqual(len(p["devices"]),2)
        self.assertEqual(len(p["unassigned"]),1)
        self.assertTrue(any(d["source_path"]=="unassigned[0]" for d in p["devices"]))
        self.assertEqual(len(display_perception(p,ev["adaptive"],ev["spatial"]).devices),2)

    def test_vmr_is_detected_without_selected_name(self):
        raw=primary_response()
        raw["devices"][0].update(type="vmr",boundary_evidence="physical_structure")
        p,ev,_,incomplete=asyncio.run(generate(raw))
        self.assertFalse(incomplete)
        self.assertEqual(p["devices"][0]["device_type"],"vmr")
        self.assertEqual(len(ev["spatial"]["frames"]),1)

    def test_wall_overlap_does_not_replace_an_attached_label(self):
        raw=primary_response()
        raw["devices"][0]["label"]["label_surface"]="device"
        wall=wall_label("Q1",raw["devices"][0]["label"]["box"])
        raw["unassigned"]=[wall]
        p,ev,_,incomplete=asyncio.run(generate(raw))
        self.assertFalse(incomplete)
        effective=display_perception(p,ev["adaptive"],ev["spatial"])
        self.assertEqual(effective.devices[0].device_id.text,"Q1")
        self.assertEqual(effective.unassigned,[])

    def test_accepted_association_is_used_for_reference_eligibility(self):
        raw=primary_response()
        ferrule=raw["devices"][0]["upper"].pop()
        ferrule.update(kind="ferrule",row="unassigned")
        raw["unassigned"]=[ferrule]
        p,ev,_,_=asyncio.run(generate(raw))
        primary=PerceptionV2.model_validate(p)
        obs=p["unassigned"][0]["obs_id"]
        adaptive=dict(decisions=[association_decision(obs,"D01","upper")])
        effective=display_perception(primary,adaptive,ev["spatial"])
        self.assertTrue(reference_complete(primary))
        self.assertTrue(reference_complete(primary))
        self.assertTrue(display_perception(primary,{},ev["spatial"]).unassigned)

    def test_unassigned_device_can_be_an_extra(self):
        from webapp.services.comparison import compare_image
        ref_raw=primary_response(True)
        observed=copy.deepcopy(ref_raw)
        device=copy.deepcopy(observed["devices"][0])
        device["kind"]="device"
        device["label"].update(text="Q3",box=[420,480,580,520],label_surface="device")
        device["box"]=[250,440,750,560]
        device["upper"][0].update(text="Q3-1",box=[50,440,200,560])
        device["lower"][0].update(text="Q3-2",box=[800,440,950,560])
        observed["unassigned"]=[device,wall_label("Q3",[20,20,70,80])]
        ref,_,_,_=asyncio.run(generate(ref_raw))
        p,ev,_,_=asyncio.run(generate(observed))
        effective=display_perception(p,ev["adaptive"],ev["spatial"]).model_dump(mode="json")
        result=compare_image(ref,effective,"ref","im")
        self.assertEqual(len(effective["devices"]),3)
        self.assertIn("EXTRA_DEVICE",[f["code"] for f in result["findings"]])

    def test_wall_marker_does_not_supply_a_missing_device(self):
        from .test_correspondence import terminal_fixture
        from webapp.services.comparison import compare_image
        p,ev,_,_=asyncio.run(generate(primary_response()))
        ref=terminal_fixture(p)
        observed=copy.deepcopy(ref)
        observed["devices"].pop(1); observed["device_count"]=2
        wall_raw=primary_response()
        wall_raw["unassigned"]=[wall_label("X2",[250,300,750,350])]
        wall,_,_,_=asyncio.run(generate(wall_raw))
        observed["unassigned"]=wall["unassigned"]
        observed["issues"]+= [i for i in wall["issues"] if i.get("message")=="label_surface:background"]
        effective=display_perception(observed,{}).model_dump(mode="json")
        result=compare_image(ref,effective,"ref","im")
        self.assertTrue(any(t["kind"]=="device" for t in result["pending"]))
        self.assertEqual(result["findings"],[])
        apply_absences(result,SimpleNamespace(require_integrity=lambda:None,
            decisions=[SimpleNamespace(target_id="0",outcome="confirmed_empty")]),"ref","im")
        self.assertEqual([f["code"] for f in result["findings"]],["MISSING_DEVICE"])

    def test_unresolved_ferrule_in_expected_region_is_not_missing(self):
        ref,rv,_,_=asyncio.run(generate(primary_response()))
        raw=primary_response()
        ferrule=raw["devices"][0]["upper"].pop()
        ferrule.update(kind="ferrule",row="unassigned")
        raw["unassigned"]=[ferrule]
        p,ev,_,_=asyncio.run(generate(raw))
        result,_=compare_evidence(dict(id="ref",metadata=ref,verification=rv),
            PerceptionV2.model_validate(p),ev["adaptive"],ev["spatial"],"im")
        self.assertEqual(result["findings"],[])
        self.assertFalse(any(t["kind"]=="ferrule_position" for t in result["pending"]))
        self.assertTrue(result["unmatched_observed_blocker"])

    def test_readable_duplicate_supplies_text_for_same_physical_ferrule(self):
        raw=primary_response()
        ferrule=raw["devices"][0]["upper"][0]
        duplicate=copy.deepcopy(ferrule)
        duplicate.update(kind="ferrule",row="unassigned")
        raw["unassigned"]=[duplicate]
        ferrule.update(text=None,status="unreadable")
        p,ev,_,incomplete=asyncio.run(generate(raw))
        self.assertFalse(incomplete)
        effective=display_perception(p,ev["adaptive"],ev["spatial"])
        self.assertEqual(effective.devices[0].upper[0].text,"Q1-1")
        self.assertIsNone(p["devices"][0]["upper"][0]["text"])
