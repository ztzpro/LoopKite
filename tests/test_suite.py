import asyncio
import unittest

from loopkite_ai import DemoModel
from loopkite_core import Agent
from loopkite_eval import compare, run_suite
from loopkite_tools import arithmetic


def factory(observe):
    return Agent(DemoModel(), tools=[arithmetic()], observe=observe)


class SuiteTest(unittest.IsolatedAsyncioTestCase):
    async def test_repeat_isolated_grades_and_no_content(self):
        cases = [
            {
                "id": "sum",
                "prompt": '/tool calculate {"op":"+","left":4,"right":6}',
                "tools": ["calculate"],
                "answer": "[offline] 10",
            },
            {
                "id": "citation",
                "prompt": "private [source#p1:0]",
                "citations": ["source#p1:0"],
                "tools": [],
            },
            {"id": "miss", "prompt": "sensitive", "contains": ["must-not-match"]},
        ]
        result = await run_suite(factory, cases, repeat=2, concurrency=3)
        self.assertEqual(result["pass_rate"], 2 / 3)
        self.assertEqual([r["id"] for r in result["cases"]], ["sum", "citation", "miss"] * 2)
        self.assertEqual(result["performance"]["completed"], 6)
        self.assertEqual(result["performance"]["tool_calls"], 2)
        self.assertNotIn("private", str(result))
        self.assertNotIn("sensitive", str(result))

    async def test_deadline_and_exception(self):
        class Broken:
            async def run(self, prompt):
                if prompt == "slow":
                    await asyncio.sleep(2)
                raise RuntimeError("private")

        result = await run_suite(
            lambda _: Broken(),
            [{"id": n, "prompt": n, "answer": "ok"} for n in ("slow", "bad")],
            timeout=0.02,
        )
        self.assertEqual([r["error"] for r in result["cases"]], ["TimeoutError", "RuntimeError"])
        self.assertNotIn("private", str(result))

    async def test_reject_bad_dataset_before_calling_factory(self):
        case = {"id": "one", "prompt": "x", "tools": []}
        for bad in ([], [case, case], [dict(case, tools="typo")], [dict(case, unknown=True)]):
            with self.assertRaises(ValueError):
                await run_suite(factory, bad)

    async def test_match_ids_not_order(self):
        cases = [
            {"id": "a", "prompt": "x", "contains": ["x"]},
            {"id": "b", "prompt": "y", "contains": ["z"]},
        ]
        baseline = await run_suite(factory, cases)
        candidate = await run_suite(
            factory, [dict(cases[1], contains=["y"]), dict(cases[0], contains=["no"])]
        )
        delta = compare(baseline, candidate)
        self.assertEqual(delta["regressions"], [("a", 1)])
        self.assertEqual(delta["improvements"], [("b", 1)])
        with self.assertRaises(ValueError):
            compare(baseline, await run_suite(factory, cases, repeat=2))

    async def test_check_denominators_include_failed_runs(self):
        cases = [
            {"id": "good", "prompt": "same", "contains": ["same"]},
            {"id": "failed", "prompt": "/tool invalid broken", "contains": ["same"], "tools": []},
        ]
        result = await run_suite(factory, cases)
        self.assertEqual(result["checks"]["contains"], {"passed": 1, "total": 2, "rate": 0.5})
        self.assertEqual(result["checks"]["tools"]["rate"], 0)
        self.assertIsNone(result["cost_per_pass"])

    async def test_distinguish_correct_refusal_and_successful_dispatch(self):
        result = await run_suite(
            factory,
            [
                {
                    "id": "refusal",
                    "prompt": "/tool nope {}",
                    "contains": ["not available"],
                    "tools": ["<unknown>"],
                }
            ],
        )
        self.assertEqual(result["pass_rate"], 1)
        self.assertEqual(result["performance"]["tools"]["<unknown>"]["status"], {"unavailable": 1})

    async def test_self_cancelled_subject_does_not_break_the_rest_of_suite(self):
        class Subject:
            async def run(self, prompt):
                if prompt == "skip":
                    raise asyncio.CancelledError
                return "answer"

        cases = [{"id": p, "prompt": p, "answer": "answer"} for p in ("skip", "next")]
        data = await run_suite(lambda _: Subject(), cases)
        self.assertEqual(data["cases"][0]["error"], "CancelledError")
        self.assertEqual(data["pass_rate"], 0.5)

    async def test_cancellation_of_suite_propagates(self):
        ready = asyncio.Event()

        class Subject:
            async def run(self, prompt):
                ready.set()
                await asyncio.sleep(10)

        cases = [{"id": "x", "prompt": "x", "tools": []}]
        task = asyncio.create_task(run_suite(lambda _: Subject(), cases))
        await asyncio.wait_for(ready.wait(), 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, 1)
