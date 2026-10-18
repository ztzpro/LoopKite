import asyncio
import unittest

import httpx
from loopkite_ai import Call, ChatModel, DemoModel, ProtocolError, Reply, Usage
from loopkite_core import Agent, Tool, fields


class BoundaryTest(unittest.IsolatedAsyncioTestCase):
    async def test_synchronous_cancellation_precedes_effect_and_commit(self):
        for stop in ("model.started", "tool.started", "turn.finished"):
            effects, events = [], []

            async def write(log=effects):
                log.append("write")
                return "done"

            agent = Agent(DemoModel(), tools=[Tool("write", "", fields(), write)])

            def observe(e, target=stop, log=events, owner=agent):
                log.append(e)
                if e["event"] == target:
                    owner.cancel()

            agent.subscribe(observe)
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.create_task(
                    agent.run("plain" if stop == "turn.finished" else "/tool write {}")
                )
            self.assertEqual(events[-1]["status"], "cancelled")
            self.assertEqual(effects, [])
            self.assertEqual(agent.history, [])

    async def test_invalid_provider_reply_cannot_start_a_batch(self):
        effects = []

        async def write():
            effects.append(True)
            return "ok"

        good = Call("c", "write", {})
        for invalid in [
            Reply("  "),
            Reply(calls=(good, good)),
            Reply(calls=(good, Call("b", "other", []))),
            Reply(calls=(good,), usage=Usage(-5, 1)),
            Reply(calls=(good,), usage=Usage(1, 1, 3)),
        ]:

            class Custom:
                async def complete(self, *args, reply=invalid, **kwargs):
                    return reply

            agent = Agent(Custom(), tools=[Tool("write", "", fields(), write)])
            with self.assertRaises(ProtocolError):
                await agent.run("bad")
        self.assertFalse(effects)

    async def test_wire_args_are_unambiguous(self):
        for raw in ('{"x":1,"x":2}', '{"x":{"y":1,"y":2}}', '{"x":NaN}', '{"x":1e999}'):

            def handler(request, args=raw):
                fn = {"name": "write", "arguments": args}
                choice = {
                    "message": {"tool_calls": [{"id": "c", "function": fn}]},
                    "finish_reason": "tool_calls",
                }
                return httpx.Response(200, json={"choices": [choice]})

            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                model = ChatModel("test", "https://example.invalid/v1", client=client)
                with self.assertRaises(ProtocolError):
                    await model.complete([])
