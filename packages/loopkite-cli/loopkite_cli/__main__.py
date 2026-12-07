import argparse
import asyncio
import json
import sqlite3
import sys
from contextlib import nullcontext
from importlib.metadata import version
from pathlib import Path

import httpx
from loopkite_ai import ModelBusy
from loopkite_ai.config import configured
from loopkite_core import Agent, ContextPolicy, LimitExceeded, Limits, SessionConflict, Store
from loopkite_rag import KnowledgeBase
from loopkite_tools.management import ToolManager
from loopkite_tools.paths import app_directory, data_directory
from loopkite_tools.profiles import add_arguments, from_arguments
from loopkite_update import UpdateError, Updates, report_ready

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
    p.add_argument("--no-update-check", action="store_true")
    p.add_argument("--demo", action="store_true", help="echo text or execute /tool NAME JSON")
    p.add_argument("--store", type=Path, help="opt in to plaintext session storage")
    p.add_argument("--session", default="main")
    p.add_argument("--trace", type=Path, help="append content-free runtime events as JSONL")
    p.add_argument(
        "--retries", type=int, default=0, help="shared retry budget for explicit busy responses"
    )
    p.add_argument("--deadline", type=float, help="total task limit in seconds")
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
    add_arguments(p)
    p.add_argument(
        "--list-tools", action="store_true", help="show active tools and parameters, then exit"
    )
    p.add_argument(
        "--save-tools", action="store_true", help="save the validated tool profile, then exit"
    )
    return p


async def approve(call):
    if not sys.stdin.isatty():
        return False
    details = json.dumps(call.arguments, ensure_ascii=True)
    decision = await asyncio.to_thread(input, f"Approve {call.name} {details}? [y/N] ")
    return decision.strip().lower() == "y"


async def serve(args):
    profile = from_arguments(args)
    if not args.session.strip():
        raise ValueError("session name cannot be empty")
    context = ContextPolicy(
        window_tokens=args.context_tokens,
        reserve_tokens=args.reserve_tokens,
        memory_limit=args.memory_limit,
        result_cache_chars=args.result_cache_chars,
    )
    model = configured(demo=True) if args.demo else InteractiveModel()
    if args.prompt is not None and (args.list_tools or args.save_tools):
        raise ValueError("tool management does not accept a task")
    if args.prompt is not None and isinstance(model, InteractiveModel):
        # A positional prompt is already a send. Fail before opening stores or connecting MCP.
        model.resolve()
    if args.save_tools and args.index:
        raise ValueError("--index is scoped to this invocation and cannot be saved")
    manager = ToolManager(profile, KnowledgeBase, index=args.index)
    await manager.load_servers(tolerate_failure=not (args.mcp_url or args.save_tools))
    if manager.failures:
        print("MCP unavailable: " + ", ".join(manager.failures), file=sys.stderr)
    options = manager.bind(model, context)
    if args.save_tools:
        profile.save(args.tools_config)
        print(f"Saved: {args.tools_config}")
    if args.list_tools:
        print(json.dumps(manager.catalog, indent=2, ensure_ascii=False))
    if args.list_tools or args.save_tools:
        return
    store = Store(args.store, profile.plugin or "general") if args.store else None
    branch = args.session
    with args.trace.open("a", encoding="utf-8") if args.trace else nullcontext() as trace:

        def observe(event):
            if trace:
                print(json.dumps(event), file=trace, flush=True)

        def build(current):
            return Agent(
                model,
                store=store,
                context=context,
                limits=Limits(retries=args.retries, run_seconds=args.deadline),
                branch=branch,
                approve=approve,
                observe=observe,
                **current,
            )

        def output(chunk):
            print(chunk, end="", flush=True)

        agent = build(options)
        report_ready(app_directory(), version("loopkite-cli"))
        if args.prompt is not None:
            print(await agent.run(args.prompt))
            return
        print(
            "LoopKite · /tools [NAME|reload]  /resume  /compact [N]  /summary  /fork NAME  /switch NAME  /quit"
        )
        print(
            "Notes · /remember [--local] [--pin] [--ttl SECONDS] LABEL TEXT  /memory [QUERY]  /forget [--local] LABEL"
        )
        updates = None
        if app_directory():
            updates = Updates(version("loopkite-cli"), data_directory(), app_directory())
            if not args.demo and not args.no_update_check:
                updates.background = asyncio.create_task(updates.startup())
        while True:
            try:
                text = (await asyncio.to_thread(input, f"{branch} › ")).strip()
            except EOFError:
                return
            if text == "/quit":
                return
            if not text:
                continue
            if text == "/update":
                if not updates:
                    print("源码模式请使用 loopkite update check。")
                    continue
                try:
                    await updates.check()
                    if updates.available:
                        print(
                            f"发现新版本 {updates.release.version}。请退出后运行 loopkite update install。"
                        )
                    else:
                        print("当前已是最新版本。")
                except UpdateError as exc:
                    print(exc, file=sys.stderr)
                continue
            if text == "/tools":
                print(*(t["name"] for t in manager.catalog), sep="\n")
                continue
            if text == "/tools reload":
                if agent.can_resume:
                    print("Use /resume before reloading tools.")
                    continue
                try:
                    updated = from_arguments(args)
                    if store and updated.plugin != profile.plugin:
                        print("Restart to switch the domain of a stored session.")
                        continue
                    candidate = ToolManager(updated, KnowledgeBase, index=args.index)
                    await candidate.load_servers()
                    selected = candidate.bind(model, context)
                    new_agent = build(selected)
                except Exception as exc:  # noqa: BLE001 - isolate optional plugin failures
                    print(f"Cannot reload tools: {type(exc).__name__}. Previous tools unchanged.")
                    continue
                manager, options, agent, profile = candidate, selected, new_agent, updated
                print("Tools reloaded. In-memory conversation reset.")
                continue
            if text.startswith("/tools "):
                name = text[7:].strip()
                item = next((t for t in manager.catalog if t["name"] == name), None)
                print(json.dumps(item, indent=2, ensure_ascii=False) if item else "Unknown tool.")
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
                agent = build(options)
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


async def update_command():
    p = argparse.ArgumentParser(prog="loopkite update")
    p.add_argument("action", choices=["status", "check", "install", "auto-on", "auto-off"])
    p.add_argument("--yes", action="store_true", help="confirm installing the checked release")
    args = p.parse_args(sys.argv[2:])
    updates = Updates(version("loopkite-cli"), data_directory(), app_directory())
    try:
        if args.action.startswith("auto-"):
            updates.set_auto(args.action == "auto-on")
        if args.action in {"check", "install"}:
            await updates.check()
        print(json.dumps(updates.status(), ensure_ascii=False, indent=2))
        if args.action == "install" and updates.available:
            if not updates.root:
                p.error("源码模式请通过源码更新。")
            target = updates.release.version
            if not args.yes and (
                not sys.stdin.isatty() or input(f"安装 {target} 并重启？[y/N] ").lower() != "y"
            ):
                return
            await updates.install(
                target, progress=lambda n: print(f"\r下载更新包 {n}%", end="", flush=True)
            )
    except (UpdateError, OSError) as exc:
        p.error(str(exc))


def main():
    if sys.argv[1:2] == ["update"] and len(sys.argv) > 2:
        asyncio.run(update_command())
        return
    p = parser()
    args = p.parse_args()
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
        p.error("MCP requires the loopkite-core[mcp] extra")
    except ExceptionGroup as exc:
        p.error(f"MCP or task group failed ({type(exc.exceptions[0]).__name__})")
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
