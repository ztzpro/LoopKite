import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from loopkite_tools.paths import data_directory
from loopkite_tools.profiles import add_arguments


class LayoutTest(unittest.TestCase):
    def test_only_frozen_marker_selects_portable_data(self):
        from argparse import ArgumentParser

        with tempfile.TemporaryDirectory() as tmp, patch.object(sys, "frozen", True, create=True):
            root = Path(tmp).resolve()
            with patch.object(sys, "executable", str(root / "loopkite.exe")):
                self.assertEqual(data_directory(), Path.home() / ".loopkite")
                (root / "portable.flag").touch()
                self.assertEqual(data_directory(), root / "Data")
                parser = ArgumentParser()
                add_arguments(parser)
                self.assertEqual(parser.parse_args([]).tools_config, root / "Data" / "tools.json")
                with patch.object(sys, "frozen", False):
                    self.assertEqual(data_directory(), Path.home() / ".loopkite")
