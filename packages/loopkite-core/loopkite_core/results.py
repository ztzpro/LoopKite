"""Short-lived backing store for large tool outputs. Never reads a path or writes to disk."""

from uuid import uuid4

from .registry import Tool, fields


class ResultPages:
    def __init__(self, capacity, page_size):
        self.remaining = capacity
        self.page_size = page_size
        self._items: dict[str, str] = {}

    def tool(self):
        schema = fields(ref="string", offset="integer", length="integer")
        schema["properties"]["offset"]["minimum"] = 0
        schema["properties"]["length"].update(minimum=1, maximum=self.page_size)
        return Tool(
            "read_result",
            "Read an earlier result from this run by ref. Offset and length "
            "are Unicode characters, starting at zero. No files are accessible.",
            schema,
            self.read,
            parallel=True,
        )

    async def read(self, ref, offset, length):
        text = self._items[ref]
        if offset >= len(text):
            raise ValueError("offset outside result")
        return text[offset : offset + length]

    def save(self, text):
        if len(text) > self.remaining:
            return None
        key = uuid4().hex
        header = f"[read_result ref={key} chars={len(text)}]\n"
        if len(header) > self.page_size:
            return None
        self.remaining -= len(text)
        self._items[key] = text
        return header + text[: min(512, self.page_size - len(header))]
