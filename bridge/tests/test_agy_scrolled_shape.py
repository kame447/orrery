"""An Antigravity draft that scrolls inside its editor (orrery#622).

At 80x24, Antigravity 1.5.28 keeps a long draft in a 12-row viewport and
draws ``↑ N more lines`` in place of its first row. These frames follow a
capture of that editor; the hidden rows are what the text wraps to above it.
"""
from dataclasses import replace

import pytest

import pane_submission as submission


RULE = '\x1b[90m' + '─' * 80
FOOTER = '\x1b[39m' + ' ' * 51 + '\x1b[33mauto\x1b[2m\x1b[39m · Fixture · medium'
HEAD = ['', ' ┃ fixture conversation', '', '', '', '', '', '']
PLACEHOLDER = '\x1b[94m>\x1b[39m \x1b[90mAuto mode: edits & safe commands auto-approved (shift+tab to cycle)\x1b[39m'
# One short line and nine lines of 39-76 wide characters: 1 + 9 * 2 = 19 rows.
# Antigravity fits 38 wide characters (76 of its 77 cells) on a row.
LINES = ['【試験の依頼】', *(
    f'{number}行目：コックピットから送った複数行の日本語の依頼が、入力欄の中で隠れても確かめて送られることを試す文です。'
    for number in '一二三四五六七八九')]
TEXT = '\n'.join(LINES)
ROWS = [row for line in LINES for row in (line[:38], line[38:]) if row]


def meta(y, x, *, width=80, state=True):
    fields = ['/tmp/fixture.sock', '100', '%1', '200', str(y), '0', str(x), '1', 'agy']
    if state:
        fields += ['0', f'10:100:%1:$1:@1:200:{y}:{x}:{width}:24:0:0:0']
    return '\t'.join(fields)


def scrolled(rows=ROWS, *, hidden=None, column=None, width=80, state=True):
    shown = rows[-12:]
    hidden = len(rows) - len(shown) if hidden is None else hidden
    lines = [*HEAD, RULE, f'\x1b[94m>\x1b[39m \x1b[90m↑ {hidden} more lines\x1b[39m',
             *('  ' + row for row in shown), RULE, FOOTER]
    y = len(HEAD) + 1 + len(shown)
    x = 2 + submission._row_width(shown[-1]) if column is None else column
    return {'meta': meta(y, x, width=width, state=state), 'lines': lines}


EMPTY = {'meta': meta(len(HEAD) + 1, 2), 'lines': [*HEAD, RULE, PLACEHOLDER, RULE, FOOTER]}
DRAFT = scrolled()


def view(stage):
    return submission.frame(stage['meta'], stage['lines'], '%1')


def test_the_fixture_matches_the_reported_editor():
    assert all(38 < len(line) <= 76 for line in LINES[1:]) and len(ROWS) == 19
    observed = view(DRAFT)
    assert DRAFT['lines'][len(HEAD) + 1].endswith('↑ 7 more lines\x1b[39m') and len(DRAFT['lines']) == 24
    assert (observed.editor, observed.scrolled, observed.draft_continues) == ('agy', True, False)
    assert not (observed.waiting or observed.selected or observed.running or observed.redrawing)
    assert observed.bracketed


def test_an_operator_prompt_is_a_candidate_not_a_submission_proof():
    assert submission.agy_scrolled_prompt_candidate(view(DRAFT), TEXT)
    assert not submission.ready(view(DRAFT), TEXT, operator=True)


@pytest.mark.parametrize('case', [
    'hidden-line-added', 'hidden-count-changed', 'last-row-changed', 'caret-before-end',
    'watcher', 'width-unknown', 'other-width', 'short-tail',
])
def test_a_scrolled_draft_that_is_not_the_text_is_refused(case):
    stage, text, operator = DRAFT, TEXT, True
    if case == 'hidden-line-added':
        text = '追加の行\n' + TEXT
    elif case == 'hidden-count-changed':
        stage = scrolled(hidden=8)
    elif case == 'last-row-changed':
        stage = scrolled([*ROWS[:-1], ROWS[-1][:-1] + '？'])
    elif case == 'caret-before-end':
        stage = scrolled(column=2 + submission._row_width(ROWS[-1]) - 2)
    elif case == 'watcher':
        operator = False
    elif case == 'width-unknown':
        stage = scrolled(state=False)
    elif case == 'other-width':
        # In a wider pane each of these lines would take one row.
        stage = scrolled(width=140)
        assert submission.agy_draft_rows(text, 137) == 10
    elif case == 'short-tail':
        # The visible rows must carry enough of the text to identify it.
        text = 'x' * 600 + '\n' * 12 + 'end'
        stage = scrolled(['x' * 77] * 7 + ['x' * 61] + [''] * 11 + ['end'])
        assert submission.agy_draft_rows(text, 77) == 20
    observed = view(stage)
    assert observed.scrolled and observed.editor == 'agy'
    assert not submission.ready(observed, text, operator=operator)
    if operator:
        assert not submission.agy_scrolled_prompt_candidate(observed, text)


def test_a_mail_notice_still_uses_its_own_comparison():
    notice = 'ORRERY Mail notification: message #1 from Fixture: ' + TEXT
    observed = view(DRAFT)
    assert submission.same_notice(observed, notice)
    assert submission.ready(observed, notice)
    # A notice never borrows the operator rule: its own tail check decides.
    observed = replace(observed, draft=observed.draft + 'x')
    assert not submission.ready(observed, notice)


@pytest.mark.parametrize('text,width,rows', [
    ('a' * 300, 77, 4),
    (' '.join(f'word{index:02}' for index in range(60)), 77, 6),
    # A word that ends on the last cell moves down when a space follows it.
    (' '.join(['alpha'] * 40), 77, 4),
    ('See https://example.com/' + 'x' * 120 + '/path?q=1 for details. ' + ' '.join(['beta'] * 30), 77, 6),
    ('tab\there and\tthere ' + ' '.join(['gamma'] * 30), 77, 3),
    ('b' * 250, 97, 3),
    ('Intro\n\n  - item\n\nend', 77, 5),
    (TEXT, 77, 19),
])
def test_antigravity_rows_follow_the_measured_wrapping(text, width, rows):
    assert submission.agy_draft_rows(text, width) == rows


def test_unknown_controls_do_not_get_a_row_count():
    assert submission.agy_draft_rows('one\rtwo', 77) is None
    assert submission.agy_draft_rows('one\x1btwo', 77) is None
