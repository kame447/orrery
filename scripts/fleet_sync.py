#!/usr/bin/env python3
"""Opt-in local polling of a trusted, pinned Orrery fleet release.

No peer can instruct this process to install code. The operator selects local
Git remotes; the release is read from the cockpit remote's fleet-release branch.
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
import urllib.error

from fleet_release import COMMIT, RELEASE_BRANCH, RELEASE_FILE, REPOSITORY, validate_manifest

REMOTE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
GITHUB_URL = re.compile(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([A-Za-z0-9-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?")
ROOT = Path(__file__).resolve().parents[1]


class Deferred(Exception):
    pass


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True, timeout=30).strip()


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


def release_for(cockpit, telemetry, cockpit_remote, telemetry_remote):
    core_repo = repository(cockpit, cockpit_remote)
    telemetry_repo = repository(telemetry, telemetry_remote)
    manifest = validate_manifest(get_json(
        f"https://raw.githubusercontent.com/{core_repo}/{RELEASE_BRANCH}/{RELEASE_FILE}"))
    if (manifest["cockpit"]["repository"].lower() != core_repo.lower()
            or manifest["telemetry"]["repository"].lower() != telemetry_repo.lower()):
        raise ValueError("release does not match the selected local remotes")
    return manifest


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
    if roster["agents"]:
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


def check_dashboard(port):
    try:
        version = get_json(f"http://127.0.0.1:{port}/api/version")
    except (OSError, ValueError) as exc:
        raise Deferred("Telemetry dashboard is not answering") from exc
    if not isinstance(version, dict) or version.get("name") != "orrery-telemetry":
        raise Deferred("Telemetry dashboard identity could not be verified")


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
    # Use the same guarded lifecycle operation as the desktop. Never kill an
    # agent or bypass the guard when its boot identity or operations changed.
    result = subprocess.run(
        [str(root / "bridge/.venv/bin/python"), str(root / "bridge/backend_lifecycle.py"),
         "stop", str(args.port), json.dumps(health["runtime"]), health["boot"], commit, "automatic"],
        capture_output=True, text=True, check=True, timeout=60)
    status = json.loads(result.stdout)
    if status.get("state") != "stopped":
        raise Deferred("cockpit restart guard returned " + str(status.get("state")))
    subprocess.run(["systemctl", "--user", "start", "orrery-cockpit.service"], check=True, timeout=60)
    for _ in range(20):
        try:
            if local_health(args.port, root)["commit"] == commit:
                return
        except Deferred:
            pass
        time.sleep(1)
    raise RuntimeError("cockpit did not report the selected revision after restart")


def installed_root():
    home = Path(os.environ.get("AGENTSTACK_HOME") or Path.home() / ".agentstack")
    return Path(json.loads((home / "install-state.json").read_text())["repo_root"]).resolve()


def status_path():
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "orrery/fleet/status.json"


def report(args, status, *, current=None, target=None, manifest=None, running=None, reason=None):
    """Machine-level public display data; never include local paths or raw errors."""
    if not args.apply:
        return
    path = status_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        previous = read_state(path)
    except (OSError, ValueError):
        previous = {}
    if not isinstance(previous, dict):
        previous = {}
    def repo(name):
        row = (manifest or {}).get(name, {})
        return row.get("repository")
    data = {"schema": 1, "status": status, "checked_at": int(time.time()),
            "installed": current if current is not None else previous.get("installed"),
            "released": target if target is not None else previous.get("released"),
            "running_cockpit": running,
            "repositories": ({key: repo(key) for key in ("cockpit", "telemetry")}
                             if manifest is not None else previous.get("repositories")),
            "reason": reason}
    write_state(path, **data)


def run(args, state_path):
    root = args.cockpit_root.resolve()
    telemetry = installed_root()
    current = {"cockpit": git(root, "rev-parse", "HEAD"), "telemetry": git(telemetry, "rev-parse", "HEAD")}
    state = read_state(state_path)
    args.status_current = current
    args.status_target = state.get("target")
    args.status_manifest = None
    args.status_running = None
    if args.apply and state.get("status") in {"updating", "failed"} and not args.retry:
        raise Deferred("previous update needs operator review; use --retry only after resolving it")
    # A completed installer followed by a delayed restart must finish that
    # release before attempting a newer pair.
    if args.apply and state.get("status") == "pending_restart":
        target = state["target"]
        args.status_target = target
        report(args, "pending_restart", current=current, target=target)
        if current != target:
            raise ValueError("checkouts changed while a restart was pending")
        try:
            restart_cockpit(args, root, target["cockpit"])
            check_dashboard(args.telemetry_port)
        except Deferred:
            raise
        except Exception as exc:
            write_state(state_path, **{**state, "status": "failed", "error": str(exc)})
            raise
        write_state(state_path, status="current", target=target, previous=state["previous"])
        report(args, "current", current=target, target=target, running=target["cockpit"])
        print("Fleet revision is running:", json.dumps(target))
        return
    try:
        manifest = release_for(root, telemetry, args.cockpit_remote, args.telemetry_remote)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise Deferred("No fleet release published yet") from exc
        raise Deferred("Fleet release check unavailable") from exc
    except (OSError, TimeoutError) as exc:
        raise Deferred("Fleet release check unavailable") from exc
    target = {key: manifest[key]["commit"] for key in current}
    args.status_target = target
    args.status_manifest = manifest
    print(json.dumps({"installed": current, "released": target}, indent=2))
    if not args.apply:
        return
    if (current == target and state.get("status") == "current"
            and state.get("target") == target):
        args.status_running = local_health(args.port, root)["commit"]
        if args.status_running != target["cockpit"]:
            write_state(state_path, status="pending_restart", target=target, previous=state.get("previous", current))
            raise Deferred("running cockpit is behind its installed revision")
        check_dashboard(args.telemetry_port)
        report(args, "current", current=current, target=target, manifest=manifest,
               running=args.status_running)
        return
    health = local_health(args.port, root)
    args.status_running = health["commit"]
    if health["commit"] != current["cockpit"]:
        raise Deferred("existing cockpit update is not yet running")
    require_idle(args.port)
    check_dashboard(args.telemetry_port)
    if any(git(path, "status", "--porcelain") for path in (root, telemetry)):
        raise Deferred("local checkout has uncommitted changes")
    update = ["/bin/bash", str(ROOT / "scripts/update.sh"), "--mail", "keep",
              "--cockpit-commit", target["cockpit"], "--telemetry-commit", target["telemetry"],
              "--cockpit-remote", args.cockpit_remote, "--telemetry-remote", args.telemetry_remote]
    # Record the previous revisions before mutation. If installation fails or
    # the process is interrupted, stop automatic retries; rollback of an
    # installed database or service is not safe as a blind Git reset.
    write_state(state_path, status="updating", target=target, previous=current)
    report(args, "updating", current=current, target=target, manifest=manifest,
           running=args.status_running)
    try:
        subprocess.run(update, check=True, env={**os.environ, "ORRERY_COCKPIT_ROOT": str(root)})
        actual = {"cockpit": git(root, "rev-parse", "HEAD"), "telemetry": git(telemetry, "rev-parse", "HEAD")}
        if actual != target or installed_root() != telemetry:
            raise RuntimeError("installer did not leave the exact selected revisions")
        write_state(state_path, status="pending_restart", target=target, previous=current)
        args.status_current = target
        report(args, "pending_restart", current=target, target=target, manifest=manifest,
               running=args.status_running)
        restart_cockpit(args, root, target["cockpit"])
        check_dashboard(args.telemetry_port)
    except Deferred:
        raise
    except Exception as exc:
        write_state(state_path, status="failed", target=target, previous=current, error=str(exc))
        raise
    write_state(state_path, status="current", target=target, previous=current)
    report(args, "current", current=target, target=target, manifest=manifest, running=target["cockpit"])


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
        run(args, directory / "state.json")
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
                   manifest=getattr(args, "status_manifest", None),
                   running=getattr(args, "status_running", None), reason=str(exc))
            print("Fleet update deferred:", exc)
        except Exception:
            report(args, "failed", current=getattr(args, "status_current", None),
                   target=getattr(args, "status_target", None),
                   manifest=getattr(args, "status_manifest", None),
                   reason="Update check failed; see local scheduler log")
            raise


if __name__ == "__main__":
    main()
