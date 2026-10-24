"""Offline check: compare two request views on the same transcript, then reopen a fork."""

import asyncio
import json
import tempfile
from pathlib import Path

from loopkite_ai import DemoModel, Message
from loopkite_core import Agent, ContextPolicy, Store
from loopkite_eval import report


async def demo(path: Path):
    store = Store(path, "sample")
    store.remember("project", "LoopKite", pinned=True)
    store.remember("private", "not shared with the fork", branch="main", pinned=True)
    policy = ContextPolicy(window_tokens=1600, reserve_tokens=400, summary_chars=400)
    model = DemoModel()
    agent = Agent(model, store=store, context=policy)
    for i in range(6):
        await agent.run(f"Record {i}: " + "example content " * 40)

    _, history = store.checkout("main")
    active = [Message("user", "project status?")]
    unrestricted = ContextPolicy().prepare(system=[], history=history, active=active, schemas=[])
    limited = policy.prepare(system=[], history=history, active=active, schemas=[])
    assert limited.history_dropped and limited.input_tokens <= policy.input_budget
    assert len(agent.history) == 12
    print(
        f"Same transcript, estimated input: {unrestricted.input_tokens} -> {limited.input_tokens}"
    )
    print(f"Original messages retained: {len(agent.history)}")

    checkpoint = await agent.compact(keep_recent=1)
    store.fork("main", "review")
    reopened = Store(path, "sample")
    events = []
    fork = Agent(model, store=reopened, context=policy, branch="review", observe=events.append)
    assert fork.summary == checkpoint and checkpoint.covered == 5
    assert reopened.recall("project", branch="review") == ["project: LoopKite"]
    await fork.run("project status?")
    metrics = report(events)["context"]
    assert metrics["with_notes"] == metrics["with_summary"] == 1
    assert "private" not in str(events) and "LoopKite" not in str(events)
    print("Fork checkpoint:", checkpoint.covered, "tasks; visible notes: 1")
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        asyncio.run(demo(Path(folder) / "example.sqlite3"))
