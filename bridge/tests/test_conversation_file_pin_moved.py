"""A recorded PDF that was renamed is found again by its contents, in its own folder only."""
import asyncio
import json
import os

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest

import conversation_history as history
import conversation_preview
import orrery_backend as backend
from conversation_preview import PreviewUnavailable, ReferenceStore
from test_conversation_show_files_pdf import PDF, codex, work


@pytest.fixture
def pinned(work):
    """A recorded PDF that was opened once, so the server knows what it held."""
    pdf = work / 'report.pdf'
    bound = codex(work, pdf)
    store = ReferenceStore(shown_pdfs=work.parent / 'state' / 'shown-pdfs.json')
    ref = link(bound, store)
    contents = store.read(ref['id'], bound, local_recorded_pdf=True)['pdf_contents']
    return pdf, bound, store, ref, contents


def link(bound, store):
    with history.open_reader(bound) as reader:
        events = reader.read_page()['events']
        store.decorate_all(bound, reader, events, local_recorded_pdf=True)
    ref, = [ref for event in events for ref in event.get('references', ())]
    return ref


def find(pinned):
    _, bound, store, ref, _ = pinned
    return store.read(ref['id'], bound, local_recorded_pdf=True, find_renamed=True)


def refuses(pinned, error):
    with pytest.raises(PreviewUnavailable, match=f'^{error}$'):
        find(pinned)


def test_a_renamed_pdf_opens_by_its_contents(pinned):
    pdf, bound, store, ref, contents = pinned
    # The browser gets digests, never the path or the folder.
    assert str(pdf.parent) not in str(ref) and len({ref['pdf_location'], ref['pdf_folder'], contents}) == 3
    refuses(pinned, 'preview_changed')  # The recorded file is still there.
    (pdf.parent / 'other.pdf').write_bytes(PDF + b'% other\n')
    renamed = pdf.rename(pdf.with_name('[A] - Final.pdf'))
    found = find(pinned)
    assert set(found) == {'state', 'contents', 'ref', 'label', 'location'}
    assert (found['state'], found['contents'], found['label']) == ('found', contents, renamed.name)
    data = store.read(found['ref'], bound, local_recorded_pdf=True)
    assert (data['mime'], data['pdf_contents'], data['label']) == ('application/pdf', contents, renamed.name)
    grant = store.media_context(data['media'])
    assert grant.path == renamed and grant.signature == conversation_preview.media_signature(renamed.stat())
    assert store.read(found['ref'], bound, local_recorded_pdf=True, reveal=True) == renamed
    # The page tells a missing file by this answer.
    with pytest.raises(PreviewUnavailable, match='^preview_unavailable$'):
        store.read(ref['id'], bound, local_recorded_pdf=True)


def test_only_the_same_contents_in_the_same_folder_are_found(pinned):
    pdf, *_, contents = pinned
    folder, data = pdf.parent, pdf.read_bytes()
    # The same file, rewritten in place under a new name.
    renamed = pdf.rename(folder / 'renamed.pdf')
    with open(renamed, 'ab') as stream:
        stream.write(b'% rebuilt\n')
    (folder / 'below').mkdir()
    (folder / 'below' / 'same.pdf').write_bytes(data)
    (folder.parent / 'outside.pdf').write_bytes(data)
    (folder / 'link.pdf').symlink_to(folder.parent / 'outside.pdf')
    (folder / 'same.txt').write_bytes(data)
    (folder / 'folder.pdf').mkdir()
    # No name of a file in the folder comes with a refusal.
    assert find(pinned) == dict(state='none', contents=contents)
    (folder / 'one.PDF').write_bytes(data)
    assert find(pinned)['label'] == 'one.PDF'
    (folder / 'two.pdf').write_bytes(data)
    assert find(pinned) == dict(state='several', contents=contents)


@pytest.mark.parametrize('error', ['preview_changed', 'preview_permission_denied'])
def test_an_unreadable_candidate_prevents_an_automatic_rename(pinned, monkeypatch, error):
    pdf, *_, contents = pinned
    pdf.rename(pdf.with_name('renamed.pdf'))
    other = pdf.with_name('copy.pdf')
    other.write_bytes(PDF)
    real = conversation_preview.pdf_contents

    def unreadable(path):
        if path == other:
            raise PreviewUnavailable(error)
        return real(path)

    with monkeypatch.context() as patch:
        patch.setattr(conversation_preview, 'pdf_contents', unreadable)
        assert find(pinned) == dict(state='unknown', contents=contents)
    # Once both identical files can be checked, the result is explicitly ambiguous.
    assert find(pinned) == dict(state='several', contents=contents)


def test_the_contents_are_those_of_the_last_opening(pinned):
    pdf, bound, store, ref, first = pinned
    old = pdf.read_bytes()
    pdf.write_bytes(old + b'% rebuilt under the same name\n')
    contents = store.read(ref['id'], bound, local_recorded_pdf=True)['pdf_contents']
    assert contents != first
    pdf.rename(pdf.with_name('renamed.pdf'))
    (pdf.parent / 'old.pdf').write_bytes(old)
    assert (find(pinned)['label'], find(pinned)['contents']) == ('renamed.pdf', contents)


def test_a_dangling_link_at_the_old_name_is_not_a_missing_file(pinned):
    pdf, *_ = pinned
    pdf.rename(pdf.with_name('renamed.pdf'))
    pdf.symlink_to(pdf.with_name('nowhere.pdf'))
    with pytest.raises(PreviewUnavailable):
        find(pinned)


@pytest.mark.parametrize('limit', ['NAMES', 'FILES', 'BYTES'])
def test_the_search_stops_at_its_limits(pinned, monkeypatch, limit):
    pdf, *_, contents = pinned
    pdf.rename(pdf.with_name('renamed.pdf'))
    (pdf.parent / 'other.pdf').write_bytes(b'%PDF-1.4 other')
    read = []
    monkeypatch.setattr(conversation_preview, 'pdf_contents', lambda path: read.append(path))
    monkeypatch.setattr(conversation_preview, 'PDF_SEARCH_' + limit, 1)
    assert find(pinned) == dict(state='limit', contents=contents) and read == []


@pytest.mark.parametrize('when', ['while-reading', 'before-opening', 'old-name-returns'])
def test_a_file_swapped_after_the_check_is_not_opened(pinned, monkeypatch, when):
    pdf, bound, store, *_ = pinned
    renamed = pdf.rename(pdf.with_name('renamed.pdf'))
    swap = pdf.with_name('swap')
    swap.write_bytes(b'%PDF-1.4\n% another paper')
    if when == 'while-reading':
        real = os.pread

        def pread(fd, count, offset):
            data = real(fd, count, offset)
            if swap.exists() and data.startswith(b'%PDF'):
                os.replace(swap, renamed)
            return data
        monkeypatch.setattr(conversation_preview.os, 'pread', pread)
        # A replacement detected during the read leaves uniqueness unknown;
        # one detected by the final path check leaves no verified match.
        result = find(pinned)
        assert result in (dict(state='unknown', contents=pinned[-1]),
                          dict(state='none', contents=pinned[-1]))
        assert not swap.exists()
        return
    found = find(pinned)
    os.replace(swap, renamed if when == 'before-opening' else pdf)
    with pytest.raises(PreviewUnavailable, match='^preview_changed$'):
        store.read(found['ref'], bound, local_recorded_pdf=True)


def test_the_contents_outlive_a_restart_and_name_nothing(pinned):
    pdf, bound, store, _, contents = pinned
    state = store.shown_pdfs.path
    assert state.stat().st_mode & 0o777 == 0o600 and os.listdir(state.parent) == [state.name]
    (key, kept), = json.loads(state.read_text())
    assert kept == contents and len(key) == 64
    pdf.rename(pdf.with_name('renamed.pdf'))
    restarted = ReferenceStore(shown_pdfs=state)
    again = pdf, bound, restarted, link(bound, restarted), contents
    assert find(again)['label'] == 'renamed.pdf'


@pytest.mark.parametrize('state', ['absent', 'broken', 'wrong-shape', 'readable-by-others', 'link', 'folder'])
def test_without_kept_contents_nothing_is_searched_and_pdfs_still_open(pinned, monkeypatch, state):
    pdf, bound, store, ref, contents = pinned
    path = store.shown_pdfs.path
    good = path.read_text()
    path.unlink()
    if state == 'broken':
        path.write_text(good[:-5])
    elif state == 'wrong-shape':
        path.write_text(json.dumps([['../' + pdf.name, contents]]))
    elif state == 'readable-by-others':
        path.write_text(good)
        path.chmod(0o644)
    elif state == 'link':
        path.with_name('elsewhere').write_text(good)
        path.with_name('elsewhere').chmod(0o600)
        path.symlink_to(path.with_name('elsewhere'))
    elif state == 'folder':
        path.mkdir()
    if state in ('broken', 'wrong-shape'):
        path.chmod(0o600)
    renamed = pdf.rename(pdf.with_name('renamed.pdf'))
    with monkeypatch.context() as patch:
        patch.setattr(conversation_preview, 'pdf_contents', lambda path: pytest.fail('read'))
        assert find(pinned) == dict(state='unknown', contents='')
    renamed.rename(pdf)
    assert store.read(ref['id'], bound, local_recorded_pdf=True)['mime'] == 'application/pdf'
    if state == 'folder':  # It cannot be written: opening works, and nothing is left behind.
        assert os.listdir(path.parent) == [path.name]
        return
    pdf.rename(renamed)
    assert find(pinned)['label'] == 'renamed.pdf'


def test_only_the_latest_contents_are_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(conversation_preview.ShownPdfs, 'LIMIT', 3)
    kept = conversation_preview.ShownPdfs(tmp_path / 'shown-pdfs.json')
    keys = [digit * 64 for digit in 'abcd']
    for key in keys[:3]:
        kept.remember(key, '1' * 64)
    kept.remember(keys[0], '1' * 64)  # Opened again.
    kept.remember(keys[3], '1' * 64)
    assert [bool(kept.get(key)) for key in keys] == [True, False, True, True]


def test_an_unchanged_pdf_is_read_once(pinned, monkeypatch):
    pdf, bound, store, ref, contents = pinned
    real, read = conversation_preview.pdf_contents, []
    monkeypatch.setattr(conversation_preview, 'pdf_contents', lambda path: read.append(path) or real(path))
    assert store.read(ref['id'], bound, local_recorded_pdf=True)['pdf_contents'] == contents and read == []
    pdf.write_bytes(pdf.read_bytes() + b'% edited\n')
    assert store.read(ref['id'], bound, local_recorded_pdf=True)['pdf_contents'] != contents and read == [pdf]


def test_the_search_needs_the_same_conversation_record_and_page(pinned, monkeypatch):
    pdf, bound, store, ref, contents = pinned
    pdf.rename(pdf.with_name('renamed.pdf'))
    private = pdf.with_name('private.pdf')
    private.write_bytes(PDF + b'% never shown\n')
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
        app.router.add_post('/find', backend.find_pinned_pdf)
        app.router.add_get('/preview', backend.serve_conversation_preview)
        app.router.add_get('/media', backend.preview_markdown_media)
        async with TestClient(TestServer(app)) as client:
            own = f'127.0.0.1:{client.port}'
            page = {'Host': own, 'Origin': f'http://{own}', 'Sec-Fetch-Site': 'same-origin'}
            body = dict(ref=ref['id'])

            async def ask(body, headers=page):
                async with client.post('/find', json=body, headers=headers) as response:
                    return response.status, await response.json()
            status, found = await ask(body)
            assert status == 200 and found['label'] == 'renamed.pdf' and str(pdf.parent) not in str(found)
            async with client.get('/preview', params=dict(ref=found['ref']), headers=page) as response:
                data = await response.json()
            async with client.get('/media', params=dict(media=data['media']), headers=page) as response:
                assert response.status == 200 and await response.read() == PDF
            # The page can name neither a path nor the contents of another PDF.
            other = conversation_preview.pdf_contents(private)[0]
            for wrong in (dict(body, path=str(private)), dict(body, contents=other), {}, dict(ref='x' * 32)):
                assert (await ask(wrong))[0] == 400
            for headers in (dict(page, Host=f'localhost:{client.port}'), dict(page, Origin='https://example.invalid'),
                            dict(page, **{'Sec-Fetch-Site': 'cross-site'})):
                assert (await ask(body, headers))[0] == 400
            # Another conversation of the same agent can use neither link.
            active = dict(bound, native_session_id='another-session')
            assert (await ask(body))[1]['error'] == 'reference_expired'
            async with client.get('/preview', params=dict(ref=found['ref']), headers=page) as response:
                assert response.status == 400
            # Also refuse a switch during the folder lookup, before returning its result.
            active = bound
            read = store.read

            def switch_after_read(*args, **options):
                nonlocal active
                result = read(*args, **options)
                active = dict(bound, native_session_id='another-session')
                return result

            monkeypatch.setattr(store, 'read', switch_after_read)
            assert await ask(body) == (400, {'ok': False, 'error': 'reference_expired'})

    asyncio.run(check())
    # Neither link outlives a change of the message that showed the PDF.
    raw = open(bound['transcript_path'], 'rb').read()
    with open(bound['transcript_path'], 'r+b') as stream:
        stream.write(raw.replace(b'report.pdf', b'rep0rt.pdf'))
    refuses(pinned, 'reference_expired')


@pytest.mark.parametrize('suffix', ['.docx', '.pptx'])
def test_an_office_preview_is_not_a_pdf_to_relocate(work, monkeypatch, suffix):
    paper = work / ('draft' + suffix)
    paper.write_bytes(b'PK\x03\x04fixture')
    monkeypatch.setattr('office_preview.convert', lambda data, ext: PDF)
    bound, store = codex(work, paper), ReferenceStore()
    ref = link(bound, store)
    assert store.read(ref['id'], bound, local_recorded_pdf=True)['mime'] == 'application/pdf'
    paper.rename(paper.with_name('renamed' + suffix))
    with pytest.raises(PreviewUnavailable, match='^preview_type_denied$'):
        store.read(ref['id'], bound, local_recorded_pdf=True, find_renamed=True)


def test_only_a_shown_pdf_can_be_searched_for(work):
    note = work / 'note.md'
    note.write_text('# Note')
    bound, store = codex(work, note), ReferenceStore()
    with pytest.raises(PreviewUnavailable, match='^preview_type_denied$'):
        store.read(link(bound, store)['id'], bound, local_recorded_pdf=True, find_renamed=True)
