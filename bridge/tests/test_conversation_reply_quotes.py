"""Quoting several messages in one reply: staging, the sent text, matching and the Reader."""
import json
from pathlib import Path
import subprocess

import pytest

from test_conversation_inline_images import message, prepare
from test_conversation_review_regressions import cockpit
from test_voice_fold import VOICE_STUBS

BRIDGE = Path(__file__).resolve().parents[1]
FIRST, SECOND, THIRD = 'The cache grows with open files.', 'The first read takes 200 ms.', 'Two windows are not covered.'
AT = '2026-11-01T04:00:00Z'
SENT = (f'Reference: ReviewFixture · assistant · {AT}\nRecorded message: one\n> {FIRST}\n\n'
        'Comment on quote 1:\nHow much per file?\n\n'
        f'Reference: ReviewFixture · assistant · {AT}\nRecorded message: one\n> {SECOND}\n\n'
        f'Reference: ReviewFixture · assistant · {AT}\nRecorded message: two\n> {THIRD}\n\n'
        'Comment on quote 3:\nAdd this case.\n\nMessage:\nGo ahead.')


def run_node(script):
    source = 'const window={};\n' + (BRIDGE / 'conversation_reply.js').read_text()
    result = subprocess.run(['node', '-e', "const assert=require('node:assert/strict');\n" + source
                             + '\nconst sent=' + json.dumps(SENT) + ',R=window.OrreryConversationReply;\n' + script],
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr


def test_sent_text_reads_back_and_matches_its_record():
    run_node(r"""
    const {quotes,message}=R.sections(sent);
    assert.deepEqual(quotes.map(q=>[q.id,q.note]),[['one','How much per file?'],['one',''],['two','Add this case.']]);
    assert.equal(message,'Go ahead.');
    // Antigravity rewrites header times, and a record may use other line ends.
    assert.ok(R.matches(sent,sent.replaceAll('T04:','T09:').replaceAll('\n','\r\n')));
    for(const [from,to] of [['Go ahead.','Stop.'],['How much per file?','Why?'],['takes 200 ms','takes 300 ms'],
      ['message: two','message: three'],['Comment on quote 3:\nAdd this case.\n\n','']])
      assert.ok(!R.matches(sent,sent.replace(from,to)),from);
    // An older Reader sees the first quote as a card and the rest as the reply.
    assert.equal(R.parse(sent).id,'one');
    assert.ok(R.parse(sent).reply.includes('Two windows are not covered.'));
    """)


def test_one_quote_with_a_pasted_reference_stays_one_quote():
    run_node(r"""
    const block='Reference: Fixture · assistant\nRecorded message: one\n> Quoted\n\n';
    assert.equal(R.sections(block+'Plain reply'),null);
    assert.equal(R.sections(block+block+'Pasted above'),null);
    assert.equal(R.sections(block+'Message:\nPlain reply'),null);
    assert.ok(R.matches(block+'Plain reply',block+'Plain reply'));
    """)


@pytest.fixture
def reader(cockpit):
    js, wait, client = prepare(cockpit, [message('one', FIRST + '\n\n' + SECOND), message('two', THIRD)])

    def quote(event, text):
        # A real drag: the composer has the focus after the first quote.
        x, y, end_x, _ = js("""(()=>{const walk=document.createTreeWalker(
            document.querySelector('[data-event-id=%s] .conversation-text'),NodeFilter.SHOW_TEXT);
          let node;while(node=walk.nextNode()){const at=node.textContent.indexOf(%s);if(at<0)continue;
            const range=document.createRange();range.setStart(node,at);range.setEnd(node,at+%d);
            const box=range.getBoundingClientRect(),y=box.top+box.height/2;return [box.left+1,y,box.right-1,y];}
          throw Error('passage not found');})()""" % (event, json.dumps(text), len(text)))
        def mouse(kind, x, buttons):
            client.call('Input.dispatchMouseEvent', type=kind, x=x, y=y, button='left', buttons=buttons, clickCount=1)
        mouse('mousePressed', x, 1)
        for step in range(1, 9):
            mouse('mouseMoved', x + (end_x - x) * step / 8, 1)
        mouse('mouseReleased', end_x, 0)
        wait("!document.querySelector('.conversation-selection-reply').hidden")
        assert js('getSelection().toString()') == text
        js("document.querySelector('.conversation-selection-reply').click()")

    return js, wait, quote


NOTES = "[...document.querySelectorAll('.conversation-reply-note')]"


def comment(js, index, text):
    js(f"(()=>{{const box={NOTES}[{index}].querySelector('textarea');box.value={json.dumps(text)};"
       "box.dispatchEvent(new Event('input',{bubbles:true}))})()")


def stage_three(js, wait, quote):
    quote('one', FIRST)
    assert js(NOTES + '.length') == 0   # one quote keeps today's card, without a comment box
    quote('one', SECOND)
    quote('two', THIRD)
    assert js(NOTES + ".map(n=>n.querySelector('blockquote').textContent)") == [FIRST, SECOND, THIRD]
    comment(js, 0, 'How much per file?')
    comment(js, 2, 'Add this case.')


def test_quotes_stack_and_leave_in_one_send(reader):
    js, wait, quote = reader
    stage_three(js, wait, quote)
    js("packets.length=0;promptInput.value='Go ahead.';sendPrompt()")
    wait("packets.some(p=>p.type==='submit-prompt')")
    assert js("packets.filter(p=>p.type==='submit-prompt').map(p=>p.data)") == [SENT]
    wait("!readerReply.hasReference&&promptInput.value===''")
    # The bubble shown before the record arrives already has every quote.
    wait("document.querySelectorAll('.conversation-submission .conversation-reference-link').length===3")
    assert js("[...document.querySelectorAll('.conversation-submission .conversation-reference-note')].map(n=>n.textContent)") == [
        'How much per file?', 'Add this case.']
    assert js("document.querySelector('.conversation-submission .conversation-submission-text').textContent") == 'Go ahead.'


def test_a_refused_send_keeps_every_quote_and_comment(reader):
    js, wait, quote = reader
    stage_three(js, wait, quote)
    js("""window.refusals=0;send=p=>{if(p.type==='submit-prompt')queueMicrotask(()=>{refusals++;
      handle({type:'input-ack',paneId:p.paneId,id:p.inputAck,status:'refused'});});return true};
      promptInput.value='Go ahead.';sendPrompt()""")
    wait('refusals===1&&!promptBusy')
    assert js("readerReply.compose(promptInput.value)") == SENT
    assert js(NOTES + '.length') == 3


def test_removing_quotes_returns_to_the_single_card_and_text(reader):
    js, wait, quote = reader
    quote('one', FIRST)
    quote('two', THIRD)
    js(NOTES + "[0].querySelector('.conversation-reply-remove').click()")
    assert js(NOTES + '.length') == 0
    assert js("document.querySelector('.conversation-reply-quote').textContent") == THIRD
    assert js("readerReply.compose('Yes')") == (
        f'Reference: ReviewFixture · assistant · {AT}\nRecorded message: two\n> {THIRD}\n\nYes')
    # A comment already written is not thrown away with the other quote.
    quote('one', FIRST)
    comment(js, 0, 'Keep this.')
    js(NOTES + "[1].querySelector('.conversation-reply-remove').click()")
    assert js(NOTES + ".map(n=>n.querySelector('textarea').value)") == ['Keep this.']
    js(NOTES + "[0].querySelector('.conversation-reply-remove').click()")
    assert not js('readerReply.hasReference')


def test_limits_and_duplicates_keep_the_existing_quotes(reader):
    js, wait, quote = reader
    add = ("readerReply.add({agent:'ReviewFixture',eventId:'one',role:'assistant',ts:'',kind:%s,"
           "text:%s,isCurrent:()=>true},()=>{})")
    quote('one', FIRST)
    assert not js(add % ("'text'", json.dumps(FIRST)))
    assert not js(add % ("'text'", "'x'.repeat(8192)"))
    # Nothing is cut silently: the person is told and the first quote is whole.
    assert 'exceed 8,192 characters' in js('toastEl.textContent')
    assert js("document.querySelector('.conversation-reply-quote').textContent") == FIRST
    for index in range(7):
        assert js(add % ("'text'", json.dumps(f'Passage {index}')))
    assert not js(add % ("'text'", "'One too many'"))
    assert not js(add % ("'file'", "'report.md'"))
    assert js(NOTES + '.length') == 8


SUBMITS = "packets.filter(p=>p.type==='submit-prompt').map(p=>[p.paneId,p.data])"


def add_other_agent(js):
    js("currentAgents.push({name:'OtherFixture',running:true,program:'codex'});"
       "createPane('OtherFixture',{paneId:'%902',windowId:'@902',width:80,height:20});setActive('%901')")


def test_an_unknown_result_does_not_send_the_quotes_twice(reader):
    js, wait, quote = reader
    stage_three(js, wait, quote)
    js("""packets.length=0;send=p=>{packets.push(p);if(p.type==='submit-prompt')queueMicrotask(()=>
      handle({type:'input-ack',paneId:p.paneId,id:p.inputAck,status:'unknown'}));return true};
      promptInput.value='Go ahead.';sendPrompt()""")
    wait('Boolean(unconfirmedSend)&&!promptBusy')
    # Sending by reflex is stopped, and the draft with its quotes stays.
    js('sendPrompt()')
    js('new Promise(resolve=>setTimeout(resolve,200))')
    assert js(SUBMITS) == [['%901', SENT]]
    assert js("readerReply.compose(promptInput.value)") == SENT
    # Back to draft sends nothing; the person's next ordinary Send does, once.
    js('promptUnconfirmedAgain.click()')
    js('new Promise(resolve=>setTimeout(resolve,200))')
    assert js(SUBMITS) == [['%901', SENT]] and js(NOTES + '.length') == 3
    js('sendPrompt()')
    wait(SUBMITS + '.length===2&&!promptBusy')
    assert js(SUBMITS + '[1]') == ['%901', SENT]


def test_quotes_go_only_to_the_selected_recipient(reader):
    js, wait, quote = reader
    add_other_agent(js)
    stage_three(js, wait, quote)
    js("setActive('%902');packets.length=0;promptInput.value='Go ahead.';sendPrompt()")
    wait(SUBMITS + ".length===1&&!promptBusy")
    # As with one quote, the text names who was quoted, not who receives it.
    assert js(SUBMITS) == [['%902', SENT]]
    wait('!readerReply.hasReference')
    js("setActive('%901');promptInput.value='Next.';sendPrompt()")
    wait(SUBMITS + ".length===2")
    assert js(SUBMITS + '[1]') == ['%901', 'Next.']


def test_switching_agents_during_a_send_does_not_redirect_the_quotes(reader):
    js, wait, quote = reader
    add_other_agent(js)
    stage_three(js, wait, quote)
    js("""packets.length=0;send=p=>{packets.push(p);if(p.type==='submit-prompt')window.answer=()=>
      handle({type:'input-ack',paneId:p.paneId,id:p.inputAck,status:'accepted'});return true};
      promptInput.value='Go ahead.';void sendPrompt()""")
    wait("typeof answer==='function'")
    assert js('[promptBusy,composerAcks.size]') == [True, 1]   # still waiting for the answer
    js("setActive('%902');answer()")
    wait('!promptBusy')
    assert js(SUBMITS) == [['%901', SENT]]


def test_a_replaced_recipient_of_the_same_name_does_not_get_the_quotes(reader):
    js, wait, quote = reader
    add_other_agent(js)
    js("Object.assign(currentAgents[1],{created:1,mail_instance_id:'m',mail_agent_id:7})")
    stage_three(js, wait, quote)
    js("""promptRecipients.set(['OtherFixture']);promptInput.value='Go ahead.';packets.length=0;
      currentAgents=currentAgents.map(a=>a.name==='OtherFixture'?{...a,created:2,mail_agent_id:8}:a);sendPrompt()""")
    wait('!promptBusy')
    assert js(SUBMITS) == []
    assert js("readerReply.compose(promptInput.value)") == SENT


@pytest.mark.parametrize('changed', [False, True])
def test_several_recipients_check_each_quoted_agent_among_them(reader, changed):
    js, wait, quote = reader
    add_other_agent(js)
    quote('one', FIRST)
    assert js("window.otherCurrent=true;readerReply.add({agent:'OtherFixture',eventId:'far',role:'assistant',ts:'',kind:'text',"
              "text:'From the other agent.',isCurrent:()=>otherCurrent},()=>{})")
    # The second quote's conversation changes, not the one that is open.
    js(f"otherCurrent={json.dumps(not changed)};promptRecipients.set(['ReviewFixture','OtherFixture']);"
       "packets.length=0;promptInput.value='Compare these.';sendPrompt()")
    wait('!promptBusy')
    assert js(SUBMITS + '.map(p=>p[0])') == ([] if changed else ['%901', '%902'])
    assert js(NOTES + '.length') == (2 if changed else 0)


def test_a_changed_conversation_stops_the_send_and_keeps_the_quotes(reader):
    js, wait, quote = reader
    stage_three(js, wait, quote)
    js("packets.length=0;promptInput.value='Go ahead.';currentAgents[0].history_session_id='new';sendPrompt()")
    assert js(SUBMITS) == []
    assert js("readerReply.compose(promptInput.value)") == SENT


def test_voice_text_is_sent_with_the_quotes(reader):
    js, wait, quote = reader
    stage_three(js, wait, quote)
    js(VOICE_STUBS + "document.getElementById('voiceStart').click()")
    wait("typeof finishStartup==='function'")
    js('finishStartup()')
    wait("voiceStatus.textContent==='Listening'")
    js("emit({generation:0,text:'Go ahead.'})")
    wait("promptInput.value==='Go ahead.'")
    assert js(NOTES + '.length') == 3
    js('packets.length=0;sendPrompt()')
    wait(SUBMITS + '.length===1')
    assert js(SUBMITS) == [['%901', SENT]]
    wait('!readerReply.hasReference')


def test_quotes_of_two_agents_can_go_to_either(reader):
    js, wait, quote = reader
    add_other_agent(js)
    quote('one', FIRST)
    assert js("readerReply.add({agent:'OtherFixture',eventId:'far',role:'assistant',ts:'',kind:'text',"
              "text:'From the other agent.',isCurrent:()=>false},()=>{})") is False   # must be current when quoted
    assert js("window.otherCurrent=true;readerReply.add({agent:'OtherFixture',eventId:'far',role:'assistant',ts:'',kind:'text',"
              "text:'From the other agent.',isCurrent:()=>otherCurrent},()=>{})")
    js("otherCurrent=false;packets.length=0;promptInput.value='Compare these.';sendPrompt()")
    wait("packets.some(p=>p.type==='submit-prompt')")
    sent = js("packets.filter(p=>p.type==='submit-prompt')")
    assert [p['paneId'] for p in sent] == ['%901']
    assert '> ' + FIRST in sent[0]['data'] and '> From the other agent.' in sent[0]['data']


def test_the_record_shows_each_quote_with_its_comment(cockpit):
    js, wait, _ = prepare(cockpit, [message('one', FIRST + '\n\n' + SECOND), message('two', THIRD),
                                    {**message('reply', SENT), 'role': 'user'}])
    row = "document.querySelector('[data-event-id=reply]')"
    assert js(f"[...{row}.querySelectorAll('.conversation-reference-link,.conversation-reference-note,.conversation-reference-body')]"
              ".map(n=>[n.tagName,n.querySelector('.conversation-reference-quote')?.textContent||n.textContent.trim()])") == [
        ['BUTTON', FIRST], ['DIV', 'How much per file?'], ['BUTTON', SECOND], ['BUTTON', THIRD],
        ['DIV', 'Add this case.'], ['DIV', 'Go ahead.']]
    # A quote without a comment stands apart from the next quote and its comment.
    gaps = js(f"(()=>{{const [,b,c]={row}.querySelectorAll('.conversation-reference-link');"
              f"const note={row}.querySelectorAll('.conversation-reference-note')[1];"
              "const r=n=>n.getBoundingClientRect();return [r(c).top-r(b).bottom,r(note).top-r(c).bottom]})()")
    assert gaps[0] > gaps[1] + 15
    js(f"{row}.querySelectorAll('.conversation-reference-link')[2].click()")
    wait("document.querySelector('[data-event-id=two]').classList.contains('conversation-reference-target')")
