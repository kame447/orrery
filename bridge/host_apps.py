"""Which host the cockpit runs on, and starting programs on it.

The callers check what a person asked to open; this module only turns an
accepted web address, path or session into the host's own command. It never
imports the backend.
"""

from __future__ import annotations

import base64
import contextlib
import os
import pathlib
import re
import shutil
import socket
import stat
import subprocess
import sys

from runtime_target import require_target, tmux_argv, tmux_env

GHOSTTY_BIN = "/Applications/Ghostty.app/Contents/MacOS/ghostty"

POWERSHELL_FALLBACK = "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"


def windows_powershell() -> str | None:
    found = windows_exe("powershell.exe")
    if found:
        return found
    return POWERSHELL_FALLBACK if os.path.isfile(POWERSHELL_FALLBACK) else None


# --- where the backend runs -------------------------------------------------
# One place decides the host, and every Mac-only feature asks it. "Is this
# WSL" and "can this WSL reach Windows programs" are separate answers: a WSL
# distro with interop or Windows' PATH turned off is still WSL, and must fail
# with a reason rather than fall through to the Mac or plain-Linux path. The
# checks mirror orrery-telemetry's dashboard (server.py _is_wsl/_auto_terminal)
# so the two never disagree about which terminal opens.

WINDOWS_EXE_FALLBACKS = {
    "explorer.exe": "/mnt/c/Windows/explorer.exe",
    "cmd.exe": "/mnt/c/Windows/System32/cmd.exe",
}


def _sys_platform() -> str:
    return sys.platform


def _proc_version() -> str:
    try:
        with open("/proc/version", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def is_wsl() -> bool:
    """True inside a WSL distro (the kernel string carries 'microsoft')."""
    return _sys_platform() == "linux" and "microsoft" in _proc_version().lower()


def wsl_distro() -> str:
    return os.environ.get("WSL_DISTRO_NAME", "").strip()


def windows_exe(name: str) -> str | None:
    """Path of a Windows program reachable from this WSL distro, or None."""
    found = shutil.which(name)
    if found:
        return found
    fallback = WINDOWS_EXE_FALLBACKS.get(name)
    if fallback and os.path.isfile(fallback):
        return fallback
    return None


def host_kind() -> str:
    """'mac', 'wsl' or 'linux'."""
    if _sys_platform() == "darwin":
        return "mac"
    return "wsl" if is_wsl() else "linux"


def wsl_terminal_problem() -> str | None:
    """Why a Windows Terminal tab cannot be opened from here, or None if it can."""
    if not wsl_distro():
        return "WSL_DISTRO_NAME is not set, so wsl.exe cannot be pointed back at this distro"
    if not shutil.which("wt.exe"):
        return "wt.exe (Windows Terminal) is not on PATH; install Windows Terminal or enable appendWindowsPath"
    return None


_windows_user_cache: list[str] = []


def windows_user() -> str:
    """The Windows account name under WSL (its /mnt/c/Users/<name> shows up
    in paths), or "" elsewhere or when interop does not answer."""
    if _windows_user_cache:
        return _windows_user_cache[0]
    name = ""
    cmd = windows_exe("cmd.exe") if host_kind() == "wsl" else None
    if cmd:
        try:
            done = subprocess.run([cmd, "/d", "/c", "echo %USERNAME%"], capture_output=True,
                                  text=True, timeout=3, cwd="/")
            value = done.stdout.strip()
            if done.returncode == 0 and value and "%" not in value:
                name = value
        except (OSError, subprocess.SubprocessError):
            name = ""
    _windows_user_cache.append(name)
    return name


def launch_ghostty(tmux_bin: str, session: str) -> None:
    """Launch a detached Ghostty client attached to the requested tmux session."""
    require_target(tmux_bin, "attach", session=session)
    subprocess.Popen(
        [GHOSTTY_BIN, f"--title={session}", "-e", *tmux_argv(tmux_bin, "attach", "-t", "=" + session)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
        **tmux_env(tmux_bin),
    )


WT_UNSAFE_SESSION_RE = re.compile(r"[;\s\"'`$\\]")


def launch_windows_terminal(tmux_bin: str, session: str) -> None:
    """Open a Windows Terminal tab that attaches back into this distro's tmux.

    wt.exe splits its own command line on ';' and the WSL interop re-quotes
    arguments, so a session name that either could reinterpret is refused
    with a reason instead of opening a tab that attaches to something else.
    """
    problem = wsl_terminal_problem()
    if problem:
        raise OSError(problem)
    if WT_UNSAFE_SESSION_RE.search(session):
        raise OSError(f"session name {session!r} cannot be passed through wt.exe")
    require_target(tmux_bin, "attach", session=session)
    run_opener([
        "wt.exe", "-w", "0", "new-tab", "--title", session,
        "wsl.exe", "-d", wsl_distro(), "--exec", "env", "-u", "TMUX", "-u", "TMUX_PANE",
        *tmux_argv(tmux_bin, "attach", "-t", "=" + session),
    ])


def launch_terminal(tmux_bin: str, session: str) -> None:
    """Open an interactive client on the session with the host's terminal."""
    if host_kind() == "wsl":
        launch_windows_terminal(tmux_bin, session)
    else:
        launch_ghostty(tmux_bin, session)


OPENER_WAIT_SECONDS = 5.0

# --- reaching Windows programs from WSL --------------------------------------
# A Windows program started from WSL talks back through the socket named in
# WSL_INTEROP (/run/WSL/<pid>_interop). A tmux server keeps the value from the
# terminal that started it; once that terminal closes, the socket is gone and
# every .exe fails with an interop error on stderr. explorer.exe's own exit
# status means nothing (it exits 1 after opening a window), so that stderr is
# the only sign — without reading it the cockpit said "opened" while nothing
# opened (2026-10-01 seminar, cockpit under WSL).
WSL_INTEROP_DIR = "/run/WSL"
BINFMT_DIR = "/proc/sys/fs/binfmt_misc"
WSL_INTEROP_FAILURE_RE = re.compile(
    r"UtilConnectToInteropServer|UtilBindVsockAnyPort|UtilAcceptVsock|"
    r"Exec format error|interop",
    re.IGNORECASE,
)


def _interop_socket_answers(path: str) -> bool:
    """A socket that accepts a connection right now. A socket file outlives
    the server that made it, so its existence proves nothing.

    WSL's init creates the interop socket as root before it drops to the
    user (and opens it to everyone), so root's is the normal owner; this
    user's is accepted too. Another user's, and a symlink, are not — the
    current value included."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid not in (0, os.getuid()):
        return False
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    probe.settimeout(0.5)
    try:
        probe.connect(path)
    except OSError:
        return False
    finally:
        probe.close()
    return True


def wsl_interop_env() -> dict[str, str]:
    """This process's environment with WSL_INTEROP naming a socket that answers.

    Kept when the current one answers, or when nothing better answers (WSL 1
    has no socket; a guess would not help). Otherwise the newest of this
    user's /run/WSL/*_interop sockets that accepts a connection is used. Any
    answering interop server can start a Windows program; whether it did is
    still judged by the program's own result (run_opener).
    """
    env = dict(os.environ)
    if _interop_socket_answers(env.get("WSL_INTEROP", "")):
        return env
    try:
        names = os.listdir(WSL_INTEROP_DIR)
    except OSError:
        return env
    candidates = []
    for name in names:
        path = os.path.join(WSL_INTEROP_DIR, name)
        if not name.endswith("_interop") or os.path.islink(path):
            continue
        with contextlib.suppress(OSError):
            candidates.append((os.stat(path).st_mtime, path))
    for _, path in sorted(candidates, reverse=True):
        if _interop_socket_answers(path):
            env["WSL_INTEROP"] = path
            break
    return env


def wsl_interop_problem() -> str | None:
    """Why this distro cannot run Windows programs at all, or None if it
    can (or if it cannot be told: binfmt_misc not readable)."""
    try:
        entries = os.listdir(BINFMT_DIR)
    except OSError:
        return None
    if not any(name.startswith("WSLInterop") for name in entries):
        return "Windows interop is turned off in this distro ([interop] enabled=false in /etc/wsl.conf)"
    return None


def run_opener(
    argv: list[str], *, trust_exit_status: bool = True, confirm: bool = False,
    input_data: bytes | None = None,
) -> None:
    """Run `open`/`xdg-open` and raise OSError if it reports a failure.

    The opener used to be fired and forgotten, so a backend that had lost its
    window-server session answered "opened" while nothing opened (2026-09-25:
    a sidecar left from 2026-09-18 ran `open` without effect; a fresh one
    worked). Waiting for the exit status turns that into a visible error.
    `open` returns within a second; if it has not, it is left running and the
    request is treated as delivered.

    explorer.exe exits 1 even when it opened the window, so for it only a
    failure to start at all is an error (``trust_exit_status=False``).
    explorer.exe hands the window over and returns at once; when it has not
    returned in time nothing says a window opened, so with ``confirm`` that
    is an error too, and the caller shows the path instead.
    """
    wsl = host_kind() == "wsl"
    proc = subprocess.Popen(
        argv,
        stdin=subprocess.PIPE if input_data is not None else subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        start_new_session=True,
        env=wsl_interop_env() if wsl else None,
    )
    try:
        _, err = proc.communicate(input=input_data, timeout=OPENER_WAIT_SECONDS)
    except subprocess.TimeoutExpired as exc:
        # Whatever it said before the wait ran out still counts.
        detail = (exc.stderr or b"").decode("utf-8", "replace").strip()
        if wsl and WSL_INTEROP_FAILURE_RE.search(detail):
            raise OSError(f"{argv[0]} did not start: {detail[:300]}") from None
        if confirm:
            raise OSError(
                f"{argv[0]} did not finish within {OPENER_WAIT_SECONDS:g} s; "
                "whether it opened is not confirmed"
            ) from None
        return
    detail = (err or b"").decode("utf-8", "replace").strip()
    failed = proc.returncode != 0 and trust_exit_status
    # A Windows program that never started says so on stderr, whatever its
    # exit status is trusted to mean.
    if wsl and proc.returncode != 0 and WSL_INTEROP_FAILURE_RE.search(detail):
        failed = True
    if failed:
        message = f"{argv[0]} exited {proc.returncode}" + (f": {detail[:300]}" if detail else "")
        print(f"[opener] {message}", file=sys.stderr, flush=True)
        raise OSError(message)


# The URL reaches PowerShell as literal UTF-8 on stdin, so quoting, percent
# escapes and query delimiters do not pass through a Windows command parser.
_WINDOWS_OPEN_URL_PS = """
if (([System.Diagnostics.Process]::GetCurrentProcess().SessionId -eq 0) -or
    (-not [Environment]::UserInteractive)) {
    throw 'The backend cannot reach the Windows desktop. Start it from Windows Terminal.'
}
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
Start-Process -FilePath ([Console]::In.ReadToEnd()) -ErrorAction Stop
"""


def launch_url(url: str, *, use_wslview: bool = True) -> None:
    """Hand a web URL to the OS default browser (Windows' browser under WSL)."""
    kind = host_kind()
    if kind == "mac":
        run_opener(["open", url])
    elif kind == "wsl":
        if problem := wsl_interop_problem():
            raise OSError(problem)
        wslview = shutil.which("wslview") if use_wslview else None
        powershell = windows_powershell()
        if wslview:
            try:
                run_opener([wslview, url], confirm=True)
                return
            except OSError:
                if not powershell:
                    raise
        if not powershell:
            raise OSError("cannot open the Windows browser: neither wslview nor powershell.exe was found")
        command = base64.b64encode(_WINDOWS_OPEN_URL_PS.encode("utf-16-le")).decode("ascii")
        run_opener([powershell, "-NoProfile", "-NonInteractive", "-EncodedCommand", command],
                   input_data=url.encode("utf-8"), confirm=True)
    else:
        run_opener(["xdg-open", url])


class RevealUnavailable(OSError):
    """The file manager could not be reached; `shown` is the path to show the
    person instead, spelled the way their file manager would take it."""

    def __init__(self, reason: str, shown: str) -> None:
        super().__init__(reason)
        self.shown = shown


# A directory that is a macOS bundle (.app and the like) is a program or a
# document to the system: `open` on it launches the app instead of showing the
# folder. Recognised by its suffix or, for one with an unusual name, by
# Contents/Info.plist. A bundle, and any symlink, is revealed (`open -R`),
# never opened; only a plain folder is opened.
MAC_BUNDLE_SUFFIXES = frozenset({
    ".app", ".appex", ".bundle", ".framework", ".plugin", ".kext", ".prefpane",
    ".saver", ".xpc", ".qlgenerator", ".mdimporter", ".component", ".action",
    ".workflow", ".pkg", ".mpkg", ".photoslibrary", ".musiclibrary", ".rtfd",
    ".playground", ".xcodeproj", ".xcworkspace", ".scptd", ".docset",
})


def is_mac_bundle(path: pathlib.Path) -> bool:
    if not path.is_dir():
        return False
    if path.suffix.lower() in MAC_BUNDLE_SUFFIXES:
        return True
    return (path / "Contents" / "Info.plist").is_file()


def reveal_in_finder(path: pathlib.Path) -> str:
    """Show a local path in the file manager: a plain folder opens; a file, a
    bundle or a symlink is revealed (selected in its folder), never launched."""
    kind = "dir" if path.is_dir() else "file"
    host = host_kind()
    if host == "mac":
        if kind == "dir" and (path.is_symlink() or is_mac_bundle(path.resolve())):
            kind = "bundle"
        argv = ["open", str(path)] if kind == "dir" else ["open", "-R", str(path)]
    elif host == "wsl":
        # /mnt/c/... becomes C:\..., a distro path \\wsl.localhost\<distro>\...
        target, unconverted = None, None
        try:
            target = windows_path(path)
        except OSError as exc:
            unconverted = str(exc)
        shown = target or str(path)
        explorer = windows_exe("explorer.exe")
        problem = wsl_interop_problem() or (
            None if explorer else "explorer.exe is not reachable from this WSL distro"
        )
        if problem:
            raise RevealUnavailable(problem, shown)
        if target is None:
            raise RevealUnavailable(unconverted or "wslpath gave no Windows path", shown)
        argv = [explorer, target] if kind == "dir" else [explorer, "/select,", target]
        try:
            run_opener(argv, trust_exit_status=False, confirm=True)
        except OSError as exc:
            raise RevealUnavailable(str(exc), shown) from exc
        return kind
    else:
        argv = ["xdg-open", str(path if kind == "dir" else path.parent)]
    run_opener(argv)
    return kind


def windows_path(path: pathlib.Path) -> str:
    """The Windows spelling of a WSL path (\\\\wsl.localhost\\... or C:\\...)."""
    try:
        done = subprocess.run(
            ["wslpath", "-w", str(path)],
            capture_output=True, text=True, timeout=OPENER_WAIT_SECONDS, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise OSError(f"wslpath could not run: {exc}") from exc
    converted = done.stdout.strip()
    if done.returncode != 0 or not converted:
        raise OSError(f"wslpath -w failed: {done.stderr.strip()[:300] or done.returncode}")
    return converted
