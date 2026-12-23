"""The place a pin keeps leads to its message alone, with a newly checked link."""
import pytest

import conversation_history as history
from conversation_preview import PreviewUnavailable, ReferenceStore
from test_conversation_claude_pdf import call, request, result
from test_conversation_providers import claude, line, row
from test_conversation_show_files_pdf import antigravity, codex, work


def claude_form(folder, path):
    transcript = folder / 'claude.jsonl'
    transcript.write_bytes(b''.join(map(line, (request(folder), call(path), result()))))
    return row(transcript, 'claude-code')


def read(bound, **options):
    with history.open_reader(bound) as reader:
        page = reader.read_page(**options)
        store = ReferenceStore()
        store.decorate_all(bound, reader, page['events'], local_recorded_pdf=True)
    return dict(page, store=store)


@pytest.mark.parametrize('form', [codex, antigravity, claude_form])
def test_one_message_is_read_from_its_place_after_the_record_grew(work, form):
    pdf = work / 'report.pdf'
    bound = form(work, pdf)
    shown, = [event for event in read(bound)['events'] if event.get('references')]
    first, = shown['references']
    later = {codex: dict(type='response_item', payload=dict(type='message', role='assistant',
                                                            content=[dict(type='output_text', text='x' * 2000)])),
             antigravity: dict(step_index=1, source='MODEL', type='PLANNER_RESPONSE', status='DONE', content='x' * 2000),
             claude_form: claude('assistant', [dict(type='text', text='x' * 2000)])}[form]
    with open(bound['transcript_path'], 'ab') as stream:
        stream.write(line(later) * 3000)
    assert all(event['id'] != shown['id'] for event in read(bound)['events'])

    def there():
        page = read(bound, before=shown['cursor_after'], limit=1)
        event, = page['events']
        assert (event['id'], event.get('ts')) == (shown['id'], shown.get('ts'))
        link, = event['references']
        return link, page['store']
    again, store = there()
    assert again['pdf_pin_key'] == first['pdf_pin_key'] and again['id'] != first['id']
    assert store.read(again['id'], bound, local_recorded_pdf=True)['mime'] == 'application/pdf'
    # The Reader tells a missing file by this answer.
    pdf.rename(work / 'renamed.pdf')
    again, store = there()
    with pytest.raises(PreviewUnavailable, match='^preview_unavailable$'):
        store.read(again['id'], bound, local_recorded_pdf=True)
