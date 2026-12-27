"""Sending never moves a Reader that is showing earlier messages."""
import json
import time

import pytest
from test_conversation_submissions import cockpit,prepare
from test_conversation_review_regressions import wait_reading_layout

GAP="(readerScroll.scrollHeight-readerScroll.clientHeight-readerScroll.scrollTop)"
SENT="Generated prompt sent while reading."


def fill(cockpit,split=False):
    js,wait,client=prepare(cockpit,split=split)
    rows=[dict(id='row'+str(i),role='assistant',kind='text',text='Generated readable paragraph '+str(i)+'.\nA second line with more words to read.') for i in range(60)]
    js("conversationView.close();window.rows="+json.dumps(rows)+""";window.reads=0;
      OrreryConversationSource.Source.prototype.read=async()=>{reads++;return {mode:'cursor',events:rows,after:'tail'+rows.length}};
      conversationView.open()""")
    wait("reader.querySelector('[data-event-id=row59]')!==null")
    wait_reading_layout(js)
    js("window.readerScroll=reader.querySelector('.conversation-scroll')")
    wait(GAP+'<2')
    return js,wait,client


def watch(js,row='row30',offset=32):
    """Read at one row, then record where that row is in every frame."""
    js("""{readerScroll.dispatchEvent(new WheelEvent('wheel'));
      window.keptRow=reader.querySelector('[data-event-id="""+row+"""] .conversation-text');
      window.keptTop=()=>keptRow.getBoundingClientRect().top-readerScroll.getBoundingClientRect().top;
      readerScroll.scrollTop+=keptTop()-("""+str(offset)+""");readerScroll.dispatchEvent(new Event('scroll'));
      window.startTop=keptTop();window.moved=0;
      const step=()=>{moved=Math.max(moved,Math.abs(keptTop()-startTop));requestAnimationFrame(step)};step();}""")
    time.sleep(.1)
    assert js(GAP+'>45')


def send(js,wait,text=SENT):
    js('promptInput.value='+json.dumps(text)+';sendPrompt()')
    wait('receipts.length===1')


def settle(js):
    time.sleep(.7)
    wait_reading_layout(js)


@pytest.mark.parametrize('quoted',[False,True])
@pytest.mark.parametrize('split',[False,True])
def test_send_and_later_records_keep_earlier_messages_still(cockpit,split,quoted):
    js,wait,client=fill(cockpit,split)
    watch(js)
    if quoted:
        js("""readerReply.add({agent:'ReviewFixture',role:'assistant',eventId:'row30',text:'Generated readable paragraph 30.',
          ts:'2026-11-24T01:00:00Z',isCurrent:()=>true})""")
        settle(js)
    before=js('reads')
    send(js,wait)
    wait('reads>'+str(before))
    settle(js)
    assert js('moved')<1
    # The send stays visible as sent: the notice, the bubble and the way down.
    assert js("reader.querySelectorAll('.conversation-submission').length")==1
    assert js("!reader.querySelector('.conversation-bottom').hidden")
    js("""rows.push({id:'sent',role:'user',kind:'text',text:receipts[0].text,ts:new Date(clock+1000).toISOString()},
      {id:'reply',role:'assistant',kind:'text',text:'Generated reply.\\n'.repeat(30),ts:new Date(clock+2000).toISOString()});
      conversationView.refresh()""")
    wait("reader.querySelector('[data-event-id=reply]')!==null")
    settle(js)
    assert js("reader.querySelectorAll('.conversation-submission').length")==0
    assert js('moved')<1
    assert 'new messages' in js("reader.querySelector('.conversation-latest').title")
    js("reader.querySelector('.conversation-latest').click()")
    settle(js)
    assert js(GAP+'<2')


def test_send_at_the_bottom_keeps_following(cockpit):
    js,wait,client=fill(cockpit)
    send(js,wait)
    settle(js)
    assert js(GAP+'<2')
    js("rows.push({id:'later',role:'assistant',kind:'text',text:'Generated reply.'});conversationView.refresh()")
    wait("reader.querySelector('[data-event-id=later]')!==null")
    settle(js)
    assert js(GAP+'<2')


def test_shrinking_composer_after_a_long_send_keeps_the_place(cockpit):
    js,wait,client=fill(cockpit)
    js("promptInput.value='Generated line\\n'.repeat(12);promptInput.dispatchEvent(new InputEvent('input',{bubbles:true}))")
    settle(js)
    tall=js('promptInput.offsetHeight')
    watch(js,'row59',js('readerScroll.clientHeight')-20)
    js('sendPrompt()')
    wait('receipts.length===1')
    settle(js)
    assert js('promptInput.offsetHeight')<tall
    assert js('Math.abs(keptTop()-startTop)')<1


def test_scrolling_up_before_the_read_ends_is_not_undone(cockpit):
    js,wait,client=fill(cockpit)
    js("""OrreryConversationSource.Source.prototype.read=()=>{reads++;return new Promise(resolve=>{
        window.finishRead=()=>resolve({mode:'cursor',events:rows,after:'tail'+rows.length})})};
      window.before=reads;void conversationView.refresh()""")
    wait('reads>before')
    send(js,wait)
    watch(js)
    time.sleep(.4)
    js('finishRead()')
    settle(js)
    assert js('moved')<1


@pytest.mark.parametrize('outcome',['several recipients','failed'])
def test_other_send_outcomes_keep_the_place(cockpit,outcome):
    js,wait,client=fill(cockpit)
    watch(js)
    js("""window.notice=(type,more)=>document.dispatchEvent(new CustomEvent('oc:prompt-'+type,{detail:{
        attemptId:'generated-attempt',name:'ReviewFixture',text:'Generated prompt.',...more}}));
      notice('sending',{startedAt:clock})""")
    settle(js)
    before=js('reads')
    if outcome=='failed':js("notice('send-cancelled')")
    else:
        js("notice('submitted',{id:'generated-send',submittedAt:clock,broadcastCount:3})")
        wait('reads>'+str(before))
    settle(js)
    assert js("reader.querySelectorAll('.conversation-submission').length")==(outcome!='failed')
    assert js('moved')<1


@pytest.mark.parametrize('recorded',[True,False])
def test_send_while_updates_are_paused_never_looks_unsent(cockpit,recorded):
    js,wait,client=prepare(cockpit)
    # 180 long rows fill the retained window, so the next read pauses updates.
    js("""conversationView.close();window.reads=0;window.extra=[];
      window.page=n=>Array.from({length:180},(_,i)=>({id:'p'+n+'-'+i,role:'assistant',kind:'text',text:'Generated text. '.repeat(750),
        cursor_before:'file:'+(n*1000+i),cursor_after:'file:'+(n*1000+i+1)}));
      OrreryConversationSource.Source.prototype.read=async()=>{const n=++reads;return {mode:'cursor',events:[...page(n),...extra],after:'file:'+(n*1000+180),has_older:true}};
      conversationView.open()""")
    wait("reader.querySelector('[data-event-id=p1-179]')!==null")
    wait_reading_layout(js)
    js("""window.readerScroll=reader.querySelector('.conversation-scroll');
      window.toEnd=gap=>{readerScroll.dispatchEvent(new WheelEvent('wheel'));
        readerScroll.scrollTop=readerScroll.scrollHeight-readerScroll.clientHeight-gap;readerScroll.dispatchEvent(new Event('scroll'))};
      toEnd(3000);conversationView.refresh()""")
    wait("reader.querySelector('.conversation-latest').title.includes('resume')")
    js("window.kept=readerScroll.scrollTop")
    send(js,wait)
    settle(js)
    assert js('Math.abs(readerScroll.scrollTop-kept)')<1
    if recorded:js("extra=[{id:'sent',role:'user',kind:'text',text:receipts[0].text,ts:new Date(clock+1000).toISOString()}]")
    # Near the end of the paused window the bubble is on screen.
    js('toEnd(60);clock+=60001;receiptTimers.forEach(f=>f())')
    settle(js)
    bubble=js("""(()=>{const row=reader.querySelector('.conversation-submission');
      return {text:row.querySelector('.conversation-byline').textContent,
        shown:row.getBoundingClientRect().top<readerScroll.getBoundingClientRect().bottom}})()""")
    assert bubble['shown'] and 'Sent' in bubble['text'] and 'Not recorded' not in bubble['text'],bubble
    # Scrolling to the end by hand reads again, as Latest does.
    before=js('reads')
    js('toEnd(0)')
    wait('reads>'+str(before))
    settle(js)
    if recorded:
        assert js("reader.querySelectorAll('.conversation-submission').length")==0
        assert js("reader.querySelector('[data-event-id=sent]')!==null")
    else:
        assert js("reader.querySelector('.conversation-submission').dataset.state")=='late'
