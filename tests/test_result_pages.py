import re
import unittest

from loopkite_ai import Call, Reply
from loopkite_core import Agent, ContextPolicy, Limits, Tool, fields


class PagesModel:
    def __init__(self):
        self.key = None

    async def complete(self, messages, tools, *, on_text):
        last = messages[-1]
        if last.text == "start":
            return Reply(calls=(Call("one", "large", {}),))
        if last.text.startswith("[read_result "):
            self.key = re.search(r"ref=(\w+)", last.text)[1]
        if last.text == "reuse" or last.text.startswith("[read_result "):
            args = {"ref": self.key, "offset": 600, "length": 4}
            return Reply(calls=(Call("two", "read_result", args),))
        return Reply(last.text)


async def large():
    return "开" * 600 + "关键证据" + "unread-private-tail"


class ResultPagesTest(unittest.IsolatedAsyncioTestCase):
    async def test_page_visible_only_during_owner_run(self):
        events = []
        model = PagesModel()
        agent = Agent(
            model,
            tools=[Tool("large", "", fields(), large)],
            limits=Limits(result_chars=128),
            context=ContextPolicy(result_cache_chars=1000),
            observe=events.append,
        )
        self.assertEqual(await agent.run("start"), "关键证据")
        self.assertNotIn("unread-private-tail", str(agent.history))
        self.assertNotIn(model.key, str(events))
        self.assertTrue(any(e.get("paged") for e in events))
        self.assertIn("Error:", await agent.run("reuse"))
        self.assertNotIn("read_result", agent.registry.entries)

    async def test_over_capacity_does_not_expose_a_dead_reference(self):
        events = []
        agent = Agent(
            PagesModel(),
            tools=[Tool("large", "", fields(), large)],
            limits=Limits(result_chars=128),
            context=ContextPolicy(result_cache_chars=400),
            observe=events.append,
        )
        text = await agent.run("start")
        self.assertIn("[truncated]", text)
        self.assertNotIn("ref=", text)
        self.assertFalse(any(e.get("paged") for e in events))

    async def test_reader_stays_subject_to_policy(self):
        async def guard(call):
            return call.name != "read_result"

        agent = Agent(
            PagesModel(),
            tools=[Tool("large", "", fields(), large)],
            limits=Limits(result_chars=128),
            context=ContextPolicy(result_cache_chars=1000),
            before_tool=guard,
        )
        self.assertIn("blocked by policy", await agent.run("start"))
