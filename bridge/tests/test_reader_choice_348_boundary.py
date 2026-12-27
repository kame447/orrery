import asyncio
from pathlib import Path

import pytest

from reader_approval import parse_screen
from test_reader_approval import Bridge, _choice_coordinator


def panel():
    return (Path(__file__).parent / 'fixtures/reader_choice_60.txt').read_text()


@pytest.mark.parametrize('command,harness', [
    ('bash','claude'), ('codex','codex'), ('2.1.332','codex'), ('agy','agy'),
])
def test_framed_claude_menu_requires_matching_provider_and_command(command,harness):
    result = parse_screen(panel(), command, harness)
    assert result is None or result['kind'] == 'cancel'


@pytest.mark.parametrize('remove_separator', [False, True])
def test_special_choices_must_be_actual_rows(remove_separator):
    text = panel().replace('Which fixture report should we use?',
        'Choose between Type something. and Chat about this?').replace(
        '3. Type something.', '3. Enable custom setting').replace(
        '4. Chat about this', '4. Apply setting permanently')
    if remove_separator:
        lines = text.splitlines()
        del lines[next(i for i in range(1,len(lines)) if lines[i].startswith('────'))]
        text = '\n'.join(lines)
    result = parse_screen(text,'claude','claude')
    assert result is None or result['kind'] == 'cancel'


def test_changed_option_description_is_a_new_question_not_an_old_receipt(tmp_path):
    async def run():
        b=Bridge(tmp_path)
        b.screen=panel()
        b.command='claude'
        c=_choice_coordinator(b)
        old=await c.inspect('%1','peer')
        assert old['state']=='ready'
        sent=await c.answer('%1','peer',old['token'],1,'first')
        assert sent['state']=='sent' and b.writes==[['Enter']]
        b.screen=b.screen.replace('Use the generated report.','Delete the generated report.')
        fresh=await c.inspect('%1','peer')
        assert fresh['state']=='ready' and fresh['token']!=old['token']
        assert fresh['choices'][0]['description']=='Delete the generated report.'
        assert b.writes==[['Enter']]
    asyncio.run(run())


def test_selection_redraw_retains_previous_receipt(tmp_path):
    async def run():
        b=Bridge(tmp_path)
        b.screen=panel()
        b.command='claude'
        c=_choice_coordinator(b)
        old=await c.inspect('%1','peer')
        sent=await c.answer('%1','peer',old['token'],1,'first')
        assert sent['state']=='sent'
        b.screen=b.screen.replace('❯ 1.','  1.').replace('  2.','❯ 2.')
        assert (await c.inspect('%1','peer'))['state']=='sent'
        assert b.writes==[['Enter']]
    asyncio.run(run())


def test_unwrapped_frame_does_not_fall_through_to_generic_menu():
    text=(Path(__file__).parent/'fixtures/reader_choice_120.txt').read_text()
    text=text.replace('Which fixture report should we use?',
        'Choose between Type something. and Chat about this?').replace(
        '     Use the generated report.\n','').replace('     Skip the generated report.\n','').replace(
        '3. Type something.','3. Enable custom setting').replace(
        '4. Chat about this','4. Apply setting permanently')
    lines=text.splitlines()
    del lines[next(i for i in range(1,len(lines)) if lines[i].startswith('────'))]
    result=parse_screen('\n'.join(lines),'claude','claude')
    assert result is None or result['kind']=='cancel'


def test_reflow_preserves_receipt_key():
    from reader_approval import ApprovalCoordinator
    views=[parse_screen((Path(__file__).parent/'fixtures'/f'reader_choice_{w}.txt').read_text(),
                        'claude','claude') for w in (60,80,120)]
    assert all(v['kind']=='question' for v in views)
    assert len({ApprovalCoordinator._content(v) for v in views})==1


def test_old_question_frame_does_not_hide_current_read_menu():
    read=(Path(__file__).parent/'fixtures/reader_read_60.txt').read_text()
    result=parse_screen(panel()+'\n'+read,'claude','claude')
    assert result['kind']=='read'
