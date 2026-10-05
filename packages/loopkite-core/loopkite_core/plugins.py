"""Explicit composition. No scanning or importing untrusted workspace code."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from importlib.metadata import entry_points

from .registry import Tool, fields


@dataclass(frozen=True)
class Skill:
    name: str
    summary: str
    read: Callable[[], str]


@dataclass(frozen=True)
class Plugin:
    name: str
    tools: tuple[Tool, ...] = ()
    skills: tuple[Skill, ...] = ()
    instructions: str = ""


def installed(name: str, **config) -> Plugin:
    """Load exactly one explicitly selected, trusted distribution entry point."""
    candidates = list(entry_points(group="loopkite.plugins", name=name))
    if len(candidates) != 1:
        raise LookupError(f"expected one installed plugin: {name}")
    return candidates[0].load()(**config)


def compose(plugins: Iterable[Plugin]):
    names, skills, tools, instructions = set(), {}, [], []
    for plugin in plugins:
        if plugin.name in names:
            raise ValueError(f"duplicate plugin {plugin.name}")
        names.add(plugin.name)
        tools.extend(plugin.tools)
        if plugin.instructions:
            instructions.append(plugin.instructions)
        for skill in plugin.skills:
            if skill.name in skills:
                raise ValueError(f"duplicate skill {skill.name}")
            skills[skill.name] = skill
    if skills:

        async def load_skill(name):
            return skills[name].read()

        catalog = "\n".join(f"{s.name}: {s.summary}" for s in skills.values())
        schema = fields(name="string")
        schema["properties"]["name"]["enum"] = list(skills)
        tools.append(
            Tool("load_skill", "Load instructions on demand:\n" + catalog, schema, load_skill)
        )
    return {"system": "\n\n".join(instructions), "tools": tools}
