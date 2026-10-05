import tempfile
import unittest
from pathlib import Path

from loopkite_ai import DemoModel
from loopkite_core import Agent, Limits, Store


class SessionTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / "sessions.sqlite3", "alice")

    async def test_fork_reload_and_stale_writer(self):
        a = Agent(DemoModel(), store=self.store)
        stale = Agent(DemoModel(), store=self.store)
        await a.run("first")
        self.store.fork("main", "variant")
        variant = Agent(DemoModel(), store=self.store, branch="variant")
        await variant.run("second")
        await a.run("third")
        with self.assertRaises(RuntimeError):
            await stale.run("discard")
        reloaded = Agent(DemoModel(), store=self.store)
        self.assertEqual([m.text for m in reloaded.history[::2]], ["first", "third"])
        self.assertEqual([m.text for m in variant.history[::2]], ["first", "second"])

    async def test_history_budget_and_namespace(self):
        events = []
        a = Agent(
            DemoModel(), store=self.store, limits=Limits(history_chars=8), observe=events.append
        )
        await a.run('/tool unknown {"id": 1}')
        await a.run("next")
        self.assertEqual(len(Agent(DemoModel(), store=self.store).history), 6)
        self.assertTrue(any(e["event"] == "context.compacted" for e in events))
        self.store.remember("tea", "green")
        self.assertTrue(self.store.recall("tea"))
        other = Store(self.store.path, "bob")
        self.assertEqual(other.checkout("main"), (None, []))
        self.assertFalse(other.recall("tea"))
