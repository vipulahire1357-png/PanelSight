"""The two workflows share primary inference and technical validation."""
import asyncio
import json
import httpx
from django.test import SimpleTestCase
from inspection_engine.abby_client import AbbyClient
from webapp.services.perception import extract_electrical, generate_reference, ReferenceGenerationError
from .fixtures import image_bytes, primary_response
from .test_inspection import config


class UnifiedExtractionTests(SimpleTestCase):
    def test_reference_and_inspection_send_identical_primary_request(self):
        async def run():
            requests=[]
            async def handler(request):
                requests.append(json.loads(request.content))
                return httpx.Response(200,json={"choices":[{"message":{"content":json.dumps(primary_response())},
                    "finish_reason":"stop"}]})
            async with AbbyClient(config(),transport=httpx.MockTransport(handler)) as client:
                reference,_,_,_=await generate_reference(image_bytes(),client,config())
                _,observed=await extract_electrical(image_bytes(),client,config())
            return requests,reference,observed.model_dump(mode="json")
        requests,reference,observed=asyncio.run(run())
        self.assertEqual(len(requests),2)
        self.assertEqual(requests[0],requests[1])
        self.assertEqual(reference["devices"],observed["devices"])
        self.assertEqual(reference["unassigned"],observed["unassigned"])
        self.assertEqual(reference["image"]["sha256"],observed["image"]["sha256"])

    def test_empty_inspection_is_valid_but_reference_requires_device(self):
        async def run():
            from .test_inspection import client_for
            async with client_for(dict(devices=[],unassigned=[],issues=[])) as client:
                _,observed=await extract_electrical(image_bytes(),client,config())
                self.assertEqual(observed.devices,[])
                with self.assertRaisesRegex(ReferenceGenerationError,"No electrical device"):
                    await generate_reference(image_bytes(),client,config())
        asyncio.run(run())
