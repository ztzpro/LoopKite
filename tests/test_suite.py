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
