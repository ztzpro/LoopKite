"""Host-managed jobs. A Team owns the only handles that can inspect or cancel its children."""

import asyncio
import math
from dataclasses import dataclass
from time import perf_counter
from uuid import uuid4

from .agent import Agent, Limits, current_run
from .context import LimitExceeded
from .lifecycle import RunResult


@dataclass(frozen=True, slots=True)
class Outcome:
    job_id: str
    status: str
    seconds: float
    result: RunResult | None = None
    error: str | None = None

    def payload(self):
        return {
            "job_id": self.job_id,
            "status": self.status,
            "error": self.error,
            "text": self.result.text if self.result else None,
        }


class Job:
    def __init__(self, child, prompt, gate, timeout, parent_id):
        self.id = uuid4().hex
        self._child = child
        self._started = perf_counter()
        self._outcome = None
        self._running = False
        self._task = asyncio.create_task(self._execute(prompt, gate, timeout, parent_id))

    @property
    def status(self):
        if self._task.cancelled():
            return "cancelled"
        if self._outcome:
            return self._outcome.status
        return "running" if self._running else "queued"

    def _finish(self, status, *, result=None, error=None):
        self._outcome = Outcome(self.id, status, perf_counter() - self._started, result, error)

    async def _execute(self, prompt, gate, timeout, parent_id):
        try:
            async with asyncio.timeout(timeout), gate:
                self._running = True
                result = await self._child.run_detailed(prompt, parent_id=parent_id)
        except asyncio.CancelledError:
            self._finish("cancelled")
            raise
        except TimeoutError:
            self._finish("timeout")
        except Exception as exc:  # noqa: BLE001 - isolate siblings and only retain exception type
            self._finish("error", error=type(exc).__name__)
        else:
            self._finish("ok", result=result)
        finally:
            self._child = None

    def steer(self, message):
        if self.status != "running":
            raise RuntimeError("job not running")
        self._child.steer(message)

    def cancel(self):
        return self._task.cancel() if not self._task.cancelling() else False

    async def wait(self) -> Outcome:
        # Waiting is non-owning. A timed out waiter does not cancel the underlying job.
        await asyncio.wait([self._task])
        if self._task.cancelled() and self._outcome is None:
            self._child = None
            self._finish("cancelled")  # cancelled before first dispatch
        return self._outcome


class Team:
    def __init__(
        self,
        model,
        *,
        tools=(),
        instructions="",
        context=None,
        observe=None,
        limits=None,
        concurrency=3,
        max_jobs=12,
        timeout=60,
        before_tool=None,
        _gate=None,
    ):
        if (
            type(concurrency) is not int
            or type(max_jobs) is not int
            or concurrency < 1
            or max_jobs < 1
            or timeout <= 0
            or not math.isfinite(timeout)
        ):
            raise ValueError("team limits must be positive")
        tools = tuple(tools)
        if any(t.approval or t.name in {"delegate", "delegate_many"} for t in tools):
            raise ValueError("child tools may not request approval or delegate")
        self._options = {
            "model": model,
            "tools": tools,
            "system": instructions,
            "context": context,
            "observe": observe,
            "before_tool": before_tool,
            "limits": limits or Limits(turns=5, calls=8, tokens=16000),
        }
        self._max_jobs = max_jobs
        self._timeout = timeout
        self._gate = _gate if _gate is not None else asyncio.Semaphore(concurrency)
        self._jobs = {}
        self._open = False
        self._closed = False

    async def __aenter__(self):
        if self._open or self._closed:
            raise RuntimeError("team is single-use")
        self._open = True
        self.parent_id = current_run.get() or uuid4().hex
        return self

    async def __aexit__(self, *exc):
        self._closed, self._open = True, False
        for job in self._jobs.values():
            job.cancel()
        await asyncio.gather(*(j.wait() for j in self._jobs.values()))

    def submit(self, prompt: str) -> Job:
        if not self._open:
            raise RuntimeError("use async with Team(...)")
        if not prompt.strip():
            raise ValueError("empty assignment")
        if len(self._jobs) >= self._max_jobs:
            raise LimitExceeded("team job budget exhausted")
        job = Job(Agent(**self._options), prompt, self._gate, self._timeout, self.parent_id)
        self._jobs[job.id] = job
        return job

    def status(self):
        return {key: job.status for key, job in self._jobs.items()}

    async def gather(self, prompts):
        if not self._open:
            raise RuntimeError("use async with Team(...)")
        if isinstance(prompts, str):
            raise TypeError("expected a collection of assignments")
        prompts = tuple(prompts)
        if len(prompts) + len(self._jobs) > self._max_jobs:
            raise LimitExceeded("team job budget exhausted")
        if any(not isinstance(p, str) or not p.strip() for p in prompts):
            raise ValueError("invalid assignment")
        jobs = [self.submit(prompt) for prompt in prompts]
        try:
            return await asyncio.gather(*(job.wait() for job in jobs))
        except asyncio.CancelledError:
            for job in jobs:
                job.cancel()
            await asyncio.gather(*(job.wait() for job in jobs))
            raise
