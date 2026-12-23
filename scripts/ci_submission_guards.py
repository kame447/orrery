"""Run the send-safety tests from bridge/ and require every listed case to pass once.

Several of them skip unless tmux reports pane_output_generation (3.8 or later),
so a skip here means the guard was not checked. The expected cases are listed
apart from the test file, so dropping or deselecting one fails too; update the
list when you add, rename or remove a case.
"""

from collections import Counter
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree


TEST_FILE = "tests/test_prompt_submission_e2e.py"
CLASSNAME = "tests.test_prompt_submission_e2e"
CASES = Path(__file__).with_name("ci_submission_guards_cases.txt").read_text().splitlines()


def verify_report(path: Path) -> int:
    cases = list(ElementTree.parse(path).iter("testcase"))
    expected = Counter((CLASSNAME, name) for name in CASES)
    recorded = Counter((case.get("classname"), case.get("name")) for case in cases)
    if not cases or recorded != expected:
        raise ValueError(
            f"recorded cases differ from the list: missing {sorted(expected - recorded)}, "
            f"extra or repeated {sorted(recorded - expected)}"
        )
    for case in cases:
        for outcome in ("skipped", "failure", "error"):
            if case.find(outcome) is not None:
                raise ValueError(f"{case.attrib.get('classname')}::{case.attrib.get('name')} reported {outcome}")
    return len(cases)


if __name__ == "__main__":
    report = Path(sys.argv[1])
    result = subprocess.run([
        sys.executable, "-m", "pytest", "-q", "-rs", f"--junitxml={report}", TEST_FILE,
    ], check=False)
    if result.returncode:
        raise SystemExit(result.returncode)
    try:
        print(f"{verify_report(report)} send-safety cases passed")
    except (OSError, ValueError, ElementTree.ParseError) as error:
        raise SystemExit(f"Send-safety report rejected: {error}") from error
