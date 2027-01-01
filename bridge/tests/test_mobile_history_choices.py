import pytest

from question_screen import parse_numbered_choice

HISTORY = "Finished step…\n\nWould you like to proceed?\n› 1. Yes\n  2. No"
NO_BLANK = "Finished step…\nWould you like to proceed?\n› 1. Yes\n  2. No"
PROMPT_ELLIPSIS = "Would you like to… proceed?\n› 1. Yes\n  2. No"
DETAIL_ELLIPSIS = "Would you like to proceed?\n› 1. Yes…\n  2. No"


@pytest.mark.parametrize("harness", ["codex", "claude"])
def test_history_ellipsis_with_blank_line_is_allowed(harness):
    result = parse_numbered_choice(HISTORY, harness)
    assert result is not None
    assert [c["label"] for c in result["choices"]] == ["Yes", "No"]


@pytest.mark.parametrize(
    "text",
    [NO_BLANK, PROMPT_ELLIPSIS, DETAIL_ELLIPSIS, HISTORY.replace("› 1.", "  1.")],
)
@pytest.mark.parametrize("harness", ["codex", "claude"])
def test_ellipsis_without_blank_or_in_current_question_is_rejected(text, harness):
    assert parse_numbered_choice(text, harness) is None


@pytest.mark.parametrize("body", [
    "Waiting…\nWould you like to proceed?\n\n  Active detail",
    "Old paragraph…\n\nWould you like to proceed?\n  Truncated detail…",
    "Previous…\n\nWould you like to proceed…?",
    "Previous…\n\n\uFFFD\n\nWould you like to proceed?",
    "Previous…\n\n\x00\n\nWould you like to proceed?",
    "Previous…\n\n```text\nWould you like to proceed?",
])
def test_history_does_not_bypass_current_screen_guards(body):
    assert parse_numbered_choice(body + "\n› 1. Yes\n  2. No", "codex") is None
