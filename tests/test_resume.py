import tempfile
import unittest
from pathlib import Path

from loopkite_ai import Call, DemoModel, ModelBusy, ProtocolError, Reply
from loopkite_core import Agent, SessionConflict, Store, Tool, fields


class FaultAfterTool:
    def __init__(self):
        self.requests = []
        self.ask_again = False

    async def complete(self, messages, tools, *, on_text):
        self.requests.append((messages, tools))
        if len(self.requests) == 1 or self.ask_again:
            return Reply(calls=(Call("x", "action", {}),))
        if len(self.requests) == 2:
            raise ModelBusy()
        return Reply(messages[-1].text)


class ResumeTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "session.db")
        self.effects = []
        self.events = []
        self.model = FaultAfterTool()

        async def effect():
            self.effects.append("executed")
            return "private result"

        self.agent = Agent(
            self.model,
            tools=[Tool("action", "", fields(), effect)],
            store=self.store,
            observe=self.events.append,
        )

    async def interrupt(self):
        with self.assertRaises(ModelBusy):
            await self.agent.run("begin")
        self.assertTrue(self.agent.can_resume)
        self.assertEqual(self.store.checkout("main"), (None, []))

    async def test_commits_one_complete_turn_only_after_recovery(self):
        await self.interrupt()
        self.assertEqual(await self.agent.resume(), "private result")
        self.assertFalse(self.agent.can_resume)
        self.assertEqual(self.effects, ["executed"])
        self.assertEqual(self.model.requests[-1][1], [])
        turns = self.store.checkout("main")[1]
        self.assertEqual(len(turns), 1)
        self.assertEqual([m.role for m in turns[0]], ["user", "assistant", "tool", "assistant"])
        starts = [e for e in self.events if e["event"] == "run.started"]
        self.assertEqual(starts[1]["resumed_from"], starts[0]["run_id"])
        self.assertNotIn("private result", str(self.events))
        with self.assertRaises(RuntimeError):
            await self.agent.resume()

    async def test_model_cannot_request_more_tools_on_resume(self):
        await self.interrupt()
        self.model.ask_again = True
        with self.assertRaises(ProtocolError):
            await self.agent.resume()
        self.assertEqual(self.effects, ["executed"])
        self.assertFalse(self.agent.history)

    async def test_conflicting_writer_blocks_model_and_tool(self):
        await Agent(DemoModel(), store=self.store).run("other writer")
        with self.assertRaises(SessionConflict):
            await self.agent.run("stale")
        self.assertFalse(self.effects or self.model.requests)
        self.assertFalse(self.agent.cancel())
        with self.assertRaises(RuntimeError):
            self.agent.steer("rejected")

    async def test_session_moving_during_inference_blocks_effects(self):
        original = self.model.complete

        async def race(*args, **kwargs):
            await Agent(DemoModel(), store=self.store).run("concurrent update")
            return await original(*args, **kwargs)

        self.model.complete = race
        with self.assertRaises(SessionConflict):
            await self.agent.run("begin")
        self.assertFalse(self.effects)
        self.assertFalse(self.agent.can_resume)

    async def test_no_replay_to_another_provider(self):
        await self.interrupt()
        self.agent.model = DemoModel()
        with self.assertRaises(RuntimeError):
            await self.agent.resume()
        await self.agent.run("new prompt")
        self.assertFalse(self.agent.can_resume)
        self.assertNotIn("private result", str(self.agent.history))
