"""Only the existing, verified cancel action may leave a partial menu."""
import asyncio
from types import SimpleNamespace

import pytest

import control_server
import mobile_input as mobile
from reader_approval import ApprovalCoordinator
from test_mobile_input import bridge_fixture, phone_approval_http


@pytest.mark.parametrize('case', ['dismiss', 'changed', 'moved', 'other_reader', 'expired',
                                 'late_expiry', 'late_redraw'])
def test_mobile_menu_dismissal(tmp_path, case, monkeypatch):
    async def scenario():
        bridge = bridge_fixture(tmp_path)
        screen = ('Do you want to proceed?\n› 1. Yes\n  2. Yes for this session\n'
                  '  4. No\nEsc to cancel · Tab to amend')
        proof = dict(session='FixtureCurie', pane_id='%3', incarnation=bridge._incarnation, height=24)
        writes, reached_boundary = [], []
        clock_now = [0.0]
        monkeypatch.setattr(control_server, 'admit_command', lambda *a, **kw: None)
        # Never access the synthetic fd, even through the real final guard.
        bridge._read_ready = lambda: None

        async def isolated_writer(payload, *, before_first=None):
            reached_boundary.append(callable(before_first))
            if case == 'late_expiry':
                clock_now[0] += 31
            elif case == 'late_redraw':
                bridge._approval_revisions['%3'] = bridge._approval_generation('%3')[0] + 1
            if before_first is not None:
                before_first()
            writes.append(payload)
            bridge._pending_blocks.popleft().set_result(control_server.CommandResult(True, []))

        bridge._write_master = isolated_writer

        class Resolver:
            def read(self, candidate, pane, deadline):
                assert candidate is bridge and pane == '%3'
                return proof

        async def get_bridge(name):
            return bridge if name == 'FixtureCurie' else None

        async def harness(pane):
            return 'codex'

        async def capture(*args, **kwargs):
            return SimpleNamespace(lines=screen.splitlines())

        async def capture_approval(pane, **kwargs):
            bridge._approval_captures[pane] = (bridge._approval_generation(pane), None, None, None)
            return dict(text=screen, command='codex', identity=proof.copy())

        async def no_input(*args, **kwargs):
            pytest.fail('menu dismissal must never paste text')

        bridge.capture_mobile_preview = capture
        bridge.approval_capture_locked = capture_approval
        bridge.send_confirmed_input = no_input
        approvals = ApprovalCoordinator(bridge, harness_resolver=harness)
        coordinator = mobile.InputCoordinator(Resolver(), get_bridge, enabled=True,
                                              clock=lambda: clock_now[0], approval_for=lambda _: approvals)
        async with phone_approval_http(coordinator) as request:
            scope = dict(contract=mobile.CONTRACT, owner='fixture@example.invalid', reader_epoch='b' * 32)
            scope['epoch'] = (await request('capability', scope))['epoch']
            target = (await request('targets', dict(scope, name='FixtureCurie')))['targets'][0]
            query = dict(scope, choice=target['choice'])
            preview = await request('preview', query)
            assert 'approval' not in preview
            question = preview['question']
            assert question['choices'] == [dict(id=1, label='Cancel (Esc)')]
            assert question['mode'] == 'choice' and question['draft_empty'] and not question['multiple']
            answer = dict(token=question['token'], choice=1)
            body = dict(query, revision=preview['target']['revision'], text='Cancel (Esc)')
            for invalid in (body, dict(body, question=dict(answer, choice=2)),
                            dict(body, question=answer, text='Approve')):
                assert (await request('prepare', invalid, status=403))['error'] == 'input_unavailable'
            if case == 'other_reader':
                wrong = dict(body, question=answer, reader_epoch='c' * 32)
                assert (await request('prepare', wrong, status=403))['error'] == 'input_unavailable'
                assert not writes
                return
            prepared = await request('prepare', dict(body, question=answer))
            assert not writes
            confirm = dict(scope, intent=prepared['intent'], confirmation=prepared['confirmation'])
            if case == 'changed':
                screen = screen.replace('  4.', '  3.')
            if case == 'moved':
                screen = screen.replace('› 1.', '  1.').replace('  2.', '› 2.')
            if case == 'expired':
                approvals.tokens.clear()
            outcome = 'accepted' if case == 'dismiss' else 'refused'
            for _ in range(2):
                result = await request('commit', confirm)
                expected = control_server.make_tmux_command(['send-keys', '-t', '%3', 'Escape'])
                assert writes == ([(expected + '\n').encode()] if case == 'dismiss' else [])
                assert result['state'] == outcome
            at_boundary = case in ('dismiss', 'late_expiry', 'late_redraw')
            assert reached_boundary == ([True] if at_boundary else [])
            assert not bridge._pending_blocks

    asyncio.run(scenario())
