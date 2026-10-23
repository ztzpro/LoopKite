import unittest

from loopkite_ai import DemoModel
from loopkite_core import Agent
from loopkite_eval import Rates, benchmark, evaluate, report, retrieval


class MetricsTest(unittest.IsolatedAsyncioTestCase):
    def test_no_double_credit(self):
        row = retrieval(["a", "b"], ["c", "a", "a", "b"], 3)
        self.assertEqual(row["recall"], 0.5)
        self.assertEqual(row["rr"], 0.5)
        self.assertLess(row["ndcg"], 1)
        self.assertEqual(benchmark(lambda q, k: [q], [{"query": "x", "expected": ["x"]}])["mrr"], 1)

    def test_price_and_parent_latency(self):
        root = {"event": "run.finished", "status": "ok", "elapsed": 5}
        usage = {"input_tokens": 10, "cached_tokens": 3, "output_tokens": 2}
        result = report(
            [
                root,
                dict(root, parent_id="x", elapsed=12),
                {"event": "model.finished", "usage": usage},
            ],
            Rates(2, 1, 5),
        )
        self.assertEqual(result["cost"], 27 / 1e6)
        self.assertEqual(result["latency_s"]["p95"], 5)

    async def test_completion_is_not_accuracy(self):
        events = []
        a = Agent(DemoModel(), observe=events.append)

        async def run(text):
            return await a.run(text, on_text=lambda _: None)

        results = await evaluate(run, [{"id": 1, "prompt": "hello"}], lambda _, text: text == "bye")
        metrics = report(events)
        self.assertEqual(results["pass_rate"], 0)
        self.assertEqual(metrics["completed"], 1)
        self.assertIsNotNone(metrics["ttft_s"])
        self.assertIsNone(metrics["usage"])

    def test_context_report_uses_each_requests_own_budget(self):
        views = [
            {
                "event": "context.prepared",
                "estimated_input": 80,
                "budget": 100,
                "notes_used": 2,
                "summary_chars": 0,
            },
            {
                "event": "context.prepared",
                "estimated_input": 500,
                "budget": 1000,
                "notes_used": 0,
                "summary_chars": 23,
            },
        ]
        stats = report(
            [
                *views,
                {"event": "context.compacted"},
                {"event": "tool.finished", "paged": True, "seconds": 0.1, "ok": True},
            ]
        )
        self.assertEqual(
            stats["context"],
            {
                "requests": 2,
                "peak_fraction": 0.8,
                "estimated_peak": 500,
                "compacted_requests": 1,
                "overflows": 0,
                "with_notes": 1,
                "with_summary": 1,
                "paged_results": 1,
            },
        )
        self.assertIsNone(stats["usage"])
        self.assertIsNone(report([])["context"]["estimated_peak"])
