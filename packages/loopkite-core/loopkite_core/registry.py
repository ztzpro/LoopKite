"""Capabilities are opt-in. Discovery is not authorization."""

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass

from jsonschema import Draft202012Validator
from loopkite_ai import Call


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict
    execute: Callable[..., Awaitable[object]]
    approval: bool = False
    deferred: bool = False
    parallel: bool = False  # Only independent, read-only calls may opt in.
    delegable: bool = False  # Client auto-assembly requires explicit opt-in.

    def schema(self):
        return {
            "name": self.name,
            "description": self.description,
            "parameters": deepcopy(self.parameters),
        }


def fields(**properties):
    return {
        "type": "object",
        "required": list(properties),
        "additionalProperties": False,
        "properties": {name: {"type": kind} for name, kind in properties.items()},
    }


def terms(text):
    return set(re.findall(r"[a-z0-9]+|[\u3400-\u9fff]", text.lower()))


@dataclass(frozen=True, slots=True)
class ToolOutcome:
    status: str
    text: str

    @property
    def ok(self):
        return self.status == "ok"


class Registry:
    def __init__(self, tools=(), *, rank_tools=None):
        self.rank_tools = rank_tools
        self.entries = {}
        self.validators = {}
        for tool in tools:
            self.register(tool)

    def register(self, tool: Tool):
        if tool.deferred and tool.name == "search_tools":
            raise ValueError("search_tools is reserved")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", tool.name) or tool.name in self.entries:
            raise ValueError(f"invalid or duplicate tool: {tool.name}")
        Draft202012Validator.check_schema(tool.parameters)
        self.validators[tool.name] = Draft202012Validator(tool.parameters)
        self.entries[tool.name] = tool

    def discover(self, query, limit=5):
        words = terms(query)
        ranked = []
        for tool in self.entries.values():
            if tool.deferred:
                score = len(words & terms(tool.description)) + 3 * len(words & terms(tool.name))
                if score:
                    ranked.append((-score, tool.name))
        return [name for _, name in sorted(ranked)[:limit]]

    def for_run(self):
        registry = Registry()
        registry.entries = self.entries.copy()
        registry.validators = self.validators.copy()
        visible = {t.name for t in self.entries.values() if not t.deferred}
        if len(visible) != len(self.entries):

            async def search(query):
                if self.rank_tools is None:
                    matches = registry.discover(query)
                else:
                    # An index may be stale. It may only suggest names in this run's snapshot.
                    candidates = await self.rank_tools(query, 5)
                    matches = [
                        n
                        for n in dict.fromkeys(candidates)
                        if n in registry.entries and registry.entries[n].deferred
                    ][:5]
                visible.update(matches)
                return matches

            registry.register(
                Tool(
                    "search_tools",
                    "Find and enable matching tools for the next request in this run.",
                    fields(query="string"),
                    search,
                )
            )
            visible.add("search_tools")
        return registry, visible

    async def invoke(self, call: Call, offered, approve, timeout):
        """Compatibility interface for callers that only need a success flag."""
        outcome = await self.dispatch(call, offered, approve, timeout)
        return outcome.ok, outcome.text

    async def dispatch(
        self, call: Call, offered, approve, timeout, *, before_tool=None
    ) -> ToolOutcome:
        if call.name not in offered or call.name not in self.entries:
            return ToolOutcome("unavailable", "tool not available")
        tool = self.entries[call.name]
        args = deepcopy(call.arguments)
        if not isinstance(args, dict) or not self.validators[call.name].is_valid(args):
            return ToolOutcome("invalid", "invalid arguments")
        try:
            async with asyncio.timeout(timeout):
                # A policy hook may deny even read-only tools. It never replaces approval.
                request = Call(call.id, call.name, args)
                if before_tool is not None and await before_tool(deepcopy(request)) is not True:
                    return ToolOutcome("blocked", "blocked by policy")
                if tool.approval and (
                    approve is None or await approve(deepcopy(request)) is not True
                ):
                    return ToolOutcome("denied", "permission denied")
                # Synchronous observers/approval callbacks can request cancellation without
                # suspending. Deliver it before entering the potentially mutating operation.
                await asyncio.sleep(0)
                value = await tool.execute(**args)
                text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
                return ToolOutcome("ok", text)
        except TimeoutError:
            return ToolOutcome("timeout", "tool timeout")
        except Exception as exc:  # noqa: BLE001 - isolate untrusted plugin failures
            return ToolOutcome("error", f"tool failed: {type(exc).__name__}")
