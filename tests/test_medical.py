import unittest
from importlib.metadata import entry_points
from pathlib import Path

from loopkite_ai import DemoModel
from loopkite_core import Agent
from loopkite_core.plugins import compose, installed
from loopkite_eval import benchmark
from loopkite_rag import KnowledgeBase


class MedicalTest(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(entry_points(group="loopkite.plugins", name="medical"), "optional plugin")
    async def test_installed_extension(self):
        source = Path(__file__).resolve().parents[1] / "examples" / "public-notes.md"
        plugin = installed("medical", documents=[source])
        a = Agent(DemoModel(), **compose([plugin]))
        hit = await a.run('/tool search_literature {"query":"独立筛选"}')
        self.assertIn("public-notes.md#p1:0", hit)
        self.assertIn("KT-17", hit)
        skill = await a.run('/tool load_skill {"name":"literature_review"}')
        self.assertIn("PMID", skill)
        self.assertNotIn("search_literature", Agent(DemoModel()).registry.entries)

    def test_fixture_evidence(self):
        index = KnowledgeBase()
        index.add_pages("methods", ["独立筛选，分歧由第三人复核"])
        index.add_pages("metadata", ["文献编码与归档"])

        def search(query, k):
            return [h.chunk.source for h in index.search(query, k)]

        cases = [
            {"query": "筛选", "expected": ["methods"]},
            {"query": "归档", "expected": ["metadata"]},
        ]
        self.assertEqual(benchmark(search, cases, 1)["recall"], 1)
