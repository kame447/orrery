"""Run the Hermes approval browser cases from bridge/ and require each to pass once.

The Hermes classic box is only read with tmux 3.8 here (3.4 pads its heading,
issue #310), so these cases run in the job that builds that release.
"""

from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree

from ci_reader_browser import verify_report


FILE = "tests/test_reader_approval_browser.py"
TEST_IDS = tuple(f"{FILE}::{name}" for name in (
    "test_hermes_classic_shares_the_desktop_approval_band[en-1]",
    "test_hermes_classic_shares_the_desktop_approval_band[en-4]",
    "test_hermes_classic_shares_the_desktop_approval_band[ja-1]",
    "test_hermes_classic_shares_the_desktop_approval_band[ja-4]",
    "test_stale_reader_command_cannot_confirm_the_replacement[hermes-en]",
    "test_stale_reader_command_cannot_confirm_the_replacement[hermes-ja]",
)) + (
    "tests/test_reader_approval_waiting.py::test_refused_question_answer_keeps_need_you_until_the_question_closes",
)


if __name__ == "__main__":
    report = Path(sys.argv[1])
    result = subprocess.run([
        sys.executable, "-m", "pytest", "-q", "-rs", f"--junitxml={report}", *TEST_IDS,
    ], check=False)
    if result.returncode:
        raise SystemExit(result.returncode)
    try:
        verify_report(report, TEST_IDS)
    except (OSError, ValueError, ElementTree.ParseError) as error:
        raise SystemExit(f"Hermes approval report rejected: {error}") from error
    print(f"{len(TEST_IDS)} Hermes approval cases passed")
