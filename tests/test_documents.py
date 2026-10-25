import tempfile
import unittest
from pathlib import Path

from loopkite_rag import KnowledgeBase


class DocumentsTest(unittest.TestCase):
    def test_section_hierarchy_and_original_coordinates(self):
        raw = "# 方法\n介绍\n## 筛选\n```md\n# 不是标题\n```\n双人复核\n# 结论\n未报告\n"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "record.md"
            path.write_text(raw, encoding="utf-8")
            kb = KnowledgeBase()
            self.assertEqual(kb.add_document(path), 3)
            hit = kb.search("双人复核")[0].chunk
            self.assertEqual(hit.heading, "方法 / 筛选")
            self.assertEqual(raw[hit.offset : hit.offset + len(hit.text)], hit.text)
            self.assertEqual(kb.resolve(hit.citation), hit)
            with self.assertRaises(KeyError):
                kb.resolve("../record.md#p1:0")

    def test_scoped_search_and_diversity(self):
        kb = KnowledgeBase()
        kb.add_pages("a", ["review", "review"])
        kb.add_pages("b", ["review protocol"])
        self.assertEqual(kb.sources, {"a": 2, "b": 1})
        self.assertEqual([h.chunk.source for h in kb.search("review", per_source=1)], ["a", "b"])
        self.assertEqual(kb.search("review", sources=[]), [])
        self.assertEqual(kb.search("review", sources=["b"])[0].chunk.source, "b")

    def test_overlap_advances_even_around_blank_lines(self):
        kb = KnowledgeBase(size=6, overlap=5)
        kb.add_pages("a", ["ab\n\ncd\ndef\n"])
        self.assertLessEqual(kb.sources["a"], 11)
        self.assertEqual(kb.resolve("a#p1:0").text, "ab\n\ncd")
