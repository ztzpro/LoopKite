"""Compare estimated tool schema cost in a fixed offline discovery fixture."""

import asyncio
from dataclasses import replace

from loopkite_ai import Call, Reply
from loopkite_core import Agent, Tool, fields
from loopkite_rag import KnowledgeBase
from loopkite_tools.library import tool_ranker


class Select:
    async def complete(self, messages, tools, *, on_text):
        if messages[-1].role == "tool" and messages[-1].text == "found":
            return Reply("ok")
        names = {t["name"] for t in tools}
        if "lookup_73" in names:
            return Reply(calls=(Call("lookup", "lookup_73", {}),))
        return Reply(calls=(Call("search", "search_tools", {"query": "astronomy"}),))


async def main():
    async def lookup():
        return "found"

    catalog = [
        Tool(f"lookup_{i}", "astronomy" if i == 73 else f"catalog number {i}", fields(), lookup)
        for i in range(100)
    ]
    for deferred in (False, True):
        events = []
        tools = [replace(t, deferred=deferred) for t in catalog]
        ranker = tool_ranker(KnowledgeBase(), tools)
        agent = Agent(Select(), tools=tools, rank_tools=ranker, observe=events.append)
        result = await agent.run_detailed("astronomy")
        assert result.text == "ok"
        size = sum(e["schema_tokens"] for e in events if e["event"] == "context.prepared")
        print(f"deferred={deferred} model_rounds={result.turns} estimated_schema_tokens={size}")


if __name__ == "__main__":
    asyncio.run(main())
