"""The tmux control bridge of one named session, with its window size kept for release."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from control_server import TmuxControlBridge


@dataclass(frozen=True)
class WindowSizeSnapshot:
    """tmux window state captured immediately before ORRERY first claims it."""

    local_option: str | None
    width: int
    height: int


class SessionTmuxBridge(TmuxControlBridge):
    """The proven v1 bridge, scoped to one named v2 session."""

    async def broadcast(self, payload: dict[str, Any]) -> None:
        event = dict(payload)
        event.setdefault("session", self.config.session)
        await super().broadcast(event)

    async def send_json(self, websocket: Any, payload: dict[str, Any]) -> None:
        event = dict(payload)
        event.setdefault("session", self.config.session)
        await super().send_json(websocket, event)

    async def capture_window_size(self, window_id: str) -> WindowSizeSnapshot | None:
        """Capture local policy presence/value and exact grid before a claim."""
        option = await self.send_command(
            ["show-window-options", "-v", "-t", window_id, "window-size"],
            wait=True,
        )
        size = await self.send_command(
            [
                "display-message",
                "-p",
                "-t",
                window_id,
                "#{window_width}\t#{window_height}",
            ],
            wait=True,
        )
        if option is None or not option.ok or size is None or not size.ok or not size.lines:
            return None
        fields = size.lines[0].split("\t")
        if len(fields) != 2:
            return None
        try:
            width, height = int(fields[0]), int(fields[1])
        except ValueError:
            return None
        local_option = option.lines[0].strip() if option.lines else None
        return WindowSizeSnapshot(local_option or None, width, height)

    async def restore_window_size(
        self,
        window_id: str,
        snapshot: WindowSizeSnapshot,
    ) -> bool:
        """Restore one ORRERY-owned window to its exact pre-claim state."""
        resized = await self.send_command(
            [
                "resize-window",
                "-t",
                window_id,
                "-x",
                str(snapshot.width),
                "-y",
                str(snapshot.height),
            ],
            wait=True,
        )
        if resized is None or not resized.ok:
            return False

        refreshed = await self.send_command(
            [
                "refresh-client",
                "-C",
                f"{window_id}:{snapshot.width}x{snapshot.height}",
            ],
            wait=True,
        )
        if refreshed is None or not refreshed.ok:
            return False

        option_args = ["set-option", "-w", "-t", window_id]
        if snapshot.local_option is None:
            option_args.extend(["-u", "window-size"])
        else:
            option_args.extend(["window-size", snapshot.local_option])
        restored = await self.send_command(option_args, wait=True)
        if restored is None or not restored.ok:
            return False

        for pane in self.panes.values():
            if pane.window_id == window_id:
                self._schedule_pane_resync(pane.pane_id)
        return True
