"""Plan and verify the core tests job from its event and step outcomes."""

import os
import subprocess
import sys
from collections.abc import Mapping
from typing import NamedTuple

from scripts.ci_test_scope import FOCUSED, MODIFIED, pull_request_scope, raw_diff


FORK = "kame447/orrery"
SYNC = "sync/full-upstream-align-20261129"
SELECTED_BASES = {SYNC, "master"}
DOCUMENT_INDEXES = {b"docs/README.md", b"docs/en/README.md"}
SCOPES = {"all", "docs", "mini-graph", *FOCUSED}


class Plan(NamedTuple):
    mode: str
    scope: str


FULL = Plan("full", "all")
SELECTED = Plan("selected", "docs")


def is_index_only_merge(base: str, head: str, checkout: str) -> bool:
    """Require the event base and a fast-forwardable head in the CI merge checkout."""
    try:
        parents = subprocess.check_output(
            ["git", "rev-list", "--parents", "-1", "HEAD"], text=True,
        ).split()
        if parents != [checkout, base, head]:
            return False
        if subprocess.run(["git", "merge-base", "--is-ancestor", base, head]).returncode:
            return False
        if subprocess.run(
            ["git", "diff", "--quiet", "--no-ext-diff", head, checkout, "--"],
        ).returncode:
            return False
        # The checked tree must also already have the rollout code on its
        # base: introducing or changing it would be a non-index diff.
        diff = raw_diff(f"{base}..{checkout}")
    except (OSError, subprocess.CalledProcessError):
        return False

    records = diff.split(b"\0")
    if records.pop() != b"" or not records or len(records) % 2:
        return False
    return all(
        path in DOCUMENT_INDEXES and MODIFIED.fullmatch(change)
        for change, path in zip(records[::2], records[1::2])
    )


def choose_plan(env: Mapping[str, str]) -> Plan:
    if env.get("GITHUB_EVENT_NAME") != "pull_request":
        return FULL

    base_ref = env.get("PR_BASE_REF")
    requested = env.get("REQUESTED_TEST_MODE")
    # Master PRs stay full by default. Only the explicitly enabled, verified
    # index-only plan may select tests after the rollout is present on master.
    if base_ref == "master" and requested != "selected":
        return FULL

    base, head = env.get("PR_BASE", ""), env.get("PR_HEAD", "")
    scope, reason = pull_request_scope(base, head)
    print(f"Test scope {scope}: {reason}", file=sys.stderr)
    if scope not in SCOPES:
        return FULL
    if requested != "selected":
        return Plan("shadow", scope)
    if (
        scope == "docs"
        and env.get("GITHUB_REPOSITORY") == env.get("PR_HEAD_REPOSITORY") == FORK
        and base_ref in SELECTED_BASES
        and is_index_only_merge(base, head, env.get("GITHUB_SHA", ""))
    ):
        return SELECTED
    return FULL


def expected_outcomes(plan: Plan) -> dict[str, str]:
    if not (
        plan in (FULL, SELECTED)
        or (plan.mode == "shadow" and plan.scope in SCOPES)
    ):
        raise ValueError(f"Invalid tests plan: {plan.mode}/{plan.scope}")

    full = plan.mode != "selected"
    shadow = plan.mode == "shadow"
    requirements = {
        "CHECKOUT": True,
        "CLASSIFY": True,
        "PYTHON": True,
        "NODE": True,
        "TELEMETRY": full,
        "CONTRACT": full,
        "TMUX": full,
        "DEPS": True,
        "REPORTS": True,
        "HYGIENE": shadow and plan.scope != "all",
        "MINI_GRAPH": full,
        "FOCUSED": shadow and plan.scope in FOCUSED,
        "BRIDGE": full,
        "BRIDGE_E2E": full,
        "TOOLS": True,
        "DESCRIPTOR": True,
        "COMPARISON": shadow,
    }
    return {name: "success" if run else "skipped" for name, run in requirements.items()}


def verify(env: Mapping[str, str]) -> Plan:
    plan = Plan(env.get("MODE", ""), env.get("SCOPE", ""))
    outcomes = expected_outcomes(plan)
    if plan.mode != "full" and choose_plan(env) != plan:
        raise ValueError(f"Tests plan does not match this run: {plan.mode}/{plan.scope}")
    errors = []
    for name, expected in outcomes.items():
        actual = env.get(f"STEP_{name}")
        if actual != expected:
            errors.append(f"{name}: expected {expected}, got {actual or 'missing'}")
    if errors:
        raise ValueError("\n".join(errors))
    return plan


if __name__ == "__main__":
    if sys.argv[1:] == ["--verify"]:
        try:
            plan = verify(os.environ)
        except ValueError as error:
            raise SystemExit(str(error))
        print(f"Verified {plan.mode} test plan (scope: {plan.scope}).")
    elif not sys.argv[1:]:
        plan = choose_plan(os.environ)
        print(f"mode={plan.mode}\nscope={plan.scope}")
    else:
        raise SystemExit("usage: python -m scripts.ci_test_plan [--verify]")
