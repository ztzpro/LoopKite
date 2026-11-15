"""Host-selected capabilities, not a global shell or an OS sandbox."""

import asyncio
from decimal import Decimal, localcontext
from operator import add, mul, sub, truediv
from pathlib import Path

from loopkite_core import Tool, fields
from loopkite_core.plugins import Plugin


def arithmetic():
    operations = {"+": add, "-": sub, "*": mul, "/": truediv}
    schema = fields(left="number", right="number", op="string")
    schema["properties"]["op"]["enum"] = list(operations)

    async def calculate(left, right, op):
        with localcontext() as context:
            context.prec = 28
            return str(operations[op](Decimal(str(left)), Decimal(str(right))))

    return Tool(
        "calculate",
        "Perform one decimal arithmetic operation.",
        schema,
        calculate,
        parallel=True,
        delegable=True,
    )


def workspace(root, *, writable=False):
    """Only expose a dedicated, trusted document directory. Never overwrite an existing file."""
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise NotADirectoryError(root)

    def resolve(name):
        if (
            not name
            or Path(name).anchor
            or any(part.startswith(".") or ":" in part for part in Path(name).parts)
        ):
            raise PermissionError
        path = (root / name).resolve()
        if not path.is_relative_to(root) or path.suffix.lower() not in {".md", ".txt", ".csv"}:
            raise PermissionError
        return path

    def read(name):
        with resolve(name).open(encoding="utf-8") as file:
            return file.read(12000)

    async def read_text(name):
        return await asyncio.to_thread(read, name)

    def create(name, text):
        with resolve(name).open("x", encoding="utf-8") as output:
            output.write(text)

    async def create_text(name, text):
        await asyncio.to_thread(create, name, text)
        return "created"

    tools = [
        Tool(
            "read_text",
            "Read a UTF-8 .txt, .md or .csv file.",
            fields(name="string"),
            read_text,
            parallel=True,
        )
    ]
    if writable:
        schema = fields(name="string", text="string")
        schema["properties"]["text"]["maxLength"] = 50000
        tools.append(
            Tool("create_text", "Create a new document.", schema, create_text, approval=True)
        )
    return Plugin("workspace", tuple(tools))
