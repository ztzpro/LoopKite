"""Chat Completions transport with strict assembly of streamed tool requests."""

import json
import math
from email.utils import parsedate_to_datetime
from time import time
from urllib.parse import urlsplit

import httpx

from . import Call, Reply, Usage


class ModelBusy(RuntimeError):
    """The provider refused the request before streaming or returning any content."""

    def __init__(self, retry_after: float | None = None):
        super().__init__("model service busy")
        self.retry_after = retry_after


def _delay(value):
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            seconds = parsedate_to_datetime(value).timestamp() - time()
        except (ValueError, OverflowError, OSError):
            return None
    return max(0.0, seconds) if math.isfinite(seconds) else None


class ProtocolError(ValueError):
    """No tools may execute on a partial or inconsistent reply."""


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProtocolError("duplicate key in tool arguments")
        result[key] = value
    return result


def _encode(item):
    result = {"role": item.role, "content": item.text}
    if item.call_id:
        result["tool_call_id"] = item.call_id
    if item.calls:
        result["tool_calls"] = [
            {
                "id": c.id,
                "type": "function",
                "function": {
                    "name": c.name,
                    "arguments": json.dumps(c.arguments, ensure_ascii=False),
                },
            }
            for c in item.calls
        ]
    return result


class _Assembly:
    def __init__(self, on_text):
        self.on_text = on_text
        self.chunks = []
        self.parts = {}
        self.reason = None
        self.usage = None

    def accept(self, response):
        if "error" in response:
            raise ProtocolError("model endpoint returned an error")
        if u := response.get("usage"):
            cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
            self.usage = Usage(u["prompt_tokens"], u["completion_tokens"], cached)
        for choice in response.get("choices", []):
            if choice.get("index", 0) != 0 or self.reason:
                raise ProtocolError("unexpected choice after completion")
            data = choice.get("delta") or choice.get("message") or {}
            if text := data.get("content"):
                self.chunks.append(text)
                if self.on_text:
                    self.on_text(text)
            for position, part in enumerate(data.get("tool_calls") or []):
                index = part.get("index", position)
                buf = self.parts.setdefault(index, ["", "", ""])
                fn = part.get("function") or {}
                buf[0] += part.get("id") or ""
                buf[1] += fn.get("name") or ""
                buf[2] += fn.get("arguments") or ""
            self.reason = choice.get("finish_reason")

    def finish(self):
        if not self.parts and not self.chunks:
            raise ProtocolError("empty model response")
        if self.reason != ("tool_calls" if self.parts else "stop"):
            raise ProtocolError(f"incomplete or unsafe response: {self.reason}")
        calls = []
        ids = set()
        for index in sorted(self.parts):
            key, name, raw = self.parts[index]
            try:
                args = json.loads(raw, object_pairs_hook=_unique_fields)
                json.dumps(args, allow_nan=False)
            except ValueError as exc:
                raise ProtocolError("invalid tool arguments") from exc
            if not key or not name or key in ids or not isinstance(args, dict):
                raise ProtocolError("invalid or duplicate tool request")
            calls.append(Call(key, name, args))
            ids.add(key)
        return Reply("".join(self.chunks), tuple(calls), self.usage)


class ChatModel:
    """Use an explicit base URL (including /v1). An injected client stays caller-owned."""

    def __init__(self, model: str, base_url: str, api_key: str = "", *, client=None):
        url = urlsplit(base_url)
        local = url.hostname in {"localhost", "127.0.0.1", "::1"}
        if not model or not url.hostname or url.username is not None or url.query or url.fragment:
            raise ValueError("expected model and credential-free base URL")
        if url.scheme != "https" and not (local and url.scheme == "http"):
            raise ValueError("use HTTPS except for local models")
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model = model
        self.headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.client = client

    async def complete(self, messages, tools=(), *, on_text=None):
        body = {
            "model": self.model,
            "messages": [_encode(m) for m in messages],
            "stream": on_text is not None,
        }
        if tools:
            body["tools"] = [{"type": "function", "function": tool} for tool in tools]
        if on_text is not None:
            body["stream_options"] = {"include_usage": True}
        if self.client is not None:
            return await self._request(self.client, body, on_text)
        # Retry only connection establishment, never a consumed stream or an executed tool.
        transport = httpx.AsyncHTTPTransport(retries=1)
        async with httpx.AsyncClient(timeout=60, transport=transport) as client:
            return await self._request(client, body, on_text)

    async def _request(self, client, body, on_text):
        output = _Assembly(on_text)
        async with client.stream("POST", self.url, headers=self.headers, json=body) as response:
            if (
                response.status_code in (429, 503)
                and response.headers.get("x-should-retry") != "false"
            ):
                raise ModelBusy(_delay(response.headers.get("retry-after")))
            response.raise_for_status()
            if "text/event-stream" in response.headers.get("content-type", ""):
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    chunk = line[5:].strip()
                    if chunk == "[DONE]":
                        break
                    output.accept(json.loads(chunk))
            else:
                output.accept(json.loads(await response.aread()))
        return output.finish()
