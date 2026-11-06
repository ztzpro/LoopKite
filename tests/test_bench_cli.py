import tempfile
import unittest
from pathlib import Path

from loopkite_cli.bench import parser, run


class BenchCLI(unittest.IsolatedAsyncioTestCase):
    async def test_baseline_and_no_overwrite(self):
        root = Path(__file__).resolve().parents[1] / "examples"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "report.json"
            args = [
                str(root / "bench.jsonl"),
                "--document",
                str(root / "public-notes.md"),
                "--repeat",
                "2",
                "--concurrency",
                "2",
            ]
            options = parser().parse_args(
                [*args, "--workers", "--out", str(path), "--min-pass", "1"]
            )
            data, code = await run(options)
            self.assertEqual(code, 0)
            self.assertEqual(data["performance"]["children"]["completed"], 4)
            self.assertNotIn("KT-17", path.read_text())
            with self.assertRaises(FileExistsError):
                await run(options)
            result, code = await run(parser().parse_args([*args, "--baseline", str(path)]))
            self.assertEqual(code, 1)
            self.assertEqual(len(result["comparison"]["regressions"]), 2)
            with self.assertRaises(ValueError):
                await run(parser().parse_args([*args, "--repeat", "1", "--baseline", str(path)]))

    async def test_bad_json_and_threshold(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "cases.jsonl"
            path.write_text("\n{bad}")
            options = parser().parse_args([str(path), "--min-pass", "1"])
            with self.assertRaisesRegex(ValueError, "line 2"):
                await run(options)
            path.write_text('{"id":"one","prompt":"actual","answer":"expected"}')
            data, code = await run(options)
            self.assertEqual(code, 1)
            self.assertNotIn("actual", str(data))
