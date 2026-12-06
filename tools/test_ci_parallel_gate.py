"""The parallel workflow keeps the original tests gate fail-closed."""
from pathlib import Path
import subprocess

import pytest
import yaml

from scripts.ci_test_plan import FULL, expected_outcomes


@pytest.fixture
def jobs():
    path = Path(__file__).resolve().parents[1] / ".github/workflows/tests.yml"
    return yaml.safe_load(path.read_text())["jobs"]


def test_supplemental_and_shards_run_independently_but_gate_waits_for_both(jobs):
    assert jobs["supplemental"]["needs"] == "plan"
    assert jobs["bridge-shards"]["needs"] == "plan"
    assert set(jobs["tests"]["needs"]) == {"plan", "bridge-shards", "supplemental"}
    assert jobs["tests"].get("name", "tests") == "tests"


def test_final_gate_reads_every_required_outcome(jobs):
    supplemental = jobs["supplemental"]
    gate = jobs["tests"]
    step = next(s for s in gate["steps"] if s.get("name") == "Verify test coverage and results")
    assert step["shell"] == "bash"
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


@pytest.mark.parametrize(("mode", "scope", "shards", "supplemental", "plan_result", "ok"), [
    ("full", "all", "success", "success", "success", True),
    ("selected", "docs", "skipped", "success", "success", True),
    ("shadow", "docs", "success", "success", "success", True),
    ("full", "all", "skipped", "success", "success", False),
    ("full", "all", "failure", "success", "success", False),
    ("full", "all", "cancelled", "success", "success", False),
    ("selected", "docs", "success", "success", "success", False),
    ("full", "all", "success", "failure", "success", False),
    ("full", "all", "success", "skipped", "success", False),
    ("full", "all", "success", "cancelled", "success", False),
    ("full", "all", "success", "success", "failure", False),
])
def test_gate_rejects_incomplete_dependencies(jobs, tmp_path, mode, scope, shards,
                                              supplemental, plan_result, ok):
    # Isolate the shell gate: the independent planner is covered by the plan tests.
    command = next(s["run"] for s in jobs["tests"]["steps"] if s.get("id") == "scope")
    fake = tmp_path / "python3"
    fake.write_text("#!/bin/bash\nprintf 'mode=%s\\nscope=%s\\n' \"$PREPLAN_MODE\" \"$PREPLAN_SCOPE\"\n")
    fake.chmod(0o700)
    env = {
        "PATH": f"{tmp_path}:/usr/bin:/bin",
        "PREPLAN_MODE": mode,
        "PREPLAN_SCOPE": scope,
        "PREPLAN_RESULT": plan_result,
        "SHARDS_RESULT": shards,
        "SUPPLEMENTAL_RESULT": supplemental,
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
    }
    result = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", command], env=env,
                            capture_output=True, text=True)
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


def test_gate_does_not_swallow_verifier_failure(jobs, tmp_path):
    step = next(s for s in jobs["tests"]["steps"] if s.get("name") == "Verify test coverage and results")
    fake = tmp_path / "python3"
    fake.write_text("#!/bin/bash\nexit 7\n")
    fake.chmod(0o700)
    result = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", step["run"]],
                            env={"PATH": f"{tmp_path}:/usr/bin:/bin",
                                 "GITHUB_STEP_SUMMARY": str(tmp_path / "summary")},
                            capture_output=True, text=True)
    assert result.returncode != 0


def test_gate_installs_pytest_for_full_bridge_report_verification(jobs):
    steps = jobs["tests"]["steps"]
    dependency = next(s for s in steps if s.get("name") == "Install bridge report verifier dependency")
    assert dependency["run"] == "python -m pip install pytest"
    assert dependency["if"] == "steps.scope.outputs.mode != 'selected'"
    assert steps.index(dependency) < next(i for i, s in enumerate(steps) if s.get("id") == "bridge")
