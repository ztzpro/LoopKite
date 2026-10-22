"""Scoped parallel research and non-overlapping periodic jobs."""

import asyncio
from contextlib import asynccontextmanager

from .agent import Agent, Limits
from .plugins import Plugin
from .registry import Tool, fields


def workers(
    model,
    *,
    tools=(),
    instructions="",
    context=None,
    concurrency=3,
    observe=None,
    limits=None,
):
    """One delegation level. Child tools are explicit; storage and approvals never inherit."""
    if concurrency < 1:
        raise ValueError("concurrency must be positive")
    tools = tuple(tools)
    if any(t.approval or t.name == "delegate" for t in tools):
        raise ValueError("children must not delegate or request privileged capabilities")
    limits = limits or Limits(turns=5, calls=8, tokens=16000)
    gate = asyncio.Semaphore(concurrency)

    async def delegate(task):
        async with gate:
            child = Agent(
                model,
                tools=tools,
                system=instructions,
                limits=limits,
                observe=observe,
                context=context,
            )
            return await child.run(task)

    return Plugin(
        "workers",
        (
            Tool(
                "delegate",
                "Assign one independent read-only subtask.",
                fields(task="string"),
                delegate,
                parallel=True,
            ),
        ),
    )


@asynccontextmanager
async def schedule(job, *, delay=0.0, interval=None):
    """Host-only in-process timer. Exiting the context cancels unfinished work."""
    if delay < 0 or (interval is not None and interval <= 0):
        raise ValueError("invalid timing")

    async def run():
        await asyncio.sleep(delay)
        while True:
            result = await job()
            if interval is None:
                return result
            await asyncio.sleep(interval)

    handle = asyncio.create_task(run())
    try:
        yield handle
    finally:
        if not handle.done():
            handle.cancel()
        await asyncio.gather(handle, return_exceptions=True)
        if not handle.cancelled():
            handle.result()
