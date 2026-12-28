"""Run the screen tests that need a newer Telemetry than the contract pin.

The contract jobs keep their own Telemetry checkout. Every listed case must run
and pass once: each of these files skips when an asset or command is missing.
"""

from collections import Counter
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree


FILES = (
    "tests/test_mini_telemetry_pointer.py",
    "tests/test_mini_appearance_mode_filter.py",
    "tests/test_protected_folders.py",
    "tests/test_peer_cockpit_parity.py",
)
# These faces fade only with work similarity, which the Telemetry of this fork does not have.
LEFT_OUT = "tests/test_mini_telemetry_pointer.py::test_faded_portraits_do_not_show_the_initials_beneath_them"
CASES = [
    tuple(line.split("::", 1))
    for line in Path(__file__).with_name("ci_telemetry_screens_cases.txt").read_text().splitlines()
]


def verify_report(path: Path, expected=CASES) -> int:
    cases = list(ElementTree.parse(path).iter("testcase"))
    recorded = Counter((case.get("classname"), case.get("name")) for case in cases)
    if not cases or recorded != Counter(expected):
        raise ValueError(
            f"recorded cases differ from the list: missing {sorted(Counter(expected) - recorded)}, "
            f"extra or repeated {sorted(recorded - Counter(expected))}"
        )
    for case in cases:
        for outcome in ("skipped", "failure", "error"):
            if case.find(outcome) is not None:
                raise ValueError(f"{case.get('classname')}::{case.get('name')} reported {outcome}")
    return len(cases)


if __name__ == "__main__":
    report = Path(sys.argv[1])
    result = subprocess.run([
        sys.executable, "-m", "pytest", "-q", "-rs", f"--deselect={LEFT_OUT}", f"--junitxml={report}", *FILES,
    ], check=False)
    if result.returncode:
        raise SystemExit(result.returncode)
    try:
        print(f"{verify_report(report)} Telemetry screen cases passed")
    except (OSError, ValueError, ElementTree.ParseError) as error:
        raise SystemExit(f"Telemetry screen report rejected: {error}") from error
