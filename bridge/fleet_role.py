"""This machine's part in fleet sync: off, main, or sub.

The file is local to one machine: it is not a synced preference and no peer
route reads or writes it.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile

ROLES = ("off", "main", "sub")
PEER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def role_path():
    return Path(os.environ.get("ORRERY_FLEET_ROLE_PATH") or Path.home() / ".orrery/fleet.json")


def status_path():
    """What this machine reports about itself; peers see it with machine resources."""
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "orrery/fleet/status.json"


def _valid(role, main):
    if role == "sub":
        return isinstance(main, str) and PEER.fullmatch(main) is not None
    return role in ROLES and main is None


def read():
    """Anything missing or unreadable is off."""
    try:
        data = json.loads(role_path().read_text(encoding="utf-8"))
        role, main = data["role"], data.get("main")
        if _valid(role, main):
            return {"role": role, "main": main}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return {"role": "off", "main": None}


@contextlib.contextmanager
def locked():
    """Keep a role change and a status written under a role apart."""
    path = role_path().with_suffix(".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def write(role, main=None):
    """Save the choice only. Nothing is fetched, started, or updated here."""
    if not _valid(role, main):
        raise ValueError("invalid fleet role")
    with locked():
        path = role_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        # A report made under the previous role must not be followed or shown.
        status_path().unlink(missing_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8") as stream:
            json.dump({"role": role, "main": main}, stream)
            temporary = Path(stream.name)
        temporary.replace(path)
