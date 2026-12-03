"""Fail closed: only exact same-fork index-only PRs may omit bridge execution."""
import os
import re
import subprocess
import sys

FORK = "kame447/orrery"
DOCUMENT_INDEXES = {b"docs/README.md", b"docs/en/README.md"}
MODIFIED = re.compile(rb":100644 100644 [0-9a-f]{40} [0-9a-f]{40} M")


def raw_diff(revisions):
    return subprocess.check_output(
        ["git", "diff", "--raw", "--no-renames", "--no-ext-diff", "--no-relative", "--no-abbrev", "-z", revisions, "--"]
    )


def is_index_only_merge(base: str, head: str, checkout: str) -> bool:
    """Require the event base and a fast-forwardable head in the CI merge checkout."""
    if not all(re.fullmatch(r"[0-9a-f]{40}", value) for value in (base, head, checkout)):
        return False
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


def choose_mode(env):
    if (env.get("GITHUB_EVENT_NAME") == "pull_request"
            and env.get("PR_BASE_REF") == "master"
            and env.get("GITHUB_REPOSITORY") == env.get("PR_HEAD_REPOSITORY") == FORK
            and env.get("REQUESTED_TEST_MODE") == "selected"
            and is_index_only_merge(env.get("PR_BASE", ""), env.get("PR_HEAD", ""),
                                    env.get("GITHUB_SHA", ""))):
        return "selected"
    return "full"


def verify_gate(env):
    mode = env.get("MODE")
    if mode not in {"full", "selected"} or choose_mode(env) != mode:
        raise ValueError("test plan does not match the exact checkout")
    if env.get("PLAN_RESULT") != "success" or env.get("OTHER_RESULT") != "success":
        raise ValueError("planning or other required tests failed")
    expected = "success" if mode == "full" else "skipped"
    if env.get("SHARDS_RESULT") != expected:
        raise ValueError("bridge shard result does not match the plan")


def verify_other(env):
    mode = env.get("MODE")
    if mode not in {"full", "selected"} or choose_mode(env) != mode:
        raise ValueError("test plan does not match the exact checkout")
    expected = dict.fromkeys(("CHECKOUT", "PYTHON", "NODE", "DEPS", "TOOLS", "DESCRIPTOR"), "success")
    expected.update(dict.fromkeys(("TELEMETRY", "CONTRACT", "TMUX", "E2E"),
                                  "success" if mode == "full" else "skipped"))
    for step, result in expected.items():
        if env.get("STEP_" + step) != result:
            raise ValueError(f"{step}: expected {result}, got {env.get('STEP_' + step)}")


if __name__ == "__main__":
    if sys.argv[1:] == ["--verify"]:
        verify_gate(os.environ)
    elif sys.argv[1:] == ["--verify-other"]:
        verify_other(os.environ)
    elif not sys.argv[1:]:
        print("mode=" + choose_mode(os.environ))
    else:
        raise SystemExit("usage: ci_test_plan [--verify|--verify-other]")
