"""Recorder recovery for a replaced legacy default tmux server."""
import asyncio
import json
import os
from pathlib import Path
import runpy
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runtime_target import LegacyTargetBoundary, TargetRefused
from orrery_backend import SessionBridgeManager
from control_server import HISTORY_SCHEMA, history_file_path
import orrery_backend as ob


def _same_retired_socket(path, stamp_matches, last_ps, result):
    """Only the private fixture's unchanged, refused socket allows another start."""
    if (last_ps is None or last_ps.stderr or
            not ((last_ps.returncode == 1 and not last_ps.stdout.strip()) or
                 (last_ps.returncode == 0 and last_ps.stdout.strip().startswith("Z")))):
        return False
    if result.returncode != 1 or result.stderr.strip() != "server exited unexpectedly":
        return False
    if not stamp_matches():
        return False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            probe.settimeout(0.2)
            probe.connect(str(path))
    except ConnectionRefusedError:
        return stamp_matches()
    except OSError:
        pass
    return False


@pytest.fixture
def default_server(monkeypatch, request):
    tmux = shutil.which("tmux")
    if not tmux:
        pytest.skip("tmux unavailable")
    base = "/private/tmp" if Path("/private/tmp").is_dir() else tempfile.gettempdir()
    with tempfile.TemporaryDirectory(prefix="orrc-", dir=base) as temp:
        root = Path(temp)
        home = root / "home"
        home.mkdir(mode=0o700)
        tempdir = root / "sockets"
        socket_dir = tempdir / f"tmux-{os.getuid()}"
        socket_dir.mkdir(parents=True, mode=0o700)
        socket_path = socket_dir / "default"
        for key in list(os.environ):
            if key.startswith(("AGENTSTACK_", "MCP_AGENT_")) or key in (
                "TMUX", "TMUX_PANE", "AGENT_NAME", "PARENT_AGENT",
                "CHILD_REGISTRATION_TOKEN",
            ):
                monkeypatch.delenv(key, raising=False)
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("AGENTSTACK_HOME", str(home))
        monkeypatch.setenv("TMUX_TMPDIR", str(tempdir))
        env = dict(os.environ)
        root_value = os.environ.get("ORRERY_TEST_TELEMETRY_ROOT")
        if not root_value:
            pytest.fail("ORRERY_TEST_TELEMETRY_ROOT is required")
        library = runpy.run_path(str(Path(root_value) / "tests/_installed_client_payload.py"))
        library["copy_client_library"](home)
        command = [tmux, "-S", str(socket_path)]
        old_pid = None
        last_ps = None
        old_socket = ("unknown", None, None)

        def old_server_status():
            status = f"old_pid={old_pid!r}"
            if last_ps is None:
                return f"{status}, stop_wait=not checked"
            return (
                f"{status}, stop_wait ps_exit_code={last_ps.returncode}, "
                f"stat={last_ps.stdout.strip()!r}, stderr={last_ps.stderr.strip()!r}"
            )

        def observe_socket():
            try:
                info = socket_path.lstat()
            except FileNotFoundError:
                return "missing", None, None
            except OSError as exc:
                return "unknown", None, exc
            return ("socket" if stat.S_ISSOCK(info.st_mode) else "other"), info, None

        def socket_identity(observation):
            kind, info, _ = observation
            if kind != "socket" or old_socket[0] != "socket":
                return kind
            def stamp(entry):
                return entry.st_dev, entry.st_ino, entry.st_ctime_ns
            return "same_stamp" if stamp(info) == stamp(old_socket[1]) else "different_stamp"

        def socket_status(observation):
            kind, info, exc = observation
            if kind == "missing":
                return "socket exists=False, owner_uid=unavailable, connectable=False"
            if kind == "unknown":
                return f"socket exists=unknown, owner_uid=unknown, connectable=unknown, lstat={exc!r}"
            status = f"socket exists=True, owner_uid={info.st_uid}"
            if kind == "other":
                return f"{status}, is_socket=False, connectable=False"
            # Probe only this fixture's socket, without sending a tmux command.
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                    probe.settimeout(0.2)
                    probe.connect(str(socket_path))
            except OSError as exc:
                return f"{status}, connectable=False, connect_error={exc!r}"
            return f"{status}, connectable=True"

        def startup_diagnostics(exit_code, stderr, before_successor):
            after_failure = observe_socket()
            return (
                f"{old_server_status()}; successor exit_code={exit_code}, stderr={stderr!r}; "
                f"{socket_status(after_failure)}; socket_identity old={old_socket[0]} "
                f"before_successor={socket_identity(before_successor)} "
                f"after_failure={socket_identity(after_failure)}"
            )

        def run(*args, check=True):
            nonlocal old_pid, last_ps, old_socket
            stopping = args == ("kill-server",)
            starting_successor = args[:1] == ("new-session",) and old_pid is not None
            if stopping:
                old_pid = run("display-message", "-p", "#{pid}", check=False).stdout.strip()
                last_ps = None
                old_socket = observe_socket() if check else ("unknown", None, None)
            before_successor = observe_socket() if starting_successor else None

            def same_socket():
                return (socket_identity(before_successor) == "same_stamp"
                        and old_socket[1].st_uid == os.getuid()
                        and socket_identity(observe_socket()) == "same_stamp")

            def invoke():
                try:
                    return subprocess.run([*command, *args], env=env, capture_output=True,
                                          text=True, check=False, timeout=8)
                except subprocess.TimeoutExpired as exc:
                    if starting_successor:
                        exc.add_note(startup_diagnostics("unavailable (timed out)", exc.stderr, before_successor))
                    raise

            result = invoke()
            # A retired fixture listener may outlive its server briefly. Do not
            # retry any admission, initial start, or command on a new socket.
            if (check and starting_successor
                    and _same_retired_socket(socket_path, same_socket, last_ps, result)):
                print("tmux fixture: retrying successor once after refused retired socket", file=sys.stderr)
                try:
                    result = invoke()
                finally:
                    request.node.user_properties.append(
                        ("orrery_tmux_successor_first_attempt", "server-exit-retried"))
            elif check and starting_successor:
                if not result.returncode:
                    outcome = "ok"
                elif result.returncode == 1 and result.stderr.strip() == "server exited unexpectedly":
                    outcome = "server-exit-no-retry"
                else:
                    outcome = "other-failure"
                request.node.user_properties.append(("orrery_tmux_successor_first_attempt", outcome))
            if check and result.returncode:
                error = RuntimeError(f"tmux {args}: {result.stderr.strip() or result.stdout.strip()}")
                if starting_successor:
                    error.add_note(startup_diagnostics(result.returncode, result.stderr, before_successor))
                raise error
            if stopping and old_pid and old_pid.isdecimal() and not result.returncode:
                # The client can stop taking commands before the server exits.
                deadline = time.monotonic() + 5
                while True:
                    last_ps = subprocess.run(["ps", "-p", old_pid, "-o", "stat="],
                                             capture_output=True, text=True, timeout=2)
                    state = last_ps.stdout.strip()
                    if not state or state.startswith("Z"):
                        break
                    assert time.monotonic() < deadline, f"old tmux server did not exit: {old_server_status()}"
                    time.sleep(0.02)
            return result

        run("new-session", "-d", "-s", "before", "sleep", "300")
        try:
            yield tmux, home, env, socket_path, run
        finally:
            run("kill-server", check=False)


def test_successor_retry_requires_unchanged_refused_fixture_socket():
    stopped = subprocess.CompletedProcess([], 1, "", "")
    failed = subprocess.CompletedProcess([], 1, "", "server exited unexpectedly\n")
    base = "/private/tmp" if Path("/private/tmp").is_dir() else "/tmp"
    with tempfile.TemporaryDirectory(prefix="orrc-", dir=base) as temp:
        path = Path(temp) / "test.sock"

        def allowed(ps=stopped, result=failed, same=lambda: True):
            return _same_retired_socket(path, same, ps, result)

        assert not allowed()  # missing
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(path))
            listener.listen(1)
            assert not allowed()
        assert allowed()
        assert not allowed(same=lambda: False)
        checks = iter((True, False))
        assert not allowed(same=lambda: next(checks))
        assert not allowed(ps=None)
        assert not allowed(ps=subprocess.CompletedProcess([], 0, "S", ""))
        assert not allowed(ps=subprocess.CompletedProcess([], 1, "", "ps failed"))
        assert not allowed(result=subprocess.CompletedProcess([], 1, "", "other failure"))
        assert not allowed(result=subprocess.CompletedProcess([], 0, "", ""))


@pytest.mark.parametrize("reuse_inode", [False, True])
def test_replaced_socket_is_not_retried_inside_a_refused_admission(default_server, reuse_inode):
    binary, home, env, socket, run = default_server
    boundary = LegacyTargetBoundary(binary, home=home, environ=env)
    before = boundary.pin["server_pid"]
    assert boundary.admit("capture", session="before")["allowed"]
    run("kill-server")
    run("new-session", "-d", "-s", "after", "sleep", "300")
    if reuse_inode:
        # Model the same device/inode being assigned to the successor socket.
        boundary.transport.identity = boundary.shared["validate_socket"](socket)
    assert boundary.socket_replaced()
    with pytest.raises(TargetRefused, match="^TMUX_SOCKET_CHANGED$"):
        boundary.admit("capture", session="after")
    assert boundary.pin["server_pid"] == before
    assert boundary.rebind_server()
    assert boundary.pin["server_pid"] != before
    assert boundary.admit("capture", session="after")["allowed"]


def test_rebind_rejects_another_restart_during_validation(default_server, monkeypatch):
    binary, home, env, _, run = default_server
    boundary = LegacyTargetBoundary(binary, home=home, environ=env)
    original = boundary.history_server()
    run("kill-server")
    run("new-session", "-d", "-s", "second", "sleep", "300")
    global_proofs = boundary.shared["global_proofs"]

    def restart_during_check(*args):
        run("kill-server")
        run("new-session", "-d", "-s", "third", "sleep", "300")
        return global_proofs(*args)

    with monkeypatch.context() as changes:
        changes.setitem(boundary.shared, "global_proofs", restart_during_check)
        with pytest.raises(TargetRefused, match="^TMUX_SOCKET_CHANGED$"):
            boundary.rebind_server()
    assert boundary.generation == 0 and boundary.history_server() == original
    assert boundary.rebind_server()
    boundary.observe_server_pid(original["pid"], generation=0)
    assert not boundary.tmux_restarted
    assert boundary.admit("capture", session="third")["allowed"]


def test_recorder_rebuilds_bridges_and_preserves_new_session(default_server):
    binary, home, env, socket, run = default_server
    boundary = LegacyTargetBoundary(binary, home=home, environ=env)
    async def scenario():
        manager = SessionBridgeManager(boundary, history_dir=home/"history")
        try:
            await manager._reconcile_sessions()
            assert set(manager.states) == {"before"}
            old = manager.states["before"].bridge
            old_pid = boundary.pin["server_pid"]
            await asyncio.to_thread(run, "kill-server")
            run("new-session", "-d", "-s", "after", "sleep", "300")
            assert old_pid != int(run("display-message", "-p", "#{pid}").stdout.strip())
            await manager._reconcile_sessions()
            assert set(manager.states) == {"after"}
            assert old._closed
            assert boundary.admit("capture", session="after")["allowed"]
            assert not boundary.socket_replaced()
            await manager._reconcile_sessions()
            assert set(manager.states) == {"after"}
            former = manager.states["after"].bridge
            await asyncio.to_thread(run, "kill-server")
            run("new-session", "-d", "-s", "again", "sleep", "300")
            await manager._reconcile_sessions()
            assert set(manager.states) == {"again"}
            assert former._closed
            assert boundary.admit("capture", session="again")["allowed"]
        finally:
            await manager.close()
    asyncio.run(scenario())


def test_old_websocket_cannot_inherit_reused_pane_on_server_rollover(default_server):
    binary, home, env, socket, run = default_server
    boundary = LegacyTargetBoundary(binary, home=home, environ=env)

    class Peer:
        def __init__(self):
            self.response = self
            self.closed = False
            self.messages = []

        async def send(self, data):
            return None

        async def send_json(self, payload):
            self.messages.append(payload)

        async def close(self, *, code, message):
            assert code == 1012
            self.closed = True

    async def scenario():
        manager = SessionBridgeManager(boundary, history_dir=home / "history")
        try:
            await manager._reconcile_sessions()
            old = manager.states["before"]
            peer = Peer()
            attached = set()
            await manager.attach(peer, attached, "before")
            assert manager._legacy_peers[peer] == 0
            await asyncio.to_thread(run, "kill-server")
            # Reuse the session name and numeric pane ID on the replacement.
            run("new-session", "-d", "-s", "before", "sleep", "300")
            await manager._reconcile_sessions()
            current = manager.states["before"]
            assert current is not old and old.bridge._closed
            assert peer.closed
            assert manager._legacy_peers[peer] != manager._legacy_epoch
            # The numeric pane ID may be identical, but old peers may not
            # write to the new session without a fresh attachment.
            with pytest.raises(TargetRefused, match="^TMUX_SOCKET_CHANGED$"):
                await manager.handle_message(peer, attached, {
                    "type": "input", "paneId": next(iter(current.bridge.panes)), "data": "stale",
                })
        finally:
            await manager.close()

    asyncio.run(scenario())


def test_untrusted_replacement_socket_is_not_adopted(default_server):
    binary, home, env, socket, run = default_server
    boundary = LegacyTargetBoundary(binary, home=home, environ=env)
    original = boundary.transport.identity
    run("kill-server")
    # The socket path is owned by the test, but a symlink/file is never
    # a legitimate replacement tmux server even under that directory.
    if socket.exists():
        socket.unlink()
    socket.symlink_to(home)
    assert not socket.is_socket()
    with pytest.raises(TargetRefused, match="^TMUX_SOCKET_UNSAFE$"):
        boundary.socket_replaced()
    assert boundary.transport.identity == original
    assert boundary.pin["server_pid"] is not None


def test_inherited_tmux_pin_is_not_silently_replaced(default_server):
    binary, home, env, socket, run = default_server
    pid = run("display-message", "-p", "#{pid}").stdout.strip()
    inherited = {**env, "TMUX": f"{socket},{pid},0"}
    boundary = LegacyTargetBoundary(binary, home=home, environ=inherited)
    run("kill-server")
    run("new-session", "-d", "-s", "after", "sleep", "300")
    assert not boundary.socket_replaced()
    with pytest.raises(TargetRefused, match="^TMUX_SOCKET_CHANGED$"):
        boundary.rebind_server()
    with pytest.raises(TargetRefused):
        boundary.admit("capture", session="after")


def test_recovery_errors_are_rate_limited(capsys):
    manager = SessionBridgeManager("tmux")
    for _ in range(1000):
        manager._log_attach_error("same", TargetRefused("TMUX_SOCKET_CHANGED"))
    assert capsys.readouterr().err.count("TMUX_SOCKET_CHANGED") == 1


@pytest.mark.parametrize("retirement_failure", ["stop-error", "process-still-alive"])
def test_retirement_retries_before_repinning(monkeypatch, tmp_path, retirement_failure):
    async def scenario():
        boundary = object.__new__(LegacyTargetBoundary)
        boundary.generation = 0
        events = []
        can_stop = False
        stopping = asyncio.Event()
        release = asyncio.Event()

        def rebind():
            events.append("rebound")
            boundary.generation += 1
            return True

        async def stop():
            events.append("stop")
            stopping.set()
            await release.wait()
            if retirement_failure == "stop-error" and not can_stop:
                raise OSError("stop interrupted")
            if can_stop:
                bridge.process = None

        monkeypatch.setattr(boundary, "socket_replaced", lambda: True)
        monkeypatch.setattr(boundary, "rebind_server", rebind)
        manager = SessionBridgeManager(boundary, history_dir=tmp_path)
        process = SimpleNamespace(poll=lambda: 0 if can_stop else None)
        bridge = SimpleNamespace(stop=stop, process=process, clients=set())
        manager.states["same-name"] = ob.SessionState(bridge=bridge)
        peer = object()
        assert manager._legacy_peer_current(peer)
        recovery = asyncio.create_task(manager._recover_legacy_socket())
        try:
            await asyncio.wait_for(stopping.wait(), timeout=5)
            assert not manager._legacy_peer_current(peer)
            with pytest.raises(TargetRefused, match="^TMUX_SOCKET_CHANGED$"):
                await manager._ensure_bridge("same-name", legacy_epoch=0)
            release.set()
            assert not await recovery
            assert boundary.generation == 0 and not manager.states
            can_stop = True
            assert await manager._recover_legacy_socket()
            assert boundary.generation == 1
            assert events == ["stop", "stop", "rebound"]
            assert not manager._legacy_peer_current(peer)
            assert manager._legacy_peer_current(object())
        finally:
            release.set()
            await recovery
            await manager.close()

    asyncio.run(scenario())


def test_socket_rebind_waits_for_roster_retirement_guard(monkeypatch, tmp_path):
    async def scenario():
        boundary = object.__new__(LegacyTargetBoundary)
        boundary.generation = 0
        replaced = False
        events = []
        stopping, release, recovery_started = asyncio.Event(), asyncio.Event(), asyncio.Event()

        def rebind():
            events.append("rebound")
            boundary.generation += 1
            return True

        async def stop():
            events.append("stop")
            if len(events) == 1:
                stopping.set()
                await release.wait()
            else:
                bridge.process = None

        async def empty_roster(_target):
            return []

        monkeypatch.setattr(boundary, "socket_replaced", lambda: replaced)
        monkeypatch.setattr(boundary, "rebind_server", rebind)
        monkeypatch.setattr(ob, "shared_session_list", empty_roster)
        monkeypatch.setattr(ob, "invalidate_shared_session_list", lambda _target: recovery_started.set())
        manager = SessionBridgeManager(boundary, history_dir=tmp_path)
        bridge = SimpleNamespace(stop=stop, process=object(), clients=set())
        state = ob.SessionState(bridge=bridge)
        manager.states["stale"] = state

        async def retire(record):
            assert record is state
            await bridge.stop()

        monkeypatch.setattr(manager, "_stop_bridge", retire)
        roster = asyncio.create_task(manager._reconcile_sessions())
        recovery = None
        try:
            await asyncio.wait_for(stopping.wait(), 2)
            assert manager._legacy_stale["stale"][0] is state
            replaced = True
            recovery = asyncio.create_task(manager._recover_legacy_socket())
            await asyncio.wait_for(recovery_started.wait(), 2)
            assert boundary.generation == 0
            assert not recovery.done()
            with pytest.raises(TargetRefused, match="^TMUX_SOCKET_CHANGED$"):
                await manager._ensure_bridge("stale")
            release.set()
            assert await asyncio.wait_for(recovery, 2)
            await asyncio.wait_for(roster, 2)
            assert events == ["stop", "stop", "rebound"]
            assert not manager._legacy_stale
            assert bridge.process is None
        finally:
            release.set()
            await asyncio.gather(roster, *([recovery] if recovery is not None else []),
                                 return_exceptions=True)
            await manager.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("with_provenance", [False, True])
def test_same_second_session_does_not_restore_old_server_history(default_server, with_provenance):
    binary, home, env, _, run = default_server
    boundary = LegacyTargetBoundary(binary, home=home, environ=env)
    old = boundary.pinned_copy()
    run("kill-server")
    run("new-session", "-d", "-s", "before", "sleep", "300")
    assert boundary.rebind_server()
    assert boundary.history_server() != old.history_server()

    bridge = ob.SessionTmuxBridge(ob.ControlConfig(
        host=ob.DEFAULT_HOST, port=0, session="before", session_created=1,
        tmux_bin=boundary.pinned_copy(), history_dir=home / "history",
    ))
    history = history_file_path(bridge._history_dir, "before", "%0")
    history.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": HISTORY_SCHEMA, "session": "before", "pane_id": "%0",
        "session_created": 1, "saved_ts": ob.time.time(), "lines": ["old-server"],
    }
    if with_provenance:
        payload["legacy_server"] = old.history_server()
    history.write_text(json.dumps(payload))
    assert bridge._read_restored_history("%0") == []
    assert not history.exists()


@pytest.mark.parametrize("old_result", ["cached", "pending", "pending-error"])
def test_rebound_server_replaces_shared_roster_for_all_waiters(monkeypatch, tmp_path, old_result):
    boundary = object.__new__(LegacyTargetBoundary)
    boundary.generation = 0
    current = "before"
    calls = []
    started = threading.Event()
    release = threading.Event()
    rosters = {
        name: [{"session": name, "created": created}]
        for name, created in (("before", 1), ("after", 2))
    }

    def rebind():
        nonlocal current
        current = "after"
        boundary.generation += 1
        return True

    def listing(target):
        assert target is boundary
        observed = current
        calls.append(observed)
        if observed == "before":
            started.set()
            if old_result != "cached":
                assert release.wait(10), "old roster was not released"
            if old_result == "pending-error":
                raise OSError("retired tmux server")
        return rosters[observed]

    monkeypatch.setattr(boundary, "socket_replaced", lambda: current == "before")
    monkeypatch.setattr(boundary, "rebind_server", rebind)
    monkeypatch.setattr(ob, "list_tmux_sessions", listing)
    monkeypatch.setattr(ob, "_session_list_shared", {})
    # The old entry cannot expire on its own and conceal a missing invalidation.
    monkeypatch.setattr(ob, "SESSION_LIST_SHARE_SECONDS", float("inf"))

    async def scenario():
        manager = SessionBridgeManager(boundary, history_dir=tmp_path)
        first = asyncio.create_task(ob.shared_session_list(boundary))
        second = asyncio.create_task(ob.shared_session_list(boundary))
        try:
            assert await asyncio.to_thread(started.wait, 10), "old roster did not start"
            if old_result == "cached":
                assert await first == rosters["before"]
                assert await second == rosters["before"]
            assert await manager._recover_legacy_socket()
            release.set()
            assert await ob.shared_session_list(boundary) == rosters["after"]
            if old_result != "cached":
                assert await first == rosters["after"]
                assert await second == rosters["after"]
            assert calls == ["before", "after"]
        finally:
            release.set()
            await asyncio.gather(first, second, return_exceptions=True)
            await manager.close()

    asyncio.run(scenario())


def test_failing_attach_backs_off_and_recovers_when_the_target_changes(monkeypatch, tmp_path):
    """A persistently refused target is not retried on every roster tick (#63)."""
    clock = [1000.0]
    monkeypatch.setattr(ob.time, "monotonic", lambda: clock[0])
    sessions = {f"agent-{index}": 100 + index for index in range(40)}
    attempts: list[str] = []
    refusing = True

    async def listing(_boundary):
        return [{"session": name, "created": created} for name, created in sessions.items()]

    async def ensure(session, created=None, **_kwargs):
        attempts.append(session)
        if refusing:
            raise TargetRefused("TMUX_SOCKET_CHANGED")

    async def recovered():
        return True

    async def scenario():
        nonlocal refusing
        monkeypatch.setattr(ob, "shared_session_list", listing)
        manager = SessionBridgeManager("tmux", history_dir=tmp_path)
        monkeypatch.setattr(manager, "_ensure_bridge", ensure)
        monkeypatch.setattr(manager, "_recover_legacy_socket", recovered)
        ticks = 60
        for _ in range(ticks):
            await manager._reconcile_sessions()
            clock[0] += ob.RECORDER_ROSTER_SECONDS
        # Before: one attempt per session per tick (2400). Backoff caps at 60 s,
        # i.e. at most one attempt per 12 ticks once saturated.
        assert len(attempts) <= len(sessions) * 10
        assert len(attempts) >= len(sessions) * 3          # still retried, not abandoned
        # A replaced session (new creation time) is attempted at once.
        attempts.clear()
        sessions["agent-0"] = 999
        await manager._reconcile_sessions()
        assert "agent-0" in attempts
        # Success clears the state; the next failure starts from the shortest delay again.
        refusing = False
        clock[0] += ob.RECORDER_ATTACH_BACKOFF_MAX_SECONDS * 2
        await manager._reconcile_sessions()
        assert not manager._attach_backoff
        # A vanished session leaves no state behind.
        refusing = True
        clock[0] += 1
        sessions["agent-1"] = 555
        await manager._reconcile_sessions()
        assert "agent-1" in manager._attach_backoff
        del sessions["agent-1"]
        await manager._reconcile_sessions()
        assert "agent-1" not in manager._attach_backoff

    asyncio.run(scenario())
