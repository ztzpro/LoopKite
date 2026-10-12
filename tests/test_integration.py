import asyncio
import json
import unittest

import httpx
from loopkite_ai import Call, ChatModel, DemoModel, Reply, Usage
from loopkite_core import Agent, LimitExceeded, Limits, Tool, fields
from loopkite_tools import arithmetic


class RuntimeIntegration(unittest.IsolatedAsyncioTestCase):
    async def test_two_real_protocol_rounds(self):
        bodies = []

        def answer(request):
            body = json.loads(request.content)
            bodies.append(body)
            if len(bodies) == 1:
                fn = {"name": "calculate", "arguments": '{"op":"+", "left":19, "right":23}'}
                choice = {
                    "message": {"tool_calls": [{"id": "c", "type": "function", "function": fn}]},
                    "finish_reason": "tool_calls",
                }
            else:
                choice = {"message": {"content": "42"}, "finish_reason": "stop"}
            return httpx.Response(200, json={"choices": [choice]})

        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            model = ChatModel("fixture", "https://example.invalid/v1", client=client)
            agent = Agent(model, tools=[arithmetic()])
            self.assertEqual(await agent.run("19+23"), "42")
        self.assertEqual(len(bodies), 2)
        self.assertEqual(
            bodies[1]["messages"][-1], {"role": "tool", "content": "42", "tool_call_id": "c"}
        )
        self.assertEqual(bodies[1]["messages"][-2]["tool_calls"][0]["id"], "c")

    async def test_parallel_results_keep_request_order(self):
        both = asyncio.Event()

        async def ordered(value):
            if value == "first":
                await both.wait()
            else:
                both.set()
            return value

        class Pair:
            async def complete(self, messages, tools, *, on_text):
                if messages[-1].role == "user":
                    return Reply(
                        calls=tuple(Call(v, "work", {"value": v}) for v in ("first", "second"))
                    )
                return Reply(",".join(m.text for m in messages if m.role == "tool"))

        agent = Agent(
            Pair(), tools=[Tool("work", "order", fields(value="string"), ordered, parallel=True)]
        )
        self.assertEqual(await asyncio.wait_for(agent.run("order"), 2), "first,second")

    async def test_budget_boundary_prevents_mutations(self):
        called = []

        async def record():
            called.append(True)

        class Exhausted:
            async def complete(self, *args, **kwargs):
                return Reply(calls=(Call("1", "record", {}),), usage=Usage(4, 1))

        agent = Agent(
            Exhausted(), tools=[Tool("record", "save", fields(), record)], limits=Limits(tokens=5)
        )
        with self.assertRaises(LimitExceeded):
            await agent.run("stop")
        self.assertFalse(called)

    async def test_steer_after_tool(self):
        async def pause():
            agent.steer("second")
            return "done"

        agent = Agent(DemoModel(), tools=[Tool("pause", "steer", fields(), pause)])
        self.assertIn("second", await agent.run("/tool pause {}"))
        self.assertEqual(
            [m.role for m in agent.history], ["user", "assistant", "tool", "user", "assistant"]
        )
