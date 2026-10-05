import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

from loopkite_ai import DemoModel
from loopkite_core import Agent
from loopkite_core.mcp import connect
from loopkite_core.plugins import Plugin, Skill, compose


class PluginTest(unittest.IsolatedAsyncioTestCase):
    async def test_lazy_skill(self):
        read = Mock(return_value="procedure")
        options = compose([Plugin("research", skills=(Skill("review", "summary", read),))])
        a = Agent(DemoModel(), **options)
        await a.run('/tool load_skill {"name":"missing"}')
        read.assert_not_called()
        self.assertIn("procedure", await a.run('/tool load_skill {"name":"review"}'))
        read.assert_called_once()

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "install loopkite-core[mcp]")
    async def test_real_stdio_transport(self):
        cmd = [sys.executable, "-B", str(Path(__file__).with_name("fixture_mcp.py"))]
        async with connect("local", ["add"], command=cmd, deferred=False, approval=False) as plugin:
            a = Agent(DemoModel(), **compose([plugin]))
            self.assertEqual(list(a.registry.entries), ["local_add"])
            self.assertIn("42", await a.run('/tool local_add {"x":17,"y":25}'))
