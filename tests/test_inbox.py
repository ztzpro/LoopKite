import asyncio
import unittest

from loopkite_ai import Call, DemoModel, Reply, Usage
from loopkite_core import Agent, LimitExceeded, Limits, Tool, fields


class InputTest(unittest.IsolatedAsyncioTestCase):
    async def test_steering_precedes_fifo_followups_without_splitting_tools(self):
        requests = []
        events = []

        async def read():
            agent.steer("clarify")
            return "found"

        class Model:
            async def complete(self, messages, tools, *, on_text):
                requests.append(messages)
                if len(requests) == 1:
                    agent.follow_up("second")
                    agent.follow_up("third")
                    return Reply(calls=(Call("1", "read", {}),))
                return Reply("answered " + messages[-1].text)

        agent = Agent(
            Model(), tools=[Tool("read", "retrieve", fields(), read)], observe=events.append
        )
        output = await agent.run_detailed("first")
        self.assertEqual(output.text, "answered third")
        self.assertEqual([r[-1].text for r in requests], ["first", "clarify", "second", "third"])
        self.assertEqual([m.role for m in requests[1]], ["user", "assistant", "tool", "user"])
        self.assertEqual(requests[2][-2].text, "answered clarify")
        self.assertEqual(
            [e["source"] for e in events if e["event"] == "input.applied"],
            ["steer", "follow_up", "follow_up"],
        )
        self.assertNotIn("clarify", str(events))
        self.assertEqual(output.turns, 4)

    async def test_followup_does_not_preempt_pending_results(self):
        seen = []

        class Model:
            async def complete(self, messages, tools, *, on_text):
                seen.append(messages[-1].role)
                if len(seen) == 1:
                    agent.follow_up("later")
                    return Reply(calls=(Call("1", "unknown", {}),))
                return Reply("end")

        agent = Agent(Model())
        await agent.run("first")
        self.assertEqual(seen, ["user", "tool", "user"])

    async def test_queue_full_clear_and_cancellation(self):
        entered = asyncio.Event()

        async def wait():
            entered.set()
            await asyncio.sleep(10)

        agent = Agent(
            DemoModel(), limits=Limits(pending_messages=1), tools=[Tool("wait", "", fields(), wait)]
        )
        with self.assertRaises(RuntimeError):
            agent.follow_up("idle")
        task = asyncio.create_task(agent.run("/tool wait {}"))
        await asyncio.wait_for(entered.wait(), 2)
        agent.follow_up("old")
        with self.assertRaises(LimitExceeded):
            agent.steer("overflow")
        agent.clear_pending()
        agent.steer("discard on cancellation")
        agent.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(await agent.run("next"), "[offline] next")
        self.assertEqual(len(agent.history), 2)

    async def test_followups_share_budget(self):
        class Model:
            async def complete(self, *args, **kwargs):
                agent.follow_up("next")
                return Reply("done", usage=Usage(4, 1))

        agent = Agent(Model(), limits=Limits(tokens=5))
        with self.assertRaisesRegex(LimitExceeded, "token budget"):
            await agent.run("initial")
        self.assertEqual(agent.history, [])
