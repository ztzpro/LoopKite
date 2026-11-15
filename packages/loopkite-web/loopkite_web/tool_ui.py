"""Local operator interactions, kept separate from model prompts and exported telemetry."""

import asyncio
from contextlib import aclosing
from typing import Literal
from uuid import uuid4

from loopkite_tools.profiles import ToolProfile
from pydantic import BaseModel, ConfigDict, Field


class ToolChange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    profile: ToolProfile
    remember: bool = False


class Decision(BaseModel):
    token: str = Field(pattern="^[a-f0-9]{32}$")
    allow: bool = Field(strict=True)


class ApprovalChannel:
    """A private event queue per session; a decision token is single-use and time limited."""

    def __init__(self, pending, destinations):
        self.pending = pending
        self.destinations = destinations
        self.frames = asyncio.Queue()

    async def __call__(self, call):
        token = uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self.pending[token] = future
        self.frames.put_nowait(
            {
                "event": "approval.requested",
                "token": token,
                "tool": call.name,
                "destination": self.destinations.get(call.name, ""),
                "arguments": call.arguments,
            }
        )
        try:
            return await asyncio.wait_for(future, timeout=25)
        except TimeoutError:
            return False
        finally:
            self.pending.pop(token, None)
            self.frames.put_nowait({"event": "approval.closed", "token": token})

    async def stream(self, source):
        async def forward():
            try:
                async with aclosing(source):
                    async for frame in source:
                        self.frames.put_nowait(frame)
            finally:
                self.frames.put_nowait(None)

        task = asyncio.create_task(forward())
        try:
            while (frame := await self.frames.get()) is not None:
                yield frame
            await task
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self.frames = asyncio.Queue()


def choose_paths(kind: Literal["folder", "documents"]):
    # Native chooser runs only after an explicit action on the local console. No uploads.
    from tkinter import Tk, filedialog

    root = Tk()
    try:
        root.withdraw()
        root.attributes("-topmost", True)
        if kind == "folder":
            path = filedialog.askdirectory(parent=root, title="选择工具工作目录", mustexist=True)
            return [path] if path else []
        return list(
            filedialog.askopenfilenames(
                parent=root, title="选择知识库文档", filetypes=[("文档", "*.md *.txt *.pdf")]
            )
        )
    finally:
        root.destroy()
