import asyncio
import tempfile
import unittest
from pathlib import Path

from loopkite_ai import DemoModel, Reply
from loopkite_core import Agent
from loopkite_core.plugins import compose
from loopkite_core.tasks import schedule, workers
from loopkite_tools import arithmetic, workspace


class TasksTest(unittest.IsolatedAsyncioTestCase):
    async def test_child_sees_only_declared_tools(self):
        events = []

        class Child:
            async def complete(self, messages, tools, *, on_text):
                return Reply(str((len(messages), [t["name"] for t in tools])))

        plugin = workers(Child(), tools=[arithmetic()], observe=events.append)
        parent = Agent(DemoModel(), observe=events.append, **compose([plugin]))
        await parent.run("private context")
        answer = await parent.run('/tool delegate {"task":"sum"}')
        self.assertIn("(1, ['calculate'])", answer)
        starts = [e for e in events if e["event"] == "run.started"]
        self.assertEqual(starts[-1]["parent_id"], starts[-2]["run_id"])

    async def test_schedule(self):
        async with schedule(lambda: asyncio.sleep(0, result=42)) as job:
            self.assertEqual(await job, 42)
        async with schedule(lambda: asyncio.sleep(10), interval=1) as task:
            await asyncio.sleep(0)
        self.assertTrue(task.cancelled())

    async def test_workspace_and_approval(self):
        with tempfile.TemporaryDirectory() as root:

            async def yes(call):
                return True

            a = Agent(DemoModel(), approve=yes, **compose([workspace(root, writable=True)]))
            prompt = '/tool create_text {"name":"a.md","text":"Hello"}'
            self.assertIn("created", await a.run(prompt))
            self.assertEqual(Path(root, "a.md").read_text(), "Hello")
            self.assertIn("FileExistsError", await a.run(prompt))
            self.assertIn("PermissionError", await a.run('/tool read_text {"name":"../a.md"}'))
