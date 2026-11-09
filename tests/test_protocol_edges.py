import json
import unittest

import httpx
from loopkite_ai import ChatModel, Message, ProtocolError
from loopkite_core.mcp import connect


class ProtocolEdges(unittest.IsolatedAsyncioTestCase):
    async def request(self, content, *, sse=False):
        def handle(_):
            media = "Text/Event-Stream; charset=utf-8" if sse else "application/json"
            return httpx.Response(200, content=content, headers={"Content-Type": media})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            model = ChatModel("fixture", "https://example.invalid/v1", client=client)
            return await model.complete([Message("user", "test")], on_text=lambda _: None)

    async def test_multiline_sse_with_heartbeat(self):
        s = ': ping\r\n\r\ndata: {"choices": [\r\ndata: {"delta":{"content":"ok"}, "finish_reason":"stop"}]}\r\n\r\ndata: [DONE]\r\n\r\n'
        self.assertEqual((await self.request(s, sse=True)).text, "ok")
        with self.assertRaises(ProtocolError):
            await self.request(s.rstrip(), sse=True)

    async def test_bad_fragments_fail_before_execution(self):
        for index in (-1, True, 2, "zero"):
            item = {"index": index, "id": "c", "function": {"name": "read", "arguments": "{}"}}
            data = {"choices": [{"message": {"tool_calls": [item]}, "finish_reason": "tool_calls"}]}
            with self.assertRaises(ProtocolError):
                await self.request(json.dumps(data))
        for payload in (
            '{"error":"private"}',
            '{"usage":{"bad":1}}',
            '{"choices":[],"choices":[]}',
            "not json",
        ):
            with self.assertRaises(ProtocolError):
                await self.request(payload)

    async def test_untrusted_mcp_transport_rejected_before_connect(self):
        for url in (
            "http://example.invalid/mcp",
            "https://name:secret@example.invalid/api",
            "https://example.invalid/api?token=x",
        ):
            with self.assertRaisesRegex(ValueError, "credential-free"):
                async with connect("remote", ["search"], url=url):
                    self.fail("unexpected connection")
        with self.assertRaises(ValueError):
            async with connect("remote", [], command=["unused"]):
                self.fail("empty allowlist")
