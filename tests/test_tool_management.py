"""Shared profiles, real registration, and web approval boundaries."""

import asyncio
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from loopkite_ai import Call, DemoModel
from loopkite_cli.__main__ import parser, serve
from loopkite_core import Agent
from loopkite_core.mcp import tool_listing
from loopkite_rag import KnowledgeBase
from loopkite_tools.management import ToolManager
from loopkite_tools.profiles import Server, ToolProfile, from_arguments
from loopkite_web.app import create_app
from loopkite_web.tool_ui import ApprovalChannel


class ProfileTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "tools.json"

    def args(self, *args):
        return parser().parse_args(["--tools-config", str(self.path), *args])

    async def test_defaults_cli_save_reload_and_overrides(self):
        self.assertTrue(from_arguments(self.args()).workers)
        with contextlib.redirect_stdout(io.StringIO()):
            await serve(self.args("--workspace", str(self.root), "--no-workers", "--save-tools"))
        saved = ToolProfile.load(self.path)
        self.assertTrue(saved.read)
        self.assertFalse(saved.create or saved.workers)
        self.assertTrue(from_arguments(self.args("--workers")).workers)
        self.assertFalse(from_arguments(self.args("--no-saved-tools")).read)
        self.assertEqual(ToolProfile.load(self.path), saved)

        def commands():
            yield "/tools"
            ToolProfile(calculate=False).save(self.path)
            yield "/tools reload"
            yield "/tools delegate"
            yield "/quit"

        with (
            patch("builtins.input", side_effect=commands()),
            contextlib.redirect_stdout(io.StringIO()) as out,
        ):
            await serve(self.args())
        self.assertIn("read_text", out.getvalue())
        self.assertIn('"name": "delegate"', out.getvalue())

    async def test_boundary_validation_and_no_overwrite(self):
        for data in [
            {"concurrency": 9},
            {"create": True},
            {"root": "relative", "read": True},
            {"servers": [{"url": "http://localhost/mcp", "namespace": "a"}]},
        ]:
            with self.assertRaises(ValueError):
                ToolProfile.model_validate(data)
        for url in [
            "https://user:pwd@host/mcp",
            "http://remote.invalid/mcp",
            "https://host/mcp?key=s",
        ]:
            with self.assertRaises(ValueError):
                Server(url=url, namespace="srv")
        with self.assertRaises(ValueError):
            from_arguments(self.args("--trace", str(self.path)))
        manager = ToolManager(ToolProfile(root=str(self.root), create=True), KnowledgeBase)
        opts = manager.bind(DemoModel(), None)
        self.assertNotIn("read_text", [t.name for t in opts["tools"]])
        agent = Agent(DemoModel(), **opts)
        self.assertIn(
            "permission denied", await agent.run('/tool create_text {"name":"n.md","text":"x"}')
        )
        self.assertFalse((self.root / "n.md").exists())

    async def test_mcp_pagination_and_whitelist(self):
        class Pages:
            async def list_tools(self, cursor):
                return SimpleNamespace(
                    tools=[cursor or "first"], nextCursor="second" if not cursor else None
                )

        self.assertEqual([name async for name in tool_listing(Pages())], ["first", "second"])
        server = Server(
            namespace="docs", url="http://localhost/mcp", allow=["query"], deferred=True
        )
        manager = ToolManager(ToolProfile(servers=[server]), KnowledgeBase)
        items = {
            name: {"name": name, "description": "search", "parameters": {"type": "object"}}
            for name in ["query", "excluded"]
        }
        with patch("loopkite_tools.management.discover_server", return_value=items):
            await manager.load_servers()
        opts = manager.bind(DemoModel(), None)
        tools = {item["name"]: item for item in manager.catalog}
        self.assertTrue(tools["docs_query"]["approval"])
        self.assertTrue(tools["docs_query"]["deferred"])
        self.assertIn("search_tools", tools)
        self.assertNotIn("docs_excluded", tools)
        self.assertIn("docs_query", await opts["rank_tools"]("search", 5))


class ToolConsoleTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "tools.json"
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(demo=True, tools_path=self.path)),
            base_url="http://localhost",
            headers={"X-LoopKite": "1"},
        )
        self.addAsyncCleanup(self.client.aclose)

    async def test_shared_knowledge_settings_rollback_and_revoke(self):
        doc = self.root / "a.md"
        doc.write_text("Pluto has moons", encoding="utf8")
        initial = (await self.client.get("/api/info")).json()
        self.assertEqual(initial["tools"], ["calculate", "delegate", "delegate_many"])
        profile = {"documents": [str(doc)], "rag": True, "disabled": ["delegate", "read_citation"]}
        reply = await self.client.post("/api/tools", json={"profile": profile, "remember": True})
        self.assertEqual(reply.status_code, 200, reply.text)
        self.assertEqual(
            set(reply.json()["tools"]), {"calculate", "delegate_many", "search_documents"}
        )
        self.assertEqual(ToolProfile.load(self.path).documents, [str(doc)])
        with contextlib.redirect_stdout(io.StringIO()) as output:
            await serve(parser().parse_args(["--tools-config", str(self.path), "--list-tools"]))
        self.assertEqual(json.loads(output.getvalue()), reply.json()["catalog"])
        stale = await self.client.post(
            "/api/tools", headers={"X-LoopKite-Revision": initial["revision"]}, json={"profile": {}}
        )
        self.assertEqual(stale.status_code, 409)
        invalid = await self.client.post(
            "/api/tools",
            json={
                "profile": {"rag": True, "documents": [str(self.root / "missing.txt")]},
                "remember": True,
            },
        )
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual((await self.client.get("/api/info")).json(), reply.json())
        self.assertEqual(ToolProfile.load(self.path).documents, [str(doc)])
        result = await self.client.post(
            "/api/run", json={"text": '/tool search_documents {"query":"Pluto"}'}
        )
        self.assertIn("Pluto has moons", result.text)
        key = json.loads(result.text.splitlines()[0][6:])["id"]
        updated = await self.client.post("/api/tools", json={"profile": {}, "remember": True})
        self.assertNotIn("search_documents", updated.json()["tools"])
        self.assertEqual(
            (await self.client.post("/api/run", json={"text": "test", "session": key})).status_code,
            404,
        )
        self.assertTrue(doc.is_file())
        self.assertEqual(ToolProfile.load(self.path).documents, [])

    async def test_untrusted_request_and_stale_approval(self):
        denied = await self.client.post(
            "/api/tools", json={"profile": {}}, headers={"X-LoopKite": "0"}
        )
        self.assertEqual(denied.status_code, 403)
        stale = await self.client.post("/api/approval", json={"token": "0" * 32, "allow": True})
        self.assertEqual(stale.status_code, 409)
        with patch("loopkite_web.app.choose_paths", return_value=[str(self.root)]):
            self.assertEqual(
                (await self.client.post("/api/tools/pick/folder")).json()["paths"], [str(self.root)]
            )

    async def test_approval_is_single_use_and_disconnect_cleans_up(self):
        pending = {}
        channel = ApprovalChannel(pending, {"create_text": str(self.root)})
        call = Call("call", "create_text", {"name": "a.txt", "text": "private"})
        job = asyncio.create_task(channel(call))
        event = await channel.frames.get()
        self.assertEqual(event["destination"], str(self.root))
        self.assertNotIn("seq", event)
        pending[event["token"]].set_result(True)
        self.assertTrue(await job)
        self.assertFalse(pending)

        async def source():
            await channel(call)
            yield {}

        async with contextlib.aclosing(channel.stream(source())) as stream:
            while (await anext(stream))["event"] != "approval.requested":
                pass
        self.assertFalse(pending)
