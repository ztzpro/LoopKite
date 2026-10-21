import asyncio
import tempfile
import unittest
from pathlib import Path

from loopkite_ai import Call, Reply
from loopkite_core import Agent, ContextPolicy, Store, Tool, fields
from loopkite_rag import SemanticRanker


class Capture:
    def __init__(self):
        self.requests = []

    async def complete(self, messages, tools, *, on_text):
        self.requests.append(messages)
        if tools and len(self.requests) == 1:
            return Reply(calls=(Call("read", "check", {}),))
        return Reply("done")


class RecallTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "test.db", "a")
        self.model = Capture()

    async def test_opt_in_semantic_ranking_and_scoped_cache(self):
        self.store.remember("fruit", "apple")
        self.store.remember("not allowed", "mango", branch="other")
        self.store.remember("rule", "pinned", pinned=True)
        self.store.remember("large", "x" * 3000)
        Store(self.store.path, "b").remember("forbidden", "orange")
        sent, events = [], []

        def embed(texts):
            sent.append(texts)
            return [[1, 0] for _ in texts]

        async def check():
            return "result"

        agent = Agent(
            self.model,
            store=self.store,
            rank_notes=SemanticRanker(embed, min_similarity=0.8),
            tools=[Tool("check", "", fields(), check)],
            observe=events.append,
        )
        await agent.run("苹果")
        self.assertEqual(sent, [["苹果", "fruit: apple"]])
        self.assertIn("rule: pinned", self.model.requests[0][0].text)
        self.assertIn("fruit: apple", self.model.requests[1][1].text)
        self.assertNotIn("apple", str(events))
        self.assertEqual(
            [e["method"] for e in events if e["event"] == "memory.recalled"], ["hybrid"]
        )

    async def test_forget_during_ranking_does_not_inject_stale_text(self):
        self.store.remember("old", "secret")

        async def remove(query, texts):
            self.store.forget("old")
            return [0]

        await Agent(self.model, store=self.store, rank_notes=remove).run("old")
        self.assertNotIn("secret", str(self.model.requests))

    async def test_invalid_ranker_falls_back_and_zero_disables(self):
        self.store.remember("theme", "dark")
        events = []

        async def invalid(query, texts):
            return [-1]

        await Agent(self.model, store=self.store, rank_notes=invalid, observe=events.append).run(
            "theme"
        )
        self.assertIn("dark", str(self.model.requests[0]))
        self.assertIn("fallback", str(events))
        agent = Agent(
            self.model, store=self.store, rank_notes=invalid, context=ContextPolicy(memory_limit=0)
        )
        await agent.run("theme")
        self.assertNotIn("dark", str(self.model.requests[1]))

    async def test_cancel_during_recall_is_not_a_fallback(self):
        self.store.remember("fruit", "apple")

        async def stop(*args):
            raise asyncio.CancelledError

        with self.assertRaises(asyncio.CancelledError):
            await Agent(self.model, store=self.store, rank_notes=stop).run("fruit")
        self.assertFalse(self.model.requests)
