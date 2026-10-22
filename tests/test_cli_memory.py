import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from loopkite_cli.__main__ import parser, serve
from loopkite_core import Store


class ConsoleNotesTest(unittest.IsolatedAsyncioTestCase):
    async def test_commands_never_go_to_model_or_trace(self):
        with tempfile.TemporaryDirectory() as folder:
            path, trace = Path(folder) / "chat.db", Path(folder) / "trace.jsonl"
            options = parser().parse_args(["--demo", "--store", str(path), "--trace", str(trace)])
            commands = [
                "/remember --pin --ttl 600 topic public note",
                "one",
                "two",
                "/compact 1",
                "/summary",
                "/fork draft",
                "/remember --local topic private note",
                "/memory",
                "/memory topic",
                "/forget --local topic",
                "/memory",
                "/quit",
            ]
            with (
                patch("builtins.input", side_effect=commands),
                contextlib.redirect_stdout(io.StringIO()) as out,
            ):
                await serve(options)
            self.assertIn("[local] topic: private note", out.getvalue())
            self.assertIn("[shared pin] topic: public note", out.getvalue())
            self.assertNotIn("private note", trace.read_text())
            self.assertNotIn("public note", trace.read_text())
            store = Store(path, "general")
            self.assertEqual(len(store.checkout("main")[1]), 2)
            self.assertEqual(store.summary("draft").covered, 1)
            self.assertEqual(store.recall("topic", branch="draft"), ["topic: public note"])

    async def test_bad_commands_stay_local(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.db"
            args = parser().parse_args(["--demo", "--store", str(path)])
            commands = [
                "/remember --ttl -10 topic text",
                "/remember --unknown value",
                "/compact -1",
                "/forget --local",
                "/quit",
            ]
            with (
                patch("builtins.input", side_effect=commands),
                contextlib.redirect_stdout(io.StringIO()) as out,
            ):
                await serve(args)
            self.assertIn("Usage: /remember", out.getvalue())
            self.assertIn("Cannot compact", out.getvalue())
            self.assertEqual(Store(path, "general").checkout("main"), (None, []))
