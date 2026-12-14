# Automatic updates across machines (opt-in)

Pin multiple Cockpit and Telemetry installations to the same pair of revisions
that have passed CI. The normal update commands and existing machine
configuration are unchanged.

## Distribution source

Set the Actions repository variable `ORRERY_FLEET_TELEMETRY_REPO` in the
Cockpit GitHub repository to the corresponding public Telemetry repository
in `owner/repository` format. The Publish fleet release workflow checks the
latest push CI on both master branches whenever Cockpit master CI succeeds
and every hour. If either run is incomplete or fails, the previous release
is retained. The `fleet-release.json` file on the `fleet-release` branch
records the commits and CI run IDs. Restrict write access to this branch
to trusted administrators.

## On each machine

Configure Git remotes for both repositories pointing at the distribution
source, and ensure the existing checkouts can fast-forward to the release.
The updater does not discard divergent local history. In the example both
remotes are named fork; the default is origin.

```sh
python3 scripts/fleet_sync.py --cockpit-remote fork --telemetry-remote fork
python3 scripts/fleet_schedule.py --cockpit-remote fork --telemetry-remote fork
python3 scripts/fleet_schedule.py --cockpit-remote fork --telemetry-remote fork --enable
```

The first two commands only check the configuration. The last registers
a macOS LaunchAgent or Linux user systemd timer. After registration it
checks approximately every five minutes and checks again after network
connectivity returns. On macOS the existing desktop backend restart
mechanism is used; on Linux the updater uses `orrery-cockpit.service` and
the backend lifecycle drain/shutdown guards. Confirm that the intended
service is in use before enabling the schedule.

For safety, this initial version defers updates on machines with any live
agents, including waiting agents. It neither accepts update commands from
other machines nor adds arbitrary remotes. Updates are also deferred when
local changes exist. Each machine updates independently; this is not an
atomic fleet-wide cutover. The pre-install commits and result are stored
in `$XDG_STATE_HOME/orrery/fleet/<scope>/state.json` (default:
`~/.local/state/orrery/fleet/<scope>/state.json`). Failure or interruption
halts automatic updates. Because database and service state cannot always
be safely rolled back, the updater does not perform automatic rollback
using Git reset. Use `fleet_sync.py --apply --retry` only after investigating
and recovering from the failure. The Telemetry API does not currently
return the running binary's commit, so successful installation, checkout
SHAs, and dashboard health are checked instead.

To stop scheduling on Linux, run
`systemctl --user disable --now orrery-fleet-sync.timer` (this does not stop
an in-progress service). On macOS, confirm in the logs that any update has
finished before unloading the LaunchAgent.

## Viewing synchronization status

Settings → Orrery → Fleet sync displays the latest reported status of each
linked machine. The running Cockpit commit and installed Telemetry commit
are compared with the selected release pair. Each machine has one configured
scheduler; its display report is stored at
`~/.local/state/orrery/fleet/status.json` (or under XDG_STATE_HOME).
Old Telemetry releases, unconfigured schedulers, and unavailable peers do
not appear as synchronized. Reports older than 15 minutes are marked stale.
The visible Settings section checks once per minute and Refresh reads it
on demand. These are read-only observations; the panel cannot instruct a
peer to install an update.
