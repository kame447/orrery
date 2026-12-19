"""Cockpit paths to the approved Telemetry reader, with isolated synthetic Mail."""
from __future__ import annotations

import json
import os
import socket
import sys
import time
from http.client import HTTPConnection
from pathlib import Path

import pytest
from aiohttp import web

from test_cockpit_portrait_fallback_and_crew_counts import (
    CHROMIUM, _launch_chromium, _start_cockpit_servers, _stop_cockpit_servers,
)


INSTANCE = "00000000-0000-4000-8000-000000000007"
EXTERNAL = {
    "name": "FixtureMCP", "node_kind": "external_mcp", "running": False, "category": "gone",
    "terminal": False, "mail_agent_id": 7, "mail_instance_id": INSTANCE,
    "program": "orrery-daemon", "resume_capability": "no_history",
}
TERMINAL = {"name": EXTERNAL["name"], "running": True, "category": "agent", "program": "codex"}
BODY = "<img src='/private-fixture-marker'> Text shown as plain Mail"
CHROME_READER = pytest.mark.skipif(not CHROMIUM or not os.environ.get("ORRERY_TEST_MAIL_NODE_ASSETS"),
    reason="supply isolated Chrome and Telemetry's shared Mail Node Reader assets")


@pytest.fixture
def cockpit_mail(tmp_path, monkeypatch, request):
    assets = os.environ.get("ORRERY_TEST_MAIL_NODE_ASSETS")
    hits = []
    state = {"allow": True, "capability": True, "project": "first-project",
             "mode": getattr(request, "param", "legacy"), "actor": "first-viewer", "denied": {}}

    async def history(request):
        hits.append((request.path, dict(request.query)))
        if code := state["denied"].get("history"):
            return web.json_response({"ok": False, "error_code": code}, status=409)
        if not state["allow"]:
            return web.json_response({"ok": False, "error": "mail_reader_forbidden"}, status=403)
        query = request.query
        if "view_as_agent_id" in query:
            assert request.headers.get("Authorization") == "Bearer fixture-operator"
            assert query["view_as_agent_id"] == "2"
        assert query.get("mail_instance_id") == INSTANCE
        assert query.get("mail_agent_id") in {"7", "8"}
        target = {"mail_instance_id": INSTANCE, "mail_agent_id": int(query["mail_agent_id"])}
        message = {"id": 100, "subject": "Fixture subject", "direction": "outgoing",
                   "sender": {"name": EXTERNAL["name"]}, "recipients": [], "body_md": BODY,
                   "created_at": "2026-12-11T11:00:00Z"}
        return web.json_response({"ok": True, "messages": [message], "target": target,
                                  "observed_at": "2026-12-11T11:00:01Z", "next_cursor": None})

    async def asset(request):
        name = request.match_info["name"]
        if assets is None:
            return web.Response(status=404)
        mime = "text/css" if name.endswith(".css") else "application/javascript"
        return web.Response(body=(Path(assets) / name).read_bytes(), content_type=mime)

    async def embed(_request):
        return web.Response(content_type="text/html", text=f"""
          <link rel="stylesheet" href="/mail_node_reader.css">
          <script src="/mail_node_reader.js"></script>
          <button id="fixture-node">External MCP</button>
          <script>
          const reader=OrreryMailNodeReader.create({{
            request:(target,cursor,signal)=>OrreryMailNodeReader.fetchJSON(
              '/api/mail/node-history?'+OrreryMailNodeReader.query(target,cursor),signal),
          }});
          document.querySelector('#fixture-node').onclick=event=>reader.open({json.dumps(EXTERNAL)},
            {{trigger:event.currentTarget}});
          </script>
        """)

    def configure(app):
        app.router.add_get("/api/mail/node-history", history)
        app.router.add_get(r"/{name:mail_node_reader\.js|mail_node_reader\.css}", asset)
        app.router.add_get("/", embed)

    def scope():
        if state["mode"] == "fresh":
            return {"mail_instance_id": INSTANCE, "mail_reader_scope": state["actor"]}
        return {"project_key": state["project"], "scope_mode": "project"}

    def observation(path, payload):
        if code := state["denied"].get(path):
            return web.json_response({"ok": False, "error_code": code}, status=409)
        return web.json_response({**payload, **scope()})

    def graph(request):
        if "graph" in state and not request.query.get("topology_only"):
            return observation("graph", state["graph"])
        rows = [] if request.query.get("topology_only") else [EXTERNAL, {**EXTERNAL, "mail_agent_id": 8}]
        return observation("graph", {"nodes": rows, "edges": [], "spawn": []})

    def agents(_request):
        if "live" in state:
            return observation("agents", {"agents": state["live"]})
        external = {**EXTERNAL, "category": "unknown", "running": None} if state["mode"] == "fresh" else EXTERNAL
        return observation("agents", {"agents": [TERMINAL, external, {**external, "mail_agent_id": 8}]})

    thread, holder = _start_cockpit_servers(
        tmp_path, monkeypatch,
        local_agents_fn=lambda: state.get("live", [TERMINAL, EXTERNAL, {**EXTERNAL, "mail_agent_id": 8}]),
        peer_snapshot_fn=lambda: (200, {"configured": False}), network_core_js="",
        dashboard_agents_fn=agents,
        dashboard_graph_fn=graph,
        dashboard_version_fn=lambda: {"ok": True, "api": 83, "runtime_mode": state["mode"],
                                      "capabilities": {"mail_node_history": int(state["capability"])}},
        configure_dashboard=configure,
    )
    try:
        yield holder["backend_port"], hits, state
    finally:
        _stop_cockpit_servers(thread, holder)


def test_history_proxy_keeps_viewer_admission_and_fixed_route(cockpit_mail):
    port, hits, state = cockpit_mail
    query = f"?mail_instance_id={INSTANCE}&mail_agent_id=7"
    client = HTTPConnection("127.0.0.1", port, timeout=5)

    def get(path, status, **headers):
        client.request("GET", path, headers=headers)
        result = client.getresponse()
        assert result.status == status
        assert result.getheader("Cache-Control") == "no-store"
        return json.loads(result.read())

    routes = ("/api/mail/node-history", "/telemetry/mail/node-history", "/network/api/mail/node-history")
    try:
        for route in routes:
            assert get(route + query, 200)["messages"][0]["body_md"] == BODY
        assert [path for path, _ in hits] == ["/api/mail/node-history"] * len(routes)
        for headers in ({"Origin": "http://localhost:8000"}, {"Sec-Fetch-Site": "cross-site"},
                        {"Referer": "http://localhost:8000/"}, {"X-Forwarded-For": "127.0.0.1"}):
            for route in routes:
                get(route + query, 403, **headers)
        get("/api/mail/node-history" + query + "&mail_agent_id=8", 400)
        get("/api/mail/node-history" + query + "&view_as_agent_id=8", 400)
        assert len(hits) == len(routes)
        assert get("/api/mail/node-history" + query + "&view_as_agent_id=2", 200,
                   Authorization="Bearer fixture-operator")["messages"][0]["body_md"] == BODY
        state["allow"] = False
        forbidden = get("/api/mail/node-history" + query, 403)
        assert forbidden == get(
            "/network/api/mail/node-history" + query.replace("mail_agent_id=7", "mail_agent_id=8"), 403,
        )
        state["denied"]["history"] = "ACTOR_RETIRED"
        assert get("/api/mail/node-history" + query, 403) == forbidden
    finally:
        client.close()


def wait(page, expression):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if value := page.eval(expression):
            return value
        time.sleep(0.05)
    raise AssertionError(expression)


def open_past_mail(page, port):
    page.call("Page.navigate", url=f"http://127.0.0.1:{port}/cockpit.html")
    wait(page, "!!window.OrreryMailNodeReader && !!window.OC")
    page.eval("toggleRosterSearch(true);setPastPeriod('all');true")
    row = "document.querySelector('[data-past-name=FixtureMCP]')"
    wait(page, f"!!{row}")
    page.eval(f"{row}.click();true")
    wait(page, "!!document.querySelector('#mail-node-reader[open] .mail-node-body')")
    return row


@CHROME_READER
def test_reader_keeps_cached_mail_when_telemetry_goes_offline(cockpit_mail, tmp_path, monkeypatch):
    port, hits, _ = cockpit_mail
    backend = sys.modules["_cockpit_fixture_backend"]
    with _launch_chromium(str(tmp_path)) as page, socket.socket() as unavailable:
        row = open_past_mail(page, port)
        close = "document.querySelector('#mail-node-reader .mail-node-header button').click();true"
        page.eval(close)
        previous_hits = len(hits)
        unavailable.bind(("127.0.0.1", 0))
        with monkeypatch.context() as patch:
            patch.setattr(backend, "DASHBOARD_URL", f"http://127.0.0.1:{unavailable.getsockname()[1]}")
            assert page.eval("fetch('/api/version',{cache:'no-store'}).then(response=>response.status)") == 502
            assert page.eval("navigator.onLine")
            page.eval(f"{row}.click();true")
            status = wait(page, """(()=>{
                const text=document.querySelector('.mail-node-status')?.textContent;
                return text&&!text.startsWith('Loading')&&text;
            })()""")
            assert status.startswith("Offline · records shown as last observed · Last checked ")
            assert page.eval("document.querySelector('.mail-node-body').textContent") == BODY
            assert len(hits) == previous_hits

            page.eval(close)
            page.eval(f"{row}.nextElementSibling.click();true")
            wait(page, "document.querySelector('.mail-node-status')?.textContent.includes('not yet retrieved')")
            assert not page.eval("!!document.querySelector('.mail-node-body')")
        page.eval(close)
        page.eval(f"{row}.click();true")
        wait(page, "document.querySelector('.mail-node-status')?.textContent.startsWith('Last checked ')")
        assert len(hits) == previous_hits + 1


@CHROME_READER
def test_reader_keeps_cached_mail_on_return_to_the_same_offline_tab(cockpit_mail, tmp_path):
    port, hits, _ = cockpit_mail
    with _launch_chromium(str(tmp_path)) as page:
        row = open_past_mail(page, port)
        previous_hits = len(hits)
        page.eval("""Object.defineProperty(navigator,'onLine',{configurable:true,value:false});
            dispatchEvent(new Event('offline'));true""")
        wait(page, "document.querySelector('.mail-node-status').textContent.includes('last observed')")
        original = page.call("Target.getTargetInfo")["targetInfo"]["targetId"]
        other = page.call("Target.createTarget", url="about:blank")["targetId"]
        try:
            page.call("Target.activateTarget", targetId=other)
            wait(page, "document.hidden")
            assert not page.eval("!!document.querySelector('#mail-node-reader[open]')")
            page.call("Target.activateTarget", targetId=original)
            wait(page, "!document.hidden")
            page.eval(f"{row}.click();true")
            assert "last observed" in page.eval("document.querySelector('.mail-node-status').textContent")
            assert page.eval("document.querySelector('.mail-node-body').textContent") == BODY
            assert len(hits) == previous_hits
        finally:
            page.call("Target.closeTarget", targetId=other)


@CHROME_READER
def test_cockpit_verified_mcp_joins_named_mail_edges_without_merging_identities(cockpit_mail, tmp_path):
    port, hits, state = cockpit_mail
    peer = {**TERMINAL, "name": "Pilot"}
    state["live"] = [peer]
    state["graph"] = {
        "nodes": [peer, EXTERNAL,
                  {**EXTERNAL, "name": "Ambiguous", "mail_agent_id": 8},
                  {**EXTERNAL, "name": "Ambiguous", "mail_agent_id": 9},
                  {"name": "Unbound", "program": "orrery-daemon"}],
        "spawn": [],
        "edges": [
            {"source": "FixtureMCP", "target": "Pilot", "count": 3, "kind": "to"},
            {"source": "Pilot", "target": "FixtureMCP", "count": 1, "kind": "to"},
            {"source": "Ambiguous", "target": "Pilot", "count": 4},
            {"source": "Unbound", "target": "Pilot", "count": 2},
            {"source": "FixtureMCP", "target": "Offline", "count": 8},
        ],
    }
    with _launch_chromium(str(tmp_path)) as page:
        page.call("Page.navigate", url=f"http://127.0.0.1:{port}/cockpit.html")
        wait(page, "!!window.OC && !!window.OrreryRail")
        page.eval("OC.setMiniView('network');true")
        wait(page, "!!document.querySelector('#orrery [data-agent=Pilot]')")
        wait(page, "document.querySelectorAll('#orrery [data-external-mcp]').length===3")
        assert page.eval("document.querySelectorAll('#orrery .orrery-history-edge').length") == 1
        assert page.eval("""(()=>{
          const edge=document.querySelector('#orrery .orrery-mail-edge');
          document.addEventListener('oc:filter-mail-pair',e=>window.edgeFilter=e.detail,{once:true});
          edge.dispatchEvent(new MouseEvent('click',{bubbles:true}));
          return [edgeFilter.a,edgeFilter.b].sort();
        })()""") == ["FixtureMCP", "Pilot"]
        assert not hits
        page.eval("OC.setMiniView('orrery');document.querySelector('.mini-lineage-mail').click();true")
        wait(page, "!!document.querySelector('#orrery .lineage-mail-layer .orrery-mail-edge')")
        assert page.eval("""[...document.querySelectorAll(
          '#orrery .lineage-mail-layer .orrery-mail-edge')].map(e=>e.dataset.edgeCount)""") == ["4"]
        page.eval("""document.querySelector('#orrery [data-external-mcp][aria-label*=FixtureMCP]')
          .dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));true""")
        wait(page, "!!document.querySelector('#mail-node-reader[open] .mail-node-body')")
        assert hits[-1][1] == {"mail_agent_id": "7", "mail_instance_id": INSTANCE}


@CHROME_READER
def test_cockpit_external_nodes_open_mail_without_terminal_actions(cockpit_mail, tmp_path):
    port, hits, state = cockpit_mail
    origin = f"http://127.0.0.1:{port}"
    profile = tmp_path / "browser"
    profile.mkdir()
    with _launch_chromium(str(profile)) as page:
        page.call("Emulation.setFocusEmulationEnabled", enabled=True)
        page.call("Page.addScriptToEvaluateOnNewDocument", source="localStorage.setItem('oc-term-default-view','terminal')")
        page.call("Page.navigate", url=origin + "/cockpit.html")
        def ready(expression):
            return wait(page, expression)

        ready("!!window.OC && !!window.OrreryMailNodeReader")
        page.eval(r"""window.unexpected=[];window.historyReads=[];window.originalFetch=window.fetch;
          window.fetch=(url,...args)=>{
            const path=new URL(url,location.href).pathname;
            if(path.endsWith('/mail/node-history'))historyReads.push(path);
            if(/\/telemetry\/conversation(?:\/|$)|\/api\/(jump|send|terminal|pane)(?:\/|$)/.test(path))
              unexpected.push(path);
            return originalFetch(url,...args);
          };
          window.addEventListener('message',event=>{
            if(event.data?.type==='orrery-jump')unexpected.push('orrery-jump');
          });
          window.originalSend=send;send=payload=>{
            if(/attach|pane|input/.test(payload.type))unexpected.push(payload.type);
            return originalSend(payload);
          };
          OC.setMiniView('network');toggleRosterSearch(true);setPastPeriod('all');true
        """)
        ready("document.querySelectorAll('[data-past-name=FixtureMCP]').length===2")
        ready("document.querySelectorAll('#orrery [data-external-mcp]').length===2")
        assert page.eval("!!document.querySelector('#orrery [data-agent=FixtureMCP]:not([data-external-mcp])')")
        page.eval("""rosterFilter.blur();
          claimedSessions.add('TerminalFixture');
          createPane('TerminalFixture',{paneId:'%900',windowId:'@900',width:80,height:24});
          setActive('%900','auto',{forceFocus:true});
          unexpected.length=0;true""")
        ready("panes.get('%900').term.focus();document.activeElement.classList.contains('xterm-helper-textarea')")
        page.eval("document.querySelector('[data-past-name=FixtureMCP]').click();true")
        ready("!!document.querySelector('#mail-node-reader[open] .mail-node-body')")
        assert hits[-1][1]["mail_agent_id"] == "7"
        assert page.eval("historyReads") == ["/telemetry/mail/node-history"]
        assert page.eval("document.querySelector('#mail-node-reader').contains(document.activeElement)") is True
        assert page.eval("document.querySelector('.mail-node-body').textContent") == BODY
        assert not page.eval("!!document.querySelector('.mail-node-body img')")
        assert not page.eval("JSON.stringify([localStorage,sessionStorage]).includes('private-fixture-marker')")
        assert page.eval("Promise.all([indexedDB.databases(),caches.keys()])") == [[], []]
        page.eval("document.querySelector('#mail-node-reader .mail-node-header button').click();true")
        assert page.eval("document.activeElement.dataset.pastName") == EXTERNAL["name"]

        page.eval("""document.querySelectorAll('#orrery [data-external-mcp]')[1]
          .dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));true""")
        ready("!!document.querySelector('#mail-node-reader[open] .mail-node-body')")
        assert hits[-1][1]["mail_agent_id"] == "8"
        page.eval("document.querySelector('#mail-node-reader .mail-node-header button').click();true")

        page.eval("OrreryRail.openPlanetarium();true")
        ready("!!document.querySelector('#planetariumOverlay.on [data-external-mcp]')")
        page.eval("""document.querySelector('#planetariumOverlay [data-external-mcp]')
          .dispatchEvent(new KeyboardEvent('keydown',{key:' ',bubbles:true}));true""")
        ready("!!document.querySelector('#mail-node-reader[open] .mail-node-body')")
        state["project"] = "second-project"
        page.eval("pollGraph();true")
        ready("!document.querySelector('#mail-node-reader[open]') && !document.querySelector('.mail-node-body')")

        page.eval("OrreryRail.closePlanetarium();true")
        page.eval("""const frame=document.createElement('iframe');frame.id='fixture-embed';
          frame.src='/network/?embed=1';document.body.append(frame);true""")
        ready("!!document.querySelector('#fixture-embed').contentDocument?.querySelector('#fixture-node')")
        page.eval("document.querySelector('#fixture-embed').contentDocument.querySelector('#fixture-node').click();true")
        ready("!!document.querySelector('#fixture-embed').contentDocument.querySelector('.mail-node-body')")
        assert hits[-1][1]["mail_agent_id"] == "7"
        assert page.eval("unexpected") == []

        page.eval("document.querySelector('#fixture-embed').remove();true")
        state["allow"] = False
        page.eval("document.querySelector('[data-past-name=FixtureMCP]').click();true")
        ready("document.querySelector('.mail-node-status')?.textContent==='Mail history unavailable'")
        assert not page.eval("!!document.querySelector('.mail-node-body')")
        assert not page.eval("JSON.stringify([localStorage,sessionStorage]).includes('private-fixture-marker')")
        calls_after_denial = len(hits)
        state["capability"] = False
        page.eval("document.querySelector('#mail-node-reader .mail-node-header button').click();true")
        page.eval("document.querySelector('[data-past-name=FixtureMCP]').click();true")
        ready("document.querySelector('.mail-node-status')?.textContent==='Mail history unavailable'")
        assert len(hits) == calls_after_denial
        page.call("Page.reload")
        ready("!!window.OrreryMailNodeReader")
        assert not page.eval("!!document.querySelector('.mail-node-body')")


@CHROME_READER
@pytest.mark.parametrize("cockpit_mail", ["fresh"], indirect=True)
@pytest.mark.parametrize("transition", ["viewer-changed", "retired-roster", "retired-graph"])
def test_fresh_reader_discards_a_previous_viewer(cockpit_mail, tmp_path, transition):
    port, hits, state = cockpit_mail
    profile = tmp_path / "browser"
    profile.mkdir()
    with _launch_chromium(str(profile)) as page:
        page.call("Page.navigate", url=f"http://127.0.0.1:{port}/cockpit.html")
        wait(page, "!!window.OrreryMailNodeReader && mailNodeScope.mail_reader_scope==='first-viewer'")
        page.eval("toggleRosterSearch(true);setPastPeriod('all');true")
        external = "document.querySelector('[data-past-name=FixtureMCP]')"
        wait(page, f"!!{external}")
        page.eval(f"{external}.click();true")
        wait(page, "!!document.querySelector('#mail-node-reader[open] .mail-node-body')")
        calls = len(hits)

        if transition == "viewer-changed":
            state["actor"] = "second-viewer"
            page.eval("pollAgents();true")
            wait(page, "mailNodeScope.mail_reader_scope==='second-viewer'")
        elif transition == "retired-roster":
            state["denied"]["agents"] = "ACTOR_RETIRED"
            page.eval("pollAgents();true")
        else:
            state["denied"]["graph"] = "ACTOR_RETIRED"
            page.eval("pollGraph();true")
        wait(page, "!document.querySelector('#mail-node-reader[open]') && !document.querySelector('.mail-node-body')")

        page.eval("Object.defineProperty(navigator,'onLine',{configurable:true,value:false});true")
        page.eval(f"{external}.click();true")
        wait(page, "document.querySelector('.mail-node-status')?.textContent.includes('not yet retrieved')")
        assert not page.eval("!!document.querySelector('.mail-node-body')")
        assert len(hits) == calls
