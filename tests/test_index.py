import tempfile
import unittest
from pathlib import Path

from loopkite_rag import IndexConflict, KnowledgeBase


class IndexTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "index.db"
        self.encoded = []

    def embed(self, texts):
        self.encoded.extend(texts)
        return [[1, 0] if text == "blue" else [0, 1] for text in texts]

    def index(self):
        return KnowledgeBase(path=self.path, embed=self.embed, embedding_id="fixture")

    def test_incremental_vector_reuse_across_processes(self):
        self.index().add_pages("doc", ["blue", "red", "red"])
        kb = self.index()
        kb.add_pages("doc", ["blue", "red", "red"])
        kb.add_pages("doc", ["red", "blue", "green"])
        self.assertEqual(self.encoded, ["blue", "red", "green"])
        self.assertEqual(self.index().search("blue", mode="dense")[0].chunk.page, 2)
        self.assertEqual(self.index().resolve("doc#p3:0").text, "green")
        self.assertTrue(kb.remove_source("doc"))
        self.assertEqual(self.index().sources, {})

    def test_stale_write_is_rejected_without_publishing_in_memory(self):
        first, second = self.index(), self.index()
        first.add_pages("a", ["one"])
        with self.assertRaises(IndexConflict):
            second.add_pages("a", ["different"])
        self.assertEqual(second.sources, {})
        self.assertEqual(self.index().resolve("a#p1:0").text, "one")

    def test_namespace_and_config_are_enforced(self):
        self.index().add_pages("test", ["blue"])
        with self.assertRaises(ValueError):
            KnowledgeBase(path=self.path, embed=self.embed, embedding_id="other")
        with self.assertRaises(ValueError):
            KnowledgeBase(path=self.path, embed=self.embed)
        self.assertEqual(KnowledgeBase(path=self.path, namespace="medical").sources, {})

    def test_invalid_replacement_preserves_persisted_data(self):
        kb = self.index()
        kb.add_pages("a", ["blue"])
        kb.embed = lambda texts: [[1, 2, 3]]
        with self.assertRaises(ValueError):
            kb.add_pages("a", ["red"])
        self.assertEqual(self.index().resolve("a#p1:0").text, "blue")
