import base64
import json
import os
from pathlib import Path

import pytest
from test_conversation_review_regressions import cockpit
from test_sticker_reply_row import _event, _open_events


def test_recorded_note_files_keep_original_and_independent_disclosure(cockpit):
    wire='Read the attached document review notes and follow each instruction in order: ./.orrery-input-files/'+'b'*32+'.txt'
    def sent(ident,count):
        notes='Document notes\nFile: "/example/guide.md"\n'+''.join(
            f'\nNote {n}:\nQuote: "Section {n}"\nInstruction: "Review {n}"\n' for n in range(1,count+1))
        if ident=='many':
            notes=notes.replace('Section 1"', 'Section 1'+'x'*66000+'"')
        return _event(ident,wire,input_display_text=notes+'\nReply: "Keep this reply."\n')
    js,wait=_open_events(cockpit,[sent('one',1),sent('three',3),sent('many',20),sent('other',20)])
    js("""window.noteBox=id=>document.querySelector('[data-event-id='+id+'] .sent-notes');
        window.cards=id=>[...noteBox(id).querySelectorAll('b')].filter(b=>b.getClientRects().length).length;
        window.more=noteBox('many')?.querySelector('button[aria-expanded]')""")
    assert js("!!more")
    assert js("['one','three','many','other'].map(cards)")==[1,3,3,3]
    assert js("noteBox('one').innerText.includes('1 note · guide.md')")
    assert js("noteBox('many').querySelector('details div').textContent")==wire
    assert js("more.textContent==='+17 more'&&!noteBox('many').innerText.includes('Read the attached')")
    js("more.focus();more.click()")
    assert js("cards('many')===20&&cards('other')===3&&more.getAttribute('aria-expanded')==='true'")
    assert js("noteBox('many').innerText.includes('Review 20')&&noteBox('many').innerText.includes('Keep this reply.')")
    js("more.click()")
    assert js("cards('many')===3&&document.activeElement===more&&more.textContent==='+17 more'")


def test_missing_note_file_only_hides_the_exact_user_instruction(cockpit):
    line='Read the attached document review notes and follow each instruction in order: @./.orrery-input-files/'+'a'*32+'.txt'
    js,_=_open_events(cockpit,[_event('gone',line+' '),_event('tail',line+' and more'),_event('prefix','See '+line),
        _event('cut',line,truncated=True),_event('agent',line,role='assistant')])
    js("""window.bubble=id=>document.querySelector('[data-event-id='+id+'] .conversation-text').textContent""")
    assert js("bubble('gone')")=='Document notes'
    assert js("bubble('tail')")==line+' and more'
    assert js("bubble('prefix')")=='See '+line
    assert js("bubble('cut')")==line
    assert line in js("bubble('agent')")


def test_recorded_pin_file_keeps_mixed_documents_and_both_images(cockpit):
    from test_conversation_inline_images import prepare
    packet="Document notes: [file: './.orrery-input-files/"+'a'*32+".txt']"
    images=[dict(id=c*32,label=name,kind='image',input_image=True) for c,name in [('b','overview.png'),('c','detail.png')]]
    wire=packet+''.join(f" [image: './.orrery-input-images/{img['id']}.png']" for img in images)
    body=(f'Overall: "Review" | Overall attachments: "overview.png ({"b"*32}.png)"'
          ' | Note 1: File: "guide.md" | Quote: "First" | Instruction: "Change"'
          f' | Attachments: "detail.png ({"c"*32}.png)"'
          ' | Note 2: File: "map.md" | Quote: "Second" | Instruction: "Check"'
          ' | Note 3: File: "map.md" | Quote: "Third"'
          ' | Note 4: File: "map.md" | Quote: "'+'x'*66000+'" | Instruction: "Final"')
    js,wait,_=prepare(cockpit,[_event('review',wire,input_display_text=body,input_images=True,references=images)])
    js("""window.card=document.querySelector('[data-event-id=review] .sent-notes')""")
    assert js("!!card")
    assert js("card.firstChild.textContent")=='4 notes'
    for label in ('guide.md','map.md','overview.png','detail.png','+1 more','Review'):
        assert label in js("card.innerText")
    assert 'Final' not in js("card.innerText")
    assert js("card.querySelector('details div').textContent")==wire
    assert js("[...document.querySelectorAll('[data-event-id=review] .conversation-inline-image')].map(b=>b.dataset.refId)")==[im['id'] for im in images]
    js("card.querySelector('button[aria-expanded]').click()")
    assert 'Final' in js("card.innerText")
    js("card.querySelector('button[aria-expanded]').click()")
    assert 'Final' not in js("card.innerText")
    assert js("document.querySelectorAll('[data-event-id=review] .conversation-inline-image').length")==2


@pytest.mark.parametrize('count', [3, 4, 20])
def test_sent_notes_disclosure(cockpit, count):
    names = ['field-notes-'*9+'guide.md', 'tides.md']
    raw = ' | '.join(f'Note {n}: File: "/work/{names[int(n>1)]}" | Quote: "Section {n}" | Instruction: "Review paragraph {n}."'
                     for n in range(1, count+1))
    client = cockpit[2]
    js,wait = _open_events(cockpit, [_event('review',raw)])
    js("""window.cards=()=>[...document.querySelectorAll('.sent-notes b')].filter(b=>b.getClientRects().length).length;
          window.more=()=>document.querySelector('.sent-notes button[aria-expanded]')""")
    assert js('cards()') == 3
    assert js("""(()=>{
          const box=document.querySelector('.sent-notes'),title=box.querySelector('small'),toggle=box.querySelector('summary');
          const rect=toggle.getBoundingClientRect(),name=title.getBoundingClientRect();
          return toggle.title==='Original'&&toggle.getAttribute('aria-label')==='Original'&&
            toggle.textContent==='Original'&&rect.height>=24&&rect.left>=name.right&&
            rect.right<=box.getBoundingClientRect().right+1&&Math.abs(name.top+name.height/2-rect.top-rect.height/2)<6;
        })()""")
    js("document.querySelector('.sent-notes summary').click()")
    wait("!!document.querySelector('.sent-notes details[open]')")
    assert js("document.querySelector('.sent-notes details div').textContent") == raw
    def capture(mode):
        if out := os.getenv('NOTES_SCREENSHOTS'):
            js("document.fonts.ready")
            shot = client.call('Page.captureScreenshot',format='png')
            with open(f'{out}/pc-{count}-{mode}.png','wb') as f:
                f.write(base64.b64decode(shot['data']))
    wait("document.querySelector('.sent-notes').closest('.conversation-panel').dataset.conversationLayout==='settled'")
    capture('closed')
    if count == 3:
        assert js('more()===null')
        return
    assert js('more().textContent') == f'+{count-3} more'
    js('more().focus()')
    client.call('Input.dispatchKeyEvent',type='keyDown',key='Enter',windowsVirtualKeyCode=13,text='\r')
    client.call('Input.dispatchKeyEvent',type='keyUp',key='Enter',windowsVirtualKeyCode=13)
    wait("more().getAttribute('aria-expanded')==='true'")
    assert js('cards()') == count
    assert js('more().textContent') == 'Show less'
    assert js('more().getBoundingClientRect().top') > 0
    capture('open')
    js('conversationView.close();conversationView.open()')
    wait("!!more()")
    assert js("document.querySelector('.sent-notes details').open")
    assert js('cards()') == count
    js('more().click()')
    assert js('cards()') == 3
    assert js("more().getAttribute('aria-expanded')") == 'false'


@pytest.mark.parametrize('program',['claude','codex','antigravity','dsh','hermes'])
def test_sent_notes(cockpit,program):
    body = 'Overall: "比較" | Overall attachments: "photo.png (abc.png)" | Note 1: File: "/work/a.md" | Heading: "Findings" | Quote: "水平線の向こうには小島が見えた。" | Note 2: File: "/work/b.pdf" | Quote: "第二章" | Around: "前後の言葉" | Instruction: "直して"'
    events = [_event('bad',body+' | broken'),_event('note',body)]
    js,wait = _open_events(cockpit,events,program)
    assert js("document.querySelectorAll('.sent-notes').length")==1
    assert js("document.querySelector('.sent-notes details div').textContent")==body
    assert 'abc.png' not in js("document.querySelector('.sent-notes').innerText")
    assert 'photo.png' in js("document.querySelector('.sent-notes').innerText")
    assert '前後の言葉' not in js("document.querySelector('.sent-notes').innerText")
    if program=='codex' and (out := os.getenv('SENT_NOTES_OUT')):
        client = cockpit[2]
        js("document.querySelector('[data-event-id=bad]').hidden=true")
        for case,width in [('narrow',760),('wide',1440)]:
            client.call('Emulation.setDeviceMetricsOverride',width=width,height=915,deviceScaleFactor=1,mobile=False)
            if case=='wide':
                js("OrreryColorTheme.setPreference('light')")
            js('document.fonts.ready')
            shot=client.call('Page.captureScreenshot',format='png')
            (Path(out)/(case+'.png')).write_bytes(base64.b64decode(shot['data']))
    js("""document.dispatchEvent(new CustomEvent('oc:prompt-sending',{detail:{
      name:'Example',attemptId:'att-1',text:"""+json.dumps(body)+""",startedAt:Date.now(),attachments:[]}}))""")
    wait("Boolean(document.querySelector('.conversation-submission .sent-notes'))")


@pytest.mark.parametrize('tail,below', [
    ('\nAnd the helper is\nnot that', 'And the helper is\nnot that'),
    (' | Reply: Thanks\nAnd the helper is', 'Thanks\nAnd the helper is'),
    (" [file: './proof.txt']", '1The first itemGo on with both'),
], ids=['joined','reply-and-joined','attachment-only'])
def test_sends_joined_behind_notes_show_below_the_cards(cockpit, tail, below):
    wire = ('Document notes: "Example" | File: "/work/page.md" | Note 1: Heading: "Two items" | '
            'Quote: "The first item" | Instruction: "Go on with both"') + tail
    js,_ = _open_events(cockpit, [_event('note', wire)], 'antigravity')
    assert js("""(()=>{
          const text=document.querySelector('[data-event-id=note] .conversation-text'),box=text.querySelector('.sent-notes');
          if(!box)return ['raw',text.textContent];
          const details=box.querySelector('details');
          return [box.querySelectorAll('b').length,details.previousElementSibling.textContent,details.querySelector('div').textContent];
        })()""") == [1, below, wire]


@pytest.mark.parametrize('marker', ['prefix','suffix','none'])
def test_recorded_crop(cockpit,marker):
    from test_conversation_inline_images import prepare
    body = 'Note 1: File: "/test.png" | Quote: "Image area: pixels x0,y0,x1,y1=1,2,3,4 of 64x64; oriented top-left; SHA-256 '+ 'a'*64 +'." | Instruction: "あ"'
    wire = {'prefix':'[Image #1] '+body, 'suffix':body+'\n[image attachment]', 'none':body}[marker]
    ref = dict(id='c'*32,label='Crop.png',kind='image',input_image=True,input_image_slot=1)
    event = _event('crop',wire,input_images=True,input_image_marker=marker,input_image_count=1,references=[ref])
    js,wait,_ = prepare(cockpit,[event])
    wait("document.querySelector('.sent-crop img')?.naturalWidth>0")
    assert js("inlineCalls.map(c=>c.id)")==[ref['id']]
    assert js("document.querySelector('.sent-notes details div').textContent")==wire


@pytest.mark.parametrize('cockpit',['reply-demo'],indirect=True)
def test_demo_masks_configured_words(cockpit):
    body = 'Overall: "比較" | Note 1: File: "/work/Fixture Person.md" | Quote: "公開の引用" | Instruction: "Fixture Person を確認"'
    js,wait = _open_events(cockpit,[_event('note',body)])
    wait("window.OrreryDemo?.on && !document.querySelector('.sent-notes').innerText.includes('Fixture Person')")
    js("document.querySelector('.sent-notes summary').click()")
    wait("!!document.querySelector('.sent-notes details[open]')")
    visible = js("document.querySelector('.sent-notes').innerText")
    assert 'Fixture Person' not in visible and 'Copy' in visible
    assert '.md' in visible and 'を確認' in visible and '公開の引用' in visible
    if out := os.getenv('SENT_NOTES_OUT'):
        js('document.fonts.ready')
        shot = cockpit[2].call('Page.captureScreenshot',format='png')
        (Path(out)/'pc-demo.png').write_bytes(base64.b64decode(shot['data']))
