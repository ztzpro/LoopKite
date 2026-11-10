"""Exercise the full optional literature path without a live model or medical service."""

import importlib.util
import json
import sys
import tempfile
import unittest
from importlib.metadata import entry_points
from pathlib import Path

import httpx
from loopkite_ai import ChatModel, DemoModel
from loopkite_core import Agent, Store
from loopkite_core.plugins import compose, installed
from loopkite_eval import report
from loopkite_rag import KnowledgeBase


@unittest.skipUnless(
    entry_points(group="loopkite.plugins", name="medical"), "requires medical plugin"
)
class LiteratureTest(unittest.IsolatedAsyncioTestCase):
    async def test_stream_search_quote_and_branch_replay(self):
        calls, trace = [], []
        citation = "public-notes.md#p1:0"
        quote = "双人独立筛选"

        def respond(request):
            data = json.loads(request.content)
            calls.append(data)
            self.assertTrue(data["stream"])
            self.assertEqual(
                {t["function"]["name"] for t in data["tools"]},
                {"load_skill", "verify_quote", "search_literature"},
            )
            if len(calls) == 1:
                name, args = "search_literature", {"query": "筛选"}
            elif len(calls) == 2:
                passage = json.loads(data["messages"][-1]["content"])[0]
                self.assertEqual(passage["citation"], citation)
                self.assertIn(quote, passage["text"])
                name, args = "verify_quote", {"citation": citation, "quote": quote}
            else:
                self.assertTrue(json.loads(data["messages"][-1]["content"])["exact_match"])
                name, args = None, None
            if name:
                tool = {
                    "index": 0,
                    "id": f"call-{len(calls)}",
                    "function": {"name": name, "arguments": json.dumps(args)},
                }
                choice = {"delta": {"tool_calls": [tool]}, "finish_reason": "tool_calls"}
            else:
                choice = {"delta": {"content": f"{quote} [{citation}]"}, "finish_reason": "stop"}
            rows = [{"choices": [choice]}, {"usage": {"prompt_tokens": 20, "completion_tokens": 5}}]
            body = "".join(f"data: {json.dumps(row)}\n\n" for row in rows) + "data: [DONE]\n\n"
            return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            doc = Path(__file__).resolve().parents[1] / "examples" / "public-notes.md"
            storage = Store(root / "history.db", "literature")
            KnowledgeBase(path=root / "docs.db", namespace="medical").add_document(doc)
            plugin = installed(
                "medical", knowledge=KnowledgeBase(path=root / "docs.db", namespace="medical")
            )
            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                model = ChatModel("mock", "https://fixture.invalid/v1", client=client)
                agent = Agent(model, store=storage, observe=trace.append, **compose([plugin]))
                frames = [item async for item in agent.stream("筛选方法？")]
            self.assertIn(citation, frames[-1]["text"])
            self.assertEqual(len(calls), 3)
            self.assertNotIn(quote, str(trace))
            self.assertEqual(report(trace)["usage"]["input_tokens"], 60)
            storage.fork("main", "review")
            replay = Agent(DemoModel(), store=storage, branch="review")
            self.assertEqual(replay.history, agent.history)
            self.assertNotIn("search_literature", replay.registry.entries)

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "requires MCP SDK")
    async def test_tooluniverse_adapter_requires_approval(self):
        from loopkite_medical import tooluniverse

        cmd = [sys.executable, "-B", str(Path(__file__).with_name("fixture_mcp.py"))]
        approved = []

        async def allow(call):
            approved.append(call.name)
            return True

        async with tooluniverse(command=cmd) as remote:
            options = compose([remote])
            prompt = '/tool tu_PubMed_search_articles {"query":"screening"}'
            denied = Agent(DemoModel(), **options)
            self.assertEqual(list(denied.registry.entries), ["tu_PubMed_search_articles"])
            self.assertIn("permission denied", await denied.run(prompt))
            agent = Agent(DemoModel(), approve=allow, **options)
            self.assertIn("fixture-article", await agent.run(prompt))
            self.assertEqual(approved, ["tu_PubMed_search_articles"])
