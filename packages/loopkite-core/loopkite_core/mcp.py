"""MCP v1 transport. Configure servers in trusted host code, not in model arguments."""

import asyncio
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from .plugins import Plugin
from .registry import Tool


def _handler(session, name):
    async def invoke(**kwargs):
        result = await session.call_tool(name, arguments=kwargs)
        if result.isError:
            raise RuntimeError("remote tool failed")
        if result.structuredContent is not None:
            return result.structuredContent
        return "\n".join(p.text for p in result.content if p.type == "text")

    return invoke


async def tool_listing(session):
    """Enumerate metadata only. Listing is not permission to execute a tool."""
    cursor = None
    cursors = set()
    while True:
        page = await session.list_tools(cursor=cursor)
        for item in page.tools:
            yield item
        cursor = page.nextCursor
        if not cursor:
            return
        if cursor in cursors:
            raise RuntimeError("MCP server repeated a pagination cursor")
        cursors.add(cursor)


async def discover(session, namespace, allow, *, deferred=True, approval=True):
    if isinstance(allow, str):
        raise TypeError("expected a collection of allowed names")
    missing = set(allow)
    if not missing:
        raise ValueError("an explicit tool allowlist is required")
    tools = []
    async for item in tool_listing(session):
        if item.name in missing:
            missing.remove(item.name)
            tools.append(
                Tool(
                    f"{namespace}_{item.name}",
                    item.description or item.name,
                    item.inputSchema,
                    _handler(session, item.name),
                    deferred=deferred,
                    approval=approval,
                )
            )
        if not missing:
            break
    if missing:
        raise LookupError(f"unavailable MCP tools: {sorted(missing)}")
    return Plugin(namespace, tuple(tools))


def validate_url(url):
    target = urlsplit(url)
    local = target.hostname in {"127.0.0.1", "localhost", "::1"}
    if (
        not target.hostname
        or target.port == 0
        or target.username is not None
        or target.fragment
        or target.query
        or any(c.isspace() or c == "\\" for c in url)
        or not (target.scheme == "https" or (local and target.scheme == "http"))
    ):
        raise ValueError("expected a credential-free HTTPS or loopback MCP URL")
    return url


@asynccontextmanager
async def open_session(*, command=None, url=None):
    if bool(command) == bool(url) or isinstance(command, str):
        raise ValueError("provide either a server URL or a command argument list")
    if url:
        validate_url(url)
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.client.streamable_http import streamable_http_client

    transport = (
        streamable_http_client(url)
        if url
        else stdio_client(StdioServerParameters(command=command[0], args=list(command[1:])))
    )
    async with transport as streams, ClientSession(*streams[:2]) as session:
        async with asyncio.timeout(30):
            await session.initialize()
        yield session


@asynccontextmanager
async def connect(namespace, allow, *, command=None, url=None, deferred=True, approval=True):
    """Keep the context open for the duration of every run using its tools."""
    if isinstance(allow, str) or not allow:
        raise ValueError("an explicit tool allowlist is required")
    allow = tuple(allow)
    if not allow or any(not isinstance(item, str) or not item.strip() for item in allow):
        raise ValueError("an explicit tool allowlist is required")
    async with open_session(command=command, url=url) as session:
        async with asyncio.timeout(30):
            plugin = await discover(session, namespace, allow, deferred=deferred, approval=approval)
        yield plugin
