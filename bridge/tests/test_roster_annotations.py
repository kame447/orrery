"""Public task annotations survive the legacy bridge compatibility layer."""
import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
import sys
import time

from aiohttp import ClientSession, ClientTimeout, web
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import orrery_backend as ob
from orrery_backend import normalize_annotations, prepare_agents_payload


def test_task_only_annotation_survives_normalization():
    assert normalize_annotations({'annotations': {'BuilderFixture': {'task': ' User summary '}}}) == {
        'BuilderFixture': {'role': '', 'emoji': '', 'group': '', 'task': 'User summary'},
    }


def test_authoritative_roster_annotation_wins_over_cached_compatibility_labels():
    labels = {'BuilderFixture': {'role': 'stale', 'task': 'Stale summary'}}
    for annotation in (None, {'role': 'reviewer', 'task': 'New summary'}):
        payload = json.dumps({'agents': [{'name': 'BuilderFixture', 'annot': annotation}]}).encode()
        row = json.loads(prepare_agents_payload(payload, labels))['agents'][0]
        assert row['annot'] == annotation


def test_old_roster_still_uses_compatibility_annotations():
    label = {'role': 'builder', 'emoji': '', 'group': 'fixtures'}
    payload = json.dumps({'agents': [{'name': 'BuilderFixture'}]}).encode()
    assert json.loads(prepare_agents_payload(payload, {'BuilderFixture': label}))['agents'][0]['annot'] == label


@pytest.mark.parametrize("case,reads", [
    ("inline", 0), ("mixed", 1), ("expired", 1), ("unknown_time", 1),
    ("after_save", 1),
])
def test_roster_proxy_reads_compatibility_annotations_only_when_needed(monkeypatch, case, reads):
    from test_proxy_coalesce import FakeDashboard, run

    now = int(time.time())
    monkeypatch.setattr(ob.time, "time", lambda: now + 0.25)
    rows = [{"name": "Kid", "annot": None}, {"name": "Mom", "annot": {"role": "builder"}}]
    roster = {"agents": rows, "ts": now}
    monkeypatch.setattr(ob, "_annotations_written_at", now if case == "after_save" else 0)
    if case == "mixed":
        del rows[0]["annot"]
    elif case == "expired":
        roster["ts"] = now - 5
    elif case == "unknown_time":
        del roster["ts"]
    monkeypatch.setattr("test_proxy_coalesce.AGENTS", roster)
    dash = FakeDashboard(delay=0)

    async def scenario(get, *_):
        return await get("/telemetry/agents?scope=live")

    status, result = run(scenario, dash)
    assert status == 200
    assert dash.asked_for("/api/annotations") == reads
    if case == "mixed":
        assert result["agents"][0]["annot"]["role"] == "reader"
    else:
        assert result["agents"][0]["annot"] is None
    assert result["agents"][1]["annot"] == {"role": "builder"}


@asynccontextmanager
async def annotation_proxy(monkeypatch, *, hold_first_read=False, status=200, inline=False):
    """Hold a snapshot of either the legacy annotation lookup or a newer inline roster."""
    state = {'role': 'builder', 'annotation_reads': 0}
    started, release, joined = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def upstream(request):
        if request.path == '/api/agents':
            row = {'name': 'BuilderFixture', 'category': 'agent'}
            if inline:
                annot = {key: state[key] for key in ('role', 'task') if state.get(key)}
                row['annot'] = annot or None
                if state.pop('hold_next_roster', False):
                    started.set()
                    await release.wait()
            return web.json_response({'agents': [row]})
        if request.path == '/api/annotations':
            state['annotation_reads'] += 1
            role = state['role']
            if hold_first_read and state['annotation_reads'] == 1:
                started.set()
                await release.wait()
            return web.json_response({'annotations': {'BuilderFixture': {
                'role': role, 'emoji': '✳', 'group': 'fixtures',
            }}})
        if request.path == '/api/annotate':
            if status >= 400:
                return web.json_response({'ok': False}, status=status)
            state['saved_annotation'] = await request.json()
            state['role'] = state['saved_annotation']['role']
            if status == 204:
                return web.Response(status=status)
            return web.json_response({'ok': True}, status=status)
        return web.json_response({'api': 37})

    async def start(app):
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, '127.0.0.1', 0)
        await site.start()
        return runner, f'http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}'

    app = web.Application()
    app.router.add_route('*', '/{tail:.*}', upstream)
    upstream_runner, upstream_url = await start(app)
    monkeypatch.setattr(ob, 'DASHBOARD_URL', upstream_url)
    monkeypatch.setattr(ob, '_annotations_cache', (0.0, {}))
    monkeypatch.setattr(ob, '_annotations_generation', 0)
    monkeypatch.setattr(ob, '_annotations_written_at', 0)
    bridge = web.Application()
    session = ClientSession(timeout=ClientTimeout(total=3))
    bridge[ob.HTTP_SESSION_KEY] = session
    bridge[ob.TMUX_BIN_KEY] = ob.LegacyTargetBoundary('tmux')
    bridge[ob.PROXY_INFLIGHT_KEY] = {}
    roster_reads = 0
    async def bridge_roster(request):
        nonlocal roster_reads
        roster_reads += 1
        if roster_reads == 2:
            joined.set()
        return await ob.proxy_dashboard(request)
    bridge.router.add_get('/telemetry/agents', bridge_roster)
    bridge.router.add_post('/api/annotate', ob.proxy_dashboard_passthrough)
    runner, base = await start(bridge)
    try:
        async with ClientSession(timeout=ClientTimeout(total=3)) as client:
            async def roster(headers=None):
                url = base + '/telemetry/agents' + ('?scope=live' if headers else '')
                async with client.get(url, headers=headers) as response:
                    if headers:
                        return response.status, response.headers.get('ETag'), await response.read()
                    assert response.status == 200
                    return (await response.json())['agents'][0]
            async def save(*, clear_role=False):
                fields = {'role': ''} if clear_role else {
                    'role': 'reviewer', 'emoji': '✳', 'group': 'fixtures',
                }
                async with client.post(base + '/api/annotate', json={
                    'name': 'BuilderFixture', **fields,
                }) as response:
                    await response.read()
                    return response.status
            yield roster, save, state, started, release, joined
    finally:
        release.set()
        await runner.cleanup()
        await session.close()
        await upstream_runner.cleanup()


@pytest.mark.parametrize('status', [200, 204, 400])
def test_legacy_roster_after_annotation_save_uses_current_role(monkeypatch, status):
    async def scenario():
        async with annotation_proxy(monkeypatch, status=status) as (roster, save, state, _, __, ___):
            assert (await roster())['annot']['role'] == 'builder'
            assert await save() == status
            assert ob._annotations_generation == int(status < 300)
            after = await roster()
            expected = 'reviewer' if status < 300 else 'builder'
            assert after['annot']['role'] == expected
            assert state['annotation_reads'] == (2 if status < 300 else 1)
    asyncio.run(scenario())


def test_old_annotation_read_cannot_restore_stale_cache_after_save(monkeypatch):
    async def scenario():
        async with annotation_proxy(monkeypatch, hold_first_read=True) as (roster, save, state, started, release, joined):
            old = asyncio.create_task(roster())
            await asyncio.wait_for(started.wait(), 2)
            assert await save() == 200
            # Start the next poll while the pre-save annotation lookup is pending.
            current = asyncio.create_task(roster())
            await asyncio.wait_for(joined.wait(), 2)
            release.set()
            _, after = await asyncio.gather(old, current)
            assert after['annot']['role'] == 'reviewer'
            # The delayed snapshot must not poison the next cache hit either.
            assert (await roster())['annot']['role'] == 'reviewer'
            assert state['annotation_reads'] == 2
    asyncio.run(scenario())


def test_completed_annotation_lookup_is_cached_before_waiters_resume(monkeypatch):
    async def scenario():
        async with annotation_proxy(monkeypatch, hold_first_read=True) as (roster, save, state, started, release, _):
            monkeypatch.setattr(ob, 'ANNOTATIONS_PATHS', ())
            drained, resume = asyncio.Event(), asyncio.Event()
            shared_fetch = ob.shared_fetch
            parked = current = None

            async def pause_waiter(inflight, task):
                settled = asyncio.Event()
                task.add_done_callback(lambda _: settled.set())
                await settled.wait()
                assert all(value is not task for value in inflight.values())
                drained.set()
                await resume.wait()
                return task.result()

            def observe(inflight, session, path, *args, **kwargs):
                nonlocal parked
                task = shared_fetch(inflight, session, path, *args, **kwargs)
                if path == '/api/annotations' and ob._annotations_generation == 1 and parked is None:
                    parked = asyncio.create_task(pause_waiter(inflight, task))
                    return parked
                return task

            monkeypatch.setattr(ob, 'shared_fetch', observe)
            old = asyncio.create_task(roster())
            try:
                await asyncio.wait_for(started.wait(), 2)
                assert await save() == 200
                current = asyncio.create_task(roster())
                await asyncio.wait_for(drained.wait(), 2)
                assert state['annotation_reads'] == 2
                assert not current.done()
                release.set()
                assert (await asyncio.wait_for(old, 2))['annot']['role'] == 'reviewer'
                reads_before_next_poll = state['annotation_reads']
                resume.set()
                assert (await asyncio.wait_for(current, 2))['annot']['role'] == 'reviewer'
                assert (await roster())['annot']['role'] == 'reviewer'
                assert (reads_before_next_poll, state['annotation_reads']) == (2, 2)
            finally:
                release.set()
                resume.set()
                await asyncio.gather(*(task for task in (old, current, parked) if task is not None),
                                     return_exceptions=True)
    asyncio.run(scenario())


@pytest.mark.parametrize('old_role', ['builder', None])
def test_live_poll_after_save_does_not_join_an_older_inline_roster(monkeypatch, old_role):
    async def scenario():
        async with annotation_proxy(monkeypatch, inline=True) as (roster, save, state, started, release, _):
            state['role'] = old_role
            headers = {'X-Orrery-Live-ETag': '1'}
            status, old_tag, _ = await roster(headers)
            assert status == 200 and old_tag
            headers['If-None-Match'] = old_tag
            state['hold_next_roster'] = True
            old = asyncio.create_task(roster(headers))
            try:
                await asyncio.wait_for(started.wait(), 2)
                assert await save() == 200
                status, new_tag, body = await asyncio.wait_for(roster(headers), 2)
                assert status == 200 and new_tag and new_tag != old_tag
                assert json.loads(body)['agents'][0]['annot'] == {'role': 'reviewer'}
            finally:
                release.set()
                await old
            headers['If-None-Match'] = new_tag
            assert await roster(headers) == (304, new_tag, b'')
    asyncio.run(scenario())


def test_live_poll_after_clearing_role_keeps_other_inline_annotations(monkeypatch, tmp_path):
    monkeypatch.setenv('AGENTSTACK_HOME', str(tmp_path))
    monkeypatch.delenv('TMUX', raising=False)
    monkeypatch.setattr(ob, 'ANNOTATIONS_PATHS', ())

    async def scenario():
        async with annotation_proxy(monkeypatch, inline=True) as (roster, save, state, started, release, _):
            state['task'] = 'fixture task'
            headers = {'X-Orrery-Live-ETag': '1'}
            status, old_tag, body = await roster(headers)
            assert status == 200 and old_tag
            assert json.loads(body)['agents'][0]['annot'] == {'role': 'builder', 'task': 'fixture task'}
            headers['If-None-Match'] = old_tag
            state['hold_next_roster'] = True
            old = asyncio.create_task(roster(headers))
            try:
                await asyncio.wait_for(started.wait(), 2)
                assert await save(clear_role=True) == 200
                assert state['saved_annotation'] == {'name': 'BuilderFixture', 'role': ''}
                status, new_tag, body = await asyncio.wait_for(roster(headers), 2)
                assert not old.done()
                assert status == 200 and new_tag and new_tag != old_tag
                row = json.loads(body)['agents'][0]
                assert row['name'] == 'BuilderFixture'
                annot = row['annot']
                assert isinstance(annot, dict)
                assert annot.get('role', '') == ''
                assert annot.get('task') == 'fixture task'
            finally:
                release.set()
                await asyncio.gather(old, return_exceptions=True)
            old.result()
    asyncio.run(scenario())
