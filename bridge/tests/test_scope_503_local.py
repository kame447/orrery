import asyncio
from aiohttp import web
from test_mail_scope import Dashboard, serve


def test_explicit_scope_unavailable_refuses_project_fallback(monkeypatch, tmp_path):
    async def unavailable(self, request):
        self.hits += 1
        return web.json_response({'error': 'mail_instance_scope_unavailable'}, status=503)
    monkeypatch.setattr(Dashboard, 'version', unavailable)
    async def read(browser, base):
        results = []
        for route in ('/recent', '/message?id=70', '/thread?thread_id=thread-1'):
            async with browser.get(base + route) as response:
                results.append((response.status, await response.json()))
        return results
    results, _ = asyncio.run(serve(monkeypatch, tmp_path, [(7, 'configured-key')],
        {'scope_mode': 'instance'}, key='configured-key', call=read))
    print('explicit 503 version -> route statuses:', [r[0] for r in results], 'errors:', [r[1].get('error') for r in results])
    assert all(status == 503 and body['error'] == 'mail_instance_scope_unavailable' for status, body in results)


def test_explicit_refusal_does_not_cache_or_block_recovery(monkeypatch, tmp_path):
    original = Dashboard.version
    async def unavailable_once(self, request):
        if self.hits == 0:
            self.hits += 1
            return web.json_response({'error': 'mail_instance_scope_unavailable'}, status=503)
        return await original(self, request)
    monkeypatch.setattr(Dashboard, 'version', unavailable_once)
    async def read(browser, base):
        results = []
        for _ in range(2):
            async with browser.get(base + '/recent') as response:
                results.append((response.status, await response.json()))
        return results
    results, dashboard = asyncio.run(serve(monkeypatch, tmp_path, [(7, 'configured-key')],
        {'scope_mode': 'project'}, key='configured-key', call=read))
    assert results[0][0] == 503
    assert results[1][0] == 200 and results[1][1]['messages'][0]['subject'] == 'subject-7'
    assert dashboard.hits == 2
