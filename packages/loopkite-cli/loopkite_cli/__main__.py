import argparse
import asyncio
import json
import sqlite3
import sys
from contextlib import AsyncExitStack
from importlib.metadata import version
from pathlib import Path

import httpx
from loopkite_ai import ModelBusy
from loopkite_ai.config import configured
from loopkite_core import Agent, ContextPolicy, LimitExceeded, Limits, SessionConflict, Store
from loopkite_core.plugins import Plugin, compose
from loopkite_core.tasks import workers
from loopkite_rag import KnowledgeBase
from loopkite_tools import arithmetic
from loopkite_tools.library import check_paths, document_plugins, tool_ranker

from .commands import handle


class InteractiveModel:
    """Keep local commands usable before a model is configured, including with --workers."""

    def __init__(self):
        self._client = None

    def resolve(self):
        try:
            if self._client is None:
                self._client = configured()
            return self._client
        except ValueError:
            raise ValueError(
                "模型未配置或配置无效。请设置 LOOPKITE_MODEL 和 LOOPKITE_BASE_URL 后重新启动，"
                "或使用 --demo 离线演示。"
            ) from None

    async def complete(self, messages, tools=(), *, on_text=None):
        return await self.resolve().complete(messages, tools, on_text=on_text)


def parser():
    p = argparse.ArgumentParser(description="LoopKite · use a model endpoint or --demo")
    p.add_argument("--version", action="version", version="%(prog)s " + version("loopkite-cli"))
    p.add_argument("prompt", nargs="?", help="omit to start a REPL")
    p.add_argument("--demo", action="store_true", help="echo text or execute /tool NAME JSON")
    p.add_argument("--store", type=Path, help="opt in to plaintext session storage")
    p.add_argument("--session", default="main")
    p.add_argument("--trace", type=Path, help="append content-free runtime events as JSONL")
    p.add_argument(
        "--retries", type=int, default=0, help="shared retry budget for explicit busy responses"
    )
    p.add_argument("--deadline", type=float, help="total task limit in seconds")
    p.add_argument("--workers", action="store_true")
    p.add_argument("--worker-concurrency", type=int, choices=range(1, 9), default=3)
    defaults = ContextPolicy()
    p.add_argument("--context-tokens", type=int, default=defaults.window_tokens)
    p.add_argument("--reserve-tokens", type=int, default=defaults.reserve_tokens)
    p.add_argument(
        "--memory-limit",
        type=int,
        default=defaults.memory_limit,
        help="maximum recalled notes; zero disables injection",
    )
    p.add_argument(
        "--result-cache-chars",
        type=int,
        default=defaults.result_cache_chars,
        help="enable task-local result paging up to this character capacity",
    )
    p.add_argument("--plugin", help="trusted installed loopkite.plugins entry point")
    p.add_argument("--index", type=Path, help="Read or update a local SQLite index in this domain")
    p.add_argument("--document", action="append", default=[], type=Path)
    p.add_argument("--mcp-url", help="trusted Streamable HTTP server")
    p.add_argument(
        "--defer-tools", action="store_true", help="Search MCP descriptions before exposing schemas"
    )
    p.add_argument("--allow-tool", action="append", default=[])
    return p


async def approve(call):
    if not sys.stdin.isatty():
        return False
    details = json.dumps(call.arguments, ensure_ascii=True)
    decision = await asyncio.to_thread(input, f"Approve {call.name} {details}? [y/N] ")
    return decision.strip().lower() == "y"


async def serve(args):
    check_paths(args.document, index=args.index, store=args.store, trace=args.trace)
    if not args.session.strip():
        raise ValueError("session name cannot be empty")
    context = ContextPolicy(
        window_tokens=args.context_tokens,
        reserve_tokens=args.reserve_tokens,
        memory_limit=args.memory_limit,
        result_cache_chars=args.result_cache_chars,
    )
    model = configured(demo=True) if args.demo else InteractiveModel()
    if args.prompt is not None and isinstance(model, InteractiveModel):
        # A positional prompt is already a send. Fail before opening stores or connecting MCP.
        model.resolve()
    store = Store(args.store, args.plugin or "general") if args.store else None
    branch = args.session
    async with AsyncExitStack() as stack:
        trace = stack.enter_context(args.trace.open("a", encoding="utf-8")) if args.trace else None

        def observe(event):
            if trace:
                print(json.dumps(event), file=trace, flush=True)

        plugins = [Plugin("builtin", (arithmetic(),))]
        plugins.extend(
            document_plugins(
                KnowledgeBase, documents=args.document, path=args.index, plugin=args.plugin
            )
        )
        if args.workers:
            options = compose(plugins)
            plugins.append(
                workers(
                    model,
                    tools=[t for t in options["tools"] if t.delegable and not t.approval],
                    instructions=options["system"],
                    concurrency=args.worker_concurrency,
                    context=context,
                )
            )
        rank_tools = None
        if args.mcp_url:
            from loopkite_core.mcp import connect

            server = connect("remote", args.allow_tool, url=args.mcp_url, deferred=args.defer_tools)
            remote = await stack.enter_async_context(server)
            plugins.append(remote)
            if args.defer_tools:
                rank_tools = tool_ranker(KnowledgeBase(), remote.tools)

        def build():
            return Agent(
                model,
                store=store,
                context=context,
                limits=Limits(retries=args.retries, run_seconds=args.deadline),
                rank_tools=rank_tools,
                branch=branch,
                approve=approve,
                observe=observe,
                **compose(plugins),
            )

        def output(chunk):
            print(chunk, end="", flush=True)

        agent = build()
        if args.prompt is not None:
            print(await agent.run(args.prompt))
            return
        print("LoopKite · /tools  /resume  /compact [N]  /summary  /fork NAME  /switch NAME  /quit")
        print(
            "Notes · /remember [--local] [--pin] [--ttl SECONDS] LABEL TEXT  /memory [QUERY]  /forget [--local] LABEL"
        )
        while True:
            try:
                text = (await asyncio.to_thread(input, f"{branch} › ")).strip()
            except EOFError:
                return
            if text == "/quit":
                return
            if not text:
                continue
            if text == "/tools":
                print(*agent.registry.entries, sep="\n")
                continue
            parts = text.split(maxsplit=1)
            verb, arg = parts[0], parts[1] if len(parts) == 2 else ""
            if verb in ("/switch", "/fork"):
                if not store or not arg.strip():
                    print("Specify --store and a command argument.")
                    continue
                if verb == "/fork":
                    try:
                        store.fork(branch, arg)
                    except (KeyError, sqlite3.IntegrityError):
                        print("Run a task first and choose an unused branch name.")
                        continue
                branch = arg
                agent = build()
                continue
            model_summary = verb == "/compact" and arg.partition(" ")[0] == "--model"
            if not model_summary and await handle(agent, verb, arg):
                continue
            # Reject an unsendable draft before Agent.run creates events or history.
            if text != "/resume" and isinstance(model, InteractiveModel):
                try:
                    model.resolve()
                except ValueError as exc:
                    print(exc, file=sys.stderr)
                    continue
            if model_summary:
                await handle(agent, verb, arg)
                continue
            try:
                if text == "/resume":
                    if not agent.can_resume:
                        print("No interrupted answer in this session.")
                        continue
                    await agent.resume(on_text=output)
                else:
                    await agent.run(text, on_text=output)
                print()
            except (
                ValueError,
                LimitExceeded,
                SessionConflict,
                ModelBusy,
                TimeoutError,
                httpx.HTTPError,
            ) as exc:
                print(f"\nRun failed: {type(exc).__name__}", file=sys.stderr)
                if agent.can_resume:
                    print("Use /resume to answer from completed results, without tools.")


def main():
    p = parser()
    args = p.parse_args()
    if args.defer_tools and not args.mcp_url:
        p.error("--defer-tools requires --mcp-url and an allowlist")
    if bool(args.mcp_url) != bool(args.allow_tool):
        p.error("provide both --mcp-url and --allow-tool")
    try:
        asyncio.run(serve(args))
    except (
        ValueError,
        LookupError,
        OSError,
        LimitExceeded,
        SessionConflict,
        ModelBusy,
        httpx.HTTPError,
    ) as exc:
        p.error(str(exc))
    except sqlite3.Error as exc:
        p.error(f"cannot access local database ({type(exc).__name__})")
    except ModuleNotFoundError as exc:
        if exc.name != "mcp":
            raise
        p.error("MCP is optional; sync with --all-extras to enable the client")
    except ExceptionGroup as exc:
        p.error(f"MCP or task group failed ({type(exc.exceptions[0]).__name__})")
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
