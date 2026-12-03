import subprocess
import pytest

from scripts.ci_test_plan import choose_mode, verify_gate, verify_other


@pytest.fixture
def index_pr(isolated_git_repo):
    root = isolated_git_repo
    def git(*args):
        return subprocess.check_output(["git", *args], text=True).strip()
    def commit(path, text):
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
        git("add", "-A")
        git("commit", "-m", "fixture")
        return git("rev-parse", "HEAD")
    base = commit("docs/README.md", "# Index\n")
    head = commit("docs/README.md", "# New index\n")
    def checkout(base, head, tree=None):
        merge = git("commit-tree", tree or f"{head}^{{tree}}", "-p", base, "-p", head, "-m", "PR merge")
        git("checkout", "--detach", merge)
        return {"GITHUB_EVENT_NAME":"pull_request","PR_BASE_REF":"master",
                "GITHUB_REPOSITORY":"kame447/orrery","PR_HEAD_REPOSITORY":"kame447/orrery",
                "REQUESTED_TEST_MODE":"selected","GITHUB_SHA":merge,"PR_BASE":base,"PR_HEAD":head}
    env = checkout(base, head)
    return root, git, commit, checkout, base, head, env


def test_exact_index_pr(index_pr):
    assert choose_mode(index_pr[-1]) == "selected"


@pytest.mark.parametrize(("key","value"), [
    ("GITHUB_EVENT_NAME","push"), ("GITHUB_EVENT_NAME","schedule"),
    ("GITHUB_EVENT_NAME","workflow_dispatch"), ("GITHUB_EVENT_NAME","pull_request_target"),
    ("PR_BASE_REF","other"), ("GITHUB_REPOSITORY","other/repo"),
    ("PR_HEAD_REPOSITORY","other/repo"), ("REQUESTED_TEST_MODE","shadow"),
    ("PR_BASE","--help"), ("PR_HEAD",""), ("GITHUB_SHA","0"*40),
])
def test_untrusted_or_unknown_events_stay_full(index_pr,key,value):
    assert choose_mode({**index_pr[-1],key:value}) == "full"


@pytest.mark.parametrize("change",["mixed","rename","mode","delete","symlink","stale","different-tree","not-merge"])
def test_unsafe_git_diffs_stay_full(index_pr,change):
    root,git,commit,checkout,base,head,env=index_pr
    git("checkout","--detach",head)
    path=root/"docs/README.md"
    if change=="mixed":
        head=commit("bridge/backend.py","changed")
    elif change=="stale":
        git("checkout","--detach",base)
        base=commit("bridge/backend.py","advanced")
    elif change=="different-tree":
        other=commit("bridge/backend.py","unexpected")
        assert choose_mode(checkout(base,head,tree=f"{other}^{{tree}}"))=="full"
        return
    elif change=="not-merge":
        assert choose_mode({**env,"GITHUB_SHA":head})=="full"
        return
    else:
        if change=="rename": path.rename(path.with_name("renamed.md"))
        elif change=="mode": path.chmod(0o755)
        elif change=="delete": path.unlink()
        elif change=="symlink":
            path.unlink()
            path.symlink_to("en/README.md")
        git("add","-A")
        git("commit","-m","change")
        head=git("rev-parse","HEAD")
    assert choose_mode(checkout(base,head))=="full"


def test_gate_rejects_missing_or_unexpected_jobs(index_pr):
    env=index_pr[-1]
    good={**env,"MODE":"selected","PLAN_RESULT":"success","OTHER_RESULT":"success","SHARDS_RESULT":"skipped"}
    verify_gate(good)
    for key in ("PLAN_RESULT","OTHER_RESULT"):
        for result in ("failure","cancelled","skipped",""):
            with pytest.raises(ValueError):verify_gate({**good,key:result})
    with pytest.raises(ValueError):verify_gate({**good,"SHARDS_RESULT":"success"})
    full={**good,"GITHUB_EVENT_NAME":"push","MODE":"full","SHARDS_RESULT":"success"}
    verify_gate(full)
    for result in ("failure","cancelled","skipped",""):
        with pytest.raises(ValueError):verify_gate({**full,"SHARDS_RESULT":result})


@pytest.mark.parametrize("mode",["full","selected"])
def test_other_gate_requires_all_planned_steps(index_pr,mode):
    env={**index_pr[-1],"MODE":mode}
    if mode=="full":env["GITHUB_EVENT_NAME"]="push"
    env.update({"STEP_"+k:"success" for k in ("CHECKOUT","PYTHON","NODE","DEPS","TOOLS","DESCRIPTOR")})
    env.update({"STEP_"+k:"success" if mode=="full" else "skipped" for k in ("TELEMETRY","CONTRACT","TMUX","E2E")})
    verify_other(env)
    for key in list(env):
        if key.startswith("STEP_"):
            with pytest.raises(ValueError):verify_other({**env,key:"failure"})
