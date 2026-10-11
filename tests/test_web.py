import json
import unittest

import httpx
from loopkite_ai import DemoModel
from loopkite_web.app import create_app


class WebTest(unittest.IsolatedAsyncioTestCase):
    async def test_sse_and_session(self):
        app = create_app(DemoModel(), demo=True)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as c:
            self.assertIn("LoopKite", (await c.get("/")).text)
            self.assertEqual((await c.get("/static/console.js")).status_code, 200)
            body = {"text": '/tool calculate {"op":"+","left":6,"right":7}'}
            self.assertEqual((await c.post("/api/run", json=body)).status_code, 403)
            c.headers["x-loopkite"] = "1"
            response = await c.post("/api/run", json=body)
            rows = [json.loads(s[6:]) for s in response.text.strip().split("\n\n")]
            self.assertEqual(rows[-1]["metrics"]["tool_calls"], 1)
            self.assertEqual(rows[-2]["text"], "[offline] 13")
            body["session"] = rows[0]["id"]
            self.assertEqual((await c.post("/api/run", json=body)).status_code, 200)
            body["session"] = "0" * 32
            self.assertEqual((await c.post("/api/run", json=body)).status_code, 404)
