"""Fleet main report tests without network or real services."""
from argparse import Namespace
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import fleet_role  # noqa: E402
import fleet_sync as sync  # noqa: E402

C, D, A = ("c" * 40, "d" * 40, "a" * 40)
CORE, TELEMETRY = "example/cockpit", "example/telemetry"
REPOSITORIES = {"cockpit": CORE, "telemetry": TELEMETRY}


@pytest.fixture(autouse=True)
def isolated_machine(tmp_path, monkeypatch):
    """No test reads or writes this machine's role or status."""
    monkeypatch.setenv("ORRERY_FLEET_ROLE_PATH", str(tmp_path / "role/fleet.json"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))


def machine(monkeypatch, tmp_path, *, role="main", dirty=""):
    root, telemetry = tmp_path / "core", tmp_path / "telemetry"
    calls = Namespace(installs=[], urls=[])
    fleet_role.write(role, "lab" if role == "sub" else None)

    def git(path, *args):
        if args[0] == "status":
            return dirty if path == telemetry else ""
        return C if path == root else D

    monkeypatch.setattr(sync, "installed_root", lambda: telemetry)
    monkeypatch.setattr(sync, "git", git)
    monkeypatch.setattr(sync, "repository", lambda path, remote: CORE if path == root else TELEMETRY)
    monkeypatch.setattr(sync, "local_health", lambda *args: {"commit": C})
    monkeypatch.setattr(sync, "get_json", lambda url, timeout=5: {"name": "orrery-telemetry", "commit": D})
    monkeypatch.setattr(sync.subprocess, "run", lambda command, **kw: calls.installs.append(command))
    args = Namespace(cockpit_root=root, cockpit_remote="origin", telemetry_remote="origin",
                     apply=True, port=8791, telemetry_port=8770)
    return args, calls


@pytest.mark.parametrize("role", ["off", "sub"])
def test_only_the_main_looks_or_reports(monkeypatch, tmp_path, role):
    args, _ = machine(monkeypatch, tmp_path, role=role)
    for name in ("git", "get_json", "installed_root"):
        monkeypatch.setattr(sync, name, lambda *a, **kw: pytest.fail("must not look or act"))
    sync.run(args)
    assert not fleet_role.status_path().exists()


def test_main_reports_what_it_runs_and_never_installs(tmp_path, monkeypatch):
    args, calls = machine(monkeypatch, tmp_path, role="main")
    monkeypatch.setattr(sync, "require_on_remote_master", lambda *a: None)
    sync.run(args)
    data = json.loads(fleet_role.status_path().read_text())
    assert data["status"] == "current" and data["running_cockpit"] == C
    assert data["installed"] == data["released"] == {"cockpit": C, "telemetry": D}
    assert data["repositories"] == REPOSITORIES
    assert calls.installs == [] and calls.urls == []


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
        sync.run(args)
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


@pytest.mark.parametrize("version, reason", [
    ({"name": "orrery-telemetry"}, "could not be verified"),
    ({"name": "orrery-telemetry", "commit": "previous"}, "could not be verified"),
    ({"name": "orrery-telemetry", "commit": A}, "behind its installed revision")])
def test_main_reports_only_the_running_telemetry_version(tmp_path, monkeypatch, version, reason):
    args, _ = machine(monkeypatch, tmp_path)
    monkeypatch.setattr(sync, "require_on_remote_master", lambda *a: None)
    monkeypatch.setattr(sync, "get_json", lambda url, timeout=5: version)
    with pytest.raises(sync.Deferred, match=reason):
        sync.run(args)
    assert not fleet_role.status_path().exists()


def test_work_started_during_the_checks_is_seen(tmp_path, monkeypatch):
    args, _ = machine(monkeypatch, tmp_path)
    clean = sync.git

    def work_starts(*a):
        monkeypatch.setattr(sync, "git", lambda path, *cmd: " M x" if cmd[0] == "status" else clean(path, *cmd))
    monkeypatch.setattr(sync, "require_on_remote_master", work_starts)
    with pytest.raises(sync.Deferred, match="uncommitted"):
        sync.run(args)
    assert not fleet_role.status_path().exists()


@pytest.mark.parametrize("new_role", ["off", "sub"])
def test_a_role_change_during_a_run_leaves_no_current_report(tmp_path, monkeypatch, new_role):
    args, _ = machine(monkeypatch, tmp_path)
    monkeypatch.setattr(sync, "require_on_remote_master",
                        lambda *a: fleet_role.write(new_role, "lab" if new_role == "sub" else None))
    sync.run(args)
    assert not fleet_role.status_path().exists()


def test_off_removes_a_report_left_behind(tmp_path, monkeypatch):
    args, _ = machine(monkeypatch, tmp_path, role="off")
    fleet_role.status_path().parent.mkdir(parents=True)
    fleet_role.status_path().write_text('{"status":"current"}')
    sync.run(args)
    assert not fleet_role.status_path().exists()


def test_untracked_files_count_even_when_git_is_told_to_hide_them(tmp_path):
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    subprocess.check_call(["git", "init", "-q", str(tmp_path)], env=env)
    subprocess.check_call(["git", "-C", str(tmp_path), "config", "status.showUntrackedFiles", "no"], env=env)
    (tmp_path / "work").write_text("unsaved")
    assert sync.uncommitted(tmp_path)
