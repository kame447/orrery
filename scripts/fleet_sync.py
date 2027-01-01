#!/usr/bin/env python3
"""Opt-in fleet sync: sub machines follow the version the main machine runs.

No peer can instruct this process to install code. The operator selects the role,
the main peer, and the local Git remotes. A sub takes only two commit IDs from
the main; it fetches from its own remotes and checks their CI itself.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bridge"))
import fleet_role
from fleet_ci import COMMIT, REPOSITORY, green_revision
from fleet_role import status_path

REMOTE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
GITHUB_URL = re.compile(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([A-Za-z0-9-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?")
# update.sh: a pinned update was refused before either checkout changed.
UPDATE_REFUSED = 3
# Resident event sinks: an update neither stops nor restarts them.
RESIDENT_PROGRAMS = ("orrery-muse", "orrery-dot")
# The main reports every cycle (5 minutes); older reports are not followed.
MAIN_STATUS_MAX_AGE = 900
# systemctl start is tried this often before the restart counts as failed.
START_ATTEMPTS = 3


class Deferred(Exception):
    pass


class RoleChanged(Deferred):
    """The operator changed the role during this run. Never part of a report."""


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True, timeout=30).strip()


def uncommitted(path):
    """Changed and untracked files, whatever the user's Git settings hide."""
    return git(path, "status", "--porcelain", "--untracked-files=all")


def repository(root, remote):
    if not REMOTE.fullmatch(remote):
        raise ValueError("invalid remote name")
    match = GITHUB_URL.fullmatch(git(root, "remote", "get-url", remote))
    if not match or not REPOSITORY.fullmatch(match[1]):
        raise ValueError("selected remote must be a GitHub repository URL")
    return match[1]


def get_json(url, timeout=5):
    with urllib.request.urlopen(url, timeout=timeout) as response:
        body = response.read(1024 * 1024 + 1)
    if len(body) > 1024 * 1024:
        raise ValueError("response exceeds limit")
    return json.loads(body)


def commit_pair(value):
    if not isinstance(value, dict):
        return None
    pair = {key: value.get(key) for key in ("cockpit", "telemetry")}
    if all(isinstance(sha, str) and COMMIT.fullmatch(sha) for sha in pair.values()):
        return pair
    return None


def main_target(port, peer, repositories):
    """The commit pair the chosen main machine reports running, through our own cockpit."""
    try:
        payload = get_json(
            f"http://127.0.0.1:{port}/telemetry/peer-relay/{peer}/api/machine-resources", timeout=10)
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise Deferred("main machine is unavailable") from exc
    status = payload.get("fleet_sync") if isinstance(payload, dict) else None
    if (not isinstance(status, dict) or status.get("schema") != 1
            or type(status.get("checked_at")) is not int
            or not -120 <= time.time() - status["checked_at"] <= MAIN_STATUS_MAX_AGE):
        raise Deferred("main machine has no fresh status")
    # A sub also reports what it runs; only a machine set as main is followed.
    if status.get("role") != "main":
        raise Deferred("main machine does not report that it is the main")
    installed = commit_pair(status.get("installed"))
    if (status.get("status") != "current" or installed is None
            or commit_pair(status.get("released")) != installed
            or status.get("running_cockpit") != installed["cockpit"]):
        raise Deferred("main machine is not ready to be followed")
    theirs = status.get("repositories")
    if not isinstance(theirs, dict) or any(
            str(theirs.get(key)).lower() != name.lower() for key, name in repositories.items()):
        raise Deferred("main machine uses different repositories")
    # The scheduler report can outlive a manual restart on the main. Compare
    # any independently reported running commit, while accepting older peers
    # that do not supply the optional machine-resources commit metadata.
    running = payload.get("commits")
    if isinstance(running, dict) and any(
            isinstance(sha, str) and COMMIT.fullmatch(sha) and sha != installed[key]
            for key in installed for sha in (running.get(key),)):
        raise Deferred("main machine is not ready to be followed")
    return installed


def require_green(repositories, target):
    # Both, also an unchanged one: it is installed again with the other.
    try:
        green = all(green_revision(repositories[key], target[key]) for key in target)
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException) as exc:
        raise Deferred("CI status is unavailable") from exc
    if not green:
        raise Deferred("CI has not passed for the main machine version")


def require_on_remote_master(path, remote, commit):
    try:
        git(path, "fetch", "--quiet", remote, "refs/heads/master")
    except (OSError, subprocess.SubprocessError) as exc:
        raise Deferred("release remote is unavailable") from exc
    try:
        git(path, "merge-base", "--is-ancestor", commit, "FETCH_HEAD")
    except subprocess.CalledProcessError as exc:
        raise Deferred("local commits are not on the release remote") from exc


def local_health(port, root):
    try:
        health = get_json(f"http://127.0.0.1:{port}/telemetry/health")
    except (OSError, ValueError) as exc:
        raise Deferred("local cockpit health is unavailable") from exc
    if (not isinstance(health, dict) or health.get("backend") != "ok"
            or health.get("root") != str(root.resolve()) or health.get("restart_guard") is not True
            or not isinstance(health.get("commit"), str) or not COMMIT.fullmatch(health["commit"])
            or not isinstance(health.get("boot"), str) or not isinstance(health.get("runtime"), dict)):
        raise Deferred("local cockpit identity or restart guard could not be verified")
    return health


def require_idle(port):
    try:
        roster = get_json(f"http://127.0.0.1:{port}/telemetry/agents?scope=live")
    except (OSError, ValueError) as exc:
        raise Deferred("local live roster is unavailable") from exc
    if (not isinstance(roster, dict) or roster.get("scope") != "live"
            or not isinstance(roster.get("agents"), list)):
        raise Deferred("local live roster could not be verified")
    # First rollout deliberately defers even waiting live agents. Never retire
    # agents or bypass a backend's normal write-draining guard.
    if any(not isinstance(row, dict) or row.get("program") not in RESIDENT_PROGRAMS
           for row in roster["agents"]):
        raise Deferred("live agent sessions exist; update deferred")


def write_state(path, **data):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        json.dump(data, stream, indent=2, sort_keys=True)
        stream.write("\n")
        temporary = Path(stream.name)
    temporary.replace(path)


def read_state(path):
    if not path.exists():
        return {}
    return json.loads(path.read_text())


def check_dashboard(port, commit=None):
    try:
        version = get_json(f"http://127.0.0.1:{port}/api/version")
    except (OSError, ValueError) as exc:
        raise Deferred("Telemetry dashboard is not answering") from exc
    if not isinstance(version, dict) or version.get("name") != "orrery-telemetry":
        raise Deferred("Telemetry dashboard identity could not be verified")
    # What the running process was installed from, not what its checkout holds now.
    running = version.get("commit")
    if not isinstance(running, str) or not COMMIT.fullmatch(running):
        running = None
    if commit is not None:
        if running is None:
            raise Deferred("running Telemetry version could not be verified")
        if running != commit:
            raise Deferred("running Telemetry is behind its installed revision")
    return running


def backend_loads(python, root):
    """Load the new backend without starting it.

    A missing interpreter or package and a syntax error show up here, while the
    old cockpit still runs.
    """
    try:
        return subprocess.run(
            [python, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import orrery_backend",
             str(root / "bridge")], capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def restart_cockpit(args, root, commit):
    health = local_health(args.port, root)
    if health["commit"] == commit:
        return
    require_idle(args.port)
    if args.restart == "desktop":
        # The desktop's existing lifecycle checker performs the safe restart.
        raise Deferred("waiting for the desktop backend to restart")
    if sys.platform != "linux":
        raise ValueError("systemd restart is Linux-only")
    # Never stop a cockpit that systemd cannot start again.
    if subprocess.run(["systemctl", "--user", "cat", "orrery-cockpit.service"],
                      capture_output=True, timeout=30).returncode:
        raise Deferred("orrery-cockpit.service is not installed; restart the cockpit manually")
    python = str(root / "bridge/.venv/bin/python")
    loads = backend_loads(python, root)
    if not loads:
        raise Deferred("the new cockpit cannot start; fix it and restart manually")
    require_free(args, (root, installed_root()))
    # Use the same guarded lifecycle operation as the desktop. Never kill an
    # agent or bypass the guard when its boot identity or operations changed.
    result = subprocess.run(
        [python, str(root / "bridge/backend_lifecycle.py"),
         "stop", str(args.port), json.dumps(health["runtime"]), health["boot"], commit, "automatic"],
        capture_output=True, text=True, check=True, timeout=60)
    status = json.loads(result.stdout)
    if status.get("state") != "stopped":
        raise Deferred("cockpit restart guard returned " + str(status.get("state")))
    error = "cockpit did not report the selected revision after restart"
    for attempt in range(START_ATTEMPTS):
        if attempt:
            time.sleep(10)
        try:
            subprocess.run(["systemctl", "--user", "start", "orrery-cockpit.service"],
                           check=True, timeout=60)
        except (OSError, subprocess.SubprocessError) as exc:
            error = f"cockpit did not start: {exc}"
            continue
        for _ in range(20):
            try:
                if local_health(args.port, root)["commit"] == commit:
                    return
            except Deferred:
                pass
            time.sleep(1)
    raise RuntimeError(error)


def installed_root():
    home = Path(os.environ.get("AGENTSTACK_HOME") or Path.home() / ".agentstack")
    return Path(json.loads((home / "install-state.json").read_text())["repo_root"]).resolve()


def report(args, status, *, current=None, target=None, repositories=None, running=None, reason=None):
    """Machine-level public display data; never include local paths or raw errors."""
    if not args.apply:
        return
    with fleet_role.locked():
        path = status_path()
        role = fleet_role.read()
        if role != getattr(args, "role", None):
            # The role changed during this run: its result must not reappear.
            if role["role"] == "off":
                path.unlink(missing_ok=True)
            return
        write_report(path, status, role["role"], current, target, repositories, running, reason)


def write_report(path, status, role, current, target, repositories, running, reason):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        previous = read_state(path)
    except (OSError, ValueError):
        previous = {}
    if not isinstance(previous, dict):
        previous = {}
    data = {"schema": 1, "status": status, "role": role, "checked_at": int(time.time()),
            "installed": current if current is not None else previous.get("installed"),
            "released": target if target is not None else previous.get("released"),
            "running_cockpit": running,
            "repositories": repositories if repositories is not None else previous.get("repositories"),
            "reason": reason}
    write_state(path, **data)


def publish(args, root, telemetry, current, repositories):
    """Main role: report what runs here, only when a sub could install it. Never updates."""
    checkouts = ((root, args.cockpit_remote, current["cockpit"]),
                 (telemetry, args.telemetry_remote, current["telemetry"]))
    args.status_running = local_health(args.port, root)["commit"]
    if args.status_running != current["cockpit"]:
        raise Deferred("existing cockpit update is not yet running")
    check_dashboard(args.telemetry_port, current["telemetry"])
    for path, remote, commit in checkouts:
        require_on_remote_master(path, remote, commit)
    # Last, so that work started during the checks above is seen.
    if any(uncommitted(path) for path, _, _ in checkouts):
        raise Deferred("local checkout has uncommitted changes")
    report(args, "current", current=current, target=current, repositories=repositories,
           running=args.status_running)
    print("Main machine version:", json.dumps(current))


def require_free(args, checkouts):
    """Asked last, right before something is installed or stopped."""
    require_idle(args.port)
    if any(uncommitted(path) for path in checkouts):
        raise Deferred("local checkout has uncommitted changes")
    if fleet_role.read() != args.role:
        raise RoleChanged("the fleet role changed during this run")


def run(args, state_path):
    args.role = role = fleet_role.read()
    if role["role"] == "off":
        if args.apply:
            status_path().unlink(missing_ok=True)
        print("Fleet sync is off on this machine.")
        return
    root = args.cockpit_root.resolve()
    telemetry = installed_root()
    current = {"cockpit": git(root, "rev-parse", "HEAD"), "telemetry": git(telemetry, "rev-parse", "HEAD")}
    args.status_current = current
    args.status_target = None
    args.status_repositories = None
    args.status_running = None
    repositories = {"cockpit": repository(root, args.cockpit_remote),
                    "telemetry": repository(telemetry, args.telemetry_remote)}
    args.status_repositories = repositories
    if role["role"] == "main":
        publish(args, root, telemetry, current, repositories)
        return
    state = read_state(state_path)
    args.status_target = state.get("target")
    if args.apply and state.get("status") in {"updating", "failed"} and not args.retry:
        raise Deferred("previous update needs operator review; use --retry only after resolving it")
    # A completed installer followed by a delayed restart must finish that
    # release before attempting a newer pair.
    if args.apply and state.get("status") == "pending_restart" and not args.retry:
        target = state["target"]
        args.status_target = target
        report(args, "pending_restart", current=current, target=target)
        if current != target:
            raise ValueError("checkouts changed while a restart was pending; use --retry after review")
        try:
            restart_cockpit(args, root, target["cockpit"])
            check_dashboard(args.telemetry_port, target["telemetry"])
        except Deferred:
            raise
        except Exception as exc:
            write_state(state_path, **{**state, "status": "failed", "error": str(exc)})
            raise
        write_state(state_path, status="current", target=target, previous=state["previous"])
        report(args, "current", current=target, target=target, running=target["cockpit"])
        print("Fleet revision is running:", json.dumps(target))
        return
    target = main_target(args.port, role["main"], repositories)
    args.status_target = target
    print(json.dumps({"installed": current, "main": target}, indent=2))
    if not args.apply:
        return
    if (current == target and state.get("status") == "current"
            and state.get("target") == target):
        args.status_running = local_health(args.port, root)["commit"]
        if args.status_running != target["cockpit"]:
            write_state(state_path, status="pending_restart", target=target, previous=state.get("previous", current))
            raise Deferred("running cockpit is behind its installed revision")
        # A dashboard behind its checkout is installed again below, under the
        # same idle and CI conditions as any update.
        if check_dashboard(args.telemetry_port) == target["telemetry"]:
            report(args, "current", current=current, target=target, repositories=repositories,
                   running=args.status_running)
            return
    health = local_health(args.port, root)
    args.status_running = health["commit"]
    if health["commit"] != current["cockpit"]:
        raise Deferred("existing cockpit update is not yet running")
    require_free(args, (root, telemetry))
    if check_dashboard(args.telemetry_port) is None:
        raise Deferred("running Telemetry version is unknown; update this machine manually once")
    require_green(repositories, target)
    # Waiting for CI takes time: ask again, with nothing slow before the update.
    require_free(args, (root, telemetry))
    update = ["/bin/bash", str(ROOT / "scripts/update.sh"), "--mail", "keep",
              "--cockpit-commit", target["cockpit"], "--telemetry-commit", target["telemetry"],
              "--cockpit-remote", args.cockpit_remote, "--telemetry-remote", args.telemetry_remote]
    before = state
    # Record the previous revisions before mutation. If installation fails or
    # the process is interrupted, stop automatic retries; rollback of an
    # installed database or service is not safe as a blind Git reset.
    write_state(state_path, status="updating", target=target, previous=current)
    report(args, "updating", current=current, target=target, repositories=repositories,
           running=args.status_running)
    try:
        try:
            subprocess.run(update, check=True, env={**os.environ, "ORRERY_COCKPIT_ROOT": str(root)})
        except subprocess.CalledProcessError as exc:
            if exc.returncode != UPDATE_REFUSED:
                raise
            if before:
                write_state(state_path, **before)
            else:
                state_path.unlink()
            raise Deferred("installer refused before anything was changed; see local scheduler log") from exc
        actual = {"cockpit": git(root, "rev-parse", "HEAD"), "telemetry": git(telemetry, "rev-parse", "HEAD")}
        if actual != target or installed_root() != telemetry:
            raise RuntimeError("installer did not leave the exact selected revisions")
        write_state(state_path, status="pending_restart", target=target, previous=current)
        args.status_current = target
        report(args, "pending_restart", current=target, target=target, repositories=repositories,
               running=args.status_running)
        restart_cockpit(args, root, target["cockpit"])
        check_dashboard(args.telemetry_port, target["telemetry"])
    except Deferred:
        raise
    except Exception as exc:
        write_state(state_path, status="failed", target=target, previous=current, error=str(exc))
        raise
    write_state(state_path, status="current", target=target, previous=current)
    report(args, "current", current=target, target=target, repositories=repositories, running=target["cockpit"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cockpit-root", type=Path, default=ROOT)
    parser.add_argument("--cockpit-remote", default="origin")
    parser.add_argument("--telemetry-remote", default="origin")
    parser.add_argument("--port", type=int, default=8791)
    parser.add_argument("--telemetry-port", type=int, default=8770)
    parser.add_argument("--restart", choices=("desktop", "systemd"), default="desktop")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--retry", action="store_true", help="retry after operator review of a failed update")
    args = parser.parse_args()
    if not all(1 <= port <= 65535 for port in (args.port, args.telemetry_port)):
        parser.error("invalid port")
    scope = hashlib.sha256(str(args.cockpit_root.resolve()).encode()).hexdigest()[:24]
    directory = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "orrery/fleet" / scope
    if not args.apply:
        try:
            run(args, directory / "state.json")
        except Deferred as exc:
            print("Fleet update deferred:", exc)
        return
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    with (directory / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Another fleet update is running.")
            return
        try:
            run(args, directory / "state.json")
        except Deferred as exc:
            # Only our fixed human-readable Deferred messages enter the shared status.
            report(args, "deferred", current=getattr(args, "status_current", None),
                   target=getattr(args, "status_target", None),
                   repositories=getattr(args, "status_repositories", None),
                   running=getattr(args, "status_running", None), reason=str(exc))
            print("Fleet update deferred:", exc)
        except Exception:
            report(args, "failed", current=getattr(args, "status_current", None),
                   target=getattr(args, "status_target", None),
                   repositories=getattr(args, "status_repositories", None),
                   reason="Update check failed; see local scheduler log")
            raise


if __name__ == "__main__":
    main()
