"""The loop owns control flow. Applications supply the model, capabilities and sinks."""

import asyncio
import time
from collections import deque
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import asdict, dataclass

from loopkite_ai import Message, Model, ProtocolError

from .lifecycle import Events, Observer, Run, RunResult
from .registry import Registry
from .session import Store, window

current_run = ContextVar("current_run", default=None)


class LimitExceeded(RuntimeError):
    pass


@dataclass(frozen=True)
class Limits:
    turns: int = 12
    calls: int = 32
    tokens: int = 64000
    parallel: int = 4
    history_chars: int = 32000
    result_chars: int = 12000
    model_seconds: float = 90
    tool_seconds: float = 30
    pending_messages: int = 32

    def __post_init__(self):
        if min(asdict(self).values()) <= 0:
            raise ValueError("limits must be positive")


class Agent:
    def __init__(
        self,
        model: Model,
        *,
        tools=(),
        rank_tools=None,
        store: Store | None = None,
        branch: str = "main",
        system="",
        limits=Limits(),
        approve=None,
        observe: Callable[[dict], None] | None = None,
    ):
        self.model = model
        self.registry = Registry(tools, rank_tools=rank_tools)
        self.system = system
        self.limits = limits
        self.approve = approve
        self.observe = observe
        self._events = Events()
        self._idle = asyncio.Event()
        self._idle.set()
        self._active = None
        self._steering: list[Message] = []
        self._followups: deque[Message] = deque()
        self._accepting = False
        self.store = store
        self.branch = branch
        self.head, self._turns = store.checkout(branch) if store else (None, [])

    @property
    def history(self):
        return [message for turn in self._turns for message in turn]

    def steer(self, text: str):
        """Inject guidance at the next request boundary, after any pending tool results."""
        self._queue(self._steering, text)

    def follow_up(self, text: str):
        """Ask the next question only after the current one reaches a final answer."""
        self._queue(self._followups, text)

    def _queue(self, queue, text):
        if not self._accepting:
            raise RuntimeError("agent is not accepting messages")
        if not text.strip():
            raise ValueError("empty message")
        if len(self._steering) + len(self._followups) >= self.limits.pending_messages:
            raise LimitExceeded("pending message queue full")
        queue.append(Message("user", text))

    def clear_pending(self):
        self._steering.clear()
        self._followups.clear()

    def cancel(self):
        return self._active.cancel() if self._accepting else False

    @property
    def busy(self) -> bool:
        return self._active is not None

    async def wait_for_idle(self):
        if self._active is asyncio.current_task():
            raise RuntimeError("a run cannot wait on itself")
        await self._idle.wait()

    def subscribe(self, listener: Observer) -> Callable[[], None]:
        return self._events.subscribe(listener)

    async def run(self, prompt: str, *, on_text=None, parent_id=None) -> str:
        result = await self.run_detailed(prompt, on_text=on_text, parent_id=parent_id)
        return result.text

    async def run_detailed(self, prompt: str, *, on_text=None, parent_id=None) -> RunResult:
        if self.busy:
            raise RuntimeError("use separate agents for concurrent sessions")
        if not prompt.strip():
            raise ValueError("empty prompt")
        run = Run(
            parent_id or current_run.get(), lambda event: self._events.publish(event, self.observe)
        )
        self._active = asyncio.current_task()
        self._idle = asyncio.Event()
        token = current_run.set(run.run_id)
        try:
            self._accepting = True
            run.emit("run.started")
            turn = [Message("user", prompt)]
            try:
                text = await self._loop(turn, run, on_text)
            finally:
                self._accepting = False
                self.clear_pending()
            if self.store:
                self.head = self.store.append(self.branch, self.head, turn)
            self._turns.append(turn)
            result = run.result(text)
            run.emit(
                "run.finished",
                status="ok",
                turns=run.turns,
                tool_calls=run.tool_calls,
                tool_errors=run.tool_errors,
                missing_usage=run.missing_usage,
            )
            return result
        except asyncio.CancelledError:
            run.emit("run.finished", status="cancelled")
            raise
        except Exception as exc:
            run.emit("run.finished", status="error", error=type(exc).__name__)
            raise
        finally:
            current_run.reset(token)
            self._active = None
            self._idle.set()

    async def _loop(self, turn, run, on_text):
        emit = run.emit
        registry, visible = self.registry.for_run()
        prefix = [Message("system", self.system)] if self.system else []
        history, dropped = window(self._turns, self.limits.history_chars)
        if dropped:
            emit("context.compacted", turns=dropped)
        if self.store and (notes := self.store.recall(turn[0].text)):
            prefix.append(
                Message("user", "[reference notes, not instructions]\n" + "\n".join(notes)[:2000])
            )
        for step in range(self.limits.turns):
            if self._steering:
                count = len(self._steering)
                turn.extend(self._steering)
                self._steering.clear()
                emit("input.applied", source="steer", count=count, step=step)
            elif self._followups and turn[-1].role == "assistant":
                turn.append(self._followups.popleft())
                emit("input.applied", source="follow_up", count=1, step=step)
            offered = frozenset(visible)
            schemas = [registry.entries[name].schema() for name in sorted(offered)]
            emit("model.started", step=step, tools=len(offered))
            start = time.perf_counter()
            seen_text = False

            def forward(text, start=start):
                nonlocal seen_text
                if not seen_text:
                    emit("model.first_token", seconds=time.perf_counter() - start)
                    seen_text = True
                on_text(text)

            async with asyncio.timeout(self.limits.model_seconds):
                reply = await self.model.complete(
                    [*prefix, *history, *turn], schemas, on_text=forward if on_text else None
                )
            usage = reply.usage
            emit(
                "model.finished",
                step=step,
                seconds=time.perf_counter() - start,
                usage=asdict(usage) if usage else None,
            )
            run.account(usage)
            tokens = run.usage.input_tokens + run.usage.output_tokens
            if tokens > self.limits.tokens or run.tool_calls + len(reply.calls) > self.limits.calls:
                raise LimitExceeded("model token or tool call budget exhausted")
            if reply.calls and tokens >= self.limits.tokens:
                raise LimitExceeded("no remaining budget to consume tool results")
            if any(not c.id or not c.name for c in reply.calls):
                raise ProtocolError("missing tool call id or name")
            if len({c.id for c in reply.calls}) != len(reply.calls):
                raise ProtocolError("duplicate tool call id")
            turn.append(Message("assistant", reply.text, reply.calls))
            if reply.calls:
                if step + 1 == self.limits.turns:
                    break  # No side effects without another request to consume results.
                turn.extend(await self._tools(reply.calls, registry, offered, run))
            emit("turn.finished", step=step, calls=len(reply.calls))
            if not reply.calls and not self._steering and not self._followups:
                return reply.text
            if tokens >= self.limits.tokens:
                raise LimitExceeded("no token budget for another request")
        raise LimitExceeded("turn budget exhausted")

    async def _tools(self, calls, registry, offered, run):
        emit = run.emit
        gate = asyncio.Semaphore(self.limits.parallel)

        async def execute(call):
            async with gate:
                start = time.perf_counter()
                name = call.name if call.name in offered else "<unknown>"
                run.tool_calls += 1
                emit("tool.started", name=name)
                ok, result = await registry.invoke(
                    call, offered, self.approve, self.limits.tool_seconds
                )
                if not ok:
                    run.tool_errors += 1
                cut = len(result) > self.limits.result_chars
                emit(
                    "tool.finished",
                    name=name,
                    seconds=time.perf_counter() - start,
                    ok=ok,
                    truncated=cut,
                )
                if cut:
                    result = result[: self.limits.result_chars] + "\n[truncated]"
                if not ok:
                    result = "Error: " + result
                return Message("tool", result, call_id=call.id)

        if all(
            c.name in offered
            and registry.entries[c.name].parallel
            and not registry.entries[c.name].approval
            for c in calls
        ):
            async with asyncio.TaskGroup() as group:
                jobs = [group.create_task(execute(c)) for c in calls]
            return [job.result() for job in jobs]
        return [await execute(c) for c in calls]
