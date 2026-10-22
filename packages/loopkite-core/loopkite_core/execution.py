"""Dispatch adjacent independent reads concurrently without crossing a side effect."""

import asyncio
from time import perf_counter

from loopkite_ai import Message


def _batches(calls, registry, offered):
    reads = []
    for index, call in enumerate(calls):
        tool = registry.entries.get(call.name) if call.name in offered else None
        if tool and tool.parallel and not tool.approval:
            reads.append((index, call))
            continue
        if reads:
            yield reads
            reads = []
        yield [(index, call)]
    if reads:
        yield reads


async def execute_tools(calls, registry, offered, run, limits, approve, before_tool, pages):
    gate = asyncio.Semaphore(limits.parallel)

    async def execute(index, call):
        async with gate:
            # Use orchestration indices, not model-controlled identifiers, in telemetry.
            tags = {
                "step": run.turns - 1,
                "index": index,
                "name": call.name if call.name in offered else "<unknown>",
            }
            run.tool_calls += 1
            start = perf_counter()
            run.emit("tool.started", **tags)
            status = "error"
            cut = False
            paged = False
            try:
                outcome = await registry.dispatch(
                    call, offered, approve, limits.tool_seconds, before_tool=before_tool
                )
                status = outcome.status
                text = outcome.text
                cut = len(text) > limits.result_chars
                if cut:
                    preview = pages.save(text) if pages and outcome.ok else None
                    paged = preview is not None
                    text = preview if paged else text[: limits.result_chars] + "\n[truncated]"
                if not outcome.ok:
                    text = "Error: " + text
                return Message("tool", text, call_id=call.id)
            except asyncio.CancelledError:
                status = "cancelled"
                raise
            finally:
                if status != "ok":
                    run.tool_errors += 1
                run.emit(
                    "tool.finished",
                    **tags,
                    status=status,
                    ok=status == "ok",
                    seconds=perf_counter() - start,
                    truncated=cut,
                    paged=paged,
                )

    results = []
    for batch in _batches(calls, registry, offered):
        if len(batch) == 1 or limits.parallel == 1:
            for index, call in batch:
                results.append(await execute(index, call))
        else:
            async with asyncio.TaskGroup() as group:
                jobs = [group.create_task(execute(index, call)) for index, call in batch]
            results.extend(job.result() for job in jobs)
    return results
