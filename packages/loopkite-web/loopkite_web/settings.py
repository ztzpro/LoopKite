"""Web-only model settings. Never serialize credentials or forward them to a new endpoint."""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from loopkite_ai import ChatModel, DemoModel
from pydantic import BaseModel, Field, SecretStr


class ModelSettings(BaseModel):
    demo: bool = False
    name: str = Field(default="", max_length=256)
    base_url: str = Field(default="", max_length=2048)
    api_key: SecretStr | None = Field(default=None, exclude=True)
    remember: bool = False

    @property
    def key(self):
        return self.api_key.get_secret_value() if self.api_key else ""

    def resolve(self, previous=None):
        if self.demo:
            return DemoModel()
        self.name = self.name.strip()
        self.base_url = self.base_url.strip().rstrip("/")
        url = urlsplit(self.base_url)
        if not self.name or url.port == 0 or any(c.isspace() or c == "\\" for c in self.base_url):
            raise ValueError("invalid model or endpoint")
        if self.api_key is None and previous and previous.base_url == self.base_url:
            self.api_key = previous.api_key
        if any(not 33 <= ord(c) <= 126 for c in self.key):
            raise ValueError("invalid key")
        return ChatModel(self.name, self.base_url, self.key)

    def save(self, path: Path):
        # Persist only explicitly selected, non-secret values, never the request body.
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {"name": self.name, "base_url": self.base_url, "requires_key": bool(self.key)}
        with NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as f:
            json.dump(data, f)
        Path(f.name).replace(path)


def initial_model(path: Path | None):
    """An absent, partial or invalid configuration must not prevent the console from opening."""
    try:
        if os.getenv("LOOPKITE_MODEL") or os.getenv("LOOPKITE_BASE_URL"):
            settings = ModelSettings(
                name=os.getenv("LOOPKITE_MODEL", ""),
                base_url=os.getenv("LOOPKITE_BASE_URL", ""),
                api_key=os.getenv("LOOPKITE_API_KEY", ""),
            )
        elif path and path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            settings = ModelSettings(name=data["name"], base_url=data["base_url"], remember=True)
            model = settings.resolve()
            return settings, None if data.get("requires_key") else model
        else:
            return ModelSettings(), None
        return settings, settings.resolve()
    except (KeyError, TypeError, ValueError, OSError):
        return ModelSettings(), None
