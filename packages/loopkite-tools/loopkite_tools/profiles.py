"""Validated host-owned configuration shared by the CLI and local web console."""

import argparse
import json
from importlib.metadata import entry_points
from pathlib import Path
from tempfile import NamedTemporaryFile

from loopkite_core.mcp import validate_url
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .library import check_paths
from .paths import data_directory


class Server(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    namespace: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,23}$")
    url: str = Field(max_length=2048)
    allow: list[str] = Field(default_factory=list, max_length=128)
    enabled: bool = True
    deferred: bool = False

    @field_validator("url")
    @classmethod
    def validate_endpoint(cls, value):
        return validate_url(value)

    @model_validator(mode="after")
    def check_allowlist(self):
        if len(set(self.allow)) != len(self.allow) or any(not n.strip() for n in self.allow):
            raise ValueError("工具名称重复或为空。")
        return self


class ToolProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    calculate: bool = True
    workers: bool = True
    concurrency: int = Field(default=3, ge=1, le=8)
    root: str = ""
    read: bool = False
    create: bool = False
    rag: bool = False
    documents: list[str] = Field(default_factory=list, max_length=64)
    plugin: str = ""
    disabled: list[str] = Field(default_factory=list, max_length=256)
    servers: list[Server] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def validate_selections(self):
        if (self.read or self.create) and not self.root:
            raise ValueError("请先选择工作目录。")
        for path in [*self.documents, *([self.root] if self.root else [])]:
            if not Path(path).is_absolute() or path.startswith(("\\\\", "//")) or "\x00" in path:
                raise ValueError("请使用本机绝对路径。")
        if len({s.namespace for s in self.servers}) != len(self.servers):
            raise ValueError("MCP 服务名称不能重复。")
        if any(s.enabled and not s.allow for s in self.servers):
            raise ValueError("请为已开启的 MCP 服务选择工具。")
        return self

    @classmethod
    def load(cls, path):
        if not path or not path.exists():
            return cls()
        try:
            return cls.model_validate_json(path.read_bytes())
        except ValueError:
            raise ValueError("工具配置格式无效，请检查配置文件或使用 --no-saved-tools。") from None

    def save(self, path):
        if path is None:
            raise ValueError("specify --tools-config to save without a user profile")
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as f:
            json.dump(self.model_dump(), f, ensure_ascii=False, indent=2)
        Path(f.name).replace(path)


def installed_plugins():
    return sorted({ep.name for ep in entry_points(group="loopkite.plugins")})


def add_arguments(parser):
    try:
        default_path = data_directory() / "tools.json"
    except RuntimeError:  # Environments without a user profile can still run local commands.
        default_path = None
    parser.add_argument("--tools-config", type=Path, default=default_path)
    parser.add_argument("--no-saved-tools", action="store_true", help="ignore saved tool settings")
    parser.add_argument("--calculate", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--workers", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--worker-concurrency", type=int, choices=range(1, 9))
    parser.add_argument("--workspace", type=Path, help="enable text reads in this directory only")
    parser.add_argument("--writable", action="store_true", help="allow approved file creation")
    parser.add_argument("--document", action="append", default=[], type=Path)
    parser.add_argument("--index", type=Path, help="persistent SQLite index for this invocation")
    parser.add_argument("--plugin", help="trusted installed loopkite.plugins entry point")
    parser.add_argument("--mcp-url", help="trusted Streamable HTTP server")
    parser.add_argument("--allow-tool", action="append", default=[])
    parser.add_argument("--defer-tools", action="store_true")


def from_arguments(args):
    """Explicit command-line sources/servers replace saved ones, never silently merge them."""
    data = ToolProfile.load(None if args.no_saved_tools else args.tools_config).model_dump()
    if args.calculate is not None:
        data["calculate"] = args.calculate
    if args.workers is not None:
        data["workers"] = args.workers
    if args.worker_concurrency is not None:
        data["concurrency"] = args.worker_concurrency
    if args.workspace:
        data.update(root=str(args.workspace.resolve()), read=True, create=args.writable)
    elif args.writable:
        raise ValueError("--writable requires --workspace")
    if args.document or args.index or args.plugin:
        data.update(
            documents=[str(p.resolve()) for p in args.document],
            plugin=args.plugin or "",
            rag=not args.plugin,
        )
    if args.mcp_url or args.allow_tool or args.defer_tools:
        if not (args.mcp_url and args.allow_tool):
            raise ValueError("provide both --mcp-url and --allow-tool")
        data["servers"] = [
            {
                "namespace": "remote",
                "url": args.mcp_url,
                "allow": args.allow_tool,
                "deferred": args.defer_tools,
            }
        ]
    try:
        profile = ToolProfile.model_validate(data)
    except ValueError as exc:
        raise ValueError("invalid tool configuration; check paths, MCP URL and allowlist") from exc
    check_paths(
        [Path(p) for p in profile.documents],
        index=args.index,
        config=args.tools_config,
        store=getattr(args, "store", None),
        trace=getattr(args, "trace", None),
    )
    return profile
