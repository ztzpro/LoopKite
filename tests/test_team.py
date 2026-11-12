import asyncio
import unittest

from loopkite_ai import DemoModel, Reply
from loopkite_core import LimitExceeded, Team, Tool, fields


class TeamTest(unittest.IsolatedAsyncioTestCase):
    async def test_queued_cancellation_and_steering(self):
        entered, release = asyncio.Event(), asyncio.Event()

        class Paused:
            async def complete(self, messages, tools, *, on_text):
                entered.set()
                await release.wait()
                return Reply(messages[-1].text)

        async with Team(Paused(), concurrency=1) as team:
            first = team.submit("start")
            second = team.submit("queued")
            await asyncio.wait_for(entered.wait(), 1)
            self.assertEqual(team.status(), {first.id: "running", second.id: "queued"})
            first.steer("updated")
            second.cancel()
            release.set()
            self.assertEqual((await first.wait()).result.text, "updated")
            self.assertEqual((await second.wait()).status, "cancelled")
        with self.assertRaises(RuntimeError):
            team.submit("invalid")

    async def test_partial_failures_and_parent_trace(self):
        events = []

        class Mixed:
            async def complete(self, messages, tools, *, on_text):
                if messages[-1].text == "bad":
                    raise ValueError("private")
                if messages[-1].text == "slow":
                    await asyncio.sleep(5)
                return Reply("ready")

        async with Team(Mixed(), timeout=0.12, observe=events.append) as team:
            results = await team.gather(["slow", "good", "bad"])
            self.assertEqual([r.status for r in results], ["timeout", "ok", "error"])
            self.assertEqual(results[1].result.parent_id, team.parent_id)
            self.assertNotIn("private", str(results))
            self.assertEqual({e["parent_id"] for e in events}, {team.parent_id})

    async def test_reject_full_batch_before_dispatch(self):
        async with Team(DemoModel(), max_jobs=1) as team:
            with self.assertRaises(LimitExceeded):
                await team.gather(["one", "two"])
            self.assertFalse(team.status())
            child = team.submit("one")
        self.assertEqual((await child.wait()).status, "cancelled")

    async def test_exit_cleans_up_running_children(self):
        started, done = asyncio.Event(), asyncio.Event()

        async def wait():
            started.set()
            try:
                await asyncio.sleep(10)
            finally:
                done.set()

        async with Team(DemoModel(), tools=[Tool("wait", "", fields(), wait)]) as team:
            job = team.submit("/tool wait {}")
            await asyncio.wait_for(started.wait(), 1)
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(job.wait(), 0.01)
            self.assertEqual(job.status, "running")
        self.assertTrue(done.is_set())

    def test_no_privileged_tools(self):
        for name in ("delegate", "delegate_many", "write"):
            with self.assertRaises(ValueError):
                Team(DemoModel(), tools=[Tool(name, "", fields(), None, approval=name == "write")])

    async def test_reject_single_string_instead_of_fanning_out_characters(self):
        async with Team(DemoModel()) as team:
            with self.assertRaises(TypeError):
                await team.gather("not a list")
            self.assertEqual(team.status(), {})
