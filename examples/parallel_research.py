"""Deterministic host-side fan-out: two questions, two fresh agents, one shared read-only KB."""

import asyncio
import json

from loopkite_ai import DemoModel
from loopkite_core import Team
from loopkite_rag import KnowledgeBase
from loopkite_tools.library import library


async def main():
    index = KnowledgeBase()
    index.add_pages("methods", ["Two reviewers perform screening independently."])
    index.add_pages("review", ["A third reviewer resolves discrepancies."])
    jobs = [
        "/tool search_documents " + json.dumps({"query": query})
        for query in ("screening", "discrepancies")
    ]
    async with Team(DemoModel(), tools=library(index).tools, concurrency=2) as team:
        results = await team.gather(jobs)
    for item in results:
        print(item.status, item.result.text if item.result else item.error)
    assert all(r.status == "ok" for r in results)
    assert "methods#p1:0" in results[0].result.text and "review#p1:0" in results[1].result.text


if __name__ == "__main__":
    asyncio.run(main())
