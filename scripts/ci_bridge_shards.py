"""Measure file-isolated CI shards and reject missing or duplicate test execution."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import time
from xml.etree import ElementTree

import pytest


# 2026-12-11: median file seconds from 9 PRs' bridge JUnit reports × 7 cases/second.
FILE_WEIGHTS = {
    "tests/test_prompt_submission_e2e.py": 1160,
    "tests/test_conversation_unchanged.py": 411,
    "tests/test_demo_mode_browser.py": 340,
    "tests/test_fresh_targets.py": 295,
    "tests/test_prompt_input.py": 273,
    "tests/test_update_sh.py": 270,
    "tests/test_start_cockpit_telemetry.py": 251,
    "tests/test_test_browser_script.py": 222,
    "tests/test_question_probe_pane.py": 220,
    "tests/test_start_cockpit_dashboard_probe.py": 186,
}


def digest(value):
    return sha256(value.encode("utf-8")).hexdigest()


def load_profile(path):
    """Read advisory historical durations, never a test-selection allowlist."""
    profile = json.loads(path.read_text(encoding="utf-8"))
    files = profile["files"]
    if not isinstance(files, dict):
        raise ValueError("invalid shard timing profile")
    for filename, values in files.items():
        if (not isinstance(filename, str) or not isinstance(values, list)
                or len(values) != 2 or any(type(value) is not int for value in values)
                or values[0] < 1 or values[1] < 0):
            raise ValueError("invalid shard timing profile entry")
    return files


def partition(nodeids, count, profile=None):
    groups = defaultdict(list)
    if count < 1 or len(set(nodeids)) != len(nodeids):
        raise ValueError("invalid shard count or duplicate collected node IDs")
    for node in nodeids:
        groups[node.split("::", 1)[0]].append(node)
    shards = [[] for _ in range(count)]
    loads = [0] * count

    def weight(path, group):
        if profile is None:
            return FILE_WEIGHTS.get(path, len(group))
        if path not in profile:
            return 150 * len(group)  # conservative estimate for unmeasured files
        cases, milliseconds = profile[path]
        # A changed case count is not a coverage filter. Estimate from the
        # historical mean and retain every currently collected case.
        return max(len(group), (milliseconds * len(group) + cases - 1) // cases)

    weighted = [(weight(path, group), path, group) for path, group in groups.items()]
    for cost, path, group in sorted(weighted, key=lambda entry: (-entry[0], -len(entry[2]), entry[1])):
        shard = min(range(count), key=lambda index: (loads[index], len(shards[index]), index))
        shards[shard].extend(group)
        loads[shard] += cost
    return shards


def pytest_addoption(parser):
    group = parser.getgroup("bridge-shards")
    group.addoption("--bridge-shard-index", type=int)
    group.addoption("--bridge-shard-count", type=int)
    group.addoption("--bridge-shard-evidence", type=Path)


def pytest_configure(config):
    index = config.getoption("--bridge-shard-index")
    count = config.getoption("--bridge-shard-count")
    path = config.getoption("--bridge-shard-evidence")
    if count is None or count < 1 or index is None or not 0 <= index < count or path is None:
        raise pytest.UsageError("A valid bridge shard index, count and evidence path are required")
    config.pluginmanager.register(Evidence(index, count, path))


class Evidence:
    def __init__(self, index, count, path):
        self.index, self.count, self.path = index, count, path
        self.collected, self.selected, self.terminal = [], [], []
        self.started = time.monotonic()

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, config, items):
        nodeids = [item.nodeid for item in items]
        self.collected = sorted(digest(node) for node in nodeids)
        profile_path = Path(__file__).with_name("ci_bridge_shard_profile.json")
        profile = load_profile(profile_path) if profile_path.is_file() else None
        allowed = set(partition(nodeids, self.count, profile)[self.index])
        selected = [item for item in items if item.nodeid in allowed]
        removed = [item for item in items if item.nodeid not in allowed]
        self.selected = sorted(digest(item.nodeid) for item in selected)
        config.hook.pytest_deselected(items=removed)
        items[:] = selected

    def pytest_runtest_logreport(self, report):
        if hasattr(report, "context"):
            return  # subtest reports are covered by their parent and pytest exit status
        if report.when == "call" or (report.when == "setup" and not report.passed):
            self.terminal.append([digest(report.nodeid), report.outcome])

    def pytest_sessionfinish(self, session, exitstatus):
        self.path.write_text(json.dumps({
            "index": self.index, "count": self.count,
            "sha": os.environ.get("GITHUB_SHA", ""),
            "collected": self.collected, "selected": self.selected,
            "terminal": sorted(self.terminal), "exitstatus": int(exitstatus),
            "seconds": round(time.monotonic() - self.started, 3),
        }) + "\n", encoding="utf-8")


def verify(records, count):
    if len(records) != count or sorted(r["index"] for r in records) != list(range(count)):
        raise ValueError("missing or duplicate shard evidence")
    expected_sha = os.environ.get("GITHUB_SHA", "")
    if expected_sha and any(r.get("sha") != expected_sha for r in records):
        raise ValueError("shard evidence revision mismatch")
    collected = records[0]["collected"]
    if not collected or len(collected) != len(set(collected)):
        raise ValueError("empty or duplicate full collection")
    union = Counter()
    outcomes = Counter()
    for record in records:
        if record["count"] != count or record["collected"] != collected or record["exitstatus"] != 0:
            raise ValueError(f"shard {record['index']}: collection mismatch or pytest failure")
        selected = record["selected"]
        if len(selected) != len(set(selected)) or not selected:
            raise ValueError(f"shard {record['index']}: empty or duplicate selection")
        terminal = Counter(node for node, result in record["terminal"])
        if terminal != Counter(selected):
            raise ValueError(f"shard {record['index']}: missing or duplicate execution")
        if any(result not in {"passed", "skipped"} for _, result in record["terminal"]):
            raise ValueError(f"shard {record['index']}: non-successful case")
        union.update(selected)
        outcomes.update(result for _, result in record["terminal"])
    if union != Counter(collected):
        raise ValueError("shards overlap or fail to cover the full collection")
    return {"collected": len(collected), "outcomes": dict(outcomes),
            "shard_seconds": [r["seconds"] for r in sorted(records,key=lambda r:r["index"])]}


def merge_reports(directory, count, output):
    expected = {f"bridge-shard-{index}" for index in range(count)}
    evidence_files = list(directory.rglob("bridge-shard-*.json"))
    report_files = list(directory.rglob("bridge-shard-*.xml"))
    evidence = {p.stem: p for p in evidence_files}
    reports = {p.stem: p for p in report_files}
    if (len(evidence_files) != count or len(report_files) != count
            or set(evidence) != expected or set(reports) != expected):
        raise ValueError("missing, duplicate or unexpected shard report")
    root = ElementTree.Element("testsuites")
    for name in sorted(expected):
        suites = list(ElementTree.parse(reports[name]).getroot().iter("testsuite"))
        if not suites or not any(suite.findall("testcase") for suite in suites):
            raise ValueError(f"empty pytest report: {name}")
        root.extend(suites)
    ElementTree.ElementTree(root).write(output, encoding="utf-8", xml_declaration=True)
    return verify([json.loads(evidence[name].read_text()) for name in sorted(expected)], count)


def main():
    directory, count = Path(sys.argv[1]), int(sys.argv[2])
    if len(sys.argv) == 4:
        result = merge_reports(directory, count, Path(sys.argv[3]))
    else:
        result = verify([json.loads(p.read_text()) for p in sorted(directory.rglob("bridge-shard-*.json"))], count)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
