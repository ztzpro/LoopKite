import asyncio
import unittest

from loopkite_ai import Call, DemoModel, Reply
from loopkite_core import Agent, Limits, Tool, fields


class BatchModel:
    def __init__(self, names):
        self.names = names

    async def complete(self, messages, tools, *, on_text):
        if messages[-1].role == "tool":
            return Reply("|".join(m.text for m in messages if m.role == "tool"))
        return Reply(
            calls=tuple(
                Call(f"private-id-{i}", name, {"n": i}) for i, name in enumerate(self.names)
            )
        )


class DispatchTest(unittest.IsolatedAsyncioTestCase):
    async def test_reads_overlap_but_never_cross_an_approval(self):
        order = []
        releases = [asyncio.Event(), asyncio.Event()]

        async def read(n):
            if n in (0, 3):
                await releases[n // 3].wait()
            else:
                releases[n // 3].set()
            order.append(n)
            return n

        async def write(n):
            order.append(n)
            return n

        async def approve(call):
            order.append("approve")
            return True

        tools = [
            Tool("read", "", fields(n="integer"), read, parallel=True),
            Tool("write", "", fields(n="integer"), write, parallel=True, approval=True),
        ]
        model = BatchModel(["read", "read", "write", "read", "read"])
        events = []
        agent = Agent(model, tools=tools, approve=approve, observe=events.append)
        answer = await asyncio.wait_for(agent.run("test"), 2)
        self.assertEqual(order, [1, 0, "approve", 2, 4, 3])
        self.assertEqual(answer, "0|1|2|3|4")
        self.assertNotIn("private-id", str(events))

    async def test_cancel_settles_started_tools_and_skips_later_batches(self):
        entered = asyncio.Event()
        started, cleaned, events = [], [], []

        async def wait(n):
            started.append(n)
            if len(started) == 2:
                entered.set()
            try:
                await asyncio.sleep(20)
            finally:
                cleaned.append(n)

        model = BatchModel(["wait"] * 3 + ["barrier"])
        agent = Agent(
            model,
            tools=[
                Tool("wait", "", fields(n="integer"), wait, parallel=True),
                Tool("barrier", "", fields(n="integer"), wait),
            ],
            limits=Limits(parallel=2),
            observe=events.append,
        )
        task = asyncio.create_task(agent.run("cancel"))
        await asyncio.wait_for(entered.wait(), 2)
        agent.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertCountEqual(cleaned, [0, 1])
        self.assertEqual(agent.history, [])
        ended = [e["status"] for e in events if e["event"] == "tool.finished"]
        self.assertEqual(ended, ["cancelled", "cancelled"])
        self.assertEqual(events[-1]["status"], "cancelled")

    async def test_policy_is_deny_only_and_arguments_are_isolated(self):
        actions = []

        async def guard(call):
            call.arguments["n"] = 99
            return call.name != "blocked"

        async def approve(call):
            actions.append(call.arguments["n"])
            return False

        async def run(n):
            actions.append(n)
            return n

        tools = [
            Tool(n, "", fields(n="integer"), run, approval=n == "protected")
            for n in ("blocked", "protected", "normal")
        ]
        events = []
        agent = Agent(
            BatchModel(["blocked", "protected", "normal"]),
            tools=tools,
            before_tool=guard,
            approve=approve,
            observe=events.append,
        )
        result = await agent.run_detailed("check")
        self.assertEqual(actions, [1, 2])
        self.assertEqual(result.tool_errors, 2)
        self.assertEqual(
            [e["status"] for e in events if e["event"] == "tool.finished"],
            ["blocked", "denied", "ok"],
        )

    async def test_timeout_is_a_result_not_a_cancel(self):
        async def wait():
            await asyncio.sleep(1)

        events = []
        agent = Agent(
            DemoModel(),
            tools=[Tool("wait", "", fields(), wait)],
            limits=Limits(tool_seconds=0.01),
            observe=events.append,
        )
        self.assertIn("tool timeout", await agent.run("/tool wait {}"))
        self.assertIn("timeout", [e.get("status") for e in events])
        self.assertEqual(events[-1]["status"], "ok")
