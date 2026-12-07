"""Local UI adapter. The model has no update tool and cannot choose the download URL."""

import asyncio
from collections.abc import Callable

from fastapi import FastAPI, HTTPException, Request
from loopkite_update import UpdateError, Updates
from pydantic import BaseModel, ConfigDict


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    auto: bool


class Install(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: str


def add_update_routes(app: FastAPI, updates: Updates, occupied: Callable, revision: Callable):
    app.state.update_task = None
    app.state.stop_for_update = None
    app.state.port = 0

    @app.get("/api/update")
    async def status():
        return updates.status()

    @app.post("/api/update/settings")
    async def save(change: Change):
        try:
            updates.set_auto(change.auto)
        except OSError as exc:
            raise HTTPException(422, "无法写入更新偏好。") from exc
        return updates.status()

    @app.post("/api/update/check")
    async def check():
        try:
            return await updates.check()
        except UpdateError as exc:
            raise HTTPException(502, str(exc)) from exc

    async def apply(version):
        try:
            await updates.install(version, port=app.state.port, demo=app.state.demo)
        except UpdateError:
            return
        # Let the response and status poll finish before asking Uvicorn to drain requests.
        await asyncio.sleep(1.2)
        app.state.stop_for_update()

    @app.post("/api/update/install", status_code=202)
    async def install(change: Install, request: Request):
        if request.headers.get("x-loopkite-revision") != revision():
            raise HTTPException(409, "页面已过期，请刷新。")
        if not updates.root or not app.state.stop_for_update:
            raise HTTPException(409, "请使用 Windows 发行版安装更新。")
        if (
            occupied()
            or updates.busy
            or (app.state.update_task and not app.state.update_task.done())
        ):
            raise HTTPException(409, "请等待当前任务完成，再重试。")
        if not updates.available or change.version != updates.release.version:
            raise HTTPException(409, "请先重新检查更新。")
        app.state.update_task = asyncio.create_task(apply(change.version))
        return {"accepted": True}
