import tempfile
import unittest
from pathlib import Path

from loopkite_ai import DemoModel
from loopkite_core import Agent, Tool, fields
from loopkite_core.plugins import compose
from loopkite_rag import KnowledgeBase
from loopkite_tools.library import document_plugins, tool_ranker


class LibraryTest(unittest.IsolatedAsyncioTestCase):
    async def test_reopen_and_read_exact_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = Path(tmp) / "guide.md"
            doc.write_text("# Guide\nExact sentence", encoding="utf-8")
            path = Path(tmp) / "kb.db"
            document_plugins(KnowledgeBase, documents=[doc], path=path)
            plugins = document_plugins(KnowledgeBase, documents=[], path=path)
            agent = Agent(DemoModel(), **compose(plugins))
            self.assertIn(
                "Exact sentence",
                await agent.run('/tool read_citation {"citation":"guide.md#p1:0"}'),
            )
            self.assertIn(
                "Error:", await agent.run('/tool read_citation {"citation":"../guide.md#p1:0"}')
            )
            with self.assertRaises(ValueError):
                document_plugins(KnowledgeBase, documents=[doc, doc], path=path)

    async def test_deferred_ranking_does_not_include_stale_or_unoffered_entries(self):
        async def stub():
            return "unused"

        kb = KnowledgeBase(size=40, overlap=4)
        kb.add_pages("retired", ["lookup"])
        tools = [
            Tool("many", "lookup " * 240, fields(), stub, deferred=True),
            Tool("find_record", "record lookup", fields(catalog_id="string"), stub, deferred=True),
            Tool("direct", "lookup", fields(), stub),
        ]
        rank = tool_ranker(kb, tools)
        self.assertCountEqual(await rank("lookup", 2), ["many", "find_record"])
        self.assertEqual(await rank("catalog", 2), ["find_record"])
        self.assertEqual(await rank("find_record", 1), ["find_record"])
        self.assertEqual(await rank(" ", 2), [])
