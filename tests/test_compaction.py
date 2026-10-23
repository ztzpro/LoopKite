import asyncio
import tempfile
import unittest
from pathlib import Path

from loopkite_ai import DemoModel, Message, Reply
from loopkite_core import Agent, ContextPolicy, SessionConflict, Store, Summary


class SummaryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name) / "test.db", "alice")

    async def test_checkpoint_fork_increment_and_reload(self):
        agent = Agent(DemoModel(), store=self.store)
        for text in ("first", "second", "third"):
            await agent.run(text)
        first = await agent.compact(keep_recent=1)
        self.assertEqual(first.covered, 2)
        self.assertNotIn("third", first.text)
        self.store.fork("main", "other")
        await agent.run("fourth")

        async def merge(previous, incoming):
            self.assertEqual(previous, first.text)
            self.assertEqual([t.questions for t in incoming], [("third",)])
            return "merged checkpoint"

        await agent.compact(keep_recent=1, summarize=merge)
        self.assertEqual(Agent(DemoModel(), store=self.store, branch="other").summary, first)
        self.assertEqual(Store(self.store.path, "bob").summary("main"), Summary())
        prompts = []

        class Capture:
            async def complete(self, messages, *args, **kwargs):
                prompts.append(messages)
                return Reply("answer")

        restored = Agent(Capture(), store=self.store)
        self.assertEqual(len(restored.history), 8)
        await restored.run("next")
        self.assertIn("merged checkpoint", prompts[0][0].text)
        self.assertEqual([m.text for m in prompts[0][1:]], ["fourth", "[offline] fourth", "next"])

    async def test_failed_compaction_does_not_mutate_history_or_progress(self):
        agent = Agent(DemoModel(), store=self.store)
        await agent.run("hello")

        async def bad(previous, incoming):
            return ""

        with self.assertRaises(ValueError):
            await agent.compact(keep_recent=0, summarize=bad)
        self.assertEqual(agent.summary, Summary())
        self.assertFalse(agent.busy)
        self.assertEqual(self.store.summary("main"), Summary())
        self.assertEqual(len(agent.history), 2)

    async def test_stale_compactor_cannot_overwrite_newer_checkpoint(self):
        a = Agent(DemoModel(), store=self.store)
        await a.run("one")
        await a.run("two")
        b = Agent(DemoModel(), store=self.store)
        await a.compact(keep_recent=0)
        with self.assertRaises(SessionConflict):
            await b.compact(keep_recent=1)
        self.assertEqual(self.store.summary("main"), a.summary)

    async def test_cancelled_callback_releases_agent(self):
        running = asyncio.Event()

        async def slow(previous, incoming):
            running.set()
            await asyncio.sleep(10)

        agent = Agent(DemoModel(), store=self.store)
        await agent.run("text")
        task = asyncio.create_task(agent.compact(keep_recent=0, summarize=slow))
        await asyncio.wait_for(running.wait(), 1)
        with self.assertRaises(RuntimeError):
            await agent.run("overlap")
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(agent.busy)
        self.assertEqual(self.store.summary("main"), Summary())

    def test_automatic_excerpt_never_contains_raw_tool_messages(self):
        old = [
            Message("user", "short"),
            Message("tool", "sensitive" * 200),
            Message("assistant", "kept answer"),
        ]
        view = ContextPolicy().prepare(
            system=[],
            history=[old],
            schemas=[],
            active=[Message("user", "next")],
            history_chars=400,
        )
        self.assertIn("kept answer", view.messages[0].text)
        self.assertNotIn("sensitive", str(view))
        self.assertGreater(view.summary_chars, 0)

    async def test_old_agent_must_not_replay_compacted_turns(self):
        writer = Agent(DemoModel(), store=self.store)
        await writer.run("first")
        stale = Agent(DemoModel(), store=self.store)
        await writer.compact(keep_recent=0)
        with self.assertRaises(SessionConflict):
            await stale.run("next")
        self.assertEqual(len(stale.history), 2)

    async def test_compaction_during_request_prevents_stale_commit(self):
        writer = Agent(DemoModel(), store=self.store)
        await writer.run("first")

        class Concurrent:
            async def complete(self, *args, **kwargs):
                await writer.compact(keep_recent=0)
                return Reply("obsolete")

        with self.assertRaises(SessionConflict):
            await Agent(Concurrent(), store=self.store).run("next")
        self.assertEqual(len(self.store.checkout("main")[1]), 1)
