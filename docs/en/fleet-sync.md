# Main / sub machine sync (opt-in)

Sub machines follow the version (a pair of Cockpit and Telemetry commits) that
the main machine is running. The default is Off, and the normal update command
is unchanged.

## Roles

Write it in `~/.orrery/fleet.json` on each machine. Missing or unreadable is `off`.

```json
{"schema": 1, "role": "sub", "main": "<linked peer label>"}
```

| Role | What the scheduled run does |
|---|---|
| `off` (default) | Nothing |
| `main` | Reports the version this machine runs. It never updates itself (`"main": null`) |
| `sub` | Follows the version of the chosen main (a linked peer) |

The role is stored in that machine's `~/.orrery/fleet.json`. It is not synced
like a display preference and no other machine can read or write it. Saving it
fetches and updates nothing. Where the scheduler is already enabled, the next
cycle acts on the new role.

## What a sub takes from the main

The sub reads the main's machine information through its own Cockpit and the
existing peer connection (mutual TLS with a pinned certificate). It uses only
two commit IDs. It fetches from its own Git remotes and does nothing when:

- the main cannot be reached, or its report is more than 15 minutes old
- the main is not in a state to report a version
- the main's GitHub repositories differ from the sub's remotes
- either commit lacks a successful push CI run on master (or CI cannot be read)
- a commit is not on the remote's master, or the checkout cannot fast-forward

It never falls back to another source.

The main reports a version only when both checkouts are unchanged, the running
Cockpit matches its checkout, and both HEADs are on the remote's master. Telemetry is checked against the commit the
running dashboard returns (recorded when it was installed); a version that returns
none, or was installed from a changed checkout, is not reported.
**While the main has commits that are not on master, subs do not follow it.**

## Scheduler

```sh
python3 scripts/fleet_sync.py
python3 scripts/fleet_schedule.py
python3 scripts/fleet_schedule.py --enable
```

The first two only check. Pass `--cockpit-remote` and `--telemetry-remote` when
the remote is not named origin. The last registers a macOS LaunchAgent or a
Linux user systemd timer that runs about every five minutes. Enable it on the
main and on each sub; a sub lags by up to about ten minutes.

macOS uses the desktop app's backend restart. Linux uses
`orrery-cockpit.service` with the backend lifecycle shutdown guard. This feature
does not create `orrery-cockpit.service`; without it the Cockpit is left running
and waits for a manual restart.

## When an update waits

A machine with live agents (including waiting ones) or changed checkouts defers
and reads the main again next cycle. Resident event sinks (program
`orrery-muse` or `orrery-dot`) are not counted: an update neither stops nor
restarts them, though their calls through the dashboard fail while it restarts.
A row with an unknown program still defers.

A refusal by the updater before anything changed is also a deferral. A failure
or interruption during installation halts automatic updates. Database and
service state cannot always be rolled back safely, so there is no automatic
rollback. The result and the earlier commits are stored in
`~/.local/state/orrery/fleet/<scope>/state.json` (under `XDG_STATE_HOME` when
set). Run `fleet_sync.py --apply --retry` after fixing the cause. `--retry` also
clears a pending restart overtaken by a manual update.

To stop, set the role to `off`, run
`systemctl --user disable --now orrery-fleet-sync.timer` on Linux, or unload the
LaunchAgent on macOS after confirming in the logs that no update is running.
