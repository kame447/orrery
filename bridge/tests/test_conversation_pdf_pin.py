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


@pytest.mark.parametrize('link', ['refused', 'absent'])
def test_a_pinned_pdf_that_was_renamed_says_so_without_searching(far_reader, link):
    js, wait = far_reader
    pin(js, wait)
    js('conversationView.close()')
    js("delete pinFixture.record['5000'].references" if link == 'absent' else
       "OrreryConversationSource.Source.prototype.reference=async()=>{"
       "throw Object.assign(new Error('This file could not be opened.'),{code:'preview_unavailable'})}")
    grow(js, wait)
    js(OPEN)
    wait(STATUS + "!==''")
    assert js(STATUS) == ('The pinned PDF could not be opened. It may have been moved, renamed or deleted. '
                          'Open the PDF again and pin it, or choose Unpin.')
    assert js("document.querySelector('.conversation-preview').hidden")
    assert js('pinFixture.opened') == [] and js('pinFixture.queries.length') == 1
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
