"""Which runs a new event cancels, evaluated from the workflow's own expressions."""

import re
from pathlib import Path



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
