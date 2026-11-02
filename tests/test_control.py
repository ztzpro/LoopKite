import asyncio
import json
import unittest

import httpx
from loopkite_ai import Reply
from loopkite_core import Tool, fields
from loopkite_core.agent import current_run
from loopkite_core.plugins import Plugin
from loopkite_web.app import create_app


class Controlled:
    def __init__(self):
        self.ready = asyncio.Event()
        self.release = asyncio.Event()
        self.offered = []

    async def complete(self, messages, tools, *, on_text):
        self.offered.append([t["name"] for t in tools])
        if messages[-1].text == "wait":
            self.run_id = current_run.get()
            self.ready.set()
            await self.release.wait()
        if messages[-1].text == "delegate":
            from loopkite_ai import Call

            return Reply(calls=(Call("a", "delegate", {"task": "child"}),))
        return Reply("result: " + messages[-1].text)


class ControlTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.model = Controlled()
        private = Plugin("host", (Tool("host_only", "", fields(), None, parallel=True),))
        app = create_app(self.model, plugins=[private], worker_count=2)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://localhost",
            headers={"x-loopkite": "1"},
        )
        self.addAsyncCleanup(self.client.aclose)
        res = await self.client.post("/api/run", json={"text": "hello"})
        self.session = json.loads(res.text.splitlines()[0][6:])["id"]

    async def test_steer_requires_matching_run(self):
        job = asyncio.create_task(
            self.client.post("/api/run", json={"text": "wait", "session": self.session})
        )
        await asyncio.wait_for(self.model.ready.wait(), 2)
        cmd = {
            "action": "steer",
            "session": self.session,
            "run_id": "0" * 32,
            "text": "corrected",
        }
        self.assertEqual((await self.client.post("/api/control", json=cmd)).status_code, 409)
        cmd["run_id"] = self.model.run_id
        self.assertEqual((await self.client.post("/api/control", json=cmd)).status_code, 200)
        self.model.release.set()
        self.assertIn("result: corrected", (await job).text)
        self.assertEqual((await self.client.post("/api/control", json=cmd)).status_code, 409)

    async def test_host_capability_not_available_to_workers(self):
        response = await self.client.post("/api/run", json={"text": "delegate"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("host_only", self.model.offered[1])
        self.assertEqual(self.model.offered[2], ["calculate"])
        self.assertIn("workers.finished", response.text)

    async def test_cancel_and_reuse(self):
        job = asyncio.create_task(
            self.client.post("/api/run", json={"text": "wait", "session": self.session})
        )
        await asyncio.wait_for(self.model.ready.wait(), 2)
        cmd = {"action": "cancel", "session": self.session, "run_id": self.model.run_id}
        self.assertEqual((await self.client.post("/api/control", json=cmd)).status_code, 200)
        response = await asyncio.wait_for(job, 2)
        self.assertIn('"status": "cancelled"', response.text)
        again = await self.client.post("/api/run", json={"text": "new", "session": self.session})
        self.assertEqual(again.status_code, 200)
