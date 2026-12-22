#!/usr/bin/env python3
"""Opt-in fleet sync: a main machine reports the version it runs.

This step only reports. It never fetches another machine's data or updates
either checkout.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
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
from fleet_role import status_path

REMOTE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/(?!\.{1,2}$)[A-Za-z0-9_.-]+")
COMMIT = re.compile(r"[0-9a-f]{40}")
GITHUB_URL = re.compile(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([A-Za-z0-9-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?")


class Deferred(Exception):
    pass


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
    if commit is None:
        return
    # What the running process was installed from, not what its checkout holds now.
    running = version.get("commit")
    if not isinstance(running, str) or not COMMIT.fullmatch(running):
        raise Deferred("running Telemetry version could not be verified")
    if running != commit:
        raise Deferred("running Telemetry is behind its installed revision")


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
        write_report(path, status, current, target, repositories, running, reason)


def write_report(path, status, current, target, repositories, running, reason):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        previous = read_state(path)
    except (OSError, ValueError):
        previous = {}
    if not isinstance(previous, dict):
        previous = {}
    data = {"schema": 1, "status": status, "checked_at": int(time.time()),
            "installed": current if current is not None else previous.get("installed"),
            "released": target if target is not None else previous.get("released"),
            "running_cockpit": running,
            "repositories": repositories if repositories is not None else previous.get("repositories"),
            "reason": reason}
    write_state(path, **data)


def require_on_remote_master(path, remote, commit):
    try:
        git(path, "fetch", "--quiet", remote, "refs/heads/master")
    except (OSError, subprocess.SubprocessError) as exc:
        raise Deferred("release remote is unavailable") from exc
    try:
        git(path, "merge-base", "--is-ancestor", commit, "FETCH_HEAD")
    except subprocess.CalledProcessError as exc:
        raise Deferred("local commits are not on the release remote") from exc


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


def run(args):
    args.role = fleet_role.read()
    if args.role["role"] != "main":
        if args.apply and args.role["role"] == "off":
            status_path().unlink(missing_ok=True)
        print("This machine is not the fleet main; nothing to report.")
        return
    root = args.cockpit_root.resolve()
    telemetry = installed_root()
    current = {"cockpit": git(root, "rev-parse", "HEAD"), "telemetry": git(telemetry, "rev-parse", "HEAD")}
    args.status_current = current
    args.status_repositories = None
    args.status_running = None
    repositories = {"cockpit": repository(root, args.cockpit_remote),
                    "telemetry": repository(telemetry, args.telemetry_remote)}
    args.status_repositories = repositories
    publish(args, root, telemetry, current, repositories)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cockpit-root", type=Path, default=ROOT)
    parser.add_argument("--cockpit-remote", default="origin")
    parser.add_argument("--telemetry-remote", default="origin")
    parser.add_argument("--port", type=int, default=8791)
    parser.add_argument("--telemetry-port", type=int, default=8770)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if not all(1 <= port <= 65535 for port in (args.port, args.telemetry_port)):
        parser.error("invalid port")
    scope = hashlib.sha256(str(args.cockpit_root.resolve()).encode()).hexdigest()[:24]
    directory = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "orrery/fleet" / scope
    if not args.apply:
        try:
            run(args)
        except Deferred as exc:
            print("Fleet report deferred:", exc)
        return
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    with (directory / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Another fleet sync is running.")
            return
        try:
            run(args)
        except Deferred as exc:
            # Only our fixed human-readable Deferred messages enter the shared status.
            report(args, "deferred", current=getattr(args, "status_current", None),
                   repositories=getattr(args, "status_repositories", None),
                   running=getattr(args, "status_running", None), reason=str(exc))
            print("Fleet report deferred:", exc)
        except Exception:
            report(args, "failed", current=getattr(args, "status_current", None),
                   repositories=getattr(args, "status_repositories", None),
                   reason="Update check failed; see local scheduler log")
            raise


if __name__ == "__main__":
    main()
