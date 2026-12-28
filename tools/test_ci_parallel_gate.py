"""The parallel workflow keeps the original tests gate fail-closed."""
from pathlib import Path
import subprocess
import os
import sys

import pytest
import yaml

from scripts.ci_reader_browser import SHARD_COUNT
from scripts.ci_test_plan import FULL, expected_outcomes


@pytest.fixture
def jobs():
    path = Path(__file__).resolve().parents[1] / ".github/workflows/tests.yml"
    return yaml.safe_load(path.read_text())["jobs"]


def test_parallel_jobs_depend_on_plan_and_are_required_by_the_gate(jobs):
    assert jobs["supplemental"]["needs"] == "plan"
    assert jobs["bridge-shards"]["needs"] == "plan"
    assert jobs["reader-browser"]["needs"] == "plan"
    assert jobs["reader-browser"]["if"] == jobs["bridge-shards"]["if"]
    assert set(jobs["tests"]["needs"]) == {"plan", "bridge-shards", "reader-browser", "submission-guards", "telemetry-screens", "supplemental"}
    assert jobs["tests"].get("name", "tests") == "tests"


def test_every_plan_supplies_the_pinned_core_before_running_tools(jobs):
    steps = jobs["supplemental"]["steps"]
    checkout, = [step for step in steps
                 if step.get("with", {}).get("sparse-checkout") == "bin/lib/pane_submission_core.py"]
    provide, = [step for step in steps if "ORRERY_PANE_SUBMISSION_CORE_ROOT=" in step.get("run", "")]
    tools = next(step for step in steps if step.get("id") == "tools")
    assert "if" not in checkout and "if" not in provide
    assert steps.index(checkout) < steps.index(provide) < steps.index(tools)


def test_final_gate_reads_every_required_outcome(jobs):
    supplemental = jobs["supplemental"]
    gate = jobs["tests"]
    step = next(s for s in gate["steps"] if s.get("name") == "Verify test coverage and results")
    assert step["shell"] == "bash"
    assert step["env"]["READER_RESULT"] == "${{ needs.reader-browser.result }}"
    assert set(k for k in step["env"] if k.startswith("STEP_")) == {
        f"STEP_{k}" for k in expected_outcomes(FULL)
    }
    step_ids = {s["id"] for s in supplemental["steps"] if "id" in s}
    for name in expected_outcomes(FULL):
        source = {"CLASSIFY": "scope"}.get(name, name.lower())
        if name in {"BRIDGE", "COMPARISON"}:
            assert step["env"][f"STEP_{name}"] == "${{ steps." + source + ".outcome }}"
        else:
            assert source in step_ids
            assert supplemental["outputs"][source] == "${{ steps." + source + ".outcome }}"
            assert step["env"][f"STEP_{name}"] == "${{ needs.supplemental.outputs." + source + " }}"


@pytest.mark.parametrize(("mode", "scope", "shards", "reader", "supplemental", "plan_result", "ok"), [
    ("full", "all", "success", "success", "success", "success", True),
    ("selected", "docs", "skipped", "skipped", "success", "success", True),
    ("shadow", "docs", "success", "success", "success", "success", True),
    ("shadow", "backend", "success", "skipped", "success", "success", False),
    ("full", "all", "skipped", "success", "success", "success", False),
    ("full", "all", "failure", "success", "success", "success", False),
    ("full", "all", "cancelled", "success", "success", "success", False),
    ("selected", "docs", "success", "skipped", "success", "success", False),
    ("full", "all", "success", "success", "failure", "success", False),
    ("full", "all", "success", "success", "skipped", "success", False),
    ("full", "all", "success", "success", "cancelled", "success", False),
    ("full", "all", "success", "success", "success", "failure", False),
    *((mode, scope, "success", reader, "success", "success", False)
      for mode, scope in (("full", "all"), ("shadow", "docs"))
      for reader in ("skipped", "failure", "cancelled", "")),
    *(("selected", "docs", "skipped", reader, "success", "success", False)
      for reader in ("success", "failure", "cancelled", "")),
])
def test_gate_rejects_incomplete_dependencies(jobs, tmp_path, mode, scope, shards, reader,
                                              supplemental, plan_result, ok):
    # Isolate the shell gate: the independent planner is covered by the plan tests.
    command = next(s["run"] for s in jobs["tests"]["steps"] if s.get("id") == "scope")
    fake = tmp_path / "python3"
    fake.write_text("#!/bin/bash\nif [[ \"$*\" == *--verify ]]; then exit 0; fi\nprintf 'mode=%s\\nscope=%s\\n' \"$PREPLAN_MODE\" \"$PREPLAN_SCOPE\"\n")
    fake.chmod(0o700)
    env = {
        "PATH": f"{tmp_path}:/usr/bin:/bin",
        "PREPLAN_MODE": mode,
        "PREPLAN_SCOPE": scope,
        "PREPLAN_RESULT": plan_result,
        "SHARDS_RESULT": shards,
        "READER_RESULT": reader,
        "SUBMISSION_RESULT": "skipped" if mode == "selected" else "success",
        "SCREENS_RESULT": "skipped" if mode == "selected" else "success",
        "SUPPLEMENTAL_RESULT": supplemental,
        "MODE": mode,
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
    }
    result = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", command], env=env,
                            capture_output=True, text=True)
    if plan_result != "success":
        assert result.returncode != 0
        assert not (tmp_path / "output").exists()
        return
    # Failed independent jobs must not erase the plan needed by shadow diagnostics.
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "output").read_text() == f"mode={mode}\nscope={scope}\n"
    verify = next(s["run"] for s in jobs["tests"]["steps"]
                  if s.get("name") == "Verify test coverage and results")
    result = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", verify],
                            env=env, capture_output=True, text=True)
    assert (result.returncode == 0) is ok, result.stderr


def test_shadow_reports_are_transferred_before_comparison(jobs):
    upload = next(s for s in jobs["supplemental"]["steps"]
                  if s.get("name") == "Upload supplemental reports for shadow comparison")
    gate = jobs["tests"]["steps"]
    download = next(s for s in gate
                    if s.get("name") == "Download supplemental reports for shadow comparison")
    assert upload["with"]["name"] == download["with"]["name"]
    assert upload["with"]["if-no-files-found"] == "error"
    assert upload["if"] == download["if"]
    assert gate.index(download) < next(i for i, s in enumerate(gate) if s.get("id") == "comparison")


def test_every_browser_shard_runs_and_reports(jobs):
    job = jobs["reader-browser"]
    assert job["strategy"]["matrix"] == {"shard": list(range(SHARD_COUNT))}
    assert job["timeout-minutes"] == 8
    run = next(s for s in job["steps"] if s.get("name") == "Run the required browser tests")
    assert '--shard "${{ matrix.shard }}" "$RUNNER_TEMP/reader-browser-${{ matrix.shard }}.xml"' in run["run"]
    upload = next(s for s in job["steps"] if s.get("name") == "Upload required browser report")
    assert upload["with"]["name"] == "reader-browser-report-${{ matrix.shard }}"
    assert upload["with"]["path"].endswith("/reader-browser-${{ matrix.shard }}.xml")
    assert upload["with"]["if-no-files-found"] == "error"
    assert upload["if"] == "${{ !cancelled() }}"


def test_browser_reports_are_verified_as_one_set_before_shadow_comparison(jobs):
    gate = jobs["tests"]["steps"]
    download = next(s for s in gate if s.get("name") == "Download required browser reports")
    merge = next(s for s in gate if s.get("name") == "Verify required browser coverage and merge reports")
    assert download["with"]["pattern"] == "reader-browser-report-*"
    assert download["if"] == merge["if"] == "${{ !cancelled() && steps.scope.outputs.mode != 'selected' }}"
    assert '--merge "$RUNNER_TEMP/reader-browser" "$RUNNER_TEMP/ci-test-reports/reader-browser.xml"' in merge["run"]
    assert "continue-on-error" not in merge
    comparison = next(i for i, s in enumerate(gate) if s.get("id") == "comparison")
    assert gate.index(download) < gate.index(merge) < comparison


def test_gate_does_not_swallow_verifier_failure(jobs, tmp_path):
    step = next(s for s in jobs["tests"]["steps"] if s.get("name") == "Verify test coverage and results")
    fake = tmp_path / "python3"
    fake.write_text("#!/bin/bash\nexit 7\n")
    fake.chmod(0o700)
    result = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", step["run"]],
                            env={"PATH": f"{tmp_path}:/usr/bin:/bin",
                                 "GITHUB_STEP_SUMMARY": str(tmp_path / "summary")},
                            capture_output=True, text=True)
    assert result.returncode == 7


def test_gate_installs_pytest_for_full_bridge_report_verification(jobs):
    steps = jobs["tests"]["steps"]
    dependency = next(s for s in steps if s.get("name") == "Install bridge report verifier dependency")
    assert dependency["run"] == "python -m pip install pytest"
    assert dependency["if"] == "steps.scope.outputs.mode != 'selected'"
    assert steps.index(dependency) < next(i for i, s in enumerate(steps) if s.get("id") == "bridge")


@pytest.mark.parametrize("failed_step", ["tools", "bridge", "reader-browser"])
def test_shadow_failure_is_diagnosed_and_still_rejected(jobs, tmp_path, failed_step):
    reports = tmp_path / "ci-test-reports"
    reports.mkdir()
    for name in ("mini-graph", "reader-browser", "bridge", "bridge-e2e", "tools", "hygiene"):
        failure = "<failure/>" if name == failed_step else ""
        (reports / f"{name}.xml").write_text(
            f'<testsuite time="1"><testcase classname="{name}" name="case">{failure}</testcase></testsuite>'
        )
    gate = jobs["tests"]["steps"]
    compare = next(s["run"] for s in gate if s.get("id") == "comparison")
    final = next(s["run"] for s in gate if s.get("name") == "Verify test coverage and results")
    env = dict(os.environ, PATH=f"{Path(sys.executable).parent}:/usr/bin:/bin",
               RUNNER_TEMP=str(tmp_path), SCOPE="docs", DESCRIPTOR="success",
               GITHUB_SHA="synthetic", GITHUB_STEP_SUMMARY=str(tmp_path / "summary"),
               MODE="shadow", SHARDS_RESULT="failure" if failed_step == "bridge" else "success",
               READER_RESULT="failure" if failed_step == "reader-browser" else "success",
               SUPPLEMENTAL_RESULT="failure" if failed_step == "tools" else "success")
    # Actual comparison command with synthetic transferred reports.
    result = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", compare],
                            env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "Full-suite pytest failures outside the candidate: **1**" in result.stdout
    # Final aggregate rejects failed jobs even if the verifier command returns zero.
    fake = tmp_path / "python3"
    fake.write_text("#!/bin/bash\nexit 0\n")
    fake.chmod(0o700)
    env["PATH"] = f"{tmp_path}:/usr/bin:/bin"
    result = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", final],
                            env=env, capture_output=True, text=True)
    assert result.returncode != 0


@pytest.mark.parametrize(("installed", "update_status", "version_status"), [
    (True, 0, 0), (True, 100, 0), (True, 0, 9), (False, 0, 0), (False, 100, 0),
])
def test_tmux_prerequisite_reuses_installed_binary_and_keeps_failures(jobs, tmp_path,
                                                                   installed, update_status, version_status):
    commands = [step["run"] for job in jobs.values() for step in job.get("steps", [])
                if step.get("name") == "Install tmux"]
    assert len(commands) == 4 and len(set(commands)) == 1
    binary = tmp_path / "bin"
    binary.mkdir()
    calls = tmp_path / "calls"
    tmux = binary / "tmux"
    payload = '#!/bin/sh\nprintf "tmux fixture\\n"\nexit "$TMUX_VERSION_STATUS"\n'
    if installed:
        tmux.write_text(payload)
        tmux.chmod(0o700)
    sudo = binary / "sudo"
    sudo.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$*" >> "$TMUX_SETUP_CALLS"\n'
        'if [ "$*" = "apt-get update" ]; then exit "$TMUX_UPDATE_STATUS"; fi\n'
        'if [ "$*" = "apt-get install -y tmux" ]; then\n'
        '  printf "%s" "$TMUX_SETUP_PAYLOAD" > "$TMUX_SETUP_BIN/tmux"\n'
        '  /bin/chmod 700 "$TMUX_SETUP_BIN/tmux"\n'
        '  exit 0\nfi\nexit 64\n'
    )
    sudo.chmod(0o700)
    result = subprocess.run(
        ["/bin/bash", "-ec", commands[0]], capture_output=True, text=True,
        env={"PATH": str(binary), "TMUX_SETUP_BIN": str(binary), "TMUX_SETUP_CALLS": str(calls),
             "TMUX_SETUP_PAYLOAD": payload, "TMUX_UPDATE_STATUS": str(update_status),
             "TMUX_VERSION_STATUS": str(version_status)},
    )
    expected = version_status if installed or update_status == 0 else update_status
    assert result.returncode == expected, result.stdout + result.stderr
    assert (calls.read_text().splitlines() if calls.exists() else []) == (
        [] if installed else ["apt-get update"] if update_status else
        ["apt-get update", "apt-get install -y tmux"]
    )
    if expected == 0:
        assert result.stdout.strip() == "tmux fixture"


GATED = (("submission-guards", "SUBMISSION_RESULT"), ("telemetry-screens", "SCREENS_RESULT"))


@pytest.mark.parametrize(("mode", "result", "ok"), [
    ("full", "success", True),
    ("selected", "skipped", True),
    *(("full", result, False) for result in ("skipped", "failure", "cancelled", "")),
    *(("selected", result, False) for result in ("success", "failure", "cancelled", "")),
])
@pytest.mark.parametrize(("name", "variable"), GATED)
def test_gate_requires_the_extra_jobs(jobs, tmp_path, name, variable, mode, result, ok):
    job = jobs[name]
    assert job["needs"] == "plan" and job["if"] == jobs["bridge-shards"]["if"]
    step = next(s for s in jobs["tests"]["steps"] if s.get("name") == "Verify test coverage and results")
    assert step["env"][variable] == "${{ needs.%s.result }}" % name
    fake = tmp_path / "python3"
    fake.write_text("#!/bin/bash\nexit 0\n")
    fake.chmod(0o700)
    other = "skipped" if mode == "selected" else "success"
    completed = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", step["run"]], env={
        "PATH": f"{tmp_path}:/usr/bin:/bin", "MODE": mode, "SHARDS_RESULT": other,
        "READER_RESULT": other, **{key: other for _, key in GATED}, variable: result,
        "SUPPLEMENTAL_RESULT": "success", "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
    }, capture_output=True, text=True)
    assert (completed.returncode == 0) is ok, completed.stderr
