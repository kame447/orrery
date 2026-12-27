import os
import subprocess

import pytest


@pytest.fixture
def isolated_git_repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    git_home = tmp_path / "home"
    config_home = tmp_path / "config"
    for directory in (root, git_home, config_home):
        directory.mkdir()

    # A hook or an enclosing Git process can point Git at a different worktree
    # or index even after chdir. The planner's own Git commands inherit this
    # environment too, so isolate it for the entire test.
    for name in tuple(os.environ):
        if name.startswith("GIT_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(git_home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config_home))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")

    for args in (
        ("init", "--template=", "-b", "base"),
        ("config", "--local", "user.name", "CI Test"),
        ("config", "--local", "user.email", "ci-test@example.com"),
    ):
        subprocess.run(["git", *args], cwd=root, check=True)
    monkeypatch.chdir(root)
    return root
