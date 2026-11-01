"""Per-run accounting and privacy-preserving, synchronous event delivery."""

import logging
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from time import perf_counter
from uuid import uuid4

from loopkite_ai import Usage

Observer = Callable[[dict], None]
logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RunResult:
    """A successfully committed run. Counters exclude any child agents."""

    text: str
    run_id: str
    parent_id: str | None
    turns: int
    tool_calls: int
    tool_errors: int
    usage: Usage | None
    elapsed: float
    retries: int


class Events:
    def __init__(self):
        self._listeners: dict[object, Observer] = {}

    def subscribe(self, listener: Observer) -> Callable[[], None]:
        key = object()
        self._listeners[key] = listener

        def unsubscribe():
            self._listeners.pop(key, None)

        return unsubscribe

    def publish(self, event: dict, observer: Observer | None):
        # The current dispatch has a stable audience even if a listener unsubscribes.
        for listener in (observer, *self._listeners.values()):
            if listener is None:
                continue
            try:
                listener(deepcopy(event))
            except Exception as exc:  # noqa: BLE001 - observers cannot roll back a completed tool
                logger.warning("Event listener failed (%s)", type(exc).__name__)


class Run:
    def __init__(self, parent_id, publish):
        self.run_id = uuid4().hex
        self.parent_id = parent_id
        self.started = perf_counter()
        self.publish = publish
        self.sequence = 0
        self.turns = 0
        self.tool_calls = 0
        self.tool_errors = 0
        self.usage = Usage()
        self.missing_usage = 0
        self.retries = 0
        self.delegated = 0

    def emit(self, kind, **data):
        self.sequence += 1
        self.publish(
            {
                "event": kind,
                "run_id": self.run_id,
                "parent_id": self.parent_id,
                "seq": self.sequence,
                "elapsed": perf_counter() - self.started,
                **data,
            }
        )

    def account(self, usage: Usage | None):
        self.turns += 1
        if usage is None:
            self.missing_usage += 1
            return
        self.usage = Usage(
            self.usage.input_tokens + usage.input_tokens,
            self.usage.output_tokens + usage.output_tokens,
            self.usage.cached_tokens + usage.cached_tokens,
        )

    def result(self, text):
        return RunResult(
            text,
            self.run_id,
            self.parent_id,
            self.turns,
            self.tool_calls,
            self.tool_errors,
            None if self.missing_usage else self.usage,
            perf_counter() - self.started,
            self.retries,
        )
