"""Offline GitHub draft contract tests; no credentials or HTTP requests."""

import importlib.util
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock

from loopkite_update.release import Release

spec = importlib.util.spec_from_file_location(
    "release_script", Path(__file__).resolve().parents[1] / "scripts" / "release.py"
)
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class PublishTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.tag = "v1.2.3"
        (self.root / "updater-x64.exe").write_bytes(b"fixture")
        (self.root / "LoopKite-v1.2.3-Setup-x64.exe").write_bytes(b"installer")
        with zipfile.ZipFile(self.root / "LoopKite-v1.2.3-Portable-x64.zip", "w") as z:
            z.writestr("LoopKite/version.txt", "1.2.3")
            z.writestr("LoopKite/portable.flag", "portable")
        self.paths = release.assets(self.root, self.tag)
        self.draft = {
            "draft": True,
            "id": 1,
            "assets": [],
            "tag_name": self.tag,
            "body": "版本说明",
        }
        self.calls = []
        self.tamper = None

    def api(self, method, route, *, body=None, file=None):
        self.calls.append((method, route))
        if route == "releases/latest":
            return None
        if route == "releases?per_page=100":
            return []
        if file:
            asset = {
                "state": "uploaded",
                "size": file.stat().st_size,
                "name": file.name,
                "digest": "sha256:" + release.digest(file),
            }
            if self.tamper == file.name:
                asset["digest"] = None
            self.draft["assets"].append(asset)
            return asset
        if method == "PATCH":
            self.assertEqual(len(self.draft["assets"]), 4)
            self.assertEqual(body, {"draft": False, "make_latest": "true"})
            self.draft.update(draft=False, html_url="offline")
        return self.draft

    def test_draft_roundtrip(self):
        release.publish(self.root, self.tag, self.paths, api=self.api)
        data = Release.parse(json.loads((self.root / release.MANIFEST).read_text(encoding="utf-8")))
        self.assertEqual(data.changelog, "版本说明")
        self.assertEqual(data.version, "1.2.3")
        self.assertEqual(self.calls[-1], ("PATCH", "releases/1"))
        self.assertEqual(data.updater.sha256, release.digest(self.paths["updater"]))

    def test_digest_required_even_for_manifest(self):
        for name in ["updater-x64.exe", release.MANIFEST]:
            self.draft["assets"] = []
            self.tamper = name
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                release.publish(self.root, self.tag, self.paths, api=self.api)
            self.assertTrue(self.draft["draft"])
            self.assertNotIn(("PATCH", "releases/1"), self.calls)

    def test_reject_older_live_or_existing_draft(self):
        for responses in [[{"tag_name": "v1.10.0"}], [None, [self.draft]]]:
            api = Mock(side_effect=responses)
            with self.assertRaises(ValueError):
                release.publish(self.root, self.tag, self.paths, api=api)
            self.assertTrue(all(c.args[0] == "GET" for c in api.call_args_list))
        for tag in ["v1.2.3-rc.1", "v1.2", "v01.2.3", "v1.2.3/../test"]:
            with self.assertRaises(ValueError):
                release.version(tag)
