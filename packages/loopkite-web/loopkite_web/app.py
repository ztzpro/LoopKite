"""One local user, bounded in-memory sessions, no upload or shell endpoints."""

import json
from collections import OrderedDict
from contextlib import aclosing
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from loopkite_core import Agent
from loopkite_core.plugins import Plugin, compose
from loopkite_core.tasks import workers
from loopkite_eval import report
from loopkite_tools import arithmetic
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

STATIC = Path(__file__).with_name("static")


class Prompt(BaseModel):
    text: str = Field(min_length=1, max_length=16000)
    session: str | None = Field(default=None, pattern="^[a-f0-9]{32}$")


def create_app(model, *, plugins=(), demo=False, context=None, worker_count=0):
    app = FastAPI(title="LoopKite", docs_url=None, redoc_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]"])
    base = [Plugin("basic", (arithmetic(),)), *plugins]
    opts = compose(base)
    if worker_count:
        child_tools = [t for t in opts["tools"] if not t.approval]
        pool = workers(
            model,
            tools=child_tools,
            instructions=opts["system"],
            context=context,
            concurrency=worker_count,
        )
        opts = compose([*base, pool])
    active = set()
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
        return {"demo": demo, "tools": [tool.name for tool in opts["tools"]]}

    @app.post("/api/run")
    async def run(prompt: Prompt):
        if not prompt.text.strip():
            raise HTTPException(422, "empty task")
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
        active.add(key)

        async def stream():
            events = []
            try:
                yield _sse({"event": "session", "id": key})
                try:
                    async with aclosing(agent.stream(prompt.text)) as frames:
                        async for frame in frames:
                            if frame["event"] not in {"delta", "answer"}:
                                events.append(frame)
                            yield _sse(frame)
                except Exception as exc:  # noqa: BLE001 - only expose error types over HTTP
                    yield _sse({"event": "error", "type": type(exc).__name__})
                yield _sse({"event": "report", "metrics": report(events)})
            finally:
                active.discard(key)

        return StreamingResponse(stream(), media_type="text/event-stream")

    return app


def _sse(event):
    return "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
