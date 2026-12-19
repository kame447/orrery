"""Edit the real cockpit roster against a disposable fake dashboard."""
import base64
import copy
import json
import os
from pathlib import Path
import sys
import threading
import time
import urllib.request
from http.server import SimpleHTTPRequestHandler
from urllib.parse import urlsplit

import pytest
from asset_server import AssetServer

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.theme_axis_browser_test import _WebSocket

CDP = os.environ.get('ORRERY_CDP_URL')
AGENTS = [{
    'name': 'BuilderFixture', 'task': 'Build generated preview fixtures',
    'running': True, 'category': 'agent', 'program': 'codex', 'provider': 'openai',
    'model': 'gpt-6', 'act_state': 'wait',
    'annot': {'role': 'builder', 'emoji': '✳', 'group': 'fixtures'},
}, {
    'name': 'ReviewFixture', 'task': 'Review generated preview fixtures',
    'running': True, 'category': 'agent', 'program': 'codex', 'provider': 'openai',
    'model': 'gpt-6', 'act_state': 'wait', 'annot': None,
}]


@pytest.fixture
def editor(request):
    if not CDP:
        pytest.skip('set ORRERY_CDP_URL to an existing test browser')
    state = {'api': getattr(request, 'param', 38), 'agents': copy.deepcopy(AGENTS),
             'writes': [], 'fail': False}

    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(ROOT / 'bridge'), **kwargs)
        def log_message(self, *_):
            pass
        def answer(self, data, status=200):
            raw = json.dumps(data).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        def do_GET(self):
            path = urlsplit(self.path).path
            if path == '/api/version':
                self.answer({'api': state['api']})
            elif path == '/telemetry/agents':
                self.answer({'agents': state['agents']})
            elif path.startswith(('/api/', '/telemetry/')):
                self.answer({'agents': [], 'prefs': {}, 'messages': [], 'spawn': []})
            else:
                super().do_GET()
        def do_POST(self):
            assert self.path == '/api/annotate'
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            state['writes'].append(body)
            if state['fail']:
                self.answer({'ok': False, 'error': 'Generated save failure'}, 503)
                return
            agent = next(a for a in state['agents'] if a['name'] == body['name'])
            annotation = dict(agent.get('annot') or {}) if state['api'] >= 38 else {}
            for field in ('role', 'emoji', 'group', 'task'):
                if field in body:
                    annotation[field] = body[field].strip()
            agent['annot'] = annotation if any(annotation.values()) else None
            self.answer({'ok': True, 'annot': agent['annot']})

    server = AssetServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    tab = json.load(urllib.request.urlopen(urllib.request.Request(CDP + '/json/new?about:blank', method='PUT')))
    client = _WebSocket(tab['webSocketDebuggerUrl'])
    client.call('Page.enable')
    client.call('Runtime.enable')
    client.call('Emulation.setFocusEmulationEnabled', enabled=True)
    client.call('Emulation.setDeviceMetricsOverride', width=1600, height=1000, deviceScaleFactor=1, mobile=False)
    client.call('Page.addScriptToEvaluateOnNewDocument', source="localStorage.clear();localStorage.setItem('oc-term-conversation-enabled','0');localStorage.setItem('oc-first-flight-v1',JSON.stringify({seen:true,open:false}));")

    def js(expression):
        result = client.call('Runtime.evaluate', expression=expression, returnByValue=True, awaitPromise=True)
        assert not result.get('exceptionDetails'), result.get('exceptionDetails')
        return result.get('result', {}).get('value')
    def wait(expression):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if js(expression):
                return
            time.sleep(.03)
        raise AssertionError(expression)
    try:
        client.call('Page.navigate', url=f'http://127.0.0.1:{server.server_port}/cockpit.html')
        wait("typeof currentAgents!=='undefined'&&currentAgents.length===2")
        js("""clearTimeout(reconnectTimer);scheduleReconnect=()=>{};send=()=>true;
          window.rosterFetch=window.fetch;window.fetch=(url,...args)=>String(url).startsWith('/telemetry/agents')
            ?new Promise(()=>{}):rosterFetch(url,...args);""")
        yield js, wait, client, state
    finally:
        urllib.request.urlopen(CDP + '/json/close/' + tab['id']).close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def open_editor(js, wait):
    assert js("Boolean(tiles.get('BuilderFixture').querySelector('.roster-edit-toggle'))")
    js("tiles.get('BuilderFixture').querySelector('.roster-edit-toggle').click()")
    wait("Boolean(document.querySelector('.roster-edit'))")


def test_editor_saves_role_and_task_without_changing_other_annotations(editor):
    js, wait, client, state = editor
    open_editor(js, wait)
    js("document.querySelector('.roster-edit-role').value='reviewer';document.querySelector('.roster-edit-task').value='Review generated fixtures';document.querySelector('.roster-edit-save').click()")
    wait("!document.querySelector('.roster-edit')")
    assert state['agents'][0]['annot'] == {
        'role': 'reviewer', 'task': 'Review generated fixtures', 'emoji': '✳', 'group': 'fixtures',
    }
    assert js("tiles.get('BuilderFixture').querySelector('.roster-role').textContent") == 'reviewer'
    assert js("currentAgentNamed('BuilderFixture').task") == 'Review generated fixtures'
    assert js("tiles.get('BuilderFixture').querySelector('.statetext')") is None
    assert js("tiles.get('BuilderFixture').querySelector('.roster-model').textContent") == 'gpt-6'
    open_editor(js, wait)
    assert js("document.querySelector('.roster-edit-task').value") == 'Review generated fixtures'
    js("document.querySelector('.roster-edit-cancel').click()")
    wait("!document.querySelector('.roster-edit')")


def key(client, name, code):
    for kind in ('keyDown', 'keyUp'):
        text = {'text': '\r'} if kind == 'keyDown' and name == 'Enter' else {}
        client.call('Input.dispatchKeyEvent', type=kind, key=name, windowsVirtualKeyCode=code, **text)


def test_keyboard_open_save_cancel_and_ime_do_not_select_the_agent(editor):
    js, wait, client, state = editor
    js("tiles.get('BuilderFixture').querySelector('.roster-edit-toggle').focus()")
    key(client, 'Enter', 13)
    wait("Boolean(document.querySelector('.roster-edit'))")
    assert js('selectedAgent') is None
    js("document.querySelector('.roster-edit-role').value='reviewer'")
    key(client, 'Escape', 27)
    assert js("Boolean(document.querySelector('.roster-edit'))") is False
    assert state['writes'] == []
    assert js("document.activeElement.classList.contains('roster-edit-toggle')")
    key(client, 'Enter', 13)
    wait("Boolean(document.querySelector('.roster-edit'))")
    js("document.querySelector('.roster-edit-task').focus();document.querySelector('.roster-edit-task').value='Review generated fixtures';document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',isComposing:true,bubbles:true}))")
    assert state['writes'] == []
    key(client, 'Enter', 13)
    wait("!document.querySelector('.roster-edit')")
    assert len(state['writes']) == 1
    assert js('selectedAgent') is None
    # Clicking the card itself still selects that agent in one click.
    js("tiles.get('BuilderFixture').click()")
    assert js('selectedAgent') == 'BuilderFixture'


def test_empty_fields_restore_registered_task_and_leave_emoji_and_group(editor):
    js, wait, client, state = editor
    test_editor_saves_role_and_task_without_changing_other_annotations(editor)
    open_editor(js, wait)
    js("document.querySelector('.roster-edit-role').value='';document.querySelector('.roster-edit-task').value='';document.querySelector('.roster-edit-save').click()")
    wait("!document.querySelector('.roster-edit')")
    assert js("currentAgentNamed('BuilderFixture').task") == AGENTS[0]['task']
    assert js("tiles.get('BuilderFixture').querySelector('.roster-role').hidden") is True
    assert state['agents'][0]['annot']['emoji'] == '✳'
    assert state['agents'][0]['annot']['group'] == 'fixtures'


@pytest.mark.parametrize('editor', [37], indirect=True)
def test_old_dashboard_offers_role_only_and_preserves_legacy_annotations(editor):
    js, wait, client, state = editor
    open_editor(js, wait)
    assert js("document.querySelector('.roster-edit-task').getClientRects().length") == 0
    js("document.querySelector('.roster-edit-role').value='reviewer';document.querySelector('.roster-edit-save').click()")
    wait("!document.querySelector('.roster-edit')")
    assert state['writes'] == [{'name': 'BuilderFixture', 'role': 'reviewer', 'emoji': '✳', 'group': 'fixtures'}]
    assert state['agents'][0]['annot']['emoji'] == '✳'
    assert state['agents'][0]['annot']['group'] == 'fixtures'


def test_failed_save_preserves_draft_and_cancel_sends_no_second_write(editor):
    js, wait, client, state = editor
    state['fail'] = True
    open_editor(js, wait)
    js("document.querySelector('.roster-edit-role').value='reviewer';document.querySelector('.roster-edit-save').click()")
    wait("document.querySelector('.roster-edit-status')?.textContent==='Generated save failure'")
    assert js("document.querySelector('.roster-edit-role').value") == 'reviewer'
    assert js("tiles.get('BuilderFixture').querySelector('.roster-role').textContent") == 'builder'
    js("document.querySelector('.roster-edit-cancel').click()")
    assert len(state['writes']) == 1


def test_draft_stays_below_card_after_roster_reorder_and_filter(editor):
    js, wait, client, state = editor
    open_editor(js, wait)
    js("document.querySelector('.roster-edit-role').value='reviewer';lastActivity.ReviewFixture=Date.now();reorderRoster(currentAgents)")
    assert js("document.querySelector('.roster-edit').previousElementSibling.dataset.agent") == 'BuilderFixture'
    assert js("document.querySelector('.roster-edit-role').value") == 'reviewer'
    assert js("document.activeElement.classList.contains('roster-edit-role')")
    js("rosterFilter.value='ReviewFixture';applyRosterFilter()")
    assert js("document.querySelector('.roster-edit').hidden")
    js("rosterFilter.value='';applyRosterFilter()")
    assert js("document.querySelector('.roster-edit').hidden") is False
    js("setRosterSelectMode(true)")
    assert js("Boolean(document.querySelector('.roster-edit'))") is False


def test_save_updates_split_role_and_planetarium_without_another_roster_poll(editor):
    js, wait, client, state = editor
    js("""createPane('BuilderFixture',{paneId:'%901',windowId:'@901',width:80,height:20});
      createPane('ReviewFixture',{paneId:'%902',windowId:'@902',width:80,height:20});
      replaceSplitSessions(['BuilderFixture','ReviewFixture']);splitVisible=true;focusSplitSession('BuilderFixture');""")
    test_editor_saves_role_and_task_without_changing_other_annotations(editor)
    assert js("splitCells.get('BuilderFixture')._role.textContent") == 'reviewer'
    js("OrreryRail.openPlanetarium()")
    wait("[...document.querySelectorAll('#planetariumOverlay .orrery-caption-role')].some(el=>el.textContent==='reviewer')")


@pytest.mark.parametrize('width', [1600, 820])
@pytest.mark.parametrize('theme', ['dark', 'light'])
def test_editor_fits_roster_and_capture_states(editor, width, theme):
    js, wait, client, state = editor
    client.call('Emulation.setDeviceMetricsOverride', width=width, height=1000, deviceScaleFactor=1, mobile=False)
    js(f'OrreryColorTheme.setPreference({json.dumps(theme)})')
    output = os.environ.get('ORRERY_ROSTER_EDIT_CAPTURE_DIR')
    def capture(name):
        if output:
            if name == 'before':
                js('new Promise(resolve=>setTimeout(resolve,700))')
            target = Path(output)
            target.mkdir(parents=True, exist_ok=True)
            shot = client.call('Page.captureScreenshot', format='png')
            (target / f'{theme}-{width}-{name}.png').write_bytes(base64.b64decode(shot['data']))
    capture('before')
    open_editor(js, wait)
    js("document.querySelector('.roster-edit-role').value='reviewer';document.querySelector('.roster-edit-task').value='Review generated fixtures and document the results'")
    capture('editing')
    assert js("""(()=>{const form=document.querySelector('.roster-edit'),bounds=rosterEl.getBoundingClientRect();
      return [...form.querySelectorAll('input,textarea,button')].every(el=>{const r=el.getBoundingClientRect();
        return r.left>=bounds.left&&r.right<=bounds.right&&el.scrollWidth<=el.clientWidth;});})()""")
    js("document.querySelector('.roster-edit-save').click()")
    wait("!document.querySelector('.roster-edit')")
    capture('saved')


def test_live_annotation_save_reaches_the_other_cockpit_tab(tmp_path, monkeypatch):
    """Keep both tabs on the real Bridge; only the Dashboard is a stand-in."""
    if not CDP:
        pytest.skip('requires an isolated Chromium with ORRERY_CDP_URL')
    endpoint = urlsplit(CDP)
    assert endpoint.scheme == 'http' and endpoint.hostname == '127.0.0.1' and endpoint.port
    assert endpoint.netloc == f'127.0.0.1:{endpoint.port}'

    import asyncio
    from aiohttp import web
    from test_cockpit_portrait_fallback_and_crew_counts import _start_cockpit_servers, _stop_cockpit_servers
    from test_demo_mode_browser import browser_client, wait as wait_in_browser

    agents = copy.deepcopy(AGENTS[:1])
    hold_next, held = threading.Event(), threading.Event()
    release = asyncio.Event()
    writes = []

    def configure_dashboard(app):
        @web.middleware
        async def hold_old_roster(request, handler):
            if request.path == '/api/agents' and request.query.get('scope') == 'live':
                # Serialize before waiting, so the held response really is the old one.
                response = web.json_response({'agents': agents, 'ts': time.time()})
                if hold_next.is_set():
                    hold_next.clear()
                    held.set()
                    await release.wait()
                return response
            return await handler(request)

        async def save(request):
            payload = await request.json()
            assert payload == {'name': 'BuilderFixture', 'role': 'reviewer', 'task': ''}
            writes.append(payload)
            annot = agents[0]['annot']
            annot['role'] = payload['role']
            return web.json_response({'ok': True, 'annot': annot})

        app.middlewares.append(hold_old_roster)
        app.router.add_post('/api/annotate', save)

    thread, holder = _start_cockpit_servers(
        tmp_path, monkeypatch, local_agents_fn=lambda: agents,
        peer_snapshot_fn=lambda: (200, {'configured': False}), network_core_js='',
        dashboard_version_fn=lambda: {'ok': True, 'api': 38},
        configure_dashboard=configure_dashboard,
    )
    origin = f"http://127.0.0.1:{holder['backend_port']}"
    roster_url = origin + '/telemetry/agents?scope=live'

    def tab(page):
        observed = {}
        receive = page._message

        def observe(deadline):
            message = receive(deadline)
            method, event = message.get('method'), message.get('params', {})
            request_id = event.get('requestId')
            if method == 'Network.requestWillBeSent' and event['request']['url'] == roster_url:
                observed.setdefault(request_id, {})['sent'] = event['wallTime']
            elif method == 'Network.requestWillBeSentExtraInfo':
                tag = header(event['headers'], 'if-none-match')
                if tag:
                    observed.setdefault(request_id, {})['sent_tag'] = tag
            elif method == 'Network.responseReceivedExtraInfo':
                reply = (event['statusCode'], header(event['headers'], 'etag'))
                observed.setdefault(request_id, {}).update(reply=reply, finished=True)
            elif method in ('Network.responseReceived', 'Network.loadingFailed'):
                observed.setdefault(request_id, {})['finished'] = True
            return message

        def js(expression):
            value = page.call('Runtime.evaluate', expression=expression, returnByValue=True)
            assert 'exceptionDetails' not in value, value.get('exceptionDetails')
            return value.get('result', {}).get('value')

        def wait(expression):
            assert wait_in_browser(js, expression, seconds=5), expression

        page._message = observe
        page.call('Network.enable')
        page.call('Page.addScriptToEvaluateOnNewDocument', source=(
            "localStorage.setItem('oc-term-conversation-enabled','0');"
            "localStorage.setItem('oc-first-flight-v1','{\"seen\":true,\"open\":false}');"
        ))
        page.call('Page.navigate', url=origin + '/cockpit.html')
        return js, wait, observed

    def header(headers, name):
        return next((value for key, value in headers.items() if key.lower() == name), None)

    def wait_for(js, condition, seconds=2):
        # A CDP extra-info event can arrive before or after the ordinary event.
        return wait_in_browser(lambda _: js('true') and condition(), 'true', seconds=seconds)

    role = "tiles.get('BuilderFixture')?.querySelector('.roster-role')?.textContent"
    try:
        with browser_client() as a, browser_client() as b:
            a_js, a_wait, a_observed = tab(a)
            b_js, b_wait, b_observed = tab(b)
            try:
                b.call('Page.bringToFront')
                b_wait(f"{role}==='builder' && !!lastAgentsETag")
                old_tag = b_js('lastAgentsETag')
                a.call('Page.bringToFront')
                b_wait('document.hidden')
                b.call('Page.setWebLifecycleState', state='frozen')
                a_wait(f"{role}==='builder' && !!lastAgentsETag")
                assert a_js('lastAgentsETag') == old_tag
                open_editor(a_js, a_wait)

                armed = time.time()
                hold_next.set()
                assert held.wait(5), 'pre-save roster did not reach the fake Dashboard'

                def pending_old():
                    return [event for event in a_observed.values()
                            if event.get('sent', 0) >= armed and event.get('sent_tag') == old_tag
                            and not event.get('finished')]

                assert wait_for(a_js, pending_old), 'no held conditional poll from tab A'
                old_requests = pending_old()
                assert len(old_requests) == 1, 'ambiguous held conditional poll in tab A'
                old_request = old_requests[0]

                a_js("document.querySelector('.roster-edit-role').value='reviewer';"
                     "document.querySelector('.roster-edit-save').click()")
                a_wait(f"{role}==='reviewer' && !document.querySelector('.roster-edit')")
                assert len(writes) == 1
                saved = time.time()

                b.call('Page.setWebLifecycleState', state='active')
                b.call('Page.bringToFront')  # the ordinary visibility event kicks the live poll
                b_wait(f"{role}==='reviewer' && !!lastAgentsETag")
                new_tag = b_js('lastAgentsETag')
                assert new_tag != old_tag
                assert wait_for(b_js, lambda: any(
                    event.get('sent', 0) >= saved and event.get('sent_tag') == old_tag
                    and event.get('reply') == (200, new_tag)
                    for event in b_observed.values()
                )), 'B did not receive a new wire response to its old validator'
                assert b_js("""(() => {
                    const label = tiles.get('BuilderFixture')?.querySelector('.roster-role');
                    const expected = 'reviewer';
                    if (!label?.isConnected || label.hidden || label.textContent !== expected) return false;
                    let stable = true;
                    const inspect = records => {
                        stable &&= label.isConnected && !label.hidden && label.textContent === expected &&
                            records.every(record => {
                                if (record.type === 'characterData')
                                    return record.oldValue === expected && record.target.data === expected;
                                if (record.type === 'attributes') return record.oldValue === null;
                                if (record.target !== label) return !Array.from(record.removedNodes).includes(label);
                                return record.addedNodes.length > 0 &&
                                    [...record.addedNodes, ...record.removedNodes].every(
                                        node => node.textContent === expected);
                            });
                    };
                    const observer = new MutationObserver(inspect);
                    observer.observe(label, {subtree: true, childList: true, characterData: true,
                        characterDataOldValue: true, attributes: true, attributeFilter: ['hidden'],
                        attributeOldValue: true});
                    observer.observe(label.parentNode, {childList: true});

                    const fetch = window.fetch, validator = lastAgentsETag;
                    const watch = window.fixtureRoleWatch = {settled: 0, end() {
                        inspect(observer.takeRecords());
                        observer.disconnect();
                        window.fetch = fetch;
                        return stable;
                    }};
                    window.fetch = function (...args) {
                        const sent = Date.now() / 1000;
                        const reply = fetch.apply(this, args);
                        if (args[0] === '/telemetry/agents?scope=live' &&
                            args[1]?.headers?.['If-None-Match'] === validator) reply.then(response => {
                            // The original unchanged poll handles this 304 synchronously after await.
                            if (response.status === 304 && response.headers.get('ETag') === validator)
                                queueMicrotask(() => {watch.settled = sent;});
                        }, () => {});
                        return reply;
                    };
                    return true;
                })()"""), 'could not start watching the saved role on B'
                a_js('true')
                assert not old_request.get('finished'), 'old request finished before B rendered'
            finally:
                holder['loop'].call_soon_threadsafe(release.set)

            assert wait_for(a_js, lambda: 'reply' in old_request), 'old request did not finish after release'
            assert old_request['reply'][0] in (200, 304)
            released = time.time()
            assert wait_for(b_js, lambda: any(
                event.get('sent', 0) >= released and event.get('sent_tag') == new_tag
                and event.get('reply') == (304, new_tag)
                for event in b_observed.values()
            ), seconds=5), 'the next ordinary live poll did not retain the new ETag'
            b_wait(f"window.fixtureRoleWatch.settled >= {released!r}")
            assert b_js('window.fixtureRoleWatch.end()'), 'the saved role regressed after resolving the old poll'
            assert b_js(role) == 'reviewer'
    finally:
        _stop_cockpit_servers(thread, holder)
