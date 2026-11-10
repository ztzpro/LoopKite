"""The loop owns control flow. Applications supply the model, capabilities and sinks."""

import asyncio
import math
from collections import deque
from collections.abc import AsyncGenerator, Callable
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from typing import Literal

from loopkite_ai import Message, Model, ProtocolError

from .compaction import Exchange, Summarizer, Summary, excerpts
from .context import ContextOverflow, ContextPolicy, LimitExceeded
from .execution import execute_tools
from .inference import request
from .lifecycle import Events, Observer, Run, RunResult
from .memory import RankNotes, Recall
from .registry import Registry
from .results import ResultPages
from .session import Store
from .summarize import summarize_model

current_run = ContextVar("current_run", default=None)
active_parent = ContextVar("active_parent", default=None)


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
    retries: int = 0
    run_seconds: float | None = None

    def __post_init__(self):
        for name, value in asdict(self).items():
            if name == "run_seconds" and value is None:
                continue
            if name.endswith("_seconds"):
                if not math.isfinite(value) or value <= 0:
                    raise ValueError(f"{name} must be finite and positive")
            elif type(value) is not int or value < (0 if name == "retries" else 1):
                raise ValueError(f"invalid limit: {name}")


@dataclass(frozen=True, slots=True)
class _Recovery:
    run_id: str
    turn: tuple[Message, ...]
    model: Model
    store: Store | None
    branch: str
    head: str | None


class Agent:
    def __init__(
        self,
        model: Model,
        *,
        tools=(),
        rank_tools=None,
        rank_notes: RankNotes | None = None,
        store: Store | None = None,
        branch: str = "main",
        system="",
        limits=Limits(),
        context: ContextPolicy | None = None,
        approve=None,
        before_tool=None,
        observe: Callable[[dict], None] | None = None,
    ):
        self.model = model
        self.registry = Registry(tools, rank_tools=rank_tools)
        self.system = system
        self.limits = limits
        self.context = context or ContextPolicy()
        self.rank_notes = rank_notes
        self.approve = approve
        self.before_tool = before_tool
        self.observe = observe
        self._events = Events()
        self._idle = asyncio.Event()
        self._idle.set()
        self._active = None
        self._recovery: _Recovery | None = None
        self._steering: list[Message] = []
        self._followups: deque[Message] = deque()
        self._accepting = False
        self.store = store
        self.branch = branch
        self.head, self._turns = store.checkout(branch) if store else (None, [])
        self._summary = store.summary(branch) if store else Summary()

    @property
    def summary(self) -> Summary:
        return self._summary

    async def compact(
        self, *, keep_recent: int = 2, summarize: Summarizer | Literal["model"] | None = None
    ) -> Summary:
        """Advance this branch's checkpoint only after a complete, successful summary."""
        if self.busy or self.can_resume:
            raise RuntimeError("finish the active or interrupted task before compacting")
        if type(keep_recent) is not int or keep_recent < 0 or not self.context.summary_chars:
            raise ValueError("invalid retention or disabled summaries")
        end = len(self._turns) - keep_recent
        if end <= self._summary.covered:
            return self._summary
        self._active = asyncio.current_task()
        self._idle = asyncio.Event()
        try:
            if self.store:
                self.store.require_head(self.branch, self.head, covered=self._summary.covered)
            new = tuple(Exchange.extract(t) for t in self._turns[self._summary.covered : end])
            limit = self.context.summary_chars
            if summarize is None:
                text = excerpts(self._summary.text, new, limit)
            elif summarize == "model":
                run = Run(
                    current_run.get(), lambda event: self._events.publish(event, self.observe)
                )
                async with asyncio.timeout(self.limits.run_seconds):
                    text = await summarize_model(
                        self._summary.text,
                        new,
                        model=self.model,
                        policy=self.context,
                        limits=self.limits,
                        run=run,
                    )
            else:
                async with asyncio.timeout(self.limits.model_seconds):
                    text = await summarize(self._summary.text, new)
                if not isinstance(text, str) or not text.strip() or len(text) > limit:
                    raise ValueError("empty or oversized summary")
            await asyncio.sleep(0)
            updated = Summary(end, text)
            if self.store:
                self.store.save_summary(self.branch, self.head, self._summary, updated)
            self._summary = updated
            return updated
        finally:
            self._active = None
            self._idle.set()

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

    async def stream(self, prompt: str, *, parent_id=None) -> AsyncGenerator[dict, None]:
        """Yield trace events and private text frames. Close explicitly when stopping early."""
        queue = asyncio.Queue()
        pending = []

        def flush():
            if pending:
                queue.put_nowait({"event": "delta", "text": "".join(pending)})
                pending.clear()

        def on_text(text):
            if not pending:
                # Coalesce a burst of token fragments within this loop iteration.
                asyncio.get_running_loop().call_soon(flush)
            pending.append(text)

        def forward(event):
            flush()
            queue.put_nowait(event)

        async def produce():
            unsubscribe = self.subscribe(forward)
            try:
                result = await self.run_detailed(
                    prompt,
                    parent_id=parent_id,
                    on_text=on_text,
                )
                queue.put_nowait({"event": "answer", "text": result.text})
            finally:
                unsubscribe()
                queue.put_nowait(None)

        task = asyncio.create_task(produce())
        try:
            while (event := await queue.get()) is not None:
                yield event
            # The lifecycle has been drained; surface the original exception to the consumer.
            await task
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    @property
    def can_resume(self) -> bool:
        return not self.busy and self._recovery is not None

    def discard_recovery(self):
        self._recovery = None

    async def resume(self, *, on_text=None) -> str:
        """Finish a failed post-tool request without giving the model tools again."""
        point = self._recovery
        if self.busy or point is None:
            raise RuntimeError("no interrupted model request to resume")
        if (
            point.model is not self.model
            or point.store is not self.store
            or point.branch != self.branch
            or point.head != self.head
        ):
            raise RuntimeError("restore the original model and session before resuming")
        result = await self._execute(list(point.turn), on_text, resumed_from=point.run_id)
        return result.text

    async def run_detailed(self, prompt: str, *, on_text=None, parent_id=None) -> RunResult:
        if not prompt.strip():
            raise ValueError("empty prompt")
        return await self._execute([Message("user", prompt)], on_text, parent_id=parent_id)

    async def _execute(self, turn, on_text, *, parent_id=None, resumed_from=None):
        if self.busy:
            raise RuntimeError("use separate agents for concurrent sessions")
        self.discard_recovery()
        run = Run(
            parent_id or current_run.get(), lambda event: self._events.publish(event, self.observe)
        )
        self._active = asyncio.current_task()
        self._idle = asyncio.Event()
        token = current_run.set(run.run_id)
        owner = active_parent.set((run, self.before_tool))
        try:
            self._accepting = True
            try:
                run.emit("run.started", resumed_from=resumed_from)
                if self.store:
                    self.store.require_head(self.branch, self.head, covered=self._summary.covered)
                async with asyncio.timeout(self.limits.run_seconds):
                    text = await self._loop(turn, run, on_text, final_only=resumed_from is not None)
            finally:
                self._accepting = False
                self.clear_pending()
            if self.store:
                self.head = self.store.append(
                    self.branch, self.head, turn, covered=self._summary.covered
                )
            self._turns.append(turn)
            result = run.result(text)
            run.emit(
                "run.finished",
                status="ok",
                turns=run.turns,
                tool_calls=run.tool_calls,
                tool_errors=run.tool_errors,
                missing_usage=run.missing_usage,
                retries=run.retries,
            )
            return result
        except asyncio.CancelledError:
            run.emit("run.finished", status="cancelled")
            raise
        except Exception as exc:
            run.emit(
                "run.finished",
                status="error",
                error=type(exc).__name__,
                resumable=self._recovery is not None,
            )
            raise
        finally:
            active_parent.reset(owner)
            current_run.reset(token)
            self._active = None
            self._idle.set()

    async def _loop(self, turn, run, on_text, *, final_only):
        emit = run.emit
        registry, visible = (Registry(), set()) if final_only else self.registry.for_run()
        pages = None
        if self.context.result_cache_chars and not final_only:
            pages = ResultPages(self.context.result_cache_chars, self.limits.result_chars)
            registry.register(pages.tool())
            visible.add("read_result")
        prefix = [Message("system", self.system)] if self.system else []
        if final_only:
            prefix.append(
                Message(
                    "system",
                    "Finish from the available evidence only. No further tools are available.",
                )
            )
        recall = None
        if self.store and self.context.memory_chars and self.context.memory_limit:
            recall = Recall(
                self.store.memory, self.branch, self.rank_notes, self.context.memory_chars
            )
        notes = ()
        for step in range(self.limits.turns):
            if self._steering:
                count = len(self._steering)
                turn.extend(self._steering)
                self._steering.clear()
                emit("input.applied", source="steer", count=count, step=step)
            elif self._followups and turn[-1].role == "assistant":
                turn.append(self._followups.popleft())
                emit("input.applied", source="follow_up", count=1, step=step)
            if recall:
                query = next(m.text for m in reversed(turn) if m.role == "user")
                notes = await recall.lookup(
                    query, emit, step=step, timeout=self.limits.tool_seconds
                )
            offered = frozenset(visible)
            schemas = [registry.entries[name].schema() for name in sorted(offered)]
            try:
                view = self.context.prepare(
                    system=prefix,
                    history=self._turns,
                    active=turn,
                    schemas=schemas,
                    notes=notes,
                    summary=self._summary,
                    history_chars=self.limits.history_chars,
                )
            except ContextOverflow as exc:
                emit("context.overflow", step=step, required=exc.required, budget=exc.available)
                raise
            if view.history_dropped or view.clipped_results:
                emit(
                    "context.compacted",
                    step=step,
                    turns=view.history_dropped,
                    clipped_results=view.clipped_results,
                )
            emit(
                "context.prepared",
                step=step,
                estimated_input=view.input_tokens,
                schema_tokens=view.schema_tokens,
                budget=self.context.input_budget,
                notes_used=view.notes_used,
                summary_chars=view.summary_chars,
            )
            try:
                reply = await request(self.model, view.messages, schemas, self.limits, run, on_text)
            except Exception:
                # Only completed tool batches qualify. No checkpoint while tools are in flight,
                # on cancellation, after failed persistence or on an ordinary initial prompt.
                if turn[-1].role == "tool":
                    self._recovery = _Recovery(
                        run.run_id, tuple(turn), self.model, self.store, self.branch, self.head
                    )
                raise
            if final_only and reply.calls:
                raise ProtocolError("tools are disabled while resuming")
            tokens = run.usage.input_tokens + run.usage.output_tokens
            if tokens > self.limits.tokens or run.tool_calls + len(reply.calls) > self.limits.calls:
                raise LimitExceeded("model token or tool call budget exhausted")
            if reply.calls and tokens >= self.limits.tokens:
                raise LimitExceeded("no remaining budget to consume tool results")
            turn.append(Message("assistant", reply.text, reply.calls))
            if reply.calls:
                if step + 1 == self.limits.turns:
                    break  # No side effects without another request to consume results.
                # Tool arguments alone can overflow the next window. Reserve a marker for
                # each result before permitting side effects, independent of its actual size.
                markers = [Message("tool", "[clipped]", call_id=c.id) for c in reply.calls]
                try:
                    self.context.prepare(
                        system=prefix, history=(), active=[*turn, *markers], schemas=schemas
                    )
                except ContextOverflow as exc:
                    emit(
                        "context.overflow",
                        step=step,
                        required=exc.required,
                        budget=exc.available,
                        before_tools=True,
                    )
                    raise
                if self.store:
                    self.store.require_head(self.branch, self.head, covered=self._summary.covered)
                turn.extend(
                    await execute_tools(
                        reply.calls,
                        registry,
                        offered,
                        run,
                        self.limits,
                        self.approve,
                        self.before_tool,
                        pages,
                    )
                )
            emit("turn.finished", step=step, calls=len(reply.calls))
            # Deliver any pending cancellation or steering before deciding to commit.
            await asyncio.sleep(0)
            if not reply.calls and not self._steering and not self._followups:
                return reply.text
            if tokens >= self.limits.tokens:
                raise LimitExceeded("no token budget for another request")
        raise LimitExceeded("turn budget exhausted")
