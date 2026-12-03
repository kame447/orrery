import os
import subprocess

import pytest

from scripts.ci_test_plan import FULL, SELECTED, Plan, choose_plan, verify


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


@pytest.fixture
def repo(isolated_git_repo):
    (isolated_git_repo / "docs" / "en").mkdir(parents=True)
    for index in ("docs/README.md", "docs/en/README.md"):
        (isolated_git_repo / index).write_text("# Index\n")
    git("add", ".")
    git("commit", "-m", "Add indexes")
    return isolated_git_repo, git("rev-parse", "HEAD")


def pr_checkout(base, head, *, tree_from=None):
    tree = f"{tree_from or head}^{{tree}}"
    checkout = git("commit-tree", tree, "-p", base, "-p", head, "-m", "PR merge")
    git("checkout", "--detach", checkout)
    return {
        "GITHUB_EVENT_NAME": "pull_request",
        "GITHUB_REPOSITORY": "kame447/orrery",
        "GITHUB_SHA": checkout,
        "PR_BASE": base,
        "PR_HEAD": head,
        "PR_BASE_REF": "sync/full-upstream-align-20261129",
        "PR_HEAD_REPOSITORY": "kame447/orrery",
        "REQUESTED_TEST_MODE": "selected",
    }


def write(repo, path, content):
    file = repo / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(content)


def commit_changes():
    git("add", "-A")
    git("commit", "-m", "Change PR files")
    return git("rev-parse", "HEAD")


@pytest.fixture
def index_pr(repo):
    root, base = repo
    write(root, "docs/README.md", "# Japanese index update\n")
    write(root, "docs/en/README.md", "# English index update\n")
    return pr_checkout(base, commit_changes())


def test_only_adopted_index_pr_gets_selected(index_pr):
    assert choose_plan(index_pr) == SELECTED
    assert choose_plan({**index_pr, "REQUESTED_TEST_MODE": ""}) == Plan("shadow", "docs")


def test_adopted_master_index_pr_is_selected_only_when_explicitly_enabled(index_pr):
    master_pr = {**index_pr, "PR_BASE_REF": "master"}
    assert choose_plan(master_pr) == SELECTED
    assert choose_plan({**master_pr, "REQUESTED_TEST_MODE": "shadow"}) == FULL
    assert choose_plan({**master_pr, "REQUESTED_TEST_MODE": ""}) == FULL


def test_master_code_change_remains_full_even_when_selected_is_requested(repo):
    root, base = repo
    write(root, "bridge/backend.py", "# Changed implementation\n")
    env = pr_checkout(base, commit_changes())
    assert choose_plan({**env, "PR_BASE_REF": "master"}) == FULL


def test_index_pr_fixture_preserves_callers_git_repository(tmp_path, monkeypatch, request):
    caller = tmp_path / "caller"
    caller_home = tmp_path / "caller-home"
    caller_config = tmp_path / "caller-config"
    for directory in (caller, caller_home, caller_config):
        directory.mkdir()
    caller_env = {
        "PATH": os.environ["PATH"],
        "HOME": str(caller_home),
        "XDG_CONFIG_HOME": str(caller_config),
        "GIT_CONFIG_NOSYSTEM": "1",
    }

    def caller_git(*args):
        return subprocess.check_output(
            ["git", "-C", str(caller), *args], env=caller_env, text=True,
        ).strip()

    caller_git("init", "-b", "sentinel")
    caller_git("config", "--local", "user.name", "Caller")
    caller_git("config", "--local", "user.email", "caller@example.com")
    caller_git("commit", "--allow-empty", "-m", "Parent commit")
    (caller / "untracked.txt").write_text("Leave this file untracked.\n")
    git_dir = caller / ".git"

    def snapshot():
        return {
            "head": caller_git("rev-parse", "HEAD"),
            "refs": caller_git("show-ref"),
            "index": caller_git("ls-files", "--stage"),
            "config": (git_dir / "config").read_text(),
        }

    before = snapshot()
    monkeypatch.setenv("HOME", str(caller_home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(caller_config))
    caller_git_paths = {
        "GIT_DIR": git_dir,
        "GIT_WORK_TREE": caller,
        "GIT_INDEX_FILE": git_dir / "index",
        "GIT_COMMON_DIR": git_dir,
        "GIT_OBJECT_DIRECTORY": git_dir / "objects",
        "GIT_CONFIG_GLOBAL": caller_home / ".gitconfig",
    }
    for name, path in caller_git_paths.items():
        monkeypatch.setenv(name, str(path))

    try:
        assert choose_plan(request.getfixturevalue("index_pr")) == SELECTED
        assert caller_git_paths.keys().isdisjoint(os.environ)
        assert os.environ["HOME"] != str(caller_home)
        assert os.environ["XDG_CONFIG_HOME"] != str(caller_config)
    finally:
        assert snapshot() == before


@pytest.mark.parametrize("path", [
    "docs/new-guide.md", "bridge/new-regression.py", ".github/workflows/tests.yml",
    "scripts/ci_test_plan.py", "bridge/requirements.txt", "bridge/orrery_view.js",
    "bridge/tests/test_mobile_file.py",
])
def test_index_mixed_with_another_path_is_full(repo, path):
    root, base = repo
    write(root, "docs/README.md", "# Changed index\n")
    write(root, path, "new content\n")
    assert choose_plan(pr_checkout(base, commit_changes())) == FULL


@pytest.mark.parametrize(("path", "scope"), [
    ("bridge/tests/test_mini_edge_geometry.py", "mini-graph"),
    ("bridge/tests/test_mobile_file.py", "backend"),
    ("bridge/tests/test_control_client_lifecycle.py", "transport"),
    ("bridge/tests/test_start_cockpit_telemetry.py", "startup"),
])
def test_unverified_areas_stay_full_when_selection_is_requested(repo, path, scope):
    root, base = repo
    write(root, path, "# Change an area regression\n")
    env = pr_checkout(base, commit_changes())
    assert choose_plan(env) == FULL
    assert choose_plan({**env, "REQUESTED_TEST_MODE": "shadow"}) == Plan("shadow", scope)


def test_changes_in_two_areas_stay_full(repo):
    root, base = repo
    write(root, "bridge/tests/test_mini_edge_geometry.py", "# Graph change\n")
    write(root, "bridge/tests/test_mobile_file.py", "# Backend change\n")
    assert choose_plan(pr_checkout(base, commit_changes())) == FULL


@pytest.mark.parametrize("change", ["rename", "delete", "mode", "symlink"])
def test_index_change_type_must_be_regular_modification(repo, change):
    root, base = repo
    index = root / "docs" / "README.md"
    if change == "rename":
        index.rename(index.with_name("renamed.md"))
    elif change == "delete":
        index.unlink()
    elif change == "mode":
        index.chmod(0o755)
    else:
        index.unlink()
        index.symlink_to("en/README.md")
    assert choose_plan(pr_checkout(base, commit_changes())) == FULL


@pytest.mark.parametrize(("key", "value"), [
    ("GITHUB_EVENT_NAME", "push"),
    ("GITHUB_EVENT_NAME", "schedule"),
    ("GITHUB_EVENT_NAME", "workflow_dispatch"),
    ("GITHUB_EVENT_NAME", "pull_request_target"),
    ("PR_BASE_REF", "other"),
    ("PR_HEAD_REPOSITORY", "other/orrery"),
    ("GITHUB_REPOSITORY", "gyroid-eth/orrery"),
    ("PR_BASE", "0" * 40),
    ("PR_HEAD", ""),
    ("GITHUB_SHA", "0" * 40),
])
def test_other_events_repositories_and_invalid_checkouts_run_full(index_pr, key, value):
    assert choose_plan({**index_pr, key: value}) == FULL


def test_old_head_runs_full_even_when_the_only_pr_change_is_an_index(repo):
    root, base = repo
    write(root, "docs/README.md", "# Changed index\n")
    head = commit_changes()
    git("checkout", "--detach", base)
    write(root, "bridge/backend.py", "# Base advanced with a source change\n")
    advanced_base = commit_changes()
    assert choose_plan(pr_checkout(advanced_base, head)) == FULL


def test_merge_with_different_tree_runs_full(repo):
    root, base = repo
    write(root, "docs/README.md", "# Changed index\n")
    head = commit_changes()
    write(root, "bridge/backend.py", "# Unexpected merge content\n")
    assert choose_plan(pr_checkout(base, head, tree_from=commit_changes())) == FULL


COMMON = {"CHECKOUT", "CLASSIFY", "PYTHON", "NODE", "DEPS", "REPORTS", "TOOLS", "DESCRIPTOR"}
FULL_ONLY = {"TELEMETRY", "CONTRACT", "TMUX", "MINI_GRAPH", "BRIDGE", "BRIDGE_E2E"}
SHADOW_ONLY = {"HYGIENE", "FOCUSED", "COMPARISON"}


def step_env(plan, success):
    return {
        "MODE": plan.mode,
        "SCOPE": plan.scope,
        **{
            f"STEP_{step}": "success" if step in success else "skipped"
            for step in COMMON | FULL_ONLY | SHADOW_ONLY
        },
    }


def test_aggregate_accepts_selected_shadow_and_full_when_complete(index_pr):
    assert verify({**index_pr, **step_env(SELECTED, COMMON)}) == SELECTED
    shadow_pr = {**index_pr, "REQUESTED_TEST_MODE": "shadow"}
    shadow = Plan("shadow", "docs")
    assert verify({
        **shadow_pr,
        **step_env(shadow, COMMON | FULL_ONLY | {"HYGIENE", "COMPARISON"}),
    }) == shadow
    assert verify({**index_pr, **step_env(FULL, COMMON | FULL_ONLY)}) == FULL


@pytest.mark.parametrize("outcome", ["failure", "cancelled", "skipped", ""])
@pytest.mark.parametrize("step", ["CLASSIFY", "DEPS", "TOOLS", "DESCRIPTOR"])
def test_selected_aggregate_rejects_non_success_in_required_steps(index_pr, step, outcome):
    env = {**index_pr, **step_env(SELECTED, COMMON), f"STEP_{step}": outcome}
    with pytest.raises(ValueError, match=f"{step}: expected success"):
        verify(env)


@pytest.mark.parametrize("step", sorted(FULL_ONLY))
def test_full_aggregate_rejects_skipped_required_steps(step):
    env = {**step_env(FULL, COMMON | FULL_ONLY), f"STEP_{step}": "skipped"}
    with pytest.raises(ValueError, match=f"{step}: expected success"):
        verify(env)


def test_shadow_aggregate_rejects_missing_comparison(index_pr):
    env = {
        **index_pr,
        "REQUESTED_TEST_MODE": "shadow",
        **step_env(Plan("shadow", "docs"), COMMON | FULL_ONLY | {"HYGIENE"}),
    }
    with pytest.raises(ValueError, match="COMPARISON: expected success"):
        verify(env)


@pytest.mark.parametrize("override", [
    {"GITHUB_EVENT_NAME": "workflow_dispatch"},
    {"PR_BASE_REF": "master", "REQUESTED_TEST_MODE": "shadow"},
    {"REQUESTED_TEST_MODE": "shadow"},
])
def test_aggregate_rejects_selected_outputs_from_an_ineligible_run(index_pr, override):
    with pytest.raises(ValueError, match="Tests plan does not match this run"):
        verify({**index_pr, **step_env(SELECTED, COMMON), **override})


@pytest.mark.parametrize("plan", [Plan("", ""), Plan("full", "docs"), Plan("selected", "all")])
def test_aggregate_rejects_invalid_mode_and_scope(plan):
    with pytest.raises(ValueError, match="Invalid tests plan"):
        verify(step_env(plan, COMMON | FULL_ONLY))
