"""Offline, deterministic runtime examples. No model endpoint or credentials needed."""

import asyncio
from contextlib import aclosing

from loopkite_ai import Call, DemoModel, ModelBusy, Reply
from loopkite_core import Agent, Tool, fields
from loopkite_tools import arithmetic


class InterruptedModel:
    """Emulate a refused second request after a successful business operation."""

    def __init__(self):
        self.interrupted = False

    async def complete(self, messages, tools, *, on_text=None):
        if messages[-1].role == "user":
            return Reply(calls=(Call("receipt", "reserve", {}),))
        if not self.interrupted:
            self.interrupted = True
            raise ModelBusy()
        if tools:
            raise AssertionError("recovery must not expose tools")
        return Reply(f"Recovered: {messages[-1].text}")


async def main():
    records = []
    agent = Agent(DemoModel(), tools=[arithmetic()])
    unsubscribe = agent.subscribe(records.append)
    result = await agent.run_detailed('/tool calculate {"op":"*","left":6,"right":7}')
    unsubscribe()
    print(result.text, "turns:", result.turns, "calls:", result.tool_calls)
    print(" → ".join(e["event"] for e in records))

    async with aclosing(agent.stream("stream without a trace sink")) as frames:
        async for frame in frames:
            if frame["event"] == "answer":
                print(frame["text"])

    receipts = []

    async def reserve():
        receipts.append(f"local-{len(receipts) + 1}")
        return receipts[-1]

    agent = Agent(InterruptedModel(), tools=[Tool("reserve", "Local example", fields(), reserve)])
    try:
        await agent.run("Request a local receipt.")
    except ModelBusy:
        if not agent.can_resume:
            raise
        print(await agent.resume(), "executions:", len(receipts))
    if receipts != ["local-1"]:
        raise AssertionError("unexpected tool execution count")


if __name__ == "__main__":
    asyncio.run(main())
