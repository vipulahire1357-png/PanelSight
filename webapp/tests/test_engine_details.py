import asyncio
import json
from types import SimpleNamespace
import cv2
import httpx
import numpy as np
from django.test import SimpleTestCase
from inspection_engine import load_settings
from inspection_engine.abby_client import AbbyClient
from adaptive_verification.roi import mark_localization_targets
from webapp.services.perception import generate_reference, display_perception
from .fixtures import image_bytes, primary_response

class EngineDetailTests(SimpleTestCase):
    def test_targeted_ocr_and_original_evidence_remain_separate(self):
        cfg = load_settings(use_dotenv=False, api_key="test-only-key", max_retries=0)
        requests = []
        raw = primary_response()
        raw["devices"][0]["upper"][0].update(text=None, status="unreadable")
        async def handler(request):
            body = json.loads(request.content)
            requests.append(body)
            if len(requests) == 1:
                content = raw
            else:
                prompt = body["messages"][1]["content"][0]["text"]
                targets = json.loads(prompt.split("\n", 1)[1])
                content = {"findings": [
                    {"obs_id": t["obs_id"], "roi_id": t["roi_id"], "text": "Q1-1",
                     "ocr_status": "ok", "visibility": "readable", "box": t["target_box"]}
                    for t in targets
                ]}
            return httpx.Response(200, json={"choices":[{"message":{"content":json.dumps(content)},
                                                        "finish_reason":"stop"}]})
        async def run():
            async with AbbyClient(cfg, transport=httpx.MockTransport(handler)) as client:
                return await generate_reference(image_bytes(), client, cfg, verify=True)
        primary, evidence, _, _ = asyncio.run(run())
        self.assertGreater(len(requests), 1)
        self.assertIsNone(primary["devices"][0]["upper"][0]["text"])
        decisions = evidence["adaptive"]["decisions"]
        self.assertTrue(any(d["obs_id"] == "D01-U01" for d in decisions))
        displayed = display_perception(primary, evidence["adaptive"])
        target = next(d for d in decisions if d["obs_id"] == "D01-U01")
        self.assertEqual(target["outcome"], "resolved")
        self.assertEqual(displayed.devices[0].upper[0].text, "Q1-1")
        self.assertIsNone(primary["devices"][0]["upper"][0]["text"])

    def test_rate_limit_retry_and_payload(self):
        cfg = load_settings(use_dotenv=False, api_key="test-only-key", max_retries=1)
        calls = []
        async def handler(request):
            calls.append(json.loads(request.content))
            if len(calls) == 1:
                return httpx.Response(429, headers={"Retry-After":"0"}, json={"error":{"message":"rate limit"}})
            return httpx.Response(200, json={"choices":[{"message":{"content":"{}"}}]})
        async def run():
            async with AbbyClient(cfg, transport=httpx.MockTransport(handler)) as client:
                return await client.complete(system="test", text="test")
        result = asyncio.run(run())
        self.assertEqual(result.retries, 1)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["response_format"], {"type":"json_object"})

    def test_numbered_marks_only_for_spatial_targets(self):
        image = np.full((100, 100, 3), 100, np.uint8)
        _, encoded = cv2.imencode(".png", image)
        data = encoded.tobytes()
        roi = SimpleNamespace(target_ids=("A",), source_to_roi=((1,0,0),(0,1,0),(0,0,1)), width=100, height=100)
        target = SimpleNamespace(tasks=("ferrule_ocr",), anchor_px=(30,30,60,60))
        self.assertEqual(mark_localization_targets(data, roi, {"A":target}), data)
        target.tasks = ("localization",)
        marked = mark_localization_targets(data, roi, {"A":target})
        self.assertNotEqual(marked, data)
        decoded = cv2.imdecode(np.frombuffer(marked, np.uint8), cv2.IMREAD_COLOR)
        np.testing.assert_array_equal(decoded[31:59,31:59], image[31:59,31:59])
