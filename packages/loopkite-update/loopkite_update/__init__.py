"""Host-owned stable update service. A cached manifest is never authority to execute code."""

import asyncio
import json
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

from .handoff import clean_successful, hold_runtime, prepare, report_ready
from .release import Release, UpdateError, latest, version_numbers

__all__ = ["UpdateError", "Updates", "hold_runtime", "report_ready"]


def _load(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as f:
        json.dump(data, f, ensure_ascii=False)
    Path(f.name).replace(path)


class Updates:
    def __init__(self, current, data, root=None):
        self.current = current
        self.root = root
        self.settings = data / "update.json"
        self.cache = data / "last-release.json"
        self.auto = _load(self.settings).get("auto", True) is True
        self.phase = "idle"
        self.error = ""
        self.percent = 0
        self.release = None
        self.checked = 0
        try:
            saved = _load(self.cache)
            self.release = Release.parse(saved["release"])
            self.checked = int(saved["checked"])
            if not 0 <= self.checked <= time.time():
                self.checked = 0
        except (KeyError, TypeError, ValueError, UpdateError, OverflowError):
            pass

    @property
    def busy(self):
        return self.phase in {"checking", "downloading", "restarting"}

    @property
    def available(self):
        return self.release is not None and version_numbers(self.release.version) > version_numbers(
            self.current
        )

    def status(self):
        return {
            "current": self.current,
            "latest": self.release.version if self.release else None,
            "changelog": self.release.changelog if self.release else "",
            "checked": self.checked,
            "available": self.available,
            "auto": self.auto,
            "can_install": self.root is not None,
            "phase": self.phase,
            "error": self.error,
            "percent": self.percent,
        }

    def set_auto(self, value):
        _write(self.settings, {"auto": value})
        self.auto = value

    async def startup(self):
        if not self.root:
            return
        await asyncio.to_thread(clean_successful, self.root)
        if self.auto and not 0 <= time.time() - self.checked < 6 * 3600 and not self.busy:
            try:
                await self.check()
            except UpdateError:
                pass

    async def check(self):
        if self.busy:
            raise UpdateError("更新操作正在进行中。")
        self.phase = "checking"
        self.error = ""
        try:
            self.release = await latest()
            self.checked = int(time.time())
            try:
                _write(self.cache, {"checked": self.checked, "release": self.release.to_dict()})
            except OSError:
                pass
        except UpdateError as exc:
            self.error = str(exc)
            raise
        finally:
            self.phase = "idle"
        return self.status()

    async def install(self, expected, *, port=0, demo=False, progress=None):
        if self.busy or not self.root or not self.available or self.release.version != expected:
            raise UpdateError("当前无法安装，请重新检查版本。")
        self.phase = "downloading"
        self.error = ""
        self.percent = 0
        try:
            if await latest() != self.release:
                raise UpdateError("发布信息已变化，请重新检查并确认。")

            def record(percent):
                self.percent = percent
                if progress:
                    progress(percent)

            await prepare(self.root, self.release, port=port, demo=demo, progress=record)
            self.phase = "restarting"
        except (UpdateError, OSError, ValueError) as exc:
            self.phase = "idle"
            self.error = (
                str(exc)
                if isinstance(exc, UpdateError)
                else "无法准备更新，请检查目录写权限和磁盘空间。"
            )
            raise UpdateError(self.error) from exc
