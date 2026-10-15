import asyncio
import unittest

import httpx
from loopkite_ai import Call, ChatModel, ModelBusy, Reply
from loopkite_core import Agent, Limits, Tool, fields


class RecoveryTest(unittest.IsolatedAsyncioTestCase):
    async def test_http_busy_then_success(self):
        requests = []

        def respond(request):
            requests.append(request.content)
            if len(requests) == 1:
                return httpx.Response(429, headers={"Retry-After": "0"})
            return httpx.Response(
                200, json={"choices": [{"message": {"content": "ready"}, "finish_reason": "stop"}]}
            )

        events = []
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            model = ChatModel("fixture", "https://example.invalid/v1", client=client)
            result = await Agent(
                model, limits=Limits(retries=1), observe=events.append
            ).run_detailed("test")
        self.assertEqual((result.text, result.turns, result.retries), ("ready", 1, 1))
        self.assertEqual(requests[0], requests[1])
        self.assertEqual(
            [e["status"] for e in events if e["event"] == "model.finished"], ["retry", "ok"]
        )

    async def test_never_reexecute_a_tool_and_share_retry_budget(self):
        effects, prompts = [], []

        async def write():
            effects.append(1)
            return "ok"

        class Model:
            async def complete(self, messages, tools, *, on_text):
                prompts.append(messages[-1].role)
                if len(prompts) in (1, 3):
                    raise ModelBusy(0)
                if messages[-1].role == "user":
                    return Reply(calls=(Call("call", "write", {}),))
                return Reply("done")

        agent = Agent(Model(), tools=[Tool("write", "", fields(), write)], limits=Limits(retries=1))
        with self.assertRaises(ModelBusy):
            await agent.run("start")
        self.assertEqual(effects, [1])
        self.assertEqual(prompts, ["user", "user", "tool"])
        self.assertFalse(agent.history)

    async def test_no_retry_after_partial_text(self):
        chunks = []

        class Partial:
            async def complete(self, messages, tools, *, on_text):
                on_text("partial")
                raise ModelBusy(0)

        agent = Agent(Partial(), limits=Limits(retries=2))
        with self.assertRaises(ModelBusy):
            await agent.run("start", on_text=chunks.append)
        self.assertEqual(chunks, ["partial"])

    async def test_deadline_covers_backoff_and_can_be_cancelled(self):
        class Busy:
            async def complete(self, *args, **kwargs):
                raise ModelBusy(20)

        agent = Agent(Busy(), limits=Limits(retries=2, run_seconds=0.03))
        with self.assertRaises(TimeoutError):
            await agent.run("timeout")
        self.assertFalse(agent.busy)
        sleeping = asyncio.Event()
        agent = Agent(Busy(), limits=Limits(retries=2))
        agent.subscribe(lambda e: sleeping.set() if e["event"] == "model.retrying" else None)
        task = asyncio.create_task(agent.run("cancel"))
        await asyncio.wait_for(sleeping.wait(), 1)
        agent.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, 1)
        self.assertFalse(agent.busy)

    async def test_no_automatic_retry_of_protocol_errors_or_unbounded_delay(self):
        for failure in (ValueError(), ModelBusy(999)):
            attempts = []

            class BadModel:
                async def complete(self, *args, error=failure, seen=attempts, **kwargs):
                    seen.append(True)
                    raise error

            with self.assertRaises(type(failure)):
                await asyncio.wait_for(Agent(BadModel(), limits=Limits(retries=1)).run("test"), 1)
            self.assertEqual(len(attempts), 1)
