"""Fleet release and update policy tests without network or real services."""
from argparse import Namespace
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import fleet_release as release
import fleet_sync as sync

A, B, C, D = (c * 40 for c in "abcd")
CORE, TELEMETRY = "example/cockpit", "example/telemetry"


def manifest():
    return {"schema": 1, "cockpit": {"repository": CORE, "commit": A, "ci_run_id": 1},
            "telemetry": {"repository": TELEMETRY, "commit": B, "ci_run_id": 2}}


def run_row(repo, sha, conclusion="success", **extra):
    return {"id": 1, "head_sha": sha, "head_branch": "master", "event": "push",
            "head_repository": {"full_name": repo}, "created_at": "2026-01-01T00:00:00Z",
            "status": "completed", "conclusion": conclusion, **extra}


def test_release_requires_successful_push_ci_for_both_exact_heads():
    def request(path):
        repo = CORE if CORE in path else TELEMETRY
        sha = A if repo == CORE else B
        if path.endswith("/commits/master"):
            return {"sha": sha}
        return {"workflow_runs": [run_row(repo, sha)]}
    pair = release.select_release(CORE, TELEMETRY, request)
    assert pair["cockpit"]["commit"] == A
    assert pair["telemetry"]["commit"] == B


@pytest.mark.parametrize("state", ["failure", "cancelled", None])
def test_release_refuses_non_green_head(state):
    def request(path):
        repo = CORE if CORE in path else TELEMETRY
        sha = A if repo == CORE else B
        if path.endswith("/commits/master"):
            return {"sha": sha}
        return {"workflow_runs": [run_row(repo, sha, state if repo == TELEMETRY else "success")]}
    assert release.select_release(CORE, TELEMETRY, request) is None


def test_release_refuses_old_green_run_after_newer_failure():
    old = run_row(CORE, A)
    new = {**old, "id": 2, "created_at": "2026-01-02T00:00:00Z", "conclusion": "failure"}
    assert release.green_revision(CORE, A, lambda _: {"workflow_runs": [old, new]}) is None


def test_release_refuses_branch_movement():
    calls = 0
    def request(path):
        nonlocal calls
        repo = CORE if CORE in path else TELEMETRY
        sha = A if repo == CORE else B
        if path.endswith("/commits/master"):
            calls += 1
            return {"sha": C if calls > 2 and repo == CORE else sha}
        return {"workflow_runs": [run_row(repo, sha)]}
    assert release.select_release(CORE, TELEMETRY, request) is None


@pytest.mark.parametrize("bad", ["main", "a" * 39, "a" * 41, "a" * 39 + ";"])
def test_manifest_rejects_invalid_commit(bad):
    pair = manifest()
    pair["cockpit"]["commit"] = bad
    with pytest.raises(ValueError):
        release.validate_manifest(pair)


def test_manifest_bound_to_selected_remotes(monkeypatch, tmp_path):
    monkeypatch.setattr(sync, "repository", lambda root, remote: CORE if root.name == "core" else "other/telemetry")
    monkeypatch.setattr(sync, "get_json", lambda url: manifest())
    with pytest.raises(ValueError, match="selected local remotes"):
        sync.release_for(tmp_path / "core", tmp_path / "telemetry", "origin", "origin")


@pytest.mark.parametrize("roster", [{"scope": "live", "agents": [{"running": True}]},
                                  {"scope": "live", "agents": [{"act_state": "waiting"}]},
                                  {"scope": "all", "agents": []}, {}])
def test_busy_or_unverifiable_roster_defers(monkeypatch, roster):
    monkeypatch.setattr(sync, "get_json", lambda url: roster)
    with pytest.raises(sync.Deferred):
        sync.require_idle(8791)


def test_empty_verified_roster_allows_update(monkeypatch):
    monkeypatch.setattr(sync, "get_json", lambda url: {"scope": "live", "agents": []})
    sync.require_idle(8791)


def test_previous_failed_install_cannot_be_overwritten_automatically(tmp_path, monkeypatch):
    state = tmp_path / "state.json"
    sync.write_state(state, status="failed", previous={"cockpit": C, "telemetry": D})
    monkeypatch.setattr(sync, "installed_root", lambda: tmp_path)
    monkeypatch.setattr(sync, "git", lambda *args: A)
    monkeypatch.setattr(sync, "release_for", lambda *args: pytest.fail("must not start another release"))
    args = Namespace(cockpit_root=tmp_path, apply=True, retry=False)
    with pytest.raises(sync.Deferred, match="operator review"):
        sync.run(args, state)


def test_busy_machine_never_calls_installer(tmp_path, monkeypatch):
    state = tmp_path / "state.json"
    root, telemetry = tmp_path / "core", tmp_path / "telemetry"
    monkeypatch.setattr(sync, "installed_root", lambda: telemetry)
    monkeypatch.setattr(sync, "git", lambda path, *args: C if path == root else D)
    monkeypatch.setattr(sync, "release_for", lambda *args: manifest())
    monkeypatch.setattr(sync, "local_health", lambda *args: {"commit": C})
    monkeypatch.setattr(sync, "require_idle", lambda *args: (_ for _ in ()).throw(sync.Deferred("busy")))
    monkeypatch.setattr(sync.subprocess, "run", lambda *args, **kw: pytest.fail("must not run installer"))
    args = Namespace(cockpit_root=root, cockpit_remote="origin", telemetry_remote="origin",
                     apply=True, retry=False, port=8791)
    with pytest.raises(sync.Deferred, match="busy"):
        sync.run(args, state)
    assert not state.exists()


def test_scheduler_uses_local_explicit_arguments(tmp_path, monkeypatch):
    import fleet_schedule as scheduler
    import plistlib
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    args = Namespace(cockpit_root=tmp_path / "space here", cockpit_remote="fork",
                     telemetry_remote="fork", port=8791, telemetry_port=8770)
    files, _ = scheduler.definitions(args, "linux", tmp_path)
    service = next(v.decode() for k, v in files.items() if k.suffix == ".service")
    assert "--apply" in service and "--restart" in service and '"systemd"' in service
    assert "space here/scripts/fleet_sync.py" in service
    files, logs = scheduler.definitions(args, "darwin", tmp_path)
    plist = plistlib.loads(next(iter(files.values())))
    assert plist["StartInterval"] == 300
    assert plist["ProgramArguments"][-3:] == ["--restart", "desktop", "--apply"]
    assert logs.is_relative_to(tmp_path)


def test_status_report_omits_paths_and_dry_run(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    args = Namespace(apply=False)
    sync.report(args, "deferred", current={"cockpit": A, "telemetry": B})
    assert not sync.status_path().exists()
    args.apply = True
    sync.report(args, "deferred", current={"cockpit": A, "telemetry": B},
                target={"cockpit": C, "telemetry": D}, manifest=manifest(),
                running=A, reason="live agent sessions exist; update deferred")
    data = json.loads(sync.status_path().read_text())
    assert data["status"] == "deferred"
    assert data["installed"]["cockpit"] == A and data["released"]["telemetry"] == D
    assert data["running_cockpit"] == A
    assert data["repositories"] == {"cockpit": CORE, "telemetry": TELEMETRY}
    assert "root" not in data
    sync.report(args, "current", current={"cockpit": C, "telemetry": D},
                target={"cockpit": C, "telemetry": D}, running=C)
    assert sync.read_state(sync.status_path())["repositories"] == data["repositories"]


def test_settings_status_distinguishes_missing_stale_mismatched_and_verified():
    import shutil
    import subprocess
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is unavailable")
    js = Path(__file__).resolve().parents[1] / "fleet_sync_status.js"
    subprocess.run([node, "-e", """
const assert=require('node:assert/strict');
const {normalize,compareRelease,machines}=require(process.argv[1]);
const a='a'.repeat(40),b='b'.repeat(40),c='c'.repeat(40);
const row={schema:1,status:'current',checked_at:1000,running_cockpit:a,
  installed:{cockpit:a,telemetry:b},released:{cockpit:a,telemetry:b}};
const state=normalize(row,1000);
assert.equal(state.label,'Synced');
assert.equal(normalize({...row,running_cockpit:c},1000).label,'Not verified');
assert.equal(normalize({...row,checked_at:1},1000).label,'Status stale');
assert.equal(normalize(null,1000),null);
assert.equal(normalize({...row,reason:'<script>unsafe</script>'},1000).reason,null);
assert.equal(compareRelease(state,normalize({...row,released:{cockpit:c,telemetry:b}},1000)),true);
assert.equal(compareRelease(state,state),false);
const peers=machines({configured:true,machines:[{name:'Mac',isLocal:true},
  {name:'Lab',peer_id:'lab',connection:{state:'offline'}},
  {name:'Legacy',peer_id:'legacy'},{name:'Invalid',peer_id:'../invalid'}]});
assert.equal(peers.length,4);
assert.equal(peers[0].url,'/api/machine-resources');
assert.equal(peers[1].offline,true);
assert.equal(peers[2].url,'/telemetry/peer-relay/legacy/api/machine-resources');
assert.equal(peers[3].url,null);
assert.equal(machines({synthetic:true,machines:[{name:'fake'}]}).length,1);
""", str(js)], check=True)
