import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import httpx
from loopkite_update import UpdateError, Updates, handoff, report_ready
from loopkite_update.release import LATEST, Release, filenames, get_updater, latest, version_numbers
from loopkite_web.app import create_app


def sample(version="1.10.0"):
    return {
        "protocol": 1,
        "version": version,
        "tag": "v" + version,
        "changelog": "Offline fixture",
        **{
            k: {"filename": v, "size": 3, "sha256": hashlib.sha256(b"abc").hexdigest()}
            for k, v in filenames(version).items()
        },
    }


class UpdateTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.service = Updates("1.9.0", self.root, self.root)
        self.release = Release.parse(sample())

    async def test_stable_release_validation(self):
        self.assertGreater(version_numbers("1.10.0"), version_numbers("1.9.9"))
        for v in ["1.10.0-beta", "v1.1.1", "0.01.1", "1.2.3/evil", "1.2.65536"]:
            with self.assertRaises(UpdateError):
                version_numbers(v)
        for key, value in [("sha256", ""), ("filename", "../bad.exe"), ("size", 0), ("size", True)]:
            data = sample()
            data["updater"][key] = value
            with self.assertRaises(UpdateError):
                Release.parse(data)
        for value in [{"tag": "v0.9.0"}, {"protocol": 2}, {"portable": None}]:
            with self.assertRaises(UpdateError):
                Release.parse({**sample(), **value})

    async def test_pinned_urls_and_hash_mismatch(self):
        requests = []

        def respond(req):
            requests.append(str(req.url))
            if str(req.url) == LATEST:
                return httpx.Response(
                    302, headers={"Location": "https://release-assets.githubusercontent.com/ok"}
                )
            if req.url.path == "/ok":
                return httpx.Response(200, json=sample())
            return httpx.Response(200, content=b"abc")

        transport = httpx.MockTransport(respond)
        release = await latest(transport=transport)
        self.assertEqual(await get_updater(release, transport=transport), b"abc")
        self.assertTrue(requests[-1].endswith("/releases/download/v1.10.0/updater-x64.exe"))
        self.assertNotIn("api.github.com", str(requests))
        for response in [
            httpx.Response(200, content=b"bad"),
            httpx.Response(200, content=b"abcd"),
            httpx.Response(302, headers={"Location": "https://example.invalid/file"}),
            httpx.Response(404),
        ]:
            with self.assertRaises(UpdateError):
                await get_updater(
                    release, transport=httpx.MockTransport(lambda req, res=response: res)
                )

    async def test_cache_failure_and_changed_manifest(self):
        with patch("loopkite_update.latest", return_value=self.release) as fetch:
            await self.service.startup()
            self.assertTrue(self.service.available)
            other = Updates("1.9.0", self.root, self.root)
            await other.startup()
            fetch.assert_awaited_once()
        with patch("loopkite_update.latest", side_effect=UpdateError("offline")):
            with self.assertRaises(UpdateError):
                await other.check()
            self.assertEqual(other.release, self.release)
        with (
            patch("loopkite_update.latest", return_value=Release.parse(sample("1.10.1"))),
            patch("loopkite_update.prepare") as prep,
        ):
            with self.assertRaises(UpdateError):
                await other.install("1.10.0")
            prep.assert_not_called()
        self.assertFalse(other.busy)
        other.set_auto(False)
        with patch("loopkite_update.latest") as fetch:
            await Updates("1.9.0", self.root, self.root).startup()
            fetch.assert_not_called()

    async def test_web_never_accepts_an_executable_or_url(self):
        app = create_app(demo=True, updates=self.service, check_on_start=False)
        app.state.stop_for_update = Mock()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
        ) as c:
            self.assertEqual((await c.post("/api/update/check")).status_code, 403)
            c.headers["X-LoopKite"] = "1"
            with patch("loopkite_update.latest", return_value=self.release):
                self.assertTrue((await c.post("/api/update/check")).json()["available"])
            data = {"version": "1.10.0"}
            self.assertEqual((await c.post("/api/update/install", json=data)).status_code, 409)
            c.headers["X-LoopKite-Revision"] = (await c.get("/api/info")).json()["revision"]
            self.assertEqual(
                (
                    await c.post(
                        "/api/update/install", json={**data, "url": "https://example.invalid"}
                    )
                ).status_code,
                422,
            )
            self.assertEqual(
                (await c.post("/api/update/install", json={"version": "1.0.0"})).status_code, 409
            )
            with (
                patch("loopkite_update.latest", return_value=self.release),
                patch("loopkite_update.prepare", side_effect=UpdateError("refused")),
            ):
                self.assertEqual((await c.post("/api/update/install", json=data)).status_code, 202)
                await app.state.update_task
            app.state.stop_for_update.assert_not_called()
            self.assertEqual((await c.get("/api/update")).json()["error"], "refused")

    async def test_busy_and_authorized_handoff(self):
        self.service.release = self.release
        with (
            patch("loopkite_update.latest", return_value=self.release),
            patch("loopkite_update.prepare", new_callable=AsyncMock) as prepare,
        ):
            self.service.phase = "checking"
            with self.assertRaises(UpdateError):
                await self.service.install(self.release.version)
            self.service.phase = "idle"
            await self.service.install(self.release.version, port=8765)
            prepare.assert_awaited_once()
            self.assertEqual(prepare.await_args.kwargs["port"], 8765)
            self.assertEqual(self.service.phase, "restarting")

    def test_ready_and_cleanup_only_for_confirmed_install(self):
        name = ".loopkite-update-" + "a" * 32
        work = self.root / name
        work.mkdir()
        (work / "in-use").touch()
        with patch.dict(
            os.environ, {"LOOPKITE_UPDATE_READY": name, "LOOPKITE_UPDATE_VERSION": "1.10.0"}
        ):
            report_ready(self.root, "1.10.0")
        self.assertTrue((work / "ready").exists())
        handoff.clean_successful(self.root)
        self.assertTrue(work.exists())
        (work / "success").touch()
        handoff.clean_successful(self.root)
        self.assertFalse(work.exists())

    @unittest.skipUnless(sys.platform == "win32", "Windows runtime lease")
    def test_block_other_instance(self):
        marker = self.root / "runtime.lock"
        marker.write_text("LoopKite")
        with patch.object(handoff, "_LEASE", None):
            try:
                handoff.hold_runtime(self.root)
                with marker.open("rb"), self.assertRaises(UpdateError):
                    handoff._exclusive(self.root)
                handoff._exclusive(self.root)
            finally:
                handoff._LEASE.close()
