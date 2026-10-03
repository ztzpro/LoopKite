"""Source checkout entry point; never creates an environment or installs dependencies."""

import runpy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(p) for p in sorted((ROOT / "packages").glob("loopkite-*")) if p.is_dir()]

if __name__ == "__main__":
    action = sys.argv.pop(1) if len(sys.argv) > 1 else "test"
    if action == "test":
        suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"))
        result = unittest.TextTestRunner(verbosity=2 if "-v" in sys.argv else 1).run(suite)
        sys.exit(not result.wasSuccessful() or not result.testsRun)
    if action not in {"cli", "web", "bench"}:
        sys.exit("usage: python dev.py {test|cli|web|bench} ...")
    runpy.run_module("loopkite_" + ("eval" if action == "bench" else action), run_name="__main__")
