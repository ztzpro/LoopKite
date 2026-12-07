"""Coordinate a verified on-demand native updater with a frozen host process."""

import asyncio
import ctypes
import os
import re
import shutil
import subprocess
from uuid import uuid4

from .release import UpdateError, get_updater

_LEASE = None


def hold_runtime(root):
    global _LEASE
    if root is not None and _LEASE is None:
        _LEASE = (root / "runtime.lock").open("rb")


def _exclusive(root):
    """Preflight before authorizing exit. Native helper rechecks after this PID exits."""
    global _LEASE
    from ctypes import wintypes as w

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_file = kernel.CreateFileW
    open_file.restype = w.HANDLE
    open_file.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
    if _LEASE:
        _LEASE.close()
        _LEASE = None
    try:
        h = open_file(str(root / "runtime.lock"), 0x80000000, 0, None, 3, 0x80, None)
        if h == w.HANDLE(-1).value:
            raise UpdateError("请先关闭此目录下的其他 LoopKite 实例，再重试。")
        kernel.CloseHandle(w.HANDLE(h))
    finally:
        hold_runtime(root)


def clean_successful(root):
    # Never discard failed or unacknowledged transactions or their only copy of a backup.
    if not root:
        return
    for work in root.glob(".loopkite-update-*"):
        if (
            re.fullmatch(r"\.loopkite-update-[0-9a-f]{32}", work.name)
            and work.is_dir()
            and not work.is_symlink()
            and not getattr(work, "is_junction", lambda: False)()
            and (work / "success").is_file()
            and (work / "ready").is_file()
            and not (work / "failure.log").exists()
        ):
            try:
                if (work / "updater-x64.exe").exists():
                    (work / "updater-x64.exe").unlink()  # fails while still mapped by Windows
                shutil.rmtree(work)
            except OSError:
                pass


def report_ready(root, version):
    token = os.environ.pop("LOOPKITE_UPDATE_READY", "")
    expected = os.environ.pop("LOOPKITE_UPDATE_VERSION", "")
    if not root or not token:
        return
    if not re.fullmatch(r"\.loopkite-update-[0-9a-f]{32}", token) or expected != version:
        raise UpdateError("启动版本与更新请求不符。")
    work = root / token
    if work.resolve() != work or not (work / "in-use").is_file():
        raise UpdateError("更新交接目录无效。")
    (work / "ready").touch(exist_ok=False)


def _transfer(exe, release, port, demo, progress):
    asset = release.portable
    args = [
        exe,
        str(os.getpid()),
        release.version,
        str(asset.size),
        asset.sha256,
        str(port),
        str(int(demo)),
    ]
    env = {
        key: os.environ[key]
        for key in (
            "SystemRoot",
            "TEMP",
            "TMP",
            "USERPROFILE",
            "LOCALAPPDATA",
            "APPDATA",
            "PATH",
            "HOMEDRIVE",
            "HOMEPATH",
            "LANG",
            "LOOPKITE_MODEL",
            "LOOPKITE_BASE_URL",
            "LOOPKITE_API_KEY",
        )
        if key in os.environ
    }
    # A clean PyInstaller launch must not reuse the old extraction directory.
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    process = subprocess.Popen(
        args,
        cwd=exe.parent,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        for line in process.stdout:
            if line.startswith(b"PROGRESS "):
                progress(int(line.split()[1]))
            elif line.strip() == b"PREPARED":
                _exclusive(exe.parent.parent)
                process.stdin.write(b"Y")
                process.stdin.flush()
                return
        raise UpdateError("更新包下载或校验失败，当前版本未修改。")
    finally:
        process.stdin.close()
        process.stdout.close()


async def prepare(root, release, *, port=0, demo=False, progress):
    if os.name != "nt" or root is None:
        raise UpdateError("源码模式请通过源码更新。")
    _exclusive(root)
    raw = await get_updater(release)
    work = root / (".loopkite-update-" + uuid4().hex)
    work.mkdir()
    exe = work / "updater-x64.exe"
    with exe.open("xb") as f:
        f.write(raw)
    await asyncio.to_thread(_transfer, exe, release, port, demo, progress)
