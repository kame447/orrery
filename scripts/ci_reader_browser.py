"""Run the required browser tests from bridge/ and verify their JUnit evidence."""

from collections import Counter
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree


TEST_IDS = (
    "tests/test_reader_restore_bottom.py::test_bottom_wins_over_a_restore_scheduled_just_before_it",
    "tests/test_reader_restore_bottom.py::test_partial_move_during_the_same_window_is_reported",
    "tests/test_reader_restore_bottom.py::test_partial_move_after_old_wheel_survives_rescheduled_restore",
    "tests/test_prompt_composer.py::test_an_unconfirmed_send_is_marked_and_cannot_go_out_twice",
    "tests/test_prompt_composer.py::test_a_refused_send_keeps_the_plain_draft_without_a_mark",
    "tests/test_prompt_composer.py::test_a_recipient_pin_survives_the_draft_and_refuses_a_reused_name",
    "tests/test_prompt_composer.py::test_session_and_account_commands_require_confirmation",
    "tests/test_reader_approval_browser.py::test_numbered_choice_dialog_opens_with_buttons_and_answers",
    "tests/test_reader_approval_browser.py::test_stale_reader_command_cannot_confirm_the_replacement[codex]",
    "tests/test_roster_bulk_reboot.py::test_cancel_and_disabled_permissions_send_no_actions",
    "tests/test_roster_bulk_reboot.py::test_permission_restart_checks_current_conversation_before_exit",
    "tests/test_roster_bulk_reboot.py::test_permission_restarts_only_after_the_same_conversation_is_stopped",
    "tests/test_reader_pane_ownership.py::test_reader_does_not_fallback_to_another_agent[terminal-less]",
    "tests/test_reader_pane_ownership.py::test_reader_does_not_fallback_to_another_agent[pending-stage]",
    "tests/test_conversation_load_earlier_batch.py::test_a_conversation_switched_mid_click_reads_no_further_and_shows_nothing_old",
)


def verify_report(path: Path) -> None:
    expected = Counter(
        (filename.removesuffix(".py").replace("/", "."), name)
        for filename, name in (node_id.split("::", 1) for node_id in TEST_IDS)
    )
    cases = list(ElementTree.parse(path).iter("testcase"))
    recorded = Counter((case.get("classname", ""), case.get("name", "")) for case in cases)
    if recorded != expected:
        raise ValueError(
            f"Required browser test IDs differ: missing {list((expected - recorded).elements())!r}, "
            f"unexpected {list((recorded - expected).elements())!r}"
        )
    for case in cases:
        for outcome in ("skipped", "failure", "error"):
            if case.find(outcome) is not None:
                raise ValueError(f"{case.attrib['classname']}::{case.attrib['name']} reported {outcome}")


if __name__ == "__main__":
    report = Path(sys.argv[1])
    result = subprocess.run([
        sys.executable, "-m", "pytest", "-q", "-rs", f"--junitxml={report}",
        *TEST_IDS,
    ], check=False)
    if result.returncode:
        raise SystemExit(result.returncode)
    try:
        verify_report(report)
    except (OSError, ValueError, ElementTree.ParseError) as error:
        raise SystemExit(f"Required browser report rejected: {error}") from error
