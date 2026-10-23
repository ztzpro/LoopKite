import unittest

from loopkite_ai import Call, Message, Reply
from loopkite_core import Agent, ContextOverflow, ContextPolicy, Tool, estimate_tokens, fields


class ContextTest(unittest.IsolatedAsyncioTestCase):
    def test_estimates_and_reserved_output(self):
        self.assertGreater(estimate_tokens("知识库"), estimate_tokens("abc"))
        with self.assertRaises(ValueError):
            ContextPolicy(window_tokens=32, reserve_tokens=32)
        with self.assertRaises(ValueError):
            ContextPolicy(count=lambda _: -1).prepare(
                system=[], history=[], active=[Message("user", "x")], schemas=[]
            )

    def test_history_removed_at_whole_exchange_boundary(self):
        tool = [
            Message("user", "past"),
            Message("assistant", "", (Call("id", "read", {}),)),
            Message("tool", "private" * 40, call_id="id"),
            Message("assistant", "done"),
        ]
        recent = [Message("user", "recent"), Message("assistant", "answer")]
        active = [Message("user", "new")]
        policy = ContextPolicy(window_tokens=500, reserve_tokens=110, count=len)
        view = policy.prepare(system=[], history=[tool, recent], active=active, schemas=[])
        self.assertEqual(view.messages[1:], recent + active)
        self.assertIn("Q: past", view.messages[0].text)
        self.assertNotIn("private", str(view.messages))
        self.assertFalse(view.messages[0].calls)
        plain = ContextPolicy(window_tokens=500, reserve_tokens=110, count=len, summary_chars=0)
        no_summary = plain.prepare(system=[], history=[tool, recent], active=active, schemas=[])
        self.assertEqual(no_summary.messages, recent + active)
        self.assertEqual(view.history_dropped, 1)
        self.assertLessEqual(view.input_tokens, 390)

    async def test_oversized_schema_blocks_request_before_model(self):
        class Never:
            async def complete(self, *args, **kwargs):
                raise AssertionError("unexpected model call")

        events = []
        policy = ContextPolicy(window_tokens=500, reserve_tokens=100, count=len)
        agent = Agent(
            Never(),
            context=policy,
            observe=events.append,
            tools=[Tool("large", "secret" * 100, fields(), Never().complete)],
        )
        with self.assertRaises(ContextOverflow) as result:
            await agent.run("private prompt")
        self.assertEqual(result.exception.available, 400)
        self.assertFalse(agent.history)
        self.assertNotIn("secret", str(events))
        self.assertIn("context.overflow", [e["event"] for e in events])

    async def test_current_tool_results_shrink_only_in_model_view(self):
        inputs = []

        async def read():
            return "private" * 500

        class Model:
            async def complete(self, messages, tools, *, on_text):
                inputs.append(messages)
                if len(inputs) == 1:
                    return Reply(calls=(Call("a", "read", {}), Call("b", "read", {})))
                return Reply("ok")

        events = []
        agent = Agent(
            Model(),
            observe=events.append,
            system="keep me",
            tools=[Tool("read", "docs", fields(), read)],
            context=ContextPolicy(window_tokens=1200, reserve_tokens=100, count=len),
        )
        await agent.run("prompt")
        self.assertEqual(inputs[1][0].text, "keep me")
        self.assertEqual([m.call_id for m in inputs[1][-2:]], ["a", "b"])
        self.assertEqual(inputs[1][-2].text, "[clipped]")
        self.assertTrue(inputs[1][-1].text.endswith("[clipped]"))
        self.assertEqual(len(agent.history[-2].text), 3500)
        views = [e for e in events if e["event"] == "context.prepared"]
        self.assertEqual(len(views), 2)
        self.assertTrue(all(e["estimated_input"] <= 1100 and e["schema_tokens"] > 0 for e in views))
        self.assertNotIn("private", str(events))

    async def test_oversized_call_never_starts_side_effect(self):
        effects, events = [], []

        async def write(text):
            effects.append(text)
            return "ok"

        class Model:
            async def complete(self, *args, **kwargs):
                return Reply(calls=(Call("a", "write", {"text": "private" * 300}),))

        agent = Agent(
            Model(),
            tools=[Tool("write", "write", fields(text="string"), write)],
            context=ContextPolicy(window_tokens=700, reserve_tokens=100, count=len),
            observe=events.append,
        )
        with self.assertRaises(ContextOverflow):
            await agent.run("save")
        self.assertFalse(effects)
        self.assertFalse(agent.history)
        self.assertTrue(any(e.get("before_tools") for e in events))
        self.assertNotIn("private", str(events))
