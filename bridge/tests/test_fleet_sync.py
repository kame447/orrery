"""Fleet role and main/sub update policy tests without network or real services."""
from argparse import Namespace
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import fleet_ci as ci  # noqa: E402
import fleet_role  # noqa: E402
import fleet_sync as sync  # noqa: E402

A, B, C, D = (c * 40 for c in "abcd")
CORE, TELEMETRY = "example/cockpit", "example/telemetry"
REPOSITORIES = {"cockpit": CORE, "telemetry": TELEMETRY}


@pytest.fixture(autouse=True)
def isolated_machine(tmp_path, monkeypatch):
    """No test reads or writes this machine's role or status."""
    monkeypatch.setenv("ORRERY_FLEET_ROLE_PATH", str(tmp_path / "role/fleet.json"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))


def run_row(repo, sha, conclusion="success", **extra):
    return {"id": 1, "head_sha": sha, "head_branch": "master", "event": "push",
            "head_repository": {"full_name": repo}, "created_at": "2026-01-01T00:00:00Z",
            "status": "completed", "conclusion": conclusion, **extra}


@pytest.mark.parametrize("state, green", [("success", True), ("failure", False),
                                          ("cancelled", False), (None, False)])
def test_ci_gate_requires_a_successful_push_run_for_the_exact_commit(state, green):
    assert ci.green_revision(CORE, A, lambda _: {"workflow_runs": [run_row(CORE, A, state)]}) is green
    assert ci.green_revision(CORE, B, lambda _: {"workflow_runs": [run_row(CORE, A)]}) is False


def test_ci_gate_refuses_old_green_run_after_newer_failure():
    old = run_row(CORE, A)
    new = {**old, "id": 2, "created_at": "2026-01-02T00:00:00Z", "conclusion": "failure"}
    assert ci.green_revision(CORE, A, lambda _: {"workflow_runs": [old, new]}) is False


def test_off_does_nothing_even_when_scheduled(monkeypatch, tmp_path):
    for name in ("git", "get_json", "installed_root"):
        monkeypatch.setattr(sync, name, lambda *args, **kw: pytest.fail("off must not look or act"))
    monkeypatch.setattr(sync.subprocess, "run", lambda *args, **kw: pytest.fail("must not run"))
    sync.run(Namespace(apply=True, retry=False), tmp_path / "state.json")
    assert not fleet_role.status_path().exists() and not (tmp_path / "state.json").exists()


def main_status(**changes):
    return {"schema": 1, "role": "main", "status": "current", "checked_at": int(time.time()), "running_cockpit": A,
            "installed": {"cockpit": A, "telemetry": B}, "released": {"cockpit": A, "telemetry": B},
            "repositories": dict(REPOSITORIES), "reason": None, **changes}


def machine(monkeypatch, tmp_path, *, role="sub", status=None, dirty="", exit_code=0, green=True):
    """A machine that passes every local check, following a fake main."""
    root, telemetry = tmp_path / "core", tmp_path / "telemetry"
    calls = Namespace(installs=[], urls=[], dashboard=D)
    fleet_role.write(role, "lab" if role == "sub" else None)
    state = {"payload": {"fleet_sync": main_status()} if status is None else status}

    def git(path, *args):
        if args[0] == "status":
            return dirty if path == telemetry else ""
        return C if path == root else D

    def get_json(url, timeout=5):
        if url.endswith("/api/version"):
            return {"name": "orrery-telemetry", "commit": calls.dashboard}
        calls.urls.append(url)
        if isinstance(state["payload"], Exception):
            raise state["payload"]
        return state["payload"]

    def run(command, **kwargs):
        calls.installs.append(command)
        if exit_code:
            raise subprocess.CalledProcessError(exit_code, command)

    monkeypatch.setattr(sync, "installed_root", lambda: telemetry)
    monkeypatch.setattr(sync, "git", git)
    monkeypatch.setattr(sync, "repository", lambda path, remote: CORE if path == root else TELEMETRY)
    monkeypatch.setattr(sync, "get_json", get_json)
    monkeypatch.setattr(sync, "green_revision", lambda repo, sha: green)
    monkeypatch.setattr(sync, "local_health", lambda *args: {"commit": C})
    monkeypatch.setattr(sync, "require_idle", lambda *args: None)
    monkeypatch.setattr(sync.subprocess, "run", run)
    args = Namespace(cockpit_root=root, cockpit_remote="origin", telemetry_remote="origin",
                     apply=True, retry=False, port=8791, telemetry_port=8770)
    return args, calls


def refused(args, tmp_path, reason):
    with pytest.raises(sync.Deferred, match=reason):
        sync.run(args, tmp_path / "state.json")
    assert not (tmp_path / "state.json").exists()


def test_sub_takes_only_two_commits_from_the_main(tmp_path, monkeypatch):
    hostile = main_status(remote="evil", url="https://example.com/evil.git", command="rm",
                          cockpit_remote="evil")
    hostile["installed"]["extra"] = "--upload-pack=x"
    args, calls = machine(monkeypatch, tmp_path, status={"fleet_sync": hostile, "cockpit_remote": "evil"},
                          exit_code=3)
    refused(args, tmp_path, "before anything was changed")
    command = calls.installs[0]
    assert command[2:] == ["--mail", "keep", "--cockpit-commit", A, "--telemetry-commit", B,
                           "--cockpit-remote", "origin", "--telemetry-remote", "origin"]
    assert calls.urls == ["http://127.0.0.1:8791/telemetry/peer-relay/lab/api/machine-resources"]


@pytest.mark.parametrize("changes, reason", [
    ({"repositories": {"cockpit": "evil/cockpit", "telemetry": TELEMETRY}}, "different repositories"),
    ({"repositories": None}, "different repositories"),
    ({"installed": {"cockpit": "master", "telemetry": B}}, "not ready"),
    ({"installed": {"cockpit": A}}, "not ready"),
    ({"released": {"cockpit": C, "telemetry": B}}, "not ready"),
    ({"running_cockpit": C}, "not ready"),
    ({"running_cockpit": None}, "not ready"),
    ({"status": "deferred"}, "not ready"),
    ({"status": "failed"}, "not ready"),
    ({"status": "updating"}, "not ready"),
    ({"checked_at": 1}, "no fresh status"),
    ({"checked_at": int(time.time()) + 3600}, "no fresh status"),
    ({"checked_at": "now"}, "no fresh status"),
    ({"schema": 2}, "no fresh status"),
    ({"role": "sub"}, "does not report that it is the main"),
    ({"role": "off"}, "does not report that it is the main"),
    ({"role": None}, "does not report that it is the main"),
])
def test_sub_ignores_a_main_that_is_stale_or_not_ready(tmp_path, monkeypatch, changes, reason):
    args, calls = machine(monkeypatch, tmp_path, status={"fleet_sync": main_status(**changes)})
    refused(args, tmp_path, reason)
    assert calls.installs == []


@pytest.mark.parametrize("running, deferred", [
    (None, False),  # Older machine-resources replies have no commits.
    ({"cockpit": A, "telemetry": B}, False),
    ({"telemetry": B}, False),  # An older or unknown cockpit is omitted.
    ({"cockpit": C, "telemetry": B}, True),
    ({"cockpit": A, "telemetry": D}, True),
    ({"telemetry": D}, True),  # A partial report can still contradict the target.
])
def test_main_report_must_not_disagree_with_running_commits(monkeypatch, running, deferred):
    payload = {"fleet_sync": main_status()}
    if running is not None:
        payload["commits"] = running
    monkeypatch.setattr(sync, "get_json", lambda *args, **kw: payload)
    if deferred:
        with pytest.raises(sync.Deferred, match="main machine is not ready to be followed"):
            sync.main_target(8791, "lab", REPOSITORIES)
    else:
        assert sync.main_target(8791, "lab", REPOSITORIES) == {"cockpit": A, "telemetry": B}


@pytest.mark.parametrize("payload, reason", [
    (OSError("offline"), "unavailable"), (ValueError("not json"), "unavailable"),
    ({"ok": False}, "no fresh status"), ([], "no fresh status")])
def test_sub_does_nothing_when_the_main_cannot_be_read(tmp_path, monkeypatch, payload, reason):
    args, calls = machine(monkeypatch, tmp_path, status=payload)
    refused(args, tmp_path, reason)
    assert calls.installs == [] and len(calls.urls) == 1, "there is no other release source"


@pytest.mark.parametrize("green", [False, OSError("rate limited")])
def test_sub_requires_ci_for_the_main_version(tmp_path, monkeypatch, green):
    args, calls = machine(monkeypatch, tmp_path)

    def check(repo, sha):
        if isinstance(green, Exception):
            raise green
        return green
    monkeypatch.setattr(sync, "green_revision", check)
    refused(args, tmp_path, "CI")
    assert calls.installs == []


@pytest.mark.parametrize("roster", [{"scope": "live", "agents": [{"running": True}]},
                                    {"scope": "live", "agents": [{"act_state": "waiting"}]},
                                    {"scope": "all", "agents": []}, {}])
def test_busy_or_unverifiable_roster_defers(monkeypatch, roster):
    monkeypatch.setattr(sync, "get_json", lambda url: roster)
    with pytest.raises(sync.Deferred):
        sync.require_idle(8791)


@pytest.mark.parametrize("rows", [[], [{"program": "orrery-muse"}, {"program": "orrery-dot"}]])
def test_idle_machine_and_resident_event_sinks_allow_an_update(monkeypatch, rows):
    monkeypatch.setattr(sync, "get_json", lambda url: {"scope": "live", "agents": rows})
    sync.require_idle(8791)


@pytest.mark.parametrize("other", [{"program": "claude-code"}, {"program": ""}, {"name": "Muse"}, "Muse"])
def test_any_other_row_beside_the_residents_still_defers(monkeypatch, other):
    rows = [{"program": "orrery-muse"}, other]
    monkeypatch.setattr(sync, "get_json", lambda url: {"scope": "live", "agents": rows})
    with pytest.raises(sync.Deferred):
        sync.require_idle(8791)


def test_busy_machine_never_calls_installer(tmp_path, monkeypatch):
    args, calls = machine(monkeypatch, tmp_path)
    monkeypatch.setattr(sync, "require_idle", lambda *a: (_ for _ in ()).throw(sync.Deferred("busy")))
    refused(args, tmp_path, "busy")
    assert calls.installs == []


def test_local_changes_wait_without_calling_installer(tmp_path, monkeypatch):
    args, calls = machine(monkeypatch, tmp_path, dirty=" M bin/lib/x.py")
    refused(args, tmp_path, "uncommitted")
    assert calls.installs == []


def test_refusal_before_any_change_is_retried_next_cycle(tmp_path, monkeypatch):
    args, calls = machine(monkeypatch, tmp_path, exit_code=3)
    for _ in range(2):
        refused(args, tmp_path, "before anything was changed")
    assert len(calls.installs) == 2


def test_refusal_keeps_an_earlier_failure_for_review(tmp_path, monkeypatch):
    args, _ = machine(monkeypatch, tmp_path, exit_code=3)
    state = tmp_path / "state.json"
    sync.write_state(state, status="failed", previous={"cockpit": C, "telemetry": D})
    args.retry = True
    with pytest.raises(sync.Deferred):
        sync.run(args, state)
    assert sync.read_state(state)["status"] == "failed"


def test_failed_install_stops_automatic_retries(tmp_path, monkeypatch):
    args, calls = machine(monkeypatch, tmp_path, exit_code=1)
    state = tmp_path / "state.json"
    with pytest.raises(subprocess.CalledProcessError):
        sync.run(args, state)
    with pytest.raises(sync.Deferred, match="operator review"):
        sync.run(args, state)
    assert len(calls.installs) == 1
    assert calls.installs[0][calls.installs[0].index("--mail") + 1] == "keep"
    assert sync.read_state(state)["previous"] == {"cockpit": C, "telemetry": D}


def test_retry_leaves_a_pending_restart_overtaken_by_a_manual_update(tmp_path, monkeypatch):
    args, calls = machine(monkeypatch, tmp_path, exit_code=3)
    state = tmp_path / "state.json"
    sync.write_state(state, status="pending_restart", target={"cockpit": A, "telemetry": B},
                     previous={"cockpit": C, "telemetry": D})
    with pytest.raises(ValueError, match="checkouts changed"):
        sync.run(args, state)
    args.retry = True
    with pytest.raises(sync.Deferred, match="before anything was changed"):
        sync.run(args, state)
    assert len(calls.installs) == 1


def test_missing_systemd_unit_never_stops_the_cockpit(tmp_path, monkeypatch):
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        return subprocess.CompletedProcess(command, 1)

    monkeypatch.setattr(sync.sys, "platform", "linux")
    monkeypatch.setattr(sync, "local_health", lambda *args: {"commit": C})
    monkeypatch.setattr(sync, "require_idle", lambda *args: None)
    monkeypatch.setattr(sync.subprocess, "run", run)
    with pytest.raises(sync.Deferred, match="not installed"):
        sync.restart_cockpit(Namespace(restart="systemd", port=8791), tmp_path, A)
    assert commands == [["systemctl", "--user", "cat", "orrery-cockpit.service"]]


def test_main_reports_what_it_runs_and_never_installs(tmp_path, monkeypatch):
    args, calls = machine(monkeypatch, tmp_path, role="main")
    monkeypatch.setattr(sync, "require_on_remote_master", lambda *a: None)
    sync.run(args, tmp_path / "state.json")
    data = json.loads(fleet_role.status_path().read_text())
    assert data["status"] == "current" and data["running_cockpit"] == C
    assert data["installed"] == data["released"] == {"cockpit": C, "telemetry": D}
    assert data["repositories"] == REPOSITORIES
    assert calls.installs == [] and calls.urls == [] and not (tmp_path / "state.json").exists()


@pytest.mark.parametrize("case, reason", [("dirty", "uncommitted"), ("stale", "not yet running"),
                                          ("unpublished", "not on the release remote")])
def test_main_publishes_nothing_a_sub_could_not_install(tmp_path, monkeypatch, case, reason):
    args, _ = machine(monkeypatch, tmp_path, role="main", dirty=" M x" if case == "dirty" else "")

    def on_master(path, remote, commit):
        if case == "unpublished":
            raise sync.Deferred("local commits are not on the release remote")
    monkeypatch.setattr(sync, "require_on_remote_master", on_master)
    if case == "stale":
        monkeypatch.setattr(sync, "local_health", lambda *a: {"commit": A})
    with pytest.raises(sync.Deferred, match=reason):
        sync.run(args, tmp_path / "state.json")
    assert not fleet_role.status_path().exists()


def test_release_remote_ancestry_uses_real_git(tmp_path):
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}

    def git(path, *args):
        return subprocess.check_output(["git", "-C", str(path), "-c", "user.name=t",
                                        "-c", "user.email=t@example.invalid", *args],
                                       env=env, text=True).strip()
    bare, work = tmp_path / "remote.git", tmp_path / "work"
    git(tmp_path, "init", "-q", "--bare", "-b", "master", str(bare))
    git(tmp_path, "clone", "-q", str(bare), str(work))
    git(work, "commit", "-q", "--allow-empty", "-m", "shared")
    git(work, "push", "-q", "origin", "HEAD:master")
    sync.require_on_remote_master(work, "origin", git(work, "rev-parse", "HEAD"))
    git(work, "commit", "-q", "--allow-empty", "-m", "production only")
    with pytest.raises(sync.Deferred, match="not on the release remote"):
        sync.require_on_remote_master(work, "origin", git(work, "rev-parse", "HEAD"))
    with pytest.raises(sync.Deferred, match="unavailable"):
        sync.require_on_remote_master(work, "nowhere", git(work, "rev-parse", "HEAD"))


def test_check_only_reports_a_deferral(tmp_path, monkeypatch, capsys):
    def unavailable(args, state_path):
        raise sync.Deferred("main machine is unavailable")
    monkeypatch.setattr(sync, "run", unavailable)
    monkeypatch.setattr(sync.sys, "argv", ["fleet_sync.py"])
    sync.main()
    assert "main machine is unavailable" in capsys.readouterr().out
    assert not fleet_role.status_path().exists()


def test_scheduler_uses_local_explicit_arguments(tmp_path, monkeypatch):
    import fleet_schedule as scheduler
    import plistlib
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    args = Namespace(cockpit_root=tmp_path / "space here", cockpit_remote="fork",
                     telemetry_remote="fork", port=8791, telemetry_port=8770)
    files, _ = scheduler.definitions(args, "linux", tmp_path)
    service = next(v.decode() for k, v in files.items() if k.suffix == ".service")
    assert "--apply" in service and "--restart" in service and '"systemd"' in service
    assert "space here/scripts/fleet_sync.py" in service
    files, logs = scheduler.definitions(args, "darwin", tmp_path)
    plist = plistlib.loads(next(iter(files.values())))
    assert plist["StartInterval"] == 300
    assert plist["ProgramArguments"][-3:] == ["--restart", "desktop", "--apply"]
    assert logs.is_relative_to(tmp_path)


def test_status_report_omits_paths_and_dry_run():
    args = Namespace(apply=False, role=fleet_role.read())
    sync.report(args, "deferred", current={"cockpit": A, "telemetry": B})
    assert not sync.status_path().exists()
    args.apply = True
    sync.report(args, "deferred", current={"cockpit": A, "telemetry": B},
                target={"cockpit": C, "telemetry": D}, repositories=REPOSITORIES,
                running=A, reason="live agent sessions exist; update deferred")
    data = json.loads(sync.status_path().read_text())
    assert data["status"] == "deferred"
    assert data["installed"]["cockpit"] == A and data["released"]["telemetry"] == D
    assert data["running_cockpit"] == A and data["repositories"] == REPOSITORIES
    assert "root" not in data
    sync.report(args, "current", current={"cockpit": C, "telemetry": D},
                target={"cockpit": C, "telemetry": D}, running=C)
    assert sync.read_state(sync.status_path())["repositories"] == REPOSITORIES


@pytest.mark.parametrize("version, reason", [
    ({"name": "orrery-telemetry"}, "could not be verified"),
    ({"name": "orrery-telemetry", "commit": "previous"}, "could not be verified"),
    ({"name": "orrery-telemetry", "commit": A}, "behind its installed revision")])
def test_main_reports_only_the_running_telemetry_version(tmp_path, monkeypatch, version, reason):
    args, _ = machine(monkeypatch, tmp_path, role="main")
    monkeypatch.setattr(sync, "require_on_remote_master", lambda *a: None)
    monkeypatch.setattr(sync, "get_json", lambda url, timeout=5: version)
    with pytest.raises(sync.Deferred, match=reason):
        sync.run(args, tmp_path / "state.json")
    assert not fleet_role.status_path().exists()


def test_work_started_during_the_checks_is_seen(tmp_path, monkeypatch):
    args, _ = machine(monkeypatch, tmp_path, role="main")
    clean = sync.git

    def work_starts(*a):
        monkeypatch.setattr(sync, "git", lambda path, *cmd: " M x" if cmd[0] == "status" else clean(path, *cmd))
    monkeypatch.setattr(sync, "require_on_remote_master", work_starts)
    with pytest.raises(sync.Deferred, match="uncommitted"):
        sync.run(args, tmp_path / "state.json")
    assert not fleet_role.status_path().exists()


@pytest.mark.parametrize("new_role", ["off", "sub"])
def test_a_role_change_during_a_run_leaves_no_current_report(tmp_path, monkeypatch, new_role):
    args, _ = machine(monkeypatch, tmp_path, role="main")
    monkeypatch.setattr(sync, "require_on_remote_master",
                        lambda *a: fleet_role.write(new_role, "lab" if new_role == "sub" else None))
    sync.run(args, tmp_path / "state.json")
    assert not fleet_role.status_path().exists()


def test_off_removes_a_report_left_behind(tmp_path, monkeypatch):
    args, _ = machine(monkeypatch, tmp_path, role="off")
    fleet_role.status_path().parent.mkdir(parents=True)
    fleet_role.status_path().write_text('{"status":"current"}')
    sync.run(args, tmp_path / "state.json")
    assert not fleet_role.status_path().exists()


def test_switching_off_during_the_checks_starts_no_update(tmp_path, monkeypatch):
    args, calls = machine(monkeypatch, tmp_path)

    def switched_off(repo, sha):
        fleet_role.write("off")
        return True
    monkeypatch.setattr(sync, "green_revision", switched_off)
    refused(args, tmp_path, "role changed")
    assert calls.installs == []
    assert not fleet_role.status_path().exists()


@pytest.mark.parametrize("running, installs", [(B, 0), (D, 1), (None, 0)])
@pytest.mark.parametrize("recorded", [True, False])
def test_sub_at_the_main_commits_still_checks_the_running_dashboard(
        tmp_path, monkeypatch, running, installs, recorded):
    args, calls = machine(monkeypatch, tmp_path, exit_code=3)
    pair = {"cockpit": A, "telemetry": B}
    monkeypatch.setattr(sync, "git", lambda path, *a: "" if a[0] == "status"
                        else (A if path.name == "core" else B))
    monkeypatch.setattr(sync, "local_health", lambda *a: {"commit": A})
    state = tmp_path / "state.json"
    if recorded:
        sync.write_state(state, status="current", target=pair, previous=pair)
    calls.dashboard = running
    if running is None:
        with pytest.raises(sync.Deferred, match="update this machine manually once"):
            sync.run(args, state)
    elif installs or not recorded:
        with pytest.raises(sync.Deferred, match="before anything was changed"):
            sync.run(args, state)
    else:
        sync.run(args, state)
    assert len(calls.installs) == (0 if running is None else 1 if installs or not recorded else 0)


def test_ci_is_required_for_both_commits_even_when_one_is_unchanged(tmp_path, monkeypatch):
    args, calls = machine(monkeypatch, tmp_path, status={"fleet_sync": main_status(
        installed={"cockpit": A, "telemetry": D}, released={"cockpit": A, "telemetry": D})})
    asked = []
    monkeypatch.setattr(sync, "green_revision",
                        lambda repo, sha: asked.append((repo, sha)) or repo != TELEMETRY)
    refused(args, tmp_path, "CI has not passed")
    assert asked == [(CORE, A), (TELEMETRY, D)] and calls.installs == []


@pytest.mark.parametrize("appears, reason", [("agent", "busy"), ("file", "uncommitted")])
def test_work_that_appears_while_waiting_for_ci_stops_the_update(tmp_path, monkeypatch, appears, reason):
    args, calls = machine(monkeypatch, tmp_path)
    clean = sync.git

    def waiting(repo, sha):
        if appears == "agent":
            monkeypatch.setattr(sync, "require_idle",
                                lambda *a: (_ for _ in ()).throw(sync.Deferred("busy")))
        else:
            monkeypatch.setattr(sync, "git",
                                lambda path, *a: " M x" if a[0] == "status" else clean(path, *a))
        return True
    monkeypatch.setattr(sync, "green_revision", waiting)
    refused(args, tmp_path, reason)
    assert calls.installs == []


def test_every_report_says_the_role_it_was_written_under(tmp_path, monkeypatch):
    args, _ = machine(monkeypatch, tmp_path, role="main")
    monkeypatch.setattr(sync, "require_on_remote_master", lambda *a: None)
    sync.run(args, tmp_path / "state.json")
    assert json.loads(fleet_role.status_path().read_text())["role"] == "main"


def restarting(monkeypatch, tmp_path, *, loads=0, starts=(0,), switch_off=False):
    """A systemd restart whose old cockpit runs until it is stopped."""
    args, _ = machine(monkeypatch, tmp_path)
    args.restart, args.role = "systemd", fleet_role.read()
    commands, running, results = [], [C], list(starts)
    monkeypatch.setattr(sync.sys, "platform", "linux")
    monkeypatch.setattr(sync.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(sync, "local_health",
                        lambda *a: {"commit": running[0], "boot": "1", "runtime": {}})

    def run(command, **kwargs):
        step = "load" if command[1] == "-c" else command[2]
        commands.append(step)
        if step == "cat" and switch_off:
            fleet_role.write("off")
        if step == "stop":
            running[0] = None
            return subprocess.CompletedProcess(command, 0, stdout='{"state":"stopped"}')
        if step == "start":
            if results.pop(0):
                raise subprocess.CalledProcessError(1, command)
            running[0] = A
        return subprocess.CompletedProcess(command, loads if step == "load" else 0)
    monkeypatch.setattr(sync.subprocess, "run", run)
    return args, commands


def test_a_cockpit_that_cannot_load_leaves_the_old_one_running(tmp_path, monkeypatch):
    args, commands = restarting(monkeypatch, tmp_path, loads=1)
    with pytest.raises(sync.Deferred, match="cannot start"):
        sync.restart_cockpit(args, tmp_path / "core", A)
    assert commands == ["cat", "load"]


def test_switching_off_before_the_stop_keeps_the_cockpit(tmp_path, monkeypatch):
    args, commands = restarting(monkeypatch, tmp_path, switch_off=True)
    with pytest.raises(sync.RoleChanged):
        sync.restart_cockpit(args, tmp_path / "core", A)
    assert "stop" not in commands


@pytest.mark.parametrize("starts, fails", [((1, 0), False), ((1, 1, 1), True)])
def test_only_the_start_is_retried_after_a_stop(tmp_path, monkeypatch, starts, fails):
    args, commands = restarting(monkeypatch, tmp_path, starts=starts)
    if fails:
        with pytest.raises(RuntimeError, match="did not start"):
            sync.restart_cockpit(args, tmp_path / "core", A)
    else:
        sync.restart_cockpit(args, tmp_path / "core", A)
    assert commands.count("stop") == 1 and commands.count("start") == len(starts)


def test_untracked_files_count_even_when_git_is_told_to_hide_them(tmp_path):
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    subprocess.check_call(["git", "init", "-q", str(tmp_path)], env=env)
    subprocess.check_call(["git", "-C", str(tmp_path), "config", "status.showUntrackedFiles", "no"], env=env)
    (tmp_path / "work").write_text("unsaved")
    assert sync.uncommitted(tmp_path)


def test_the_load_check_accepts_this_backend_and_refuses_a_broken_one(tmp_path):
    assert sync.backend_loads(sys.executable, Path(__file__).resolve().parents[2])
    (tmp_path / "bridge").mkdir()
    (tmp_path / "bridge/orrery_backend.py").write_text("def broken(:\n")
    assert not sync.backend_loads(sys.executable, tmp_path)
    assert not sync.backend_loads(str(tmp_path / "no-python"), tmp_path)


@pytest.mark.parametrize("running", [None, "abc"])
def test_sub_with_an_unknown_running_telemetry_does_not_follow_a_newer_main(tmp_path, monkeypatch, running):
    args, calls = machine(monkeypatch, tmp_path)
    calls.dashboard = running
    refused(args, tmp_path, "update this machine manually once")
    assert calls.installs == []
