import json
import unittest

import httpx
from loopkite_ai import Call, ChatModel, Message, ProtocolError, Usage


class ChatTest(unittest.IsolatedAsyncioTestCase):
    async def request(self, response, callback=None):
        def handle(request):
            self.assertEqual(request.url.path, "/v1/chat/completions")
            self.assertEqual(request.headers["authorization"], "Bearer key")
            self.assertEqual(json.loads(request.content)["messages"][-1]["tool_call_id"], "a")
            return response

        messages = [
            Message("assistant", "", (Call("a", "x", {}),)),
            Message("tool", "1", call_id="a"),
        ]
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            model = ChatModel("test", "https://example.invalid/v1", "key", client=http)
            return await model.complete(messages, on_text=callback)

    async def test_interleaved_calls_and_usage(self):
        parts = [
            {"index": 1, "id": "b", "function": {"name": "x", "arguments": "{"}},
            {"index": 0, "id": "a", "function": {"name": "y", "arguments": "{}"}},
            {"index": 1, "function": {"arguments": '"id": 3}'}},
        ]
        events = [{"choices": [{"delta": {"tool_calls": [p]}}]} for p in parts]
        events.extend(
            [
                {"choices": [{"finish_reason": "tool_calls"}]},
                {"usage": {"prompt_tokens": 10, "completion_tokens": 5}},
            ]
        )
        text = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
        response = httpx.Response(200, headers={"content-type": "text/event-stream"}, text=text)
        reply = await self.request(response, lambda _: None)
        self.assertEqual(reply.calls, (Call("a", "y", {}), Call("b", "x", {"id": 3})))
        self.assertEqual(reply.usage, Usage(10, 5))

    async def test_fail_closed_on_truncation(self):
        for reason in [None, "length", "content_filter"]:
            with self.assertRaises(ProtocolError):
                await self.request(
                    httpx.Response(200, json={"choices": [{"finish_reason": reason}]})
                )

    async def test_normal_message(self):
        choice = {"message": {"content": "OK"}, "finish_reason": "stop"}
        self.assertEqual(
            (await self.request(httpx.Response(200, json={"choices": [choice]}))).text, "OK"
        )
