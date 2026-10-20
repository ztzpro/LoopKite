import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from loopkite_ai import Reply
from loopkite_core import Agent, ContextPolicy, Store


class NoteTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "local.db"

    def test_open_legacy_notes_preserves_data(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "CREATE TABLE notes(scope TEXT,label TEXT,body TEXT,PRIMARY KEY(scope,label))"
            )
            db.execute("INSERT INTO notes VALUES('old','name','LoopKite')")
        store = Store(self.path, "old")
        self.assertEqual(store.recall("name"), ["name: LoopKite"])
        with closing(store.connect()) as db:
            self.assertEqual(
                db.execute("SELECT * FROM notes").fetchall(), [("old", "name", "LoopKite")]
            )
        store.remember("name", "changed")
        self.assertTrue(store.forget("name"))
        self.assertEqual(Store(self.path, "old").recall("name"), [])

    def test_local_override_pin_expiry_and_scope(self):
        store = Store(self.path, "a")
        store.remember("language", "English", pinned=True)
        with patch("loopkite_core.memory.time.time", return_value=100):
            store.remember("language", "中文", branch="topic", ttl=10, pinned=True)
            store.remember("draft", "private", branch="topic")
            self.assertEqual(store.recall("anything", branch="topic"), ["language: 中文"])
            self.assertEqual(store.recall("draft", branch="main"), ["language: English"])
            self.assertFalse(Store(self.path, "b").recall("language", branch="topic"))
        with patch("loopkite_core.memory.time.time", return_value=110):
            self.assertEqual(store.recall("anything", branch="topic"), ["language: English"])
        self.assertFalse(store.forget("draft"))
        self.assertTrue(store.forget("draft", branch="topic"))
        self.assertFalse(store.forget("draft", branch="topic"))
        with self.assertRaises(ValueError):
            store.remember("bad", "ttl", ttl=-1)

    def test_chinese_phrase_and_unicode_normalization(self):
        store = Store(self.path)
        store.remember("知识库", "向量检索")
        store.remember("项目", "检验结果")
        store.remember("Ｐｙｔｈｏｎ", "3.13")
        self.assertEqual(store.recall("如何检索资料"), ["知识库: 向量检索"])
        self.assertEqual(store.recall("python"), ["Ｐｙｔｈｏｎ: 3.13"])
        self.assertEqual(store.recall("python", limit=0), [])

    async def test_recall_respects_branch_and_injection_budget(self):
        store = Store(self.path)
        store.remember("pref", "very long" * 80, pinned=True)
        store.remember("mode", "private answer", branch="draft", pinned=True)
        requests = []
        events = []

        class Model:
            async def complete(self, messages, tools, *, on_text):
                requests.append(messages)
                return Reply("ok")

        a = Agent(
            Model(),
            store=store,
            branch="draft",
            context=ContextPolicy(memory_chars=64),
            observe=events.append,
        )
        await a.run("question")
        self.assertIn("private answer", str(requests[0]))
        self.assertNotIn("very long", str(requests[0]))
        self.assertNotIn("private answer", str(events))
        self.assertNotIn("private answer", str(a.history))
        await Agent(
            Model(), store=store, branch="draft", context=ContextPolicy(memory_chars=0)
        ).run("new")
        self.assertNotIn("private answer", str(requests[1]))
