import asyncio
import copy
from unittest.mock import patch
from django.test import SimpleTestCase
from inspection_engine.coordinates import pixels_to_ai
from webapp.services.comparison import compare_image, project_box
from webapp.services.coverage import aggregate_evidence
from webapp.services.correspondence import correspondence
from .test_inspection import metadata

def box(obj,b):
    obj.update(box_px=b,box_ai=pixels_to_ai(b,900,600),box_valid=True)

def terminal_fixture(base):
    p=copy.deepcopy(base); template=p["devices"][0]; p["devices"]=[]
    for i,(name,x,width,n) in enumerate((("X1",80,70,2),("X2",270,80,2),("X9",480,340,6))):
        d=copy.deepcopy(template); did=f"D{i+1}"; d["obs_id"]=did
        d["device_type"]="terminal_block"; d["boundary_evidence"]="physical_structure"; box(d["device"],[x,190,x+width,410])
        label=d["device_id"]; label.update(obs_id=did+"L",parent_device_id=did,text=name,status="ok")
        box(label,[x+2,250,x+max(8,width//5),350])
        for side,y in (("upper",120),("lower",430)):
            t=copy.deepcopy(template[side][0]); d[side]=[]
            for j in range(n):
                o=copy.deepcopy(t); o.update(obs_id=f"{did}{side}{j}",parent_device_id=did,
                    text=f"{name}-{j+1}",status="ok",row=side,association="provider_observed")
                cx=x+round(width*(j+1)/(n+1)); half=max(3,round(width/(n+1)*.2))
                box(o,[cx-half,y,cx+half,y+35]); d[side].append(o)
        p["devices"].append(d)
    p["device_count"]=len(p["devices"])
    return p

def transform_device(d,dest,source):
    for obj in [d["device"],d["device_id"],*d["upper"],*d["lower"]]:
        if obj["box_px"]: box(obj,project_box(obj["box_px"],source,dest))

class CorrespondenceTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ref=terminal_fixture(asyncio.run(metadata()))

    def assert_full(self,result):
        self.assertEqual(len(result["correspondence"]),3,result["diagnostics"])
        self.assertEqual(result["findings"],[])
        self.assertEqual(result["gaps"],[])
        rows=result["rows"]
        self.assertEqual(len(rows),26)
        self.assertEqual(sum(r["observation"]=="Device Label" for r in rows),3)
        ferrules=[r for r in rows if "Ferrule" in r["observation"]]
        self.assertEqual(len(ferrules),20)
        self.assertTrue(all(r["result"]=="Match" and r["expected"]==r["observed"] for r in rows))
        self.assertEqual({r["expected"] for r in rows if r["observation"]=="Device Label"},{"X1","X2","X9"})
        report=aggregate_evidence([dict(image_id="im",reference_id="ref",state="completed",comparison=result)],
                                  [dict(id="ref")])
        self.assertEqual(report["verdict"],"MATCH")
        self.assertEqual(report["coverage"]["ref"]["resolved"],26)

    def test_identical_and_camera_variations(self):
        for scale,dx,dy in ((1,0,0),(.8,35,25),(1,10,5)):
            with self.subTest(scale=scale,dx=dx):
                o=copy.deepcopy(self.ref)
                for d in o["devices"]:
                    src=d["device"]["box_px"]
                    dest=[round(src[0]*scale+dx),round(src[1]*scale+dy),
                          round(src[2]*scale+dx),round(src[3]*scale+dy)]
                    transform_device(d,dest,src)
                self.assert_full(compare_image(self.ref,o,"ref","im"))

    def test_different_widths_and_failed_global_fit(self):
        o=copy.deepcopy(self.ref)
        for d,dest in zip(o["devices"],([45,180,150,400],[230,185,365,420],[450,175,855,415])):
            src=d["device"]["box_px"]; transform_device(d,dest,src)
        from types import SimpleNamespace
        failed=SimpleNamespace(reliable=False,method="none",reasons=["no_consistent_device_hypothesis"])
        with patch("webapp.services.correspondence.estimate_alignment",return_value=(None,failed)):
            result=compare_image(self.ref,o,"ref","im")
        self.assertFalse(result["alignment_reliable"])
        self.assert_full(result)

    def test_swapped_labels_and_wrong_type_keep_physical_order(self):
        o=copy.deepcopy(self.ref); a,b=o["devices"][:2]
        a["device_id"]["text"],b["device_id"]["text"]=b["device_id"]["text"],a["device_id"]["text"]
        o["devices"][2]["device_type"]="fuse"
        result=compare_image(self.ref,o,"ref","im")
        self.assertEqual(len(result["correspondence"]),3)
        self.assertCountEqual([f["code"] for f in result["findings"]],["SWAPPED_DEVICE_LABELS","WRONG_DEVICE_TYPE"])
        self.assertEqual(sum("Ferrule" in r["observation"] and r["result"]=="Match" for r in result["rows"]),20)

    def test_one_ambiguous_does_not_remove_other_devices(self):
        o=copy.deepcopy(self.ref); o["devices"][1].update(boundary="ambiguous",boundary_evidence="uncertain")
        result=compare_image(self.ref,o,"ref","im")
        self.assertEqual(len(result["correspondence"]),2)
        self.assertEqual(sum(r["result"]=="Match" for r in result["rows"]),20)
        self.assertEqual(result["findings"],[])
        report=aggregate_evidence([dict(image_id="im",reference_id="ref",state="completed",comparison=result)],[dict(id="ref")])
        self.assertEqual(report["verdict"],"")

    def test_collective_coverage_and_incomplete(self):
        images=[]
        for name,indices in (("a",[0,1]),("b",[1,2])):
            o=copy.deepcopy(self.ref); o["devices"]=[o["devices"][i] for i in indices]; o["device_count"]=2
            result=compare_image(self.ref,o,"ref",name)
            images.append(dict(image_id=name,reference_id="ref",state="completed",comparison=result))
        self.assertEqual(aggregate_evidence(images[:1],[dict(id="ref")])["verdict"],"")
        report=aggregate_evidence(images,[dict(id="ref")])
        self.assertEqual(report["verdict"],"MATCH",report["coverage"])
        self.assertEqual(report["coverage"]["ref"]["resolved"],26)

    def test_moderate_rotation_perspective_and_crop(self):
        import math
        o=copy.deepcopy(self.ref); angle=.06; c=math.cos(angle); s=math.sin(angle)
        for d in o["devices"]:
            for obj in [d["device"],d["device_id"],*d["upper"],*d["lower"]]:
                x,y,r,b=obj["box_px"]
                pts=[]
                for a,z in ((x,y),(r,y),(r,b),(x,b)):
                    a,z=a-450,z-300
                    pts.append((450+c*a-s*z+z*.025,300+s*a+c*z))
                box(obj,[round(min(a for a,z in pts)),round(min(z for a,z in pts)),
                         round(max(a for a,z in pts)),round(max(z for a,z in pts))])
        self.assert_full(compare_image(self.ref,o,"ref","im"))

    def test_failed_alignment_preserves_independent_devices(self):
        from types import SimpleNamespace
        o=copy.deepcopy(self.ref); o["devices"][1].update(boundary="ambiguous",boundary_evidence="uncertain")
        failed=SimpleNamespace(reliable=False,method="none",reasons=["no_consistent_device_hypothesis"])
        with patch("webapp.services.correspondence.estimate_alignment",return_value=(None,failed)) as fit:
            result=compare_image(self.ref,o,"ref","im")
        fit.assert_called_once()
        self.assertTrue(result["diagnostics"]["alignment_attempted"])
        self.assertFalse(result["alignment_reliable"])
        self.assertEqual(len(result["correspondence"]),2)
        self.assertEqual(sum(r["result"]=="Match" for r in result["rows"]),20)

    def test_invalid_provider_cannot_produce_match_or_findings(self):
        from inspection_engine import PerceptionV2
        from webapp.services.evidence_comparison import compare_evidence
        p=copy.deepcopy(self.ref)
        p["issues"].append(dict(code="RESPONSE_TRUNCATED",message="Incomplete response"))
        ref=dict(id="ref",metadata=self.ref,verification={})
        result,_=compare_evidence(ref,PerceptionV2.model_validate(p),{},None,"im")
        self.assertTrue(result["invalid"])
        self.assertEqual(result["findings"],[])
        report=aggregate_evidence([dict(image_id="im",reference_id="ref",state="completed",comparison=result)],[dict(id="ref")])
        self.assertEqual(report["verdict"],"")

    def test_unverified_reference_rows_cannot_match(self):
        r=copy.deepcopy(self.ref)
        r["devices"][0]["rows"]["upper"]="uncertain"
        result=compare_image(r,r,"ref","im")
        report=aggregate_evidence([dict(image_id="im",reference_id="ref",state="completed",comparison=result)],[dict(id="ref")])
        self.assertEqual(report["verdict"],"")

    def test_spatial_evidence_and_all_rows(self):
        from spatial_engine import analyze_spatial
        spatial=analyze_spatial(self.ref).model_dump(mode="json")
        result=compare_image(self.ref,self.ref,"ref","im",reference_spatial=spatial,observed_spatial=spatial)
        self.assert_full(result)

    def test_missing_ferrule_preserves_later_rows(self):
        o=copy.deepcopy(self.ref); del o["devices"][2]["upper"][1]
        result=compare_image(self.ref,o,"ref","im")
        matches=[r for r in result["rows"] if r["result"]=="Match"]
        self.assertEqual(len(matches),25)
        self.assertTrue(any(p["expected"]=="X9-2" for p in result["pending"]))
        self.assertTrue(any(r["expected"]==r["observed"]=="X9-6" for r in matches))
