"""Cockpit's local Travel Mode proxy and browser state, with fake Telemetry."""

import asyncio
import base64
import json
import os
from pathlib import Path

from aiohttp import ClientSession, web

from test_cockpit_tour import node, tour_browser  # noqa: F401
from test_static_assets import private_app


def test_travel_proxy_requires_own_page_and_local_dashboard(monkeypatch, tmp_path):
    async def scenario():
        calls = []

        async def dashboard(request):
            calls.append((request.method, request.headers.get('Origin')))
            if request.method == 'GET':
                return web.json_response({'mode': 'off', 'assertion_active': False})
            body = await request.json()
            if body == {'mode': 'off'}:
                raise web.HTTPTemporaryRedirect('/redirect')
            assert body == {'mode': 'idle', 'minutes': 60}
            return web.json_response({'mode': 'off', 'reason': 'low_battery'}, status=409)

        upstream = web.Application()
        upstream.router.add_route('*', '/{tail:.*}', dashboard)
        runner = web.AppRunner(upstream)
        await runner.setup()
        try:
            site = web.TCPSite(runner, '127.0.0.1', 0)
            await site.start()
            local = f'http://127.0.0.1:{runner.addresses[0][1]}'
            async with ClientSession() as bridge_session:
                def configure(backend):
                    monkeypatch.setattr(backend, 'DASHBOARD_URL', local)
                    create_app = backend.create_app

                    def app_with_session(*args, **kwargs):
                        app = create_app(*args, **kwargs)
                        app[backend.HTTP_SESSION_KEY] = bridge_session
                        return app

                    monkeypatch.setattr(backend, 'create_app', app_with_session)

                async with private_app(monkeypatch, tmp_path, configure) as (backend, client, base):
                    path = base + '/telemetry/travel-mode'
                    data = {'mode': 'idle', 'minutes': 60}
                    cases = [
                        (client.post(path, json=data), 403),
                        (client.post(path, json=data, headers={'Origin': 'https://foreign.example'}), 403),
                        (client.get(path, headers={'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'navigate'}), 403),
                        (client.get(path + '?extra=1'), 400),
                        (client.post(base + '/api/travel-mode', json=data, headers={'Origin': base}), 404),
                        (client.get(base + '/network/api/travel-mode'), 404),
                    ]
                    for action, status in cases:
                        async with action as response:
                            assert response.status == status
                    assert not calls
                    async with client.get(path) as response:
                        assert response.status == 200 and response.headers['Cache-Control'] == 'no-store'
                        assert (await response.json())['assertion_active'] is False
                    async with client.post(path, json=data, headers={'Origin': base}) as response:
                        assert response.status == 409 and (await response.json())['reason'] == 'low_battery'
                    async with client.post(path, json={'mode': 'off'}, headers={'Origin': base}) as response:
                        assert response.status == 503
                    assert calls == [('GET', local), ('POST', local), ('POST', local)]
                    monkeypatch.setattr(backend, 'DASHBOARD_URL', 'https://foreign.example:8770')
                    async with client.get(path) as response:
                        assert response.status == 503
                    assert len(calls) == 3
                    # A reachable dashboard that is not a bare local base (a
                    # path suffix or user-info host) must be refused before any
                    # request is sent, not merely fail to connect.
                    port = runner.addresses[0][1]
                    for configured in (f'{local}/prefix', f'http://127.0.0.1:{port}@127.0.0.1:{port}',
                                       f'http://localhost:{port}/'):
                        monkeypatch.setattr(backend, 'DASHBOARD_URL', configured)
                        async with client.get(path) as response:
                            assert response.status == 503
                        async with client.post(path, json=data, headers={'Origin': base}) as response:
                            assert response.status == 503
                    assert len(calls) == 3
        finally:
            await runner.cleanup()

    asyncio.run(scenario())


def wait(js, expression):
    assert js(f"""new Promise(resolve => {{
          const limit=performance.now()+6000;
          function check() {{
            if ({expression}) resolve(true);
            else if (performance.now()>=limit) resolve(false);
            else setTimeout(check,50);
          }}
          check();
        }})"""), expression


def show_power(js):
    js("""document.getElementById('settingsPopover').showPopover();
      document.querySelector('.settings-rail-item[data-block="power"]').click();""")


def capture_power(cdp, js, screenshot):
    clip = js("""(() => {
      const r=document.getElementById('settingsPopover').getBoundingClientRect();
      return {x:r.x,y:r.y,width:r.width,height:r.height,scale:1};
    })()""")
    result = cdp.call('Page.captureScreenshot', format='png', clip=clip)
    Path(screenshot).write_bytes(base64.b64decode(result['data']))


def test_power_panel_starts_and_stops_only_from_explicit_operations(tour_browser):
    cdp, js = tour_browser

    js("""window.travelCalls=[];
      window.travelFixture={mode:'off',assertion_active:false,available:true,
        power_source:'battery',battery_percent:74,reason:'off',closed_display_supported:false};
      const originalTravelFetch=window.fetch;
      window.fetch=async (url,init) => {
        if (url !== '/telemetry/travel-mode') return originalTravelFetch(url,init);
        if (window.travelDisconnected) return new Response(null,{status:503});
        if (init?.method === 'POST') {
          const payload=JSON.parse(init.body);
          travelCalls.push(payload);
          if(payload.mode==='idle') Object.assign(travelFixture,{mode:'idle',assertion_active:true,
            remaining_seconds:2771,reason:null});
          if(payload.mode==='off') Object.assign(travelFixture,{mode:'off',assertion_active:false,
            remaining_seconds:null,reason:'stopped'});
        }
        return Response.json(travelFixture);
      };""")
    show_power(js)
    wait(js, "travelModeState.textContent === 'Off'")
    assert js('travelModeMinutes.valueAsNumber') == 60
    assert js('travelModeMinutes.max') == '120'
    assert js('travelCalls') == []
    assert js("travelModePower.textContent") == 'Battery power, battery 74%'
    assert js("document.querySelector('[data-settings-block=power]').textContent.includes('Unavailable.')")
    js("travelModeMinutes.value='121';travelModeMinutes.dispatchEvent(new Event('input'))")
    assert js('travelModeStart.disabled')
    js("travelModeMinutes.value='60';travelModeMinutes.dispatchEvent(new Event('input'));travelModeStart.click()")
    wait(js, "travelModeState.textContent === 'Idle sleep prevented'")
    assert js('travelModeRemaining.textContent').startswith('Time remaining 46:')
    assert js('travelModeStart.disabled && !travelModeStop.disabled')

    if screenshot := os.environ.get('ORRERY_TRAVEL_SCREENSHOT'):
        clip = js("""(() => {
          const r=document.getElementById('settingsPopover').getBoundingClientRect();
          return {x:r.x,y:r.y,width:r.width,height:r.height,scale:1};
        })()""")
        result = cdp.call('Page.captureScreenshot', format='png', clip=clip)
        Path(screenshot).write_bytes(base64.b64decode(result['data']))

    js('window.travelDisconnected=true')
    wait(js, "travelModeState.textContent === 'State unverified'")
    assert not js('travelModeRemaining.textContent')
    assert js('travelModeStart.disabled && !travelModeStop.disabled')
    js('window.travelDisconnected=false;travelModeStop.click()')
    wait(js, "travelModeState.textContent === 'Off'")
    assert js('travelModeReason.textContent') == 'Stopped manually.'
    assert js('travelCalls') == [{'mode': 'idle', 'minutes': 60}, {'mode': 'off'}]


def test_stop_bypasses_a_pending_start_and_ignores_the_late_response(tour_browser):
    _, js = tour_browser
    js("""window.travelActions=[];
      const originalTravelFetch=window.fetch;
      window.fetch=async (url,init) => {
        if (url !== '/telemetry/travel-mode') return originalTravelFetch(url,init);
        const off={mode:'off',assertion_active:false,available:true,reason:'stopped'};
        if (!init.body) return Response.json(off);
        const body=JSON.parse(init.body);
        travelActions.push(body.mode);
        if (body.mode==='off') return Response.json(off);
        return new Promise(resolve=>{
          window.resolveStart=()=>resolve(Response.json({mode:'idle',assertion_active:true,
            available:true,remaining_seconds:3600}));
        });
      };""")
    show_power(js)
    wait(js, "!travelModeStart.disabled")
    js('travelModeStart.click()')
    assert js("travelActions.length === 1 && !travelModeStop.disabled")
    js('travelModeStop.click()')
    wait(js, "travelModeState.textContent === 'Off'")
    assert js('travelActions') == ['idle', 'off']
    js('resolveStart();new Promise(resolve=>setTimeout(resolve,50))')
    assert js("travelModeState.textContent") == 'Off'
    assert js('travelModeRemaining.textContent') == ''


def test_reopening_requires_a_fresh_observation_and_hung_polls_expire(tour_browser):
    _, js = tour_browser
    js("""window.travelReads=[];
      window.travelClockOffset=0;
      const browserNow=performance.now.bind(performance);
      performance.now=()=>browserNow()+travelClockOffset;
      const originalTravelFetch=window.fetch;
      window.fetch=async (url,init) => {
        if (url !== '/telemetry/travel-mode') return originalTravelFetch(url,init);
        return new Promise(resolve=>{
          travelReads.push(()=>resolve(Response.json({mode:'idle',assertion_active:true,
            available:true,remaining_seconds:3600})));
        });
      };""")
    show_power(js)
    wait(js, 'travelReads.length === 1')
    js('travelReads[0]()')
    wait(js, "travelModeState.textContent === 'Idle sleep prevented'")
    js('travelClockOffset+=3100')
    wait(js, 'travelReads.length === 2')
    js("document.getElementById('settingsPopover').hidePopover()")
    show_power(js)
    wait(js, 'travelReads.length === 3')
    js('travelReads[1]();new Promise(resolve=>setTimeout(resolve,50))')
    assert js("travelModeState.textContent") == 'State unverified'
    assert js('travelModeRemaining.textContent') == ''
    js('travelReads[2]()')
    wait(js, "travelModeState.textContent === 'Idle sleep prevented'")
    js('travelClockOffset+=6100')
    wait(js, "travelReads.length === 4 && travelModeState.textContent === 'State unverified'")
    assert js('travelModeRemaining.textContent') == ''
    js('travelReads[3]()')
    wait(js, "travelModeState.textContent === 'Idle sleep prevented'")


def test_closed_display_stays_unavailable_outside_the_simulator(tour_browser):
    cdp, js = tour_browser
    js("""window.previewOn=false;
      window.previewMode='off';
      window.previewCalls=[];
      const originalTravelFetch=window.fetch;
      window.fetch=async (url,init) => {
        if (url !== '/telemetry/travel-mode') return originalTravelFetch(url,init);
        if (init.body) {
          const body=JSON.parse(init.body);
          previewCalls.push(body);
          previewMode=body.mode;
        }
        return Response.json({available:true,mode:previewMode,closed_display_preview:previewOn,
          closed_display_supported:false,assertion_active:previewMode==='closed',
          remaining_seconds:previewMode==='closed'?3600:null,power_source:'battery',battery_percent:74});
      };""")
    show_power(js)
    wait(js, "travelModeState.textContent === 'Off'")
    assert js('travelModeClosed.hidden && travelModeClosed.disabled && !travelModeStart.disabled')
    js("document.getElementById('settingsPopover').hidePopover();previewOn=true")
    show_power(js)
    wait(js, '!travelModeClosed.disabled')
    assert js('!travelModeClosed.hidden && travelModeStart.disabled')
    js('travelModeClosed.click()')
    wait(js, "travelModeState.textContent === 'Closed-display simulation active'")
    assert js('travelModeClosedInfo.textContent').startswith('Simulation only.')
    assert js('travelModeRemaining.textContent').startswith('Time remaining ')
    assert js('!travelModeStop.disabled')
    if screenshot := os.environ.get('ORRERY_CLOSED_PREVIEW_SCREENSHOT'):
        capture_power(cdp, js, screenshot)
    js('travelModeStop.click()')
    wait(js, "travelModeState.textContent === 'Off'")
    assert js('previewCalls') == [{'mode': 'closed', 'minutes': 60}, {'mode': 'off'}]


def test_preview_names_the_simulated_lease_when_release_is_unconfirmed(tour_browser):
    _, js = tour_browser
    js("""const originalTravelFetch=window.fetch;
      window.fetch=async (url,init) => {
        if (url !== '/telemetry/travel-mode') return originalTravelFetch(url,init);
        return Response.json({available:true,mode:'unknown',closed_display_preview:true,
          assertion_active:null,reason:'release_unconfirmed'});
      };""")
    show_power(js)
    wait(js, "travelModeReason.textContent === 'Could not confirm restoration of the simulated lease.'")
    assert js('travelModeState.textContent') == 'State unverified'


def test_real_broker_readiness_does_not_enable_closed_controls(tour_browser):
    _, js = tour_browser
    js("""const originalTravelFetch=window.fetch;
      window.fetch=async (url,init) => {
        if (url !== '/telemetry/travel-mode') return originalTravelFetch(url,init);
        return Response.json({available:true,mode:'off',assertion_active:false,
          closed_display_supported:true});
      };""")
    show_power(js)
    wait(js, "travelModeState.textContent === 'Off'")
    assert js('travelModeClosed.hidden && travelModeClosed.disabled && !travelModeStart.disabled')
    assert js('travelModeClosedInfo.textContent').startswith('Unavailable.')


def test_simulated_closed_controls_hide_after_telemetry_disconnects(tour_browser):
    _, js = tour_browser
    js("""window.closedReads=0;window.closedClockOffset=0;
      const browserNow=performance.now.bind(performance);
      performance.now=()=>browserNow()+closedClockOffset;
      const originalTravelFetch=window.fetch;
      window.fetch=async (url,init) => {
        if (url !== '/telemetry/travel-mode') return originalTravelFetch(url,init);
        if (++closedReads === 1) return Response.json({available:true,mode:'off',
          assertion_active:false,closed_display_preview:true});
        if (closedReads === 2) return new Response(null,{status:503});
        return new Promise(()=>{});
      };""")
    show_power(js)
    wait(js, '!travelModeClosed.hidden && !travelModeClosed.disabled')
    js('closedClockOffset+=3100')
    wait(js, "closedReads === 2 && travelModeState.textContent === 'State unverified'")
    assert js('travelModeClosed.hidden && travelModeClosed.disabled')
    js('closedClockOffset+=3100')
    wait(js, 'closedReads === 3')
    assert js('travelModeClosed.hidden && !travelModeStop.disabled')
    assert js('travelModeClosedInfo.textContent').startswith('Unavailable.')


def test_power_clock_sleeps_when_settings_close_or_the_page_is_hidden():
    # Exercise the script itself without CDP or wall-clock sleeps. Simulate
    # 60 seconds closed, a layout-only change, and a coalesced close/reopen.
    source = Path(__file__).resolve().parents[1] / 'travel_mode.js'
    got = node("""
      const settings = new EventTarget(), panel = new EventTarget();
      const doc = new EventTarget(), controls = {};
      let open = false, power = false, reads = 0, checks = 0, nextId = 0, observe;
      const timers = new Map();
      global.window = global;
      global.document = doc;
      doc.getElementById = id => id === 'settingsPopover' ? settings :
        (controls[id] ??= new EventTarget());
      doc.querySelector = () => panel;
      settings.matches = () => { checks++; return open; };
      panel.getClientRects = () => power ? [{}] : [];
      global.MutationObserver = class { constructor(fn) { observe = fn; } observe() {} };
      global.setInterval = (fn, delay) => {
        if (delay !== 500) throw Error('unexpected timer cadence');
        timers.set(++nextId, fn); return nextId;
      };
      global.clearInterval = id => timers.delete(id);
      global.fetch = (url, init) => {
        if (url !== '/telemetry/travel-mode' || init.method) throw Error('unexpected request');
        reads++; return new Promise(() => {});
      };
      const tick = () => [...timers.values()].forEach(fn => fn());
      const toggle = () => settings.dispatchEvent(new Event('toggle'));
      const close = () => {
        settings.dispatchEvent(Object.assign(new Event('beforetoggle'), {newState:'closed'}));
        open = false;
      };
      const snapshot = () => [timers.size, reads];
      require(""" + json.dumps(str(source)) + """);
      const before = checks;
      for (let i = 0; i < 120; i++) tick();
      const idle = [checks - before, ...snapshot()];
      open = true; toggle(); observe(); toggle();
      const other = snapshot();
      power = true; tick(); observe(); toggle();
      const shown = snapshot();
      close(); const closing = snapshot();
      open = true; toggle(); const reopened = snapshot();
      doc.hidden = true; doc.dispatchEvent(new Event('visibilitychange')); observe();
      const hidden = snapshot();
      doc.hidden = false; doc.dispatchEvent(new Event('visibilitychange')); observe();
      const restored = snapshot();
      close(); toggle(); observe();
      const final = snapshot();
      console.log(JSON.stringify({idle, other, shown, closing, reopened, hidden, restored, final}));
    """)
    assert got == {
        'idle': [0, 0, 0], 'other': [1, 0], 'shown': [1, 1], 'closing': [0, 1],
        'reopened': [1, 2], 'hidden': [0, 2], 'restored': [1, 3], 'final': [0, 3],
    }
