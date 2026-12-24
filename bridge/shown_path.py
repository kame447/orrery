"""Match a path printed in a pane to the real file or folder it names."""

from __future__ import annotations

import os
import pathlib
import re
from pathlib import Path

# Claude Code shortens a long path to fit its pane, with one "…" standing for
# any run of characters — across folders too: "runs/The-fin-to-lim…/note.md"
# is runs/The-fin-to-limb-…-20261001T224253/draft/note.md. Clicked as printed
# it named nothing, so the cockpit answered "no such path" (2026-10-01
# seminar, a narrow pane under WSL).
#
# The "…" is read only when the text names nothing as it is. The search runs
# under the folder before the "…", never follows or returns a symlink (so it
# stays under that folder), and stops after ELLIPSIS_MAX_ENTRIES entries in
# all — the top folder's included, across every prefix a probe tries. A
# search cut short resolves nothing; several matches open nothing and are
# listed for the person to choose from.
ELLIPSIS = "\u2026"
ELLIPSIS_MAX_DEPTH = 6
ELLIPSIS_MAX_ENTRIES = 5000
SHOWN_PATH_MAX_LISTED = 5


class WalkBudget:
    """Directory entries an ellipsis search may still look at."""

    def __init__(self, entries: int | None = None) -> None:
        self.left = ELLIPSIS_MAX_ENTRIES if entries is None else entries
        self.exhausted = False

    def take(self) -> bool:
        if self.left <= 0:
            self.exhausted = True
            return False
        self.left -= 1
        return True


def shown_path_matches(
    text: str, budget: WalkBudget | None = None
) -> list[pathlib.Path] | None:
    """The existing paths ``text`` may name, reading one "…" as Claude Code's
    shortening when the text itself names nothing. None when the search ran
    out of budget: then nothing is known, not "no match"."""
    path = pathlib.Path(text).expanduser()
    if path.exists():
        return [path]
    if text.count(ELLIPSIS) != 1:
        return []
    head, tail = str(path).split(ELLIPSIS)
    base, _, prefix = head.rpartition("/")
    base = base or "/"
    if not tail or not os.path.isdir(base):
        return []
    budget = budget or WalkBudget()
    matches: list[pathlib.Path] = []
    pending = [(base, 0)]
    while pending:
        folder, depth = pending.pop()
        try:
            entries = os.scandir(folder)
        except OSError:
            continue
        with entries:
            for entry in entries:
                if not budget.take():
                    return None
                if depth == 0 and not entry.name.startswith(prefix):
                    continue
                try:
                    if entry.is_symlink():
                        continue
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                if entry.path.endswith(tail) and len(entry.path) >= len(head) + len(tail):
                    matches.append(pathlib.Path(entry.path))
                if is_dir and depth < ELLIPSIS_MAX_DEPTH:
                    pending.append((entry.path, depth + 1))
    return sorted(matches)


def resolve_shown_path(text: str) -> pathlib.Path | None:
    """The one existing path ``text`` names, or None (nothing, several, or
    the search ran out)."""
    matches = shown_path_matches(text)
    return matches[0] if matches and len(matches) == 1 else None


def probe_shown_path(text: str, *, cwd: Path | None = None) -> tuple[str, list[pathlib.Path]] | None:
    """The longest leading part of ``text`` that names an existing path, with
    what it names. One budget covers every prefix tried."""
    if cwd is None and not text.startswith(("/", "~")):
        return None
    # Candidate ends: before any ASCII / ideographic space and before any
    # non-ASCII character (prose such as "…/logs はうまくいかない" follows a
    # path without a space), plus the end of the text. Longest first.
    ends = [
        i for i, ch in enumerate(text)
        if ch in " \u3000)]}>\"'`" or (cwd is None and not ch.isascii() and ch != ELLIPSIS)
    ]
    ends.append(len(text))
    seen: set[str] = set()
    budget = WalkBudget()
    for end in sorted(set(ends), reverse=True):
        candidate = text[:end].rstrip(" \u3000")
        stripped = candidate.rstrip(".,;:!?")
        if cwd is not None:
            # Use literal names before interpreting punctuation or :line:column.
            for name in (candidate, stripped, re.sub(r":[0-9]+(?::[0-9]+)?$", "", stripped)):
                if name in seen or not re.fullmatch(r"[^/:]+/[^/].*", name):
                    continue
                seen.add(name)
                path = cwd / name
                try:
                    if path.exists():
                        return stripped if name != candidate else candidate, [path]
                except OSError:
                    continue
            continue
        candidate = stripped
        if len(candidate) < 2 or candidate in seen:
            continue
        seen.add(candidate)
        try:
            matches = shown_path_matches(candidate, budget)
        except OSError:
            continue
        if matches is None:
            return None
        if matches:
            return candidate, matches
    return None


def longest_existing_path_prefix(text: str) -> str | None:
    """Return the longest space-delimited prefix of ``text`` that names an existing path.

    Pane output prints paths with spaces unquoted ("…/21_Coding Projects/orrery"),
    so the client cannot tell where the path ends. Try the whole text first, then
    drop one space-separated word at a time.
    """
    found = probe_shown_path(text)
    return found[0] if found else None
