"""Run the send-safety tests from bridge/ and reject any case that did not pass.

Several of them skip unless tmux reports pane_output_generation (3.8 or later),
so a skip here means the guard was not checked.
"""

from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree


TEST_FILE = "tests/test_prompt_submission_e2e.py"


def verify_report(path: Path) -> int:
    cases = list(ElementTree.parse(path).iter("testcase"))
    if not cases:
        raise ValueError("no send-safety cases were recorded")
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
