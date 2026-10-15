"""Retries are limited to the current model request, never the enclosing tool loop."""

import asyncio
import math
from dataclasses import asdict
from time import perf_counter

from loopkite_ai import ModelBusy


async def request(model, messages, schemas, limits, run, on_text):
    step = run.turns
    attempt = 0
    started = perf_counter()
    streamed = False

    def forward(text):
        nonlocal streamed
        if not streamed:
            streamed = True
            run.emit("model.first_token", step=step, seconds=perf_counter() - started)
        on_text(text)

    while True:
        tags = {"step": step, "attempt": attempt}
        run.emit("model.started", tools=len(schemas), **tags)
        start = perf_counter()
        status, usage = "error", None
        try:
            async with asyncio.timeout(limits.model_seconds):
                reply = await model.complete(
                    messages, schemas, on_text=forward if on_text else None
                )
            run.account(reply.usage)
            usage = asdict(reply.usage) if reply.usage else None
            status = "ok"
            return reply
        except ModelBusy as exc:
            delay = exc.retry_after
            if delay is None:
                delay = 0.5 * 2 ** min(attempt, 4)
            if (
                streamed
                or run.retries >= limits.retries
                or not math.isfinite(delay)
                or not 0 <= delay <= 30
            ):
                raise
            status = "retry"
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        except TimeoutError:
            status = "timeout"
            raise
        finally:
            run.emit(
                "model.finished", status=status, seconds=perf_counter() - start, usage=usage, **tags
            )
        run.emit("model.retrying", delay=delay, **tags)
        await asyncio.sleep(delay)
        run.retries += 1
        attempt += 1
