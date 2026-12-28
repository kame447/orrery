"""Check the existing same-origin relay against the two forms of terminal delivery."""
import asyncio

import pytest
from aiohttp import ClientSession, test_utils, web

from test_proxy_coalesce import ob


@pytest.mark.parametrize("api,query", [
    (87, "of=FixtureWorker:1"),
    (87, "of=FixtureWorker:1&of=FixtureOther:2"),
    (88, "ids=1"),
    (89, "ids=1"),
])
def test_bridge_forwards_version_and_delivery_shape(monkeypatch, api, query):
    calls = []
    record = {"state": "no_session", "ts_unix": 1766500010}
    rows = [{"recipient": "FixtureWorker", "id": 1, **record}] if api == 87 else {"1": {"FixtureWorker": record}}
    if "&of=" in query:
        rows.append({"recipient": "FixtureOther", "id": 2, **record})
    path = "/api/mail/terminal-delivery"

    async def endpoint(request):
        calls.append((request.method, request.path, request.query_string))
        if request.path == "/api/version":
            return web.json_response({"name": "orrery-telemetry", "api": api})
        return web.json_response({"ok": True, "deliveries": rows})

    async def exercise():
        upstream = web.Application()
        upstream.router.add_get("/api/version", endpoint)
        upstream.router.add_get(path, endpoint)
        async with test_utils.TestServer(upstream) as target, ClientSession() as relay:
            monkeypatch.setattr(ob, "DASHBOARD_URL", str(target.make_url("/").origin()))
            app = web.Application(middlewares=[ob.own_page_only])
            app[ob.HTTP_SESSION_KEY] = relay
            app[ob.TMUX_BIN_KEY] = "unused"
            app.router.add_route("*", "/api/{tail:.*}", ob.proxy_dashboard_passthrough)
            async with test_utils.TestClient(test_utils.TestServer(app)) as client:
                response = await client.get("/api/version")
                assert response.status == 200 and (await response.json())["api"] == api
                response = await client.get(path + "?" + query)
                assert response.status == 200 and await response.json() == {"ok": True, "deliveries": rows}

    asyncio.run(exercise())
    assert calls == [("GET", "/api/version", ""), ("GET", path, query)]
