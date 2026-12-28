"""An Antigravity draft that scrolls inside its editor (orrery#622).

At 80x24, Antigravity 1.5.28 keeps a long draft in a 12-row viewport and
draws ``↑ N more lines`` in place of its first row. These frames follow a
capture of that editor; the hidden rows are what the text wraps to above it.
"""
import os
import shlex
from dataclasses import replace

import pytest

import control_server as control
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


def test_an_operator_prompt_is_confirmed_in_a_scrolled_editor():
    assert submission.ready(view(DRAFT), TEXT, operator=True)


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


class FakeTmux:
    """Answer the composer's tmux commands from the current editor frame."""

    before_key = None

    def __init__(self, bridge, stage, *, enter='clear'):
        self.bridge = bridge
        self.stage = stage
        self.enter = enter
        self.commands = []
        self.delivered = []

    async def write(self, data, *, before_first=None):
        args = shlex.split(data.decode())
        if args[0] == 'if-shell' and self.before_key:
            self.before_key()
        if before_first is not None:
            before_first()
        rows = []
        if args[0] == 'display-message':
            rows = [self.stage['meta']]
        elif args[0] == 'capture-pane':
            rows = self.stage['lines']
        elif args[0] == 'paste-buffer':
            self.stage = DRAFT
        elif args[0] == 'if-shell':
            key = shlex.split(args[5])[-1]
            args = [*args[:5], f'key:{key}']
            if self.enter == 'refuse':
                rows = [submission.KEY_REFUSED]
            elif self.enter in ('clear', 'lost-ack'):
                self.delivered.append(key)
                self.stage = EMPTY
                if self.enter == 'lost-ack':
                    rows = None
        elif args[0] == 'delete-buffer':
            self.commands.append(args[0])
            self.bridge._pending_blocks.popleft()
            return
        else:
            assert args[0] == 'load-buffer'
        self.commands.append(args[-1] if args[0] == 'if-shell' else args[0])
        for response in ([[], rows] if args[0] == 'if-shell' else [rows]):
            pending = self.bridge._pending_blocks.popleft()
            self.bridge._bounded_blocks.pop(pending)
            pending.set_result(control.CommandResult(
                ok=response is not None, lines=response or [], revision=self.bridge._approval_generation('%1')))

    def writes(self):
        return [command for command in self.commands
                if command in ('load-buffer', 'paste-buffer') or command.startswith('key:')]


@pytest.fixture
def composer(monkeypatch, tmp_path):
    bridge = control.TmuxControlBridge(control.ControlConfig('127.0.0.1', 0, 'Fixture', 'tmux',
                                                            history_dir=tmp_path))
    bridge.master_fd = 100
    lock = tmp_path / 'input-lock'
    monkeypatch.setattr(bridge, '_read_ready', lambda: None)
    monkeypatch.setattr(control, 'admit_command', lambda *args, **kwargs: None)
    monkeypatch.setattr(submission, 'try_lock', lambda _: os.open(lock, os.O_RDWR | os.O_CREAT, 0o600))
    monkeypatch.setattr(submission, 'POLL', .001)
    monkeypatch.setattr(submission, 'SUBMISSION_CLEAR_GRACE', .003)
    monkeypatch.setattr(submission, 'TIMEOUT', .6)

    async def send(stage, text=TEXT, *, enter='clear'):
        tmux = FakeTmux(bridge, stage, enter=enter)
        monkeypatch.setattr(bridge, '_write_master', tmux.write)
        diagnostics = {}
        result = await bridge.submit_prompt('%1', text, diagnostics=diagnostics)
        if stage is not EMPTY:
            print(dict(status=result, reason=diagnostics.get('reason'),
                       writes=tmux.writes(), delivered=tmux.delivered))
        return result, diagnostics, tmux

    send.lock = lock
    return send


@pytest.mark.asyncio
async def test_the_cockpit_sends_a_prompt_that_scrolls_the_editor(composer):
    result, diagnostics, tmux = await composer(EMPTY)
    assert (result, diagnostics) == ('accepted', {})
    assert tmux.writes() == ['load-buffer', 'paste-buffer', 'key:C-m']
    assert composer.lock.read_bytes() == b''


@pytest.mark.asyncio
async def test_a_stopped_send_is_not_resumed_over_hidden_rows(composer):
    result, diagnostics, tmux = await composer(EMPTY, enter='refuse')
    assert (result, diagnostics) == ('unknown', {'reason': 'screen-changed-before-key'})
    assert tmux.writes() == ['load-buffer', 'paste-buffer', 'key:C-m']
    assert tmux.stage is DRAFT and composer.lock.read_bytes()

    record = composer.lock.read_bytes()
    result, diagnostics, tmux = await composer(DRAFT)
    check_hidden_resume(result, diagnostics, tmux)
    assert composer.lock.read_bytes() == record


@pytest.mark.parametrize('case', ['other-text', 'no-record', 'enter-attempted', 'slash-command'])
@pytest.mark.asyncio
async def test_a_draft_left_in_the_editor_is_protected(composer, case):
    text = TEXT
    if case == 'other-text':
        # Same visible rows and the same hidden row count: only the record differs.
        text = TEXT.replace('一行目', '壱行目')
        assert submission.ready(view(DRAFT), text, operator=True)
    elif case == 'slash-command':
        text = '/log'
    if case == 'enter-attempted':
        # Enter went out and the draft stayed: it may already have been taken.
        # The deadline can end the wait inside a read; the log still says Enter went out.
        result, diagnostics, _ = await composer(EMPTY, enter='ignore')
        assert result == 'unknown' and diagnostics in (
            {'reason': 'enter-unconfirmed'}, {'reason': 'terminal-unavailable', 'detail': 'enter-attempted'})
    elif case != 'no-record':
        await composer(EMPTY, enter='refuse')
    result, diagnostics, tmux = await composer(DRAFT, text)
    assert result == 'refused' and diagnostics['reason'] == 'editor-not-empty'
    assert diagnostics['input_state']['draft'] == 'nonempty'
    assert diagnostics['input_state']['editor'] == 'agy'
    assert tmux.writes() == []


@pytest.mark.asyncio
async def test_an_unconfirmed_scrolled_draft_is_reported(composer, monkeypatch):
    # A row count Antigravity disagrees with keeps Enter back and says why.
    monkeypatch.setattr(submission, 'agy_draft_rows', lambda text, width: None)
    result, diagnostics, tmux = await composer(EMPTY)
    assert result == 'unknown' and diagnostics in (
        {'reason': 'draft-unconfirmed', 'detail': 'scrolled-draft'},
        {'reason': 'terminal-unavailable', 'detail': 'enter-not-sent'})
    assert tmux.writes() == ['load-buffer', 'paste-buffer']
    # The paste is still the draft and no Enter went out, so the next send may finish it.
    assert composer.lock.read_bytes()


@pytest.fixture
def running_reply(monkeypatch):
    rows = ['Reference: Fixture · assistant', 'Recorded message: step-4',
            *(f'> Row {i} contains a blue tile.' for i in range(13)),
            '', 'Count the tiles in the first column.']
    pasted = scrolled(rows)
    for stage in (EMPTY, pasted):
        lines = stage['lines'].copy()
        lines[len(HEAD) - 1] = '⠋ Working… 6s'
        monkeypatch.setitem(stage, 'lines', lines)
        assert view(stage).running
    assert view(pasted).scrolled and view(pasted).draft_rows == len(rows)
    for key, value in pasted.items():
        monkeypatch.setitem(DRAFT, key, value)
    return '\n'.join(rows)


@pytest.mark.asyncio
async def test_a_scrolled_quoted_reply_is_sent_while_antigravity_is_running(composer, running_reply):
    result, diagnostics, tmux = await composer(EMPTY, running_reply)
    assert (result, diagnostics) == ('accepted', {})
    assert tmux.writes() == ['load-buffer', 'paste-buffer', 'key:C-m']
    assert composer.lock.read_bytes() == b''


@pytest.mark.parametrize('change,redraws', [
    ('local', 1), ('local', 4), ('local', 5),
    ('refusal', 1), ('refusal', 4), ('refusal', 5),
    ('history', 1), ('edit', 1),
])
@pytest.mark.asyncio
async def test_scrolled_reply_retries_only_an_unsent_key_after_a_spinner_redraw(
        composer, running_reply, monkeypatch, change, redraws):
    attempts = 0

    def redraw(tmux):
        nonlocal attempts
        attempts += 1
        if attempts > redraws:
            tmux.enter = 'clear'
            return
        lines = tmux.stage['lines'].copy()
        lines[len(HEAD) - 1] = f'⠙ Working… {6 + attempts}s'
        if change == 'history':
            lines[1] += ' changed'
        if change == 'edit':
            lines[-3] = lines[-3].replace('first', 'third')
        state = tmux.stage['meta'].replace(f'\t{9 + attempts}:', f'\t{10 + attempts}:')
        tmux.stage = {'meta': state, 'lines': lines}
        if change == 'refusal':
            tmux.enter = 'refuse'  # Only tmux has seen the new generation.
        else:
            tmux.bridge._handle_line(b'%output %1 redraw')

    monkeypatch.setattr(FakeTmux, 'before_key', redraw)
    result, diagnostics, tmux = await composer(EMPTY, running_reply)
    assert tmux.writes()[:2] == ['load-buffer', 'paste-buffer']
    if change in ('history', 'edit') or redraws > 4:
        assert (result, diagnostics) == ('unknown', {'reason': 'screen-changed-before-key'})
        assert not tmux.delivered
        assert attempts == (1 if change in ('history', 'edit') else 5)
    else:
        assert (result, diagnostics) == ('accepted', {})
        assert tmux.delivered == ['C-m']
        assert attempts == redraws + 1
    assert tmux.writes()[2:] == ['key:C-m'] * (attempts if change == 'refusal' else len(tmux.delivered))


@pytest.mark.asyncio
async def test_scrolled_reply_never_repeats_an_unconfirmed_enter(composer, running_reply):
    result, diagnostics, tmux = await composer(EMPTY, running_reply, enter='lost-ack')
    assert (result, diagnostics) == ('unknown', {'reason': 'enter-unconfirmed'})
    assert tmux.delivered == ['C-m']
    assert tmux.writes() == ['load-buffer', 'paste-buffer', 'key:C-m']
    assert composer.lock.read_bytes() == b''


@pytest.mark.asyncio
async def test_resuming_a_scrolled_reply_does_not_retry_the_key(composer, running_reply):
    result, _, tmux = await composer(EMPTY, running_reply, enter='refuse')
    assert result == 'unknown' and not tmux.delivered
    assert composer.lock.read_bytes()
    result, diagnostics, tmux = await composer(DRAFT, running_reply, enter='refuse')
    # Rows above the view cannot be read back, so not even the first key is pressed.
    check_hidden_resume(result, diagnostics, tmux)


@pytest.mark.parametrize('hidden_edit', [False, True])
@pytest.mark.asyncio
async def test_a_stopped_scrolled_send_cannot_resume_over_hidden_rows(composer, hidden_edit):
    result, diagnostics, tmux = await composer(EMPTY, enter='refuse')
    assert (result, diagnostics) == ('unknown', {'reason': 'screen-changed-before-key'})
    assert tmux.writes() == ['load-buffer', 'paste-buffer', 'key:C-m']
    assert composer.lock.read_bytes() == submission.operator_paste_digest(view(DRAFT), TEXT)

    stage = DRAFT
    if hidden_edit:
        # Only the terminal draft changes. Its visible suffix and row count still match.
        first = ROWS[0].replace('依頼', '変更')
        assert first != ROWS[0] and submission._row_width(first) == submission._row_width(ROWS[0])
        stage = scrolled([first, *ROWS[1:]])
        stage['meta'] = stage['meta'].replace('\t10:', '\t11:')
        assert stage['lines'] == DRAFT['lines'] and view(stage).key_state != view(DRAFT).key_state
    assert submission.ready(view(stage), TEXT, operator=True)

    result, diagnostics, tmux = await composer(stage, TEXT)
    assert (result, diagnostics.get('reason')) == ('refused', 'editor-not-empty')
    assert tmux.writes() == []


@pytest.mark.asyncio
async def test_a_stopped_visible_send_resumes_with_enter_only(composer, monkeypatch):
    text = 'Count the blue tiles.'
    monkeypatch.setitem(DRAFT, 'meta', meta(len(HEAD) + 1, len(text) + 2))
    monkeypatch.setitem(DRAFT, 'lines', [*HEAD, RULE, '> ' + text, RULE, FOOTER])
    assert not view(DRAFT).scrolled and view(DRAFT).draft == text
    result, diagnostics, tmux = await composer(EMPTY, text, enter='refuse')
    assert (result, diagnostics) == ('unknown', {'reason': 'screen-changed-before-key'})
    assert tmux.writes() == ['load-buffer', 'paste-buffer', 'key:C-m']
    assert tmux.stage is DRAFT and composer.lock.read_bytes()

    result, diagnostics, tmux = await composer(DRAFT, text)
    assert (result, diagnostics) == ('accepted', {})
    assert tmux.writes() == ['key:C-m']
    assert composer.lock.read_bytes() == b''


def expanded_draft(text, *, width, height):
    """Resize only after the original paste stopped, keeping the same pane and activity."""
    rows = text.split('\n')
    assert submission.agy_draft_rows(text, width - 3) == len(rows)
    heading = DRAFT['lines'][:len(HEAD)]
    rule = '\x1b[90m' + '─' * width
    lines = [*heading, rule, '> ' + rows[0], *('  ' + row for row in rows[1:]), rule, FOOTER]
    assert len(lines) <= height
    lines = [''] * (height - len(lines)) + lines
    y, x = height - 3, 2 + submission._row_width(rows[-1])
    metadata = meta(y, x, width=width).replace('\t10:', '\t11:').replace(':24:0:0:0', f':{height}:0:0:0')
    stage = {'meta': metadata, 'lines': lines}

    before, after = view(DRAFT), view(stage)
    assert before.scrolled and not after.scrolled and not after.draft_continues
    assert after.identity == before.identity and after.editor == before.editor == 'agy'
    assert after.running == before.running and after.paste_chars is None
    assert after.has_output_generation and after.key_state != before.key_state
    assert after.key_state.split(':')[8:10] == [str(width), str(height)]
    # Check the line breaks and the blank line in the quote as well as the visible characters.
    first, *rest = after.draft.split('\n')
    assert [first, *(row.removeprefix('  ') for row in rest)] == rows
    assert submission.ready(after, text, operator=True)
    if after.running:
        screen = submission.agy_spinner_screen(lines, lines, y, text=text)
        assert screen is not None and submission.AGY_SPINNER_NORMALIZED in screen
    return stage


def check_hidden_resume(result, diagnostics, tmux):
    assert (result, diagnostics['reason']) == ('refused', 'editor-not-empty')
    assert diagnostics['input_state']['editor'] == 'agy'
    assert diagnostics['input_state']['draft'] == 'nonempty'
    assert tmux.writes() == [] and tmux.delivered == []
    assert tmux.stage is DRAFT


@pytest.mark.parametrize('visible', [False, True], ids=['hidden', 'visible'])
@pytest.mark.asyncio
async def test_resuming_the_original_prompt_after_a_refused_enter(composer, visible):
    result, diagnostics, tmux = await composer(EMPTY, enter='refuse')
    assert (result, diagnostics) == ('unknown', {'reason': 'screen-changed-before-key'})
    assert tmux.writes() == ['load-buffer', 'paste-buffer', 'key:C-m']
    assert tmux.stage is DRAFT and not tmux.delivered
    record = composer.lock.read_bytes()
    assert view(DRAFT).scrolled and view(DRAFT).draft_rows == 19
    assert record == submission.operator_paste_digest(view(DRAFT), TEXT)

    stage = expanded_draft(TEXT, width=140, height=24) if visible else DRAFT
    result, diagnostics, tmux = await composer(stage)
    if visible:
        assert (result, diagnostics) == ('accepted', {})
        assert tmux.writes() == ['key:C-m'] and tmux.delivered == ['C-m']
        assert composer.lock.read_bytes() == b''
    else:
        check_hidden_resume(result, diagnostics, tmux)
        assert composer.lock.read_bytes() == record


@pytest.mark.parametrize('visible', [False, True], ids=['hidden', 'visible'])
@pytest.mark.asyncio
async def test_resuming_the_original_running_reply_after_a_refused_enter(composer, running_reply, visible):
    result, _, tmux = await composer(EMPTY, running_reply, enter='refuse')
    assert result == 'unknown' and not tmux.delivered
    assert tmux.stage is DRAFT and view(DRAFT).running
    record = composer.lock.read_bytes()
    assert view(DRAFT).scrolled and view(DRAFT).draft_rows == 17
    assert record == submission.operator_paste_digest(view(DRAFT), running_reply)

    stage = expanded_draft(running_reply, width=80, height=40) if visible else DRAFT
    result, diagnostics, tmux = await composer(stage, running_reply, enter='refuse')
    assert composer.lock.read_bytes() == record
    if visible:
        assert (result, diagnostics) == ('unknown', {'reason': 'screen-changed-before-key'})
        assert tmux.stage is stage and tmux.delivered == []
        # Every row can be read again, so an Enter that did not arrive gets its one retry.
        assert tmux.writes() == ['key:C-m', 'key:C-m']
    else:
        check_hidden_resume(result, diagnostics, tmux)
