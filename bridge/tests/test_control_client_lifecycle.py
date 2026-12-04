"""Real control clients must leave when their backend dies, on macOS too."""
import asyncio
import errno
import os
from pathlib import Path
import pty
import select
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid

import pytest

BRIDGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BRIDGE))
from control_server import ControlConfig, TmuxControlBridge

BACKEND = """
import asyncio, signal, subprocess, sys
from pathlib import Path
from control_server import ControlConfig, TmuxControlBridge
async def main():
    # A backend launched under nohup passes ignored SIGHUP to its children.
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    bridge = TmuxControlBridge(ControlConfig('127.0.0.1', 0, 'probe', sys.argv[1],
                                            history_dir=Path(sys.argv[2])))
    if sys.argv[3] == 'during-start':
        async def pending(**kwargs):
            print('ready 0', flush=True)
            await asyncio.Event().wait()
        bridge._resolve_session_created = pending
    await bridge.start()
    holder = None
    if sys.argv[3] == 'inherited-master':
        holder = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'],
                                  pass_fds=(bridge.master_fd,), start_new_session=True,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL)
    print('ready ' + str(holder.pid if holder else 0), flush=True)
    await asyncio.to_thread(sys.stdin.readline)
    await bridge.stop()
asyncio.run(main())
"""


def eventually(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def isolated_tmux(tmp_path):
    tmux = shutil.which('tmux')
    if not tmux:
        pytest.skip('tmux is required')
    command = [tmux, '-L', 'occ-' + uuid.uuid4().hex[:8]]
    wrapper = tmp_path / 'tmux'
    wrapper.write_text('#!/bin/sh\nexec ' + shlex.join(command) + ' "$@"\n')
    wrapper.chmod(0o700)
    subprocess.run(command + ['-f', '/dev/null', 'new-session', '-d', '-s', 'probe',
                              '-e', 'CLAUDECODE=1'], check=True)
    try:
        yield command, wrapper, tmp_path
    finally:
        subprocess.run(command + ['kill-server'], check=False, capture_output=True)


def client_pids(command):
    result = subprocess.run(command + ['list-clients', '-F', '#{client_pid}'],
                            check=True, capture_output=True, text=True)
    return {int(pid) for pid in result.stdout.split()}


@pytest.mark.parametrize('shutdown', ['kill', 'kill-group', 'stalled-server',
                                    'inherited-master', 'during-start', 'terminate', 'stop'])
def test_backend_death_removes_only_its_control_client(isolated_tmux, shutdown):
    command, wrapper, tmp_path = isolated_tmux
    master, slave = pty.openpty()
    # Another user's control client on the very same session must survive.
    foreign = subprocess.Popen(command + ['-CC', 'attach', '-t', 'probe'],
                               stdin=slave, stdout=slave, stderr=slave,
                               start_new_session=True)
    os.close(slave)
    backend = None
    holder_pid = 0
    server_pid = int(subprocess.check_output(
        command + ['display-message', '-p', '#{pid}'], text=True).strip())
    try:
        assert eventually(lambda: foreign.pid in client_pids(command))
        for restart in range(3):
            backend = subprocess.Popen(
                [sys.executable, '-u', '-c', BACKEND, str(wrapper), str(tmp_path / 'history'), shutdown],
                cwd=BRIDGE, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, start_new_session=True,
            )
            # communicate with a timeout rather than hanging on a failed startup.
            assert select.select([backend.stdout], [], [], 10)[0], 'backend did not start'
            ready, holder = backend.stdout.readline().split()
            assert ready == 'ready'
            holder_pid = int(holder)
            assert eventually(lambda: len(client_pids(command) - {foreign.pid}) == 1)
            if shutdown == 'stop':
                backend.stdin.write('\n')
                backend.stdin.flush()
            elif shutdown == 'kill-group':
                os.killpg(backend.pid, signal.SIGKILL)
            elif shutdown == 'stalled-server':
                os.kill(server_pid, signal.SIGSTOP)
                try:
                    backend.kill()
                    backend.wait(timeout=5)
                finally:
                    os.kill(server_pid, signal.SIGCONT)
            else:
                backend.send_signal(signal.SIGTERM if shutdown in ('terminate', 'during-start')
                                    else signal.SIGKILL)
            backend.wait(timeout=5)
            backend.communicate(timeout=5)
            assert eventually(lambda: client_pids(command) == {foreign.pid}), (
                f'{shutdown}, restart {restart}: orphan control clients {client_pids(command) - {foreign.pid}}'
            )
            if holder_pid:
                # The independent lifetime channel works even with a live
                # holder of the PTY master; it did not merely time out.
                os.kill(holder_pid, 0)
                os.kill(holder_pid, signal.SIGKILL)
                holder_pid = 0
    finally:
        if backend is not None:
            if backend.poll() is None:
                backend.kill()
            backend.communicate(timeout=5)
        foreign.kill()
        foreign.wait(timeout=5)
        os.close(master)
        if holder_pid:
            os.kill(holder_pid, signal.SIGKILL)


@pytest.mark.parametrize('failure', ['pipe', 'popen'])
def test_startup_failure_closes_pty_and_lifetime_descriptors(monkeypatch, tmp_path, failure):
    descriptors = []
    openpty, pipe = pty.openpty, os.pipe

    def allocate_pty():
        pair = openpty()
        descriptors.extend(pair)
        return pair

    def allocate_pipe():
        if failure == 'pipe':
            raise OSError(errno.EMFILE, 'descriptor limit')
        pair = pipe()
        descriptors.extend(pair)
        return pair

    def fail_spawn(*args, **kwargs):
        raise OSError(errno.EMFILE, 'descriptor limit')

    monkeypatch.setattr(pty, 'openpty', allocate_pty)
    monkeypatch.setattr(os, 'pipe', allocate_pipe)
    monkeypatch.setattr(subprocess, 'Popen', fail_spawn)
    bridge = TmuxControlBridge(ControlConfig('127.0.0.1', 0, 'probe', 'tmux',
                                            history_dir=tmp_path))
    with pytest.raises(OSError, match='descriptor limit'):
        asyncio.run(bridge.start())
    assert bridge.master_fd is None and bridge._lifetime_fd is None
    for fd in descriptors:
        with pytest.raises(OSError) as error:
            os.fstat(fd)
        assert error.value.errno == errno.EBADF


def test_session_death_closes_guard_and_emits_one_incarnation_status(isolated_tmux):
    command, wrapper, tmp_path = isolated_tmux
    # Keep a queryable current session after probe dies; list-clients otherwise
    # reports "no current session" even when an empty server remains alive.
    subprocess.run(command + ['new-session', '-d', '-s', 'keeper',
                              '-e', 'CLAUDECODE=1', 'sleep 60'], check=True)

    async def scenario():
        bridge = TmuxControlBridge(ControlConfig('127.0.0.1', 0, 'probe', str(wrapper),
                                                history_dir=tmp_path / 'history'))
        events = []
        closed = asyncio.Event()

        async def broadcast(payload):
            if payload.get('state') == 'closed':
                events.append(payload)
                closed.set()

        bridge.broadcast = broadcast
        try:
            await bridge.start()
            assert len(client_pids(command)) == 1
            subprocess.run(command + ['kill-session', '-t', '=probe'], check=True)
            await asyncio.wait_for(closed.wait(), 5)
            assert events == [{
                'type': 'status', 'state': 'closed', 'session': 'probe',
                'incarnation': bridge._incarnation, 'sessionGone': True,
            }]
            assert asyncio.get_running_loop().remove_reader(bridge.master_fd) is False
            bridge._schedule_closed()
            await asyncio.sleep(0)
            assert len(events) == 1
            assert await asyncio.to_thread(eventually, lambda: bridge.process.poll() is not None)
            assert client_pids(command) == set()
        finally:
            await bridge.stop()
        assert bridge._lifetime_fd is None

    asyncio.run(scenario())


def test_stop_cleans_client_after_guard_sigkill_with_retained_master(isolated_tmux):
    command, wrapper, tmp_path = isolated_tmux
    master, slave = pty.openpty()
    foreign = subprocess.Popen(command + ['-CC', 'attach', '-t', 'probe'],
                               stdin=slave, stdout=slave, stderr=slave,
                               start_new_session=True)
    os.close(slave)

    async def scenario():
        bridge = TmuxControlBridge(ControlConfig('127.0.0.1', 0, 'probe', str(wrapper),
                                                history_dir=tmp_path / 'history'))
        holder = None
        try:
            await bridge.start()
            assert await asyncio.to_thread(eventually, lambda: len(client_pids(command)) == 2)
            holder = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],
                                      pass_fds=(bridge.master_fd,), start_new_session=True,
                                      stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL)
            bridge.process.kill()
            assert await asyncio.to_thread(eventually, lambda: bridge._guard_exit_state(bridge.process) is True)
            assert bridge.process.returncode is None
            assert len(client_pids(command)) == 2
            await bridge.stop()
            assert await asyncio.to_thread(eventually, lambda: client_pids(command) == {foreign.pid})
            assert holder.poll() is None, 'PTY holder must outlive client cleanup'
        finally:
            await bridge.stop()
            if holder is not None:
                if holder.poll() is None:
                    holder.kill()
                holder.wait(timeout=5)

    try:
        asyncio.run(scenario())
    finally:
        foreign.kill()
        foreign.wait(timeout=5)
        os.close(master)


@pytest.mark.parametrize('guard_already_dead', [False, True])
def test_repeated_stop_never_signals_a_reused_process_group(monkeypatch, tmp_path, guard_already_dead):
    bridge = TmuxControlBridge(ControlConfig('127.0.0.1', 0, 'probe', 'unused',
                                            history_dir=tmp_path, session_created=1))
    owner = 'owned'
    signals = []

    class Guard:
        pid = 424242
        returncode = -signal.SIGKILL if guard_already_dead else None

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            self.returncode = 0
            return 0

    bridge.process = Guard()
    monkeypatch.setattr(bridge, '_guard_exit_state', lambda proc: None if proc.returncode is not None else True)

    def killpg(pid, sig):
        if sig == 0:
            raise ProcessLookupError
        signals.append((owner, pid, sig))

    monkeypatch.setattr(os, 'killpg', killpg)

    async def scenario():
        nonlocal owner
        await bridge.stop()
        assert signals == ([] if guard_already_dead else [('owned', 424242, signal.SIGTERM), ('owned', 424242, signal.SIGKILL)])
        owner = 'foreign-reused-group'
        await bridge.stop()
        await bridge.stop()
        assert not [entry for entry in signals if entry[0] == owner]

    asyncio.run(scenario())


@pytest.mark.parametrize('denied_signal', [signal.SIGTERM, signal.SIGKILL])
def test_stop_still_flushes_history_when_group_signal_is_denied(monkeypatch, tmp_path, denied_signal):
    bridge = TmuxControlBridge(ControlConfig('127.0.0.1', 0, 'probe', 'unused',
                                            history_dir=tmp_path, session_created=1))
    flushed = []

    class DeadGuard:
        pid = 424242

        def poll(self):
            return -signal.SIGKILL

        def wait(self, timeout=None):
            return -signal.SIGKILL

    def killpg(pid, sig):
        if sig == 0:
            raise ProcessLookupError
        if sig == denied_signal:
            raise PermissionError(errno.EPERM, 'process group signal denied')

    async def flush_history():
        flushed.append(True)

    bridge.process = DeadGuard()
    monkeypatch.setattr(bridge, '_guard_exit_state', lambda proc: True)
    bridge.flush_history = flush_history
    monkeypatch.setattr(os, 'killpg', killpg)
    asyncio.run(bridge.stop())
    assert flushed == [True]


def test_denied_signals_cannot_make_guard_wait_block_history_flush(monkeypatch, tmp_path, capsys):
    bridge = TmuxControlBridge(ControlConfig('127.0.0.1', 0, 'probe', 'unused',
                                            history_dir=tmp_path, session_created=1))
    external_exit = threading.Event()
    waits = []
    flushed = []

    class StoppedGuard:
        pid = 424242

        def wait(self, timeout=None):
            waits.append(timeout)
            if timeout is not None:
                raise subprocess.TimeoutExpired('stopped guard', timeout)
            external_exit.wait()
            return 0

    def denied(*args):
        raise PermissionError(errno.EPERM, 'process group signal denied')

    async def flush_history():
        flushed.append(True)

    bridge.process = StoppedGuard()
    async def timed_out(_process, _timeout): return False
    monkeypatch.setattr(bridge, '_guard_exit_state', lambda proc: False)
    monkeypatch.setattr(bridge, '_wait_guard_without_reap', timed_out)
    bridge.flush_history = flush_history
    monkeypatch.setattr(os, 'killpg', denied)

    async def scenario():
        stopped = asyncio.create_task(bridge.stop())
        try:
            try:
                await asyncio.wait_for(asyncio.shield(stopped), 1)
            except asyncio.TimeoutError:
                pass
            finished_without_exit = stopped.done()
            flushed_without_exit = list(flushed)
        finally:
            # Release a broken implementation's blocking worker so the probe
            # fails cleanly rather than hanging pytest's executor shutdown.
            external_exit.set()
            await asyncio.wait_for(stopped, 2)
        assert finished_without_exit, 'stop required an external guard exit'
        assert flushed_without_exit == [True]

    asyncio.run(scenario())
    assert waits and all(timeout is not None and timeout > 0 for timeout in waits)
    assert '424242' in capsys.readouterr().err




def test_recorder_replacement_waits_for_the_guard_to_exit(tmp_path, monkeypatch):
    from orrery_backend import SessionBridgeManager, SessionState, SessionTmuxBridge

    class Guard:
        pid = 424242
        exited = False

        def wait(self, timeout):
            if not self.exited:
                raise subprocess.TimeoutExpired("fixture guard", timeout)
            return 0

    def deny(_pid, signum):
        if signum == 0 and guard.exited:
            raise ProcessLookupError
        raise PermissionError(errno.EPERM, "fixture signal denied")

    guard = Guard()
    started = []

    async def start(bridge):
        started.append(bridge)

    monkeypatch.setattr(os, "killpg", deny)
    monkeypatch.setattr(SessionTmuxBridge, '_guard_exit_state', staticmethod(lambda proc: proc.exited))
    monkeypatch.setattr(SessionTmuxBridge, "start", start)

    async def scenario():
        manager = SessionBridgeManager("unused", history_dir=tmp_path)
        old = SessionTmuxBridge(ControlConfig("127.0.0.1", 0, "probe", "unused",
                                            history_dir=tmp_path))
        old._closed = True
        old.process = guard
        manager.states["probe"] = SessionState(old)
        try:
            with pytest.raises(RuntimeError, match="guard"):
                await manager._ensure_bridge("probe")
            assert manager.states["probe"].bridge is old and old.process is guard
            assert started == []
            guard.exited = True
            replacement = await manager._ensure_bridge("probe")
            assert started == [replacement.bridge] and old.process is None
        finally:
            guard.exited = True
            await manager.close()

    asyncio.run(scenario())



def test_recorder_waits_for_the_control_child_after_its_guard_is_reaped(isolated_tmux, monkeypatch):
    from orrery_backend import SessionBridgeManager

    command, wrapper, tmp_path = isolated_tmux
    killpg = os.killpg

    async def scenario():
        manager = SessionBridgeManager(str(wrapper), history_dir=tmp_path / "history")
        holder = None
        pgid = None
        cleanup_group = False
        try:
            old = await manager._ensure_bridge("probe")
            pgid = old.bridge.process.pid
            children = await asyncio.to_thread(client_pids, command)
            assert len(children) == 1
            assert {os.getpgid(pid) for pid in children} == {pgid}
            holder = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(20)"],
                pass_fds=(old.bridge.master_fd,), start_new_session=True,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            old.bridge.process.kill()
            await asyncio.to_thread(old.bridge.process.wait, 3)
            assert await asyncio.to_thread(client_pids, command) == children
            cleanup_group = True

            def deny_group(pgid_arg, signum):
                if pgid_arg == pgid and signum != 0:
                    pytest.fail('signalled a group after its leader was reaped')
                return killpg(pgid_arg, signum)

            with monkeypatch.context() as patch:
                patch.setattr(os, "killpg", deny_group)
                with pytest.raises(RuntimeError, match="guard"):
                    await manager._ensure_bridge("probe")
                assert manager.states["probe"] is old
                assert await asyncio.to_thread(client_pids, command) == children

            killpg(pgid, signal.SIGKILL)
            cleanup_group = False

            assert await asyncio.to_thread(eventually, lambda: not client_pids(command))
            replacement = await manager._ensure_bridge("probe")
            assert replacement is not old and old.bridge.process is None
            assert len(await asyncio.to_thread(client_pids, command)) == 1
        finally:
            if cleanup_group:
                try:
                    killpg(pgid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            if holder is not None:
                holder.kill()
                holder.wait(timeout=5)
            await manager.close()

    asyncio.run(scenario())


def test_guard_retry_observes_without_signalling_recycled_group(monkeypatch, tmp_path):
    bridge = TmuxControlBridge(ControlConfig("127.0.0.1", 0, "probe", "unused", history_dir=tmp_path))
    class Guard:
        pid = 424242
        exited = False
        def wait(self, timeout=None):
            if not self.exited:
                raise subprocess.TimeoutExpired("fixture", timeout)
            return 0
    guard = Guard()
    bridge.process = guard
    monkeypatch.setattr(bridge, '_guard_exit_state', lambda proc: proc.exited)
    signals = []
    def killpg(pid, sig):
        assert pid == guard.pid
        if sig == 0:
            raise ProcessLookupError
        signals.append(sig)
        if guard.exited:
            pytest.fail("retry signalled a group after guard exit")
        raise PermissionError(errno.EPERM, "fixture denial")
    monkeypatch.setattr(os, "killpg", killpg)
    async def scenario():
        await bridge.stop()
        assert bridge.process is guard
        guard.exited = True
        await bridge.stop()
        assert bridge.process is None
        assert signals == [signal.SIGTERM, signal.SIGKILL]
    asyncio.run(scenario())


def test_replacement_restores_existing_window_claim_before_stop(tmp_path, monkeypatch):
    from orrery_backend import SessionBridgeManager, SessionState, SessionTmuxBridge
    from types import SimpleNamespace
    events = []
    async def scenario():
        manager = SessionBridgeManager("unused", history_dir=tmp_path)
        old = SessionTmuxBridge(ControlConfig("127.0.0.1", 0, "probe", "unused", session_created=1,
                                            history_dir=tmp_path))
        old.process = SimpleNamespace(poll=lambda: None)
        old.master_fd = 100  # synthetic; stop is mocked
        state = SessionState(bridge=old)
        state.claimed_windows["@1"] = SimpleNamespace()
        manager.states["probe"] = state
        async def restore(window, snapshot):
            assert window == "@1"
            assert snapshot is state.claimed_windows[window]
            events.append("restore")
            return True
        async def stop():
            events.append("stop")
            old.process = None
            old.master_fd = None
        async def start(_bridge):
            events.append("start")
        monkeypatch.setattr(old, "restore_window_size", restore)
        monkeypatch.setattr(old, "stop", stop)
        monkeypatch.setattr(SessionTmuxBridge, "start", start)
        new = await manager._ensure_bridge("probe", 2)
        assert new is not state
        assert not state.claimed_windows
        assert events == ["restore", "stop", "start"]
        await manager.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("reaped_before_stop", [True, False])
def test_first_cleanup_never_signals_recycled_group(tmp_path, monkeypatch, reaped_before_stop):
    class Guard:
        pid = 424242
        returncode = 0 if reaped_before_stop else None
        def poll(self):
            return self.returncode
        def wait(self, timeout=None):
            self.returncode = 0
            return 0
    guard = Guard()
    bridge = TmuxControlBridge(ControlConfig("127.0.0.1", 0, "probe", "unused",
                                              history_dir=tmp_path))
    bridge.process = guard
    foreign_signals = []
    def killpg(pid, sig):
        assert pid == guard.pid
        if sig == 0:
            raise ProcessLookupError
        if guard.returncode is not None:
            foreign_signals.append(sig)
    from types import SimpleNamespace
    def waitid(_idtype, pid, flags):
        assert pid == guard.pid
        assert flags & os.WNOWAIT
        if guard.returncode is not None:
            raise ChildProcessError
        # Dead but still owned: no PID reuse until actual wait() reaps it.
        return SimpleNamespace(si_pid=pid)
    monkeypatch.setattr(os, "waitid", waitid)
    monkeypatch.setattr(os, "killpg", killpg)
    asyncio.run(bridge.stop())
    assert not foreign_signals, f"signalled recycled group: {foreign_signals}"


@pytest.mark.parametrize("failure", [ChildProcessError, PermissionError, OSError])
def test_unknown_ownership_is_observation_only(tmp_path, monkeypatch, failure):
    class Guard:
        pid = 424242
        returncode = None
        def wait(self, timeout=None):
            self.returncode = 0
            return 0
    bridge = TmuxControlBridge(ControlConfig("127.0.0.1", 0, "probe", "unused", history_dir=tmp_path))
    bridge.process = Guard()
    def unavailable(*_args):
        raise failure("fixture ownership unavailable")
    def signal_group(pid, sig):
        if sig != 0:
            pytest.fail("signalled a group without proof of direct-child ownership")
        raise ProcessLookupError
    monkeypatch.setattr(os, "waitid", unavailable)
    monkeypatch.setattr(os, "killpg", signal_group)
    asyncio.run(bridge.stop())
    assert bridge.process is None
