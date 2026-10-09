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
