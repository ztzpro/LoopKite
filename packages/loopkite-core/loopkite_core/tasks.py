"""Scoped parallel research and non-overlapping periodic jobs."""

import asyncio
from contextlib import asynccontextmanager

from .agent import active_parent
from .context import LimitExceeded
from .plugins import Plugin
from .registry import Tool, fields
from .team import Team


def workers(
    model,
    *,
    tools=(),
    instructions="",
    context=None,
    concurrency=3,
    observe=None,
    limits=None,
    max_jobs=8,
    timeout=25,
):
    """Explicit one-level delegation. Every batch belongs to one active parent run."""
    tools = tuple(tools)
    if type(concurrency) is not int or concurrency < 1:
        raise ValueError("expected positive worker concurrency")
    gate = asyncio.Semaphore(concurrency)
    if type(max_jobs) is not int or not 1 <= max_jobs <= 64:
        raise ValueError("expected 1 to 64 jobs per parent")
    if any(t.approval or t.name in {"delegate", "delegate_many"} for t in tools):
        raise ValueError("invalid worker concurrency or child tools")

    async def batch(prompts):
        parent = active_parent.get()
        if parent is None:
            raise RuntimeError("worker tools require an active parent")
        run, policy = parent
        if any(not p.strip() for p in prompts):
            raise ValueError("blank assignment")
        if run.delegated + len(prompts) > max_jobs:
            raise LimitExceeded("delegation budget exhausted")
        run.delegated += len(prompts)
        run.emit("workers.submitted", count=len(prompts), remaining=max_jobs - run.delegated)
        async with Team(
            model,
            tools=tools,
            instructions=instructions,
            context=context,
            observe=observe or run.publish,
            limits=limits,
            max_jobs=max_jobs,
            timeout=timeout,
            before_tool=policy,
            concurrency=concurrency,
            _gate=gate,
        ) as team:
            results = await team.gather(prompts)
        run.emit(
            "workers.finished", count=len(results), completed=sum(r.status == "ok" for r in results)
        )
        return results

    async def delegate(task):
        [outcome] = await batch([task])
        if outcome.status == "timeout":
            raise TimeoutError("child deadline")
        if not outcome.result:
            raise RuntimeError("child failed")
        return outcome.result.text

    async def delegate_many(tasks):
        return [outcome.payload() for outcome in await batch(tasks)]

    schema = fields(tasks="array")
    schema["properties"]["tasks"].update(
        items={"type": "string", "minLength": 1, "maxLength": 8000}, minItems=1, maxItems=max_jobs
    )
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
            Tool(
                "delegate_many",
                "Run independent tasks concurrently. Check each status before using the corresponding text.",
                schema,
                delegate_many,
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
