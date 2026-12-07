"""Stable release protocol. No API credentials or model/tool integration."""

import asyncio
import hashlib
import json
import re
from dataclasses import asdict, dataclass

import httpx

REPOSITORY = "ztzpro/LoopKite"
RELEASES = f"https://github.com/{REPOSITORY}/releases"
LATEST = f"{RELEASES}/latest/download/release-manifest.json"
HOSTS = {"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}


class UpdateError(Exception):
    """Messages here are safe to display to the operator."""


def version_numbers(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2}", value
    ):
        raise UpdateError("仅支持正式版 X.Y.Z。")
    parts = tuple(map(int, value.split(".")))
    if max(parts) > 65535:
        raise UpdateError("版本号超出范围。")
    return parts


def filenames(version):
    version_numbers(version)
    return {
        "updater": "updater-x64.exe",
        "portable": f"LoopKite-v{version}-Portable-x64.zip",
        "installer": f"LoopKite-v{version}-Setup-x64.exe",
    }


@dataclass(frozen=True)
class Asset:
    filename: str
    size: int
    sha256: str


@dataclass(frozen=True)
class Release:
    version: str
    tag: str
    changelog: str
    updater: Asset
    portable: Asset
    installer: Asset
    protocol: int = 1

    def to_dict(self):
        return asdict(self)

    @classmethod
    def parse(cls, data):
        if (
            not isinstance(data, dict)
            or type(data.get("protocol")) is not int
            or data["protocol"] != 1
        ):
            raise UpdateError("更新协议不受支持。")
        v = data.get("version")
        names = filenames(v)
        notes = data.get("changelog", "")
        if data.get("tag") != f"v{v}" or not isinstance(notes, str) or len(notes) > 16000:
            raise UpdateError("版本清单格式不正确。")
        assets = {}
        for kind, name in names.items():
            item = data.get(kind)
            limit = 16 if kind == "updater" else 256
            if (
                not isinstance(item, dict)
                or item.get("filename") != name
                or type(item.get("size")) is not int
                or not 0 < item["size"] <= limit * 1024 * 1024
                or not isinstance(item.get("sha256"), str)
                or not re.fullmatch("[0-9a-f]{64}", item["sha256"])
            ):
                raise UpdateError(f"{kind} 文件名、大小或 SHA-256 无效。")
            assets[kind] = Asset(name, item["size"], item["sha256"])
        return cls(v, data["tag"], notes, **assets)


async def fetch(url, limit, *, transport=None):
    try:
        async with (
            asyncio.timeout(60),
            httpx.AsyncClient(
                transport=transport, timeout=15, follow_redirects=False, trust_env=False
            ) as client,
        ):
            for _ in range(5):
                target = httpx.URL(url)
                if (
                    target.scheme != "https"
                    or target.host not in HOSTS
                    or target.port not in (None, 443)
                    or target.userinfo
                ):
                    raise UpdateError("拒绝非 GitHub 下载地址。")
                async with client.stream(
                    "GET",
                    target,
                    headers={"Accept-Encoding": "identity", "Cache-Control": "no-cache"},
                ) as response:
                    if response.is_redirect and "location" in response.headers:
                        url = target.join(response.headers["location"])
                        continue
                    if response.status_code != 200:
                        raise UpdateError(f"GitHub 附件不可用（HTTP {response.status_code}）。")
                    result = bytearray()
                    async for chunk in response.aiter_bytes(65536):
                        if len(result) + len(chunk) > limit:
                            raise UpdateError("下载内容超过大小上限。")
                        result.extend(chunk)
                    return bytes(result)
    except (httpx.HTTPError, httpx.InvalidURL, TimeoutError) as exc:
        raise UpdateError("无法连接 GitHub，请稍后重试。") from exc
    raise UpdateError("重定向次数过多。")


async def latest(*, transport=None):
    raw = await fetch(LATEST, 128 * 1024, transport=transport)
    try:
        return Release.parse(json.loads(raw))
    except (ValueError, RecursionError) as exc:
        raise UpdateError("无法解析版本清单。") from exc


async def get_updater(release, *, transport=None):
    asset = release.updater
    url = f"{RELEASES}/download/{release.tag}/{asset.filename}"
    raw = await fetch(url, asset.size, transport=transport)
    if len(raw) != asset.size or hashlib.sha256(raw).hexdigest() != asset.sha256:
        raise UpdateError("更新器大小或 SHA-256 不匹配，已停止。")
    return raw
