"""Model-facing contract. The provider never selects or invokes local tools."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True)
class Call:
    id: str
    name: str
    arguments: dict


@dataclass(frozen=True)
class Message:
    role: Literal["system", "user", "assistant", "tool"]
    text: str
    calls: tuple[Call, ...] = ()
    call_id: str | None = None


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0  # Subset of input_tokens, not an additional charge.


@dataclass(frozen=True)
class Reply:
    text: str = ""
    calls: tuple[Call, ...] = ()
    usage: Usage | None = None


class Model(Protocol):
    async def complete(
        self,
        messages: Sequence[Message],
        tools: Sequence[dict],
        *,
        on_text: Callable[[str], None] | None = None,
    ) -> Reply: ...


class DemoModel:
    """Deterministic offline loop check. Not an LLM or a quality benchmark."""

    async def complete(self, messages, tools, *, on_text=None):
        import json

        last = messages[-1]
        if last.role == "user" and last.text.startswith("/tool "):
            _, name, raw = last.text.split(" ", 2)
            return Reply(calls=(Call(f"demo-{len(messages)}", name, json.loads(raw)),))
        text = "[offline] " + last.text
        if last.role == "tool" and last.text.startswith("["):
            try:
                hits = json.loads(last.text)
            except ValueError:
                hits = None
            if (
                isinstance(hits, list)
                and hits
                and all(
                    isinstance(hit, dict) and {"citation", "text"} <= hit.keys() for hit in hits
                )
            ):
                text = "[offline]\n" + "\n\n".join(
                    f"[{hit['citation']}]\n{hit['text']}" for hit in hits
                )
        if on_text:
            on_text(text)
        return Reply(text)


from .chat import ChatModel, ModelBusy, ProtocolError

__all__ = [
    "Call",
    "ChatModel",
    "DemoModel",
    "Message",
    "Model",
    "ModelBusy",
    "ProtocolError",
    "Reply",
    "Usage",
]
