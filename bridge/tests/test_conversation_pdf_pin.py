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
    assert js('pinFixture.opened') == ['p'*32]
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
    wait('pinFixture.opened.length===1')
    assert js('pinFixture.opened') == ['q'*32]

    # The same name in the same message, but a different file.
    js("pinFixture.event.references[0].pdf_pin_key='d'.repeat(64)")
    reopen(js, wait)
    wait('!' + ROW + '.hidden')
    js('pinFixture.opened.length=0;' + ROW + ".querySelector('[data-pin-open]').click()")
    wait(ROW + ".querySelector('[role=status]').textContent.startsWith('Original PDF link is unavailable here.')")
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
