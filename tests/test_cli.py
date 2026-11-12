import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from loopkite_cli.__main__ import parser, serve
from loopkite_eval import report


class TerminalTest(unittest.IsolatedAsyncioTestCase):
    async def test_replay_with_trace(self):
        with tempfile.TemporaryDirectory() as directory:
            trace = Path(directory) / "run.jsonl"
            text = '/tool calculate {"op":"*","left":6,"right":7}'
            args = parser().parse_args(["--demo", "--trace", str(trace), text])
            with contextlib.redirect_stdout(io.StringIO()) as stream:
                await serve(args)
            self.assertIn("42", stream.getvalue())
            data = trace.read_text()
            self.assertNotIn("left", data)
            self.assertEqual(report(map(json.loads, data.splitlines()))["tool_calls"], 1)

    async def test_refuse_shared_trace_or_input_targets_before_writing(self):
        with tempfile.TemporaryDirectory() as directory:
            doc = Path(directory) / "untouched.md"
            doc.write_text("original", encoding="utf-8")
            for a, b in [
                ("--trace", "--document"),
                ("--index", "--trace"),
                ("--store", "--index"),
                ("--store", "--document"),
            ]:
                args = parser().parse_args(["--demo", a, str(doc), b, str(doc), "hello"])
                with self.assertRaisesRegex(ValueError, "distinct paths"):
                    await serve(args)
                self.assertEqual(doc.read_text(encoding="utf-8"), "original")

    async def test_reopen_generic_index_across_cli_sessions(self):
        with tempfile.TemporaryDirectory() as directory:
            doc = Path(directory) / "guide.md"
            doc.write_text("# Guide\nLookup instructions", encoding="utf-8")
            options = ["--demo", "--index", str(Path(directory) / "docs.sqlite3")]
            with contextlib.redirect_stdout(io.StringIO()) as output:
                await serve(parser().parse_args([*options, "--document", str(doc), "ingest"]))
                await serve(
                    parser().parse_args([*options, '/tool search_documents {"query":"Lookup"}'])
                )
            self.assertIn("guide.md#p1:0", output.getvalue())
