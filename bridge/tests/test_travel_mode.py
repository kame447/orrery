"""Cockpit does not pass on the Travel Mode route that Telemetry still has."""

import asyncio

from aiohttp import ClientSession, web

from test_static_assets import private_app


def test_travel_mode_is_not_forwarded(monkeypatch, tmp_path):
    async def scenario():
        calls = []

        async def dashboard(request):
            calls.append((request.method, request.path))
            return web.json_response({})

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

                async with private_app(monkeypatch, tmp_path, configure) as (_, client, base):
                    data = {'mode': 'idle', 'minutes': 60}
                    for action in (client.post(base + '/api/travel-mode', json=data, headers={'Origin': base}),
                                   client.get(base + '/api/travel-mode'),
                                   client.get(base + '/network/api/travel-mode')):
                        async with action as response:
                            assert response.status == 404
                    assert not calls
                    # Other routes do reach Telemetry through the same proxy.
                    async with client.get(base + '/api/version') as response:
                        assert response.status == 200
                    assert calls == [('GET', '/api/version')]
        finally:
            await runner.cleanup()

    asyncio.run(scenario())
