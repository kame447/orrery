"""Run every bridge test file with a browser and count the results.

This is a survey, not a gate: failing tests do not fail the run. Each file gets
its own pytest process and browser, so one hang or crash loses only that file.
"""

import os
from pathlib import Path
import subprocess
import sys
import time
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]
FILE_TIMEOUT = 900
# These files need the screen-test Telemetry as their Telemetry checkout; every
# other file keeps ORRERY_TEST_TELEMETRY_ROOT at the contract pin.
SCREEN_ROOT_FILES = (
    "tests/test_mobile_keys.py",
    "tests/test_peer_cockpit_parity.py",
    "tests/test_protected_folders.py",
    "tests/test_remote_terminal_browser.py",
)


def file_env(name, base):
    env = dict(base)
    root = env.get("ORRERY_SCREEN_TELEMETRY")
    contract = env.get("ORRERY_TEST_TELEMETRY_ROOT")
    if name == "tests/test_runtime_target.py":
        # Its global Mail server refuses a root under the account's home,
        # which is where a runner keeps RUNNER_TEMP.
        env["TMPDIR"] = "/tmp"
    if contract and name == "tests/test_mobile_input.py":
        # It imports the contract checkout's dashboard package, which the
        # shards of tests.yml get from a test file run earlier in the process.
        paths = [contract, f"{contract}/packages/agentstack_mail/src", env.get("PYTHONPATH")]
        env["PYTHONPATH"] = os.pathsep.join(filter(None, paths))
    if root and name in SCREEN_ROOT_FILES:
        env["ORRERY_TELEMETRY_ROOT"] = env["ORRERY_TEST_TELEMETRY_ROOT"] = root
        paths = [f"{root}/tests", f"{root}/packages/agentstack_mail/src", env.get("PYTHONPATH")]
        env["PYTHONPATH"] = os.pathsep.join(filter(None, paths))
    return env


def shard_files(files, shard, count):
    return sorted(files)[shard::count]


def run_file(name, out):
    browser_script = str(ROOT / "scripts/test-browser.sh")
    report = out / f"{Path(name).stem}.xml"
    started = time.monotonic()
    try:
        browser = subprocess.check_output([browser_script, "start"], text=True).strip()
    except subprocess.CalledProcessError:
        # Leave this file without a report and keep the rest of the shard.
        print(f"{name}: the browser did not start", flush=True)
        return
    url = browser.partition("=")[2]
    try:
        subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-rfs", "--tb=short", f"--junitxml={report}", name],
            cwd=ROOT / "bridge", timeout=FILE_TIMEOUT, check=False,
            env={**file_env(name, os.environ), "ORRERY_TEST_CDP_URL": url, "ORRERY_CDP_URL": url},
        )
    except subprocess.TimeoutExpired:
        print(f"{name}: stopped after {FILE_TIMEOUT}s", flush=True)
    finally:
        subprocess.run([browser_script, "stop"], check=False)
    print(f"{name}: {time.monotonic() - started:.0f}s", flush=True)


def summarize(out, files):
    counts = dict(passed=0, failed=0, skipped=0)
    failed, missing, empty, seconds = [], [], [], 0.0
    for name in sorted(files):
        report = out / f"{Path(name).stem}.xml"
        try:
            cases = list(ElementTree.parse(report).iter("testcase"))
        except (OSError, ElementTree.ParseError):
            missing.append(name)
            continue
        if not cases:
            empty.append(name)
            continue
        for case in cases:
            seconds += float(case.get("time") or 0)
            if case.find("failure") is not None or case.find("error") is not None:
                counts["failed"] += 1
                failed.append(f"{case.get('classname')}::{case.get('name')}")
            elif case.find("skipped") is not None:
                counts["skipped"] += 1
            else:
                counts["passed"] += 1
    lines = [
        f"files {len(files) - len(missing) - len(empty)}/{len(files)}, passed {counts['passed']}, "
        f"failed {counts['failed']}, skipped {counts['skipped']}, test time {seconds / 60:.1f} min",
        *(f"- no report: {name}" for name in missing),
        *(f"- empty report (no test cases): {name}" for name in empty),
        *(f"- failed: {case}" for case in failed),
    ]
    return "\n".join(lines) + "\n"


def all_files(bridge=ROOT / "bridge"):
    return [f"tests/{path.name}" for path in (bridge / "tests").glob("test_*.py")]


if __name__ == "__main__":
    command, out = sys.argv[1], Path(sys.argv[-1]).resolve()
    if command == "run":
        out.mkdir(parents=True, exist_ok=True)
        for name in shard_files(all_files(), int(sys.argv[2]), int(sys.argv[3])):
            run_file(name, out)
    elif command == "summary":
        print(summarize(out, all_files()), end="")
    else:
        raise SystemExit("usage: ci_full_browser.py run SHARD COUNT OUT | summary OUT")
