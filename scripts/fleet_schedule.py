#!/usr/bin/env python3
"""Install the opt-in local fleet update scheduler (no elevated privileges)."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import plistlib
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
LABEL = "org.agentstack.orrery-fleet-sync"
UNIT = "orrery-fleet-sync"


def arguments(args, platform):
    root = args.cockpit_root.resolve()
    return [sys.executable, str(root / "scripts/fleet_sync.py"), "--cockpit-root", str(root),
            "--cockpit-remote", args.cockpit_remote, "--telemetry-remote", args.telemetry_remote,
            "--port", str(args.port), "--telemetry-port", str(args.telemetry_port),
            "--restart", "systemd" if platform == "linux" else "desktop", "--apply"]


def quote(value):
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("control characters in scheduler arguments")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'


def definitions(args, platform, home):
    command = arguments(args, platform)
    path = os.environ.get("PATH", os.defpath)
    if platform == "darwin":
        folder = home / "Library/LaunchAgents"
        logs = home / "Library/Logs/orrery-fleet-sync"
        data = plistlib.dumps({"Label": LABEL, "ProgramArguments": command,
                               "StartInterval": 300, "RunAtLoad": True,
                               "EnvironmentVariables": {"PATH": path},
                               "StandardOutPath": str(logs / "stdout.log"),
                               "StandardErrorPath": str(logs / "stderr.log")})
        return {folder / (LABEL + ".plist"): data}, logs
    if platform == "linux":
        folder = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / "systemd/user"
        service = ("[Unit]\nDescription=Orrery fleet release sync\n"
                   "[Service]\nType=oneshot\n"
                   "TimeoutStartSec=infinity\n"
                   "Environment=" + quote("PATH=" + path) + "\n"
                   "ExecStart=:" + " ".join(map(quote, command)) + "\n")
        timer = ("[Unit]\nDescription=Check for Orrery fleet releases\n"
                 "[Timer]\nOnStartupSec=2min\nOnUnitInactiveSec=5min\n"
                 "RandomizedDelaySec=30s\n[Install]\nWantedBy=timers.target\n")
        return {folder / (UNIT + ".service"): service.encode(),
                folder / (UNIT + ".timer"): timer.encode()}, None
    raise ValueError("automatic scheduling is supported on macOS and Linux")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cockpit-root", type=Path, default=ROOT)
    parser.add_argument("--cockpit-remote", default="origin")
    parser.add_argument("--telemetry-remote", default="origin")
    parser.add_argument("--port", type=int, default=8791)
    parser.add_argument("--telemetry-port", type=int, default=8770)
    parser.add_argument("--enable", action="store_true", help="write and enable the local scheduler")
    args = parser.parse_args()
    if not all(1 <= p <= 65535 for p in (args.port, args.telemetry_port)):
        parser.error("invalid port")
    if not (args.cockpit_root / "scripts/fleet_sync.py").is_file():
        parser.error("selected checkout does not contain fleet_sync.py")
    platform = sys.platform
    files, logs = definitions(args, platform, Path.home())
    for path, contents in files.items():
        print(path)
        if path.exists() and path.read_bytes() != contents:
            parser.error(f"existing scheduler differs; review it before replacing: {path}")
    if not args.enable:
        print("Preview only. Add --enable to write and register the scheduler.")
        return
    if logs:
        logs.mkdir(parents=True, exist_ok=True)
    for path, contents in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            with path.open("xb") as stream:
                stream.write(contents)
    if platform == "linux":
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
        subprocess.run(["systemctl", "--user", "enable", "--now", UNIT + ".timer"], check=True)
    else:
        target = f"gui/{os.getuid()}"
        present = subprocess.run(["launchctl", "print", target + "/" + LABEL],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        if not present:
            subprocess.run(["launchctl", "bootstrap", target, str(next(iter(files)))], check=True)


if __name__ == "__main__":
    main()
