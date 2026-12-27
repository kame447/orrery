"""Claude Code enqueues internal reports before attaching them as metadata."""
import json

from test_conversation_providers import claude, line, page, row

REPORT = ('<agent-message from="a0123456789abcdef">\n'
          '[Subagent hand-back] The text below is the final report of a subagent '
          'this session delegated to.\n  Synthetic internal result\n</agent-message>')


def queued(text):
    base = dict(type='queue-operation', content=text, timestamp='2026-11-04T07:00:01Z')
    return (dict(base, operation='enqueue'),
            dict(base, operation='remove', reason='absorbed_mid_turn', deliveryId='fixture-id'))


def test_internal_report_is_not_user_input(tmp_path):
    path = tmp_path / 'fixture.jsonl'
    path.write_bytes(line(claude('user', 'question')))
    source = row(path, 'claude-code')
    cursor = page(source)['after']
    enqueue, remove = queued(REPORT)
    with path.open('ab') as stream:
        stream.write(line(enqueue))
    pending = page(source, after=cursor)
    attachment = dict(type='attachment', attachment=dict(
        type='queued_command', commandMode='prompt', isMeta=True, prompt=REPORT,
        origin=dict(kind='peer'), delivery_id='fixture-id'))
    with path.open('ab') as stream:
        for item in (remove, attachment, claude('assistant', 'answer')):
            stream.write(line(item))
    full = page(source)
    assert [e.get('text') for e in full['events']] == ['question', 'answer']
    for result in (pending, full, page(source, after=cursor)):
        assert 'Synthetic internal result' not in json.dumps(result)


def test_user_quotes_and_ordinary_queue_are_preserved(tmp_path):
    path = tmp_path / 'fixture.jsonl'
    for text in ('ordinary', 'Explain ' + REPORT, REPORT + ' what?', REPORT.split('\n')[0],
                 REPORT.replace('[Subagent hand-back]', 'example')):
        path.write_bytes(line(claude('user', 'start')) + b''.join(map(line, queued(text))))
        assert page(row(path, 'claude-code'))['queue_events'][-1]['text'] == text
    path.write_bytes(line(claude('user', REPORT)))
    assert page(row(path, 'claude-code'))['events'][0]['text'] == REPORT
