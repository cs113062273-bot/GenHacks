"""reflow.v1 HTTP API on 127.0.0.1:8787.

Every error body is {"message": "..."}; responses are never cached.
"""

from __future__ import annotations

import asyncio
import re
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import runner
from .config import MAX_ORDERS, REPO, VERSION
from .jobs import Manager
from .projection import ProjectionError, project
from .wire import POLICIES, WireError, check, parse_json, validate_request

ID = re.compile(r"^[a-zA-Z0-9_-]{1,80}$")
NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def reply(data: dict, status: int = 200, schema: str | None = None) -> JSONResponse:
    if schema:
        check(schema, data)
    return JSONResponse(data, status_code=status, headers=NO_STORE, media_type="application/json")


def fail(status: int, message: str) -> JSONResponse:
    return reply({"message": message}, status, "error")


class Health:
    """Readiness without blocking the event loop.

    The first check runs in a worker thread and is awaited; later checks refresh in the
    background at most every 5 s and the last known state is answered immediately.
    """

    def __init__(self):
        self.at = 0.0
        self.state: tuple[bool, str] | None = None
        self._lock = threading.Lock()
        self._busy = False

    def _refresh(self) -> tuple[bool, str]:
        try:
            state = runner.health()
        finally:
            with self._lock:
                self._busy = False
        self.state, self.at = state, time.monotonic()
        return state

    async def get(self) -> tuple[bool, str]:
        if self.state is None:
            return await asyncio.to_thread(self._refresh)
        if time.monotonic() - self.at > 5:
            with self._lock:
                start = not self._busy
                self._busy = True
            if start:
                threading.Thread(target=self._refresh, daemon=True, name="health").start()
        return self.state


def create_app(manager: Manager | None = None, dist: Path | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        yield
        runner.kill_children()

    app = FastAPI(title="Reflow local runner", version="1.0.0", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.manager = manager or Manager()
    health = Health()

    @app.exception_handler(RequestValidationError)
    async def _invalid(request, exc):
        return fail(422, "Invalid request.")

    @app.exception_handler(StarletteHTTPException)
    async def _http(request, exc):
        msg = {404: "Not found.", 405: "Method not allowed."}.get(exc.status_code, str(exc.detail))
        return fail(exc.status_code, msg)

    @app.exception_handler(Exception)
    async def _crash(request, exc):
        return fail(500, f"Unexpected server error: {type(exc).__name__}.")

    @app.get("/api/v1/health")
    async def get_health():
        ready, message = await health.get()
        active = app.state.manager.busy()
        if ready and active:
            job = app.state.manager.get(active)
            message = f"Runner ready, busy with {active}: {job['message'] if job else 'starting'}"
        return reply({"version": VERSION, "ready": ready, "message": message}, schema="health")

    @app.get("/api/v1/capabilities")
    async def get_capabilities():
        # Clients show the fast check only when it is listed here; an older runner answers 404.
        return reply({"version": VERSION, "policies": POLICIES, "tunedPair": True}, schema="capabilities")

    @app.post("/api/v1/runs")
    async def post_run(request: Request):
        ctype = request.headers.get("content-type", "")
        if "application/json" not in ctype:
            return fail(422, "Send the request as application/json.")
        try:
            body = validate_request(parse_json(await request.body()))
        except WireError as e:
            return fail(422, str(e))
        ready, message = await health.get()
        if not ready:
            return fail(503, message)
        if app.state.manager.busy():
            return fail(409, f"Run {app.state.manager.busy()} is still in progress. Cancel it or wait for it to finish.")
        # The exact order count comes from the projection itself, off the event loop; the job reuses it.
        try:
            first = await asyncio.to_thread(project, body)
        except ProjectionError as e:
            return fail(422, f"The simulator could not project this workload: {str(e)[-300:]}")
        if len(first.schedule) > MAX_ORDERS:
            return fail(422, f"This workload generates {len(first.schedule)} orders; the local testbed accepts at most {MAX_ORDERS} per arm.")
        # A client that gave up while the first projection ran never sees a job ID, so nothing is started for it.
        # This narrows the window but is not idempotency: a disconnect right after this check still submits.
        if await request.is_disconnected():
            return fail(409, "The client disconnected before the run was accepted; no run was started.")
        try:
            job = app.state.manager.submit(body, first)
        except RuntimeError as e:
            return fail(409, f"Run {e} is still in progress. Cancel it or wait for it to finish.")
        return reply(job, 202, "job")

    def _id(jid: str):
        if not ID.match(jid):
            return fail(404, "Unknown run ID.")
        return None

    @app.get("/api/v1/runs/{jid}")
    async def get_run(jid: str):
        if (bad := _id(jid)) is not None:
            return bad
        job = app.state.manager.get(jid)
        if job is None:
            return fail(404, f"Unknown run ID {jid}.")
        return reply(job, schema="job")

    @app.post("/api/v1/runs/{jid}/cancel")
    async def cancel_run(jid: str, request: Request):
        if (bad := _id(jid)) is not None:
            return bad
        if await request.body():
            return fail(422, "Cancel takes no body.")
        job = app.state.manager.cancel(jid)
        if job is None:
            return fail(404, f"Unknown run ID {jid}.")
        return reply(job, schema="job")

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    async def api_missing(rest: str):
        return fail(404, "Unknown API path.")

    dist = dist or (REPO / "dist")
    if dist.exists():
        @app.get("/{path:path}")
        async def spa(path: str):
            f = (dist / path).resolve()
            if path and f.is_file() and dist.resolve() in f.parents:
                return FileResponse(f)
            return FileResponse(dist / "index.html", headers=NO_STORE)

    return app
