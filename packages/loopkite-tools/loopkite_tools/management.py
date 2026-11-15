"""Build one validated snapshot of host capabilities for either interface."""

import asyncio
import re
from dataclasses import replace
from importlib.metadata import entry_points
from inspect import signature
from pathlib import Path

from loopkite_core import Registry, Tool
from loopkite_core.mcp import connect, open_session, tool_listing
from loopkite_core.plugins import Plugin, compose, installed
from loopkite_core.tasks import workers

from . import arithmetic, workspace
from .library import check_paths, library, tool_ranker
from .profiles import Server, ToolProfile


async def discover_server(server: Server):
    """Read metadata only. Session lifetimes stay inside the task that opened them."""
    results = {}
    async with asyncio.timeout(15), open_session(url=server.url) as session:
        async for item in tool_listing(session):
            name = f"{server.namespace}_{item.name}"
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name) or item.name in results:
                raise ValueError("MCP 工具名无效或重复。")
            if len(results) >= 256:
                raise ValueError("单个服务最多发现 256 个工具。")
            results[item.name] = {
                "name": item.name,
                "description": item.description or item.name,
                "parameters": item.inputSchema,
            }
    return results


def _remote_tool(server, item):
    name = item["name"]

    async def invoke(**kwargs):
        # Reconnect only after local approval. Never execute a tool with a changed contract.
        async with connect(server.namespace, [name], url=server.url) as plugin:
            current = plugin.tools[0]
            if (
                current.parameters != item["parameters"]
                or current.description != item["description"]
            ):
                raise RuntimeError("MCP tool changed; rediscover before calling")
            return await current.execute(**kwargs)

    return Tool(
        f"{server.namespace}_{name}",
        item["description"],
        item["parameters"],
        invoke,
        approval=True,
        deferred=server.deferred,
    )


class ToolManager:
    def __init__(self, profile: ToolProfile, factory, *, plugins=(), index=None):
        self.profile = profile
        self.factory = factory
        self.plugins = list(plugins)
        self.sources = {}
        self.remote = []
        self.failures = []
        self.destinations = {}
        if profile.calculate:
            self.plugins.append(Plugin("basic", (arithmetic(),)))
        if profile.read or profile.create:
            root = Path(profile.root).resolve(strict=True)
            if root == Path(root.anchor):
                raise ValueError("请选择专用工作目录，不能使用磁盘根目录。")
            files = workspace(root, writable=profile.create)
            self.plugins.append(
                replace(
                    files,
                    tools=tuple(t for t in files.tools if profile.read or t.name != "read_text"),
                )
            )
            self.destinations["create_text"] = str(root)
        if profile.rag or profile.plugin:
            paths = [Path(p) for p in profile.documents]
            check_paths(paths, index=index)
            if any(
                not p.is_file() or p.suffix.lower() not in {".md", ".txt", ".pdf"} for p in paths
            ):
                raise ValueError("文档不存在或不支持该格式。请选择 PDF、Markdown 或 TXT 文件。")
            kb = factory(
                path=index, namespace=f"plugin:{profile.plugin}" if profile.plugin else "general"
            )
            if profile.plugin:
                # A documents-only extension can use its own corpus alongside generic RAG.
                entries = list(entry_points(group="loopkite.plugins", name=profile.plugin))
                if len(entries) != 1:
                    raise LookupError("expected exactly one installed domain plugin")
                factory_params = signature(entries[0].load()).parameters
                if index is not None or "knowledge" in factory_params:
                    self.plugins.append(installed(profile.plugin, documents=paths, knowledge=kb))
                else:
                    self.plugins.append(installed(profile.plugin, documents=paths))
                    if profile.rag:
                        kb.ingest(paths)
            else:
                kb.ingest(paths)
            if profile.rag:
                if not kb.sources and not index:
                    raise ValueError("开启文档检索前请添加至少一份文档。")
                self.plugins.append(library(kb))
            self.sources = kb.sources

    async def load_servers(self, *, tolerate_failure=False):
        async def fetch(server):
            try:
                listing = await discover_server(server)
                tools = tuple(_remote_tool(server, listing[name]) for name in server.allow)
                Registry(tools)
                return Plugin(server.namespace, tools)
            except Exception as exc:
                if not tolerate_failure:
                    raise ValueError(
                        f"MCP 服务 {server.namespace} 不可用或工具已变化，请重新发现。"
                    ) from exc
                self.failures.append(server.namespace)
                return None

        self.failures.clear()
        servers = [s for s in self.profile.servers if s.enabled]
        plugins = await asyncio.gather(*(fetch(server) for server in servers))
        self.remote = [p for p in plugins if p]
        for server, plugin in zip(servers, plugins):
            if plugin:
                self.destinations.update({t.name: server.url for t in plugin.tools})

    def bind(self, model, context):
        """Filter before delegation too. Rebind worker closures when the current model changes."""
        disabled = set(self.profile.disabled)
        opts = compose(self.plugins)
        tools = [t for t in opts["tools"] if t.name not in disabled]
        if self.profile.workers:
            pool = workers(
                model,
                tools=[t for t in tools if t.delegable and not t.approval],
                instructions=opts["system"],
                context=context,
                concurrency=self.profile.concurrency,
            )
            tools.extend(t for t in pool.tools if t.name not in disabled)
        for plugin in self.remote:
            tools.extend(plugin.tools)
        registry = Registry(tools)
        available, _ = registry.for_run()
        self.catalog = [
            dict(t.schema(), approval=t.approval, deferred=t.deferred)
            for t in available.entries.values()
        ]
        opts["tools"] = tools
        if any(t.deferred for t in tools):
            opts["rank_tools"] = tool_ranker(self.factory(), tools)
        return opts
