"""Summaries describe a prefix of completed exchanges; they are never new user instructions."""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from loopkite_ai import Message


@dataclass(frozen=True, slots=True)
class Summary:
    covered: int = 0
    text: str = ""


@dataclass(frozen=True, slots=True)
class Exchange:
    questions: tuple[str, ...]
    answer: str

    @classmethod
    def extract(cls, turn: Sequence[Message]):
        # Tool arguments and intermediate results are not passed to a summarizer.
        return cls(tuple(m.text for m in turn if m.role == "user"), turn[-1].text)


Summarizer = Callable[[str, Sequence[Exchange]], Awaitable[str]]


def excerpts(previous: str, exchanges: Sequence[Exchange], limit: int) -> str:
    """Local fallback, prefer recent question/answer pairs. No extra model requests."""
    if limit <= 0:
        return ""
    pieces = []
    for item in reversed(exchanges):
        q = " / ".join(item.questions)[:120]
        piece = f"Q: {q}\nA: {item.answer[:200]}"[:limit]
        pieces.append(piece)
        limit -= len(piece) + 1
        if limit <= 0:
            break
    if previous and limit > 0:
        pieces.append(previous[-limit:])
    return "\n".join(reversed(pieces))
