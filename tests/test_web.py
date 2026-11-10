import json
import unittest

import httpx
from loopkite_ai import DemoModel
from loopkite_core import ContextPolicy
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
            self.assertEqual(rows[-1]["metrics"]["context"]["requests"], 2)
            self.assertIsNone(rows[-1]["metrics"]["usage"])
            body["session"] = rows[0]["id"]
            self.assertEqual((await c.post("/api/run", json=body)).status_code, 200)
            body["session"] = "0" * 32
            self.assertEqual((await c.post("/api/run", json=body)).status_code, 404)

    async def test_oversized_request_is_counted_not_billed(self):
        app = create_app(
            DemoModel(), demo=True, context=ContextPolicy(window_tokens=100, reserve_tokens=50)
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as c:
            response = await c.post(
                "/api/run", headers={"x-loopkite": "1"}, json={"text": "private" * 100}
            )
        frames = [json.loads(s[6:]) for s in response.text.strip().split("\n\n")]
        self.assertNotIn("private", response.text)
        self.assertEqual(frames[-2]["type"], "ContextOverflow")
        metrics = frames[-1]["metrics"]
        self.assertEqual(metrics["context"]["overflows"], 1)
        self.assertEqual(metrics["model_calls"], 0)
        self.assertIsNone(metrics["cost"])

    async def test_send_failure_releases_session_before_or_after_first_frame(self):
        from loopkite_web.app import RunStream
        from starlette.requests import ClientDisconnect

        for fail_at in (1, 2):
            calls = []

            async def stream():
                yield "event"

            async def send(event, fail=fail_at, events=calls):
                events.append(event)
                if len(events) == fail:
                    raise OSError("closed")

            released = []
            response = RunStream(stream(), lambda done=released: done.append(True))
            with self.assertRaises(ClientDisconnect):
                await response({"type": "http", "asgi": {"spec_version": "2.4"}}, None, send)
            self.assertEqual(released, [True])
