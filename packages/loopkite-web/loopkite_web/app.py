"""One local user, bounded in-memory sessions, no upload or shell endpoints."""

import asyncio
import json
from collections import OrderedDict
from contextlib import aclosing
from pathlib import Path
from typing import Literal
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from loopkite_ai import DemoModel, Message, ModelBusy, ProtocolError
from loopkite_core import Agent, LimitExceeded
from loopkite_core.plugins import Plugin, compose
from loopkite_core.tasks import workers
from loopkite_eval import report
from loopkite_tools import arithmetic
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .settings import ModelSettings, initial_model

STATIC = Path(__file__).with_name("static")


class RunStream(StreamingResponse):
    """Release a session even if sending the response headers or the first frame fails."""

    def __init__(self, stream, release):
        super().__init__(stream, media_type="text/event-stream")
        self.release = release

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            try:
                await self.body_iterator.aclose()
            finally:
                self.release()


class Control(BaseModel):
    session: str = Field(pattern="^[a-f0-9]{32}$")
    run_id: str = Field(pattern="^[a-f0-9]{32}$")
    action: Literal["steer", "follow_up", "cancel"]
    text: str = Field(default="", max_length=16000)


class Prompt(BaseModel):
    text: str = Field(min_length=1, max_length=16000)
    session: str | None = Field(default=None, pattern="^[a-f0-9]{32}$")


def create_app(
    model=None, *, plugins=(), demo=False, context=None, worker_count=0, settings_path=None
):
    app = FastAPI(title="LoopKite", docs_url=None, redoc_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]"])
    base = [Plugin("basic", (arithmetic(),)), *plugins]
    if demo and model is None:
        model = DemoModel()
    fixed = model is not None
    settings = ModelSettings(demo=demo)
    if not fixed:
        settings, model = initial_model(settings_path)
    revision = uuid4().hex

    def options(current):
        opts = compose(base)
        if not worker_count:
            return opts
        child_tools = [t for t in opts["tools"] if t.delegable and not t.approval]
        pool = workers(
            current,
            tools=child_tools,
            instructions=opts["system"],
            context=context,
            concurrency=worker_count,
        )
        return compose([*base, pool])

    opts = options(model)
    active = {}
    sessions = OrderedDict()

    @app.middleware("http")
    async def local_requests(request: Request, call_next):
        if request.method != "GET" and request.headers.get("x-loopkite") != "1":
            return JSONResponse({"detail": "missing local client header"}, status_code=403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/")
    async def home():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/api/info")
    async def info():
        return {
            "demo": settings.demo,
            "configured": model is not None,
            "editable": not fixed,
            "name": settings.name,
            "base_url": settings.base_url,
            "has_key": bool(settings.key),
            "remember": settings.remember,
            "revision": revision,
            "tools": [tool.name for tool in opts["tools"]],
        }

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError):
        if request.url.path.startswith("/api/model"):
            # FastAPI's default validation response may echo the input, including credentials.
            return JSONResponse({"detail": "请检查模型设置的格式。"}, status_code=422)
        return await request_validation_exception_handler(request, exc)

    def check_revision(request):
        if request.headers.get("x-loopkite-revision", revision) != revision:
            raise HTTPException(409, "model_changed")

    def candidate(config, request):
        if fixed:
            raise HTTPException(403, "启动时已固定模型。")
        check_revision(request)
        try:
            return config.resolve(settings)
        except ValueError:
            raise HTTPException(
                422, "请检查模型名称、服务地址和密钥。非本机地址必须使用 HTTPS。"
            ) from None

    @app.post("/api/model/test")
    async def test_connection(config: ModelSettings, request: Request):
        selected = candidate(config, request)
        try:
            async with asyncio.timeout(15):
                await selected.complete([Message("user", "Reply with OK.")])
        except httpx.HTTPStatusError as exc:
            raise HTTPException(
                502, f"模型服务返回 HTTP {exc.response.status_code}，请检查配置。"
            ) from None
        except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, ModelBusy, ProtocolError):
            raise HTTPException(502, "连接失败，请检查服务地址、模型名称和密钥。") from None
        return {"ok": True}

    @app.post("/api/model")
    async def change_model(config: ModelSettings, request: Request):
        nonlocal model, settings, opts, revision
        if active:
            raise HTTPException(409, "请等当前任务结束后再切换模型。")
        selected = candidate(config, request)
        if config.demo:
            config = ModelSettings(demo=True)
        elif settings_path:
            try:
                if config.remember:
                    config.save(settings_path)
                elif settings.remember:
                    settings_path.unlink(missing_ok=True)
            except OSError:
                raise HTTPException(500, "无法更新本机设置，请检查目录权限。") from None
        # Worker tools capture the model. Never send previous conversations to a new endpoint.
        opts = options(selected)
        model, settings, revision = selected, config, uuid4().hex
        sessions.clear()
        return await info()

    @app.post("/api/control")
    async def control(cmd: Control):
        if active.get(cmd.session) != cmd.run_id:
            raise HTTPException(409, "not the current run")
        agent = sessions[cmd.session]
        try:
            if cmd.action == "cancel":
                if not agent.cancel():
                    raise HTTPException(409, "run ended")
            elif cmd.action == "steer":
                agent.steer(cmd.text)
            else:
                agent.follow_up(cmd.text)
        except LimitExceeded as exc:
            raise HTTPException(429, "pending message queue full") from exc
        except RuntimeError as exc:
            raise HTTPException(409, "run ended") from exc
        except ValueError as exc:
            raise HTTPException(422, "nonempty input required") from exc
        return {"accepted": True}

    @app.post("/api/run")
    async def run(prompt: Prompt, request: Request):
        if not prompt.text.strip():
            raise HTTPException(422, "empty task")
        if model is None:
            raise HTTPException(409, "model_not_configured")
        check_revision(request)
        key = prompt.session or uuid4().hex
        if key in active:
            raise HTTPException(409, "session busy")
        if prompt.session and key not in sessions:
            raise HTTPException(404, "session expired")
        if len(active) >= 4:
            raise HTTPException(429, "too many active tasks")
        if key not in sessions:
            if len(sessions) >= 32:
                del sessions[next(k for k in sessions if k not in active)]
            sessions[key] = Agent(model, context=context, **opts)
        sessions.move_to_end(key)
        agent = sessions[key]
        active[key] = None

        async def stream():
            events = []
            yield _sse({"event": "session", "id": key})
            try:
                async with aclosing(agent.stream(prompt.text)) as frames:
                    async for frame in frames:
                        if frame["event"] == "run.started" and not frame["parent_id"]:
                            active[key] = frame["run_id"]
                        if frame["event"] not in {"delta", "answer"}:
                            events.append(frame)
                        yield _sse(frame)
            except asyncio.CancelledError:
                # A cancelled producer is a normal stop. Disconnect cancellation belongs
                # to the response itself and must still propagate to the ASGI host.
                if asyncio.current_task().cancelling():
                    raise
            except Exception as exc:  # noqa: BLE001 - only expose error types over HTTP
                yield _sse({"event": "error", "type": type(exc).__name__})
            yield _sse({"event": "report", "metrics": report(events)})

        return RunStream(stream(), lambda: active.pop(key, None))

    return app


def _sse(event):
    return "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
