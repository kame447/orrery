"""Pane-scoped mobile terminal: private control fixtures, no live tmux/agents."""
import asyncio
from collections import deque
import contextlib
import importlib
import importlib.util
import json
import threading
import os
import shlex
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import pytest

BRIDGE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(BRIDGE))
from control_server import ControlConfig, TmuxControlBridge, PaneInfo


def bridge_fixture(tmp_path, name='FixtureCurie'):
    bridge=TmuxControlBridge(ControlConfig('127.0.0.1',0,name,'tmux',history_dir=tmp_path))
    bridge.master_fd=99  # Synthetic writer owns no actual host descriptor.
    bridge.panes={'%3':PaneInfo('%3','@1','$2','0','0',80,24,True,'Main','fixture')}
    async def history(pane, *, deadline):return None
    bridge.read_mobile_history_size=history
    return bridge


async def wait_for_stage(event, task):
    waiter = asyncio.create_task(event.wait())
    try:
        done, _ = await asyncio.wait((task, waiter), timeout=6, return_when=asyncio.FIRST_COMPLETED)
        if not event.is_set():
            if task in done:
                await task  # Surface the original exception before reporting a missing signal.
                pytest.fail('worker finished before reaching the expected stage')
            pytest.fail('timed out waiting for worker stage')
    finally:
        waiter.cancel()
        await asyncio.gather(waiter, return_exceptions=True)


@pytest.mark.parametrize('max_lines', [40, 120, 200])
@pytest.mark.parametrize('case',['accepted','overflow','timeout','ack_error'])
def test_bounded_capture_uses_real_parser_and_keeps_next_ack_aligned(tmp_path,monkeypatch,case,max_lines):
    async def scenario():
        bridge=bridge_fixture(tmp_path)
        assert hasattr(bridge,'capture_mobile_preview'),'bounded pane capture is absent'
        import control_server
        monkeypatch.setattr(control_server,'admit_command',lambda *a,**kw:None)
        writes=[];aborts=[]
        bridge._abort_mobile_stream=lambda:aborts.append(True)
        written = asyncio.Event()
        async def writer(payload):
            writes.append(payload)
            written.set()
            if case == 'timeout':
                # Advance only this scenario's loop clock. The real deadline
                # callback runs on the next loop turn, while awaiting the ACK.
                loop = asyncio.get_running_loop()
                now = loop.time
                monkeypatch.setattr(loop, 'time', lambda: now() + 3)
        bridge._write_master=writer
        async def no_history(*a,**kw):raise AssertionError('recorder/history capture must not be used')
        bridge.capture_pane=no_history
        task=asyncio.create_task(bridge.capture_mobile_preview('%3',24,deadline=time.monotonic()+2, max_lines=max_lines))
        await wait_for_stage(written, task)
        assert b'capture-pane' in writes[0] and f'-S {24-max_lines}'.encode() in writes[0] and b'-E 23' in writes[0]
        if case=='timeout':
            from mobile_input import InputRefused
            done, _ = await asyncio.wait((task,), timeout=1)
            assert task in done, 'ACK deadline did not fire'
            with pytest.raises(InputRefused, match='preview_unavailable'):
                await task
            assert aborts==[True]
            return
        bridge._handle_line('%begin 10 4 0')
        if case=='overflow':
            import mobile_input as mobile
            for _ in range(mobile.MAX_PREVIEW_CAPTURE_BYTES//20000+2):bridge._handle_line('x'*20000)
            assert sum(len(x) for x in bridge._current_block)<=mobile.MAX_PREVIEW_CAPTURE_BYTES
        else:
            bridge._handle_line('literal <img src=x onerror=alert(1)>')
            bridge._handle_line('%end this is pane text, not a matching terminator')
        bridge._handle_line('%error 10 4 0' if case=='ack_error' else '%end 10 4 0')
        if case in {'overflow','ack_error'}:
            with pytest.raises(Exception):await task
        else:
            result=await task
            assert result.lines==['literal <img src=x onerror=alert(1)>','%end this is pane text, not a matching terminator']
        assert not bridge._pending_blocks and not aborts
        next_future=asyncio.get_running_loop().create_future();bridge._pending_blocks.append(next_future)
        bridge._handle_line('%begin 11 5 0');bridge._handle_line('next');bridge._handle_line('%end 11 5 0')
        assert (await next_future).lines==['next']
    asyncio.run(scenario())



def test_terminal_literal_filter_and_serialized_cap_are_separate():
    assert (BRIDGE/'mobile_input.py').is_file(),'mobile pane primitives are absent'
    mobile=importlib.import_module('mobile_input')
    text,shortened,removed=mobile.terminal_text(['\x1b[31mred\x1b[0m\x1b]0;bad\x07\u202eevil','<script>literal</script>'])
    assert text=='redevil\n<script>literal</script>' and removed and not shortened
    text,shortened,removed=mobile.terminal_text(['界'*6000]*50)
    assert len(text.encode())<=6144 and len(text.splitlines())<=40 and shortened
    with pytest.raises(mobile.InputRefused):mobile.encode_json({'text':'"'*16384})
    assert len(mobile.encode_json({'text':'"'*4096}))<=16384


def test_preview_change_discards_body_and_prepared_send_is_once(tmp_path):
    assert (BRIDGE/'mobile_input.py').is_file(),'mobile pane coordinator is absent'
    mobile=importlib.import_module('mobile_input')
    async def scenario():
        bridge=bridge_fixture(tmp_path);facts={'version':1};sent=[]
        class Resolver:
            def read(self,b,p,deadline):
                assert b is bridge and p=='%3'
                return {'session':'FixtureCurie','pane_id':'%3','incarnation':bridge._incarnation,'version':facts['version'],'height':24}
            @contextlib.contextmanager
            def admission(self,row,deadline):
                assert self.read(row['bridge'],row['pane_id'],deadline)==row['proof']
                yield row['proof']
        async def capture(*a,**kw):
            if facts.get('swap'):facts['version']+=1
            return SimpleNamespace(lines=['hello <script>literal</script>'])
        bridge.capture_mobile_preview=capture
        async def send(p,text,**kw):
            if not kw['valid']() or not kw['claim']():return 'refused'
            with kw['admission'](time.monotonic()+1):pass
            sent.append((p,text));await asyncio.sleep(0);return 'accepted'
        bridge.send_confirmed_input=send
        async def get_bridge(name):return bridge if name=='FixtureCurie' else None
        c=mobile.InputCoordinator(Resolver(),get_bridge,enabled=True)
        scope={'contract':mobile.CONTRACT,'owner':'fixture@example.invalid','reader_epoch':'b'*32}
        cap=await c.request('capability',scope);scope['epoch']=cap['epoch']
        listed=await c.request('targets',dict(scope,name='FixtureCurie'))
        assert len(listed['targets'])==1
        choice=listed['targets'][0]['choice']
        preview=await c.request('preview',dict(scope,choice=choice))
        assert preview['text']=='hello <script>literal</script>'
        prepared=await c.request('prepare',dict(scope,choice=choice,revision=preview['target']['revision'],text='hello'))
        commit=dict(scope,intent=prepared['intent'],confirmation=prepared['confirmation'])
        a,b=await asyncio.gather(c.request('commit',commit),c.request('commit',commit))
        assert a['state']=='accepted' and b['state'] in {'pending','accepted'} and sent==[('%3','hello')]
        assert c.intents[prepared['intent']]['text'] is None
        facts['swap']=True
        with pytest.raises(mobile.InputRefused):await c.request('preview',dict(scope,choice=choice))
        with pytest.raises(mobile.InputRefused):await c.request('preview',dict(scope,choice=choice,reader_epoch='c'*32))
        c.close()
    asyncio.run(scenario())



@pytest.mark.parametrize('other',[False,True,'multiple','lines'])
def test_mobile_question_uses_verified_preview_and_confirmed_answer(tmp_path,other):
    import mobile_input as mobile
    from test_reader_approval import hermes_question

    async def scenario():
        bridge=bridge_fixture(tmp_path)
        proof={'session':'FixtureCurie','pane_id':'%3','incarnation':bridge._incarnation,'height':24}
        class Resolver:
            def read(self,b,p,deadline):
                assert b is bridge and p=='%3'
                return proof

        token='q'*32
        question=dict(state='ready',kind='question',harness='hermes',token=token,mode='choice',
            body='Which report?',choices=[dict(id=1,label='Summary'),dict(id=2,label='Other',other=True)],draft_empty=True,multiple=False)
        if other=='multiple':
            question.update(multiple=True,choices=[dict(id=1,label='Summary',checked=False),
                dict(id=2,label='Detailed',checked=False),dict(id=3,label='Other',other=True,checked=False)])
        calls=[]
        class Approval:
            async def inspect(self,pane,owner):
                calls.append(('inspect',owner))
                return question
            async def answer(self,pane,owner,provided,choice,operation,*,text,check,claim,valid):
                assert pane=='%3' and owner is calls[0][1] and provided==token and await check()
                assert claim() and valid()
                calls.append((choice,text))
                return {'state':'sent'}

        async def capture(*args,**kwargs):return SimpleNamespace(lines=hermes_question().splitlines())
        async def get_bridge(name):return bridge if name=='FixtureCurie' else None
        async def wrong_route(*args,**kwargs):pytest.fail('question passed to the ordinary composer')
        bridge.capture_mobile_preview=capture
        bridge.send_confirmed_input=wrong_route
        coordinator=mobile.InputCoordinator(Resolver(),get_bridge,enabled=True,approval_for=lambda _:Approval())
        scope={'contract':mobile.CONTRACT,'owner':'fixture@example.invalid','reader_epoch':'b'*32}
        scope['epoch']=(await coordinator.request('capability',scope))['epoch']
        target=(await coordinator.request('targets',dict(scope,name='FixtureCurie')))['targets'][0]
        preview=await coordinator.request('preview',dict(scope,choice=target['choice']))
        assert preview['question']['body']=='Which report?'
        args=dict(scope,choice=target['choice'],revision=preview['target']['revision'],
                  text='Summary · Detailed' if other=='multiple' else 'Custom answer' if other else 'Summary')
        with pytest.raises(mobile.InputRefused):
            await coordinator.request('prepare',args)
        if other=='lines':
            args['text']='first\nsecond'
            with pytest.raises(mobile.InputRefused,match='input_text_invalid'):
                await coordinator.request('prepare',dict(args,question={'token':token,'choice':2}))
            question['harness']='claude'
        selected=[1,2] if other=='multiple' else 2 if other else 1
        prepared=await coordinator.request('prepare',dict(args,question={'token':token,'choice':selected}))
        commit=dict(scope,intent=prepared['intent'],confirmation=prepared['confirmation'])
        assert (await coordinator.request('commit',commit))['state']=='accepted'
        assert (await coordinator.request('commit',commit))['state']=='accepted'
        assert calls[1:]==[(selected,'first\nsecond' if other=='lines' else 'Custom answer' if other is True else None)]
        coordinator.close()
    asyncio.run(scenario())



@contextlib.asynccontextmanager
async def phone_approval_http(coordinator):
    from aiohttp import ClientSession, web
    from mobile_input import CONTRACT, install_routes
    app = web.Application()
    install_routes(app, coordinator)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, '127.0.0.1', 0)
    await site.start()
    origin = f'http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}'
    headers = {'Origin': origin, 'Content-Type': 'application/json',
               'X-ORRERY-Mobile-Contract': CONTRACT}
    try:
        async with ClientSession() as client:
            async def request(operation, payload, *, status=200):
                async with client.post(f'{origin}/_mobile/terminal/{operation}',
                                       json=payload, headers=headers) as response:
                    reply = await response.json()
                    assert response.status == status, reply
                    return reply
            yield request
    finally:
        await runner.cleanup()


@pytest.mark.parametrize('kind,selected,keys,case', [
    ('command', 1, ['y'], 'confirmed'),
    ('command', 2, ['p'], 'confirmed'),
    ('command', 3, ['Escape'], 'confirmed'),
    ('mcp', 1, ['Enter'], 'confirmed'),
    ('mcp', 2, ['Down', 'Enter'], 'confirmed'),
    ('mcp', 3, ['Down', 'Down', 'Enter'], 'confirmed'),
    ('mcp', 4, ['Down', 'Down', 'Down', 'Enter'], 'confirmed'),
    *((kind, 1, [], case) for kind in ('command', 'mcp')
      for case in ('stale_card', 'changed_after_prepare', 'terminal_only')),
])
def test_mobile_codex_approval_reuses_the_desktop_coordinator(tmp_path, kind, selected, keys, case):
    import mobile_input as mobile
    from reader_approval import ApprovalCoordinator
    from test_reader_approval import COMMAND, MCP

    async def scenario():
        bridge = bridge_fixture(tmp_path)
        screen = COMMAND if kind == 'command' else MCP
        changed = (screen.replace('Read a generated fixture', 'Read a different fixture')
                   if kind == 'command' else screen.replace('message_id: 9', 'message_id: 10'))
        if case == 'terminal_only':
            screen = (screen.replace('/bin/bash ~/fixture/run.sh', '/bin/bash /fixture/' + 'a' * 401)
                      if kind == 'command' else screen.replace('message_id: 9', 'token: "fixture-private-value"'))
        pane = '%3'
        proof = dict(session='FixtureCurie', pane_id=pane, incarnation=bridge._incarnation, height=24)
        writes = []

        class Resolver:
            def read(self, candidate, pane_id, deadline):
                assert candidate is bridge and pane_id == pane
                return proof

        async def capture(*args, **kwargs):
            return SimpleNamespace(lines=screen.splitlines())

        async def capture_approval(pane_id, *, styled=False):
            assert pane_id == pane
            return dict(text=screen, command='codex', identity=proof)

        async def write_approval(pane_id, batch, *, proof=None, authorize=None):
            assert pane_id == pane
            if authorize is not None:
                assert authorize()
            writes.append(batch)

        async def wrong_route(*args, **kwargs):
            pytest.fail('approval reached the ordinary composer')

        async def get_bridge(name):
            return bridge if name == 'FixtureCurie' else None

        bridge.capture_mobile_preview = capture
        bridge.approval_capture_locked = capture_approval
        bridge.approval_keys_locked = write_approval
        bridge.send_confirmed_input = wrong_route
        approval = ApprovalCoordinator(bridge)
        coordinator = mobile.InputCoordinator(Resolver(), get_bridge, enabled=True, approval_for=lambda _: approval)
        async with phone_approval_http(coordinator) as request:
            scope = dict(contract=mobile.CONTRACT, owner='fixture@example.invalid', reader_epoch='b' * 32)
            scope['epoch'] = (await request('capability', scope))['epoch']
            target = (await request('targets', dict(scope, name='FixtureCurie')))['targets'][0]
            preview_request = dict(scope, choice=target['choice'])
            preview = await request('preview', preview_request)
            card = preview['approval']
            assert 'question' not in preview
            if case == 'terminal_only':
                assert card['state'] == 'terminal'
                assert 'choices' not in card and 'token' not in card
                assert 'fixture-private-value' not in json.dumps(preview)
                assert not writes
                return

            assert card['state'] == 'ready' and card['default'] == 1
            assert set(card) == {'state', 'title', 'body', 'reason', 'token', 'choices', 'selected', 'default'}
            body_lines = screen.splitlines()[:4] if kind == 'command' else screen.splitlines()[1:3]
            assert card['body'] == '\n'.join(body_lines)
            from reader_approval import COMMAND_CHOICES, MCP_CHOICES
            choice_labels = list(COMMAND_CHOICES if kind == 'command' else MCP_CHOICES)
            if kind == 'command':
                choice_labels[1] = screen.splitlines()[5].strip()[3:]
            assert [choice['label'] for choice in card['choices']] == choice_labels
            assert preview['target']['name'] == 'FixtureCurie'
            assert preview['target']['pane_label'] == 'Window 0 · pane 0'
            label = choice_labels[selected - 1]
            review = dict(preview_request, revision=preview['target']['revision'], text=label)
            assert await request('prepare', review, status=403) == {'error': 'input_unavailable'}
            review['question'] = dict(token=card['token'], choice=selected)
            assert not writes
            if case == 'stale_card':
                screen = changed
                newer = await request('preview', preview_request)
                assert newer['approval']['token'] != card['token']
                assert await request('prepare', review, status=403) == {'error': 'input_unavailable'}
                assert not writes
                return

            wrong_label = dict(review, text='a choice from another card')
            assert await request('prepare', wrong_label, status=403) == {'error': 'input_unavailable'}
            prepared = await request('prepare', review)
            assert prepared['state'] == 'prepared' and prepared['text'] == label
            assert not writes
            confirm = dict(scope, intent=prepared['intent'], confirmation=prepared['confirmation'])
            if case == 'changed_after_prepare':
                screen = changed
                outcome = 'refused'
            else:
                outcome = 'accepted'
            assert (await request('commit', confirm))['state'] == outcome
            assert (await request('commit', confirm))['state'] == outcome
            assert writes == ([keys] if outcome == 'accepted' else [])
    asyncio.run(scenario())



def test_mobile_startup_confirmation_rechecks_focus_before_enter(tmp_path):
    import mobile_input as mobile
    from reader_approval import ApprovalCoordinator

    async def scenario():
        bridge = bridge_fixture(tmp_path)
        proof = dict(session='FixtureCurie', pane_id='%3', incarnation=bridge._incarnation, height=24)
        writes = []
        from test_reader_approval import BYPASS
        screen = BYPASS

        async def capture(*args, **kwargs):
            return SimpleNamespace(lines=screen.splitlines())

        async def inspect(pane, **kwargs):
            return dict(text=screen, command='claude', identity=proof)

        async def write(pane, batch):
            nonlocal screen
            writes.append(batch)
            if batch == ['Down']:
                screen = screen.replace('❯ No', '  No').replace('   Yes', ' ❯ Yes')

        async def lookup(name):
            return bridge

        bridge.capture_mobile_preview = capture
        bridge.approval_capture_locked = inspect
        bridge.approval_keys_locked = write
        approval = ApprovalCoordinator(bridge)
        coordinator = mobile.InputCoordinator(SimpleNamespace(read=lambda *args: proof), lookup,
                                              enabled=True, approval_for=lambda _: approval)
        async with phone_approval_http(coordinator) as request:
            scope = dict(contract=mobile.CONTRACT, owner='fixture@example.invalid', reader_epoch='b'*32)
            scope['epoch'] = (await request('capability', scope))['epoch']
            target = (await request('targets', dict(scope, name='FixtureCurie')))['targets'][0]
            preview = await request('preview', dict(scope, choice=target['choice']))
            card = preview['question']
            assert 'all responsibility' in card['body']
            assert [row['label'] for row in card['choices']] == ['No, exit', 'Yes, I accept']
            prepared = await request('prepare', dict(scope, choice=target['choice'],
                revision=preview['target']['revision'], text='Yes, I accept',
                question=dict(token=card['token'], choice=2)))
            assert not writes
            commit = dict(scope, intent=prepared['intent'], confirmation=prepared['confirmation'])
            assert (await request('commit', commit))['state'] == 'accepted'
            assert (await request('commit', commit))['state'] == 'accepted'
            assert writes == [['Down'], ['Enter']]
    asyncio.run(scenario())


def test_alternating_agent_catalogs_preserve_both_pane_inputs_and_images(tmp_path):
    pytest.importorskip('PIL')
    import mobile_input as mobile
    from test_mobile_image import picture

    async def scenario():
        names=('FixtureCurie','FixtureNoether')
        roots={name:tmp_path/name for name in names}
        bridges={}
        sent=[]
        now=100.0

        async def capture(*args, **kwargs):
            return SimpleNamespace(lines=['fixture output'])

        def sender(name):
            async def send(pane,text,**options):
                assert pane=='%3' and options['valid']() and options['claim']()
                with options['admission'](time.monotonic()+1):
                    sent.append((name,text))
                return 'accepted'
            return send

        for name,root in roots.items():
            root.mkdir()
            bridge=bridge_fixture(root,name)
            bridge.capture_mobile_preview=capture
            bridge.send_confirmed_input=sender(name)
            bridges[name]=bridge

        class Resolver:
            def read(self,bridge,pane,deadline):
                return dict(session=bridge.config.session,pane_id=pane,incarnation=bridge._incarnation,height=24)

            @contextlib.contextmanager
            def admission(self,row,deadline):
                yield self.read(row['bridge'],row['pane_id'],deadline)

        async def get_bridge(name):
            return bridges.get(name)

        async def image_workspace(row):
            return roots[row['name']]

        coordinator=mobile.InputCoordinator(Resolver(),get_bridge,enabled=True,clock=lambda:now,image_workspace=image_workspace)
        scope=dict(contract=mobile.CONTRACT,owner='fixture@example.invalid',reader_epoch='a'*32,epoch=coordinator.epoch)

        async def select(name):
            catalog=await coordinator.request('targets',dict(scope,name=name))
            return catalog['targets'][0]['choice']

        async def preview(choice):
            return (await coordinator.request('preview',dict(scope,choice=choice)))['target']

        try:
            old_first=await select(names[0])
            await preview(old_first)
            second=await select(names[1])
            await preview(second)
            first=await select(names[0])
            old_first_target=await preview(old_first)
            second_target=await preview(second)
            first_target=await preview(first)
            renewed_second_target=await preview(await select(names[1]))
            assert await preview(second)==second_target
            drafts=[]
            for target in (old_first_target,second_target,first_target,renewed_second_target):
                verified=dict(scope,choice=target['choice'],revision=target['revision'])
                image=await coordinator.request('image',dict(verified,image=picture()))
                assert Path(image['path']).parent==roots[target['name']]/'.orrery-input-images'
                assert Path(image['path']).is_file()
                assert not sent
                text=f"Review [image: '{image['path']}']"
                prepared=await coordinator.request('prepare',dict(verified,text=text))
                drafts.append((target['name'],text,prepared))
            for name,text,prepared in drafts:
                commit=dict(scope,intent=prepared['intent'],confirmation=prepared['confirmation'])
                assert (await coordinator.request('commit',commit))['state']=='accepted'
                assert (await coordinator.request('commit',commit))['state']=='accepted'
            assert sent==[(name,text) for name,text,_ in drafts]
            now+=31
            for choice in (old_first,second,first,renewed_second_target['choice']):
                with pytest.raises(mobile.InputRefused,match='input_choice_unavailable'):
                    await preview(choice)
            assert not coordinator.choices
        finally:
            coordinator.close()

    asyncio.run(scenario())



make_bridge=bridge_fixture

def composer_replies(bridge, monkeypatch, *, pane='%3', preview='', working=()):
    """Respond to control requests with an empty, pasted, or submitted editor."""
    import pane_submission as submission
    from control_server import CommandResult

    monkeypatch.setattr(submission, 'try_lock', lambda view: os.open(os.devnull, os.O_RDONLY))
    monkeypatch.setattr(bridge, '_read_ready', lambda: None)
    draft = ''
    staged = ''

    def reply(data, *, ok=True):
        nonlocal draft, staged, working
        args = shlex.split(data.decode())
        verb = args[0]
        lines = []
        if ok and verb == 'display-message':
            lines = [f'/private/fixture/tmux.sock\t42\t{pane}\t43\t{len(working)}\t0\t{2 + len(draft)}\t1\tcodex']
        elif ok and verb == 'capture-pane':
            lines = ([*working,
                      f'› {draft}', '', 'gpt-fixture default · Context 100% left']
                     if '-e' in args else [preview])
        elif ok and verb == 'load-buffer':
            staged = Path(args[-1]).read_text()
        elif ok and verb == 'paste-buffer':
            draft = staged
        elif ok and verb == 'send-keys' and args[-1] == 'C-m':
            draft = ''
        elif ok and verb == 'send-keys' and args[-1] == 'Escape':
            working = ()
        future = bridge._pending_blocks.popleft()
        if future is not None:
            bridge._bounded_blocks.pop(future, None)
            future.set_result(CommandResult(ok, lines))
    return reply


@pytest.mark.parametrize('case',['accepted','replaced','cancelled','expired','claim_lost','partial','ack_timeout','ack_error'])
def test_confirmed_mobile_submit_holds_admission_only_through_effect_write(tmp_path,monkeypatch,case):
    async def scenario():
        bridge=make_bridge(tmp_path)
        reply=composer_replies(bridge,monkeypatch)
        writes=[]; effects=[]; claimed=[]; held=threading.Event(); valid=[True]; aborted=[]
        paste_written=asyncio.Event()
        @contextlib.contextmanager
        def admission(deadline):
            if case=='replaced':raise RuntimeError('replaced')
            held.set()
            try:
                yield {'session':'FixtureCurie','pane_id':'%3','incarnation':bridge._incarnation}
            finally:held.clear()
        async def writer(payload, *, before_first=None):
            if before_first is not None:
                before_first()
            writes.append(payload)
            verb=shlex.split(payload.decode())[0]
            if verb in {'paste-buffer','send-keys'}:
                assert held.is_set()
                effects.append(payload)
            if verb=='paste-buffer':
                paste_written.set()
                if case=='partial':raise OSError('synthetic partial stream')
                if case in {'accepted','ack_timeout','ack_error'}:return
            reply(payload)
        bridge._write_master=writer
        def abort():
            aborted.append(True)
            bridge.master_fd=None
            bridge._pending_blocks.clear()
        bridge._abort_mobile_stream=abort
        def claim():
            claimed.append(True)
            return case!='claim_lost'
        if case=='cancelled':valid[0]=False
        deadline=time.monotonic()+(-.1 if case=='expired' else .2 if case=='ack_timeout' else 2)
        task=asyncio.create_task(bridge.send_confirmed_input('%3','hello',admission=admission,
            valid=lambda:valid[0],claim=claim,deadline=deadline))
        try:
            if case in {'accepted','ack_error'}:
                await asyncio.wait_for(paste_written.wait(),1)
                for _ in range(100):
                    if not held.is_set():break
                    await asyncio.sleep(.001)
                assert not held.is_set() and not task.done() and bridge._write_lock.locked()
                reply(effects[0],ok=case=='accepted')
            outcome=await task
            assert outcome==('accepted' if case=='accepted' else 'unknown' if case in {'partial','ack_timeout','ack_error'} else 'refused')
            assert not held.is_set() and not bridge._write_lock.locked()
            if case in {'replaced','cancelled','expired'}:assert writes==[]
            if case in {'replaced','cancelled','expired','claim_lost'}:assert effects==[]
            else:assert len(claimed)==1 and effects[0].startswith(b'paste-buffer')
            if case=='accepted':
                assert len(effects)==2 and shlex.split(effects[-1].decode())[-1]=='C-m'
                first=writes.index(effects[0])
                last=writes.index(effects[-1])
                assert any(frame.startswith(b'capture-pane') for frame in writes[first+1:last])
            if case in {'partial','ack_timeout'}:assert aborted==[True] and len(effects)==1
        finally:
            if not task.done():task.cancel();await task
    asyncio.run(scenario())



def test_cancel_while_proof_worker_waits_never_dispatches_later(tmp_path):
    async def scenario():
        bridge=make_bridge(tmp_path)
        assert hasattr(bridge,'send_confirmed_input'), 'finite confirmed-input batch is absent'
        loop = asyncio.get_running_loop()
        ready=asyncio.Event(); release=threading.Event(); closed=threading.Event(); writes=[]
        @contextlib.contextmanager
        def admission(deadline):
            loop.call_soon_threadsafe(ready.set); release.wait(1)
            try: yield {'session':'FixtureCurie','pane_id':'%3','incarnation':bridge._incarnation}
            finally: closed.set()
        async def writer(payload): writes.append(payload)
        bridge._write_master=writer
        task=asyncio.create_task(bridge.send_confirmed_input('%3','hello',admission=admission,
            valid=lambda:True,claim=lambda:True,deadline=time.monotonic()+2))
        await wait_for_stage(ready, task)
        task.cancel(); release.set()
        assert await task=='refused'
        assert closed.is_set() and writes==[] and not bridge._write_lock.locked()
    asyncio.run(scenario())


@pytest.mark.parametrize('case',['valid','origin_missing','origin_other','origin_duplicate','host_other',
    'contract_missing','method_override','duplicate_field','wrong_method','encoded_path'])
def test_finite_loopback_http_adapter_refuses_before_coordinator(case):
    import json
    import mobile_input as mobile
    from aiohttp import ClientSession,web
    from yarl import URL
    assert hasattr(mobile,'install_routes'), 'finite loopback HTTP adapter is absent'
    async def scenario():
        calls=[]
        class Coordinator:
            async def request(self,operation,payload):
                calls.append((operation,payload))
                return dict(contract=mobile.CONTRACT,enabled=False)
        app=web.Application(); mobile.install_routes(app,Coordinator())
        runner=web.AppRunner(app,access_log=None); await runner.setup()
        site=web.TCPSite(runner,'127.0.0.1',0); await site.start()
        port=site._server.sockets[0].getsockname()[1]
        try:
            headers=[('Origin',f'http://127.0.0.1:{port}'),('X-ORRERY-Mobile-Contract',mobile.CONTRACT),
                     ('Content-Type','application/json')]
            if case=='origin_missing': headers=[h for h in headers if h[0]!='Origin']
            elif case=='origin_other': headers[0]=('Origin','https://other.example.invalid')
            elif case=='origin_duplicate': headers.append(headers[0])
            elif case=='host_other': headers.append(('Host','other.example.invalid'))
            elif case=='contract_missing': headers=[h for h in headers if h[0]!='X-ORRERY-Mobile-Contract']
            elif case=='method_override': headers.append(('X-HTTP-Method-Override','POST'))
            body=json.dumps({'contract':mobile.CONTRACT,'owner':'fixture@example.invalid','reader_epoch':'a'*32}).encode()
            if case=='duplicate_field': body=b'{"contract":"a","contract":"b"}'
            path='/_mobile/terminal/capability' if case!='encoded_path' else '/_mobile/terminal/%63apability'
            async with ClientSession() as client:
                async with client.request('GET' if case=='wrong_method' else 'POST',URL(f'http://127.0.0.1:{port}'+path,encoded=True),
                                          data=body,headers=headers) as response:
                    assert response.status==(200 if case=='valid' else 400 if case=='duplicate_field' else 403)
                    assert response.headers['Cache-Control']=='no-store'
                    await response.read()
            assert len(calls)==(1 if case=='valid' else 0)
        finally: await runner.cleanup()
    asyncio.run(scenario())


@pytest.mark.parametrize('text',['\r','a\nb','a\tb','a\x00b','a\x1bb','a\x85b','a\u2028b','a\u202eb','x'*4097,'é'*2049,'\ud800'])
def test_invalid_text_has_no_repair_or_truncation(text):
    import mobile_input as mobile
    with pytest.raises(mobile.InputRefused): mobile.validate_text(text)

def test_exact_utf8_and_escaped_envelope_limits_are_distinct():
    import json
    import mobile_input as mobile
    text='é'*2048
    assert mobile.validate_text(text)==text.encode('utf-8')
    data=json.dumps(dict(contract=mobile.CONTRACT,owner='fixture@example.invalid',reader_epoch='a'*32,
        epoch='b'*32,name='FixtureCurie',revision='c'*64,text=text)).encode()
    assert 4096<len(data)<=mobile.MAX_JSON_BYTES
    assert mobile.decode_json(data)['text']==text

@pytest.mark.parametrize('failure',['cancel','write_error','deadline','zero_write'])
def test_partial_real_control_sink_is_quarantined_without_compensation(tmp_path,monkeypatch,failure):
    async def scenario():
        bridge=make_bridge(tmp_path);read_fd,write_fd=os.pipe();bridge.master_fd=write_fd
        reply=composer_replies(bridge,monkeypatch)
        closed=[];bridge._schedule_closed=lambda:closed.append(True)
        held=threading.Event();observed=[]
        @contextlib.contextmanager
        def admission(deadline):
            held.set()
            try:yield {'session':'FixtureCurie','pane_id':'%3','incarnation':bridge._incarnation}
            finally:held.clear()
        original=bridge._write_master
        if failure=='zero_write':
            real_write=os.write
            def zero(fd,data):return 0 if fd==write_fd else real_write(fd,data)
            monkeypatch.setattr(os,'write',zero)

        async def writer(data):
            if not data.startswith(b'paste-buffer'):
                reply(data)
                return
            assert held.is_set()
            observed.append(data)
            await original(data[:12])
            if failure=='cancel':raise asyncio.CancelledError
            if failure=='write_error':raise OSError('fixture-write-error')
            await asyncio.sleep(1)
        bridge._write_master=writer
        try:
            outcome=await bridge.send_confirmed_input('%3','hello',admission=admission,
                valid=lambda:True,claim=lambda:True,deadline=time.monotonic()+.2)
            assert outcome=='unknown' and not held.is_set() and not bridge._write_lock.locked()
            assert bridge.master_fd is None and closed==[True] and not bridge._pending_blocks
            assert os.read(read_fd,4096)==(b'' if failure=='zero_write' else observed[0][:12])
            with pytest.raises(OSError):os.fstat(write_fd)
        finally:
            os.close(read_fd)
            if bridge.master_fd is not None:os.close(bridge.master_fd)
    asyncio.run(scenario())



@pytest.mark.parametrize('reason',['cancelled','target_changed','draft_changed'])
def test_mobile_paste_does_not_enter_after_confirmation_is_lost(tmp_path,monkeypatch,reason):
    async def scenario():
        from control_server import CommandResult

        bridge=make_bridge(tmp_path);writes=[];valid=[True];changed=False
        reply=composer_replies(bridge,monkeypatch)
        @contextlib.contextmanager
        def admission(deadline):
            if changed and reason=='target_changed':raise RuntimeError('replaced')
            yield {'session':'FixtureCurie','pane_id':'%3','incarnation':bridge._incarnation}
        async def writer(data):
            nonlocal changed
            writes.append(data)
            if changed and reason=='draft_changed' and data.startswith(b'capture-pane'):
                future=bridge._pending_blocks.popleft()
                bridge._bounded_blocks.pop(future)
                future.set_result(CommandResult(True,['› someone else typed here']))
                return
            reply(data)
            if data.startswith(b'paste-buffer'):
                changed=True
                if reason=='cancelled':valid[0]=False
        bridge._write_master=writer
        assert await bridge.send_confirmed_input('%3','hello',admission=admission,
            valid=lambda:valid[0],claim=lambda:True,deadline=time.monotonic()+.5)=='unknown'
        assert changed and not any(data.startswith(b'send-keys') for data in writes)
        assert not bridge._pending_blocks and bridge.master_fd==99 and not bridge._write_lock.locked()
    asyncio.run(scenario())



@pytest.mark.parametrize('reason',['cancel','disable','expire'])
def test_input_invalidated_while_pc_owns_write_lock_never_reaches_admission(tmp_path,reason):
    async def scenario():
        bridge=make_bridge(tmp_path);writes=[];proof_calls=[];valid=[True]
        @contextlib.contextmanager
        def admission(deadline):
            proof_calls.append(True)
            yield {'session':'FixtureCurie','pane_id':'%3','incarnation':bridge._incarnation}
        async def writer(data):writes.append(data)
        bridge._write_master=writer
        await bridge._write_lock.acquire()  # An existing PC intent owns it.
        task=asyncio.create_task(bridge.send_confirmed_input('%3','hello',admission=admission,
            valid=lambda:valid[0],claim=lambda:True,deadline=time.monotonic()+(.03 if reason=='expire' else 1)))
        await asyncio.sleep(0)
        if reason=='cancel':task.cancel()
        elif reason=='disable':valid[0]=False
        if reason=='expire':await asyncio.sleep(.05)
        bridge._write_lock.release()
        assert await task=='refused'
        assert writes==proof_calls==[] and not bridge._write_lock.locked()
    asyncio.run(scenario())


def test_pc_input_cannot_interleave_between_mobile_paste_and_enter(tmp_path,monkeypatch):
    import control_server
    async def scenario():
        bridge=make_bridge(tmp_path);writes=[];pc_task=[];held=threading.Event()
        reply=composer_replies(bridge,monkeypatch)
        @contextlib.contextmanager
        def admission(deadline):
            held.set()
            try:yield {'session':'FixtureCurie','pane_id':'%3','incarnation':bridge._incarnation}
            finally:held.clear()
        monkeypatch.setattr(control_server,'admit_command',lambda *args,**kwargs:None)
        async def writer(data, *, before_first=None):
            if before_first is not None:
                before_first()
            if data.startswith(b'paste-buffer'):
                assert held.is_set()
                writes.append('paste')
                pc_task.append(asyncio.create_task(bridge.send_input('%3','PC')))
            elif data.endswith(b'C-m\n'):
                assert held.is_set()
                writes.append('Enter')
            elif b'50 43' in data:
                assert not held.is_set()
                writes.append('PC')
            reply(data)
        bridge._write_master=writer
        assert await bridge.send_confirmed_input('%3','mobile',admission=admission,
            valid=lambda:True,claim=lambda:True,deadline=time.monotonic()+2)=='accepted'
        await pc_task[0]
        assert writes==['paste','Enter','PC']
        assert not bridge._pending_blocks and not bridge._write_lock.locked()
    asyncio.run(scenario())



@pytest.mark.parametrize('case',['valid','helper_missing','wrong_uid','process_unknown','boot_changed','socket_changed','session_changed','bridge_changed'])
def test_real_shared_pane_selector_and_kernel_identity_fail_closed(tmp_path,case):
    import runpy
    import mobile_input as mobile
    from test_runtime_target import telemetry_root
    telemetry=telemetry_root()
    shared=runpy.run_path(str(telemetry/'bin/lib/runtime_tmux.py'))
    bridge=bridge_fixture(tmp_path);calls=[];observed={}
    class Transport:
        path=tmp_path/'fixture.sock'
        def public(self):return {'transport':'legacy-default','socket_path':str(self.path),'argv':['fixture-tmux','-S',str(self.path)],'server_pid':44}
        def command(self,*args,**kwargs):
            calls.append(args)
            assert args[:4]==('display-message','-p','-t','%3')
            if case=='bridge_changed' and len(calls)==3:bridge._incarnation='changed'
            session='WrongSession' if case=='session_changed' else 'FixtureCurie'
            return SimpleNamespace(returncode=0,stdout=f'$2\t{session}\t%3\t55\n')
    transport=Transport();original=shared['legacy_admission']
    def admitted(*args,**kwargs):
        # Exercise the real exclusive-selector contract and membership re-read.
        assert kwargs.get('session') is None and kwargs.get('pane')=='%3'
        return original(*args,**kwargs,api={'process_start':lambda *a,**kw:'fixture-start'})
    socket_checks=[]
    def socket_identity(path):
        socket_checks.append(path)
        return (1,2+int(case=='socket_changed' and len(socket_checks)>1),os.getuid())
    shared['legacy_admission']=admitted;shared['validate_socket']=socket_identity
    boundary=SimpleNamespace(shared=None if case=='helper_missing' else shared,transport=transport,home=tmp_path,pin=transport.public())
    class Observer:
        def process(self,pid):
            observed[pid]=observed.get(pid,0)+1
            if case=='process_unknown':return None
            return {'pid':pid,'ppid':1,'uid':os.getuid()+int(case=='wrong_uid'),'comm':'fixture',
                    'birth':'fixture:boot:'+str(observed[pid] if case=='boot_changed' else 1)}
    resolver=mobile.PaneResolver(boundary,Observer())
    if case=='valid':
        proof=resolver.read(bridge,'%3',time.monotonic()+1)
        assert proof['pane_id']=='%3' and proof['session_id']=='$2' and proof['height']==24
        assert len(calls)==4 and observed=={44:2,55:2}
    else:
        with pytest.raises(Exception):resolver.read(bridge,'%3',time.monotonic()+1)
        if case=='helper_missing':assert not calls and not observed


def test_bounded_parser_drops_one_overlong_line_before_newline_without_moving_ack(tmp_path,monkeypatch):
    async def scenario():
        bridge=bridge_fixture(tmp_path);future=asyncio.get_running_loop().create_future()
        bridge._pending_blocks.append(future);bridge._bounded_blocks[future]=65536
        chunks=deque([b'%begin 1 2 0\n']+[b'x'*8192]*10+[b'\n%end 1 2 0\n'])
        def read(fd,amount):
            if chunks:return chunks.popleft()
            raise BlockingIOError
        monkeypatch.setattr(os,'read',read)
        bridge._read_ready()
        assert not future.done()
        bridge._read_ready()
        result=await asyncio.wait_for(future, timeout=1)
        assert result.ok and result.overflow and result.lines==[]
        assert bridge._buffer==b'' and not bridge._pending_blocks and not bridge._bounded_blocks
    asyncio.run(scenario())



@pytest.mark.parametrize('case',['cancel','expiry','wrong_scope','wrong_confirmation','disable','revision','rate','capacity','retention'])
def test_pane_confirmation_boundaries_and_memory_limits(tmp_path,case):
    import mobile_input as mobile
    async def scenario():
        bridge=bridge_fixture(tmp_path);clock=[100.0];sent=[]
        class Resolver:
            def read(self,b,p,deadline):return {'session':'FixtureCurie','pane_id':'%3','incarnation':bridge._incarnation,'height':24}
            @contextlib.contextmanager
            def admission(self,row,deadline):yield self.read(bridge,'%3',deadline)
        async def capture(*args,**kw):return SimpleNamespace(lines=['fixture only'])
        bridge.capture_mobile_preview=capture
        async def send(p,text,**kw):
            if not kw['valid']() or not kw['claim']():return 'refused'
            sent.append(text);return 'accepted'
        bridge.send_confirmed_input=send
        async def get_bridge(name):return bridge
        coordinator=mobile.InputCoordinator(Resolver(),get_bridge,enabled=True,clock=lambda:clock[0])
        base=dict(contract=mobile.CONTRACT,owner='fixture@example.invalid',reader_epoch='b'*32,epoch=coordinator.epoch)
        listed=await coordinator.request('targets',dict(base,name='FixtureCurie'));choice=listed['targets'][0]['choice']
        preview=await coordinator.request('preview',dict(base,choice=choice))
        async def prepare():return await coordinator.request('prepare',dict(base,choice=choice,revision=preview['target']['revision'],text='hello'))
        async def commit(row,**overrides):return await coordinator.request('commit',dict(base,intent=row['intent'],confirmation=row['confirmation'],**overrides))
        try:
            if case=='rate':
                outcomes=[(await commit(await prepare()))['state'] for _ in range(7)]
                assert outcomes==['accepted']*6+['refused'] and len(sent)==6
                return
            if case=='capacity':
                rows=[await prepare() for _ in range(16)]
                with pytest.raises(mobile.InputRefused):await prepare()
                coordinator.close()
                assert all(r['text'] is None and r['descriptor'] is None for r in coordinator.intents.values())
                return
            if case=='revision':
                with pytest.raises(mobile.InputRefused):await coordinator.request('prepare',dict(base,choice=choice,revision='f'*64,text='hello'))
                return
            row=await prepare()
            if case=='cancel':await coordinator.request('cancel',dict(base,intent=row['intent']))
            elif case=='expiry':clock[0]+=31
            elif case=='disable':coordinator.enabled=False
            elif case=='wrong_scope':
                with pytest.raises(mobile.InputRefused):await commit(row,reader_epoch='c'*32)
                assert not sent;return
            elif case=='wrong_confirmation':
                value=dict(base,intent=row['intent'],confirmation='c'*64)
                with pytest.raises(mobile.InputRefused):await coordinator.request('commit',value)
                assert not sent;return
            if case=='retention':
                assert (await commit(row))['state']=='accepted';clock[0]+=601
                await coordinator.request('capability',{k:v for k,v in base.items() if k!='epoch'})
                assert not coordinator.intents and not coordinator.choices and not coordinator.rates
                return
            assert (await commit(row))['state']=={'cancel':'cancelled','expiry':'expired','disable':'refused'}[case]
            assert not sent and coordinator.intents[row['intent']]['text'] is None
        finally:coordinator.close()
    asyncio.run(scenario())



def test_unterminated_capture_quarantines_private_stream_and_rejects_next_command(tmp_path,monkeypatch):
    import control_server
    async def scenario():
        bridge=bridge_fixture(tmp_path);read_fd,write_fd=os.pipe();bridge.master_fd=write_fd;closed=[]
        bridge._schedule_closed=lambda:closed.append(True)
        monkeypatch.setattr(control_server,'admit_command',lambda *a,**kw:None)
        try:
            with pytest.raises(Exception):await bridge.capture_mobile_preview('%3',24,deadline=time.monotonic()+.04)
            assert closed==[True] and bridge.master_fd is None and not bridge._pending_blocks and not bridge._bounded_blocks
            data=os.read(read_fd,4096);assert b'capture-pane' in data
            with pytest.raises(RuntimeError):await bridge.send_command(['display-message','-p','literal'])
            assert os.read(read_fd,4096)==b''
        finally:
            os.close(read_fd)
            if bridge.master_fd is not None:os.close(bridge.master_fd)
    asyncio.run(scenario())



@pytest.mark.parametrize('source,expected',[('hello\x1b]secret\x1bXhidden\x07world','helloworld'),('hello\x1b]unterminated\nprivate','hello'),('a\x1b(0b','ab'),('a\x9b31mb\x9b0mc','abc'),('a\x90hidden\x9cb','ab')])
def test_preview_strips_complete_and_unterminated_controls(source,expected):
    import mobile_input as mobile
    text,truncated,removed=mobile.terminal_text([source])
    assert text==expected and removed and not truncated


@pytest.mark.parametrize('case',['valid','sysctl_refused','short_uuid','bad_uuid','short_proc','wrong_pid','bad_usec','stopped'])
def test_kernel_birth_abi_with_injected_native_calls_only(monkeypatch,case):
    import ctypes as c
    import mobile_input as mobile
    calls=[];boot=b'12345678-1234-1234-1234-123456789abc'
    class Function:
        def __init__(self,fn):self.fn=fn;self.argtypes=None;self.restype=None
        def __call__(self,*args):return self.fn(*args)
    def sysctl(name,buffer,size,old,new):
        calls.append('sysctl');assert name==b'kern.bootsessionuuid'
        if case=='sysctl_refused':return -1
        value=b'not-a-uuid' if case=='bad_uuid' else boot
        c.memmove(buffer,value+b'\0',len(value)+1);size._obj.value=36 if case=='short_uuid' else 37;return 0
    def proc(pid,flavor,arg,buffer,size):
        calls.append('proc');info=buffer._obj
        assert flavor==3 and arg==0 and size==136 and type(info).sec.offset==120 and type(info).usec.offset==128
        info.pid=pid+int(case=='wrong_pid');info.ppid=1;info.uid=os.getuid();info.status=4 if case=='stopped' else 2
        info.sec=123;info.usec=1000000 if case=='bad_usec' else 456;info.comm=b'fixture'
        return size-1 if case=='short_proc' else size
    system=SimpleNamespace(sysctlbyname=Function(sysctl));library=SimpleNamespace(proc_pidinfo=Function(proc))
    def load(path,**kwargs):
        assert kwargs=={'use_errno':True}
        if path=='/usr/lib/libSystem.B.dylib':return system
        assert path=='/usr/lib/libproc.dylib';return library
    monkeypatch.setattr(c,'CDLL',load)
    monkeypatch.setattr(mobile.sys,'platform','darwin')
    result=mobile.OSObserver().process(9876)
    if case=='valid':
        assert result['pid']==9876 and result['birth']=='darwin:'+boot.decode()+':123:456'
        assert system.sysctlbyname.restype is c.c_int and library.proc_pidinfo.restype is c.c_int
    else:assert result is None
    if case in {'sysctl_refused','short_uuid','bad_uuid'}:assert calls==['sysctl']


@pytest.mark.parametrize('case',[
    'pidpath_ok',
    'pidpath_ok_bad_utf8_name',
    'enoent_default',
    'enoent_unlinked_agy',
    'enoent_unlinked_agy_empty_name',
    'enoent_unlinked_agy_bad_name',
    'enoent_unlinked_agy_bad_utf8_name',
    'enoent_unlinked_non_agy',
    'eperm',
    'esrch',
    'no_errno',
])
def test_darwin_terminal_executable_handles_enoent_and_fails_closed(monkeypatch,case):
    import ctypes as c
    import errno
    import mobile_input as mobile

    boot=b'12345678-1234-1234-1234-123456789abc'
    calls=[]
    allow_unlinked=case!='enoent_default'
    comm=b'vim' if case=='enoent_unlinked_non_agy' else b'agy'
    name=(b'\xe3\x81' if case in {'pidpath_ok_bad_utf8_name','enoent_unlinked_agy_bad_utf8_name'}
          else b'' if case=='enoent_unlinked_agy_empty_name'
          else b'vim' if case in {'enoent_unlinked_agy_bad_name','enoent_unlinked_non_agy'}
          else b'agy')

    class Function:
        def __init__(self,fn):self.fn=fn;self.argtypes=None;self.restype=None
        def __call__(self,*args):return self.fn(*args)

    def sysctlbyname(name,buffer,size,old,new):
        assert name==b'kern.bootsessionuuid'
        c.memmove(buffer,boot+b'\0',len(boot)+1);size._obj.value=37;return 0

    def proc_pidinfo(pid,flavor,arg,buffer,size):
        info=buffer._obj
        info.pid=pid;info.ppid=1;info.uid=os.getuid();info.status=2
        info.pgid=9800;info.tdev=42;info.tpgid=9800;info.sec=123;info.usec=456
        info.comm=comm;info.name=name
        return size

    def proc_pidpath(pid,buffer,size):
        calls.append('proc_pidpath')
        if case in {'pidpath_ok','pidpath_ok_bad_utf8_name'}:
            c.memmove(buffer,b'/opt/bin/agy\0',13);return 12
        if case=='eperm':c.set_errno(errno.EPERM);return 0
        if case=='esrch':c.set_errno(errno.ESRCH);return 0
        if case=='no_errno':c.set_errno(0);return 0
        c.set_errno(errno.ENOENT);return 0

    system=SimpleNamespace(sysctlbyname=Function(sysctlbyname))
    library=SimpleNamespace(proc_pidinfo=Function(proc_pidinfo),proc_pidpath=Function(proc_pidpath))
    def load(path,**kwargs):
        assert kwargs=={'use_errno':True}
        return system if path=='/usr/lib/libSystem.B.dylib' else library

    monkeypatch.setattr(c,'CDLL',load)
    monkeypatch.setattr(mobile.sys,'platform','darwin')
    result=mobile.OSObserver().process(9876,terminal=True,allow_unlinked_agy=allow_unlinked)
    assert calls==['proc_pidpath']
    if case in {'pidpath_ok','pidpath_ok_bad_utf8_name','enoent_unlinked_agy','enoent_unlinked_agy_empty_name'}:
        expected='/opt/bin/agy' if case.startswith('pidpath_ok') else ''
        assert result is not None
        assert result['executable']==expected and 'name' not in result
        assert result['comm']=='agy'
        assert result['group']==9800 and result['tty']==42 and result['foreground']==9800
    else:
        assert result is None


def test_preview_single_inflight_and_expired_choice_never_prepares(tmp_path):
    import mobile_input as mobile
    async def scenario():
        loop = asyncio.get_running_loop()
        bridge=bridge_fixture(tmp_path);entered=asyncio.Event();release=threading.Event();clock=[100.0]
        class Resolver:
            def read(self,b,p,deadline):
                loop.call_soon_threadsafe(entered.set);release.wait(1)
                return {'session':'FixtureCurie','pane_id':'%3','incarnation':bridge._incarnation,'height':24}
        async def capture(*a,**kw):return SimpleNamespace(lines=['fixture'])
        bridge.capture_mobile_preview=capture
        async def get_bridge(name):return bridge
        coordinator=mobile.InputCoordinator(Resolver(),get_bridge,enabled=True,clock=lambda:clock[0])
        base=dict(contract=mobile.CONTRACT,owner='fixture@example.invalid',reader_epoch='b'*32,epoch=coordinator.epoch)
        listed=await coordinator.request('targets',dict(base,name='FixtureCurie'));choice=listed['targets'][0]['choice']
        task=asyncio.create_task(coordinator.request('preview',dict(base,choice=choice)))
        await wait_for_stage(entered, task)
        with pytest.raises(mobile.InputRefused,match='preview_busy'):await coordinator.request('preview',dict(base,choice=choice))
        clock[0]+=31;release.set()
        with pytest.raises(mobile.InputRefused):await task
        assert not coordinator.previews and not coordinator.intents
        coordinator.close()
    asyncio.run(scenario())



def test_catalog_size_is_serialized_and_no_more_than_128_handles(tmp_path):
    import mobile_input as mobile
    async def scenario():
        bridge=bridge_fixture(tmp_path);bridge.panes={f'%{i}':PaneInfo(f'%{i}','@1','$2','0',str(i),80,24,True,'Fixture','fixture') for i in range(200)}
        async def get_bridge(name):return bridge
        coordinator=mobile.InputCoordinator(None,get_bridge,enabled=True)
        base=dict(contract=mobile.CONTRACT,owner='fixture@example.invalid',reader_epoch='b'*32,epoch=coordinator.epoch)
        result=await coordinator.request('targets',dict(base,name='FixtureCurie'))
        assert result['truncated'] is True and 1<=len(result['targets'])<=128
        assert (await coordinator.request('targets',dict(base,name='FixtureCurie')))==result
        assert len(mobile.encode_json(result))<=16384 and len(coordinator.choices)==len(result['targets'])
        coordinator.close();assert not coordinator.choices
    asyncio.run(scenario())



@pytest.mark.parametrize('enabled',[False,True])
def test_real_create_app_routes_existing_manager_only_without_starting_recorders(tmp_path,monkeypatch,enabled):
    import json
    import orrery_backend as ob
    import mobile_input as mobile
    from aiohttp import ClientSession,web
    class Boundary:
        shared=None;transport=None;home=tmp_path
    monkeypatch.setattr(ob,'LegacyTargetBoundary',Boundary)
    async def scenario():
        bridge=bridge_fixture(tmp_path)
        app=ob.create_app(Boundary(),mobile_input_enabled=enabled)
        # Product startup would attach to tmux. This HTTP fixture intentionally
        # supplies the already-managed state and never starts those resources.
        app.cleanup_ctx.clear();app[ob.BRIDGE_MANAGER_KEY]=SimpleNamespace(states={'FixtureCurie':SimpleNamespace(bridge=bridge)})
        runner=web.AppRunner(app,access_log=None);await runner.setup();site=web.TCPSite(runner,'127.0.0.1',0);await site.start();port=site._server.sockets[0].getsockname()[1]
        try:
            headers={'Origin':f'http://127.0.0.1:{port}','Content-Type':'application/json','X-ORRERY-Mobile-Contract':mobile.CONTRACT}
            payload=dict(contract=mobile.CONTRACT,owner='fixture@example.invalid',reader_epoch='a'*32)
            async with ClientSession() as client:
                async with client.post(f'http://127.0.0.1:{port}/_mobile/terminal/capability',data=json.dumps(payload),headers=headers) as response:
                    assert response.status==200;cap=await response.json();assert cap['enabled'] is enabled and cap['api']==31
                payload.update(epoch=cap['epoch'],name='FixtureCurie')
                async with client.post(f'http://127.0.0.1:{port}/_mobile/terminal/targets',data=json.dumps(payload),headers=headers) as response:
                    assert response.status==(200 if enabled else 403)
                    if enabled:assert (await response.json())['targets'][0]['name']=='FixtureCurie'
                payload['name']='UnknownAlias'
                async with client.post(f'http://127.0.0.1:{port}/_mobile/terminal/targets',data=json.dumps(payload),headers=headers) as response:assert response.status==403
        finally:await runner.cleanup()
    asyncio.run(scenario())



def test_speed_control_is_announced_only_to_a_relay_that_asks(tmp_path,monkeypatch):
    import json
    import orrery_backend as ob
    import mobile_input as mobile
    from aiohttp import ClientSession,web
    class Boundary:
        shared=None;transport=None;home=tmp_path
    monkeypatch.setattr(ob,'LegacyTargetBoundary',Boundary)
    async def scenario():
        app=ob.create_app(Boundary(),mobile_input_enabled=True)
        app.cleanup_ctx.clear();app[ob.BRIDGE_MANAGER_KEY]=SimpleNamespace(states={})
        runner=web.AppRunner(app,access_log=None);await runner.setup();site=web.TCPSite(runner,'127.0.0.1',0);await site.start();port=site._server.sockets[0].getsockname()[1]
        url=f'http://127.0.0.1:{port}/_mobile/terminal/capability'
        headers={'Origin':f'http://127.0.0.1:{port}','Content-Type':'application/json','X-ORRERY-Mobile-Contract':mobile.CONTRACT}
        payload=json.dumps(dict(contract=mobile.CONTRACT,owner='fixture@example.invalid',reader_epoch='a'*32))
        controls={'X-ORRERY-Mobile-Session-Controls':'1'};speed={'X-ORRERY-Mobile-Session-Speed':'1'}
        try:
            async with ClientSession() as client:
                async def capability(extra):
                    async with client.post(url,data=payload,headers={**headers,**extra}) as response:
                        return response.status,await response.json()
                status,value=await capability(controls)
                assert status==200 and value['session_controls'] is True and 'session_speed' not in value
                status,value=await capability({**controls,**speed})
                assert status==200 and value['session_speed'] is True
                assert (await capability(speed))[0]==403
        finally:await runner.cleanup()
    asyncio.run(scenario())


def test_mobile_attachment_matches_compact_ref_to_roster(tmp_path, monkeypatch):
    import mobile_input
    import orrery_backend as ob

    class Boundary:
        shared = transport = None
        home = tmp_path

    row = dict(mail_instance_id="01234567-89ab-cdef-0123-456789abcdef", mail_agent_id=17)
    ref = dict(row, mail_instance_id=row["mail_instance_id"].replace("-", ""))
    reader = SimpleNamespace(provider="claude", cwd=str(tmp_path), assert_identity=lambda: None)
    async def bound(*args):
        return row
    async def command(*args, **kwargs):
        return SimpleNamespace(ok=True, overflow=False, lines=[str(tmp_path)])

    monkeypatch.setattr(ob, "LegacyTargetBoundary", Boundary)
    monkeypatch.setattr(ob, "conversation_bound_row", bound)
    monkeypatch.setattr(ob, "open_reader", lambda _: contextlib.nullcontext(reader))
    captured = []
    monkeypatch.setattr(mobile_input, "install_routes", lambda app, c: captured.append(c) or c)
    async def run():
        ob.create_app(Boundary(), mobile_input_enabled=True)
        choice = dict(name="FixtureAgent", pane_id="%3", bridge=SimpleNamespace(send_command=command), ref=ref)
        workspace = captured[0].image_workspace
        assert await workspace(choice) == tmp_path
        assert await workspace(dict(choice, ref=dict(ref, mail_agent_id=18))) is None
        assert await workspace(dict(choice, ref=dict(ref, mail_instance_id="f"*32))) is None
        row.clear()
        assert await workspace(choice) == tmp_path
    asyncio.run(run())


@pytest.mark.parametrize('expanded', [False, True])
@pytest.mark.parametrize('kind', ['japanese', 'quotes'])
def test_http_preview_negotiates_capacity_and_stays_within_json_budget(tmp_path, expanded, kind):
    import mobile_input as mobile
    from aiohttp import ClientSession, web
    async def scenario():
        bridge=bridge_fixture(tmp_path); captures=[]
        class Resolver:
            def read(self,b,p,deadline): return {'height':24, 'pane_id':p}
        async def get_bridge(name): return bridge
        async def capture(pane,height,**kw):
            captures.append(kw.get('max_lines',40))
            line='界'*33 if kind=='japanese' else '"'*102
            return SimpleNamespace(lines=[line]*120)
        bridge.capture_mobile_preview=capture
        coordinator=mobile.InputCoordinator(Resolver(),get_bridge,enabled=True)
        app=web.Application(); mobile.install_routes(app,coordinator)
        runner=web.AppRunner(app,access_log=None); await runner.setup()
        site=web.TCPSite(runner,'127.0.0.1',0); await site.start()
        port=site._server.sockets[0].getsockname()[1]
        scope=dict(contract=mobile.CONTRACT,owner='owner@example.test',reader_epoch='a'*32)
        headers={'Origin':f'http://127.0.0.1:{port}', 'X-ORRERY-Mobile-Contract':mobile.CONTRACT, 'Content-Type':'application/json'}
        async def post(client,op,**fields):
            async with client.post(f'http://127.0.0.1:{port}/_mobile/terminal/'+op,data=json.dumps(dict(scope,**fields)),headers={**headers,**({'X-ORRERY-Mobile-Preview':'120/12288'} if expanded and op=='preview' else {})}) as response:
                data=await response.read(); assert response.status==200; assert len(data)<=16384
                return json.loads(data)
        try:
            async with ClientSession() as client:
                scope['epoch']=(await post(client,'capability'))['epoch']
                choice=(await post(client,'targets',name='FixtureCurie'))['targets'][0]['choice']
                value=await post(client,'preview',choice=choice)
                assert (value['max_lines'],value['max_bytes'])==((120,12288) if expanded else (40,6144))
                assert captures==[120 if expanded else 40]
                assert len(value['text'].splitlines())>(40 if expanded else 0)
                if expanded and kind=='japanese': assert len(value['text'].splitlines())==120
                if expanded and kind=='quotes': assert value['truncated'] is True
        finally: await runner.cleanup()
    asyncio.run(scenario())



@pytest.mark.parametrize('change_on_refresh', [False, True])
def test_permission_preview_and_commit_use_the_question_answer_path(tmp_path, change_on_refresh):
    import mobile_input as mobile

    async def scenario():
        bridge = bridge_fixture(tmp_path)
        facts = {'version': 1}
        sent = []
        inspecting = asyncio.Event()
        resume_inspection = asyncio.Event()

        class Resolver:
            def read(self, b, p, deadline):
                return {'session': 'FixtureCurie', 'pane_id': '%3',
                        'incarnation': bridge._incarnation, 'version': facts['version'], 'height': 24}

            @contextlib.contextmanager
            def admission(self, row, deadline):
                yield row['proof']

        class Permission:
            state = 'ready'
            pause = False
            token = 'a' * 32

            async def inspect(self, *_):
                if self.pause:
                    inspecting.set()
                    await resume_inspection.wait()
                return dict(state=self.state, kind='permission', token=self.token,
                            title='Bash command', body='echo approved', reason='hook reason',
                            choices=[dict(id=1, label='Yes'), dict(id=2, label='No')],
                            selected=1, default=1, message='')

            async def answer(self, pane, owner, token, choice, operation, *, text=None, **kwargs):
                sent.append((choice, text))
                return {'state': 'sent'}

        async def capture(*a, **kw):
            return SimpleNamespace(lines=['Do you want to proceed?', ' ❯ 1. Yes', '   2. No'])
        async def get_bridge(name): return bridge if name == 'FixtureCurie' else None
        bridge.capture_mobile_preview = capture
        permission = Permission()
        coordinator = mobile.InputCoordinator(Resolver(), get_bridge, enabled=True,
                                              approval_for=lambda _: permission)
        scope = {'contract': mobile.CONTRACT, 'owner': 'fixture@example.invalid', 'reader_epoch': 'b' * 32}
        scope['epoch'] = (await coordinator.request('capability', scope))['epoch']
        target = (await coordinator.request('targets', dict(scope, name='FixtureCurie')))['targets'][0]
        preview = await coordinator.request('preview', dict(scope, choice=target['choice']))
        assert preview['approval']['state'] == 'ready'
        assert preview['approval']['body'] == 'echo approved' and preview['approval']['reason'] == 'hook reason'
        assert 'question' not in preview
        review = dict(
            scope, choice=target['choice'], revision=preview['target']['revision'], text='Yes',
            question={'token': preview['approval']['token'], 'choice': 1})
        permission.pause = True
        refresh = asyncio.create_task(coordinator.request('preview', dict(scope, choice=target['choice'])))
        await asyncio.wait_for(inspecting.wait(), 1)
        prepare_read = asyncio.Event()
        read = coordinator._read

        async def observe_read(*args):
            proof = await read(*args)
            prepare_read.set()
            return proof

        coordinator._read = observe_read
        preparation = asyncio.create_task(coordinator.request('prepare', review))
        await asyncio.wait_for(prepare_read.wait(), 1)
        if change_on_refresh:
            permission.token = 'b' * 32
        resume_inspection.set()
        refreshed = await refresh
        if change_on_refresh:
            with pytest.raises(mobile.InputRefused, match='input_target_changed'):
                await preparation
            review['question'] = {'token': refreshed['approval']['token'], 'choice': 1}
            prepared = await coordinator.request('prepare', review)
        else:
            prepared = await preparation
        assert sent == []
        commit = dict(scope, intent=prepared['intent'], confirmation=prepared['confirmation'])
        assert (await coordinator.request('commit', commit))['state'] == 'accepted'
        assert sent == [(1, None)]
        permission.state = 'terminal'
        preview = await coordinator.request('preview', dict(scope, choice=target['choice']))
        assert preview['approval']['state'] == 'terminal' and preview['approval']['reason'] == 'hook reason'
        assert 'token' not in preview['approval']
        coordinator.close()

    asyncio.run(scenario())



@pytest.mark.parametrize('case', ['allow', 'deny', 'clipped', 'changed', 'stale_card', 'masked'])
@pytest.mark.parametrize('locale', ['en', 'ja'])
def test_hermes_classic_permission_uses_phone_preview_and_confirmation(tmp_path, case, locale):
    import mobile_input as mobile
    from test_reader_approval import (HERMES_COMMAND, HERMES_JA_APPROVAL, HERMES_REASON,
                                      hermes_approval, hermes_coordinator)

    async def scenario():
        bridge = bridge_fixture(tmp_path)
        original = HERMES_JA_APPROVAL if locale == 'ja' else hermes_approval()
        current = original
        replacement_reason = 'A different synthetic reason.'
        if case == 'clipped':
            current = '\n'.join(current.splitlines()[-5:])
        if case == 'masked':
            masked_command = 'echo token: "fixture-private-value"'
            current = original.replace(HERMES_COMMAND.ljust(len(masked_command)), masked_command, 1)
        sent = []

        class Resolver:
            def read(self, bridge, pane, deadline):
                return {'session': 'FixtureCurie', 'pane_id': pane,
                        'incarnation': bridge._incarnation, 'height': 24}

            @contextlib.contextmanager
            def admission(self, row, deadline):
                yield row['proof']

        async def capture(*args, **kwargs):
            return SimpleNamespace(lines=current.splitlines())

        async def screen(pane, *, styled=False):
            assert styled
            return dict(text=current, command='python3', identity=['FixtureCurie', pane])

        async def keys(pane, value, *, proof=None, authorize=None):
            if authorize is not None:
                assert authorize()
            sent.append(value)

        async def get_bridge(name):
            return bridge if name == 'FixtureCurie' else None

        bridge.capture_mobile_preview = capture
        bridge.approval_capture_locked = screen
        bridge.approval_keys_locked = keys
        approval = hermes_coordinator(bridge)
        coordinator = mobile.InputCoordinator(Resolver(), get_bridge, enabled=True, approval_for=lambda _: approval)
        scope = {'contract': mobile.CONTRACT, 'owner': 'fixture@example.invalid', 'reader_epoch': 'b' * 32}
        async with phone_approval_http(coordinator) as request:
            scope['epoch'] = (await request('capability', scope))['epoch']
            target = (await request('targets', dict(scope, name='FixtureCurie')))['targets'][0]
            preview_query = dict(scope, choice=target['choice'])
            preview = await request('preview', preview_query)
            view = preview['approval']
            assert 'question' not in preview and not sent
            if case in {'clipped', 'masked'}:
                assert view['state'] == 'terminal' and 'token' not in view
                assert 'fixture-private-value' not in json.dumps(preview)
                return
            title, labels = (('危険なコマンド', ['今回のみ許可', '拒否']) if locale == 'ja'
                             else ('Dangerous Command', ['Allow once', 'Deny']))
            assert view['state'] == 'ready' and view['title'] == title
            assert view['body'] == HERMES_COMMAND and view['reason'] == HERMES_REASON
            assert [(row['id'], row['label']) for row in view['choices']] == list(zip((1, 2), labels))
            choice = view['choices'][-1 if case == 'deny' else 0]
            assert preview['target']['name'] == 'FixtureCurie'
            review = dict(preview_query, revision=preview['target']['revision'], text=choice['label'],
                          question={'token': view['token'], 'choice': choice['id']})
            if case == 'stale_card':
                current = original.replace(HERMES_REASON, replacement_reason.ljust(len(HERMES_REASON)), 1)
                replacement = await request('preview', preview_query)
                assert replacement['approval']['token'] != view['token']
                assert await request('prepare', review, status=403) == {'error': 'input_unavailable'}
                assert not sent
                return
            prepared = await request('prepare', review)
            assert not sent
            if case == 'changed':
                current = original.replace(HERMES_REASON, replacement_reason.ljust(len(HERMES_REASON)), 1)
            commit = dict(scope, intent=prepared['intent'], confirmation=prepared['confirmation'])
            assert await request('commit', dict(commit, owner='different@example.invalid'), status=403) == {
                'error': 'input_unavailable'}
            first = await request('commit', commit)
            again = await request('commit', commit)
            assert first['state'] == again['state'] == ('refused' if case == 'changed' else 'accepted')
            if case == 'changed':
                assert not sent
                preview = await request('preview', preview_query)
                assert preview['approval']['state'] == 'terminal' and 'token' not in preview['approval']
            else:
                assert sent == [(['Down'] * 3 if case == 'deny' else []) + ['Enter']]
    asyncio.run(scenario())



@pytest.mark.parametrize('size,focus', [(n, i) for n in (6, 4, 3) for i in range(1, n + 1)])
@pytest.mark.parametrize('choice', [1, 2])
def test_sparse_phone_approval(tmp_path, size, focus, choice, monkeypatch):
    import mobile_input as mobile
    from reader_approval import ApprovalCoordinator
    from test_reader_approval import hermes_approval, HERMES_MENU
    from test_reader_approval_agy_cards import MCP, focus as focused

    async def scenario():
        bridge = bridge_fixture(tmp_path)
        harness = 'agy' if size == 6 else 'hermes'
        deny = 4 if size == 6 else size
        screen = (focused(MCP['80x24'], focus) if size == 6 else
                  hermes_approval(labels=HERMES_MENU[:size-1] + HERMES_MENU[-1:], selected=focus))
        sent = []

        async def keys(pane, batch, **kwargs):
            assert kwargs['authorize']()
            sent.append(batch)

        bridge.capture_mobile_preview = lambda *a, **kw: asyncio.sleep(0, SimpleNamespace(lines=screen.splitlines()))
        bridge.approval_capture_locked = lambda *a, **kw: asyncio.sleep(0, dict(
            text=screen, command='agy' if size == 6 else 'python3', identity=['FixtureCurie', '%3']))
        bridge.approval_keys_locked = keys
        approval = ApprovalCoordinator(bridge, harness_resolver=lambda pane: asyncio.sleep(0, harness))
        proof = dict(session='FixtureCurie', pane_id='%3', incarnation=bridge._incarnation, height=24)
        resolver = SimpleNamespace(read=lambda *args: proof)
        coordinator = mobile.InputCoordinator(resolver, lambda name: asyncio.sleep(0, bridge),
                                              enabled=True, approval_for=lambda _: approval)
        async with phone_approval_http(coordinator) as request:
            scope = dict(contract=mobile.CONTRACT, owner='fixture@example.invalid', reader_epoch='b' * 32)
            scope['epoch'] = (await request('capability', scope))['epoch']
            target = (await request('targets', dict(scope, name='FixtureCurie')))['targets'][0]
            query = dict(scope, choice=target['choice'])
            preview = await request('preview', query)
            card = preview['approval']
            assert [item['id'] for item in card['choices']] == [1, 2]
            assert card['selected'] == (2 if focus == deny else 1)
            assert card['default'] == 1
            if root := os.getenv('ORRERY_TEST_TELEMETRY_ROOT'):
                monkeypatch.syspath_prepend(root)
                from dashboard.mobile_input import _checked_approval
                _checked_approval(card)
            review = dict(query, revision=preview['target']['revision'], text=card['choices'][choice-1]['label'],
                          question=dict(token=card['token'], choice=choice))
            for invalid in (dict(review, question=dict(token=card['token'], choice=deny)),
                            dict(review, text=card['choices'][2-choice]['label'])):
                assert await request('prepare', invalid, status=403) == {'error': 'input_unavailable'}
            prepared = await request('prepare', review)
            assert not sent
            commit = dict(scope, intent=prepared['intent'], confirmation=prepared['confirmation'])
            assert (await request('commit', commit))['state'] == 'accepted'
            delta = (1 if choice == 1 else deny) - focus
            assert sent == [[('Down' if delta > 0 else 'Up')] * abs(delta) + ['Enter']]

    asyncio.run(scenario())


@pytest.mark.parametrize('partial', ['no-focus', 'nested-arguments'])
def test_partial_codex_mcp_phone_review_is_visible_and_never_sends(tmp_path, partial):
    import mobile_input as mobile
    from reader_approval import ApprovalCoordinator
    from test_reader_approval import MCP

    async def scenario():
        bridge=bridge_fixture(tmp_path)
        screen=(MCP.replace('› 1.', '  1.') if partial=='no-focus'
                else MCP.replace('message_id: 9', 'message_id: {"nested": [1]}'))

        class Resolver:
            def read(self, b, p, deadline):
                return {'session':'FixtureCurie','pane_id':p,'incarnation':b._incarnation,'height':24}

        async def capture(*args, **kwargs):
            return SimpleNamespace(lines=screen.splitlines())

        async def capture_approval(pane, **kwargs):
            return dict(text=screen, command='codex', identity=['$2', pane])

        async def get_bridge(name):
            return bridge if name=='FixtureCurie' else None

        async def wrong_route(*args, **kwargs):
            pytest.fail('partial approval reached terminal input')

        bridge.capture_mobile_preview=capture
        bridge.approval_capture_locked=capture_approval
        bridge.approval_keys_locked=wrong_route
        bridge.send_confirmed_input=wrong_route
        approval=ApprovalCoordinator(bridge)
        coordinator=mobile.InputCoordinator(Resolver(),get_bridge,enabled=True,approval_for=lambda _:approval)
        try:
            scope={'contract':mobile.CONTRACT,'owner':'fixture@example.invalid','reader_epoch':'b'*32}
            scope['epoch']=(await coordinator.request('capability',scope))['epoch']
            target=(await coordinator.request('targets',dict(scope,name='FixtureCurie')))['targets'][0]
            preview=await coordinator.request('preview',dict(scope,choice=target['choice']))
            card=preview['approval']
            assert card['state']=='terminal' and card['title']=='Codex MCP approval'
            assert 'token' not in card and 'choices' not in card and 'question' not in preview
            prepare=dict(scope,choice=target['choice'],revision=preview['target']['revision'],text='Keep my draft')
            for request in (prepare,dict(prepare,question={'token':'a'*32,'choice':1})):
                with pytest.raises(mobile.InputRefused,match='input_target_changed'):
                    await coordinator.request('prepare',request)
            assert not coordinator.intents and not approval.tokens
            # A visible new composer, not a history line or an auto-resend.
            screen=MCP+'\n› A new draft'
            closed=await coordinator.request('preview',dict(scope,choice=target['choice']))
            assert 'approval' not in closed and not coordinator.intents
            assert 'question' not in closed and 'A new draft' in closed['text']
            assert not approval.tokens
        finally:
            coordinator.close()

    asyncio.run(scenario())


@pytest.mark.parametrize('scenario', ['first-short', 'short-refresh', 'reader-reopen',
                                      'inspect-in-flight', 'old-intent', 'two-readers', 'lost-inspection'])
def test_partial_codex_mcp_hold_is_independent_of_phone_tail_and_intent(tmp_path, scenario):
    """Synthetic transport only: no tmux write or live approval is possible."""
    import mobile_input as mobile
    from reader_approval import ApprovalCoordinator
    from test_reader_approval import MCP

    async def run():
        bridge = bridge_fixture(tmp_path)
        partial = MCP.replace('message_id: 9', 'message_id: {"nested": [1]}')
        screen = partial if scenario != 'old-intent' else '› A new draft'
        entered, release = asyncio.Event(), asyncio.Event()
        gate = False
        routes = []
        tasks = []

        class Resolver:
            def read(self, b, p, deadline):
                return {'session': 'FixtureCurie', 'pane_id': p,
                        'incarnation': b._incarnation, 'height': 24}

        async def capture(*args, **kwargs):
            # Honor the actual source line budget as well as the response budget.
            return SimpleNamespace(lines=screen.splitlines()[-kwargs['max_lines']:])

        async def capture_approval(pane, **kwargs):
            if gate and scenario == 'lost-inspection':
                raise OSError('offline')
            if gate:
                entered.set()
                await release.wait()
            return dict(text=screen, command='codex', identity=['$2', pane])

        async def get_bridge(name):
            return bridge if name == 'FixtureCurie' else None

        async def plain(*args, **kwargs):
            routes.append('ordinary input')
            return 'accepted'

        async def keys(*args, **kwargs):
            routes.append('approval keys')

        bridge.capture_mobile_preview = capture
        bridge.approval_capture_locked = capture_approval
        bridge.send_confirmed_input = plain
        bridge.approval_keys_locked = keys
        approval = ApprovalCoordinator(bridge)
        coordinator = mobile.InputCoordinator(Resolver(), get_bridge,
                                              enabled=True, approval_for=lambda _: approval)
        try:
            scope = dict(contract=mobile.CONTRACT, owner='fixture@example.invalid',
                         reader_epoch='b' * 32)
            scope['epoch'] = (await coordinator.request('capability', scope))['epoch']
            target = (await coordinator.request('targets', dict(scope, name='FixtureCurie')))['targets'][0]
            query = dict(scope, choice=target['choice'])

            async def full_preview():
                return await coordinator.request('preview', query)

            def prepare_request(preview):
                return dict(query, revision=preview['target']['revision'], text='Keep my draft')

            def blocked_card(preview):
                assert preview['approval']['state'] == 'terminal'
                assert 'question' not in preview
                assert 'token' not in preview['approval']
                assert 'choices' not in preview['approval']

            if scenario == 'two-readers':
                screen = '› '
                old = await full_preview()
                intent = await coordinator.request('prepare', prepare_request(old))
                other = dict(scope, reader_epoch='d' * 32)
                selected = (await coordinator.request('targets', dict(other, name='FixtureCurie')))['targets'][0]
                screen = partial
                blocked_card(await coordinator.request('preview', dict(other, choice=selected['choice'])))
                with pytest.raises(mobile.InputRefused, match='input_target_changed'):
                    await coordinator.request('prepare', prepare_request(old))
                screen = '› '
                fresh = await full_preview()
                assert 'approval' not in fresh
                refused = await coordinator.request('commit', dict(
                    scope, intent=intent['intent'], confirmation=intent['confirmation']))
                assert refused['state'] == 'refused' and not routes
                manual = await coordinator.request('prepare', prepare_request(fresh))
                assert manual['intent'] != intent['intent'] and manual['state'] == 'prepared'
                await coordinator.request('cancel', dict(scope, intent=manual['intent']))
            elif scenario == 'lost-inspection':
                blocked_card(await full_preview())
                gate = True
                screen = '› '
                blocked_card(await full_preview())
                gate = False
                fresh = await full_preview()
                assert 'approval' not in fresh
                assert not coordinator.intents
            elif scenario == 'old-intent':
                old = await full_preview()
                assert 'approval' not in old and 'question' not in old
                intent = await coordinator.request('prepare', prepare_request(old))
                screen = partial
                blocked_card(await full_preview())
                decision = await coordinator.request('commit', dict(
                    scope, intent=intent['intent'], confirmation=intent['confirmation']))
                assert not routes
                assert decision['state'] == 'refused'
            elif scenario == 'inspect-in-flight':
                screen = '› A new draft'
                old = await full_preview()
                screen, gate = partial, True
                refresh = asyncio.create_task(full_preview())
                tasks.append(refresh)
                await asyncio.wait_for(entered.wait(), 2)
                pending = asyncio.create_task(coordinator.request('prepare', prepare_request(old)))
                tasks.append(pending)
                # A safe implementation may refuse immediately or wait for the
                # live inspection. It must never issue an ordinary intent.
                await asyncio.wait({pending}, timeout=0.5)
                release.set()
                blocked_card(await asyncio.wait_for(refresh, 2))
                with pytest.raises(mobile.InputRefused, match='input_target_changed'):
                    await asyncio.wait_for(pending, 2)
                assert not coordinator.intents
            else:
                if scenario != 'first-short':
                    blocked_card(await full_preview())
                if scenario == 'reader-reopen':
                    scope = dict(scope, reader_epoch='c' * 32)
                    target = (await coordinator.request('targets', dict(
                        scope, name='FixtureCurie')))['targets'][0]
                    query = dict(scope, choice=target['choice'])
                tiny = await coordinator.request('preview', dict(query, lines=1, bytes=4))
                assert tiny['truncated']
                # Even when the visible tail cannot name the request, the
                # current native screen must remain a non-actionable hold.
                blocked_card(tiny)
                with pytest.raises(mobile.InputRefused, match='input_target_changed'):
                    await coordinator.request('prepare', prepare_request(tiny))
                assert not coordinator.intents
            assert not routes and not approval.tokens
        finally:
            release.set()
            for task in tasks:
                if not task.done():
                    task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            coordinator.close()

    asyncio.run(run())


def test_manual_send_after_mcp_hold_uses_fresh_intent_once(tmp_path):
    """An explicitly resolved fixture prompt never releases an old send."""
    import mobile_input as mobile
    from reader_approval import ApprovalCoordinator
    from test_reader_approval import MCP

    async def run():
        bridge = bridge_fixture(tmp_path)
        screen = '› '
        partial = MCP.replace('message_id: 9', 'message_id: {"nested": [1]}')
        sent = []

        class Resolver:
            def read(self, b, p, deadline):
                assert b is bridge and p == '%3'
                return dict(session='FixtureCurie', pane_id=p,
                            incarnation=b._incarnation, height=24)

            @contextlib.contextmanager
            def admission(self, row, deadline):
                assert self.read(row['bridge'], row['pane_id'], deadline) == row['proof']
                yield row['proof']

        async def capture(*args, **kwargs):
            return SimpleNamespace(lines=screen.splitlines()[-kwargs['max_lines']:])

        async def capture_approval(pane, **kwargs):
            assert pane == '%3'
            return dict(text=screen, command='codex', identity=['$2', pane])

        async def get_bridge(name):
            return bridge if name == 'FixtureCurie' else None

        async def plain(pane, text, **kwargs):
            assert kwargs['valid']() and kwargs['claim']()
            with kwargs['admission'](time.monotonic()+1):
                sent.append((pane, text))
            return 'accepted'

        async def keys(*args, **kwargs):
            pytest.fail('a terminal-only review must never send approval keys')

        bridge.capture_mobile_preview = capture
        bridge.approval_capture_locked = capture_approval
        bridge.send_confirmed_input = plain
        bridge.approval_keys_locked = keys
        approval = ApprovalCoordinator(bridge)
        coordinator = mobile.InputCoordinator(Resolver(), get_bridge,
                                              enabled=True, approval_for=lambda _: approval)
        try:
            scope = dict(contract=mobile.CONTRACT, owner='fixture@example.invalid',
                         reader_epoch='b' * 32)
            scope['epoch'] = (await coordinator.request('capability', scope))['epoch']
            target = (await coordinator.request('targets', dict(scope, name='FixtureCurie')))['targets'][0]
            query = dict(scope, choice=target['choice'])

            def draft(preview):
                return dict(query, revision=preview['target']['revision'], text='Keep my draft')

            def commit(intent):
                return dict(scope, intent=intent['intent'], confirmation=intent['confirmation'])

            original = await coordinator.request('preview', query)
            old = await coordinator.request('prepare', draft(original))
            assert old['state'] == 'prepared'
            other = dict(scope, reader_epoch='d' * 32)
            selected = (await coordinator.request('targets', dict(other, name='FixtureCurie')))['targets'][0]
            screen = partial
            blocked = await coordinator.request('preview', dict(other, choice=selected['choice']))
            assert blocked['approval']['state'] == 'terminal'
            assert 'question' not in blocked and 'token' not in blocked['approval']
            assert 'choices' not in blocked['approval'] and not approval.tokens
            with pytest.raises(mobile.InputRefused, match='input_target_changed'):
                await coordinator.request('prepare', draft(original))
            assert not sent

            # Represent a person finishing review in the separate fixture terminal.
            # Merely observing the empty editor must not send the old or new draft.
            screen = '› '
            fresh = await coordinator.request('preview', query)
            assert 'approval' not in fresh and 'question' not in fresh and not sent
            assert (await coordinator.request('commit', commit(old)))['state'] == 'refused'
            assert (await coordinator.request('status', dict(scope, intent=old['intent'])))['state'] == 'refused'
            assert not sent

            # A new explicit Send prepares and confirms a new, same-target intent.
            manual = await coordinator.request('prepare', draft(fresh))
            assert manual['state'] == 'prepared' and manual['intent'] != old['intent']
            assert manual['target'] == fresh['target'] and not sent
            result = await coordinator.request('commit', commit(manual))
            assert result['state'] == 'accepted' and sent == [('%3', 'Keep my draft')]
            assert (await coordinator.request('status', dict(scope, intent=manual['intent'])))['state'] == 'accepted'
            assert (await coordinator.request('commit', commit(manual)))['state'] == 'accepted'
            assert sent == [('%3', 'Keep my draft')] and not approval.tokens
        finally:
            coordinator.close()

    asyncio.run(run())

@pytest.mark.parametrize('case', ['later-blank', 'generation-changed', 'stable-editor'])
def test_mcp_hold_release_uses_the_inspected_editor(tmp_path, case):
    import mobile_input as mobile
    from reader_approval import ApprovalCoordinator
    from test_reader_approval import MCP

    async def run():
        bridge = bridge_fixture(tmp_path)
        editor = '›\n? for shortcuts'
        partial = MCP.replace('message_id: 9', 'message_id: {"nested": [1]}')
        display = inspected = partial
        redraw = False
        captures = []

        class Resolver:
            def read(self, b, p, deadline):
                assert b is bridge and p == '%3'
                return dict(session='FixtureCurie', pane_id=p,
                            incarnation=b._incarnation, height=24)

        async def capture(*args, **kwargs):
            captures.append('preview')
            return SimpleNamespace(lines=display.splitlines())

        async def capture_approval(pane, **kwargs):
            assert pane == '%3'
            captures.append('inspect')
            if redraw:
                bridge._approval_revisions[pane] = bridge._approval_generation(pane)[0] + 1
            return dict(text=inspected, command='codex', identity=['$2', pane])

        async def get_bridge(name):
            return bridge if name == 'FixtureCurie' else None

        async def wrong_route(*args, **kwargs):
            pytest.fail('preview or prepare must not send any input')

        bridge.capture_mobile_preview = capture
        bridge.approval_capture_locked = capture_approval
        bridge.send_confirmed_input = bridge.approval_keys_locked = wrong_route
        approval = ApprovalCoordinator(bridge)
        coordinator = mobile.InputCoordinator(Resolver(), get_bridge, enabled=True,
                                              approval_for=lambda _: approval)
        try:
            scope = dict(contract=mobile.CONTRACT, owner='fixture@example.invalid',
                         reader_epoch='b' * 32)
            scope['epoch'] = (await coordinator.request('capability', scope))['epoch']
            target = (await coordinator.request('targets', dict(scope, name='FixtureCurie')))['targets'][0]
            query = dict(scope, choice=target['choice'])
            blocked = await coordinator.request('preview', query)
            assert blocked['approval']['state'] == 'terminal'
            assert coordinator._mcp_holds and not approval.tokens
            assert captures == ['preview', 'inspect']

            def draft(preview):
                return dict(query, revision=preview['target']['revision'], text='Keep my draft')

            display = editor
            inspected = '' if case == 'later-blank' else editor
            assert await approval.inspect('%3', object()) == dict(state='none', message='Prompt closed')
            captures.clear()
            redraw = case == 'generation-changed'
            preview = await coordinator.request('preview', query)
            assert captures == ['preview', 'inspect']
            if case != 'stable-editor':
                assert coordinator._mcp_holds and not approval.tokens
                assert preview['approval']['state'] == 'terminal'
                assert 'token' not in preview['approval'] and 'choices' not in preview['approval']
                with pytest.raises(mobile.InputRefused, match='input_target_changed'):
                    await coordinator.request('prepare', draft(preview))
                assert not coordinator.intents
                # Both observations now show a stable editor. This is the only
                # new evidence that may reopen manual preparation.
                inspected, redraw = editor, False
                preview = await coordinator.request('preview', query)
            assert not coordinator._mcp_holds and not approval.tokens
            assert 'approval' not in preview and 'question' not in preview
            prepared = await coordinator.request('prepare', draft(preview))
            assert prepared['state'] == 'prepared'
            cancelled = await coordinator.request('cancel', dict(scope, intent=prepared['intent']))
            assert cancelled['state'] == 'cancelled'
        finally:
            coordinator.close()
    asyncio.run(run())


def test_mcp_hold_editor_witness_preserves_public_inspect_shape(tmp_path):
    from reader_approval import ApprovalCoordinator

    async def run():
        bridge = bridge_fixture(tmp_path)
        screen = '›\n? for shortcuts'

        async def capture(pane, **kwargs):
            return dict(text=screen, command='codex', identity=['$2', pane])

        bridge.approval_capture_locked = capture
        approval = ApprovalCoordinator(bridge)
        expected = dict(state='none', message='Prompt closed')
        public = await approval.inspect('%3', object())
        assert type(public) is dict and public == expected
        result, witness = await approval.inspect('%3', object(), _editor_witness=True)
        assert result == expected and callable(witness) and witness()
        bridge._approval_revisions['%3'] = bridge._approval_generation('%3')[0] + 1
        assert not witness()
        screen = ''
        public = await approval.inspect('%3', object())
        assert type(public) is dict and public == expected
        result, witness = await approval.inspect('%3', object(), _editor_witness=True)
        assert result == expected and witness is None and not approval.tokens

    asyncio.run(run())


@pytest.mark.parametrize('case', ['kindless-redraw', 'first-history', 'known-hold-history',
                                 'missing-footer', 'new-reader-redraw', 'empty-redraw',
                                 'history-during-redraw', 'expired-reader-redraw', 'omitted-reader-redraw',
                                 'ready-redraw', 'expired-ready-redraw',
                                 'held-long-command', 'held-masked-command'])
def test_mcp_hold_blocks_ambiguous_redraw_and_history_first_reader(tmp_path, case):
    """Synthetic per-pane capture; no real terminal input or approval."""
    import mobile_input as mobile
    from reader_approval import ApprovalCoordinator, codex_mcp_review_candidate
    from test_reader_approval import COMMAND, MCP

    async def run():
        bridge = bridge_fixture(tmp_path)
        bridge.panes['%4'] = PaneInfo('%4', '@1', '$2', '0', '1', 80, 24,
                                    False, 'Split', 'fixture')
        partial = MCP.replace('message_id: 9', 'message_id: {"nested": [1]}')
        redraw = 'Would you like to run'
        assert codex_mcp_review_candidate(partial)
        assert not codex_mcp_review_candidate(redraw)
        screens = {'%3': partial, '%4': '› '}
        routes = []
        snapshots = []
        now = [0.0]

        class Resolver:
            def read(self, b, p, deadline):
                return dict(session='FixtureCurie', pane_id=p,
                            incarnation=b._incarnation, height=24)

        async def capture(pane, *args, **kwargs):
            return SimpleNamespace(lines=screens[pane].splitlines()[-kwargs['max_lines']:])

        async def snapshot(pane, **kwargs):
            snapshots.append(pane)
            # A history page can omit the current native request entirely.
            return SimpleNamespace(lines=['older fixture text', '› old draft'], clipped=False)

        async def capture_approval(pane, **kwargs):
            return dict(text=screens[pane], command='codex', identity=['$2', pane])

        async def get_bridge(name):
            return bridge if name == 'FixtureCurie' else None

        async def wrong_route(*args, **kwargs):
            routes.append((args, kwargs))
            pytest.fail('prepare/cancel must not send or approve')

        bridge.capture_mobile_preview = capture
        bridge.capture_mobile_snapshot = snapshot
        bridge.approval_capture_locked = capture_approval
        bridge.send_confirmed_input = wrong_route
        bridge.approval_keys_locked = wrong_route
        approval = ApprovalCoordinator(bridge)
        actual_inspect = approval.inspect

        async def inspect(pane, owner, *, _editor_witness=False):
            if pane == '%3' and screens[pane] == redraw:
                # Model the legitimate generic terminal response explicitly,
                # independent of which parser recognized the partial redraw.
                result = dict(state='terminal', message='Approval needs terminal review')
                return (result, None) if _editor_witness else result
            return await actual_inspect(pane, owner, _editor_witness=_editor_witness)

        approval.inspect = inspect
        coordinator = mobile.InputCoordinator(Resolver(), get_bridge, enabled=True,
                                              clock=(lambda: now[0]) if case in ('expired-reader-redraw', 'omitted-reader-redraw',
                                                  'ready-redraw', 'expired-ready-redraw') else time.monotonic,
                                              approval_for=lambda _: approval)
        try:
            scope = dict(contract=mobile.CONTRACT, owner='fixture@example.invalid',
                         reader_epoch='b' * 32)
            scope['epoch'] = (await coordinator.request('capability', scope))['epoch']

            async def query_for(reader, pane_label):
                targets = (await coordinator.request('targets', dict(reader, name='FixtureCurie')))['targets']
                selected = next(t for t in targets if t['pane_label'].endswith(pane_label))
                return dict(reader, choice=selected['choice'])

            def prepare(query, preview):
                return dict(query, revision=preview['target']['revision'], text='Keep my draft')

            async def blocked(query, preview):
                with pytest.raises(mobile.InputRefused, match='input_target_changed'):
                    await coordinator.request('prepare', prepare(query, preview))
                assert not coordinator.intents and not approval.tokens and not routes

            async def normal(query):
                preview = await coordinator.request('preview', query)
                assert 'approval' not in preview and 'question' not in preview
                intent = await coordinator.request('prepare', prepare(query, preview))
                assert intent['state'] == 'prepared' and not routes
                await coordinator.request('cancel', dict(scope, reader_epoch=query['reader_epoch'],
                                                          intent=intent['intent']))

            query = await query_for(scope, 'pane 0')
            if case != 'first-history':
                initial = await coordinator.request('preview', query)
                assert initial['approval']['state'] == 'terminal'
                assert 'token' not in initial['approval']
                await blocked(query, initial)
            if case in ('held-long-command', 'held-masked-command'):
                screens['%3'] = (COMMAND.replace('/bin/bash ~/fixture/run.sh', '/bin/bash /fixture/' + 'a' * 401)
                                 if case == 'held-long-command' else COMMAND.replace(
                                     'Read a generated fixture outside the sandbox.', 'token: "fixture-private-value"'))
                terminal = await coordinator.request('preview', query)
                card = terminal['approval']
                assert card['state'] == 'terminal' and 'token' not in card and 'choices' not in card
                assert 'fixture-private-value' not in json.dumps(terminal)
                assert len(coordinator._mcp_holds) == 1
                for request in (prepare(query, terminal), dict(prepare(query, terminal),
                                question=dict(token='a' * 32, choice=1))):
                    with pytest.raises(mobile.InputRefused, match='input_target_changed'):
                        await coordinator.request('prepare', request)
                assert not coordinator.intents and not routes

                # A different pane is still usable, and a complete command
                # card permits only its explicitly chosen response.
                await normal(await query_for(scope, 'pane 1'))
                screens['%3'] = COMMAND
                ready = await coordinator.request('preview', query)
                card = ready['approval']
                assert card['state'] == 'ready' and card['token']
                option = card['choices'][-1]
                assert option['label'] == 'No, and tell Codex what to do differently (esc)'
                with pytest.raises(mobile.InputRefused, match='input_target_changed'):
                    await coordinator.request('prepare', prepare(query, ready))
                review = dict(prepare(query, ready), text=option['label'],
                              question=dict(token=card['token'], choice=option['id']))
                intent = await coordinator.request('prepare', review)
                assert intent['state'] == 'prepared' and not routes
                keys = []

                async def fixture_keys(pane, batch, **kwargs):
                    assert pane == '%3' and kwargs['authorize']()
                    keys.append(batch)

                bridge.approval_keys_locked = fixture_keys
                approval._log = lambda *args, **kwargs: False
                commit = dict(scope, intent=intent['intent'], confirmation=intent['confirmation'])
                assert (await coordinator.request('commit', commit))['state'] == 'accepted'
                assert (await coordinator.request('commit', commit))['state'] == 'accepted'
                assert keys == [['Escape']] and not routes
                bridge.approval_keys_locked = wrong_route
                screens['%3'] = '› '
                await normal(query)
                assert not coordinator._mcp_holds and not routes
                return
            if case in ('ready-redraw', 'expired-ready-redraw'):
                screens['%3'] = MCP
                ready = await coordinator.request('preview', query)
                card = ready['approval']
                assert card['state'] == 'ready' and card['token']
                option = next(item for item in card['choices'] if item['label'] == 'Cancel')
                review = dict(prepare(query, ready), text=option['label'],
                              question=dict(token=card['token'], choice=option['id']))
                with pytest.raises(mobile.InputRefused, match='input_target_changed'):
                    await coordinator.request('prepare', prepare(query, ready))
                intent = await coordinator.request('prepare', review)
                assert intent['state'] == 'prepared' and not routes
                issued = set(approval.tokens)
                if case == 'expired-ready-redraw':
                    now[0] += 31
                    query = await query_for(dict(scope, reader_epoch='c' * 32), 'pane 0')
                screens['%3'] = ''
                ambiguous = await coordinator.request('preview', query)
                assert ambiguous['approval']['state'] == 'terminal'
                assert 'token' not in ambiguous['approval'] and 'choices' not in ambiguous['approval']
                before = set(coordinator.intents)
                for request in (prepare(query, ambiguous), dict(prepare(query, ambiguous),
                                text=option['label'], question=review['question'])):
                    with pytest.raises(mobile.InputRefused, match='input_target_changed'):
                        await coordinator.request('prepare', request)
                assert set(coordinator.intents) == before and set(approval.tokens) <= issued and not routes
                rejected = await coordinator.request('commit', dict(scope, intent=intent['intent'],
                                                                     confirmation=intent['confirmation']))
                assert rejected['state'] == ('expired' if case == 'expired-ready-redraw' else 'refused')
                assert not routes

                # A different pane remains usable, while a newly reviewed
                # complete card still follows the exact manual choice path.
                await normal(await query_for(scope, 'pane 1'))
                screens['%3'] = MCP
                ready = await coordinator.request('preview', query)
                card = ready['approval']
                assert card['state'] == 'ready' and card['token']
                option = next(item for item in card['choices'] if item['label'] == 'Cancel')
                review = dict(prepare(query, ready), text=option['label'],
                              question=dict(token=card['token'], choice=option['id']))
                intent = await coordinator.request('prepare', review)
                keys = []

                async def fixture_keys(pane, batch, **kwargs):
                    assert pane == '%3' and kwargs['authorize']()
                    keys.append(batch)

                bridge.approval_keys_locked = fixture_keys
                approval._log = lambda *args, **kwargs: False
                commit = dict(scope, reader_epoch=query['reader_epoch'], intent=intent['intent'],
                              confirmation=intent['confirmation'])
                assert (await coordinator.request('commit', commit))['state'] == 'accepted'
                assert (await coordinator.request('commit', commit))['state'] == 'accepted'
                assert keys == [['Down', 'Down', 'Down', 'Enter']] and not routes
                bridge.approval_keys_locked = wrong_route
                screens['%3'] = '› '
                await normal(query)
                assert not coordinator._mcp_holds and not routes
                return
            if case in ('kindless-redraw', 'missing-footer', 'new-reader-redraw', 'empty-redraw',
                        'history-during-redraw', 'expired-reader-redraw', 'omitted-reader-redraw'):
                if case in ('new-reader-redraw', 'expired-reader-redraw', 'omitted-reader-redraw'):
                    if case == 'omitted-reader-redraw':
                        pane = bridge.panes.pop('%3')
                        try:
                            with pytest.raises(mobile.InputRefused, match='input_target_changed'):
                                await coordinator.request('preview', query)
                            now[0] += 31
                            await coordinator.request('capability', {k: scope[k] for k in ('contract', 'owner', 'reader_epoch')})
                            assert not coordinator.choices
                            assert len(coordinator._mcp_holds) == 1
                        finally:
                            bridge.panes['%3'] = pane
                    elif case == 'expired-reader-redraw':
                        now[0] += 31
                    query = await query_for(dict(scope, reader_epoch='c' * 32), 'pane 0')
                screens['%3'] = {'kindless-redraw': redraw, 'empty-redraw': '', 'expired-reader-redraw': '',
                                 'omitted-reader-redraw': '',
                                 'history-during-redraw': '› Old prompt\nField 1/1'}.get(
                    case, partial.rsplit('\n', 1)[0])
                ambiguous = await coordinator.request('preview', query)
                await blocked(query, ambiguous)
                assert ambiguous['approval']['state'] == 'terminal'
                assert 'token' not in ambiguous['approval'] and 'choices' not in ambiguous['approval']
            else:
                reader = dict(scope, reader_epoch='c' * 32)
                query = await query_for(reader, 'pane 0')
                history = await coordinator.request('preview', dict(query, offset=0, lines=2))
                assert snapshots == ['%3'] and 'older fixture text' in history['text']
                assert 'snapshot' in history
                await blocked(query, history)
            # A separate pane is a positive control even while %3 is held.
            await normal(await query_for(scope, 'pane 1'))
            screens['%3'] = {'missing-footer': '› \n? for shortcuts',
                             'history-during-redraw': '› \ngpt-5.4 high · 84% context left'
                             }.get(case, '› ')
            await normal(query)
            assert not routes and not approval.tokens
        finally:
            coordinator.close()

    asyncio.run(run())


@pytest.mark.parametrize('mode', ['expired-editor', 'replacement', 'new-incarnation'])
def test_mcp_hold_releases_for_verified_editor_and_does_not_follow_other_incarnation(tmp_path, mode):
    import mobile_input as mobile
    from reader_approval import ApprovalCoordinator
    from test_reader_approval import MCP

    async def run():
        bridge = bridge_fixture(tmp_path)
        current = bridge
        screen = MCP.replace('message_id: 9', 'message_id: {"nested": [1]}')
        now = [0.0]
        inspections = []
        approvals = {}

        class Resolver:
            def read(self, b, p, deadline):
                return dict(session='FixtureCurie', pane_id=p, incarnation=b._incarnation, height=24)

        async def capture(*args, **kwargs):
            return SimpleNamespace(lines=screen.splitlines())

        async def wrong_route(*args, **kwargs):
            pytest.fail('preview and prepare must never send or approve')

        def attach(b):
            async def capture_approval(pane, **kwargs):
                inspections.append((b, b._incarnation, pane))
                return dict(text=screen, command='codex', identity=['$2', pane])

            b.capture_mobile_preview = capture
            b.approval_capture_locked = capture_approval
            b.send_confirmed_input = b.approval_keys_locked = wrong_route
            approvals[b] = ApprovalCoordinator(b)

        attach(bridge)

        async def get_bridge(name):
            return current if name == 'FixtureCurie' else None

        coordinator = mobile.InputCoordinator(Resolver(), get_bridge, enabled=True, clock=lambda: now[0],
                                              approval_for=lambda b: approvals[b])
        try:
            owner = dict(contract=mobile.CONTRACT, owner='fixture@example.invalid', reader_epoch='b' * 32)
            owner['epoch'] = (await coordinator.request('capability', owner))['epoch']

            async def query(reader):
                scope = dict(owner, reader_epoch=reader * 32)
                target = (await coordinator.request('targets', dict(scope, name='FixtureCurie')))['targets'][0]
                return dict(scope, choice=target['choice'])

            def draft(q, preview):
                return dict(q, revision=preview['target']['revision'], text='Keep my draft')

            async def normal(q):
                preview = await coordinator.request('preview', q)
                assert 'approval' not in preview and 'question' not in preview
                intent = await coordinator.request('prepare', draft(q, preview))
                assert intent['state'] == 'prepared'
                cancelled = await coordinator.request('cancel', dict(owner, reader_epoch=q['reader_epoch'], intent=intent['intent']))
                assert cancelled['state'] == 'cancelled'

            old = await query('b')
            partial = await coordinator.request('preview', old)
            assert partial['approval']['state'] == 'terminal' and not approvals[bridge].tokens
            with pytest.raises(mobile.InputRefused, match='input_target_changed'):
                await coordinator.request('prepare', draft(old, partial))
            assert len(inspections) == 1

            if mode == 'expired-editor':
                now[0] += 31
                reason = 'input_choice_unavailable'
            else:
                now[0] += 1
                reason = 'input_target_changed'
                replacement = bridge_fixture(tmp_path)
                if mode == 'replacement':
                    current = replacement
                    attach(current)
                else:
                    current._incarnation = replacement._incarnation

            with pytest.raises(mobile.InputRefused, match=reason):
                await coordinator.request('prepare', draft(old, partial))
            screen = '› A new draft'
            await normal(await query('c'))
            assert len(inspections) == (2 if mode == 'expired-editor' else 1), 'lease recheck mismatch'
            # A verified live editor ends the hold; after these readers expire,
            # another reader needs no stale approval reinspection.
            now[0] += 31
            prior = len(inspections)
            await normal(await query('d'))
            assert len(inspections) == prior
            if mode == 'replacement':
                # The old bridge remains alive until explicitly closed. Its hold
                # cannot contaminate the new bridge or vanish on mere omission.
                assert len(coordinator._mcp_holds) == 1
                assert next(iter(coordinator._mcp_holds.values()))() is bridge
                bridge._closed = True
                await coordinator.request('capability', {k: owner[k] for k in ('contract', 'owner', 'reader_epoch')})
            assert not coordinator._mcp_holds
            assert all(not approval.tokens for approval in approvals.values())
        finally:
            coordinator.close()

    asyncio.run(run())


@pytest.mark.parametrize('mode', ['rollback', 'shutdown'])
def test_mcp_hold_survives_temporary_disable_but_not_shutdown(tmp_path, mode):
    import mobile_input as mobile
    from reader_approval import ApprovalCoordinator
    from test_reader_approval import MCP

    async def run():
        bridge = bridge_fixture(tmp_path)
        screen = '› A new draft'
        now = [0.0]
        clears = []
        inspections = []

        class Resolver:
            def read(self, b, p, deadline):
                return dict(session='FixtureCurie', pane_id=p, incarnation=b._incarnation, height=24)

        async def capture(*args, **kwargs):
            return SimpleNamespace(lines=screen.splitlines())

        async def capture_approval(pane, **kwargs):
            inspections.append(pane)
            return dict(text=screen, command='codex', identity=['$2', pane])

        async def wrong_route(*args, **kwargs):
            pytest.fail('preview and prepare must never send or approve')

        bridge.capture_mobile_preview = capture
        bridge.approval_capture_locked = capture_approval
        bridge.send_confirmed_input = bridge.approval_keys_locked = wrong_route
        approval = ApprovalCoordinator(bridge)
        coordinator = mobile.InputCoordinator(Resolver(), lambda name: asyncio.sleep(0, bridge),
                                              enabled=True, clock=lambda: now[0], approval_for=lambda _: approval,
                                              session_controls=SimpleNamespace(clear=lambda: clears.append(True)))
        try:
            owner = dict(contract=mobile.CONTRACT, owner='fixture@example.invalid', reader_epoch='b' * 32)
            owner['epoch'] = (await coordinator.request('capability', owner))['epoch']

            async def query(reader):
                scope = dict(owner, reader_epoch=reader * 32)
                target = (await coordinator.request('targets', dict(scope, name='FixtureCurie')))['targets'][0]
                return dict(scope, choice=target['choice'])

            def draft(q, preview):
                return dict(q, revision=preview['target']['revision'], text='Keep my draft')

            old = await query('b')
            editor = await coordinator.request('preview', old)
            intent = await coordinator.request('prepare', draft(old, editor))
            assert intent['state'] == 'prepared'
            screen = MCP.replace('message_id: 9', 'message_id: {"nested": [1]}')
            partial = await coordinator.request('preview', old)
            assert partial['approval']['state'] == 'terminal' and not approval.tokens
            assert len(inspections) == 1

            if mode == 'shutdown':
                coordinator.close()
            else:
                coordinator.set_enabled(False)
            assert not coordinator.enabled and not coordinator.choices and clears == [True]
            receipt = coordinator.intents[intent['intent']]
            assert receipt['state'] == 'cancelled' and receipt['descriptor'] is None and receipt['text'] is None
            if mode == 'shutdown':
                assert not coordinator._mcp_holds
                return

            # Model the failed Settings change restoring the adapter, not a real setting change.
            coordinator.set_enabled(True)
            now[0] += 31
            screen = ''
            with pytest.raises(mobile.InputRefused, match='input_choice_unavailable'):
                await coordinator.request('prepare', draft(old, partial))
            fresh = await query('c')
            redraw = await coordinator.request('preview', fresh)
            for request in (draft(fresh, redraw), dict(draft(fresh, redraw), question={'token': 'a' * 32, 'choice': 1})):
                with pytest.raises(mobile.InputRefused, match='input_target_changed'):
                    await coordinator.request('prepare', request)
            assert redraw['approval']['state'] == 'terminal' and 'token' not in redraw['approval']
            assert 'choices' not in redraw['approval'] and not approval.tokens
            assert set(coordinator.intents) == {intent['intent']}

            screen = '› A new draft'
            resumed = await coordinator.request('preview', fresh)
            assert 'approval' not in resumed and 'question' not in resumed
            next_intent = await coordinator.request('prepare', draft(fresh, resumed))
            assert next_intent['state'] == 'prepared' and next_intent['intent'] != intent['intent']
            cancelled = await coordinator.request('cancel', dict(owner, reader_epoch='c' * 32,
                                                                  intent=next_intent['intent']))
            assert cancelled['state'] == 'cancelled'
            assert not approval.tokens
        finally:
            coordinator.close()

    asyncio.run(run())


def test_late_mcp_inspection_cannot_restore_closed_hold(tmp_path):
    import mobile_input as mobile
    from reader_approval import ApprovalCoordinator, codex_mcp_review_candidate
    from test_reader_approval import MCP

    async def run():
        bridge = bridge_fixture(tmp_path)
        partial = MCP.replace('message_id: 9', 'message_id: {"nested": [1]}')
        truncated = partial.rsplit('\n', 1)[0]
        assert not codex_mcp_review_candidate(truncated)
        assert mobile.question_candidate(truncated)
        entered, release = asyncio.Event(), asyncio.Event()
        task = None

        class Resolver:
            def read(self, b, p, deadline):
                return dict(session='FixtureCurie', pane_id=p, incarnation=b._incarnation, height=24)

        async def capture(*args, **kwargs):
            return SimpleNamespace(lines=truncated.splitlines())

        async def capture_approval(pane, **kwargs):
            entered.set()
            await release.wait()
            return dict(text=partial, command='codex', identity=['$2', pane])

        async def wrong_route(*args, **kwargs):
            pytest.fail('a late preview must never send or approve')

        bridge.capture_mobile_preview = capture
        bridge.approval_capture_locked = capture_approval
        bridge.send_confirmed_input = bridge.approval_keys_locked = wrong_route
        approval = ApprovalCoordinator(bridge)
        coordinator = mobile.InputCoordinator(Resolver(), lambda name: asyncio.sleep(0, bridge),
                                              enabled=True, approval_for=lambda _: approval)
        try:
            scope = dict(contract=mobile.CONTRACT, owner='fixture@example.invalid', reader_epoch='b' * 32)
            scope['epoch'] = (await coordinator.request('capability', scope))['epoch']
            target = (await coordinator.request('targets', dict(scope, name='FixtureCurie')))['targets'][0]
            query = dict(scope, choice=target['choice'])
            old = coordinator.choices[target['choice']]
            task = asyncio.create_task(coordinator.request('preview', query))
            await asyncio.wait_for(entered.wait(), 2)
            assert not coordinator._mcp_holds and not approval.tokens
            coordinator.close()
            assert not coordinator.enabled and not coordinator.choices and not coordinator._mcp_holds
            release.set()
            failure = None
            try:
                await asyncio.wait_for(task, 2)
            except mobile.InputRefused as error:
                failure = error
            assert not coordinator._mcp_holds, 'late shutdown hold revived'
            assert failure is not None and str(failure) == 'input_target_changed'
            assert not coordinator.choices and not coordinator.intents and not approval.tokens
            assert old['proof'] is None and not old.get('terminal_mcp') and not old.get('live_preview')
        finally:
            release.set()
            if task is not None:
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            coordinator.close()

    asyncio.run(run())


@pytest.mark.parametrize('composer_index,clipped', [(0, False), (1, False), (1, True)],
                         ids=['expand-button', 'no-expand-button', 'clipped-bottom'])
def test_dsh_phone_preview_clears_after_native_approval_closes(tmp_path, composer_index, clipped):
    import mobile_input as mobile
    from reader_approval import ApprovalCoordinator
    from test_reader_approval import DSH_APPROVAL, DSH_COMPOSERS

    async def scenario():
        bridge=bridge_fixture(tmp_path)
        # The header survives the viewport, with the command and choices cut off.
        screen=DSH_APPROVAL.split('    Allow this operation with')[0]+'      printf …'

        class Resolver:
            def read(self, b, p, deadline):
                return {'session':'FixtureCurie','pane_id':p,'incarnation':b._incarnation,'height':24}

        async def capture_preview(*args, **kwargs):
            return SimpleNamespace(lines=screen.splitlines())

        async def capture_approval(pane):
            return dict(text=screen, command='node', identity=['$2', pane])

        async def get_bridge(name):
            return bridge if name=='FixtureCurie' else None

        async def harness(pane):
            return 'dsh'

        bridge.capture_mobile_preview=capture_preview
        bridge.approval_capture_locked=capture_approval
        approval=ApprovalCoordinator(bridge,harness_resolver=harness)
        coordinator=mobile.InputCoordinator(Resolver(),get_bridge,enabled=True,approval_for=lambda _:approval)
        try:
            scope={'contract':mobile.CONTRACT,'owner':'fixture@example.invalid','reader_epoch':'b'*32}
            scope['epoch']=(await coordinator.request('capability',scope))['epoch']
            target=(await coordinator.request('targets',dict(scope,name='FixtureCurie')))['targets'][0]
            preview=await coordinator.request('preview',dict(scope,choice=target['choice']))
            assert preview['approval']==dict(state='terminal',title='dsh approval',body='',reason='',
                                              message='Approval needs terminal review')
            assert 'question' not in preview
            with pytest.raises(mobile.InputRefused,match='input_target_changed'):
                await coordinator.request('prepare',dict(scope,choice=target['choice'],
                    revision=preview['target']['revision'],text='Yes, allow once',
                    question={'token':'a'*32,'choice':1}))
            assert not coordinator.intents and not approval.tokens

            # The update keeps the raw terminal preview and clears the card.
            composer = DSH_COMPOSERS[composer_index]
            if clipped:
                composer = composer.rsplit('\n', 1)[0]
            screen=DSH_APPROVAL+'\n'+composer
            closed=await coordinator.request('preview',dict(scope,choice=target['choice']))
            assert 'approval' not in closed and 'question' not in closed
            assert '⌸ ❯' in closed['text']
            assert not coordinator.intents and not approval.tokens
        finally:
            coordinator.close()

    asyncio.run(scenario())



@pytest.mark.parametrize('harness,body,reason,state,message', [
    ('claude', 'x' * 8193, 'hook', 'terminal', 'too long'),
    ('hermes', 'printf fixture', 'x' * 4096, 'ready', ''),
    ('hermes', 'printf fixture', 'x' * 4097, 'terminal', 'complete request'),
    ('hermes', 'printf fixture', '🚀' * 4096, 'terminal', 'complete request'),
    ('hermes', 'printf fixture', '🚀' * 4097, 'terminal', 'complete request'),
], ids=['overlong-body', 'reason-fits', 'overlong-reason', 'four-byte-4096', 'four-byte-4097'])
def test_mobile_approval_requires_complete_body_and_reason(tmp_path, harness, body, reason, state, message):
    import mobile_input as mobile

    async def scenario():
        bridge = bridge_fixture(tmp_path)
        class Resolver:
            def read(self, b, p, deadline):
                return {'session': 'FixtureCurie', 'pane_id': '%3',
                        'incarnation': bridge._incarnation, 'height': 24}
            @contextlib.contextmanager
            def admission(self, row, deadline): yield row['proof']
        class Permission:
            async def inspect(self, *_):
                return dict(state='ready', kind='permission', harness=harness, token='a' * 32, title='Fixture command',
                            body=body, reason=reason, choices=[dict(id=1, label='Yes')],
                            selected=1, default=1)
            async def answer(self, *a, **kw): raise AssertionError('must not answer')
        async def capture(*a, **kw): return SimpleNamespace(lines=['Do you want to proceed?', ' ❯ 1. Yes'])
        async def get_bridge(name): return bridge if name == 'FixtureCurie' else None
        bridge.capture_mobile_preview = capture
        coordinator = mobile.InputCoordinator(Resolver(), get_bridge, enabled=True,
                                              approval_for=lambda _: Permission())
        scope = {'contract': mobile.CONTRACT, 'owner': 'fixture@example.invalid', 'reader_epoch': 'b' * 32}
        scope['epoch'] = (await coordinator.request('capability', scope))['epoch']
        target = (await coordinator.request('targets', dict(scope, name='FixtureCurie')))['targets'][0]
        query = dict(scope, choice=target['choice'])
        preview = await coordinator.request('preview', query)
        card = preview['approval']
        assert card['state'] == state and 'question' not in preview
        if len(reason.encode('utf-8')) >= mobile.MAX_JSON_BYTES:
            clipped = card['reason'].removesuffix('…')
            assert 0 < len(clipped) < 4096 and reason.startswith(clipped)
            assert card['reason'] == clipped + '…'
            assert len(mobile.encode_json(preview)) <= mobile.MAX_JSON_BYTES
        else:
            assert card['reason'] == reason[:4096]
        if state == 'terminal':
            assert message in card['message']
            assert 'token' not in card and 'choices' not in card
            with pytest.raises(mobile.InputRefused):
                await coordinator.request('prepare', dict(query, revision=preview['target']['revision'],
                    text='Yes', question={'token': 'a' * 32, 'choice': 1}))
        else:
            assert card['token'] == 'a' * 32
            assert card['body'] == body
        coordinator.close()
    asyncio.run(scenario())



@pytest.mark.parametrize('feature', [None, '1'])
@pytest.mark.parametrize('state,reason', [
    ('refused', 'editor-not-empty'), ('refused', 'unlisted-diagnostic'),
    ('accepted', None), ('drafted', 'screen-changed-before-key'), ('unknown', 'editor-not-empty'),
])
def test_queue_reasons_only_for_negotiated_refusals(tmp_path, feature, state, reason):
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer
    import mobile_input as mobile

    async def scenario():
        bridge = bridge_fixture(tmp_path)
        calls = []

        class Resolver:
            def read(self, *_):
                return dict(session=bridge.config.session, pane_id='%3', incarnation=bridge._incarnation,
                            width=80, height=24)

        async def get_bridge(name):
            return bridge

        async def capture(*args, **kwargs):
            return SimpleNamespace(lines=['Fixture editor'])

        async def send(pane, text, *, diagnostics, mode, **kwargs):
            calls.append((mode, text))
            diagnostics.update(reason=reason, input_state='private')
            return state

        bridge.capture_mobile_preview = capture
        bridge.send_confirmed_input = send
        coordinator = mobile.InputCoordinator(Resolver(), get_bridge, enabled=True)
        app = web.Application()
        mobile.install_routes(app, coordinator)
        scope = dict(contract=mobile.CONTRACT, epoch=coordinator.epoch, owner='fixture@example.invalid',
                     reader_epoch='b' * 32)
        targets = await coordinator.request('targets', dict(scope, name=bridge.config.session))
        choice = targets['targets'][0]['choice']
        preview = await coordinator.request('preview', dict(scope, choice=choice))
        payload = dict(scope, action='queue', choice=choice, revision=preview['target']['revision'], text='Example')
        async with TestClient(TestServer(app, host='127.0.0.1')) as client:
            headers = {'Origin': f'http://127.0.0.1:{client.server.port}', 'X-ORRERY-Mobile-Contract': mobile.CONTRACT}
            if feature:
                headers['X-ORRERY-Mobile-Queue-Reason'] = feature
            async with client.post('/_mobile/terminal/queue', json=payload, headers=headers) as response:
                expected = dict(contract=mobile.CONTRACT, epoch=coordinator.epoch, state=state)
                if feature and state == 'refused':
                    expected['error'] = 'editor-not-empty' if reason == 'editor-not-empty' else 'input_unavailable'
                assert await response.json() == expected
        assert calls == [('queue', 'Example')]

    asyncio.run(scenario())


def test_steer_mobile_http_capability_pins_review_mode_and_commits_once(tmp_path):
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer
    import mobile_input as mobile

    async def scenario():
        agent = 'FixtureAgent'
        bridge = bridge_fixture(tmp_path, name=agent)
        proof = {'session': agent, 'pane_id': '%3', 'incarnation': bridge._incarnation, 'height': 24}
        entered, acknowledge = asyncio.Event(), asyncio.Event()
        calls = []

        class Resolver:
            def read(self, *_):
                return proof

            @contextlib.contextmanager
            def admission(self, descriptor, deadline):
                assert descriptor['proof'] == proof
                yield proof

        async def get_bridge(name):
            return bridge if name == agent else None

        async def capture(*args, **kwargs):
            return SimpleNamespace(lines=['Fixture editor'])

        async def send(pane, text, *, admission, valid, claim, deadline, mode, diagnostics):
            assert valid() and claim()
            with admission(deadline):
                calls.append((pane, text, mode))
            entered.set()
            await acknowledge.wait()
            return 'accepted'

        bridge.capture_mobile_preview = capture
        bridge.send_confirmed_input = send
        coordinator = mobile.InputCoordinator(Resolver(), get_bridge, enabled=True)
        app = web.Application()
        mobile.install_routes(app, coordinator)
        scope = dict(contract=mobile.CONTRACT, owner='fixture@example.invalid', reader_epoch='b' * 32)

        async with TestClient(TestServer(app, host='127.0.0.1')) as client:
            headers = {'Origin': f'http://127.0.0.1:{client.server.port}', 'Content-Type': 'application/json',
                       'X-ORRERY-Mobile-Contract': mobile.CONTRACT}

            async def request(operation, fields=None, *, feature=None, status=200):
                extra = {'X-ORRERY-Mobile-Steer': feature} if feature is not None else {}
                body = json.dumps(dict(scope, **(fields or {})))
                async with client.post(f'/_mobile/terminal/{operation}', data=body, headers={**headers, **extra}) as response:
                    assert response.status == status, await response.text()
                    return await response.json()

            legacy = await request('capability')
            assert 'steer' not in legacy
            await request('capability', feature='0', status=403)
            feature = await request('capability', feature='1')
            assert feature == {**legacy, 'steer': True}
            scope['epoch'] = feature['epoch']
            listed = await request('targets', {'name': agent})
            choice = listed['targets'][0]['choice']
            preview = await request('preview', {'choice': choice})
            plain = dict(choice=choice, revision=preview['target']['revision'], text='Check timeout first')
            old = await request('prepare', plain)
            assert 'mode' not in old
            await request('cancel', {'intent': old['intent']})

            steer = {**plain, 'mode': 'steer'}
            await request('prepare', steer, status=403)
            await request('prepare', dict(steer, text='/steer already wrapped'), feature='1', status=403)
            await request('prepare', dict(steer, question={}), feature='1', status=403)
            await request('prepare', dict(steer, mode='sendNow'), feature='1', status=403)
            prepared = await request('prepare', steer, feature='1')
            assert prepared['mode'] == 'steer' and prepared['text'] == plain['text']
            commit = {key: prepared[key] for key in ('intent', 'confirmation')}
            await request('commit', commit, status=403)
            await request('commit', dict(commit, mode='steer'), feature='1', status=403)
            send_task = asyncio.create_task(request('commit', commit, feature='1'))
            await asyncio.wait_for(entered.wait(), 1)
            duplicate = await request('commit', commit, feature='1')
            assert duplicate['state'] == 'pending' and duplicate['mode'] == 'steer'
            acknowledge.set()
            accepted = await send_task
            assert accepted['state'] == 'accepted' and accepted['mode'] == 'steer'
            assert await request('commit', commit, feature='1') == accepted
            assert calls == [('%3', plain['text'], 'steer')]

    asyncio.run(scenario())



def test_newline_is_allowed_only_for_body_text():
    import mobile_input as mobile
    assert mobile.validate_text('a\nb', allow_newline=True) == b'a\nb'
    with pytest.raises(mobile.InputRefused):
        mobile.validate_text('a\nb')
    for text in ('a\rb', 'a\tb', 'a\x00b', 'a\x1bb', 'a\x85b', 'a\u2028b', 'a\u202eb', '\ud800'):
        with pytest.raises(mobile.InputRefused):
            mobile.validate_text(text, allow_newline=True)


def test_prepare_allows_newline_for_a_body_but_not_for_steer(tmp_path):
    import importlib
    import contextlib
    import asyncio
    import time
    from types import SimpleNamespace
    mobile = importlib.import_module('mobile_input')

    async def scenario():
        bridge = bridge_fixture(tmp_path)
        sent = []

        class Resolver:
            def read(self, b, p, deadline):
                assert b is bridge and p == '%3'
                return {'session': 'FixtureCurie', 'pane_id': '%3', 'incarnation': bridge._incarnation, 'height': 24}

            @contextlib.contextmanager
            def admission(self, row, deadline):
                assert self.read(row['bridge'], row['pane_id'], deadline) == row['proof']
                yield row['proof']

        async def capture(*args, **kwargs):
            return SimpleNamespace(lines=['❯ '])

        async def send(p, text, **kwargs):
            if not kwargs['valid']() or not kwargs['claim']():
                return 'refused'
            with kwargs['admission'](time.monotonic() + 1):
                pass
            sent.append((p, text))
            return 'accepted'

        async def get_bridge(name):
            return bridge if name == 'FixtureCurie' else None

        bridge.capture_mobile_preview = capture
        bridge.send_confirmed_input = send
        coordinator = mobile.InputCoordinator(Resolver(), get_bridge, enabled=True)
        scope = {'contract': mobile.CONTRACT, 'owner': 'fixture@example.invalid', 'reader_epoch': 'b' * 32}
        scope['epoch'] = (await coordinator.request('capability', scope))['epoch']
        target = (await coordinator.request('targets', dict(scope, name='FixtureCurie')))['targets'][0]
        preview = await coordinator.request('preview', dict(scope, choice=target['choice']))
        args = dict(scope, choice=target['choice'], revision=preview['target']['revision'])
        with pytest.raises(mobile.InputRefused):
            await coordinator.request('prepare', dict(args, text='one\ntwo', mode='steer'))
        prepared = await coordinator.request('prepare', dict(args, text='one\ntwo'))
        commit = dict(scope, intent=prepared['intent'], confirmation=prepared['confirmation'])
        assert (await coordinator.request('commit', commit))['state'] == 'accepted'
        assert sent == [('%3', 'one\ntwo')]
        coordinator.close()

    asyncio.run(scenario())


def test_overlong_permission_is_terminal_not_ready(tmp_path):
    import mobile_input as mobile

    async def scenario():
        bridge = bridge_fixture(tmp_path)
        class Resolver:
            def read(self, b, p, deadline):
                return {'session': 'FixtureCurie', 'pane_id': '%3',
                        'incarnation': bridge._incarnation, 'height': 24}
            @contextlib.contextmanager
            def admission(self, row, deadline): yield row['proof']
        class Permission:
            async def inspect(self, *_):
                return dict(state='ready', kind='permission', token='a' * 32, title='Bash command',
                            body='x' * 8193, reason='hook', choices=[dict(id=1, label='Yes')],
                            selected=1, default=1)
            async def answer(self, *a, **kw): raise AssertionError('must not answer')
        async def capture(*a, **kw): return SimpleNamespace(lines=['Do you want to proceed?', ' ❯ 1. Yes'])
        async def get_bridge(name): return bridge if name == 'FixtureCurie' else None
        bridge.capture_mobile_preview = capture
        coordinator = mobile.InputCoordinator(Resolver(), get_bridge, enabled=True,
                                              approval_for=lambda _: Permission())
        scope = {'contract': mobile.CONTRACT, 'owner': 'fixture@example.invalid', 'reader_epoch': 'b' * 32}
        scope['epoch'] = (await coordinator.request('capability', scope))['epoch']
        target = (await coordinator.request('targets', dict(scope, name='FixtureCurie')))['targets'][0]
        preview = await coordinator.request('preview', dict(scope, choice=target['choice']))
        assert preview['approval']['state'] == 'terminal'
        assert 'too long' in preview['approval']['message']
        assert 'token' not in preview['approval'] and 'question' not in preview
        coordinator.close()

    asyncio.run(scenario())


@pytest.mark.parametrize('case', [
    'accepted-claude',
    'accepted-codex',
    'accepted-dsh',
    'accepted-hermes',
    'accepted-agy',
    'legacy-multipane-without-ref',
    'targets-missing-header',
    'targets-project-scope',
    'targets-wrong-agent-id',
    'targets-wrong-instance-id',
    'targets-duplicate-name',
    'targets-duplicate-ref',
    'targets-not-running',
    'targets-retired-but-alive',
    'targets-mail-linked-false',
    'targets-mail-linked-missing',
    'targets-observation-unobserved',
    'targets-observation-missing',
    'targets-agents-scope-mismatch',
    'targets-agents-scope-mode-missing',
    'targets-agents-instance-missing',
    'targets-multipane-ambiguous',
    'preview-multipane-drift',
    'preview-reregistered-drift',
    'prepare-multipane-drift',
    'prepare-reregistered-drift',
    'commit-reregistered-drift',
    'commit-project-scope-drift',
    'commit-multipane-drift',
    'commit-mid-send-multipane-drift',
    'commit-pane-birth-drift',
])
def test_legacy_instance_identity_end_to_end_and_fail_closed(tmp_path, monkeypatch, case):
    import orrery_backend as ob
    import mobile_input as mobile
    from aiohttp import ClientSession, web

    class Boundary:
        shared = None
        transport = None
        home = tmp_path

    monkeypatch.setattr(ob, 'LegacyTargetBoundary', Boundary)

    roster_id = '01234567-89ab-cdef-0123-456789abcdef'
    instance = roster_id.replace('-', '')
    harness_map = {
        'claude': ('claude-code', 'anthropic'),
        'codex': ('codex', 'openai'),
        'dsh': ('dsh', 'dsh'),
        'hermes': ('hermes', 'hermes'),
        'agy': ('agy', 'google'),
    }
    harness_key = case.split('-', 1)[1] if case.startswith('accepted-') else 'codex'
    program, provider = harness_map[harness_key]

    async def scenario():
        bridge = bridge_fixture(tmp_path, name='FixtureAgent')
        facts = {'birth': 'one'}
        sent = []
        agent_row = {
            'name': 'FixtureAgent',
            'running': case != 'targets-not-running',
            'retired': False,
            'retired_but_alive': case == 'targets-retired-but-alive',
            'observation': {'state': 'unknown' if case == 'targets-observation-unobserved' else 'observed'},
            'category': 'agent',
            'program': program,
            'provider': provider,
            'mail_linked': False if case == 'targets-mail-linked-false' else True,
            'mail_instance_id': roster_id,
            'mail_agent_id': 17,
        }
        if case == 'targets-mail-linked-missing':
            agent_row.pop('mail_linked')
        if case == 'targets-observation-missing':
            agent_row.pop('observation')
        telemetry_state = {
            'scope': 'history' if case == 'targets-agents-scope-mismatch' else 'live',
            'scope_mode': (
                None if case == 'targets-agents-scope-mode-missing'
                else 'project' if case == 'targets-project-scope' else 'instance'
            ),
            'mail_instance_id': None if case == 'targets-agents-instance-missing' else roster_id,
            'agents': [agent_row],
        }
        if case == 'targets-duplicate-name':
            telemetry_state['agents'].append(dict(agent_row, mail_agent_id=18))
        if case == 'targets-duplicate-ref':
            telemetry_state['agents'].append(dict(agent_row, name='Other', mail_instance_id=instance))

        class Resolver:
            def __init__(self, boundary):
                self.fresh = False

            def read(self, b, p, deadline, *, single_pane=False):
                assert b is bridge and p in bridge.panes and single_pane is (case != 'legacy-multipane-without-ref')
                return {
                    'session': 'FixtureAgent',
                    'pane_id': p,
                    'incarnation': bridge._incarnation,
                    'birth': facts['birth'],
                    'height': 24,
                }

            @contextlib.contextmanager
            def admission(self, row, deadline):
                if self.read(row['bridge'], row['pane_id'], deadline, single_pane=row.get('ref') is not None) != row['proof']:
                    raise mobile.InputRefused('input_target_changed')
                yield row['proof']

        monkeypatch.setattr(mobile, 'PaneResolver', Resolver)

        async def capture(*args, **kwargs):
            return SimpleNamespace(lines=['❯ '])

        async def send(pane, text, *, admission, valid, claim, deadline, submit_deadline=None, mode=None, diagnostics=None):
            if not valid():
                if diagnostics is not None:
                    diagnostics['reason'] = 'input_target_changed'
                return 'refused'
            with admission(deadline):
                if case == 'commit-mid-send-multipane-drift':
                    bridge.panes['%4'] = PaneInfo('%4', '@1', '$2', '0', '1', 80, 24, False, 'Split', 'fixture')
                if not valid() or not claim():
                    if diagnostics is not None:
                        diagnostics['reason'] = 'input_target_changed'
                    return 'refused'
                sent.append((pane, text))
            return 'accepted'

        bridge.capture_mobile_preview = capture
        bridge.send_confirmed_input = send

        dash_app = web.Application()
        relay_seen = []
        version_calls = 0
        agents_calls = 0

        async def version_handler(request):
            nonlocal version_calls
            version_calls += 1
            if case == 'targets-project-scope':
                return web.json_response({'api': 75, 'scope_mode': 'project'})
            return web.json_response({'api': 75, 'scope_mode': 'instance', 'mail_instance_id': instance})

        async def agents_handler(request):
            nonlocal agents_calls
            agents_calls += 1
            assert request.query.get('scope') == 'live'
            body = {'agents': telemetry_state['agents']}
            if telemetry_state.get('scope') is not None:
                body['scope'] = telemetry_state['scope']
            if telemetry_state.get('scope_mode') is not None:
                body['scope_mode'] = telemetry_state['scope_mode']
            if telemetry_state.get('mail_instance_id') is not None:
                body['mail_instance_id'] = telemetry_state['mail_instance_id']
            return web.json_response(body)

        async def peer_relay_handler(request):
            relay_seen.append(request.headers.get('X-ORRERY-Mobile-Instance-Identity'))
            return web.json_response({'ok': True})

        dash_app.router.add_get('/api/version', version_handler)
        dash_app.router.add_get('/api/agents', agents_handler)
        dash_app.router.add_get('/api/peer-relay/{machine}/{tail:.+}', peer_relay_handler)

        dash_runner = web.AppRunner(dash_app, access_log=None)
        await dash_runner.setup()
        dash_site = web.TCPSite(dash_runner, '127.0.0.1', 0)
        await dash_site.start()
        dash_port = dash_site._server.sockets[0].getsockname()[1]
        monkeypatch.setattr(ob, 'DASHBOARD_URL', f'http://127.0.0.1:{dash_port}')

        app = ob.create_app(Boundary(), mobile_input_enabled=True)
        app.cleanup_ctx.clear()
        app[ob.HTTP_SESSION_KEY] = ClientSession()
        app[ob.BRIDGE_MANAGER_KEY] = SimpleNamespace(states={'FixtureAgent': SimpleNamespace(bridge=bridge)})

        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, '127.0.0.1', 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]

        try:
            async with ClientSession() as client:
                base_headers = {
                    'Origin': f'http://127.0.0.1:{port}',
                    'Content-Type': 'application/json',
                    'X-ORRERY-Mobile-Contract': mobile.CONTRACT,
                }
                scope = {'contract': mobile.CONTRACT, 'owner': 'fixture@example.invalid', 'reader_epoch': 'b' * 32}

                async def post(op, fields=None, *, identity_hdr='1'):
                    hdrs = dict(base_headers)
                    if identity_hdr is not None:
                        hdrs['X-ORRERY-Mobile-Instance-Identity'] = identity_hdr
                    async with client.post(
                        f'http://127.0.0.1:{port}/_mobile/terminal/{op}',
                        data=json.dumps(dict(scope, **(fields or {}))),
                        headers=hdrs,
                    ) as resp:
                        return resp.status, await resp.json()

                # proxy_peer_relay forwards X-ORRERY-Mobile-Instance-Identity.
                async with client.get(
                    f'http://127.0.0.1:{port}/telemetry/peer-relay/peer/view/terminal',
                    headers={'X-ORRERY-Mobile-Instance-Identity': '1'},
                ) as resp:
                    assert resp.status == 200
                    assert relay_seen == ['1']

                # Capability without opt-in header preserves exact legacy shape.
                st, plain_cap = await post('capability', identity_hdr=None)
                assert st == 200 and plain_cap['api'] == 31 and plain_cap['supported'] == 'legacy-managed-pane'
                assert 'instance_identity' not in plain_cap

                # Invalid opt-in header is denied.
                st, _ = await post('capability', identity_hdr='0')
                assert st == 403
                st, _ = await post('session', {'action': 'view', 'name': 'FixtureAgent', 'epoch': plain_cap['epoch']}, identity_hdr='1')
                assert st == 403

                # Capability with opt-in header declares instance_identity only when Telemetry is instance-scoped.
                st, cap = await post('capability', identity_hdr='1')
                assert st == 200 and cap['api'] == 31 and cap['supported'] == 'legacy-managed-pane'
                if case == 'targets-project-scope':
                    assert 'instance_identity' not in cap
                else:
                    assert cap.get('instance_identity') is True
                assert version_calls == 1

                scope['epoch'] = cap['epoch']
                ref = {'mail_instance_id': instance, 'mail_agent_id': 17}

                if case == 'legacy-multipane-without-ref':
                    bridge.panes['%4'] = PaneInfo('%4', '@1', '$2', '0', '1', 80, 24, False, 'Split', 'fixture')
                    st, listed = await post('targets', {'name': 'FixtureAgent'}, identity_hdr=None)
                    assert st == 200 and len(listed['targets']) == 2
                    assert all('mail_instance_id' not in t and 'mail_agent_id' not in t for t in listed['targets'])
                    choice = listed['targets'][0]['choice']
                    st, preview = await post('preview', {'choice': choice}, identity_hdr=None)
                    assert st == 200
                    st, prepared = await post('prepare', {'choice': choice, 'revision': preview['target']['revision'], 'text': 'hello'}, identity_hdr=None)
                    assert st == 200
                    st, committed = await post('commit', {'intent': prepared['intent'], 'confirmation': prepared['confirmation']}, identity_hdr=None)
                    assert st == 200 and committed['state'] == 'accepted' and sent == [('%3', 'hello')]
                    assert version_calls == 1 and agents_calls == 0
                    return

                if case == 'targets-multipane-ambiguous':
                    bridge.panes['%4'] = PaneInfo('%4', '@1', '$2', '0', '1', 80, 24, False, 'Split', 'fixture')

                req_ref = dict(ref)
                if case == 'targets-wrong-agent-id':
                    req_ref['mail_agent_id'] = 99
                elif case == 'targets-wrong-instance-id':
                    req_ref['mail_instance_id'] = 'f' * 32

                st, listed = await post(
                    'targets',
                    {'name': 'FixtureAgent', **req_ref},
                    identity_hdr=None if case == 'targets-missing-header' else '1',
                )
                if case.startswith('targets-'):
                    assert st == 403 and sent == []
                    return

                assert st == 200 and listed['truncated'] is False and len(listed['targets']) == 1
                target = listed['targets'][0]
                assert target['mail_instance_id'] == instance and target['mail_agent_id'] == 17
                choice = target['choice']

                if case == 'preview-multipane-drift':
                    bridge.panes['%4'] = PaneInfo('%4', '@1', '$2', '0', '1', 80, 24, False, 'Split', 'fixture')
                elif case == 'preview-reregistered-drift':
                    agent_row['mail_agent_id'] = 18

                st, preview = await post('preview', {'choice': choice})
                if case.startswith('preview-'):
                    assert st == 403 and sent == []
                    return
                assert st == 200
                assert preview['target']['mail_instance_id'] == instance and preview['target']['mail_agent_id'] == 17

                if case == 'prepare-multipane-drift':
                    bridge.panes['%4'] = PaneInfo('%4', '@1', '$2', '0', '1', 80, 24, False, 'Split', 'fixture')
                elif case == 'prepare-reregistered-drift':
                    agent_row['mail_agent_id'] = 18

                st, prepared = await post('prepare', {'choice': choice, 'revision': preview['target']['revision'], 'text': 'hello'})
                if case.startswith('prepare-'):
                    assert st == 403 and sent == []
                    return
                assert st == 200 and prepared['state'] == 'prepared'
                assert prepared['target']['mail_instance_id'] == instance and prepared['target']['mail_agent_id'] == 17

                if case == 'commit-reregistered-drift':
                    agent_row['mail_agent_id'] = 18
                elif case == 'commit-project-scope-drift':
                    telemetry_state['scope_mode'] = 'project'
                elif case == 'commit-multipane-drift':
                    bridge.panes['%4'] = PaneInfo('%4', '@1', '$2', '0', '1', 80, 24, False, 'Split', 'fixture')
                elif case == 'commit-pane-birth-drift':
                    facts['birth'] = 'two'

                st, committed = await post('commit', {'intent': prepared['intent'], 'confirmation': prepared['confirmation']})
                assert st == 200
                # Verification after capability uses /api/agents?scope=live directly without /api/version.
                assert version_calls == 1 and agents_calls >= 5
                if case.startswith('commit-'):
                    assert committed['state'] == 'refused' and sent == []
                else:
                    assert committed['state'] == 'accepted' and sent == [('%3', 'hello')]
                    assert committed['target']['mail_instance_id'] == instance and committed['target']['mail_agent_id'] == 17
        finally:
            await app[ob.HTTP_SESSION_KEY].close()
            await runner.cleanup()
            await dash_runner.cleanup()

    asyncio.run(scenario())


@pytest.mark.parametrize('case', [
    'commit-lock-wait-reregistered',
    'commit-post-paste-pre-enter-reregistered',
    'commit-post-paste-pre-enter-project-scope',
    'keys-pre-effect-reregistered',
    'interrupt-pre-effect-reregistered',
    'queue-post-paste-pre-submit-scope-drift',
])
def test_legacy_instance_mid_effect_drift_uses_async_recheck_before_proof(tmp_path, monkeypatch, case):
    import orrery_backend as ob
    import mobile_input as mobile
    import pane_submission as submission
    from aiohttp import ClientSession, web

    class Boundary:
        shared = None
        transport = None
        home = tmp_path

    monkeypatch.setattr(ob, 'LegacyTargetBoundary', Boundary)

    instance = '01234567-89ab-cdef-0123-456789abcdef'

    async def scenario():
        bridge = bridge_fixture(tmp_path, name='FixtureAgent')
        if case == 'queue-post-paste-pre-submit-scope-drift':
            from control_server import CommandResult
            draft_state = {'draft': '', 'staged': ''}
            monkeypatch.setattr(submission, 'try_lock', lambda view: os.open(os.devnull, os.O_RDONLY))
            monkeypatch.setattr(bridge, '_read_ready', lambda: None)

            def reply(data):
                args = shlex.split(data.decode())
                verb = args[0]
                lines = []
                if verb == 'display-message':
                    d = draft_state['draft']
                    col = 2 + len(d)
                    lines = [f'/private/fixture/tmux.sock\t42\t%3\t43\t1\t0\t{col}\t1\tcodex\t0\t1:42:%3:$1:@1:43:1:{col}:80:24:0:0:0\t']
                elif verb == 'capture-pane':
                    lines = (['• Working (1s • esc to interrupt)', f'› {draft_state["draft"]}', '', 'gpt-fixture default · Context 100% left']
                             if '-e' in args else ['❯ '])
                elif verb == 'load-buffer':
                    draft_state['staged'] = Path(args[-1]).read_text()
                elif verb == 'paste-buffer':
                    draft_state['draft'] = draft_state['staged']
                future = bridge._pending_blocks.popleft()
                if future is not None:
                    bridge._bounded_blocks.pop(future, None)
                    future.set_result(CommandResult(True, lines))
        else:
            working = ('• Working (1s • esc to interrupt)',) if case == 'interrupt-pre-effect-reregistered' else ()
            reply = composer_replies(bridge, monkeypatch, preview='❯ ', working=working)
        writes = []
        events = []

        agent_row = {
            'name': 'FixtureAgent',
            'running': True,
            'retired': False,
            'retired_but_alive': False,
            'observation': {'state': 'observed'},
            'category': 'agent',
            'program': 'codex',
            'provider': 'openai',
            'mail_linked': True,
            'mail_instance_id': instance,
            'mail_agent_id': 17,
        }
        telemetry_state = {
            'scope': 'live',
            'scope_mode': 'instance',
            'mail_instance_id': instance,
            'agents': [agent_row],
            'agents_calls': 0,
        }

        lock_waits = [0]
        if case == 'commit-lock-wait-reregistered':
            real_try_lock = submission.try_lock

            def delayed_lock(view):
                lock_waits[0] += 1
                if lock_waits[0] == 1:
                    agent_row['mail_agent_id'] = 18
                    return None
                return real_try_lock(view)

            monkeypatch.setattr(submission, 'try_lock', delayed_lock)

        class Resolver:
            def __init__(self, boundary):
                self.fresh = False

            def read(self, b, p, deadline, *, single_pane=False):
                assert b is bridge and p == '%3' and single_pane is True
                return {
                    'session': 'FixtureAgent',
                    'pane_id': '%3',
                    'incarnation': bridge._incarnation,
                    'birth': 'one',
                    'height': 24,
                }

            @contextlib.contextmanager
            def admission(self, row, deadline):
                events.append('admission')
                if self.read(row['bridge'], row['pane_id'], deadline, single_pane=row.get('ref') is not None) != row['proof']:
                    raise mobile.InputRefused('input_target_changed')
                yield row['proof']

        monkeypatch.setattr(mobile, 'PaneResolver', Resolver)

        async def writer(payload, *, before_first=None):
            if before_first is not None:
                before_first()
            writes.append(payload)
            reply(payload)
            if payload.startswith(b'paste-buffer'):
                if case == 'commit-post-paste-pre-enter-reregistered':
                    agent_row['mail_agent_id'] = 18
                elif case in {'commit-post-paste-pre-enter-project-scope', 'queue-post-paste-pre-submit-scope-drift'}:
                    telemetry_state['scope_mode'] = 'project'

        bridge._write_master = writer

        dash_app = web.Application()

        async def version_handler(request):
            return web.json_response({'api': 75, 'scope_mode': 'instance', 'mail_instance_id': instance})

        async def agents_handler(request):
            telemetry_state['agents_calls'] += 1
            events.append('agents')
            # For keys: targets(1), preview(2,3), handler-precheck(4) succeed; call 5 is inside confirmed_key _held_admission.
            # For interrupt: targets(1), preview(2,3), handler-precheck(4), initial-capture(5) succeed; call 6 is right before Escape write.
            if case == 'keys-pre-effect-reregistered' and telemetry_state['agents_calls'] >= 5:
                agent_row['mail_agent_id'] = 18
            elif case == 'interrupt-pre-effect-reregistered' and telemetry_state['agents_calls'] >= 6:
                agent_row['mail_agent_id'] = 18
            return web.json_response({
                'scope': telemetry_state['scope'],
                'scope_mode': telemetry_state['scope_mode'],
                'mail_instance_id': telemetry_state['mail_instance_id'],
                'agents': telemetry_state['agents'],
            })

        dash_app.router.add_get('/api/version', version_handler)
        dash_app.router.add_get('/api/agents', agents_handler)
        dash_runner = web.AppRunner(dash_app, access_log=None)
        await dash_runner.setup()
        dash_site = web.TCPSite(dash_runner, '127.0.0.1', 0)
        await dash_site.start()
        dash_port = dash_site._server.sockets[0].getsockname()[1]
        monkeypatch.setattr(ob, 'DASHBOARD_URL', f'http://127.0.0.1:{dash_port}')

        app = ob.create_app(Boundary(), mobile_input_enabled=True)
        app.cleanup_ctx.clear()
        app[ob.HTTP_SESSION_KEY] = ClientSession()
        app[ob.BRIDGE_MANAGER_KEY] = SimpleNamespace(states={'FixtureAgent': SimpleNamespace(bridge=bridge)})

        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, '127.0.0.1', 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]

        try:
            async with ClientSession() as client:
                scope = {'contract': mobile.CONTRACT, 'owner': 'fixture@example.invalid', 'reader_epoch': 'b' * 32}

                async def post(op, fields=None, *, receipt=False):
                    hdrs = {
                        'Origin': f'http://127.0.0.1:{port}',
                        'Content-Type': 'application/json',
                        'X-ORRERY-Mobile-Contract': mobile.CONTRACT,
                        'X-ORRERY-Mobile-Instance-Identity': '1',
                    }
                    if receipt:
                        hdrs[mobile.RECEIPT_HEADER] = '1'
                    async with client.post(
                        f'http://127.0.0.1:{port}/_mobile/terminal/{op}',
                        data=json.dumps(dict(scope, **(fields or {}))),
                        headers=hdrs,
                    ) as resp:
                        return resp.status, await resp.json()

                st, cap = await post('capability')
                assert st == 200 and cap.get('instance_identity') is True
                scope['epoch'] = cap['epoch']
                st, listed = await post('targets', {'name': 'FixtureAgent', 'mail_instance_id': instance, 'mail_agent_id': 17})
                assert st == 200
                choice = listed['targets'][0]['choice']
                st, preview = await post('preview', {'choice': choice})
                assert st == 200
                rev = preview['target']['revision']

                if case == 'keys-pre-effect-reregistered':
                    st, result = await post('keys', {'choice': choice, 'revision': rev, 'key': 'enter'})
                    assert st == 200 and result['state'] == 'refused'
                    assert telemetry_state['agents_calls'] == 5
                    assert events == ['agents'] * 5
                    assert not any(w.startswith(b'send-keys') for w in writes)
                    return

                if case == 'interrupt-pre-effect-reregistered':
                    st, result = await post('interrupt', {'choice': choice, 'revision': rev})
                    assert st == 200 and result['state'] == 'refused'
                    assert telemetry_state['agents_calls'] >= 6 and events[-1] == 'agents'
                    assert events.count('admission') >= 1
                    assert not any(w.startswith(b'send-keys') for w in writes)
                    return

                if case == 'queue-post-paste-pre-submit-scope-drift':
                    st, result = await post('queue', {'action': 'queue', 'choice': choice, 'revision': rev, 'text': 'hello'})
                    assert st == 200 and result['state'] == 'unknown'
                    assert events[-1] == 'agents'
                    assert any(w.startswith(b'paste-buffer') for w in writes)
                    assert not any(w.startswith(b'send-keys') for w in writes)
                    return

                st, prepared = await post('prepare', {'choice': choice, 'revision': rev, 'text': 'hello'})
                assert st == 200
                st, committed = await post('commit', {'intent': prepared['intent'], 'confirmation': prepared['confirmation']}, receipt=True)
                assert st == 200
                assert not any(w.startswith(b'send-keys') for w in writes)
                if case == 'commit-lock-wait-reregistered':
                    assert lock_waits[0] >= 1 and events[-1] == 'agents'
                    assert committed['state'] == 'refused' and committed['error'] == 'input_target_changed'
                    assert not any(w.startswith(b'paste-buffer') for w in writes)
                else:
                    # Async registration verification always precedes synchronous pane admission.
                    first_admission = events.index('admission')
                    assert events[first_admission - 1] == 'agents' and events[-1] == 'agents'
                    assert any(w.startswith(b'paste-buffer') for w in writes)
                    assert committed['state'] == 'unknown' and committed['error'] == 'input_target_changed'
        finally:
            await app[ob.HTTP_SESSION_KEY].close()
            await runner.cleanup()
            await dash_runner.cleanup()

    asyncio.run(scenario())


def test_legacy_strict_admission_queries_live_session_panes(tmp_path):
    import runpy
    import mobile_input as mobile

    telemetry_root = os.environ.get('ORRERY_TEST_TELEMETRY_ROOT')
    if not telemetry_root:
        pytest.skip('ORRERY_TEST_TELEMETRY_ROOT points at the telemetry checkout')
    telemetry = Path(telemetry_root).resolve()
    shared = runpy.run_path(str(telemetry / 'bin/lib/runtime_tmux.py'))
    bridge = bridge_fixture(tmp_path, name='FixtureAgent')
    bridge.panes['%3'] = PaneInfo('%3', '@1', '$2', '0', '0', 80, 24, True, 'Main', 'fixture')

    class Transport:
        path = tmp_path / 'fixture.sock'

        def public(self):
            return {
                'transport': 'legacy-default',
                'socket_path': str(self.path),
                'argv': ['fixture-tmux', '-S', str(self.path)],
                'server_pid': 44,
            }

        def command(self, *args, **kwargs):
            if args[:4] == ('list-panes', '-s', '-t', '=FixtureAgent'):
                return SimpleNamespace(
                    returncode=0,
                    stdout='$2\tFixtureAgent\t%3\t55\n$2\tFixtureAgent\t%4\t56\n',
                )
            assert args[:4] == ('display-message', '-p', '-t', '%3')
            return SimpleNamespace(returncode=0, stdout='$2\tFixtureAgent\t%3\t55\n')

    transport = Transport()
    original = shared['legacy_admission']

    def admitted(*args, **kwargs):
        return original(
            *args,
            **kwargs,
            api={'process_start': lambda *a, **kw: 'fixture-start'},
            proof_reader=lambda *a, **kw: [],
        )

    shared['legacy_admission'] = admitted
    shared['validate_socket'] = lambda path: (1, 2, os.getuid())
    boundary = SimpleNamespace(shared=shared, transport=transport, home=tmp_path, pin=transport.public())

    class Observer:
        def process(self, pid):
            return {'pid': pid, 'ppid': 1, 'uid': os.getuid(), 'comm': 'fixture', 'birth': 'fixture:boot:1'}

    resolver = mobile.PaneResolver(boundary, Observer())
    # Default read keeps pane selector so non-strict legacy sessions allow multiple panes.
    proof = resolver.read(bridge, '%3', time.monotonic() + 1)
    assert proof['pane_id'] == '%3'

    # Strict legacy admission checks session pane count directly even before bridge.panes refreshes.
    assert len(bridge.panes) == 1
    with pytest.raises(mobile.InputRefused, match='input_target_unavailable'):
        with resolver.admission({'bridge': bridge, 'pane_id': '%3', 'proof': proof, 'ref': {'mail_instance_id': 'a' * 32, 'mail_agent_id': 17}}, time.monotonic() + 1):
            pass


@pytest.mark.parametrize('case', [
    'other-accepted',
    'other-post-paste-reregistered',
    'multiple-after-select-scope-drift',
])
def test_legacy_instance_question_rechecks_before_every_subsequent_batch(tmp_path, monkeypatch, case):
    import orrery_backend as ob
    import mobile_input as mobile
    from aiohttp import ClientSession, web
    from reader_approval import ApprovalCoordinator
    from test_reader_approval import hermes_question

    class Boundary:
        shared = None
        transport = None
        home = tmp_path

    monkeypatch.setattr(ob, 'LegacyTargetBoundary', Boundary)
    instance = '01234567-89ab-cdef-0123-456789abcdef'

    def dsh_multiple(*, summary_checked=False, detailed_checked=True):
        s_mark = '◉' if summary_checked else '○'
        d_mark = '◉' if detailed_checked else '○'
        return (
            '    ─────────────▾  📋 Question 1/1   ─────────────\n'
            '    ◈ Reports\n'
            '    Which report?\n'
            f'    ❯{s_mark} Summary\n'
            '       Use the short report.\n'
            f'     {d_mark} Detailed\n'
            '       Use the complete report.\n'
            '     ✎ Custom answer： Type directly…\n'
            '    ↑/↓ select · Space multi-select · Ctrl+V paste · Type text to attach an answer · Enter submit · Esc\n'
            '    cancel · Ctrl+K to fold / click the header\n'
            '   108/131k 0.1%\n'
            '   esc to interrupt'
        )

    async def scenario():
        bridge = bridge_fixture(tmp_path, name='FixtureAgent')
        screen = {'text': dsh_multiple() if case == 'multiple-after-select-scope-drift' else hermes_question()}
        writes = []

        agent_row = {
            'name': 'FixtureAgent',
            'running': True,
            'retired': False,
            'retired_but_alive': False,
            'observation': {'state': 'observed'},
            'category': 'agent',
            'program': 'dsh' if case == 'multiple-after-select-scope-drift' else 'hermes',
            'provider': 'dsh' if case == 'multiple-after-select-scope-drift' else 'hermes',
            'mail_linked': True,
            'mail_instance_id': instance,
            'mail_agent_id': 17,
        }
        telemetry_state = {
            'scope': 'live',
            'scope_mode': 'instance',
            'mail_instance_id': instance,
            'agents': [agent_row],
        }

        class Resolver:
            def __init__(self, boundary):
                self.fresh = False

            def read(self, b, p, deadline, *, single_pane=False):
                assert b is bridge and p == '%3' and single_pane is True
                return {
                    'session': 'FixtureAgent',
                    'pane_id': '%3',
                    'incarnation': bridge._incarnation,
                    'birth': 'one',
                    'height': 24,
                }

        monkeypatch.setattr(mobile, 'PaneResolver', Resolver)

        async def preview_capture(*args, **kwargs):
            return SimpleNamespace(lines=screen['text'].splitlines())

        async def approval_capture(pane, *, styled=False):
            return {'identity': ('/tmp/fixture.sock', 42, '%3', 43), 'text': screen['text'], 'command': 'zsh'}

        async def approval_keys(pane, keys, *, proof=None, redraw=None):
            writes.append(keys)
            if case == 'multiple-after-select-scope-drift':
                if keys != ['Enter']:
                    screen['text'] = dsh_multiple(summary_checked=True, detailed_checked=False)
                    telemetry_state['scope_mode'] = 'project'
            else:
                if keys == ['4']:
                    screen['text'] = hermes_question(other=True, draft='\x1b[0;3mtype your answer here and press Enter\x1b[0m')
                elif keys and keys[0] == '-H':
                    screen['text'] = hermes_question(other=True, draft='custom answer')
                    if case == 'other-post-paste-reregistered':
                        agent_row['mail_agent_id'] = 18

        bridge.capture_mobile_preview = preview_capture
        bridge.approval_capture_locked = approval_capture
        bridge.approval_keys_locked = approval_keys
        bridge.approval_command_locked = lambda pane: asyncio.sleep(0, result='zsh')
        approvals = ApprovalCoordinator(bridge, harness_resolver=lambda pane: asyncio.sleep(0, result=agent_row['program']))

        dash_app = web.Application()

        async def version_handler(request):
            return web.json_response({'api': 75, 'scope_mode': 'instance', 'mail_instance_id': instance})

        async def agents_handler(request):
            return web.json_response({
                'scope': telemetry_state['scope'],
                'scope_mode': telemetry_state['scope_mode'],
                'mail_instance_id': telemetry_state['mail_instance_id'],
                'agents': telemetry_state['agents'],
            })

        dash_app.router.add_get('/api/version', version_handler)
        dash_app.router.add_get('/api/agents', agents_handler)
        dash_runner = web.AppRunner(dash_app, access_log=None)
        await dash_runner.setup()
        dash_site = web.TCPSite(dash_runner, '127.0.0.1', 0)
        await dash_site.start()
        monkeypatch.setattr(ob, 'DASHBOARD_URL', f'http://127.0.0.1:{dash_site._server.sockets[0].getsockname()[1]}')

        monkeypatch.setattr(ob, 'approval_coordinator', lambda req, b: approvals)
        app = ob.create_app(Boundary(), mobile_input_enabled=True)
        app.cleanup_ctx.clear()
        app[ob.HTTP_SESSION_KEY] = ClientSession()
        app[ob.BRIDGE_MANAGER_KEY] = SimpleNamespace(states={'FixtureAgent': SimpleNamespace(bridge=bridge)})

        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, '127.0.0.1', 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]

        try:
            async with ClientSession() as client:
                scope = {'contract': mobile.CONTRACT, 'owner': 'fixture@example.invalid', 'reader_epoch': 'b' * 32}

                async def post(op, fields=None):
                    hdrs = {
                        'Origin': f'http://127.0.0.1:{port}',
                        'Content-Type': 'application/json',
                        'X-ORRERY-Mobile-Contract': mobile.CONTRACT,
                        'X-ORRERY-Mobile-Instance-Identity': '1',
                    }
                    if op in mobile.RECEIPT_OPERATIONS:
                        hdrs[mobile.RECEIPT_HEADER] = '1'
                    async with client.post(
                        f'http://127.0.0.1:{port}/_mobile/terminal/{op}',
                        data=json.dumps(dict(scope, **(fields or {}))),
                        headers=hdrs,
                    ) as resp:
                        return resp.status, await resp.json()

                st, cap = await post('capability')
                assert st == 200 and cap.get('instance_identity') is True
                scope['epoch'] = cap['epoch']
                st, listed = await post('targets', {'name': 'FixtureAgent', 'mail_instance_id': instance, 'mail_agent_id': 17})
                assert st == 200
                choice = listed['targets'][0]['choice']
                st, preview = await post('preview', {'choice': choice})
                assert st == 200 and 'question' in preview
                q_token = preview['question']['token']
                if case == 'multiple-after-select-scope-drift':
                    prep_fields = {'choice': choice, 'revision': preview['target']['revision'], 'text': 'Summary', 'question': {'token': q_token, 'choice': [1]}}
                else:
                    prep_fields = {'choice': choice, 'revision': preview['target']['revision'], 'text': 'custom answer', 'question': {'token': q_token, 'choice': 4}}
                st, prepared = await post('prepare', prep_fields)
                assert st == 200
                st, committed = await post('commit', {'intent': prepared['intent'], 'confirmation': prepared['confirmation']})
                assert st == 200
                if case == 'other-accepted':
                    assert committed['state'] == 'accepted'
                    assert [w[0] for w in writes] == ['4', '-H', 'Enter']
                elif case == 'other-post-paste-reregistered':
                    assert committed['state'] == 'unknown' and committed['error'] == 'input_target_changed'
                    assert [w[0] for w in writes] == ['4', '-H']
                    assert ['Enter'] not in writes
                else:
                    assert committed['state'] == 'unknown' and committed['error'] == 'input_target_changed'
                    assert len(writes) == 1 and ['Enter'] not in writes
        finally:
            await app[ob.HTTP_SESSION_KEY].close()
            await runner.cleanup()
            await dash_runner.cleanup()

    asyncio.run(scenario())


@pytest.mark.parametrize('case', [
    'output-before-paste-reregistered',
    'screen-changed-before-key-reregistered',
])
def test_legacy_instance_redraw_retry_stops_safely_on_redraw_with_drift(tmp_path, monkeypatch, case):
    import orrery_backend as ob
    import mobile_input as mobile
    import pane_submission as submission
    from aiohttp import ClientSession, web

    class Boundary:
        shared = None
        transport = None
        home = tmp_path

    monkeypatch.setattr(ob, 'LegacyTargetBoundary', Boundary)
    instance = '01234567-89ab-cdef-0123-456789abcdef'

    async def scenario():
        bridge = bridge_fixture(tmp_path, name='FixtureAgent')
        reply = composer_replies(bridge, monkeypatch, preview='❯ ')
        writes = []
        agent_row = {
            'name': 'FixtureAgent',
            'running': True,
            'retired': False,
            'retired_but_alive': False,
            'observation': {'state': 'observed'},
            'category': 'agent',
            'program': 'codex',
            'provider': 'openai',
            'mail_linked': True,
            'mail_instance_id': instance,
            'mail_agent_id': 17,
        }
        telemetry_state = {
            'scope': 'live',
            'scope_mode': 'instance',
            'mail_instance_id': instance,
            'agents': [agent_row],
            'agents_calls': 0,
        }

        gen_state = {'layout': 0, 'output': 0, 'hook_on_key': False}
        monkeypatch.setattr(bridge, '_approval_generation', lambda pane: (gen_state['layout'], gen_state['output'], 0))

        if case == 'output-before-paste-reregistered':
            real_try_lock = submission.try_lock
            lock_calls = [0]

            def delayed_lock(view):
                lock_calls[0] += 1
                return None if lock_calls[0] == 1 else real_try_lock(view)

            monkeypatch.setattr(submission, 'try_lock', delayed_lock)

            def read_ready():
                # Advance output generation just before before_paste checks draft_revision.
                if lock_calls[0] >= 2 and gen_state['output'] == 0:
                    gen_state['output'] = 1
                    agent_row['mail_agent_id'] = 18

            monkeypatch.setattr(bridge, '_read_ready', read_ready)
        else:
            def read_ready():
                if gen_state['hook_on_key']:
                    gen_state['output'] = 1
                    agent_row['mail_agent_id'] = 18

            monkeypatch.setattr(bridge, '_read_ready', read_ready)

        admission_calls = [0]

        class Resolver:
            def __init__(self, boundary):
                self.fresh = False

            def read(self, b, p, deadline, *, single_pane=False):
                assert b is bridge and p == '%3' and single_pane is True
                return {
                    'session': 'FixtureAgent',
                    'pane_id': '%3',
                    'incarnation': bridge._incarnation,
                    'birth': 'one',
                    'height': 24,
                }

            @contextlib.contextmanager
            def admission(self, row, deadline):
                admission_calls[0] += 1
                yield row['proof']

        monkeypatch.setattr(mobile, 'PaneResolver', Resolver)

        async def writer(payload, *, before_first=None):
            if before_first is not None:
                before_first()
            writes.append(payload)
            reply(payload)
            if case == 'screen-changed-before-key-reregistered' and payload.startswith(b'paste-buffer'):
                gen_state['hook_on_key'] = True

        bridge._write_master = writer

        dash_app = web.Application()

        async def version_handler(request):
            return web.json_response({'api': 75, 'scope_mode': 'instance', 'mail_instance_id': instance})

        async def agents_handler(request):
            telemetry_state['agents_calls'] += 1
            return web.json_response({
                'scope': telemetry_state['scope'],
                'scope_mode': telemetry_state['scope_mode'],
                'mail_instance_id': telemetry_state['mail_instance_id'],
                'agents': telemetry_state['agents'],
            })

        dash_app.router.add_get('/api/version', version_handler)
        dash_app.router.add_get('/api/agents', agents_handler)
        dash_runner = web.AppRunner(dash_app, access_log=None)
        await dash_runner.setup()
        dash_site = web.TCPSite(dash_runner, '127.0.0.1', 0)
        await dash_site.start()
        monkeypatch.setattr(ob, 'DASHBOARD_URL', f'http://127.0.0.1:{dash_site._server.sockets[0].getsockname()[1]}')

        app = ob.create_app(Boundary(), mobile_input_enabled=True)
        app.cleanup_ctx.clear()
        app[ob.HTTP_SESSION_KEY] = ClientSession()
        app[ob.BRIDGE_MANAGER_KEY] = SimpleNamespace(states={'FixtureAgent': SimpleNamespace(bridge=bridge)})

        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, '127.0.0.1', 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]

        try:
            async with ClientSession() as client:
                scope = {'contract': mobile.CONTRACT, 'owner': 'fixture@example.invalid', 'reader_epoch': 'b' * 32}

                async def post(op, fields=None):
                    hdrs = {
                        'Origin': f'http://127.0.0.1:{port}',
                        'Content-Type': 'application/json',
                        'X-ORRERY-Mobile-Contract': mobile.CONTRACT,
                        'X-ORRERY-Mobile-Instance-Identity': '1',
                    }
                    if op in mobile.RECEIPT_OPERATIONS:
                        hdrs[mobile.RECEIPT_HEADER] = '1'
                    async with client.post(
                        f'http://127.0.0.1:{port}/_mobile/terminal/{op}',
                        data=json.dumps(dict(scope, **(fields or {}))),
                        headers=hdrs,
                    ) as resp:
                        return resp.status, await resp.json()

                st, cap = await post('capability')
                assert st == 200 and cap.get('instance_identity') is True
                scope['epoch'] = cap['epoch']
                st, listed = await post('targets', {'name': 'FixtureAgent', 'mail_instance_id': instance, 'mail_agent_id': 17})
                assert st == 200
                choice = listed['targets'][0]['choice']
                st, preview = await post('preview', {'choice': choice})
                assert st == 200
                st, prepared = await post('prepare', {'choice': choice, 'revision': preview['target']['revision'], 'text': 'hello'})
                assert st == 200
                before_agents = telemetry_state['agents_calls']
                st, committed = await post('commit', {'intent': prepared['intent'], 'confirmation': prepared['confirmation']})
                assert st == 200
                assert not any(w.startswith(b'send-keys') for w in writes)
                if case == 'output-before-paste-reregistered':
                    assert not any(w.startswith(b'paste-buffer') for w in writes)
                    assert committed['state'] == 'refused' and committed['error'] == 'editor-changed'
                    # Initial capture (1) + pre-paste (1); no extra retry admission.
                    assert admission_calls[0] == 2 and telemetry_state['agents_calls'] - before_agents == 3
                else:
                    assert any(w.startswith(b'paste-buffer') for w in writes)
                    assert committed['state'] == 'unknown' and committed['error'] == 'screen-changed-before-key'
                    # Initial capture (1) + paste (1) + Enter attempt (1); no in-admission retry_submit_key.
                    assert admission_calls[0] == 3 and telemetry_state['agents_calls'] - before_agents == 4
        finally:
            await app[ob.HTTP_SESSION_KEY].close()
            await runner.cleanup()
            await dash_runner.cleanup()

    asyncio.run(scenario())
