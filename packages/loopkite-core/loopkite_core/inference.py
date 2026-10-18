"""Retries are limited to the current model request, never the enclosing tool loop."""

import asyncio
import math
from dataclasses import asdict
from time import perf_counter

from loopkite_ai import ModelBusy, ProtocolError


def _validate(reply):
    """Custom providers must satisfy the same invariants as the default HTTP adapter."""
    if not isinstance(reply.text, str) or (not reply.calls and not reply.text.strip()):
        raise ProtocolError("missing final answer")
    if reply.usage is not None:
        counts = (reply.usage.input_tokens, reply.usage.output_tokens, reply.usage.cached_tokens)
        if any(type(n) is not int or n < 0 for n in counts) or counts[2] > counts[0]:
            raise ProtocolError("invalid model usage")
    ids = set()
    for call in reply.calls:
        if not isinstance(call.id, str) or not call.id or call.id in ids:
            raise ProtocolError("missing or duplicate tool call id")
        if not isinstance(call.name, str) or not call.name or not isinstance(call.arguments, dict):
            raise ProtocolError("malformed tool request")
        ids.add(call.id)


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
                await asyncio.sleep(0)
                reply = await model.complete(
                    messages, schemas, on_text=forward if on_text else None
                )
            _validate(reply)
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
