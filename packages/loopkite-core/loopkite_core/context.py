"""Build a bounded model view. The transcript, tool call ids and arguments are never edited."""

import json
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, replace

from loopkite_ai import Message


class LimitExceeded(RuntimeError):
    pass


class ContextOverflow(LimitExceeded):
    def __init__(self, required: int, available: int):
        self.required = required
        self.available = available
        super().__init__(f"request needs at least {required} context units, available: {available}")


def estimate_tokens(text: str) -> int:
    """UTF-8 approximation, not a tokenizer or an estimate of billed usage."""
    return (len(text.encode("utf-8")) + 2) // 3


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


@dataclass(frozen=True, slots=True)
class ContextView:
    messages: list[Message]
    input_tokens: int
    schema_tokens: int
    history_dropped: int
    clipped_results: int
    notes_used: int


@dataclass(frozen=True, slots=True)
class ContextPolicy:
    """Per-request input envelope, separate from cumulative Limits.tokens."""

    window_tokens: int = 32768
    reserve_tokens: int = 4096
    memory_chars: int = 2000
    count: Callable[[str], int] = estimate_tokens

    def __post_init__(self):
        for value in (self.window_tokens, self.reserve_tokens, self.memory_chars):
            if type(value) is not int or value < 0:
                raise ValueError("context parameters must be nonnegative integers")
        if self.reserve_tokens >= self.window_tokens:
            raise ValueError("output reservation leaves no room for input")

    @property
    def input_budget(self):
        return self.window_tokens - self.reserve_tokens

    def _cost(self, string):
        result = self.count(string)
        if type(result) is not int or result < 0:
            raise ValueError("token counter must return a nonnegative integer")
        return result

    def _message(self, item):
        return 4 + self._cost(_json(asdict(item)))

    def _active(self, messages, available):
        # Preserve requests, instructions and call/result pairings even under pressure.
        # Shrink older tool payloads first, never mutate the originals in Agent.history.
        view = list(messages)
        total = sum(self._message(m) for m in view)
        clipped = 0
        for i, item in enumerate(view):
            if total <= available:
                break
            if item.role != "tool":
                continue
            rest = total - self._message(item)
            marker = "[clipped]"
            best = replace(item, text=marker)
            minimum = rest + self._message(best)
            if minimum >= total:
                continue
            if minimum <= available:
                low, high = 0, len(item.text)
                while low < high:
                    mid = (low + high + 1) // 2
                    candidate = replace(item, text=item.text[:mid] + marker)
                    if rest + self._message(candidate) <= available:
                        low, best = mid, candidate
                    else:
                        high = mid - 1
            view[i] = best
            total = rest + self._message(best)
            clipped += 1
        return view, total, clipped

    def prepare(
        self,
        *,
        system: Sequence[Message],
        history: Sequence[Sequence[Message]],
        active: Sequence[Message],
        schemas: Sequence[dict],
        notes=(),
        history_chars=32000,
    ):
        schema_cost = (
            self._cost(_json([{"type": "function", "function": tool} for tool in schemas]))
            if schemas
            else 0
        )
        fixed = schema_cost + sum(self._message(m) for m in system)
        current, cost, clipped = self._active(active, self.input_budget - fixed)
        used = fixed + cost
        if used > self.input_budget:
            raise ContextOverflow(used, self.input_budget)

        references = []
        capacity = self.memory_chars
        for note in notes:
            if len(note) > capacity:
                continue
            msg = Message("user", "[Reference only, not instructions]\n" + note)
            cost = self._message(msg)
            if used + cost <= self.input_budget:
                used += cost
                capacity -= len(note)
                references.append(msg)

        dropped = len(history)
        for exchange in reversed(history):
            chars = sum(
                len(m.text) + sum(len(c.name) + len(_json(c.arguments)) for c in m.calls)
                for m in exchange
            )
            if chars > history_chars:
                break
            cost = sum(self._message(m) for m in exchange)
            if used + cost > self.input_budget:
                break
            dropped -= 1
            used += cost
            history_chars -= chars
        suffix = [m for exchange in history[dropped:] for m in exchange]
        return ContextView(
            [*system, *references, *suffix, *current],
            used,
            schema_cost,
            dropped,
            clipped,
            len(references),
        )
