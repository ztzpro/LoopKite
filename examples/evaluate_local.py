"""Run repeatable, synthetic plumbing checks; no network calls or real-world claims."""

import asyncio
import json

from loopkite_ai import DemoModel
from loopkite_core import Agent
from loopkite_eval import benchmark, evaluate, report
from loopkite_rag import KnowledgeBase
from loopkite_tools import arithmetic


async def main():
    events = []

    async def run(prompt):
        agent = Agent(DemoModel(), tools=[arithmetic()], observe=events.append)
        return await agent.run(prompt)

    cases = [
        {"id": "add", "prompt": '/tool calculate {"op":"+","left":19,"right":23}', "answer": "42"},
        {
            "id": "fraction",
            "prompt": '/tool calculate {"op":"/","left":7,"right":2}',
            "answer": "3.5",
        },
        {"id": "out_of_scope", "prompt": "/tool missing {}", "answer": "Error: tool not available"},
    ]
    outcomes = await evaluate(
        run, cases, lambda case, output: output == "[offline] " + case["answer"]
    )
    index = KnowledgeBase()
    for key, text in {
        "alpha": "文档归档与索引",
        "beta": "分支会话历史",
        "gamma": "工具调用预算",
    }.items():
        index.add_pages(key, [text])
    queries = [
        {"query": "历史", "expected": ["beta"]},
        {"query": "索引", "expected": ["alpha"]},
        {"query": "调用预算", "expected": ["gamma"]},
    ]

    def search(query, k):
        return [hit.chunk.source for hit in index.search(query, k)]

    print(
        json.dumps(
            {
                "fixture": True,
                "tasks": outcomes,
                "performance": report(events),
                "retrieval": benchmark(search, queries, k=2),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
