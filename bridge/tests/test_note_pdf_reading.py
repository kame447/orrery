"""Reading aloud a PDF opened from a note: only the PDF that note links to, on this Mac.

The same real routes, WebSocket action and private channel as the recorded PDF's test;
only the native end and the frame's request are played here.
"""
import asyncio
import json
import os
import shutil
import socket
import subprocess
from pathlib import Path

import pytest
from aiohttp import ClientSession, web

import orrery_backend as backend
from conversation_document_media import note_links_to
from conversation_preview import PreviewUnavailable, ReferenceStore, clicked_path
from paper_private_control import PaperPrivateControl
from test_conversation_history import start
from test_pdf_reader_channel import FIRST, FRAME, SECOND, native_end

NOTE = '# Note\n\n[[paper.pdf#page=1|the paper]] and [another](sub/other.pdf)\n'


@pytest.fixture
def opened(tmp_path):
    folder = tmp_path.resolve() / 'notes'
    (folder / 'sub').mkdir(parents=True)
    (folder / 'note.md').write_text(NOTE, encoding='utf-8')
    for name in ('paper.pdf', 'sub/other.pdf', 'unlisted.pdf'):
        (folder / name).write_bytes(FIRST)
    store = ReferenceStore(workspace_roots=[folder])
    return folder, store, clicked_path(str(folder / 'note.md'), store)['document']


def replace(path, data):
    new = path.with_suffix('.new')
    new.write_bytes(data)
    new.replace(path)


@pytest.mark.parametrize('text,target,wiki,listed', [
    ('[[a.pdf]]', 'a.pdf', True, True),
    ('![[sub/a.pdf#page=3|300]]', 'sub/a.pdf', True, True),
    ('| [[a.pdf\\|label]] |', 'a.pdf', True, True),
    ('[[b.pdf]] a.pdf', 'a.pdf', True, False),
    ('[[a.pdf]]', 'a.pdf', False, False),
    ('[x](a%20b.pdf#page=2 "title")', 'a%20b.pdf', False, True),
    ('[x](<a b.pdf>)', 'a b.pdf', False, True),
    (r'[x](a\(1\).pdf)', 'a(1).pdf', False, True),
    ('[x](a(1).pdf)', 'a(1).pdf', False, True),
    ('(a.pdf)', 'a.pdf', False, False),
])
def test_only_a_link_written_in_the_note_counts(text, target, wiki, listed):
    assert note_links_to(text, target, wiki=wiki) is listed


@pytest.mark.parametrize('target,wiki', [
    ('unlisted.pdf', True), ('unlisted.pdf', False),   # In the note's folder, but not in the note.
    ('../outside.pdf', False), ('missing.pdf', True), ('link.pdf', True), ('note.md', True),
])
def test_anything_else_is_refused(opened, target, wiki):
    folder, store, document = opened
    (folder.parent / 'outside.pdf').write_bytes(FIRST)
    (folder / 'link.pdf').symlink_to(folder / 'paper.pdf')
    if target != 'unlisted.pdf':
        (folder / 'note.md').write_text(f'[[{target}]] [x]({target})', encoding='utf-8')
    before = len(store.document_media)
    with pytest.raises(PreviewUnavailable):
        store.grant_linked_pdf(document, target, wiki=wiki)
    assert len(store.document_media) == before


def test_a_long_paper_keeps_its_grant_and_other_readers_cannot_use_it(opened):
    _, store, document = opened
    now = [0.0]
    store.clock = lambda: now[0]
    media = store.grant_linked_pdf(document, 'paper.pdf', wiki=True)['media']
    grant = store.media_context(media)
    now[0] = 3 * 3600
    store.verify_linked_pdf(store.media_context(media))
    assert store.read_saved_pdf_for_speech(media, current=lambda: True, sealed_desktop_grant=grant) == FIRST
    with pytest.raises(PreviewUnavailable):
        store.read_saved_pdf_for_speech(media, current=lambda: True)
    with pytest.raises(PreviewUnavailable):
        store.open_phone_media(media, {})


def saved_again(folder, *_):
    replace(folder / 'paper.pdf', SECOND)


def link_removed(folder, *_):
    (folder / 'note.md').write_text('# Note\n', encoding='utf-8')


def link_moved(folder, *_):
    # The note's link now finds another file of the same name first.
    os.rename(folder / 'paper.pdf', folder / 'old.pdf')
    (folder / 'attachments').mkdir()
    (folder / 'attachments' / 'paper.pdf').write_bytes(FIRST)


def note_forgotten(folder, store, document, bridge):
    del store.documents[document]


def second_window(folder, store, document, bridge):
    bridge._mains.add(object())


@pytest.mark.parametrize('change', [
    None, 'closed', 'other-address', saved_again, link_removed, link_moved, note_forgotten, second_window,
], ids=lambda value: getattr(value, '__name__', str(value)))
def test_the_linked_pdf_is_read_only_while_everything_still_stands(opened, change):
    folder, store, document = opened

    async def scenario():
        control, pinned = PaperPrivateControl(), []
        ours, theirs = socket.socketpair()
        control._wire = await asyncio.open_connection(sock=ours)
        native = asyncio.create_task(native_end(*await asyncio.open_connection(sock=theirs), pinned))
        app = web.Application(middlewares=[backend.own_page_only])
        bridge = backend.StickerBridge(0)

        async def main_window(request):
            peer = web.WebSocketResponse()
            await peer.prepare(request)
            bridge._mains.add(peer)
            scope = {'open_id': None, 'ticket': None}
            async for message in peer:
                asked = message.json()
                if backend._paper_view_request(asked):
                    scope['open_id'] = asked['requestId']
                await backend._paper_ws_action(request, peer, asked, scope)
            return peer

        app[backend.STICKER_BRIDGE_KEY] = bridge
        app[backend._PAPER_CONTROL_KEY] = control
        app[backend.TMUX_BIN_KEY] = backend.LegacyTargetBoundary('unused', home=folder.parent, environ={})
        app[backend.CONVERSATION_REFERENCES_KEY] = store
        app.router.add_get('/media', backend.preview_markdown_media)
        app.router.add_get('/paper', main_window)
        runner, url = await start(app)
        if change == 'other-address':
            url = url.replace('127.0.0.1', 'localhost')  # Not the app's own window.
        try:
            async with ClientSession() as client, client.ws_connect(url + '/paper', origin=url) as wire:
                async def ask(kind, **fields):
                    await wire.send_json({'type': kind, 'requestId': kind, **fields})
                    return await wire.receive_json(timeout=5)

                note = {'document': document, 'target': 'paper.pdf', 'wiki': True}
                view = await ask('paper-view-open', note=note)
                if change == 'other-address':
                    assert view['kind'] == 'denied' and not store.document_media
                    return
                assert view['kind'] == 'view' and str(folder) not in json.dumps(
                    {key: value for key, value in view['preview'].items() if key != 'location'})
                # Nothing is read before the PDF of this very grant was shown.
                assert (await ask('paper-lease-register', viewTicket=view['viewTicket']))['kind'] == 'denied'
                async with client.get(f"{url}/media?media={view['preview']['media']}", headers=FRAME) as response:
                    assert (response.status, await response.read()) == (200, FIRST)
                if change == 'closed':
                    assert (await ask('paper-view-close', mountId='paper-view-open'))['kind'] == 'closed'
                elif change is not None:
                    change(folder, store, document, bridge)
                lease = await ask('paper-lease-register', viewTicket=view['viewTicket'])
                if change is None:
                    assert lease['kind'] == 'registered' and pinned == [FIRST]
                else:
                    assert lease['kind'] == 'denied' and not pinned
        finally:
            control.drop()
            await asyncio.gather(native, return_exceptions=True)
            await runner.cleanup()

    asyncio.run(scenario())


@pytest.mark.parametrize('change', [
    None, 'unlisted', 'other-address', link_removed, note_forgotten,
], ids=lambda value: getattr(value, '__name__', str(value)))
def test_the_file_manager_shows_only_the_pdf_the_note_links_to(opened, monkeypatch, change):
    folder, store, document = opened
    shown = []
    monkeypatch.setattr(backend, 'reveal_in_finder', lambda path: shown.append(path) or 'file')

    async def scenario():
        app = web.Application(middlewares=[backend.own_page_only, backend.json_writes_only])
        app[backend.TMUX_BIN_KEY] = backend.LegacyTargetBoundary('unused', home=folder.parent, environ={})
        app[backend.CONVERSATION_REFERENCES_KEY] = store
        app.router.add_post('/reveal', backend.reveal_conversation_reference)
        runner, url = await start(app)
        if change == 'other-address':
            url = url.replace('127.0.0.1', 'localhost')
        elif callable(change):
            change(folder, store, document, None)
        note = {'document': document, 'target': 'unlisted.pdf' if change == 'unlisted' else 'paper.pdf', 'wiki': True}
        try:
            async with ClientSession(headers={'Origin': url}) as client:
                async with client.post(url + '/reveal', json={'note': note}) as response:
                    return response.status, await response.json()
        finally:
            await runner.cleanup()

    status, answer = asyncio.run(scenario())
    assert (status, answer['ok'], shown) == ((200, True, [folder / 'paper.pdf']) if change is None else (400, False, []))
    assert str(folder) not in json.dumps(answer)


@pytest.mark.parametrize('note', [
    None, {}, {'document': 'd' * 32, 'target': 'a.pdf'}, {'document': 'd' * 31, 'target': 'a.pdf', 'wiki': True},
    {'document': 'd' * 32, 'target': '', 'wiki': True}, {'document': 'd' * 32, 'target': 'a.pdf', 'wiki': 1},
    {'document': 'd' * 32, 'target': 'a.pdf', 'wiki': True, 'path': '/x'},
])
def test_only_the_exact_request_is_accepted(note):
    assert not backend._paper_view_request({'type': 'paper-view-open', 'requestId': 'r', 'note': note})
    good = {'document': 'd' * 32, 'target': 'a.pdf', 'wiki': True}
    assert backend._paper_view_request({'type': 'paper-view-open', 'requestId': 'r', 'note': good})
    assert not backend._paper_view_request({'type': 'paper-view-open', 'requestId': 'r', 'note': good, 'ref': 'r' * 32})


@pytest.mark.skipif(shutil.which('node') is None, reason='node is required')
def test_the_page_names_the_note_and_its_link():
    script = r"""
      globalThis.window=globalThis;for(const file of process.argv.slice(1))eval(require('fs').readFileSync(file,'utf8'));
      const sent=[];const speech=OrreryPaperSpeech.mount({enabled:true,randomId:()=>'mount',AudioContext:function(){},invoke:async()=>null,
        makeAdapter:()=>({ready:true,leaseForView(){}}),send:value=>{sent.push(value);queueMicrotask(()=>speech.reply({type:'paper-reply',requestId:value.requestId,
          kind:'view',viewTicket:'t',preview:{kind:'pdf',mime:'application/pdf',media:'m'.repeat(32)}}));return true;}});
      (async()=>{const live=new AbortController().signal,document='d'.repeat(32);
        const proof=await speech.prepareLinked({document,target:'a.pdf'},live,()=>true);
        const none=await speech.prepareLinked({document:'short',target:'a.pdf'},live,()=>true);
        // The file manager is asked in the same words.
        const shown=[],source=new OrreryConversationSource.Source(async(url,options)=>{
          shown.push([url,JSON.parse(options.body)]);return {ok:true,json:async()=>({ok:true})};});
        await source.reference({document,target:'a.pdf',wiki:true},{reveal:true});await source.reference('r'.repeat(32),{reveal:true});
        console.log(JSON.stringify({sent,shown,media:proof.preview.media,none}));process.exit(0);})();"""
    run = subprocess.run(['node', '-e', script, *(str(Path(backend.__file__).with_name(name))
                                                 for name in ('paper_speech.js', 'conversation_source.js'))],
                         capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    note = {'document': 'd' * 32, 'target': 'a.pdf', 'wiki': True}
    assert json.loads(run.stdout) == {
        'none': None, 'media': 'm' * 32, 'sent': [{'type': 'paper-view-open', 'requestId': 'mount', 'note': note}],
        'shown': [['/telemetry/conversation/reveal', {'note': note}], ['/telemetry/conversation/reveal', {'ref': 'r' * 32}]]}
