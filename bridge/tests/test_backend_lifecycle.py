import asyncio
import json
import os
from pathlib import Path
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest
from aiohttp import ClientSession, WSMsgType, web

import backend_lifecycle as lifecycle
import orrery_backend as backend

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = {"runtime_mode": "legacy"}


def commit(root, message):
    subprocess.run(["git", "-C", root, "-c", "user.name=Fixture",
                    "-c", "user.email=fixture@example.invalid", "commit",
                    "--allow-empty", "-qm", message], check=True)
    return lifecycle.installed_commit(root)


@pytest.mark.parametrize("method,path,canonical,labels", [
    pytest.param("POST", "/fixture/fixture-secret", "/fixture/{item}",
                 ["cockpit write", "/fixture/{item}"], id="dynamic-template"),
    pytest.param("POST", "/telemetry/prompt-attachment", "/telemetry/prompt-attachment",
                 ["cockpit write", "/telemetry/prompt-attachment"], id="static-route"),
    pytest.param("POST", "/api/exit", "/api/{tail}", ["exit"], id="exit"),
    pytest.param("POST", "/api/jump", "/api/{tail}", ["restart"], id="restart"),
    pytest.param("POST", "/telemetry/session-action", "/telemetry/session-action",
                 ["permission restart"], id="permission"),
    pytest.param("POST", "/fixture/fixture-secret", None, ["cockpit write"], id="unknown-route"),
    pytest.param("POST", "/fixture/fixture-secret", "/fixture?fixture-secret",
                 ["cockpit write"], id="unsafe-template"),
    pytest.param("GET", "/fixture/fixture-secret", "/fixture/{item}", [], id="read"),
    pytest.param("POST", backend.BACKEND_RESTART_ROUTE, backend.BACKEND_RESTART_ROUTE, [], id="restart-guard"),
])
def test_busy_route_diagnostic_keeps_group_and_omits_request_values(monkeypatch, method, path, canonical, labels):
    monkeypatch.setattr(backend, "_cutover_maintenance_active", lambda: False)

    async def run():
        activity = backend.BackendActivity()

        class Request:
            app = {backend.BACKEND_ACTIVITY_KEY: activity}
            match_info = SimpleNamespace(route=SimpleNamespace(
                resource=None if canonical is None else SimpleNamespace(canonical=canonical)))

            @property
            def raw_path(self):
                pytest.fail("request values must not be read for diagnostics")

            @property
            def query(self):
                pytest.fail("query must not be read for diagnostics")

            async def read(self):
                pytest.fail("body must not be read for diagnostics")

        request = Request()
        request.method, request.path = method, path
        group = "exit" if path == "/api/exit" else "batch send"
        expected = {group: 1}
        for label in labels:
            expected[label] = expected.get(label, 0) + 1

        async def handler(current):
            assert current is request
            assert dict(activity.operations) == expected
            assert all("fixture-secret" not in label for label in activity.operations)
            return "handled"

        async def failing(current):
            await handler(current)
            raise ValueError("fixture handler failure")

        with activity.track(group):
            assert await backend.track_backend_writes(request, handler) == "handled"
            assert dict(activity.operations) == {group: 1}
            with pytest.raises(ValueError, match="fixture handler failure"):
                await backend.track_backend_writes(request, failing)
            assert dict(activity.operations) == {group: 1}
        assert not activity.operations

    asyncio.run(run())


def test_guard_blocks_restart_until_grouped_operation_and_http_write_finish():
    async def run():
        started, finish = asyncio.Event(), asyncio.Event()

        async def write(_request):
            started.set()
            await finish.wait()
            return web.json_response({"ok": True})

        app = web.Application(middlewares=[backend.own_page_only, backend.json_writes_only,
                                           backend.track_backend_writes])
        app[backend.BACKEND_ACTIVITY_KEY] = backend.BackendActivity()
        app.on_shutdown.append(backend.close_backend_websockets)
        app.router.add_get("/telemetry/backend-operation", backend.backend_operation)
        app.router.add_post(backend.BACKEND_RESTART_ROUTE, backend.backend_restart_guard)
        app.router.add_post("/api/exit", write)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        url = f"http://127.0.0.1:{runner.addresses[0][1]}"
        restart = {"action": "drain", "boot": backend.BACKEND_BOOT_ID}
        try:
            async with ClientSession() as http:
                async with http.ws_connect(url + "/telemetry/backend-operation?kind=batch+send") as batch:
                    assert (await batch.receive()).data == "ready"
                    pending = asyncio.create_task(http.post(url + "/api/exit", json={}))
                    await asyncio.wait_for(started.wait(), 2)
                    async with http.post(url + backend.BACKEND_RESTART_ROUTE, json=restart) as response:
                        assert await response.json() == {"state": "busy", "operations": ["batch send", "exit"]}
                    finish.set()
                    response = await pending
                    assert (await response.json())["ok"]
                    async with http.post(url + backend.BACKEND_RESTART_ROUTE, json=restart) as response:
                        assert await response.json() == {"state": "busy", "operations": ["batch send"]}
                async with http.post(url + backend.BACKEND_RESTART_ROUTE, json=restart) as response:
                    drained = await response.json()
                    assert drained["state"] == "drained"
                async with http.post(url + "/api/exit", json={}) as response:
                    assert response.status == 503
                async with http.post(url + backend.BACKEND_RESTART_ROUTE,
                                     json={**restart, "action": "release", "token": drained["token"]}) as response:
                    assert (await response.json())["state"] == "released"
        finally:
            finish.set()
            await runner.cleanup()

    asyncio.run(run())


def test_shutdown_restores_open_terminal_windows_in_parallel(monkeypatch):
    async def run():
        manager = backend.SessionBridgeManager("tmux")
        windows = {"one": "@1", "two": "@2", "three": "@3"}
        names = set(windows)
        restoring = asyncio.Queue()
        allow_restore = asyncio.Event()
        restored = set()
        stopped = set()
        snapshot = backend.WindowSizeSnapshot(None, 80, 24)

        def make_bridge(name):
            async def restore(window, original):
                assert (window, original) == (windows[name], snapshot)
                restoring.put_nowait(name)
                await allow_restore.wait()
                restored.add(name)
                return True

            async def stop():
                assert name in restored
                stopped.add(name)

            return SimpleNamespace(clients=set(), client_locks={},
                                   config=SimpleNamespace(session=name), stop=stop,
                                   restore_window_size=restore)

        for name in names:
            manager.states[name] = backend.SessionState(
                bridge=make_bridge(name), claimed_windows={windows[name]: snapshot})

        async def attach(peer, attached, payload):
            name = payload["session"]
            manager.states[name].bridge.clients.add(peer)
            attached.add(name)
            await peer.send_json({"attached": name})

        async def session_list(_tmux):
            return []

        async def close_manager(_app):
            await manager.close()

        monkeypatch.setattr(manager, "handle_message", attach)
        monkeypatch.setattr(backend, "shared_session_list", session_list)
        app = web.Application()
        app[backend.BACKEND_ACTIVITY_KEY] = backend.BackendActivity()
        app[backend.BRIDGE_MANAGER_KEY] = manager
        app[backend.TMUX_BIN_KEY] = "tmux"
        app.router.add_get("/ws", backend.websocket_handler)
        app.on_shutdown.append(backend.close_backend_websockets)
        app.on_cleanup.append(close_manager)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = runner.addresses[0][1]
        cleanup = None
        try:
            async with ClientSession() as http, http.ws_connect(f"http://127.0.0.1:{port}/ws") as peer:
                assert await peer.receive_json(timeout=3) == {"type": "sessions", "sessions": []}
                for name in names:
                    await peer.send_json({"type": "attach", "session": name})
                    assert await peer.receive_json(timeout=3) == {"attached": name}
                cleanup = asyncio.create_task(runner.cleanup())
                async with asyncio.timeout(3):
                    close = await peer.receive()
                    assert (close.type, close.data) == (WSMsgType.CLOSE, 1001)
                    # Every restore must start while every other restore is blocked.
                    assert {await restoring.get() for _ in names} == names
        finally:
            allow_restore.set()
            if cleanup is None:
                await runner.cleanup()
            else:
                await cleanup
        assert restored == stopped == names

    asyncio.run(run())


def test_upgrade_in_progress_closes_during_shutdown():
    async def run():
        activity = backend.BackendActivity()
        app = web.Application()
        app[backend.BACKEND_ACTIVITY_KEY] = activity
        preparing = asyncio.Event()
        prepared = asyncio.Event()
        close_codes = []

        async def prepare(_request):
            preparing.set()
            await prepared.wait()

        async def close(*, code):
            close_codes.append(code)

        ws = SimpleNamespace(prepare=prepare, close=close)
        opening = asyncio.create_task(activity.prepare_websocket(None, ws))
        try:
            await asyncio.wait_for(preparing.wait(), 3)
            await backend.close_backend_websockets(app)
        finally:
            prepared.set()
            opened = await opening
        assert not opened
        assert close_codes == [1001]
        with pytest.raises(web.HTTPServiceUnavailable):
            await activity.prepare_websocket(None, ws)

    asyncio.run(run())


def test_disconnect_defers_remaining_sessions_when_shutdown_begins(monkeypatch):
    async def run():
        manager = backend.SessionBridgeManager("tmux")
        activity = backend.BackendActivity()
        app = web.Application()
        app[backend.BACKEND_ACTIVITY_KEY] = activity
        peer = object()
        manager._legacy_peers[peer] = 0
        attached = {"one", "two", "three"}
        detached = []

        async def detach(_peer, sessions, name):
            await backend.close_backend_websockets(app)
            sessions.remove(name)
            detached.append(name)

        monkeypatch.setattr(manager, "detach", detach)
        await manager.disconnect(peer, attached, activity=activity)
        assert len(detached) == 1
        assert len(attached) == 2
        assert peer not in manager._legacy_peers

    asyncio.run(run())


def test_bridge_stops_even_when_restoring_sizing_raises():
    async def run():
        stopped = False

        async def restore(_window, _snapshot):
            raise ValueError("invalid snapshot")

        async def stop():
            nonlocal stopped
            stopped = True

        state = backend.SessionState(
            bridge=SimpleNamespace(restore_window_size=restore, stop=stop),
            claimed_windows={"@1": backend.WindowSizeSnapshot(None, 80, 24)},
        )
        with pytest.raises(ValueError, match="invalid snapshot"):
            await backend.SessionBridgeManager._stop_bridge(state)
        assert stopped

    asyncio.run(run())


@pytest.mark.parametrize("state", ["exited", "port occupied", "still running"])
def test_shutdown_rechecks_at_the_deadline(monkeypatch, state):
    clock = 0.0

    def sleep(seconds):
        nonlocal clock
        clock = round(clock + seconds, 3)

    monkeypatch.setattr(lifecycle, "BACKEND_STOP_TIMEOUT", 0.3)
    monkeypatch.setattr(lifecycle, "time", SimpleNamespace(monotonic=lambda: clock, sleep=sleep))
    before = {"birth": "fixture"}
    observer = SimpleNamespace(process=lambda _pid: before if clock < 0.3 or state == "still running" else None)
    timings = {}
    listener = socket.socket()
    try:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        if state == "port occupied":
            listener.listen()
        else:
            listener.close()
        if state == "exited":
            lifecycle._wait_for_backend_exit(123, None, observer, "fixture", port, timings)
        else:
            reason = "port is still in use" if state == "port occupied" else "did not exit"
            with pytest.raises(lifecycle.LifecycleError, match=reason):
                lifecycle._wait_for_backend_exit(123, None, observer, "fixture", port, timings)
    finally:
        listener.close()
    assert clock == 0.3
    assert ("process_exited_at" in timings) is (state != "still running")
    assert ("port_cleared_at" in timings) is (state != "port occupied")


SERVER = """\
import asyncio
import os
from pathlib import Path
import sys
from aiohttp import web
import orrery_backend as backend
from backend_lifecycle import installed_commit

root = Path(__file__).resolve().parents[1]
commit = installed_commit(root)
async def health(request):
    return web.json_response(dict(backend="ok", boot=backend.BACKEND_BOOT_ID,
        root=str(root), commit=commit, runtime={"runtime_mode":"legacy"}, restart_guard=True,
        listening_at=backend.BACKEND_LISTENING_AT))
app = web.Application(middlewares=[backend.own_page_only, backend.json_writes_only,
                                  backend.track_backend_writes])
app[backend.BACKEND_ACTIVITY_KEY] = backend.BackendActivity()
app.on_shutdown.append(backend.close_backend_websockets)
async def finish_cleanup(_app):
    delay = root / "slow-shutdown"
    if delay.exists():
        seconds = float(delay.read_text())
        delay.unlink()
    else:
        seconds = .3
    await asyncio.sleep(seconds)
app.on_shutdown.append(finish_cleanup)
app.router.add_get("/telemetry/health", health)
app.router.add_get("/telemetry/backend-operation", backend.backend_operation)
app.router.add_post(backend.BACKEND_RESTART_ROUTE, backend.backend_restart_guard)
web.run_app(app, host="127.0.0.1", port=int(sys.argv[1]), print=backend._announce_listener)
"""


def await_health(port):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        health = lifecycle.read_health(port)
        if health:
            return health
        time.sleep(0.04)
    pytest.fail("fixture backend did not start")


@pytest.fixture
def lifecycle_root():
    with tempfile.TemporaryDirectory(prefix="orrery-life-", dir="/tmp") as root:
        yield Path(root).resolve()


@pytest.mark.parametrize("mode", ["mac-sidecar", "wsl-launcher"])
@pytest.mark.parametrize("operation", ["permission restart", "exit", "batch send"])
def test_restarts_only_backend_after_a_finished_checkout(lifecycle_root, monkeypatch, mode, operation):
    tmux = shutil.which("tmux")
    if tmux is None:
        pytest.skip("tmux is required for the restart integration fixture")
    if sys.platform not in ("darwin", "linux"):
        pytest.skip("requires one of the backend host operating systems")
    root = lifecycle_root
    bridge = root / "bridge"
    bridge.mkdir()
    script = bridge / "orrery_backend.py"
    # Keep the real backend import separate from the process's launcher path.
    script.write_text(SERVER.replace("import orrery_backend as backend",
                                   "sys.path.remove(str(Path(__file__).resolve().parent))\n"
                                   "import orrery_backend as backend"))
    for name in ("backend_lifecycle.py", "mobile_input.py", "question_screen.py", "question_choice.py"):
        shutil.copy(ROOT / "bridge" / name, bridge)
    (bridge / "runtime_target.py").write_text('print(\'{"env": {}, "identity": {"runtime_mode": "legacy"}}\')\n')
    subprocess.run(["git", "init", "-q", root], check=True)
    subprocess.run(["git", "-C", root, "add", "bridge"], check=True)
    old = commit(root, "Old checkout")
    (root / "scripts").mkdir()
    (root / "scripts" / "start-cockpit.sh").write_text(
        f'cd {shlex.quote(str(bridge))}\nexec {shlex.quote(sys.executable)} orrery_backend.py "$PORT"\n')
    shim_dir = root / "bin"
    shim_dir.mkdir()
    app_socket = root / "app.sock"
    tmux_shim = shim_dir / "tmux"
    tmux_shim.write_text(f'#!/bin/bash\nshift 2\nexec {shlex.quote(tmux)} -S {shlex.quote(str(app_socket))} -f /dev/null "$@"\n')
    tmux_shim.chmod(0o700)
    agents = [tmux, "-S", str(root / "agents.sock"), "-f", "/dev/null"]
    app_tmux = [tmux, "-S", str(app_socket)]
    env = {**os.environ, "PATH": str(shim_dir) + ":" + os.environ["PATH"],
           "PYTHONPATH": str(ROOT / "bridge"), "ORRERY_PYTHON": sys.executable,
           "ORRERY_DASHBOARD_URL": "http://127.0.0.1:1", "XDG_STATE_HOME": str(root / "state")}
    env.pop("TMUX", None)
    env.pop("TMUX_PANE", None)
    monkeypatch.setenv("XDG_STATE_HOME", env["XDG_STATE_HOME"])
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]

    children = []
    launcher = ROOT / "app/src-tauri/src/wsl-backend.sh"

    def run_wsl(action, *args):
        return subprocess.run(["bash", launcher, str(port), action, root, *args],
                              env=env, capture_output=True, timeout=30)

    def wsl(action, *args):
        result = run_wsl(action, *args)
        assert result.returncode == 0, result.stderr.decode(errors="replace")
        return result.stdout

    try:
        subprocess.run([*agents, "new-session", "-d", "-s", "unchanged", "sleep 90"], env=env, check=True)
        if mode == "mac-sidecar":
            children.append(subprocess.Popen([sys.executable, str(script), str(port)], env=env))
        else:
            wsl("start")
        before = await_health(port)
        boot = before["boot"]
        assert before["commit"] == old
        new = commit(root, "New checkout")
        previous_script = script.read_text()
        script.write_text(previous_script + "\n# incomplete checkout\n")
        result = lifecycle.stop_stale(port, root, RUNTIME, boot, new, True)
        assert result == {"state": "busy", "operations": ["checkout"]}
        assert lifecycle.read_health(port)["boot"] == boot
        script.write_text(previous_script)
        with pytest.raises(lifecycle.LifecycleError, match="changed"):
            lifecycle.stop_stale(port, root, RUNTIME, "10-2", new, True)
        async def check_busy():
            async with ClientSession() as client:
                query = urlencode({"kind": operation})
                async with client.ws_connect(f"http://127.0.0.1:{port}/telemetry/backend-operation?{query}") as lease:
                    assert (await lease.receive()).data == "ready"
                    if mode == "wsl-launcher":
                        answer = await asyncio.to_thread(wsl, "restart", boot, new, "automatic")
                        result = json.loads(answer.rstrip(b"\0"))
                    else:
                        result = await asyncio.to_thread(lifecycle.stop_stale, port, root, RUNTIME, boot, new, True)
                    assert result == {"state": "busy", "operations": [operation]}
        asyncio.run(check_busy())
        slow_shutdown = mode == "wsl-launcher" and operation == "permission restart"
        if slow_shutdown:
            (root / "slow-shutdown").write_text("8.2")
        stopped = {"state": "stopped", "boot": boot, "installed_commit": new}
        if mode == "mac-sidecar":
            assert lifecycle.stop_stale(port, root, RUNTIME, boot, new, True) == stopped
            children[0].wait(timeout=5)
            children.append(subprocess.Popen([sys.executable, str(script), str(port)], env=env))
        else:
            stop, _, _, health, *_ = wsl("restart", boot, new, "automatic").split(b"\0")
            assert json.loads(stop) == stopped
            assert json.loads(health)["commit"] == new
        after = await_health(port)
        assert after["commit"] == new and after["boot"] != boot
        subprocess.run([*agents, "has-session", "-t", "=unchanged"], env=env, check=True)
        # Simulate a rollback of the running code while HEAD remains new.
        fake_old = {**after, "commit": old}
        with monkeypatch.context() as patch:
            patch.setattr(lifecycle, "read_health", lambda _port: fake_old)
            assert lifecycle.stop_stale(port, root, RUNTIME, after["boot"], new, True) == {"state": "spent"}
        lifecycle._log_restart({"boot": boot, "running_commit": old, "installed_commit": new,
                                "waited": ["batch send", "checkout"], "error": None}, port, root, RUNTIME)
        log = json.loads((root / "state/orrery/backend-updates.jsonl").read_text())
        assert (log["old_sha"], log["new_sha"], log["waited"], log["error"]) == (
            old, new, ["batch send", "checkout"], None)
        assert str(log["new_pid"]) == after["boot"].split("-")[1]
        term, exited, cleared, listening = (datetime.fromisoformat(log[key]) for key in (
            "term_sent_at", "process_exited_at", "port_cleared_at", "new_listening_at"))
        assert term <= cleared <= listening
        assert term <= exited <= listening
        if slow_shutdown:
            assert (exited - term).total_seconds() > 8
        assert log["new_listening_at"] == after["listening_at"]
        print(f"{mode} {operation}: TERM to port clear {(cleared-term).total_seconds():.3f}s, "
              f"TERM to exit {(exited-term).total_seconds():.3f}s")

        # Exercise a failed real startup, rollback of HEAD, and a manual retry
        # carrying the stale context still present in the open error banner.
        script.write_text("raise SystemExit(23)\n")
        subprocess.run(["git", "-C", root, "add", "bridge/orrery_backend.py"], check=True)
        bad = commit(root, "Fail at startup")
        failed_boot = after["boot"]
        if mode == "mac-sidecar":
            assert lifecycle.stop_stale(port, root, RUNTIME, failed_boot, bad, True) == {
                "state": "stopped", "boot": failed_boot, "installed_commit": bad,
            }
            children[-1].wait(timeout=5)
            failed = subprocess.run([sys.executable, str(script), str(port)], env=env, timeout=5)
            assert failed.returncode == 23
        else:
            failed = run_wsl("restart", failed_boot, bad, "automatic")
            assert failed.returncode != 0
            assert json.loads(failed.stdout.rstrip(b"\0"))["installed_commit"] == bad
        assert lifecycle.read_health(port) is None
        subprocess.run(["git", "-C", root, "checkout", "-q", "--detach", new], check=True)
        # Simulate a failed stop with an old backend that exited later and no
        # acknowledgement from the helper. The button must still recover it.
        lifecycle._attempt_file(root, RUNTIME, port, bad).unlink()
        recovered = {"state": "stopped", "boot": failed_boot, "installed_commit": new}
        if mode == "mac-sidecar":
            assert lifecycle.stop_stale(port, root, RUNTIME, failed_boot, bad, False) == recovered
            children.append(subprocess.Popen([sys.executable, str(script), str(port)], env=env))
        else:
            answer, _, _, health, *_ = wsl("restart", failed_boot, bad, "manual").split(b"\0")
            assert json.loads(answer) == recovered
            assert json.loads(health)["commit"] == new
        healthy = await_health(port)
        assert healthy["commit"] == new and healthy["boot"] != failed_boot
        if mode == "mac-sidecar":
            unchanged = lifecycle.stop_stale(port, root, RUNTIME, failed_boot, bad, False)
        else:
            unchanged = json.loads(wsl("restart", failed_boot, bad, "manual").rstrip(b"\0"))
        assert unchanged["state"] == "current" and unchanged["restarted"] is False
        assert lifecycle.read_health(port)["boot"] == healthy["boot"]
        subprocess.run([*agents, "has-session", "-t", "=unchanged"], env=env, check=True)
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        for command in (agents, app_tmux):
            subprocess.run([*command, "kill-server"], env=env, capture_output=True, timeout=5)


def test_unreaped_legacy_guard_blocks_replacement_after_retirement(tmp_path, monkeypatch):
    async def run():
        manager = backend.SessionBridgeManager("tmux", history_dir=tmp_path)
        state = backend.SessionState(bridge=SimpleNamespace(process=object()))
        manager.states["stale"] = state
        stopping = asyncio.Event()
        finish_stop = asyncio.Event()
        calls = []

        async def empty_roster(_target):
            return []

        async def stop(record):
            assert record is state
            calls.append(record)
            if len(calls) == 1:
                stopping.set()
                await finish_stop.wait()
            elif len(calls) == 3:
                record.bridge.process = None

        monkeypatch.setattr(backend, "shared_session_list", empty_roster)
        monkeypatch.setattr(manager, "_stop_bridge", stop)
        reconcile = asyncio.create_task(manager._reconcile_sessions())
        try:
            await asyncio.wait_for(stopping.wait(), 2)
            assert not manager.states
            with pytest.raises(RuntimeError, match="guard is still retiring"):
                await manager._ensure_bridge("stale", 2)
            await asyncio.wait_for(manager._reconcile_sessions(), 2)
            assert calls == [state]
        finally:
            finish_stop.set()
            await asyncio.wait_for(reconcile, 2)
        try:
            assert manager._legacy_stale["stale"] == (state, None)
            with pytest.raises(RuntimeError, match="guard is still running"):
                await manager._ensure_bridge("stale", 2)
            assert manager._legacy_stale["stale"] == (state, None)
            assert not manager.states
        finally:
            await asyncio.wait_for(manager.close(), 2)
        assert calls == [state, state, state]
        assert state.bridge.process is None

    asyncio.run(run())


def test_shutdown_waits_for_recorders_already_retiring(tmp_path, monkeypatch):
    """close() during the retirement of a vanished session saves every pane."""
    async def run():
        manager = backend.SessionBridgeManager("tmux", history_dir=tmp_path)
        saving = asyncio.Event()
        finish_save = asyncio.Event()
        saved = []

        async def empty_roster(_target):
            return []

        async def stop(_record):
            for pane in ("%1", "%2"):
                saving.set()
                await finish_save.wait()
                saved.append(pane)

        manager.states["gone"] = backend.SessionState(bridge=SimpleNamespace(process=None))
        monkeypatch.setattr(backend, "shared_session_list", empty_roster)
        monkeypatch.setattr(manager, "_stop_bridge", stop)
        roster = manager._roster_task = asyncio.create_task(manager._reconcile_sessions())
        await asyncio.wait_for(saving.wait(), 2)
        closing = asyncio.create_task(manager.close())
        try:
            await asyncio.wait_for(asyncio.gather(roster, return_exceptions=True), 2)
            for _ in range(20):
                await asyncio.sleep(0)
            assert not closing.done() and not saved
        finally:
            finish_save.set()
            await asyncio.wait_for(closing, 2)
        assert saved == ["%1", "%2"]

    asyncio.run(run())
