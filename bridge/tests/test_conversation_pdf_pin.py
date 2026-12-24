"""Pinning a recorded PDF to its conversation in the actual Reader; synthetic records only."""
import json

import pytest

from test_conversation_pdf_layout import pdf_cockpit
from test_conversation_review_regressions import cockpit

ROW = "document.querySelector('.conversation-pdf-pin')"
PIN = "document.querySelector('.conversation-preview .conversation-pdf-pin-action')"
CHIP = "document.querySelector('.conversation-events .conversation-file[data-ref-id]')"
STORED = "JSON.parse(localStorage.getItem('oc-reader-pdf-pins-v1')||'[]')"


@pytest.fixture
def pin_reader(pdf_cockpit):
    """A bound local conversation with one recorded PDF chip."""
    js, wait = pdf_cockpit
    js(r"""(() => {
      conversationView.close();localStorage.setItem('oc-reader-pdf-pins-v1','[]');
      const agent={...currentAgentNamed('ReviewFixture'),project_key:'/fixture/project',
        history_session_id:'session-one'};
      const ref={id:'p'.repeat(32),label:'paper.pdf',kind:'file',pdf_pin_key:'c'.repeat(64)};
      window.pinFixture={agent,opened:[],reads:0,
        event:{id:'pdf-event',ts:'2026-12-23T00:00:00Z',kind:'text',role:'assistant',text:'The paper',references:[ref]}};
      const prior=window.fetch;
      window.fetch=(url,...args)=>String(url).startsWith('/telemetry/agents')
        ?Promise.resolve(Response.json({agents:[{...pinFixture.agent}]})):prior(url,...args);
      const source=OrreryConversationSource.Source.prototype;
      source.read=async()=>{
        pinFixture.reads++;
        return {ok:true,agent:'ReviewFixture',mode:'cursor',before:'start',after:'end',
          events:[structuredClone(pinFixture.event)]};
      };
      source.reference=async id=>{
        pinFixture.opened.push(id);
        return {ok:true,kind:'pdf',mime:'application/pdf',label:'paper.pdf',media:'m'.repeat(32)};
      };
      source.documentMedia=async()=>({url:pdfFixture.url,mime:'application/pdf'});
      window.setPinContext=change=>{
        pinFixture.agent={...pinFixture.agent,...change};
        // A roster answer already on its way still has the previous identity.
        rosterAnnotationEpoch++;
        liveRosterAgents=[pinFixture.agent];currentAgents=[pinFixture.agent];
      };
      setPinContext({});
      // The shared fixture's preference service reports no revision.
      window.OrreryPrefs={...OrreryPrefs,rev:1};
    })()""")
    reopen(js, wait)
    return js, wait


def reopen(js, wait):
    js('conversationView.close();pinFixture.reads=0;conversationView.open()')
    wait('pinFixture.reads>0&&' + CHIP + '?.dataset.refId===pinFixture.event.references[0].id')


def open_pdf(js, wait):
    js(CHIP + '.click()')
    wait("Boolean(document.querySelector('.conversation-preview iframe'))")


def pin(js, wait):
    open_pdf(js, wait)
    wait(PIN + "?.getAttribute('aria-pressed')==='false'")
    js(PIN + '.click()')
    wait(PIN + "?.getAttribute('aria-pressed')==='true'")


def test_pin_opens_the_recorded_pdf_again_and_unpin_clears_it(pin_reader):
    js, wait = pin_reader
    assert js(ROW + '.hidden')
    pin(js, wait)
    assert not js(ROW + '.hidden')
    wait(ROW + ".querySelector('[role=status]').textContent==='PDF pinned.'")
    # Only digests are stored: no name, path, conversation or reference.
    stored = js(STORED)
    assert len(stored) == 1 and len(stored[0][0]) == 64
    assert stored[0][1].endswith('.' + 'c'*64)
    assert not any(text in json.dumps(stored) for text in ('paper', 'fixture', 'session-one', 'p'*32))

    reopen(js, wait)
    wait('!' + ROW + '.hidden')
    js('pinFixture.opened.length=0;' + ROW + ".querySelector('[data-pin-open]').click()")
    wait("Boolean(document.querySelector('.conversation-preview iframe'))")
    assert set(js('pinFixture.opened')) == {'p'*32}
    wait(PIN + "?.getAttribute('aria-pressed')==='true'")
    assert js(PIN + '.title') == 'Unpin PDF from this conversation'

    js(ROW + ".querySelector('[data-pin-remove]').click()")
    wait(ROW + '.hidden')
    wait(PIN + "?.getAttribute('aria-pressed')==='false'")
    assert js(STORED) == []


def test_the_heading_button_also_unpins(pin_reader):
    js, wait = pin_reader
    pin(js, wait)
    js(PIN + '.click()')
    wait(PIN + "?.getAttribute('aria-pressed')==='false'")
    assert js(ROW + '.hidden') and js(STORED) == []


def test_a_pin_uses_the_new_reference_and_grants_nothing_by_itself(pin_reader):
    js, wait = pin_reader
    pin(js, wait)
    js("pinFixture.event.references[0].id='q'.repeat(32)")
    reopen(js, wait)
    wait('!' + ROW + '.hidden')
    js('pinFixture.opened.length=0;' + ROW + ".querySelector('[data-pin-open]').click()")
    wait('pinFixture.opened.length>0')
    assert set(js('pinFixture.opened')) == {'q'*32}

    # The same name in the same message, but a different file.
    js("pinFixture.event.references[0].pdf_pin_key='d'.repeat(64)")
    reopen(js, wait)
    wait('!' + ROW + '.hidden')
    js('pinFixture.opened.length=0;' + ROW + ".querySelector('[data-pin-open]').click()")
    wait(ROW + ".querySelector('[role=status]').textContent.startsWith('The pinned PDF could not be opened.')")
    assert js('pinFixture.opened') == []


def test_a_pin_belongs_to_one_conversation(pin_reader):
    js, wait = pin_reader
    pin(js, wait)
    js("conversationView.close();setPinContext({history_session_id:'session-two',transcript_path:'/fixture/two.jsonl'})")
    reopen(js, wait)
    open_pdf(js, wait)
    wait(PIN + "?.getAttribute('aria-pressed')==='false'")
    assert js(ROW + '.hidden')
    js("conversationView.close();setPinContext({history_session_id:'session-one',transcript_path:'/fixture/one.jsonl'})")
    reopen(js, wait)
    wait('!' + ROW + '.hidden')


def test_demo_mode_hides_the_pin_and_its_button(pin_reader):
    js, wait = pin_reader
    pin(js, wait)
    js("document.documentElement.setAttribute('data-demo','on')")
    wait(ROW + '.hidden&&' + PIN + '===null')
    js("document.documentElement.setAttribute('data-demo','off')")
    wait('!' + ROW + '.hidden')


@pytest.mark.parametrize('change', [
    "setPinContext({history_binding:'unbound'})",
    'setPinContext({history_session_id:null})',
    'delete pinFixture.event.references[0].pdf_pin_key',
    'pinFixture.event.truncated=true',
], ids=['unbound', 'no-session', 'no-key', 'truncated'])
def test_no_pin_without_a_bound_conversation_and_a_recorded_pdf(pin_reader, change):
    js, wait = pin_reader
    open_pdf(js, wait)
    wait(PIN + '!==null')
    js('conversationView.close();' + change)
    reopen(js, wait)
    open_pdf(js, wait)
    wait("Boolean(document.querySelector('.conversation-preview-fullscreen'))")
    assert js(PIN + '===null') and js(ROW + '.hidden')


OPEN = ROW + ".querySelector('[data-pin-open]').click()"
STATUS = ROW + ".querySelector('[role=status]').textContent"
REPLY = "document.querySelector('.conversation-preview-reply')"
CHOICES = '[...' + ROW + ".querySelectorAll('.conversation-pdf-pin-choices button')].map(item=>item.textContent)"


@pytest.fixture
def note_reader(pin_reader):
    """The PDF is not in the message itself; a note in the message links to it."""
    js, wait = pin_reader
    js(r"""(() => {
      const source=OrreryConversationSource.Source.prototype,scope=id=>id[0].repeat(32);
      Object.assign(pinFixture,{asked:[],notes:{['n'.repeat(32)]:'# Guide\n\n[[paper.pdf#page=2]] [[more]] [other](sub/other.pdf)'}});
      pinFixture.event.references=[{id:'x'.repeat(32),label:'list.md',kind:'file'},{id:'n'.repeat(32),label:'guide.md',kind:'file'}];
      source.reference=async id=>{pinFixture.opened.push(id);
        return {ok:true,kind:'text',text:pinFixture.notes[id]||'# List\n\n[[another.pdf]]',document:scope(id),document_path:'/fixture/'+id[0]+'.md'};};
      source.documentLinks=async(id,links)=>({available:links.map(()=>true)});
      source.documentNote=async({document,target,wiki})=>{
        pinFixture.asked.push([document[0],target,wiki!==false]);
        if(pinFixture.gone)throw Object.assign(Error('Gone'),{code:'preview_not_found'});
        return target==='more'?{ok:true,kind:'text',text:'[[paper.pdf]]',document:'e'.repeat(32)}:
          {kind:'pdf',mime:'application/pdf',label:target.split('/').at(-1)};};
    })()""")
    js('conversationView.close();conversationView.open()')
    wait("document.querySelectorAll('.conversation-events .conversation-file').length===2")
    return js, wait


def follow(js, wait, link, note=True):
    if note:
        js("[...document.querySelectorAll('.conversation-events .conversation-file')].at(-1).click()")
    wait("document.querySelector('.conversation-preview-markdown a:not([aria-disabled])')!==null")
    js(f"[...document.querySelectorAll('.conversation-preview-markdown a')].find(a=>a.textContent.startsWith({json.dumps(link)})).click()")


def note_pin(js, wait):
    follow(js, wait, 'paper.pdf')
    wait(PIN + "?.getAttribute('aria-pressed')==='false'")
    js(PIN + '.click()')
    wait(PIN + "?.getAttribute('aria-pressed')==='true'")


def test_a_pdf_from_a_note_is_pinned_and_opened_from_the_pin(note_reader):
    js, wait = note_reader
    note_pin(js, wait)
    labels = "[...document.querySelectorAll('.conversation-preview-head .oc-tray > button')].map(b=>b.getAttribute('aria-label'))"
    keys = js(labels)
    assert [key for key in keys if key != 'Add notes'] == [
        'Back to previous note', 'Reply with reference', 'Full screen PDF', 'Pin PDF to this conversation', 'Reveal in file manager', 'Close preview']
    stored = js(STORED)
    assert len(stored) == 1 and not any(text in json.dumps(stored) for text in ('paper', 'guide', 'fixture', 'n'*32))
    # The way back to the note and to the PDF again keeps it.
    js("document.querySelector('.conversation-preview-back').click()")
    follow(js, wait, 'paper.pdf', note=False)
    wait(PIN + "?.getAttribute('aria-pressed')==='true'")
    # Another PDF of the same note is not the pinned one, and a note further on has no pin.
    follow(js, wait, 'other')
    wait(PIN + "?.getAttribute('aria-pressed')==='false'")
    follow(js, wait, 'more')
    wait("document.querySelector('.conversation-preview-markdown').textContent==='paper.pdf'")
    follow(js, wait, 'paper.pdf', note=False)
    wait("document.querySelector('.conversation-preview iframe')!==null&&document.querySelector('.conversation-reveal')!==null")
    assert js(PIN + '===null')

    js("conversationView.close();pinFixture.opened.length=pinFixture.asked.length=0;conversationView.open()")
    wait('!' + ROW + '.hidden')
    js(OPEN)
    wait(PIN + "?.getAttribute('aria-pressed')==='true'")
    # Both notes of the message were read, and the PDF came through its own note.
    assert js('pinFixture.opened') == ['x'*32, 'n'*32]
    assert js("pinFixture.asked.every(([note,target,wiki])=>note==='n'&&target==='paper.pdf'&&wiki)")
    assert js(labels) == keys[1:] and js(STATUS) == ''
    js(ROW + ".querySelector('[data-pin-remove]').click()")
    wait(ROW + '.hidden')
    assert js(STORED) == []


def test_a_pdf_inside_a_note_is_pinned_from_full_screen(note_reader):
    js, wait = note_reader
    js("pinFixture.notes['n'.repeat(32)]='# Guide\\n\\n![[paper.pdf#page=2]]';"
       "[...document.querySelectorAll('.conversation-events .conversation-file')].at(-1).click()")
    expand = "document.querySelector('.conversation-markdown-expand')"
    wait(expand + '?.hidden===false')
    js(expand + '.click()')
    wait(PIN + "?.getAttribute('aria-pressed')==='false'&&document.querySelector('.conversation-preview').matches(':popover-open')")
    js(PIN + '.click()')
    wait(PIN + "?.getAttribute('aria-pressed')==='true'")
    js('conversationView.close();pinFixture.asked.length=0;conversationView.open()')
    wait('!' + ROW + '.hidden')
    js(OPEN)
    wait(PIN + "?.getAttribute('aria-pressed')==='true'")
    assert js("pinFixture.asked.every(([note,target,wiki])=>note==='n'&&target==='paper.pdf'&&wiki)") and js(STATUS) == ''


# A note of the same name in another folder, with the same link.
TWIN = "pinFixture.event.references.unshift({id:'y'.repeat(32),label:'guide.md',kind:'file'});pinFixture.notes['y'.repeat(32)]='[[paper.pdf]]'"


def test_a_pin_keeps_to_its_own_note_beside_a_namesake(note_reader):
    js, wait = note_reader
    note_pin(js, wait)
    js('conversationView.close();' + TWIN + ';pinFixture.asked.length=0;conversationView.open()')
    wait('!' + ROW + '.hidden')
    js(OPEN)
    wait(PIN + "?.getAttribute('aria-pressed')==='true'")
    assert js("pinFixture.asked.length>0&&pinFixture.asked.every(([note])=>note==='n')") and js(STATUS) == ''
    # The namesake's PDF is not the pinned one, so its button does not unpin it.
    js("document.querySelectorAll('.conversation-events .conversation-file')[0].click()")
    follow(js, wait, 'paper.pdf', note=False)
    wait(PIN + "?.getAttribute('aria-pressed')==='false'")
    assert len(js(STORED)) == 1


@pytest.mark.parametrize('change', [
    "pinFixture.notes['n'.repeat(32)]='# Guide'", 'pinFixture.gone=true', 'pinFixture.event.references.pop()',
    TWIN + ";pinFixture.notes['n'.repeat(32)]='# Guide'",
    TWIN + ";{const s=OrreryConversationSource.Source.prototype,read=s.reference;"
           "s.reference=async id=>{if(id[0]==='n')throw Error('Unreadable');return read(id);};}",
], ids=['link-removed', 'file-gone', 'note-gone', 'link-moved-to-its-namesake', 'only-its-namesake-is-read'])
def test_a_pinned_pdf_the_note_no_longer_leads_to_is_told(note_reader, change):
    js, wait = note_reader
    note_pin(js, wait)
    js('conversationView.close();' + change + ';conversationView.open()')
    wait('!' + ROW + '.hidden')
    js(OPEN)
    wait(STATUS + ".startsWith('The pinned PDF could not be opened.')")
    assert js("document.querySelector('.conversation-preview').hidden") and len(js(STORED)) == 1


@pytest.fixture
def far_reader(pin_reader):
    """A long conversation; `grow` puts the pinned message far above the loaded part."""
    js, wait = pin_reader
    js(r"""(() => {
      const file='f'.repeat(24);
      Object.assign(pinFixture.event,{cursor_after:file+':5000'});
      Object.assign(pinFixture,{record:{},queries:[],grown:false});
      window.placed=(place,event)=>pinFixture.record[place]={...structuredClone(event),cursor_after:file+':'+place};
      placed('5000',pinFixture.event);
      const filler=n=>({id:'later-'+n,ts:'2026-12-23T01:00:00Z',kind:'text',role:'assistant',text:'Later '+n,
        cursor_before:file+':'+n,cursor_after:file+':'+(n+1)});
      OrreryConversationSource.Source.prototype.read=async(agent,options={})=>{
        pinFixture.reads++;
        const {before=null,after=null,limit=null}=options;
        if(before!==null||after===null)pinFixture.queries.push([before,limit]);
        if(limit===1&&before!==null){
          const event=pinFixture.record[before.split(':').slice(1).join(':')];
          return {ok:true,agent,mode:'cursor',before:file+':1',after:before,has_older:true,events:event?[structuredClone(event)]:[]};
        }
        const at=before===null?900000:Number(before.split(':')[1]);
        const events=after!==null?[]:pinFixture.grown?[filler(at-10),filler(at-5)]:[structuredClone(pinFixture.event)];
        return {ok:true,agent,mode:'cursor',before:file+':'+(pinFixture.grown?at-10:1),after:after??file+':900000',
          has_older:pinFixture.grown,events};
      };
      window.grow=()=>{pinFixture.grown=true;conversationView.close();pinFixture.queries.length=0;
        pinFixture.opened.length=0;conversationView.open();};
    })()""")
    reopen(js, wait)
    return js, wait


def grow(js, wait):
    js('grow()')
    wait("document.querySelector('.conversation-events').textContent.includes('Later')&&!" + ROW + '.hidden')
    js("pinFixture.queries.length=0")


def test_a_pin_opens_far_above_the_loaded_part_with_one_read(far_reader):
    js, wait = far_reader
    pin(js, wait)
    stored = js(STORED)
    assert stored[0][1].endswith('.' + 'c'*64 + '.5000')
    assert not any(text in json.dumps(stored) for text in ('paper', 'fixture', 'session-one', 'p'*32, 'f'*24))
    js("pinFixture.record['5000'].references[0].id='q'.repeat(32)")
    grow(js, wait)
    js(OPEN)
    wait("Boolean(document.querySelector('.conversation-preview iframe'))")
    assert set(js('pinFixture.opened')) == {'q'*32}
    assert js('pinFixture.queries') == [['f'*24 + ':5000', 1]]
    # The heading still knows this PDF is the pinned one, and can unpin it.
    wait(PIN + "?.getAttribute('aria-pressed')==='true'")
    js(PIN + '.click()')
    wait(ROW + '.hidden')
    assert js(STORED) == []


@pytest.mark.parametrize('case', ['far', 'far-in-a-note', 'loaded-with-an-older-link'])
def test_a_reply_to_a_pdf_opened_from_the_pin_names_its_message(request, pin_reader, case):
    note = case == 'far-in-a-note'
    if note:
        request.getfixturevalue('note_reader')
    js, wait = request.getfixturevalue('far_reader')
    (note_pin if note else pin)(js, wait)
    if case == 'loaded-with-an-older-link':
        reopen(js, wait)
        js("pinFixture.record['5000'].references[0].id='q'.repeat(32)")
    else:
        grow(js, wait)
    js(OPEN)
    wait(PIN + "?.getAttribute('aria-pressed')==='true'")
    js(REPLY + ".click();promptInput.value='Is this right?';promptInput.dispatchEvent(new Event('input',{bubbles:true}))")
    assert js("readerReply.hasReference&&Boolean(document.querySelector('.conversation-preview iframe'))")
    js('promptSendBtn.click()')
    sent = "packets.filter(packet=>packet.type==='submit-prompt').map(packet=>packet.data)"
    wait(sent + '.length>0&&!promptBusy')
    assert js(sent) == ['Reference: ReviewFixture · assistant · 2026-12-23T00:00:00Z\n'
                        'Recorded message: pdf-event\n> paper.pdf\n\nIs this right?']
    # The message stays with its conversation: another one that takes over never gets it.
    js("setPinContext({history_session_id:'session-two',transcript_path:'/fixture/two.jsonl'});" + REPLY + '?.click()')
    assert not js('readerReply.hasReference')


@pytest.mark.parametrize('link', ['refused', 'not-kept', 'absent'])
def test_a_missing_pinned_pdf_says_so_when_nothing_can_replace_it(far_reader, link):
    js, wait = far_reader
    pin(js, wait)
    js('conversationView.close()')
    js("delete pinFixture.record['5000'].references" if link == 'absent' else
       "OrreryConversationSource.Source.prototype.reference=async()=>{"
       "throw Object.assign(new Error('This file could not be opened.'),{code:'preview_unavailable'})};"
       "OrreryConversationSource.Source.prototype.pinnedPdf=async()=>(%s)" % (
           "{state:'limit',contents:'2'.repeat(64)}" if link == 'refused' else "{state:'unknown',contents:''}"))
    grow(js, wait)
    js(OPEN)
    wait(STATUS + "!==''")
    assert js(STATUS) == ('The pinned PDF could not be opened. It may have been moved, renamed or deleted. '
                          'Open the PDF again and pin it, or choose Unpin.')
    assert js("document.querySelector('.conversation-preview').hidden")
    assert js('pinFixture.opened') == [] and js(CHOICES) == []
    # Later messages are read only when the server knows what the old file held, and only so far.
    assert js('pinFixture.queries.length') == (9 if link == 'refused' else 1)
    js(ROW + ".querySelector('[data-pin-remove]').click()")
    wait(ROW + '.hidden')
    assert js(STORED) == []


def test_another_message_at_the_same_place_is_not_opened(far_reader):
    js, wait = far_reader
    pin(js, wait)
    js("placed('5000',{...pinFixture.event,id:'another-message'})")
    grow(js, wait)
    js(OPEN)
    wait(STATUS + ".startsWith('The message with this PDF could not be found or read.')")
    assert js('pinFixture.opened') == []


def test_each_conversation_opens_its_own_pin(far_reader):
    js, wait = far_reader
    pin(js, wait)
    js("""conversationView.close();setPinContext({history_session_id:'session-two',transcript_path:'/fixture/two.jsonl'});
      Object.assign(pinFixture.event,{id:'second-event',cursor_after:'f'.repeat(24)+':7000'});
      Object.assign(pinFixture.event.references[0],{id:'s'.repeat(32),pdf_pin_key:'e'.repeat(64)});
      placed('7000',pinFixture.event)""")
    reopen(js, wait)
    assert js(ROW + '.hidden')
    pin(js, wait)
    for session, path, ref in (('session-one', '/fixture/one.jsonl', 'p'), ('session-two', '/fixture/two.jsonl', 's')):
        js(f"conversationView.close();setPinContext({{history_session_id:'{session}',transcript_path:'{path}'}})")
        grow(js, wait)
        js(OPEN)
        wait('pinFixture.opened.length>0')
        assert set(js('pinFixture.opened')) == {ref*32}
        wait("Boolean(document.querySelector('.conversation-preview iframe'))")


def test_an_older_pin_gets_its_place_when_it_opens(far_reader):
    js, wait = far_reader
    pin(js, wait)
    old = "localStorage.setItem('oc-reader-pdf-pins-v1',JSON.stringify([[%s[0][0],%s[0][1].slice(0,129)]]))" % (STORED, STORED)
    js(old)
    reopen(js, wait)
    wait('!' + ROW + '.hidden')
    # The loaded link may have expired; the message gives a fresh one.
    js("pinFixture.record['5000'].references[0].id='q'.repeat(32);pinFixture.opened.length=0;" + OPEN)
    wait("Boolean(document.querySelector('.conversation-preview iframe'))")
    assert set(js('pinFixture.opened')) == {'q'*32}
    wait(STORED + "[0][1].endsWith('.5000')")
    grow(js, wait)
    js(OPEN)
    wait('pinFixture.opened.length>0')


def test_an_older_pin_out_of_reach_offers_what_to_do(far_reader):
    js, wait = far_reader
    pin(js, wait)
    js("localStorage.setItem('oc-reader-pdf-pins-v1',JSON.stringify([[%s[0][0],%s[0][1].slice(0,129)]]))" % (STORED, STORED))
    grow(js, wait)
    js(OPEN)
    wait(STATUS + "!==''")
    assert js(STATUS) == ('The message with this PDF could not be found or read. '
                          'Open the PDF again and pin it, or choose Unpin.')
    assert not js(ROW + ".querySelector('[data-pin-open]').disabled")
    assert js('pinFixture.opened') == [] and len(js(STORED)) == 1


CONTENTS = '2'*64
MOVED = 'The pinned PDF could not be opened. It may have been moved, renamed or deleted.'
NONE_SAME = ' No PDF with the same contents was found, so none was opened.'
SEVERAL = ' More than one PDF has the same contents, so none was opened.'
ADVICE = ' Open the PDF again and pin it, or choose Unpin.'


@pytest.fixture
def renamed_reader(far_reader):
    """The pinned file is gone. `show` adds a PDF to a later message; `folder` is the server's answer."""
    js, wait = far_reader
    js(r"""(() => {
      const source=OrreryConversationSource.Source.prototype,read=source.read,file='f'.repeat(24);
      Object.assign(pinFixture.event.references[0],{pdf_location:'a'.repeat(64),pdf_folder:'b'.repeat(64)});
      placed('5000',pinFixture.event);
      Object.assign(pinFixture,{later:[],missing:[],asked:[],contents:{},folder:{state:'none',contents:'%s'}});
      window.show=(n,label,contents,folder='b')=>{
        const id=String(n).repeat(32);
        const event={id:'shown-'+n,ts:'2026-12-23T02:00:00Z',kind:'text',role:'assistant',text:'Shown '+n,
          cursor_after:file+':'+(6000+n),references:[{id,label,kind:'file',pdf_pin_key:String(n).repeat(64),
            pdf_location:String(n).repeat(64),pdf_folder:folder.repeat(64)}]};
        pinFixture.later.push(event);placed(String(6000+n),event);pinFixture.contents[id]=contents;
      };
      source.read=async function(agent,options={}){
        if(options.limit!==200)return read.call(this,agent,options);
        pinFixture.queries.push([options.before,200]);
        return {ok:true,agent,mode:'cursor',before:file+':'+(pinFixture.far?800000-pinFixture.queries.length:4000),after:file+':900000',has_older:true,
          events:structuredClone([pinFixture.event,...pinFixture.later])};
      };
      source.reference=async id=>{
        if(pinFixture.missing.includes(id))
          throw Object.assign(new Error('This file could not be opened.'),{code:'preview_unavailable'});
        pinFixture.opened.push(id);
        return {ok:true,kind:'pdf',mime:'application/pdf',label:'paper.pdf',media:'m'.repeat(32),
          pdf_contents:pinFixture.contents[id]};
      };
      source.pinnedPdf=async(...args)=>{pinFixture.asked.push(args[0]);return {ok:true,...pinFixture.folder};};
    })()""" % CONTENTS)
    reopen(js, wait)
    pin(js, wait)
    assert js(STORED)[0][1].endswith('.' + 'c'*64 + '.5000')
    js("pinFixture.missing.push('p'.repeat(32))")
    return js, wait


def test_a_renamed_pdf_the_conversation_showed_becomes_the_pin(renamed_reader):
    js, wait = renamed_reader
    # The folder search finds the same file: still a single PDF.
    js(f"show(3,'[A] - Final.pdf','{CONTENTS}');show(4,'other.pdf','{'7'*64}');"
       "Object.assign(pinFixture.folder,{state:'found',ref:'z'.repeat(32),label:'[A] - Final.pdf',location:'3'.repeat(64)})")
    grow(js, wait)
    js(OPEN)
    wait("Boolean(document.querySelector('.conversation-preview iframe'))")
    wait(STATUS + "!==''")
    assert js(STATUS) == 'The pinned PDF is now named [A] - Final.pdf. The pin was updated.'
    assert js('pinFixture.opened').pop() == '3'*32 and js(CHOICES) == []
    stored, = js(STORED)
    assert stored[1].split('.')[1:] == ['3'*64, '6003']
    assert 'Final' not in json.dumps(stored)
    wait(PIN + "?.getAttribute('aria-pressed')==='true'")
    # The next click goes straight to the new file.
    grow(js, wait)
    js(OPEN)
    wait("Boolean(document.querySelector('.conversation-preview iframe'))")
    assert set(js('pinFixture.opened')) == {'3'*32}
    assert js('pinFixture.queries') == [['f'*24 + ':6003', 1]]


def test_a_renamed_pdf_only_the_folder_has_opens_and_keeps_the_pin(renamed_reader):
    js, wait = renamed_reader
    js("Object.assign(pinFixture.folder,{state:'found',ref:'z'.repeat(32),label:'[A] - Final.pdf',location:'9'.repeat(64)})")
    before = js(STORED)
    grow(js, wait)
    js(OPEN)
    wait("Boolean(document.querySelector('.conversation-preview iframe'))")
    wait(STATUS + "!==''")
    assert js(STATUS) == 'The pinned PDF is now named [A] - Final.pdf.'
    assert js('pinFixture.asked') == ['p'*32]
    assert js('pinFixture.opened') == ['z'*32] and js(STORED) == before
    assert js("document.querySelector('.conversation-preview .conversation-preview-title').textContent") == '[A] - Final.pdf'
    wait(PIN + "?.getAttribute('aria-pressed')==='true'")
    js(PIN + '.click()')
    wait(ROW + '.hidden')
    assert js(STORED) == []


def test_a_rebuilt_pdf_is_never_opened_without_a_choice(renamed_reader):
    js, wait = renamed_reader
    js(f"show(3,'[A] - Final.pdf','{'9'*64}');show(4,'elsewhere.pdf','{'8'*64}','c');"
       f"show(5,'gone.pdf','');pinFixture.missing.push('5'.repeat(32))")
    before = js(STORED)
    grow(js, wait)
    js(OPEN)
    wait(CHOICES + '.length>0')
    # Only a PDF from the same folder that still opens is offered.
    assert js(CHOICES) == ['[A] - Final.pdf']
    assert js(STATUS) == MOVED + NONE_SAME + ' Choose the PDF to pin instead, from those this conversation showed:'
    assert js("document.querySelector('.conversation-preview').hidden") and js(STORED) == before
    js(ROW + ".querySelector('.conversation-pdf-pin-choices button').click()")
    wait("Boolean(document.querySelector('.conversation-preview iframe'))")
    wait(STATUS + "==='PDF pinned.'")
    assert js(STORED)[0][1].split('.')[1] == '3'*64 and js(CHOICES) == []


def test_two_copies_of_the_pinned_pdf_are_a_choice(renamed_reader):
    js, wait = renamed_reader
    js(f"show(3,'one.pdf','{CONTENTS}');show(4,'two.pdf','{CONTENTS}');show(5,'third.pdf','{'7'*64}')")
    before = js(STORED)
    grow(js, wait)
    js(OPEN)
    wait(CHOICES + '.length>0')
    assert js(CHOICES) == ['two.pdf', 'one.pdf'] and js(STORED) == before
    assert js(STATUS).startswith(MOVED + SEVERAL)
    assert js("document.querySelector('.conversation-preview').hidden")
    js(ROW + ".querySelector('[data-pin-remove]').click()")
    wait(ROW + '.hidden')
    assert js(CHOICES) == [] and js(STORED) == []


@pytest.mark.parametrize('folder', ["{state:'several'}",
                                    "{state:'found',ref:'z'.repeat(32),label:'copy.pdf',location:'9'.repeat(64)}"],
                         ids=['two-in-the-folder', 'one-shown-one-in-the-folder'])
def test_a_copy_the_conversation_never_showed_is_not_named(renamed_reader, folder):
    js, wait = renamed_reader
    js(f"show(3,'shown.pdf','{CONTENTS}');Object.assign(pinFixture.folder,{folder})")
    grow(js, wait)
    js(OPEN)
    wait(CHOICES + '.length>0')
    assert js(CHOICES) == ['shown.pdf'] and js(STATUS).startswith(MOVED + SEVERAL)
    assert js("document.querySelector('.conversation-preview').hidden")
    assert 'copy.pdf' not in js("document.querySelector('.conversation-panel').textContent")


@pytest.mark.parametrize('case', ['folder', 'conversation'])
def test_one_match_is_only_a_choice_when_a_search_stopped_early(renamed_reader, case):
    js, wait = renamed_reader
    # Another copy may be in the part that was not searched.
    js(f"show(3,'shown.pdf','{CONTENTS}','{'b' if case == 'folder' else 'c'}');" +
       ("pinFixture.folder.state='limit'" if case == 'folder' else 'pinFixture.far=true'))
    before = js(STORED)
    grow(js, wait)
    js(OPEN)
    wait(STATUS + "!==''")
    assert js(STATUS).startswith(MOVED) and js(CHOICES) == ['shown.pdf'] and js(STORED) == before
    assert js("document.querySelector('.conversation-preview').hidden")
    js(ROW + ".querySelector('.conversation-pdf-pin-choices button').click()")
    wait(STATUS + "==='PDF pinned.'")
    assert js(STORED)[0][1].split('.')[1] == '3'*64


@pytest.mark.parametrize('case', ['changed', 'limit', 'old-pin'])
def test_nothing_is_opened_when_the_pdf_cannot_be_recognized(renamed_reader, case):
    js, wait = renamed_reader
    if case == 'limit':
        js("pinFixture.folder.state='limit'")
    if case == 'old-pin':
        # The server has not opened this PDF since it began to keep contents: advice only, no choices.
        js(f"pinFixture.folder={{state:'unknown',contents:''}};show(3,'[A] - Final.pdf','{CONTENTS}')")
    before = js(STORED)
    grow(js, wait)
    js(OPEN)
    wait(STATUS + "!==''")
    assert js(STATUS) == MOVED + (NONE_SAME if case == 'changed' else '') + ADVICE
    assert js("document.querySelector('.conversation-preview').hidden")
    assert js('pinFixture.opened') == [] and js(STORED) == before
    assert js('pinFixture.asked') == ['p'*32] and js(CHOICES) == []
