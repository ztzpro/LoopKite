"""No credentials, network or actual browser required for startup/configuration regressions."""

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import httpx
from loopkite_ai import ChatModel, DemoModel, Reply
from loopkite_cli.__main__ import parser, serve
from loopkite_web.__main__ import ConsoleServer
from loopkite_web.app import create_app


class ConsoleStartupTest(unittest.IsolatedAsyncioTestCase):
    async def test_interactive_checks_only_when_sending_and_keeps_running(self):
        with tempfile.TemporaryDirectory() as folder:
            trace = Path(folder) / "trace.jsonl"
            args = parser().parse_args(["--workers", "--trace", str(trace)])
            commands = iter(["", "/tools", "/summary", "private draft", "/tools", "/quit"])
            with (
                patch.dict(os.environ, {}, clear=True),
                contextlib.redirect_stderr(io.StringIO()) as err,
                contextlib.redirect_stdout(io.StringIO()) as out,
            ):

                def read(_prompt):
                    text = next(commands)
                    if text == "private draft":
                        self.assertEqual(err.getvalue(), "")
                    return text

                with patch("builtins.input", side_effect=read):
                    await serve(args)
            self.assertEqual(out.getvalue().count("calculate"), 2)
            self.assertEqual(err.getvalue().count("LOOPKITE_MODEL"), 1)
            self.assertNotIn("private draft", err.getvalue())
            self.assertEqual(trace.read_text(), "")

    async def test_single_prompt_and_explicit_model_command(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, "LOOPKITE_BASE_URL"):
                await serve(parser().parse_args(["hello"]))
            with (
                patch("builtins.input", side_effect=["/compact --model", "/quit"]),
                contextlib.redirect_stderr(io.StringIO()) as err,
                contextlib.redirect_stdout(io.StringIO()),
            ):
                await serve(parser().parse_args([]))
            self.assertIn("--demo", err.getvalue())

    async def test_browser_opens_only_after_successful_bind(self):
        server = ConsoleServer(Mock())
        sock = Mock()
        sock.getsockname.return_value = ("127.0.0.1", 12345)
        server.servers = [Mock(sockets=[sock])]
        with (
            patch("uvicorn.Server.startup", new_callable=AsyncMock),
            patch("webbrowser.open") as launch,
        ):
            await server.startup()
            launch.assert_not_called()
            server.started = True
            await server.startup()
            launch.assert_called_once_with("http://127.0.0.1:12345/")


class WebSettingsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.file = Path(self.enterContext(tempfile.TemporaryDirectory())) / "model.json"
        self.enterContext(patch.dict(os.environ, {}, clear=True))

    def client(self, **options):
        app = create_app(settings_path=self.file, **options)
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://localhost",
            headers={"X-LoopKite": "1"},
        )
        self.addAsyncCleanup(client.aclose)
        return client

    async def test_unconfigured_is_not_demo_and_can_configure_without_restart(self):
        c = self.client(worker_count=2)
        self.assertEqual((await c.get("/")).status_code, 200)
        info = (await c.get("/api/info")).json()
        self.assertFalse(info["configured"])
        self.assertFalse(info["demo"])
        self.assertIn("delegate", info["tools"])
        with patch("loopkite_web.app.Agent") as agent:
            response = await c.post("/api/run", json={"text": "hello"})
            self.assertEqual(response.status_code, 409)
            self.assertEqual(response.json(), {"detail": "model_not_configured"})
            agent.assert_not_called()
        result = await c.post("/api/model", json={"demo": True})
        self.assertTrue(result.json()["configured"])
        stale = await c.post(
            "/api/run", json={"text": "hello"}, headers={"X-LoopKite-Revision": info["revision"]}
        )
        self.assertEqual(stale.status_code, 409)
        answer = await c.post("/api/run", json={"text": '/tool delegate {"task":"ok"}'})
        self.assertIn("[offline] ok", answer.text)
        previous = json.loads(answer.text.splitlines()[0][6:])["id"]
        await c.post("/api/model", json={"name": "test", "base_url": "http://localhost/v1"})
        old = await c.post("/api/run", json={"text": "hello", "session": previous})
        self.assertEqual(old.status_code, 404)

    async def test_credentials_never_echo_or_follow_an_endpoint_change(self):
        c = self.client()
        body = {
            "base_url": "https://example.invalid/v1",
            "name": "alpha",
            "api_key": "test-secret",
            "remember": True,
        }
        denied = await c.post("/api/model", json=body, headers={"X-LoopKite": "0"})
        self.assertEqual(denied.status_code, 403)
        bad = await c.post("/api/model", json={**body, "name": []})
        self.assertEqual(bad.status_code, 422)
        saved = await c.post("/api/model", json=body)
        self.assertTrue(saved.json()["has_key"])
        for text in (saved.text, bad.text, (await c.get("/api/info")).text, self.file.read_text()):
            self.assertNotIn("test-secret", text)
        restored = (await self.client().get("/api/info")).json()
        self.assertEqual(restored["name"], "alpha")
        self.assertFalse(restored["configured"])
        other = await c.post(
            "/api/model", json={"base_url": "https://other.invalid/v1", "name": "beta"}
        )
        self.assertFalse(other.json()["has_key"])

    async def test_invalid_settings_and_connection_test_do_not_activate_model(self):
        os.environ["LOOPKITE_MODEL"] = "partial"
        c = self.client()
        invalid = await c.post(
            "/api/model", json={"name": "m", "base_url": "http://external.invalid"}
        )
        self.assertEqual(invalid.status_code, 422)
        params = {"name": "demo-model", "base_url": "http://localhost:8000/v1"}
        with patch.object(ChatModel, "complete", return_value=Reply("OK")) as complete:
            result = await c.post("/api/model/test", json=params)
            self.assertEqual(result.status_code, 200)
            complete.assert_awaited_once()
        self.assertFalse((await c.get("/api/info")).json()["configured"])
        self.assertFalse(self.file.exists())
        os.environ["LOOPKITE_BASE_URL"] = params["base_url"]
        self.assertTrue((await self.client().get("/api/info")).json()["configured"])
        offline = self.client(model=DemoModel(), demo=True)
        self.assertEqual((await offline.post("/api/model/test", json=params)).status_code, 403)
