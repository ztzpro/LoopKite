import asyncio
import unittest

from loopkite_ai import Call, DemoModel, Reply, Usage
from loopkite_core import Agent, LimitExceeded, Limits, Tool, fields


class Script:
    def __init__(self, *steps):
        self.steps = iter(steps)
        self.inputs = []

    async def complete(self, messages, tools, *, on_text):
        self.inputs.append((messages, {t["name"] for t in tools}))
        return next(self.steps)


class LoopTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.seen = []

        async def record(value):
            self.seen.append(value)
            return value

        self.tool = Tool("record", "Save a note", fields(value="string"), record, approval=True)

    async def test_default_deny_and_type_check(self):
        agent = Agent(DemoModel(), tools=[self.tool])
        self.assertIn("denied", await agent.run('/tool record {"value":"private"}'))
        self.assertIn("invalid", await agent.run('/tool record {"value":3}'))
        self.assertEqual(self.seen, [])

    async def test_discovery_only_enables_next_turn(self):
        async def read():
            return "secret"

        tool = Tool("catalog", "books", fields(), read, deferred=True)
        model = Script(
            Reply(calls=(Call("1", "search_tools", {"query": "books"}), Call("2", "catalog", {}))),
            Reply(calls=(Call("3", "catalog", {}),)),
            Reply("done"),
            Reply("next"),
        )
        events = []
        agent = Agent(model, tools=[tool], observe=events.append)
        self.assertEqual(await agent.run("ask"), "done")
        self.assertIn("not available", model.inputs[1][0][-1].text)
        self.assertEqual(model.inputs[2][0][-1].text, "secret")
        await agent.run("more")
        self.assertNotIn("catalog", model.inputs[3][1])
        self.assertNotIn("secret", str(events))

    async def test_no_execution_when_budget_exhausted(self):
        async def yes(call):
            return True

        model = Script(Reply(calls=(Call("1", "record", {"value": "x"}),), usage=Usage(200, 1)))
        agent = Agent(model, tools=[self.tool], limits=Limits(tokens=100), approve=yes)
        with self.assertRaises(LimitExceeded):
            await agent.run("ask")
        self.assertFalse(self.seen or agent.history)

    async def test_stopping_does_not_leave_partial_turn(self):
        started = asyncio.Event()

        async def slow():
            started.set()
            await asyncio.sleep(10)

        agent = Agent(DemoModel(), tools=[Tool("slow", "wait", fields(), slow)])
        job = asyncio.create_task(agent.run("/tool slow {}"))
        await asyncio.wait_for(started.wait(), 2)
        agent.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await job
        self.assertFalse(agent.history)
        self.assertIn("ok", await agent.run("ok"))
