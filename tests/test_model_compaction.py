import unittest

from loopkite_ai import Call, ProtocolError, Reply, Usage
from loopkite_core import Agent, ContextOverflow, ContextPolicy, LimitExceeded, Limits, Tool, fields
from loopkite_eval import report


class SummaryModel:
    def __init__(self):
        self.batches = []
        self.fail_at = 0

    async def complete(self, messages, tools, *, on_text):
        if messages[0].role == "system":
            self.batches.append((messages, tools))
            if len(self.batches) == self.fail_at:
                return Reply(calls=(Call("blocked", "secret", {}),))
            return Reply(f"summary-{len(self.batches)}", usage=Usage(100, 10))
        if messages[-1].role == "user":
            return Reply(calls=(Call("id", "secret", {"token": "argument-private"}),))
        return Reply("answer")


class ModelCompactionTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.model = SummaryModel()
        self.events = []
        self.executions = 0

        async def secret(token):
            self.executions += 1
            return "tool-private"

        self.agent = Agent(
            self.model,
            observe=self.events.append,
            tools=[Tool("secret", "", fields(token="string"), secret)],
        )
        for i in range(3):
            await self.agent.run(str(i) + "Q" * 300)
        self.events.clear()
        self.agent.context = ContextPolicy(window_tokens=1050, reserve_tokens=100, count=len)

    async def test_bounded_batches_without_tools_or_raw_results(self):
        summary = await self.agent.compact(keep_recent=0, summarize="model")
        self.assertEqual(summary.covered, 3)
        self.assertEqual(summary.text, "summary-3")
        self.assertEqual(len(self.model.batches), 3)
        self.assertTrue(all(not tools for _, tools in self.model.batches))
        self.assertNotIn("private", str(self.model.batches))
        self.assertIn("summary-2", str(self.model.batches[2]))
        self.assertNotIn("summary-2", str(self.events))
        stats = report(self.events)
        self.assertEqual(stats["usage"]["input_tokens"], 300)
        self.assertEqual(stats["runs"], 0)

    async def test_model_cannot_dispatch_or_partially_commit(self):
        self.model.fail_at = 2
        with self.assertRaises(ProtocolError):
            await self.agent.compact(keep_recent=0, summarize="model")
        self.assertEqual(self.executions, 3)
        self.assertEqual(self.agent.summary.covered, 0)
        self.assertEqual(len(self.agent.history), 12)

    async def test_rejects_oversized_single_exchange_and_token_overrun(self):
        self.agent.context = ContextPolicy(window_tokens=200, reserve_tokens=20, count=len)
        with self.assertRaises(ContextOverflow):
            await self.agent.compact(summarize="model")
        self.assertFalse(self.model.batches)
        self.agent.context = ContextPolicy()
        self.agent.limits = Limits(tokens=10)
        with self.assertRaises(LimitExceeded):
            await self.agent.compact(summarize="model")
        self.assertEqual(self.agent.summary.covered, 0)
