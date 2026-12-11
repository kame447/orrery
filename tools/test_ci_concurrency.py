"""Which runs a new event cancels, evaluated from the workflow's own expressions."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest



def _concurrency():
    workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/tests.yml").read_text()
    block = workflow.split("\nconcurrency:\n", 1)[1].split("\njobs:\n", 1)[0]
    group = block.split("group: >-\n", 1)[1].split("\n  cancel-in-progress:", 1)[0]
    cancel = block.split("cancel-in-progress:", 1)[1]
    return group, cancel


def _evaluate(expression, context):
    """Run a `${{ }}` expression that uses only ||, &&, ==, format() and startsWith()."""
    body = re.search(r"\$\{\{(.*)\}\}", expression, re.S).group(1)
    body = re.sub(r"\bgithub\.([A-Za-z_.]+)", lambda m: f"G({m.group(1)!r})", body)
    body = re.sub(r"\bvars\.([A-Za-z_]+)", lambda m: f"G({'vars.' + m.group(1)!r})", body)  # unset repository variables
    body = body.replace("&&", " and ").replace("||", " or ")
    return eval("(" + body + ")", {"__builtins__": {}}, {  # noqa: S307 - the expression is this repository's own workflow text
        "G": lambda path: context.get(path, ""),
        "format": lambda template, *args: template.format(*args),
        "startsWith": lambda text, prefix: str(text).startswith(prefix),
    })


def _outcome(**event):
    context = {"workflow": "tests", "sha": "sha-new", "run_id": "7", "event.before": "old", **event}
    group, cancel = _concurrency()
    return _evaluate(group, context), _evaluate(cancel, context) is True


def test_a_pull_request_replaces_only_its_own_older_run():
    a = _outcome(event_name="pull_request", ref="refs/pull/5/merge", **{"event.pull_request.number": 5})
    b = _outcome(event_name="pull_request", ref="refs/pull/5/merge", sha="other", **{"event.pull_request.number": 5})
    c = _outcome(event_name="pull_request", ref="refs/pull/6/merge", **{"event.pull_request.number": 6})
    assert a == b and a[1] is True
    assert a[0] != c[0]


def test_a_push_replaces_only_the_older_push_to_the_same_branch():
    one = _outcome(event_name="push", ref="refs/heads/master", sha="sha-1")
    two = _outcome(event_name="push", ref="refs/heads/master", sha="sha-2")
    other = _outcome(event_name="push", ref="refs/heads/release", sha="sha-2")
    assert one == two and one[1] is True
    assert one[0] != other[0]


def test_a_push_never_shares_a_group_with_a_pull_request_or_a_schedule():
    push = _outcome(event_name="push", ref="refs/heads/master")[0]
    pull = _outcome(event_name="pull_request", ref="refs/heads/master", **{"event.pull_request.number": 1})[0]
    nightly = _outcome(event_name="schedule", ref="refs/heads/master")[0]
    assert len({push, pull, nightly}) == 3


def test_schedule_dispatch_and_tag_pushes_are_never_cancelled():
    for event in (
        dict(event_name="schedule", ref="refs/heads/master"),
        dict(event_name="workflow_dispatch", ref="refs/heads/master"),
        dict(event_name="push", ref="refs/tags/v1"),
    ):
        assert _outcome(**event)[1] is False, event
    # A tag push does not share the branch push group either.
    assert _outcome(event_name="push", ref="refs/tags/v1")[0] != _outcome(event_name="push", ref="refs/heads/v1")[0]


def test_closed_pull_requests_have_their_unfinished_runs_cancelled_with_a_narrow_token():
    root = Path(__file__).resolve().parents[1]
    text = (root / ".github/workflows/cancel-closed-pr-runs.yml").read_text()
    header, jobs = text.split("\njobs:\n", 1)
    assert "types: [closed]" in header
    assert "pull_request_target" not in text
    assert "\npermissions: {}\n" in header  # nothing by default
    assert "actions: write" not in header and jobs.count("actions: write") == 1
    assert "actions/checkout" not in text  # no pull-request code is fetched or run
    assert "secrets." not in text
    # Pull-request text reaches the shell only through env, never interpolated into the script.
    script = jobs.split("run: |", 1)[1]
    assert "${{" not in script
    # The tests workflow does not start on `closed` (it would run the full matrix on every close).
    tests = (root / ".github/workflows/tests.yml").read_text()
    assert "closed" not in tests.split("\nconcurrency:", 1)[0]


def _run_close_workflow(tmp_path, *, cancel_error="", run_status=""):
    if shutil.which("jq") is None:
        pytest.skip("jq is required")
    root = Path(__file__).resolve().parents[1]
    text = (root / ".github/workflows/cancel-closed-pr-runs.yml").read_text()
    script = text.split("run: |\n", 1)[1]
    runs = [
        (101, "13:00", 42, "same", "queued"),
        (102, "13:02", 42, "same", "queued"),  # reopened with the same head
        (103, "13:00", 43, "same", "queued"),
        (104, "13:00", 42, "other", "queued"),
        (105, "13:01", 42, "same", "queued"),  # same second as the close
        (106, "13:00", 42, "same", "completed"),
        (107, "13:00", 42, "same", "in_progress"),  # this workflow run
    ]
    payload = tmp_path / "runs.json"
    payload.write_text(json.dumps({"workflow_runs": [
        {"id": run_id, "created_at": f"2026-12-11T{time}:00Z", "head_sha": sha,
         "status": status, "pull_requests": [{"number": pr}]}
        for run_id, time, pr, sha, status in runs
    ]}))
    mock_api = r'''
gh() {
  case "$*" in
    "api --paginate repos/example/fork/actions/runs?event=pull_request&head_sha=same&per_page=100")
      jq --arg sha same '.workflow_runs |= map(select(.head_sha == $sha))' "$RUNS_JSON"
      ;;
    "api --include -X POST "*"/cancel")
      printf 'POST %s\n' "$5" >&2
      if [[ $CANCEL_ERROR == transport ]]; then
        printf 'connection reset\n' >&2
        return 1
      elif [[ -n $CANCEL_ERROR ]]; then
        printf 'HTTP/2.0 %s Error\n' "$CANCEL_ERROR"
        return 1
      fi
      ;;
    "api repos/example/fork/actions/runs/101 --jq .status")
      printf 'GET %s\n' "$2" >&2
      [[ -n $RUN_STATUS ]] && printf '%s\n' "$RUN_STATUS"
      ;;
    *) printf 'Unexpected gh call: %s\n' "$*" >&2; return 99 ;;
  esac
}
'''
    return subprocess.run(
        ["bash", "-c", mock_api + script], capture_output=True, text=True,
        env={"PATH": os.environ["PATH"], "REPO": "example/fork", "PR_NUMBER": "42",
             "HEAD_SHA": "same", "CLOSED_AT": "2026-12-11T13:01:00Z", "THIS_RUN": "107",
             "RUNS_JSON": str(payload), "CANCEL_ERROR": cancel_error, "RUN_STATUS": run_status},
    )


def test_close_cancels_only_unfinished_runs_created_before_the_event(tmp_path):
    result = _run_close_workflow(tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stderr.splitlines() == ["POST repos/example/fork/actions/runs/101/cancel"]


@pytest.mark.parametrize("error,status,expected,queried", [
    ("409", "completed", 0, True),
    ("409", "in_progress", 1, True),
    ("409", "", 1, True),
    ("403", "completed", 1, False),
    ("transport", "", 1, False),
])
def test_cancel_conflict_requires_confirmed_completion(tmp_path, error, status, expected, queried):
    result = _run_close_workflow(tmp_path, cancel_error=error, run_status=status)
    assert result.returncode == expected, result.stderr
    assert ("GET repos/example/fork/actions/runs/101" in result.stderr) is queried
