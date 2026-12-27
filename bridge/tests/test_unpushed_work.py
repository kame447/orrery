"""The agent card's unpushed work: this computer's cockpit only, read when a card opens."""
import asyncio
import json
import time
from http.client import HTTPConnection

import pytest
from aiohttp import web

from test_cockpit_portrait_fallback_and_crew_counts import (
    CHROMIUM, _launch_chromium, _start_cockpit_servers, _stop_cockpit_servers,
)
from test_cockpit_tour import tour_browser
from test_mini_orrery_selection import mini_browser

OPT_IN = "X-Orrery-Unpushed-Work"


def place(folder, unpushed, **extra):
    return {"folder": folder, "repository": None, "state": "git", "unpushed": unpushed, "uncommitted": False,
            "detached": False, "upstream": True, "shared_with": [], "shared_more": 0, **extra}


def answer(*places, more=0):
    return {"ok": True, "known": bool(places), "source": "file_reservations", "places": list(places),
            "more": more, "checked_at": "2026-12-23T08:20:00+00:00"}


WORK = answer(
    place("orrery-telemetry-cancel-closed", 1, upstream=False),
    place("shared-tree", 2, uncommitted=True, shared_with=["CalmBohr", "WarmNoether"], shared_more=1),
    place("same", 0, repository="orrery"),
    place("<img src=x>", 3, detached=True, uncommitted=None),
    place("gone", None, state="missing"), more=2)
ANSWERS = {"Alpha": WORK, "Beta": answer(place("orrery", 0)), "Gamma": answer()}


@pytest.fixture
def dashboard():
    return {"api": 87, "answers": dict(ANSWERS), "requests": [], "require_opt_in": False}


@pytest.fixture
def cockpit(tmp_path, monkeypatch, dashboard):
    asked = []

    async def work(request):
        name = request.query["name"]
        asked.append(name)
        values = request.headers.getall(OPT_IN, [])
        dashboard["requests"].append((name, values, request.headers.get("Cookie"), request.headers.get("Authorization")))
        if dashboard["require_opt_in"] and values != ["1"]:
            return web.json_response({"ok": False}, status=403)
        payload = dashboard["answers"].get(name)
        if name == "Slow":
            # The first answer is old and arrives after the second one.
            first = asked.count("Slow") == 1
            if first:
                await asyncio.sleep(2)
            payload = answer(place("orrery", 0 if first else 1))
        if name == "Broken":
            return web.json_response({"ok": False}, status=500)
        if name == "Refused":
            return web.json_response({"ok": False}, status=403)
        if name == "Redirect":
            raise web.HTTPFound("/api/unpushed-work?name=Beta")
        if payload is None:
            return web.json_response({"ok": False, "error": "agent_unavailable"}, status=404)
        return web.json_response({"name": name, **payload})

    rows = [{"name": name, "running": True, "category": "agent", "program": "codex", "cwd": "/home/fixture/orrery"}
            for name in ("Alpha", "Beta", "Gamma", "Delta", "Slow", "Broken")]
    thread, holder = _start_cockpit_servers(
        tmp_path, monkeypatch, local_agents_fn=lambda: rows,
        peer_snapshot_fn=lambda: (200, {"configured": False}), network_core_js="",
        dashboard_version_fn=lambda: {"ok": True, "api": dashboard["api"]},
        configure_dashboard=lambda app: app.router.add_get("/api/unpushed-work", work))
    try:
        yield holder["backend_port"], asked
    finally:
        _stop_cockpit_servers(thread, holder)


def test_only_a_page_of_this_cockpit_reaches_telemetry(cockpit):
    port, asked = cockpit
    client = HTTPConnection("127.0.0.1", port, timeout=5)

    def get(path, **headers):
        client.request("GET", path, headers={OPT_IN: "1", **headers})
        response = client.getresponse()
        return response.status, response.read()

    try:
        assert json.loads(get("/api/unpushed-work?name=Alpha")[1]) == {"name": "Alpha", **WORK}
        assert asked == ["Alpha"]
        for path in ("/api/unpushed-work?name=Alpha", "/network/api/unpushed-work?name=Alpha",
                     "/network/%61pi/unpushed-work?name=Alpha"):
            for headers in ({"X-Forwarded-For": "100.64.0.2"}, {"X-Forwarded-Host": "mac.example.ts.net"},
                            {"Forwarded": "for=100.64.0.2"}, {"Host": "mac.example.ts.net"},
                            {"Origin": "https://example.com"}, {"Sec-Fetch-Site": "cross-site"}):
                assert get(path, **headers)[0] == 403, (path, headers)
        assert get("/api/unpushed-work")[0] == 400
        assert get("/telemetry/peer-relay/other/api/unpushed-work?name=Alpha")[0] in (400, 403, 404)
        assert asked == ["Alpha"]
        assert get("/api/unpushed-work?name=Nobody")[0] == 404
    finally:
        client.close()


def test_only_one_explicit_card_request_is_relayed(cockpit, dashboard):
    port, asked = cockpit
    client = HTTPConnection("127.0.0.1", port, timeout=5)
    path = "/api/unpushed-work?name=Alpha"
    headers = {OPT_IN: "1"}
    dashboard["require_opt_in"] = True

    def request(url, fields=headers, method="GET"):
        client.request(method, url, headers=fields)
        response = client.getresponse()
        response.read()
        return response.status

    try:
        assert request(path, headers | {"Cookie": "example=1", "Authorization": "fixture"}) == 200
        assert dashboard["requests"] == [("Alpha", ["1"], None, None)]
        assert request(path, {}) == 403
        assert request(path, {OPT_IN: "0"}) == 403
        client.putrequest("GET", path)
        client.putheader(OPT_IN, "1")
        client.putheader(OPT_IN, "1")
        client.endheaders()
        response = client.getresponse()
        response.read()
        assert response.status == 403
        for key, value in (("X-Forwarded-Port", str(port)), ("X-Real-IP", "127.0.0.1"),
                           ("Sec-Fetch-Site", "same-site"), ("Referer", "https://example.invalid/")):
            assert request(path, headers | {key: value}) == 403
        for url in ("/network" + path, path.replace("/api", "/%61pi")):
            assert request(url) == 403
        for extra in ("&name=Beta", "&path=test", "@peer"):
            assert request(path + extra) == 400
        assert request(path, headers | {"Content-Type": "application/json"}, "POST") == 405
        assert asked == ["Alpha"]
        assert request(path.replace("Alpha", "Refused")) == 403
        assert request(path.replace("Alpha", "Redirect")) == 503
        assert asked == ["Alpha", "Refused", "Redirect"]
    finally:
        client.close()


def hover(page, name):
    point = page.eval(f"""(() => {{
      const row = document.querySelector('.agent[data-name="{name}"]');
      row.scrollIntoView({{block: 'nearest'}});
      const r = row.getBoundingClientRect();
      return {{x: r.left + r.width / 2, y: r.top + r.height / 2}};
    }})()""")
    page.call("Input.dispatchMouseEvent", type="mouseMoved", **point)


@pytest.mark.skipif(not CHROMIUM, reason="needs an isolated Chrome")
def test_the_card_asks_once_per_opening_and_tells_the_states_apart(cockpit, tmp_path):
    port, asked = cockpit
    with _launch_chromium(str(tmp_path)) as page:
        page.call("Page.navigate", url=f"http://127.0.0.1:{port}/cockpit.html")

        def wait(expression):
            end = time.time() + 15
            while time.time() < end:
                if page.eval(expression):
                    return
                time.sleep(0.05)
            raise AssertionError((expression, page.eval("document.getElementById('agentDetail')?.innerText")))

        text = "document.querySelector('#agentDetail:not([hidden]) .agent-detail-unpushed')?.innerText"
        wait("!!document.querySelector('.agent[data-name=Delta]')")
        # Passing over a row opens and leaves its card without asking Git.
        hover(page, "Beta")
        hover(page, "Alpha")
        wait(f"({text}||'').includes('cancel-closed')")
        assert asked == ["Alpha"]
        shown = page.eval(text)
        for line in ("1 commit · no upstream", "2 commits · uncommitted changes",
                     "Also used by CalmBohr, WarmNoether and 1 more", "same (orrery)", "Nothing unpushed",
                     "<img src=x>", "3 commits · uncommitted unknown · detached", "Folder missing",
                     "2 more folders not checked", "From file reservations · as of last fetch · checked"):
            assert line in shown, (line, shown)
        # Roster updates redraw the open card but never ask again.
        page.eval("showAgentDetail(detailAnchor);new Promise(done=>setTimeout(done,700))")
        assert asked == ["Alpha"]
        hover(page, "Beta")
        wait(f"({text}||'').includes('Nothing unpushed')")
        hover(page, "Gamma")
        wait(f"({text}||'').includes('Unknown')")
        assert "0" not in page.eval(text) and "Nothing" not in page.eval(text)
        hover(page, "Delta")
        wait("agentDetail.innerText.includes('Delta')")
        page.eval("new Promise(done=>setTimeout(done,700))")
        assert asked == ["Alpha", "Beta", "Gamma", "Delta"] and page.eval(f"{text}===undefined")
        hover(page, "Alpha")
        page.eval("new Promise(done=>setTimeout(done,700))")
        assert asked[-1] == "Alpha" and len(asked) == 5
        # A card opened again keeps its newer answer when the older one arrives late.
        hover(page, "Slow")
        end = time.time() + 15
        while asked[-1] != "Slow" and time.time() < end:
            time.sleep(0.02)
        hover(page, "Beta")
        hover(page, "Slow")
        wait(f"({text}||'').includes('1 commit')")
        page.eval("new Promise(done=>setTimeout(done,2300))")
        assert asked[-2:] == ["Slow", "Slow"] and "1 commit" in page.eval(text)


@pytest.mark.skipif(not CHROMIUM, reason="needs an isolated Chrome")
@pytest.mark.parametrize("headers, name, shown", [
    ({}, "Broken", "Unpushed work\nCould not check"),
    ({"X-Forwarded-For": "100.64.0.2"}, "Alpha", None)], ids=["failed-here", "refused-elsewhere"])
def test_another_device_never_sees_the_section_but_a_failure_here_is_told(cockpit, tmp_path, headers, name, shown):
    port, asked = cockpit
    with _launch_chromium(str(tmp_path)) as page:
        page.call("Network.enable")
        page.call("Network.setExtraHTTPHeaders", headers=headers)
        page.call("Page.navigate", url=f"http://127.0.0.1:{port}/cockpit.html")

        def wait(expression):
            end = time.time() + 15
            while time.time() < end:
                if page.eval(expression):
                    return
                time.sleep(0.05)
            raise AssertionError((expression, page.eval("agentDetail.innerText")))

        wait(f"!!document.querySelector('.agent[data-name={name}]')")
        page.eval("""window.seen=[];window.answers=[];
          const ask=window.fetch.bind(window);
          window.fetch=async(url,...rest)=>{const response=await ask(url,...rest);
            if(String(url).includes('/unpushed-work'))answers.push(response.status);return response;};
          new MutationObserver(()=>{const part=agentDetail.querySelector('.agent-detail-unpushed');
            if(part)seen.push(part.innerText);}).observe(agentDetail,{childList:true,subtree:true});true""")
        hover(page, name)
        wait("answers.length===1")
        page.eval("new Promise(done=>setTimeout(done,700))")
        assert page.eval("[answers[0],agentDetail.hidden,agentDetail.innerText.includes(" + json.dumps(name) + ")]") == [
            503 if shown else 403, False, True]
        # The section is never drawn and removed again, only drawn or not.
        assert page.eval("[...new Set(seen)]") == ([shown] if shown else [])
        assert asked == ([name] if shown else [])


@pytest.mark.skipif(not CHROMIUM, reason="needs an isolated Chrome")
def test_card_across_upgrade_and_rollback(cockpit, dashboard, tmp_path):
    port, asked = cockpit
    marker = "document.querySelector('#agentDetail:not([hidden]) .agent-detail-unpushed')"
    old87 = answer(place("first", 1, upstream=False))
    old88 = answer(place("second", 2, detached=True, upstream=False))

    def current(folder, state, count, dirty):
        return {"folder": folder, "repository": None, "state": state,
                "unpushed": count, "uncommitted": dirty, "shared_with": [], "shared_more": 0}

    current88 = {**answer(current("published", "git", 0, False),
                          current("new", "no_remote_refs", None, True),
                          current("local", "no_remote", None, False),
                          current("busy", "unavailable", None, True),
                          current("pending", "git", 1, None), more=2), "unchecked": True}
    with _launch_chromium(str(tmp_path)) as page:
        def wait(expression):
            end = time.monotonic() + 10
            while time.monotonic() < end:
                if value := page.eval(expression):
                    return value
                time.sleep(.05)
            pytest.fail(f"{expression}: {page.eval('agentDetail.innerText')}")

        page.call("Page.navigate", url=f"http://127.0.0.1:{port}/cockpit.html")
        wait("!!document.querySelector('.agent[data-name=Alpha]')")

        def open_card(api, require_header, payload):
            # Leave the roster between opens. A programmatic focus() alone
            # need not leave the row in the browser's :focus-visible state.
            page.call("Input.dispatchMouseEvent", type="mouseMoved", x=8, y=8)
            wait("agentDetail.hidden")
            dashboard["api"] = api
            dashboard["require_opt_in"] = require_header
            dashboard["answers"]["Alpha"] = payload
            before = len(asked)
            # Keep the same cockpit open while the Dashboard changes underneath it.
            hover(page, "Alpha")
            wait("!agentDetail.hidden && detailAnchor?.dataset.agent === 'Alpha' && detailAnchor.matches(':hover')")
            assert not page.eval(f"!!{marker}")
            shown = wait(f"{marker}?.innerText")
            assert asked[before:] == ["Alpha"]
            return shown

        assert "1 commit · no upstream" in open_card(87, False, old87)
        assert "2 commits · detached" in open_card(88, False, old88)
        shown = open_card(88, True, current88)
        for line in ("Nothing unpushed · No changes", "No remote-tracking refs · uncommitted changes",
                     "No remote · No changes", "Unpushed count unknown · uncommitted changes",
                     "1 commit · uncommitted unknown", "2 more folders not checked",
                     "Some reservations could not be checked"):
            assert line in shown, shown
        for wrong in ("no upstream", "detached", "null commits", "second"):
            assert wrong not in shown
        unknown = open_card(88, True, {**answer(), "unchecked": True})
        assert "Unknown" in unknown and "Some reservations could not be checked" in unknown
        assert "No file reservations" not in unknown
        for invalid in (answer(current("unknown", "git", 0, False)), {**current88, "unchecked": None},
                        {**current88, "name": "Beta"}):
            assert "Could not check" in open_card(88, True, invalid)
        # Roll back the Dashboard first, even when its API generation stays at 88.
        again = open_card(88, False, old88)
        assert "2 commits · detached" in again and "Some reservations" not in again
        assert "1 commit · no upstream" in open_card(87, False, old87)
        assert dashboard["requests"] == [("Alpha", ["1"], None, None)] * 9


@pytest.fixture
def work_card(mini_browser):
    _, evaluate = mini_browser
    evaluate("""(() => {
      const original = window.fetch;
      window.checks = [];
      window.fetch = (url, options) => {
        if (!String(url).startsWith('/api/unpushed-work')) return original(url, options);
        return new Promise(reply => checks.push({url, options, at:performance.now(), reply}));
      };
      window.place = {folder:'garden',repository:null,state:'git',unpushed:0,uncommitted:false,
        shared_with:[],shared_more:0};
      window.snapshot = {ok:true,name:'Pilot',known:true,source:'file_reservations',
        checked_at:'2026-01-01T12:00:00Z',places:[place],more:0,unchecked:false};
      window.workText = () => agentDetail.querySelector('.agent-detail-unpushed')?.innerText || '';
      window.wait = (ms=350) => new Promise(resolve => setTimeout(resolve, ms));
      window.answer = async (data=snapshot, status=200, request=checks.at(-1)) => {
        if (!request) return workText();
        const response = new Response(typeof data==='string' ? data : JSON.stringify(data), {status});
        // A timer may fire before Response.json() has read the body.
        const read = response.json.bind(response);
        const consumed = new Promise(resolve => { response.json = () => read().finally(resolve); });
        request.reply(response);
        if (response.ok) await Promise.race([consumed, wait(1000)]);
        await wait(0);
        return workText();
      };
      permissionApi=55;permissionApiCheckedAt=performance.now();
      currentAgents.forEach(tileFor);
      window.pilot = tiles.get('Pilot');
      window.helper = tiles.get('Helper');
    })()""")
    return evaluate


def test_open_once_and_keep_focus_through_redraw_and_mini_escape(work_card):
    result = work_card("""(async () => {
      pilot.dispatchEvent(new MouseEvent('mouseenter'));
      pilot.dispatchEvent(new MouseEvent('mouseleave'));
      await wait();
      const passed = checks.length;
      const start = performance.now();
      pilot.focus();
      showAgentDetail(pilot);
      await wait();
      const first = checks[0];
      const text = await answer();
      currentAgentNamed('Pilot').annot = {role:'Review'};
      showAgentDetail(pilot);
      await wait();
      const stable = workText() === text && document.activeElement === pilot;
      const opened = checks.length;
      hideAgentDetail(pilot);
      const node = () => document.querySelector('#orrery [data-agent="Helper"]');
      const draw = () => document.dispatchEvent(new CustomEvent('oc:agents',{detail:{agents:currentAgents}}));
      const key = (el, key) => el.dispatchEvent(new KeyboardEvent('keydown',{key,bubbles:true}));
      node().focus(); key(node(),'F2');
      const control = document.activeElement;
      draw();
      await wait();
      draw();
      const mini = await answer({...snapshot,name:'Helper',places:[{...place,unpushed:2,uncommitted:true}]});
      draw();
      await wait();
      const kept = document.activeElement === control && agentDetail.hasAttribute('data-mini-dock') &&
        detailAnchor === node() && workText() === mini;
      key(document.activeElement,'Escape');
      return {passed,opened,text,stable,delayed:first?.at-start>=295,mini,kept,
        paths:checks.map(c=>c.url),opted:checks.every(c=>c.options.headers?.['X-Orrery-Unpushed-Work']==='1'),
        closed:agentDetail.hidden && !workText() && document.activeElement===node()};
    })()""")
    assert result['passed'] == 0 and result['opened'] == 1 and result['delayed']
    assert result['paths'] == ['/api/unpushed-work?name=Pilot', '/api/unpushed-work?name=Helper']
    assert 'Nothing unpushed · No changes' in result['text'] and result['stable']
    assert '2 commits · uncommitted changes' in result['mini']
    assert result['opted'] and result['kept'] and result['closed']


def test_discard_closed_replaced_and_reused_names_and_skip_peer_and_demo(work_card):
    result = work_card("""(async () => {
      pilot.focus(); await wait();
      const old = checks.at(-1);
      hideAgentDetail(pilot); showAgentDetail(pilot); await wait();
      await answer({...snapshot,places:[{...place,unpushed:2}]});
      const current = await answer(snapshot,200,old);
      hideAgentDetail(pilot); showAgentDetail(pilot);
      const fresh = !workText();
      await wait();
      const reused = checks.at(-1);
      currentAgentNamed('Pilot').mail_agent_id = 123;
      showAgentDetail(pilot); await wait();
      const changed = await answer(snapshot,200,reused);
      hideAgentDetail(pilot); showAgentDetail(pilot); await wait();
      const switched = checks.at(-1);
      helper.focus(); await answer(snapshot,200,switched);
      const clean = !workText();
      hideAgentDetail(helper);
      OrreryDemo.on = true; showAgentDetail(helper); await wait();
      hideAgentDetail(helper); OrreryDemo.on = false;
      helper.__ocPeerDetail = {...agentDetailModel(currentAgentNamed('Helper'),'',[],55),raw:{}};
      showAgentDetail(helper); await wait();
      return {current,fresh,changed,clean,aborted:[old,reused,switched].every(c=>c?.options.signal?.aborted),
        names:checks.map(c=>c.url.split('=')[1])};
    })()""")
    assert result['names'] == ['Pilot'] * 4
    assert '2 commits' in result['current'] and result['fresh'] and not result['changed']
    assert result['aborted'] and result['clean']
