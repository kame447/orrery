"""Reading files and images from the clipboard of the machine the cockpit runs on.

Covers the macOS pasteboard and, under WSL, the Windows clipboard. A request
never names a file: only paths the clipboard itself holds are read. This
module never imports the backend.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import shutil
import stat
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from aiohttp import web

from host_apps import host_kind, windows_powershell

HERE = Path(__file__).resolve().parent

# A browser never learns where a pasted file lives — the File object carries a
# name and bytes, never a path — so a Finder copy cannot become something an
# agent can open. The backend is on the same machine as the Finder that did the
# copying, and the pasteboard does carry the path, so it reads it here.
#
# Per-item `public.file-url`, not NSFilenamesPboardType: the latter is the
# deprecated route and returns nils on macOS 15 (measured 2026-08-06), and
# `readObjectsForClasses:` collapsed a two-file copy to one.
# The reply carries `changeCount` as well as the paths, because "no files on
# the pasteboard" and "this process cannot see the pasteboard" otherwise
# arrive as the same empty list. A process that has lost its window-server
# session reports no change count at all; a live one reports a large
# monotonic integer. A backend orphaned by the app that spawned it drifts into
# the first state and then quietly answers "clipboard is empty" forever
# (2026-08-24: an 8-day-old sidecar returned [] for a pasteboard that a fresh
# one read correctly).
_CLIPBOARD_FILES_JXA = HERE / "clipboard_mac.jxa"


# --- the Windows clipboard, read from WSL (2026-09-29) ------------------------
# Under WSL the cockpit is shown in a Windows browser, so the file or the
# screenshot was copied on Windows and the agent that must open it lives in
# the distro. Windows PowerShell (always present, unlike pwsh) reads the
# clipboard: a file copy comes back as Windows paths that `wslpath -u` turns
# into paths in the distro. Image data (Win+Shift+S) is exported as PNG.
# The composer snapshots file or image bytes so its draft is independent of
# the host clipboard. The older paths endpoint can still stage a local PNG.
#
# The script travels as -EncodedCommand (UTF-16LE base64) because the WSL
# interop re-quotes arguments, and it answers in tab-separated lines with the
# console forced to UTF-8, since the default code page (cp932 on a Japanese
# Windows) mangles non-ASCII file names. SessionId 0 is the non-interactive
# service session a backend started over ssh ends up in: its clipboard is not
# the user's, so an empty answer from there is "cannot see", not "empty".
# (It is a hint, not proof of how the backend was started: ssh is the case
# seen so far.) A clipboard that holds neither files nor an image answers
# empty; a failure inside the script exits non-zero with its message.
_WINDOWS_CLIPBOARD_PS = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try {
  [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
  Add-Type -AssemblyName System.Drawing
  Write-Output ("S`t" + [System.Diagnostics.Process]::GetCurrentProcess().SessionId)
  $files = @(Get-Clipboard -Format FileDropList | ForEach-Object { $_.FullName })
  foreach ($f in $files) { if ($f) { Write-Output ("F`t" + $f) } }
  if ($files.Count -eq 0) {
    $img = Get-Clipboard -Format Image
    if ($img) {
      if ($orrerySnapshot -and ([long]$img.Width * $img.Height -gt 24000000)) {
        Write-Output "L"
      } else {
        $ms = New-Object System.IO.MemoryStream
        try {
          $img.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)
          if ($orrerySnapshot -and ($ms.Length -gt 10MB)) {
            Write-Output "L"
          } else {
            Write-Output ("I`t" + [Convert]::ToBase64String($ms.ToArray()))
          }
        } finally {
          $ms.Dispose()
        }
      }
    }
  }
} catch {
  [Console]::Error.WriteLine($_.Exception.Message)
  exit 1
}
"""
WINDOWS_CLIPBOARD_TIMEOUT = 10.0
CLIPBOARD_IMAGE_KEEP = 50


def windows_clipboard_problem() -> str | None:
    """Why the Windows clipboard cannot be read from here, or None if it can."""
    if not windows_powershell():
        return "powershell.exe is not reachable from WSL (Windows interop is off?)"
    if not shutil.which("wslpath"):
        return "wslpath is not on PATH"
    return None


def clipboard_image_dir() -> Path:
    configured = os.environ.get("ORRERY_CLIPBOARD_DIR", "").strip()
    if configured:
        folder = Path(configured).expanduser()
        if not folder.is_absolute():
            # the agent's cwd is not the backend's, so a relative path it is
            # handed would name a different file (or none)
            raise OSError(f"ORRERY_CLIPBOARD_DIR must be an absolute path: {configured}")
        return folder
    return Path(tempfile.gettempdir()) / f"orrery-clipboard-{os.getuid()}"


def private_clipboard_dir() -> Path:
    """The image folder, made or confirmed to be this user's own 0700 dir.

    A screenshot can hold anything on screen. The default name under /tmp is
    predictable, so an existing entry must be a real directory owned by us
    (never a symlink, never someone else's) and is tightened to 0700.
    """
    folder = clipboard_image_dir()
    folder.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(FileExistsError):
        folder.mkdir(mode=0o700)
    st = os.lstat(folder)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise OSError(f"{folder} is not a directory (a symlink?); refusing to save there")
    if st.st_uid != os.getuid():
        raise OSError(f"{folder} belongs to another user; refusing to save there")
    if stat.S_IMODE(st.st_mode) & 0o077:
        os.chmod(folder, 0o700)
    return folder


def save_clipboard_image(png: bytes) -> str:
    """Write a pasted image (0600) where the agent can open it; keep the newest."""
    folder = private_clipboard_dir()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = folder / f"clipboard-{stamp}-{os.urandom(3).hex()}.png"
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(png)
    from conversation_images import remember_saved
    remember_saved(str(target))
    old = sorted(folder.glob("clipboard-*.png"), key=lambda p: p.stat().st_mtime,
                 reverse=True)[CLIPBOARD_IMAGE_KEEP:]
    for stale in old:
        with contextlib.suppress(OSError):
            stale.unlink()
    return str(target)


async def _run_reader(argv: list[str], timeout: float) -> tuple[int, bytes, bytes]:
    """Run a helper to completion; on timeout or cancel, kill and reap it.

    wait_for cancelling communicate() leaves the OS process running, so a hung
    PowerShell would otherwise stay behind and pile up with every retry.
    """
    proc = await asyncio.create_subprocess_exec(
        *argv, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except BaseException:
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), timeout=2)
        raise
    return proc.returncode, stdout, stderr


async def _wslpath_u(windows_path: str) -> str | None:
    try:
        rc, stdout, stderr = await _run_reader(
            [shutil.which("wslpath") or "wslpath", "-u", windows_path], 4)
    except (OSError, asyncio.TimeoutError) as exc:
        print(f"[clipboard] wslpath could not run: {exc!r}", file=sys.stderr, flush=True)
        return None
    converted = stdout.decode("utf-8", "replace").strip()
    if rc != 0 or not converted:
        print(f"[clipboard] wslpath -u {windows_path!r} failed: "
              f"{stderr.decode('utf-8', 'replace').strip()!r}", file=sys.stderr, flush=True)
        return None
    return converted


async def read_windows_clipboard(*, snapshot: bool = False) -> dict[str, Any]:
    """The /telemetry/clipboard/files answer on WSL (same shape as the Mac's)."""
    problem = windows_clipboard_problem()
    if problem:
        return {"files": [], "error": "clipboard_unsupported", "detail": problem}
    code = ("$orrerySnapshot = $true\n" if snapshot else "") + _WINDOWS_CLIPBOARD_PS
    script = base64.b64encode(code.encode("utf-16-le")).decode("ascii")
    try:
        rc, stdout, stderr = await _run_reader(
            [windows_powershell(), "-NoProfile", "-NonInteractive", "-STA",
             "-EncodedCommand", script],
            WINDOWS_CLIPBOARD_TIMEOUT)
    except (OSError, asyncio.TimeoutError) as exc:
        print(f"[clipboard] powershell could not run: {exc!r}", file=sys.stderr, flush=True)
        return {"files": [], "error": "clipboard_unavailable"}
    detail = stderr.decode("utf-8", "replace").strip()
    if rc != 0:
        print(f"[clipboard] powershell failed rc={rc} stderr={detail!r}",
              file=sys.stderr, flush=True)
        return {"files": [], "error": "clipboard_unreadable", "detail": detail[:400]}
    session, windows_paths, image, oversized = None, [], "", False
    for line in stdout.decode("utf-8-sig", "replace").splitlines():
        tag, _, value = line.rstrip("\r").partition("\t")
        if tag == "S":
            session = value.strip()
        elif tag == "F" and value:
            windows_paths.append(value)
        elif tag == "I" and value:
            image = value.strip()
        elif tag == "L":
            oversized = True
    if snapshot:
        if session == "0":
            return {"attachments": [], "error": "clipboard_no_session"}
        if oversized:
            return {"attachments": [], "skipped": 1}
        if windows_paths:
            paths = await asyncio.gather(*(_wslpath_u(path) for path in windows_paths[:5]))
            files = [path for path in paths if path]
            return await asyncio.to_thread(clipboard_file_snapshots, files, len(windows_paths) - len(files))
    files, skipped = [], []
    for windows_path in windows_paths:
        converted = await _wslpath_u(windows_path)
        if converted:
            files.append(converted)
        else:
            skipped.append(windows_path)
    if files:
        return {"files": files, "skipped": skipped} if skipped else {"files": files}
    if windows_paths:
        return {"files": [], "error": "clipboard_unreadable",
                "detail": "wslpath could not convert: " + "; ".join(windows_paths)[:300]}
    if image and snapshot:
        from mobile_image import MAX_IMAGE_BYTES
        max_encoded = 4 * ((MAX_IMAGE_BYTES + 2) // 3)
        try:
            data = base64.b64decode(image, validate=True) if len(image) <= max_encoded else b""
            if 0 < len(data) <= MAX_IMAGE_BYTES and data.startswith(b"\x89PNG\r\n\x1a\n"):
                return {"attachments": [{"name": "Clipboard image.png", "type": "image/png", "data": image}]}
        except ValueError:
            pass
        return {"attachments": [], "skipped": 1}
    if image:
        try:
            saved = save_clipboard_image(base64.b64decode(image, validate=True))
        except (ValueError, OSError) as exc:
            print(f"[clipboard] could not save the pasted image: {exc}",
                  file=sys.stderr, flush=True)
            return {"files": [], "error": "clipboard_unreadable",
                    "detail": f"could not save the image: {exc}"[:400]}
        return {"files": [saved], "image": True}
    if session == "0":
        print("[clipboard] powershell runs in Windows session 0 (no desktop) — "
              "start the backend from WSL in the logged-in Windows desktop "
              "(e.g. Windows Terminal), not over ssh",
              file=sys.stderr, flush=True)
        return {"files": [], "error": "clipboard_no_session"}
    return {"attachments": []} if snapshot else {"files": []}


async def serve_clipboard_files(request: web.Request) -> web.Response:
    """Absolute paths of files on the macOS pasteboard or, under WSL, the
    Windows clipboard (may be []).

    "the reader failed" and "the clipboard holds no files" are different
    answers and must not share a response: the old code sent stderr to
    /dev/null and read empty stdout as ``[]``, so a reader that could not
    reach the pasteboard at all looked exactly like an empty clipboard, and
    the composer told the user there was nothing to paste (2026-08-24).
    """
    if host_kind() == "wsl":
        return web.json_response(await read_windows_clipboard())
    try:
        proc = await asyncio.create_subprocess_exec(
            "osascript", "-l", "JavaScript", "-e", _CLIPBOARD_FILES_JXA.read_text(encoding="utf-8"),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=4)
    except (OSError, asyncio.TimeoutError) as exc:
        print(f"[clipboard] reader could not run: {exc}", file=sys.stderr,
              flush=True)
        return web.json_response({"files": [], "error": "clipboard_unavailable"})
    detail = stderr.decode("utf-8", "replace").strip()
    raw = stdout.decode("utf-8", "replace").strip()
    if proc.returncode != 0 or not raw:
        print(f"[clipboard] reader failed rc={proc.returncode} "
              f"stdout={raw!r} stderr={detail!r}", file=sys.stderr, flush=True)
        return web.json_response(
            {"files": [], "error": "clipboard_unreadable", "detail": detail[:400]},
            status=200,
        )
    try:
        parsed = json.loads(raw)
    except ValueError:
        print(f"[clipboard] reader returned non-JSON: {raw!r}", file=sys.stderr,
              flush=True)
        return web.json_response({"files": [], "error": "clipboard_unreadable"})
    if isinstance(parsed, list):          # older reader, no change count
        paths, change_count = parsed, None
    else:
        paths = parsed.get("files") or []
        change_count = parsed.get("changeCount")
    files = [p for p in paths if isinstance(p, str) and p]
    if not files and change_count == 0:
        print("[clipboard] pasteboard reports no change count — this process "
              "has no window-server session; restart the backend",
              file=sys.stderr, flush=True)
        return web.json_response({"files": [], "error": "clipboard_no_session"})
    return web.json_response({"files": files})


def clipboard_file_snapshots(paths, skipped=0):
    """Read files returned by the OS clipboard reader, using the upload limits."""
    from mobile_attachment_store import IMAGE_FORMATS
    from mobile_file import MAX_FILE_BYTES
    from mobile_image import MAX_IMAGE_BYTES

    images = IMAGE_FORMATS | {'jpeg', 'webp'}
    attachments = []
    remaining, oversized = MAX_FILE_BYTES, 0
    for path in map(Path, paths):
        extension = path.suffix.lower().lstrip('.')
        if not path.is_absolute():
            skipped += 1
            continue
        limit = min(remaining, MAX_IMAGE_BYTES if extension in images else MAX_FILE_BYTES)
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
            with os.fdopen(fd, 'rb') as handle:
                info = os.fstat(handle.fileno())
                if not stat.S_ISREG(info.st_mode) or not info.st_size:
                    raise ValueError('clipboard_file_size')
                if info.st_size > limit:
                    oversized += 1
                    continue
                data = handle.read(limit + 1)
            if not data:
                raise ValueError('clipboard_file_size')
            if len(data) > limit:
                oversized += 1
                continue
        except (OSError, ValueError):
            skipped += 1
            continue
        attachments.append({
            'name': path.name, 'modified': info.st_mtime_ns // 1_000_000,
            'data': base64.b64encode(data).decode('ascii'),
        })
        remaining -= len(data)
    return {'attachments': attachments, 'skipped': skipped, **({'oversized': oversized} if oversized else {})}


async def serve_clipboard_attachments(request: web.Request) -> web.Response:
    """Read the host clipboard once. The request cannot supply file paths."""
    try:
        if request.content_length is None or request.content_length > 64 or await request.json() != {}:
            raise ValueError('unexpected_body')
    except ValueError:
        return web.json_response({'error': 'clipboard_request_invalid'}, status=400)

    host = host_kind()
    if host == 'wsl':
        result = await read_windows_clipboard(snapshot=True)
    elif host == 'mac':
        try:
            script = _CLIPBOARD_FILES_JXA.read_text(encoding='utf-8')
            rc, output, _ = await _run_reader(
                ['osascript', '-l', 'JavaScript', '-e', script, '--', 'snapshot'], 12)
            result = json.loads(output) if rc == 0 else None
        except (OSError, ValueError, asyncio.TimeoutError):
            result = None
        if not isinstance(result, dict) or not isinstance(result.get('attachments'), list):
            result = {'error': 'clipboard_unavailable'}
        elif result.pop('changeCount', 0) == 0:
            result = {'error': 'clipboard_no_session'}
    else:
        result = {'error': 'clipboard_unsupported'}
    return web.json_response(result, headers={'Cache-Control': 'no-store'})
