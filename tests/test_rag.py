import unittest

from loopkite_rag import KnowledgeBase


class RetrievalTest(unittest.TestCase):
    def test_page_citations_and_replace(self):
        kb = KnowledgeBase(size=10, overlap=2)
        kb.add_pages("指南", ["", "如何使用向量数据库查询文本"])
        hit = kb.search("向量")[0]
        self.assertEqual(hit.chunk.citation, "指南#p2:0")
        kb.add_pages("指南", ["全新内容"])
        self.assertEqual(kb.search("向量"), [])

    def test_hybrid_recall_and_reranking(self):
        def embed(texts):
            return [[1, 0] if t != "apple" else [0, 1] for t in texts]

        kb = KnowledgeBase(embed=embed)
        kb.add_pages("fruit", ["apple", "pear"])
        self.assertEqual(kb.search("apple", mode="bm25")[0].chunk.page, 1)
        self.assertEqual(kb.search("梨", mode="dense")[0].chunk.page, 2)
        self.assertGreater(kb.search("apple")[0].score, 1 / 61)
        kb.rerank = lambda query, docs: [int(doc == "pear") for doc in docs]
        self.assertEqual(kb.search("apple")[0].chunk.page, 2)

    def test_invalid_vectors_do_not_replace_source(self):
        kb = KnowledgeBase(embed=lambda texts: [[1, 2]])
        kb.add_pages("doc", ["abc"])
        with self.assertRaises(ValueError):
            kb.add_pages("doc", ["bad", "data"])
        self.assertEqual(kb.search("abc")[0].chunk.text, "abc")
