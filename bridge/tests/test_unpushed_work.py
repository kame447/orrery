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
def cockpit(tmp_path, monkeypatch):
    asked = []

    async def work(request):
        asked.append(request.query["name"])
        payload = ANSWERS.get(request.query["name"])
        if request.query["name"] == "Slow":
            # The first answer is old and arrives after the second one.
            first = asked.count("Slow") == 1
            if first:
                await asyncio.sleep(2)
            payload = answer(place("orrery", 0 if first else 1))
        if request.query["name"] == "Broken":
            return web.json_response({"ok": False}, status=500)
        if payload is None:
            return web.json_response({"ok": False, "error": "agent_unavailable"}, status=404)
        return web.json_response(payload)

    rows = [{"name": name, "running": True, "category": "agent", "program": "codex", "cwd": "/home/fixture/orrery"}
            for name in ("Alpha", "Beta", "Gamma", "Delta", "Slow", "Broken")]
    thread, holder = _start_cockpit_servers(
        tmp_path, monkeypatch, local_agents_fn=lambda: rows,
        peer_snapshot_fn=lambda: (200, {"configured": False}), network_core_js="",
        configure_dashboard=lambda app: app.router.add_get("/api/unpushed-work", work))
    try:
        yield holder["backend_port"], asked
    finally:
        _stop_cockpit_servers(thread, holder)


def test_only_a_page_of_this_cockpit_reaches_telemetry(cockpit):
    port, asked = cockpit
    client = HTTPConnection("127.0.0.1", port, timeout=5)

    def get(path, **headers):
        client.request("GET", path, headers=headers)
        response = client.getresponse()
        return response.status, response.read()

    try:
        assert json.loads(get("/api/unpushed-work?name=Alpha")[1]) == WORK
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

        def send(name, event):
            page.eval(f"document.querySelector('.agent[data-name=\"{name}\"]')"
                      f".dispatchEvent(new MouseEvent('{event}'));true")

        text = "document.querySelector('#agentDetail:not([hidden]) .agent-detail-unpushed')?.innerText"
        wait("!!document.querySelector('.agent[data-name=Delta]')")
        # Passing over a row opens and leaves its card without asking Git.
        send("Beta", "mouseenter")
        send("Alpha", "mouseenter")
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
        send("Beta", "mouseenter")
        wait(f"({text}||'').includes('Nothing unpushed')")
        send("Gamma", "mouseenter")
        wait(f"({text}||'').includes('Unknown')")
        assert "0" not in page.eval(text) and "Nothing" not in page.eval(text)
        send("Delta", "mouseenter")
        wait("agentDetail.innerText.includes('Delta')")
        page.eval("new Promise(done=>setTimeout(done,700))")
        assert asked == ["Alpha", "Beta", "Gamma", "Delta"] and page.eval(f"{text}===undefined")
        send("Alpha", "mouseenter")
        page.eval("new Promise(done=>setTimeout(done,700))")
        assert asked[-1] == "Alpha" and len(asked) == 5
        # A card opened again keeps its newer answer when the older one arrives late.
        send("Slow", "mouseenter")
        end = time.time() + 15
        while asked[-1] != "Slow" and time.time() < end:
            time.sleep(0.02)
        send("Beta", "mouseenter")
        send("Slow", "mouseenter")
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
        page.eval(f"document.querySelector('.agent[data-name={name}]').dispatchEvent(new MouseEvent('mouseenter'));true")
        wait("answers.length===1")
        page.eval("new Promise(done=>setTimeout(done,700))")
        assert page.eval("[answers[0],agentDetail.hidden,agentDetail.innerText.includes(" + json.dumps(name) + ")]") == [
            503 if shown else 403, False, True]
        # The section is never drawn and removed again, only drawn or not.
        assert page.eval("[...new Set(seen)]") == ([shown] if shown else [])
        assert asked == ([name] if shown else [])
