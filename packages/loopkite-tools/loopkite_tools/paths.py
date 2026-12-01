"""Keep application data separate from replaceable program files."""

import sys
from pathlib import Path


def app_directory() -> Path | None:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return None


def data_directory() -> Path:
    root = app_directory()
    if root and (root / "portable.flag").is_file():
        return root / "Data"
    return Path.home() / ".loopkite"
