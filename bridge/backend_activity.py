"""Work in progress in this backend, so a restart waits for it."""

from __future__ import annotations

import asyncio
import collections
import contextlib
import json
import os
import secrets
import stat
import time
import weakref
from pathlib import Path

from aiohttp import web

BACKEND_RESTART_ROUTE = "/telemetry/backend-restart"


class BackendActivity:
    def __init__(self):
        self.operations = collections.Counter()
        self.drain_token = None
        self.drain_until = 0.0
        self.websockets = weakref.WeakSet()
        self.shutting_down = False

    @property
    def draining(self):
        return self.drain_token is not None and time.monotonic() < self.drain_until

    async def prepare_websocket(self, request: web.Request, ws: web.WebSocketResponse) -> bool:
        if self.shutting_down:
            raise web.HTTPServiceUnavailable()
        await ws.prepare(request)
        if self.shutting_down:
            # The upgrade may have yielded while shutdown took its socket snapshot.
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(ws.close(code=1001), timeout=3)
            return False
        self.websockets.add(ws)
        return True

    @contextlib.contextmanager
    def track(self, operation):
        self.operations[operation] += 1
        try:
            yield
        finally:
            self.operations[operation] -= 1
            if not self.operations[operation]:
                del self.operations[operation]


BACKEND_ACTIVITY_KEY = web.AppKey("backend_activity", BackendActivity)
COCKPIT_OPERATIONS = frozenset({"send", "batch send", "exit", "permission restart", "reboot"})


async def backend_operation(request: web.Request) -> web.WebSocketResponse:
    operation = request.query.get("kind")
    if operation not in COCKPIT_OPERATIONS:
        raise web.HTTPBadRequest()
    activity = request.app[BACKEND_ACTIVITY_KEY]
    if activity.draining:
        raise web.HTTPServiceUnavailable()
    # Reserve before the upgrade can yield. Closing the socket, including an
    # abandoned window, releases the reservation.
    with activity.track(operation):
        ws = web.WebSocketResponse(heartbeat=15, max_msg_size=1024)
        if not await activity.prepare_websocket(request, ws):
            return ws
        await ws.send_str("ready")
        async for _ in ws:
            pass
    return ws


async def close_backend_websockets(app: web.Application) -> None:
    activity = app[BACKEND_ACTIVITY_KEY]
    activity.shutting_down = True
    sockets = list(activity.websockets)
    await asyncio.gather(*(asyncio.wait_for(ws.close(code=1001), timeout=3) for ws in sockets),
                         return_exceptions=True)


async def backend_restart_guard(request: web.Request) -> web.Response:
    try:
        payload = await request.json()
    except ValueError:
        raise web.HTTPBadRequest() from None
    if not isinstance(payload, dict) or payload.get("boot") != BACKEND_BOOT_ID:
        raise web.HTTPConflict()
    activity = request.app[BACKEND_ACTIVITY_KEY]
    action = payload.get("action")
    if action in ("confirm", "release"):
        if not activity.drain_token or payload.get("token") != activity.drain_token:
            raise web.HTTPConflict()
        if action == "confirm":
            if not activity.draining or activity.operations:
                raise web.HTTPConflict()
            return web.json_response({"state": "drained"})
        activity.drain_token = None
        return web.json_response({"state": "released"})
    if action != "drain":
        raise web.HTTPBadRequest()
    if activity.operations or activity.draining:
        return web.json_response({"state": "busy", "operations": sorted(activity.operations)})
    activity.drain_token = secrets.token_hex(16)
    activity.drain_until = time.monotonic() + 30
    return web.json_response({"state": "drained", "token": activity.drain_token})


def _cutover_maintenance_active() -> bool:
    """Return True when the B4 cutover maintenance sentinel file is active."""
    home = Path(os.path.expanduser(os.environ.get("AGENTSTACK_HOME") or "~/.agentstack"))
    runtime_dir = home / "runtime"
    sentinel = runtime_dir / "cutover-maintenance.json"
    try:
        if home.is_symlink() or runtime_dir.is_symlink():
            return False
        st = os.lstat(sentinel)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or st.st_size > 16384:
            return False
        fd = os.open(sentinel, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError, TypeError):
        return False
    return isinstance(data, dict) and data.get("active") is True


@web.middleware
async def track_backend_writes(request: web.Request, handler):
    activity = request.app[BACKEND_ACTIVITY_KEY]
    if request.method in {"GET", "HEAD", "OPTIONS"} or request.path == BACKEND_RESTART_ROUTE:
        return await handler(request)
    if activity.draining:
        return web.json_response({"ok": False, "error": "Backend is updating. Try again shortly."}, status=503)
    if _cutover_maintenance_active():
        return web.json_response(
            {"ok": False, "error": "Scope cutover maintenance in progress. Try again shortly."},
            status=503,
            headers={"Retry-After": "5"},
        )
    operation = {"/api/exit": "exit", "/api/jump": "restart",
                 "/telemetry/session-action": "permission restart"}.get(request.path, "cockpit write")
    with activity.track(operation):
        return await handler(request)


# Identifies this backend process. The page compares it on every poll and
# reloads itself when it changes, so a restarted backend never sits behind a
# window still running the page it served hours ago.
BACKEND_BOOT_ID = f"{int(time.time())}-{os.getpid()}"
