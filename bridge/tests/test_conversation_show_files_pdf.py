"""A PDF shown with show_files opens from its own record, inside the workspace only.

Synthetic Codex and Antigravity records; Claude has its own file because its
success is recorded later. Every check uses the public reader and store.
"""
import asyncio
import json

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest

import conversation_history as history
import orrery_backend as backend
from conversation_preview import PreviewUnavailable, ReferenceStore
from test_conversation_providers import line, row
from test_conversation_shown_images import completed_call, legacy_completed_call

PDF = b'%PDF-1.4\n% synthetic media-grant fixture\n%%EOF\n'
AGY_ID = '12345678-1234-4321-8421-123456789abc'


def codex(work, path, record=completed_call):
    transcript = work / 'record.jsonl'
    transcript.write_bytes(line(dict(type='session_meta', payload=dict(cwd=str(work)))) + line(record([str(path)])))
    return dict(row(transcript, 'codex'), native_session_id='fixture-session')


def codex_legacy(work, path):
    return codex(work, path, legacy_completed_call)


def antigravity(work, path):
    transcript = work / f'antigravity-cli/brain/{AGY_ID}/.system_generated/logs/transcript.jsonl'
    transcript.parent.mkdir(parents=True)
    args = dict(ServerName='orrery-mail', ToolName='show_files', Arguments=dict(paths=[str(path)]))
    transcript.write_bytes(line(dict(
        step_index=0, source='MODEL', type='PLANNER_RESPONSE', status='DONE', created_at='2026-12-01T10:00:00Z',
        tool_calls=[dict(name='call_mcp_tool', args={key: json.dumps(value) for key, value in args.items()})])))
    return dict(row(transcript, 'antigravity', AGY_ID), history_workspace=str(work))


@pytest.fixture
def work(tmp_path):
    folder = tmp_path.resolve() / 'workspace'
    folder.mkdir()
    (folder / 'report.pdf').write_bytes(PDF)
    return folder


def chips(bound, store, local=True):
    with history.open_reader(bound) as reader:
        events = reader.read_page()['events']
        store.decorate_all(bound, reader, events, local_recorded_pdf=local)
    return [ref for event in events for ref in event.get('references', ())]


FORMS = [codex, codex_legacy, antigravity]


@pytest.mark.parametrize('form', FORMS)
def test_shown_pdf_opens_only_on_the_desktop(work, form):
    pdf, store = work / 'report.pdf', ReferenceStore()
    bound = form(work, pdf)
    ref, = chips(bound, store)
    assert ref['label'] == pdf.name
    data = store.read(ref['id'], bound, local_recorded_pdf=True)
    assert data['mime'] == 'application/pdf' and store.media_context(data['media']).path == pdf
    for options in ({}, dict(local_recorded_pdf=True, mobile=True)):
        with pytest.raises(PreviewUnavailable):
            store.read(ref['id'], bound, **options)
    assert chips(bound, ReferenceStore(), local=False) == []


@pytest.mark.parametrize('form', FORMS)
@pytest.mark.parametrize('case', ['outside', 'parent', 'symlink', 'missing', 'not-pdf', 'folder'])
def test_unavailable_file_never_opens(work, form, case):
    outside = work.parent / 'outside.pdf'
    outside.write_bytes(PDF)
    path = work / f'{case}.pdf'
    if case == 'outside':
        path = outside
    elif case == 'parent':
        path = f'{work}/../outside.pdf'
    elif case == 'symlink':
        path.symlink_to(outside)
    elif case == 'not-pdf':
        path.write_bytes(b'<html>not a PDF</html>')
    elif case == 'folder':
        path.mkdir()
    store = ReferenceStore()
    bound = form(work, path)
    refs = chips(bound, store)
    if case in ('outside', 'parent', 'symlink'):
        assert refs == []
    for ref in refs:
        with pytest.raises(PreviewUnavailable):
            store.read(ref['id'], bound, local_recorded_pdf=True)


@pytest.mark.parametrize('form', FORMS)
@pytest.mark.parametrize('change', ['outside-symlink', 'not-pdf'])
def test_file_changed_after_the_chip_never_opens(work, form, change):
    pdf, store = work / 'report.pdf', ReferenceStore()
    bound = form(work, pdf)
    ref, = chips(bound, store)
    if change == 'outside-symlink':
        outside = work.parent / 'outside.pdf'
        outside.write_bytes(PDF)
        pdf.unlink()
        pdf.symlink_to(outside)
    else:
        pdf.write_bytes(b'<html>not a PDF</html>')
    with pytest.raises(PreviewUnavailable):
        store.read(ref['id'], bound, local_recorded_pdf=True)


def test_routes_offer_and_serve_the_pdf_to_the_local_page_only(work, monkeypatch):
    pdf, store = work / 'report.pdf', ReferenceStore()
    bound = codex(work, pdf)
    active = bound

    async def roster(_request, name, *_args, **_options):
        assert name == bound['name']
        return active

    monkeypatch.setattr(backend, 'conversation_bound_row', roster)

    async def check():
        nonlocal active
        app = web.Application()
        app[backend.CONVERSATION_REFERENCES_KEY] = store
        app[backend.TMUX_BIN_KEY] = backend.LegacyTargetBoundary('tmux')
        app.router.add_get('/preview', backend.serve_conversation_preview)
        app.router.add_get('/media', backend.preview_markdown_media)
        async with TestClient(TestServer(app)) as client:
            own = f'127.0.0.1:{client.port}'
            page = {'Host': own, 'Origin': f'http://{own}', 'Sec-Fetch-Site': 'same-origin'}
            ref, = chips(bound, store)
            async with client.get('/preview', params=dict(ref=ref['id']), headers=page) as response:
                data = await response.json()
                assert (response.status, data.get('mime')) == (200, 'application/pdf')
            foreign = [dict(page, Host=f'localhost:{client.port}'), dict(page, Origin='https://example.invalid'),
                       dict(page, **{'Sec-Fetch-Site': 'cross-site'})]
            for headers in foreign:
                async with client.get('/preview', params=dict(ref=ref['id']), headers=headers) as response:
                    assert response.status != 200
                async with client.get('/media', params=dict(media=data['media']), headers=headers) as response:
                    assert response.status != 200
            async with client.get('/media', params=dict(media=data['media']), headers=page) as response:
                assert response.status == 200 and await response.read() == PDF
            active = dict(bound, native_session_id='another-session')
            async with client.get('/media', params=dict(media=data['media']), headers=page) as response:
                assert response.status != 200

    asyncio.run(check())
