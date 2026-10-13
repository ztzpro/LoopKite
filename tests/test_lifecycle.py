import asyncio
import unittest

from loopkite_ai import Call, DemoModel, Reply, Usage
from loopkite_core import Agent, RunResult


class LifecycleTest(unittest.IsolatedAsyncioTestCase):
    async def test_result_and_events_are_separate(self):
        class Model:
            async def complete(self, messages, tools, *, on_text):
                if messages[-1].role == "tool":
                    return Reply("private answer", usage=Usage(8, 2, 4))
                return Reply(calls=(Call("1", "missing", {}),), usage=Usage(3, 1))

        events = []
        agent = Agent(Model(), observe=events.append)
        result = await agent.run_detailed("private prompt", parent_id="parent")
        self.assertIsInstance(result, RunResult)
        self.assertEqual(result.text, "private answer")
        self.assertEqual((result.turns, result.tool_calls, result.tool_errors), (2, 1, 1))
        self.assertEqual(result.usage, Usage(11, 3, 4))
        self.assertEqual({e["run_id"] for e in events}, {result.run_id})
        self.assertEqual({e["parent_id"] for e in events}, {"parent"})
        self.assertEqual([e["seq"] for e in events], list(range(1, len(events) + 1)))
        self.assertNotIn("private", str(events))
        self.assertIsNone((await Agent(DemoModel()).run_detailed("no usage")).usage)

    async def test_observers_cannot_corrupt_or_roll_back_results(self):
        events = []

        def broken(event):
            event.clear()
            raise RuntimeError("sensitive")

        agent = Agent(DemoModel())
        remove = agent.subscribe(broken)
        agent.subscribe(events.append)
        with self.assertLogs("loopkite_core.lifecycle", level="WARNING") as log:
            self.assertIn("hello", await agent.run("hello"))
        self.assertNotIn("sensitive", str(log.output))
        self.assertEqual(events[-1]["event"], "run.finished")
        self.assertEqual(len(agent.history), 2)
        remove()
        remove()
        with self.assertNoLogs("loopkite_core.lifecycle"):
            await agent.run("another task")

    async def test_idle_waits_for_cleanup_even_on_failure(self):
        entered = asyncio.Event()
        release = asyncio.Event()

        class Failing:
            async def complete(self, *args, **kwargs):
                entered.set()
                await release.wait()
                raise ValueError("do not log")

        events = []
        agent = Agent(Failing(), observe=events.append)
        job = asyncio.create_task(agent.run("hello"))
        await entered.wait()
        self.assertTrue(agent.busy)
        waiter = asyncio.create_task(agent.wait_for_idle())
        await asyncio.sleep(0)
        self.assertFalse(waiter.done())
        release.set()
        with self.assertRaises(ValueError):
            await job
        await asyncio.wait_for(waiter, 1)
        self.assertFalse(agent.busy)
        self.assertEqual(events[-1]["status"], "error")
        self.assertNotIn("do not log", str(events))
