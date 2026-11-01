import asyncio
import json
import unittest

from loopkite_ai import Call, DemoModel, Reply
from loopkite_core import Agent, Tool, fields
from loopkite_core.plugins import compose
from loopkite_core.tasks import workers


class DelegationTest(unittest.IsolatedAsyncioTestCase):
    async def test_mixed_results_and_descendants_in_stream(self):
        class Child:
            async def complete(self, messages, tools, *, on_text):
                if messages[-1].text == "fail":
                    raise RuntimeError("private data")
                return Reply(messages[-1].text)

        a = Agent(DemoModel(), **compose([workers(Child())]))
        frames = [
            item async for item in a.stream('/tool delegate_many {"tasks":["one","fail","three"]}')
        ]
        start = [item for item in frames if item["event"] == "run.started"]
        self.assertEqual(len(start), 4)
        self.assertEqual({e["parent_id"] for e in start[1:]}, {start[0]["run_id"]})
        results = json.loads(frames[-1]["text"].removeprefix("[offline] "))
        self.assertEqual([r["status"] for r in results], ["ok", "error", "ok"])
        self.assertNotIn("private data", str(frames))

    async def test_budget_shared_across_nested_batches_not_between_runs(self):
        class Parent:
            async def complete(self, messages, tools, *, on_text):
                if messages[-1].role == "user":
                    return Reply(
                        calls=tuple(Call(str(i), "delegate", {"task": str(i)}) for i in range(4))
                    )
                return Reply("done")

        a = Agent(Parent(), **compose([workers(DemoModel(), max_jobs=2)]))
        for _ in range(2):
            outcome = await a.run_detailed("go")
            self.assertEqual(outcome.tool_errors, 2)

    async def test_parent_guard_is_applied_to_children(self):
        called = []

        async def restricted():
            called.append(True)

        async def guard(call):
            return call.name != "restricted"

        plugin = workers(DemoModel(), tools=[Tool("restricted", "", fields(), restricted)])
        a = Agent(DemoModel(), before_tool=guard, **compose([plugin]))
        self.assertIn(
            "blocked by policy", await a.run('/tool delegate {"task":"/tool restricted {}"}')
        )
        self.assertFalse(called)

    async def test_parent_cancel_settles_running_and_queued_children(self):
        entered, closed = asyncio.Event(), asyncio.Event()

        async def slow():
            entered.set()
            try:
                await asyncio.sleep(10)
            finally:
                closed.set()

        p = workers(DemoModel(), concurrency=1, tools=[Tool("slow", "", fields(), slow)])
        a = Agent(DemoModel(), **compose([p]))
        running = asyncio.create_task(
            a.run('/tool delegate_many {"tasks":["/tool slow {}","queued"]}')
        )
        await asyncio.wait_for(entered.wait(), 1)
        a.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await running
        self.assertTrue(closed.is_set())
        self.assertFalse(a.history)
