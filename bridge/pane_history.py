"""The files that keep a pane's scrolled-off lines across a restart: where they are, how one is written, when it expires."""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

HISTORY_RETENTION_SECONDS = 7 * 24 * 60 * 60
ORPHAN_HISTORY_RETENTION_SECONDS = 24 * 60 * 60
DEFAULT_HISTORY_DIR = "~/.orrery/history"


def history_directory() -> Path:
    return Path(
        os.path.expanduser(
            os.environ.get("ORRERY_HISTORY_DIR", DEFAULT_HISTORY_DIR)
        )
    )


def history_file_path(history_dir: Path, session: str, pane_id: str) -> Path:
    digest = hashlib.sha256(
        f"{session}\0{pane_id}".encode()
    ).hexdigest()[:24]
    return history_dir / f"{digest}.json"


def log_history_error(action: str, path: Path, exc: BaseException) -> None:
    print(
        f"ORRERY history {action} failed for {path.name!r}: "
        f"{type(exc).__name__}: {exc}",
        file=sys.stderr,
        flush=True,
    )


def write_history_file(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    file_descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    try:
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.close(file_descriptor)
        with contextlib.suppress(OSError):
            os.unlink(temporary_name)
        raise


def prune_history_files(
    history_dir: Path,
    live_sessions: set[str] | None,
    *,
    now: float | None = None,
) -> None:
    """Apply startup retention without allowing filesystem failures to escape."""
    current_time = time.time() if now is None else now
    try:
        history_dir.mkdir(parents=True, exist_ok=True)
        paths = list(history_dir.glob("*.json"))
    except Exception as exc:
        log_history_error("retention scan", history_dir, exc)
        return

    for path in paths:
        try:
            modified_ts = path.stat().st_mtime
        except OSError as exc:
            log_history_error("retention stat", path, exc)
            continue

        payload: dict[str, Any] | None = None
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                payload = loaded
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            if current_time - modified_ts <= HISTORY_RETENTION_SECONDS:
                log_history_error("retention read", path, exc)

        timestamps = [modified_ts]
        if payload is not None:
            saved_ts = payload.get("saved_ts")
            if isinstance(saved_ts, (int, float)) and not isinstance(saved_ts, bool):
                try:
                    saved_ts_float = float(saved_ts)
                except (OverflowError, ValueError):
                    pass
                else:
                    if math.isfinite(saved_ts_float):
                        timestamps.append(saved_ts_float)
        age = current_time - min(timestamps)

        session = payload.get("session") if payload is not None else None
        expired = age > HISTORY_RETENTION_SECONDS
        orphaned = (
            live_sessions is not None
            and isinstance(session, str)
            and session not in live_sessions
            and age > ORPHAN_HISTORY_RETENTION_SECONDS
        )
        if not (expired or orphaned):
            continue
        try:
            path.unlink()
        except OSError as exc:
            log_history_error("retention delete", path, exc)
