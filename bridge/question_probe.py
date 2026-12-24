"""Tell whether an agent back at its idle prompt has just asked a question."""

from __future__ import annotations

import re
import subprocess
import time
from typing import Any

from runtime_target import require_target, tmux_argv, tmux_env

# The dashboard recognises only interactive AskUserQuestion widgets.  ORRERY
# also needs to surface a normal prose question when the agent has returned to
# its idle prompt (for example, a push confirmation).  Keep this deliberately
# narrow: only the *last* substantive line before the idle prompt counts.  The
# TUI hard-wraps prose at pane width, so a "?" mid-paragraph can end a rendered
# line; requiring the final substantive line kills that false positive while a
# message that visually ends with "?" still reads as a question to the human.
_PENDING_QUESTION_LINE_RE = re.compile(r"^\s*\S[^\n]{6,258}[?？]\s*$")
_SUBSTANTIVE_LINE_RE = re.compile(r"[0-9A-Za-z぀-ヿ一-鿿]")
_IDLE_PROMPT_RE = re.compile(r"(?m)^\s*[❯>]\s*$")
_QUESTION_PROBE_TTL = 4.0
_question_probe_cache: dict[str, tuple[float, bool]] = {}
# A pane that has not changed since it was read needs no new capture-pane.
# Agents waiting for a reply cost a capture-pane and its admission (ps,
# list-panes, display-message) each, about every other roster poll, for
# screens that never change. One list-panes -a, taken by each probe when it
# decides, says whether the pane changed: see _question_target and
# _unchanged_since_read. Taken per probe, not shared over time, so a reused
# answer reflects the pane as of that listing. The listing adds one process
# per probe; it is given _QUESTION_LISTING_TIMEOUT and, if slower, the probe
# reads the session as before. The listings of one roster answer share that
# time as one budget (roster_pass): once spent, or after a failure, the rest of
# the answer reads as before, so listing adds at most the budget per answer.
_QUESTION_PROOF_MAX_AGE = 30.0
_QUESTION_LISTING_TIMEOUT = 0.3
_question_proofs: dict[str, dict[str, Any]] = {}
# The last reason a pane probe was refused, per session (tests read it; the
# probe itself shows "no question", as any failed probe always has).
_question_refusals: dict[str, str] = {}
_QUESTION_LISTING_FORMAT = "\t".join((
    "#{session_id}", "#{session_name}", "#{session_created}",
    "#{window_active}", "#{pane_active}", "#{pane_id}", "#{window_activity}",
))


def _pending_question_in(text: str) -> bool:
    tail = "\n".join(text.splitlines()[-32:])
    prompts = list(_IDLE_PROMPT_RE.finditer(tail))
    if prompts:
        before_prompt = tail[: prompts[-1].start()].splitlines()
        for line in reversed(before_prompt):
            if not _SUBSTANTIVE_LINE_RE.search(line):
                continue  # skip blanks / box-drawing chrome
            return bool(_PENDING_QUESTION_LINE_RE.match(line))
    return False


def _question_target(session: str, tmux_bin, roster_pass: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The pane a session-targeted capture reads now (the active pane of the
    active window), from a list-panes -a taken at this moment. None when that
    pane cannot be told exactly, or the listing takes longer than
    _QUESTION_LISTING_TIMEOUT: the caller then reads the session as before.

    roster_pass is shared by the probes of one roster answer (they run one
    after another). The listings of one answer share one time budget,
    _QUESTION_LISTING_TIMEOUT in total, whether they succeed or not. Once it
    is spent, or a listing fails, the rest of that answer reads as before
    without listing: listing adds at most that budget to the whole answer."""
    timeout = _QUESTION_LISTING_TIMEOUT
    if roster_pass is not None:
        if roster_pass.get("listing_failed"):
            return None
        timeout -= roster_pass.get("listing_spent", 0.0)
        if timeout <= 0:
            roster_pass["listing_failed"] = True
            return None
    started = time.monotonic()
    try:
        result = subprocess.run(
            tmux_argv(tmux_bin, "list-panes", "-a", "-F", _QUESTION_LISTING_FORMAT),
            capture_output=True, text=True, timeout=timeout, **tmux_env(tmux_bin),
        )
    except (OSError, subprocess.SubprocessError):
        result = None
    if roster_pass is not None:
        roster_pass["listing_spent"] = roster_pass.get("listing_spent", 0.0) + time.monotonic() - started
    if result is None or result.returncode != 0:
        if roster_pass is not None:
            roster_pass["listing_failed"] = True
        return None
    rows = [line.split("\t") for line in result.stdout.splitlines()]
    active = [r for r in rows if len(r) == 7 and r[1] == session and r[3] == "1" and r[4] == "1"]
    if len(active) != 1:
        return None
    session_id, _name, created, _w, _p, pane_id, activity = active[0]
    if not (re.fullmatch(r"\$[0-9]+", session_id) and re.fullmatch(r"%[0-9]+", pane_id)
            and created.isdigit() and activity.isdigit()):
        return None
    return {"session_id": session_id, "created": created, "pane_id": pane_id, "activity": int(activity)}


def _unchanged_since_read(target: dict[str, Any] | None, proof: dict[str, Any] | None) -> bool:
    """True only when the pane is provably the one read and unchanged since.

    tmux keeps window_activity in whole seconds. A read that began in the same
    second as the last activity may have missed output written later in that
    second, so the read must have begun in a strictly later second."""
    return (target is not None and proof is not None
            and all(target[k] == proof[k] for k in ("session_id", "created", "pane_id", "activity"))
            and int(proof["read_started"]) > target["activity"]
            and time.time() - proof["read_started"] < _QUESTION_PROOF_MAX_AGE)


def _admitted_pane(value: Any, session: str, target: dict[str, Any]) -> bool:
    """The pane-only admission proof belongs to the session the listing chose."""
    rows = value.get("panes") if isinstance(value, dict) else None
    return (isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict)
            and rows[0].get("pane_id") == target["pane_id"]
            and rows[0].get("session_id") == target["session_id"]
            and rows[0].get("session") == session)


def _read_session_as_before(session: str, tmux_bin) -> bool:
    require_target(tmux_bin, "capture", session=session)
    # "=name:" (exact session, its active pane). capture-pane takes a target
    # pane, and tmux 3.6 does not resolve a bare "=name" as one ("can't find
    # pane"), so the probe always read nothing.
    result = subprocess.run(
        tmux_argv(tmux_bin, "capture-pane", "-p", "-J", "-t", "=" + session + ":", "-S", "-36"),
        capture_output=True, text=True, timeout=2, **tmux_env(tmux_bin),
    )
    return _pending_question_in(result.stdout) if result.returncode == 0 else False


def pane_has_pending_user_question(session: str, tmux_bin="tmux",
                                   roster_pass: dict[str, Any] | None = None) -> bool:
    """Detect a recent prose question followed by Claude's idle prompt."""
    now = time.monotonic()
    cached = _question_probe_cache.get(session)
    if cached and now - cached[0] < _QUESTION_PROBE_TTL:
        return cached[1]
    target = _question_target(session, tmux_bin, roster_pass)
    proof = _question_proofs.get(session)
    if _unchanged_since_read(target, proof):
        _question_probe_cache[session] = (now, proof["pending"])
        return proof["pending"]
    _question_proofs.pop(session, None)
    _question_refusals.pop(session, None)
    pending = False
    try:
        if target is None:
            # The pane cannot be told exactly (no listing, or not one active
            # pane): read the session as before and keep nothing for reuse.
            pending = _read_session_as_before(session, tmux_bin)
        else:
            # The shared admission takes exactly one selector: the pane alone.
            try:
                value = require_target(tmux_bin, "capture", pane=target["pane_id"])
            except RuntimeError as exc:
                # Refused: the answer is "no question" for this probe, as for
                # any failed probe. No retry under another selector.
                _question_refusals[session] = str(exc) or type(exc).__name__
                raise
            if value is None:
                # Pure legacy admission (no shared helper, no proof): the old read.
                pending = _read_session_as_before(session, tmux_bin)
            elif not _admitted_pane(value, session, target):
                # The pane moved to another session since the listing.
                _question_refusals[session] = "PANE_NOT_IN_SESSION"
            else:
                read_started = time.time()
                result = subprocess.run(
                    tmux_argv(tmux_bin, "capture-pane", "-p", "-J", "-t", target["pane_id"], "-S", "-36"),
                    capture_output=True, text=True, timeout=2, **tmux_env(tmux_bin),
                )
                if result.returncode == 0:
                    pending = _pending_question_in(result.stdout)
                    _question_proofs[session] = {**target, "read_started": read_started, "pending": pending}
    except (OSError, RuntimeError, subprocess.SubprocessError):
        pending = False
    _question_probe_cache[session] = (now, pending)
    return pending
