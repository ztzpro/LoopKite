"""Host-only commands: never forward note management to the model or its tools."""

import httpx
from loopkite_ai import DemoModel
from loopkite_core import Agent


def _options(arg):
    local = pinned = False
    ttl = None
    while arg.startswith("--"):
        flag, _, arg = arg.partition(" ")
        arg = arg.lstrip()
        if flag == "--local":
            local = True
        elif flag == "--pin":
            pinned = True
        elif flag == "--ttl":
            seconds, _, arg = arg.partition(" ")
            ttl = float(seconds)
            arg = arg.lstrip()
        elif flag == "--":
            break
        else:
            raise ValueError("unknown option")
    label, _, body = arg.partition(" ")
    return local, pinned, ttl, label, body


async def handle(agent: Agent, verb: str, arg: str) -> bool:
    if verb not in {"/compact", "/summary", "/memory", "/remember", "/forget"}:
        return False
    arg = arg.strip()
    if verb == "/summary":
        print(agent.summary.text or "No saved summary.")
    elif verb == "/compact":
        try:
            mode, _, tail = arg.partition(" ")
            use_model = mode == "--model"
            if use_model and isinstance(agent.model, DemoModel):
                print("Model summaries require a configured model, not --demo.")
                return True
            keep = tail.strip() if use_model else arg
            summary = await agent.compact(
                keep_recent=int(keep) if keep else 2, summarize="model" if use_model else None
            )
            print(f"Summary covers {summary.covered} completed tasks.")
        except (ValueError, RuntimeError, TimeoutError, httpx.HTTPError) as exc:
            print(f"Cannot compact: {type(exc).__name__}. Previous summary unchanged.")
    elif not agent.store:
        print("Use --store PATH to enable notes.")
    elif verb == "/memory":
        if arg:
            rows = agent.store.recall(arg, branch=agent.branch)
        else:
            visible = agent.store.memory.list_notes(branch=agent.branch)
            rows = [
                f"[{'local' if n.branch else 'shared'}{' pin' if n.pinned else ''}] {n.render()}"
                for n in visible
            ]
        print("\n".join(rows) or "No matching notes.")
    elif verb == "/remember":
        try:
            local, pinned, ttl, label, body = _options(arg)
            agent.store.remember(
                label, body, branch=agent.branch if local else None, pinned=pinned, ttl=ttl
            )
        except ValueError:
            print("Usage: /remember [--local] [--pin] [--ttl SECONDS] LABEL TEXT")
        else:
            print("Note saved.")
    else:
        local = arg.startswith("--local ")
        label = arg.removeprefix("--local ").strip() if local else arg
        if not label or label.startswith("--") or " " in label:
            print("Usage: /forget [--local] LABEL")
        else:
            removed = agent.store.forget(label, branch=agent.branch if local else None)
            print("Note forgotten." if removed else "Note not found.")
    return True
