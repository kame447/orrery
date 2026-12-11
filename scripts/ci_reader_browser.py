"""Run the required Reader browser tests from bridge/ and verify their JUnit evidence."""

from collections import Counter
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree


TEST_FILE = "tests/test_reader_restore_bottom.py"
TEST_NAMES = (
    "test_bottom_wins_over_a_restore_scheduled_just_before_it",
    "test_partial_move_during_the_same_window_is_reported",
    "test_partial_move_after_old_wheel_survives_rescheduled_restore",
)


def verify_report(path: Path) -> None:
    classname = TEST_FILE.removesuffix(".py").replace("/", ".")
    expected = Counter((classname, name) for name in TEST_NAMES)
    cases = list(ElementTree.parse(path).iter("testcase"))
    recorded = Counter((case.get("classname", ""), case.get("name", "")) for case in cases)
    if recorded != expected:
        raise ValueError(
            f"Reader test IDs differ: missing {list((expected - recorded).elements())!r}, "
            f"unexpected {list((recorded - expected).elements())!r}"
        )
    for case in cases:
        for outcome in ("skipped", "failure", "error"):
            if case.find(outcome) is not None:
                raise ValueError(f"{case.attrib['name']} reported {outcome}")


if __name__ == "__main__":
    report = Path(sys.argv[1])
    result = subprocess.run([
        sys.executable, "-m", "pytest", "-q", "-rs", f"--junitxml={report}",
        *(f"{TEST_FILE}::{name}" for name in TEST_NAMES),
    ], check=False)
    if result.returncode:
        raise SystemExit(result.returncode)
    try:
        verify_report(report)
    except (OSError, ValueError, ElementTree.ParseError) as error:
        raise SystemExit(f"Reader browser report rejected: {error}") from error
