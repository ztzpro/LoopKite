"""One local user, bounded in-memory sessions, no upload or shell endpoints."""

import asyncio
import json
from collections import OrderedDict
from contextlib import aclosing, asynccontextmanager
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
from loopkite_eval import report
from loopkite_rag import KnowledgeBase
from loopkite_tools.library import check_paths
from loopkite_tools.management import ToolManager, discover_server
from loopkite_tools.profiles import Server, ToolProfile, installed_plugins
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .settings import ModelSettings, initial_model
from .tool_ui import ApprovalChannel, Decision, ToolChange, choose_paths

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
    model=None,
    *,
    plugins=(),
    demo=False,
    context=None,
    worker_count=None,
    settings_path=None,
    tool_profile=None,
    tools_path=None,
    index=None,
    tool_warning="",
    updates=None,
    check_on_start=True,
):
    if demo and model is None:
        model = DemoModel()
    fixed = model is not None
    settings = ModelSettings(demo=demo)
    if not fixed:
        settings, model = initial_model(settings_path)
    revision = uuid4().hex
    plugins = tuple(plugins)
    if tool_profile is None:
        tool_profile = (
            ToolProfile.load(tools_path)
            if tools_path
            else ToolProfile(workers=worker_count != 0, concurrency=worker_count or 3)
        )
    manager = ToolManager(tool_profile, KnowledgeBase, plugins=plugins, index=index)
    opts = manager.bind(model, context)
    active = {}
    sessions = OrderedDict()
    pending = {}
    picker = asyncio.Lock()
    applying = False

    @asynccontextmanager
    async def lifespan(_app):
        nonlocal opts, tool_warning
        if manager.profile.servers:
            await manager.load_servers(tolerate_failure=True)
            try:
                opts = manager.bind(model, context)
            except ValueError:
                manager.remote.clear()
                opts = manager.bind(model, context)
                tool_warning = "MCP 工具命名冲突，已停用远程工具。"
        check_task = asyncio.create_task(updates.startup()) if updates and check_on_start else None
        try:
            yield
        finally:
            if check_task:
                check_task.cancel()
                await asyncio.gather(check_task, return_exceptions=True)
            if updates and _app.state.update_task:
                await _app.state.update_task

    app = FastAPI(title="LoopKite", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]"])

    if updates:
        from .updates import add_update_routes

        app.state.demo = demo
        add_update_routes(
            app, updates, lambda: bool(active) or applying or picker.locked(), lambda: revision
        )

    @app.middleware("http")
    async def local_requests(request: Request, call_next):
        if request.method != "GET" and request.headers.get("x-loopkite") != "1":
            return JSONResponse({"detail": "missing local client header"}, status_code=403)
        if updates and request.method != "GET" and updates.phase in {"downloading", "restarting"}:
            return JSONResponse({"detail": "更新中，暂不接收新任务。"}, status_code=409)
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
            "tools": [tool["name"] for tool in manager.catalog],
            "catalog": manager.catalog,
            "tool_warning": tool_warning
            or ("连接失败：" + "、".join(manager.failures) if manager.failures else ""),
        }

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError):
        if request.url.path.startswith("/api/tools"):
            return JSONResponse(
                {"detail": "请检查路径、并发数、服务地址和工具白名单。"}, status_code=422
            )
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
        if active or applying:
            raise HTTPException(409, "请等当前任务或工具更新结束后再切换模型。")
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
        opts = manager.bind(selected, context)
        model, settings, revision = selected, config, uuid4().hex
        sessions.clear()
        return await info()

    @app.get("/api/tools")
    async def tools(request: Request):
        check_revision(request)
        return {
            "profile": manager.profile.model_dump(),
            "plugins": installed_plugins(),
            "sources": manager.sources,
            "persistent": tools_path is not None and index is None,
            "indexed": index is not None,
            "failures": manager.failures,
        }

    @app.post("/api/tools/pick/{kind}")
    async def pick(kind: Literal["folder", "documents"], request: Request):
        check_revision(request)
        if picker.locked():
            raise HTTPException(409, "本机已有选择窗口。")
        try:
            async with picker:
                return {"paths": await asyncio.to_thread(choose_paths, kind)}
        except Exception as exc:
            raise HTTPException(422, "本机无法打开选择窗口，请手动输入绝对路径。") from exc

    @app.post("/api/tools/discover")
    async def discover(server: Server, request: Request):
        check_revision(request)
        try:
            listing = await discover_server(server)
            return {"tools": list(listing.values())}
        except Exception as exc:
            raise HTTPException(502, "无法发现工具，请检查 MCP 地址、服务状态和工具名称。") from exc

    @app.post("/api/tools")
    async def update_tools(change: ToolChange, request: Request):
        nonlocal manager, opts, revision, applying, tool_warning
        check_revision(request)
        if active or applying:
            raise HTTPException(409, "请等当前任务或工具更新结束后再应用。")
        if change.remember and (tools_path is None or index is not None):
            raise HTTPException(422, "当前运行环境不支持持久化。")
        selected = change.profile
        if index and (
            selected.documents != manager.profile.documents
            or selected.plugin != manager.profile.plugin
        ):
            raise HTTPException(422, "已通过 --index 挂载的资料请在启动时管理。")
        applying = True
        try:
            check_paths([Path(p) for p in selected.documents], config=tools_path, index=index)
            # An attached SQLite index was ingested at launch. Do not re-write it on a toggle.
            profile = selected.model_copy(update={"documents": []}) if index else selected
            candidate = await asyncio.to_thread(
                ToolManager, profile, KnowledgeBase, plugins=plugins, index=index
            )
            candidate.profile = selected
            await candidate.load_servers()
            options = candidate.bind(model, context)
            if change.remember:
                selected.save(tools_path)
        except (OSError, LookupError, ValueError, TypeError) as exc:
            raise HTTPException(
                422, "工具配置未生效，请检查目录、文档、插件及 MCP 白名单。"
            ) from exc
        except Exception as exc:
            raise HTTPException(422, "工具加载失败，已保留原配置。") from exc
        finally:
            applying = False
        manager, opts, revision = candidate, options, uuid4().hex
        tool_warning = ""
        sessions.clear()
        return await info()

    @app.post("/api/approval")
    async def approval(decision: Decision):
        future = pending.get(decision.token)
        if not future or future.done():
            raise HTTPException(409, "审批已结束。")
        future.set_result(decision.allow)
        return {"accepted": True}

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
        if applying or (updates and app.state.update_task and not app.state.update_task.done()):
            raise HTTPException(409, "更新中，请稍后重试。")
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
            gate = ApprovalChannel(pending, manager.destinations)
            sessions[key] = Agent(model, context=context, approve=gate, **opts)
        sessions.move_to_end(key)
        agent = sessions[key]
        active[key] = None

        async def stream():
            events = []
            yield _sse({"event": "session", "id": key})
            try:
                stream_frames = agent.stream(prompt.text)
                if any(t.approval for t in opts["tools"]):
                    stream_frames = agent.approve.stream(stream_frames)
                async with aclosing(stream_frames) as frames:
                    async for frame in frames:
                        if frame["event"] == "run.started" and not frame["parent_id"]:
                            active[key] = frame["run_id"]
                        if frame["event"] not in {
                            "delta",
                            "answer",
                            "approval.requested",
                            "approval.closed",
                        }:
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
