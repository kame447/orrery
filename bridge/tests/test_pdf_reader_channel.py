"""Reading aloud through the real HTTP routes, WebSocket action and private channel.

Only the native end of the socket pair and the frame's request are played here.
The grants, the evidence that a frame showed the PDF, the version checks and the
registration are the product's own.
"""
import asyncio
import json
import socket
import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import ClientSession, web

import orrery_backend as backend
from paper_private_control import PaperPrivateControl
from test_conversation_claude_pdf import fixture, issued
from test_conversation_history import start
from test_paper_reading import small_pdf

FRAME = {'Sec-Fetch-Dest': 'iframe', 'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Site': 'same-origin'}
FIRST = small_pdf([(13, 20, 50, 'First draft')])
SECOND = small_pdf([(13, 20, 230, 'A completely different sentence')])


async def native_end(reader, writer, pinned):
    """Answer as the app does, and keep the PDF it would read aloud."""
    async def reply(value):
        data = json.dumps(value).encode()
        writer.write(struct.pack('!I', len(data)) + data)
        await writer.drain()
    try:
        while True:
            size, = struct.unpack('!I', await reader.readexactly(4))
            asked = json.loads(await reader.readexactly(size))
            if asked['kind'] == 'begin':
                await reply({'kind': 'begun', 'turn': 'turn'})
            elif asked['kind'] == 'pin':
                pinned.append(await reader.readexactly(asked['size']))
                await reply({'kind': 'pinned', 'leaseId': 'lease'})
            else:
                await reply({'kind': 'closed'})
    except asyncio.IncompleteReadError:
        writer.close()


@pytest.mark.parametrize('saved', ['never', 'before-ready', 'after-ready'])
def test_a_late_grant_is_read_only_for_the_version_already_shown(fixture, monkeypatch, saved):
    _, row, pdf = fixture
    pdf.write_bytes(FIRST)
    store, ref = issued(*fixture)

    def save_again():
        new = pdf.with_suffix('.new')
        new.write_bytes(SECOND)
        new.replace(pdf)

    async def scenario():
        async def agents(_request):
            return web.json_response({'agents': [row]})

        async def version(_request):
            return web.json_response({'api': 100})

        dashboard = web.Application()
        dashboard.router.add_get('/api/agents', agents)
        dashboard.router.add_get('/api/version', version)
        dashboard_runner, origin = await start(dashboard)
        monkeypatch.setattr(backend, 'DASHBOARD_URL', origin)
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
                if asked['type'] == 'paper-view-open':
                    scope['open_id'] = asked['requestId']
                await backend._paper_ws_action(request, peer, asked, scope)
            return peer

        app[backend.STICKER_BRIDGE_KEY] = bridge
        app[backend._PAPER_CONTROL_KEY] = control
        app[backend.TMUX_BIN_KEY] = backend.LegacyTargetBoundary('unused', home=pdf.parent, environ={})
        app[backend.CONVERSATION_REFERENCES_KEY] = store
        app[backend.HTTP_SESSION_KEY] = ClientSession()
        app.router.add_get('/preview', backend.serve_conversation_preview)
        app.router.add_get('/media', backend.preview_markdown_media)
        app.router.add_get('/paper', main_window)
        runner, url = await start(app)
        try:
            async with ClientSession() as client, client.ws_connect(url + '/paper', origin=url) as wire:
                async def ask(kind, **fields):
                    await wire.send_json({'type': kind, 'requestId': kind, **fields})
                    return await wire.receive_json(timeout=5)

                async def frame(media):
                    async with client.get(f'{url}/media?media={media}', headers=FRAME) as response:
                        return response.status, await response.read()

                # The plain grant is shown because the other one is late.
                async with client.get(f'{url}/preview?ref={ref}') as response:
                    plain = (await response.json())['media']
                assert await frame(plain) == (200, FIRST)
                if saved == 'before-ready':
                    save_again()
                view = await ask('paper-view-open', ref=ref)
                media = view['preview']['media']
                assert view['kind'] == 'view' and media != plain
                # Showing the plain grant is no evidence for the other one.
                assert (await frame(plain))[0] == (400 if saved == 'before-ready' else 200)
                assert (await ask('paper-lease-register', viewTicket=view['viewTicket']))['kind'] == 'denied'
                if saved == 'after-ready':
                    save_again()
                # The press: both grants must still stand before the page shows the other one.
                standing = []
                for grant in (plain, media):
                    async with client.head(f'{url}/media?media={grant}') as response:
                        standing.append(response.status == 200)
                        assert standing[-1] or response.headers['X-Orrery-Preview-Error'] == 'preview_changed'
                assert standing == {'never': [True, True], 'before-ready': [False, True], 'after-ready': [False, False]}[saved]
                if saved == 'before-ready':
                    return  # The page stops here: the other grant is for another text.
                shown = await frame(media)
                lease = await ask('paper-lease-register', viewTicket=view['viewTicket'])
                if saved == 'after-ready':
                    assert shown[0] == 400 and lease['kind'] == 'denied' and not pinned
                else:
                    assert lease['kind'] == 'registered'
                    # What is read aloud is byte for byte what the frame shows.
                    assert pinned == [shown[1]] == [FIRST]
        finally:
            control.drop()
            await asyncio.wait_for(native, 5)
            await app[backend.HTTP_SESSION_KEY].close()
            await runner.cleanup()
            await dashboard_runner.cleanup()
    asyncio.run(scenario())


@pytest.mark.parametrize('switched_on', [False, True])
def test_a_backend_without_the_switch_says_nothing_about_reading(monkeypatch, tmp_path, switched_on):
    monkeypatch.setenv('AGENTSTACK_HOME', str(tmp_path))
    monkeypatch.delenv('ORRERY_PAPER_PRIVATE_STDIN', raising=False)
    if switched_on:
        monkeypatch.setenv('ORRERY_PAPER_PRIVATE_STDIN', '1')

    async def no_sync():
        return False
    monkeypatch.setattr(backend, '_mail_supports_sync', no_sync)

    async def nothing(*_args):
        return []
    monkeypatch.setattr(backend, 'shared_session_list', nothing)

    async def scenario():
        ours, theirs = socket.socketpair()

        async def attach(control):
            control._wire = await asyncio.open_connection(sock=ours)
        monkeypatch.setattr(PaperPrivateControl, 'attach', attach)
        app = backend.create_app('tmux', port=8791)
        app.cleanup_ctx.clear()
        app[backend.BRIDGE_MANAGER_KEY] = SimpleNamespace(disconnect=AsyncMock())
        runner, url = await start(app)
        try:
            async with ClientSession() as client:
                async with client.post(url + backend.STICKER_MAIN_TOKEN_ROUTE, json={}) as response:
                    token = await response.json()
                async with client.ws_connect(url + '/ws', origin=url) as wire:
                    seen = []

                    async def until(kind):
                        while kind not in seen:
                            seen.append((await wire.receive_json(timeout=5))['type'])

                    await wire.send_json({'type': 'sticker-register', 'boot': token['boot'], 'token': token['token']})
                    await until('sticker-registered')
                    await wire.send_json({'type': 'paper-view-open', 'requestId': 'one', 'ref': 'r' * 32})
                    if switched_on:
                        await until('paper-reply')
                    # The answer to a used token marks the end of what was sent before it.
                    await wire.send_json({'type': 'sticker-register', 'boot': token['boot'], 'token': token['token']})
                    await until('sticker-register-rejected')
                    heard = [kind for kind in seen if kind.startswith('paper')]
                    assert heard == (['paper-ready', 'paper-reply'] if switched_on else [])
                    assert (app.get(backend._PAPER_CONTROL_KEY) is not None) is switched_on
        finally:
            await runner.cleanup()
            ours.close()
            theirs.close()
    asyncio.run(scenario())
