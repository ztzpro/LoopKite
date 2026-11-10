import asyncio
import unittest
from contextlib import aclosing

import httpx
from loopkite_ai import DemoModel, Reply
from loopkite_core import Agent
from loopkite_web.app import create_app


class StreamsTest(unittest.IsolatedAsyncioTestCase):
    async def test_text_only_appears_on_private_stream(self):
        observed = []
        agent = Agent(DemoModel(), observe=observed.append)
        frames = [event async for event in agent.stream("secret prompt")]
        self.assertEqual(frames[-1], {"event": "answer", "text": "[offline] secret prompt"})
        self.assertEqual([e for e in frames if "seq" in e], observed)
        self.assertNotIn("secret", str(observed))
        self.assertEqual(frames[-2]["event"], "run.finished")
        self.assertEqual(len({e["run_id"] for e in observed}), 1)

    async def test_early_close_cancels_and_settles_producer(self):
        closed = asyncio.Event()

        class Slow:
            async def complete(self, *args, on_text):
                on_text("started")
                try:
                    await asyncio.sleep(30)
                finally:
                    closed.set()

        events = []
        agent = Agent(Slow(), observe=events.append)
        async with aclosing(agent.stream("cancel")) as stream:
            async for item in stream:
                if item["event"] == "delta":
                    break
        self.assertTrue(closed.is_set())
        self.assertFalse(agent.busy)
        self.assertEqual(events[-1]["status"], "cancelled")
        self.assertFalse(agent.history)

    async def test_error_propagates_but_server_only_discloses_type(self):
        class Failing:
            async def complete(self, *args, **kwargs):
                raise ValueError("private service data")

        agent = Agent(Failing())
        events = []
        with self.assertRaisesRegex(ValueError, "private service"):
            async for frame in agent.stream("test"):
                events.append(frame)
        self.assertEqual(events[-1]["status"], "error")
        self.assertNotIn("private", str(events))
        app = create_app(Failing())
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as c:
            response = await c.post("/api/run", headers={"x-loopkite": "1"}, json={"text": "test"})
        self.assertIn("ValueError", response.text)
        self.assertNotIn("private", response.text)
        self.assertIn('"completed": 0', response.text)

    async def test_busy_rejection_does_not_cancel_the_owner(self):
        ready, release = asyncio.Event(), asyncio.Event()

        class Busy:
            async def complete(self, *args, **kwargs):
                ready.set()
                await release.wait()
                return Reply("first result")

        agent = Agent(Busy())
        task = asyncio.create_task(agent.run("first"))
        await asyncio.wait_for(ready.wait(), 1)
        with self.assertRaisesRegex(RuntimeError, "concurrent"):
            await anext(agent.stream("second"))
        release.set()
        self.assertEqual(await task, "first result")

    async def test_synchronous_text_bursts_preserve_order(self):
        class Bursty:
            async def complete(self, messages, tools, *, on_text):
                for _ in range(5000):
                    on_text("a")
                await asyncio.sleep(0)
                on_text("b")
                return Reply("a" * 5000 + "b")

        frames = [item async for item in Agent(Bursty()).stream("text")]
        chunks = [item["text"] for item in frames if item["event"] == "delta"]
        self.assertEqual(chunks, ["a" * 5000, "b"])
        self.assertEqual(frames[-1]["text"], "".join(chunks))
        self.assertEqual(frames[-2]["event"], "run.finished")
