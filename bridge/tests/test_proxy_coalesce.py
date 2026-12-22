"""The backend shares one dashboard request among identical polls (2026-10-01).

Every cockpit tab and pane window polls /telemetry/agents, /telemetry/graph and
/telemetry/messages. While one of these is on its way to the dashboard, the
same request from another tab now waits for that answer instead of starting a
second computation. Nothing is cached: once the answer is in, the next request
goes to the dashboard again.

These run proxy_dashboard against a fake dashboard on a free local port.
Run from bridge/: ``python -m pytest tests/test_proxy_coalesce.py``.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from aiohttp import ClientSession, ClientTimeout, web

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import orrery_backend as ob  # noqa: E402

GRAPH = {"spawn": [{"source": "Mom", "target": "Kid"}], "nodes": 2}
AGENTS = {"agents": [{"name": "Kid", "running": True}, {"name": "Mom", "running": False}]}


class FakeDashboard:
    """Answers after `delay` seconds and counts what it was asked."""

    def __init__(self, delay: float = 0.3, status: int = 200):
        self.delay, self.status, self.asked = delay, status, []

    async def handle(self, request: web.Request) -> web.Response:
        self.asked.append(request.path_qs)
        await asyncio.sleep(self.delay)
        if request.path == "/api/annotations":
            return web.json_response({"annotations": {"Kid": {"role": "reader"}}})
        if self.status != 200:
            return web.json_response({"error": "busy"}, status=self.status)
        if request.path == "/api/graph":
            return web.json_response(GRAPH)
        if request.path == "/api/agents":
            return web.json_response(AGENTS)
        return web.json_response({"ok": True, "now": 1, "messages": [], "asked": request.path_qs})

    def asked_for(self, path: str) -> int:
        return sum(1 for p in self.asked if p.split("?")[0] == path)


async def start(app: web.Application, **options) -> tuple[web.AppRunner, str]:
    runner = web.AppRunner(app, **options)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    return runner, f"http://127.0.0.1:{port}"


def run(scenario, dashboard: FakeDashboard, upstream_timeout: float = 6, *, configure=None):
    async def main():
        upstream = web.Application()
        upstream.router.add_route("GET", "/{tail:.*}", dashboard.handle)
        up_runner, up_url = await start(upstream)
        old_url, ob.DASHBOARD_URL = ob.DASHBOARD_URL, up_url
        ob._annotations_cache = (0.0, {})
        backend = web.Application(middlewares=[ob.own_page_only])
        backend[ob.TMUX_BIN_KEY] = ob.LegacyTargetBoundary("tmux")
        backend[ob.HTTP_SESSION_KEY] = ClientSession(timeout=ClientTimeout(total=upstream_timeout))
        backend[ob.PROXY_INFLIGHT_KEY] = {}
        if configure is not None:
            configure(backend)
        for path in ob.PROXY_ROUTES:
            backend.router.add_get(path, ob.proxy_dashboard)
        # cancel a handler when its client goes, as some aiohttp setups do, so
        # a tab that leaves would take the shared request with it if unshielded
        runner, url = await start(backend, handler_cancellation=True)
        try:
            async with ClientSession() as client:
                async def get(path: str) -> tuple[int, object]:
                    async with client.get(url + path) as response:
                        return response.status, json.loads(await response.read())
                return await scenario(get, client, url, backend)
        finally:
            await runner.cleanup()
            await backend[ob.HTTP_SESSION_KEY].close()
            await up_runner.cleanup()
            ob.DASHBOARD_URL = old_url
    return asyncio.run(main())


# ---------------------------------------------------------------- positive

def test_tabs_asking_at_the_same_time_share_one_dashboard_request():
    dash = FakeDashboard()

    async def scenario(get, *_):
        return await asyncio.gather(*(get("/telemetry/graph?all=1&spawn_only=1") for _ in range(4)))
    answers = run(scenario, dash)
    assert answers == [(200, GRAPH)] * 4
    assert dash.asked == ["/api/graph?all=1&spawn_only=1"]


def test_a_tab_that_asks_while_the_answer_is_on_its_way_gets_it_too():
    dash = FakeDashboard(delay=0.4)

    async def scenario(get, *_):
        first = asyncio.ensure_future(get("/telemetry/agents"))
        await asyncio.sleep(0.2)
        return [await get("/telemetry/agents"), await first]
    second, first = run(scenario, dash)
    assert first == second
    assert dash.asked_for("/api/agents") == 1


def test_the_shared_answer_is_the_same_as_an_unshared_one():
    """Same payload, annotations merged in, as before the change."""
    dash = FakeDashboard(delay=0.05)

    async def scenario(get, client, url, backend):
        shared = await asyncio.gather(get("/telemetry/agents"), get("/telemetry/agents"))
        ob._annotations_cache = (0.0, {})
        direct = await ob.fetch_proxied(backend[ob.HTTP_SESSION_KEY], "/telemetry/agents",
                                        ob.DASHBOARD_URL + "/api/agents")
        return shared, json.loads(direct[0])
    shared, direct = run(scenario, dash)
    assert shared[0] == shared[1] == (200, direct)
    assert direct["agents"][0]["annot"]["role"] == "reader"


def test_a_tab_closing_mid_request_does_not_cancel_the_others():
    dash = FakeDashboard(delay=0.5)

    async def scenario(get, *_):
        leaving = asyncio.ensure_future(get("/telemetry/graph?all=1&spawn_only=1"))
        await asyncio.sleep(0.1)
        staying = asyncio.ensure_future(get("/telemetry/graph?all=1&spawn_only=1"))
        await asyncio.sleep(0.1)
        leaving.cancel()
        return await staying
    assert run(scenario, dash) == (200, GRAPH)
    assert dash.asked_for("/api/graph") == 1


# ---------------------------------------------------------------- negative

def test_nothing_is_kept_once_the_answer_is_in():
    """The next poll asks the dashboard again: no value older than before."""
    dash = FakeDashboard(delay=0.05)

    async def scenario(get, client, url, backend):
        await get("/telemetry/graph?all=1&spawn_only=1")
        await get("/telemetry/graph?all=1&spawn_only=1")
        return dict(backend[ob.PROXY_INFLIGHT_KEY])
    assert run(scenario, dash) == {}
    assert dash.asked_for("/api/graph") == 2


def test_different_queries_are_not_shared():
    dash = FakeDashboard()

    async def scenario(get, *_):
        return await asyncio.gather(get("/telemetry/messages?since=10&limit=40"),
                                    get("/telemetry/messages?since=20&limit=40"))
    a, b = run(scenario, dash)
    assert a[1]["asked"] == "/api/messages-since?since=10&limit=40"
    assert b[1]["asked"] == "/api/messages-since?since=20&limit=40"
    assert dash.asked_for("/api/messages-since") == 2


def test_routes_that_are_not_polled_are_not_shared():
    dash = FakeDashboard()

    async def scenario(get, *_):
        return await asyncio.gather(get("/telemetry/spawn-status?name=Kid"),
                                    get("/telemetry/spawn-status?name=Kid"))
    run(scenario, dash)
    assert dash.asked_for("/api/spawn-status") == 2


def test_a_dashboard_that_times_out_gives_every_waiting_tab_a_502_and_is_asked_again_next():
    dash = FakeDashboard(delay=0.6)

    async def scenario(get, client, url, backend):
        both = await asyncio.gather(get("/telemetry/agents"), get("/telemetry/agents"))
        left = dict(backend[ob.PROXY_INFLIGHT_KEY])
        dash.delay = 0
        return both, left, await get("/telemetry/agents")
    both, left, after = run(scenario, dash, upstream_timeout=0.3)
    assert both == [(502, {"error": "dashboard slow"})] * 2
    assert left == {}
    assert after[0] == 200
    assert dash.asked_for("/api/agents") == 2


def test_permission_roster_does_not_join_the_short_background_poll(monkeypatch):
    dash = FakeDashboard(delay=0.15)
    monkeypatch.setattr(ob, "ACTION_ROSTER_PROXY_TIMEOUT", 0.8)

    async def scenario(get, client, url, backend):
        regular = asyncio.create_task(get("/telemetry/agents?scope=live"))
        await asyncio.sleep(0.01)
        async def check_permission():
            async with client.get(url + "/telemetry/agents?scope=live",
                                  headers={"X-Orrery-Action-Check": "1"}) as response:
                return response.status, await response.json()
        actions = await asyncio.gather(check_permission(), check_permission())
        return await regular, actions

    regular, actions = run(scenario, dash, upstream_timeout=0.05)
    assert regular == (502, {"error": "dashboard slow"})
    assert [status for status, _ in actions] == [200, 200]
    assert actions[0] == actions[1]
    assert dash.asked_for("/api/agents") == 2


def test_live_roster_etag_uses_the_final_representation_after_a_current_read(monkeypatch):
    from session_actions import ACTIONS_KEY

    dash = FakeDashboard(delay=0)
    payload = {"agents": [{"name": "Kid", "running": True, "last_active": 120,
                           "last_active_rel": "59s 前"}],
               "project_key": "/fixture", "mail_reader_scope": "first-viewer"}
    progress = {}
    encoded_rosters = []

    def dumps(value, **kwargs):
        if isinstance(value, dict) and "session_actions" in value:
            encoded_rosters.append(value)
        return json.dumps(value, **kwargs)

    monkeypatch.setattr(ob, "json", SimpleNamespace(loads=json.loads, dumps=dumps))

    async def handle(request):
        assert "If-None-Match" not in request.headers
        assert "X-Orrery-Live-ETag" not in request.headers
        if request.path != "/api/agents" or dash.status != 200:
            return await FakeDashboard.handle(dash, request)
        dash.asked.append(request.path_qs)
        return web.json_response({**payload, "ts": len(dash.asked)})

    dash.handle = handle

    def configure(app):
        app[ACTIONS_KEY] = SimpleNamespace(active=True, progress=lambda: dict(progress))

    async def scenario(_get, client, url, _backend):
        live = url + "/telemetry/agents?scope=live"
        opt_in = {"X-Orrery-Live-ETag": "1"}
        async with client.get(live, headers=opt_in) as response:
            assert response.status == 200
            first = await response.json()
            assert first["agents"][0]["annot"]["role"] == "reader"
            assert first["agents"][0]["last_active_rel"] == "59s 前"
            assert first["session_actions"] == {}
            tag = response.headers["ETag"]
            assert tag.startswith('W/"')
        conditional = {**opt_in, "If-None-Match": tag}
        payload["agents"][0]["last_active_rel"] = "1m 前"
        async with client.get(live, headers=conditional) as response:
            assert response.status == 304
            assert response.headers["ETag"] == tag
            assert response.headers["Cache-Control"] == "no-store"
            assert await response.read() == b""
        assert dash.asked_for("/api/agents") == 2
        assert len(encoded_rosters) == 1  # Do not serialize a body for a 304.

        progress["Kid"] = "exiting"
        async with client.get(live, headers=conditional) as response:
            assert response.status == 200
            assert (await response.json())["session_actions"] == progress
            conditional["If-None-Match"] = response.headers["ETag"]

        for change in (
            lambda: payload["agents"][0].update(last_active=121),
            lambda: payload.update(project_key="/second-project"),
            lambda: payload.update(mail_reader_scope="second-viewer"),
        ):
            change()
            async with client.get(live, headers=conditional) as response:
                assert response.status == 200
                assert (await response.json())["ts"] > first["ts"]
                assert response.headers["ETag"] != conditional["If-None-Match"]
                conditional["If-None-Match"] = response.headers["ETag"]

        for endpoint, headers in ((live, {"If-None-Match": conditional["If-None-Match"]}),
                                  (url + "/telemetry/agents?days=7", conditional),
                                  (live, {**conditional, "X-Orrery-Action-Check": "1"})):
            async with client.get(endpoint, headers=headers) as response:
                assert response.status == 200
                assert "ETag" not in response.headers

        for status in (403, 409, 503):
            dash.status = status
            async with client.get(live, headers=conditional) as response:
                assert response.status == status
                assert "ETag" not in response.headers

    run(scenario, dash, configure=configure)


def test_a_shared_live_roster_checks_each_tabs_etag_after_admission():
    dash = FakeDashboard()

    async def scenario(_get, client, url, _backend):
        live = url + "/telemetry/agents?scope=live"
        opt_in = {"X-Orrery-Live-ETag": "1"}
        async with client.get(live, headers=opt_in) as response:
            assert response.status == 200
            roster = await response.read()
            tag = response.headers["ETag"]

        async def poll(validator, origin):
            headers = {**opt_in, "If-None-Match": validator, "Origin": origin}
            async with client.get(live, headers=headers) as response:
                return response.status, response.headers.get("ETag"), await response.read()

        matched, outdated, denied = await asyncio.gather(
            poll(tag, url), poll('W/"outdated"', url), poll(tag, "https://other.invalid"),
        )
        assert matched == (304, tag, b"")
        assert outdated == (200, tag, roster)
        assert denied[:2] == (403, None)
        assert json.loads(denied[2]) == {"ok": False, "error": "request_denied"}

    run(scenario, dash)
    assert dash.asked.count("/api/agents?scope=live") == 2


def test_an_error_status_is_passed_on_to_every_waiting_tab():
    dash = FakeDashboard(status=503)

    async def scenario(get, *_):
        return await asyncio.gather(get("/telemetry/graph?all=1"), get("/telemetry/graph?all=1"))
    assert run(scenario, dash) == [(503, {"error": "busy"})] * 2
    assert dash.asked_for("/api/graph") == 1


def test_completed_mail_poll_cannot_supply_the_next_poll_before_cleanup(monkeypatch):
    """A new message can arrive before the prior task's done callback runs."""
    async def scenario():
        ready = asyncio.Event()
        inflight = {}
        replies = iter((b"first", b"second"))

        async def fetch(*args, **kwargs):
            ready.set()
            return next(replies), 200, "application/json"

        monkeypatch.setattr(ob, "fetch_proxied", fetch)

        def poll():
            return ob.shared_fetch(inflight, None, "/telemetry/messages",
                                   "http://localhost/api/messages-since?since=10&limit=40")

        first = poll()
        await ready.wait()
        assert first.done()
        second = poll()
        assert second is not first
        assert poll() is second
        assert (await first)[0] == b"first"
        assert (await second)[0] == b"second"

    asyncio.run(scenario())


def test_mail_burst_shares_only_the_same_cursor_and_limit():
    dash = FakeDashboard()

    async def scenario(get, *_):
        path = "/telemetry/messages?since=10&limit=40"
        burst = await asyncio.gather(get(path), get("/telemetry/messages?limit=40&since=10"),
                                     get("/telemetry/messages?since=10&limit=80"))
        assert burst[0] == burst[1]
        assert burst[2][1]["asked"] == "/api/messages-since?since=10&limit=80"
        assert dash.asked.count("/api/messages-since?since=10&limit=40") == 1
        assert await get(path) == burst[0]

    run(scenario, dash)
    assert dash.asked.count("/api/messages-since?since=10&limit=40") == 2
    assert dash.asked_for("/api/messages-since") == 3


def test_mail_watcher_health_shares_only_live_anonymous_reads(monkeypatch):
    """Run the real route with stub transports; no sockets, user data or tokens."""
    from contextlib import asynccontextmanager
    from urllib.parse import urlsplit

    from multidict import CIMultiDict

    path = "/api/mail-watcher-health"
    monkeypatch.setattr(ob, "DASHBOARD_URL", "http://127.0.0.1:8770")

    async def scenario():
        calls = []
        responses = []
        started, release = asyncio.Event(), asyncio.Event()
        two_queries_started, release_queries = asyncio.Event(), asyncio.Event()

        class InMemoryDashboard:
            def __init__(self, app_id):
                self.app_id = app_id

            def get(self, url, **options):
                return self.request("GET", url, **options)

            @asynccontextmanager
            async def request(self, method, url, **options):
                parts = urlsplit(str(url))
                assert (parts.scheme, parts.hostname, parts.port) == ("http", "127.0.0.1", 8770)
                assert parts.path == path
                owner = (options.get("headers") or {}).get("Authorization", "")
                if owner:
                    assert options.get("allow_redirects") is False
                calls.append((self.app_id, method, parts.query, owner))
                ticket = len(calls)
                if ticket == 1:
                    started.set()
                    await release.wait()
                if parts.query == "scope=fixture":
                    if sum(query == parts.query for _, _, query, _ in calls) == 2:
                        two_queries_started.set()
                    await release_queries.wait()

                async def read():
                    return json.dumps({"ticket": ticket, "owner": owner, "app": self.app_id}).encode()

                yield SimpleNamespace(
                    status=403 if owner == "Bearer fixture-denied" else 200,
                    headers={"Content-Type": "application/json", "Cache-Control": "max-age=60"},
                    read=read,
                )

        def new_app(app_id):
            return {
                ob.HTTP_SESSION_KEY: InMemoryDashboard(app_id),
                ob.PROXY_INFLIGHT_KEY: {},
                ob.TMUX_BIN_KEY: "unused-fixture",
            }

        app, other_app = new_app("one"), new_app("two")

        async def poll(app=app, *, method="GET", request_path=path, query="", headers=None, remote="127.0.0.1"):
            host = "127.0.0.1:8791"
            h = CIMultiDict({
                "Host": host,
                "Origin": "http://" + host,
                "Sec-Fetch-Site": "same-origin",
            })
            h.update(headers or {})
            req = SimpleNamespace(
                app=app, method=method, path=request_path,
                raw_path=request_path + ("?" + query if query else ""),
                query_string=query, headers=h, host=host, remote=remote,
                transport=SimpleNamespace(get_extra_info=lambda key: ("127.0.0.1", 8791) if key == "sockname" else None),
                match_info={"tail": request_path.removeprefix("/network/")} if request_path.startswith("/network/") else {},
            )
            result = await ob.own_page_only(req, ob.proxy_dashboard_passthrough)
            assert result.headers["Cache-Control"] == "no-store"
            responses.append(result)
            return result.status, json.loads(result.body)

        pending = [asyncio.create_task(poll())]
        try:
            await asyncio.wait_for(started.wait(), timeout=2)
            pending.extend(asyncio.create_task(poll()) for _ in range(2))
            await asyncio.sleep(0)
            assert len(calls) == 1
            # Same upstream path, distinct owner, scope, method, or app.
            controls = asyncio.gather(
                poll(headers={"Authorization": "Bearer fixture-a"}),
                poll(headers={"Authorization": "Bearer fixture-b"}),
                poll(headers={"Authorization": "Bearer fixture-denied"}),
                poll(method="HEAD"),
                poll(query="scope=fixture"),
                poll(other_app),
                poll(request_path="/network" + path),
                poll(headers={"Cookie": "fixture=present"}),
                poll(remote="192.0.2.1"),
                poll(query="scope=fixture"),
            )
            try:
                await asyncio.wait_for(two_queries_started.wait(), timeout=2)
            finally:
                release_queries.set()
                isolated = await asyncio.wait_for(controls, timeout=2)
            assert [status for status, _ in isolated] == [200, 200, 403] + [200] * 7
            assert [body["owner"] for _, body in isolated[:3]] == [
                "Bearer fixture-a", "Bearer fixture-b", "Bearer fixture-denied",
            ]
            assert isolated[5][1]["app"] == "two"
            assert len({body["ticket"] for _, body in isolated}) == len(isolated)
            assert all(body["ticket"] != 1 for _, body in isolated)
            denied, _ = await poll(headers={
                "Origin": "https://not-cockpit.invalid",
                "Sec-Fetch-Site": "cross-site",
            })
            assert denied == 403 and len(calls) == 11

            pending[1].cancel()
            try:
                await pending[1]
            except asyncio.CancelledError:
                pass
            else:
                raise AssertionError("The cancelled waiter received a result")
            assert not pending[0].done() and not pending[2].done()
            release.set()

            first, joined = await asyncio.wait_for(asyncio.gather(pending[0], pending[2]), timeout=2)
            assert first == joined == (200, {"ticket": 1, "owner": "", "app": "one"})
            shared_replies = [reply for reply in responses
                              if reply.status == 200 and json.loads(reply.body).get("ticket") == 1]
            assert len(shared_replies) == 2 and shared_replies[0] is not shared_replies[1]
            assert all(reply.headers["Content-Type"] == "application/json" for reply in shared_replies)
            assert await poll() == (200, {"ticket": 12, "owner": "", "app": "one"})
            assert len(calls) == 12
        finally:
            release.set()
            await asyncio.gather(*pending, return_exceptions=True)

    asyncio.run(scenario())
