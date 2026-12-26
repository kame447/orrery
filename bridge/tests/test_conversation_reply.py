"""Select a real Reader passage, stage it, and use the guarded original composer."""
import base64
import json
import os
from pathlib import Path
import subprocess

import pytest

from selecting import ADD, BOX, PRESS, RELEASE, add_quote
from test_conversation_review_regressions import cockpit, stable_roster
from test_conversation_inline_images import message, prepare, shown
from test_markdown_local_images import prepare as prepare_document

PASSAGE='Keep the original image pixels unchanged.'
DOCUMENT_PATH='/workspace/docs/rollout.md'
DOCUMENT_REPLY='Please verify | Reply: literally.'


def ready_document(cockpit,program='codex'):
    path=DOCUMENT_PATH
    markdown='# Rollout\n\n## Before switching\n\n'+PASSAGE
    result=dict(ok=True,kind='text',text=markdown,document='D'*32,document_path=path)
    js,wait,client=prepare_document(cockpit,f'[Rollout]({path})',{path:result},report=path)
    js('currentAgents[0].program='+json.dumps(program)+';conversationView.close();conversationView.open()')
    wait("Boolean(document.querySelector('.conversation-text a[data-local-path]'))")
    return js,wait,client


def select_document(js,wait):
    js("document.querySelector('.conversation-text a[data-local-path]').click()")
    wait("Boolean(document.querySelector('.conversation-preview-markdown p'))")
    js(PRESS+"""(()=>{const line=document.querySelector('.conversation-preview-markdown p');const range=document.createRange();
      range.selectNodeContents(line);getSelection().removeAllRanges();getSelection().addRange(range);})();"""+RELEASE)
    wait('Boolean('+BOX+')')


@pytest.mark.parametrize('program',['claude','codex','dsh','hermes','antigravity'])
@pytest.mark.parametrize('cockpit',['disabled'],indirect=True)
def test_document_selection_uses_the_existing_composer_and_target(cockpit,program):
    path=DOCUMENT_PATH
    js,wait,client=ready_document(cockpit,program)
    js('promptInput.value='+json.dumps(DOCUMENT_REPLY))
    select_document(js,wait)
    capture=os.environ.get('ORRERY_REPLY_SCREENSHOTS') if program=='codex' else None
    if capture:
        folder=Path(capture);folder.mkdir(parents=True,exist_ok=True)
        (folder/'document-desktop-selection.png').write_bytes(base64.b64decode(client.call('Page.captureScreenshot',format='png')['data']))
    add_quote(js,wait)
    wait("document.activeElement===promptInput && !document.querySelector('[aria-label=\"Selected file preview\"]').hidden")
    assert not js("packets.some(p=>p.type==='submit-prompt')")
    expected=f'Reference: ReviewFixture · document | File: "{path}" | Heading: "Before switching" | Quote: "{PASSAGE}" | Reply: {DOCUMENT_REPLY}'
    assert js('promptInput.value')==DOCUMENT_REPLY
    assert path in js("document.querySelector('.conversation-reply-label').textContent")
    assert js("document.querySelector('.conversation-reply-chip').textContent")=='1 · '+PASSAGE
    js("saveDraft()")
    assert js('localStorage.getItem(PROMPT_DRAFT_KEY)')==DOCUMENT_REPLY
    if capture:
        (folder/'document-desktop-draft.png').write_bytes(base64.b64decode(client.call('Page.captureScreenshot',format='png')['data']))
    if program=='codex':
        js("document.querySelector('.conversation-reply-remove').click()")
        assert js('promptInput.value')==DOCUMENT_REPLY
        assert js("document.querySelector('.conversation-reply-reference').hidden")
        select_document(js,wait)
        add_quote(js,wait)
    js('sendPrompt()')
    wait("packets.filter(p=>p.type==='submit-prompt').length===1")
    packet=js("packets.find(p=>p.type==='submit-prompt')")
    assert packet['paneId']=='%901'
    assert packet['data']==expected
    wait("!promptBusy&&document.querySelector('.conversation-reply-reference').hidden")
    sent="document.querySelector('.conversation-submission')"
    assert js(sent+".querySelector('.conversation-reference-name')?.textContent")=='rollout.md'
    assert js(sent+".querySelector('.conversation-reference-quote').textContent")==PASSAGE
    assert js(sent+".querySelector('.conversation-submission-text').textContent")==DOCUMENT_REPLY
    assert js('JSON.parse(localStorage.getItem(PROMPT_HISTORY_KEY)).at(-1)')==DOCUMENT_REPLY
    assert not js('Object.values(localStorage).some(value=>value.includes('+json.dumps(path)+'))')
    if program=='codex':
        js("createPane('OtherFixture',{paneId:'%902',windowId:'@902',width:80,height:20});setActive('%902');promptInput.focus()")
        client.call('Input.dispatchKeyEvent',type='keyDown',key='ArrowUp',code='ArrowUp',windowsVirtualKeyCode=38)
        client.call('Input.dispatchKeyEvent',type='keyUp',key='ArrowUp',code='ArrowUp',windowsVirtualKeyCode=38)
        assert js('promptInput.value')==DOCUMENT_REPLY
        js('sendPrompt()')
        wait("packets.filter(p=>p.type==='submit-prompt').length===2")
        packet=js("packets.filter(p=>p.type==='submit-prompt').at(-1)")
        assert packet['paneId']=='%902' and packet['data']==DOCUMENT_REPLY


# Install the synthetic path routes before the Reader captures its fetch function.
@pytest.mark.parametrize('cockpit',['disabled'],indirect=True)
def test_multiple_document_notes_send_one_guarded_reply(cockpit):
    js,wait,_=ready_document(cockpit)
    select_document(js,wait)
    add_quote(js,wait)
    assert js("!document.querySelector('[aria-label=\"Selected file preview\"]').hidden")
    assert js("promptSendBtn.disabled && !packets.some(p=>p.type==='submit-prompt')")
    js("""const comment=document.querySelector('.conversation-reply-note textarea');
      comment.value='Check the figure';comment.dispatchEvent(new Event('input',{bubbles:true}));""")
    js(PRESS+"""(()=>{const range=document.createRange(),line=document.querySelector('.conversation-preview-markdown p').firstChild;
      range.setStart(line,9);range.setEnd(line,17);getSelection().removeAllRanges();getSelection().addRange(range);})();"""+RELEASE)
    add_quote(js,wait)
    assert js("document.querySelectorAll('.conversation-reply-note').length===2 && promptSendBtn.disabled")
    js("document.querySelector('[aria-label=\"Remove document note 1\"]').click()")
    assert js("document.querySelector('.conversation-reply-note blockquote').textContent")=='original'
    assert not js("packets.some(p=>p.type==='submit-prompt')")
    js(PRESS+"""(()=>{const range=document.createRange(),line=document.querySelector('.conversation-preview-markdown p').firstChild;
      range.selectNodeContents(line);getSelection().removeAllRanges();getSelection().addRange(range);})();"""+RELEASE)
    add_quote(js,wait)
    js("""document.querySelectorAll('.conversation-reply-note textarea').forEach((input,i)=>{
        input.value=['Explain the wording','👋'.repeat(1100)][i];input.dispatchEvent(new Event('input',{bubbles:true}));
      });""")
    # Notes too long for one message become a text file, which only the Send button may share.
    assert 'one text file' in js("document.querySelector('.conversation-note-delivery').textContent")
    js("sendPrompt()")
    assert 'choose Send' in js('toastEl.textContent')
    assert js("document.querySelectorAll('.conversation-reply-note').length===2 && !packets.some(p=>p.type==='submit-prompt')")
    js("""const last=document.querySelectorAll('.conversation-reply-note textarea')[1];
      last.value='Check the full sentence';last.dispatchEvent(new Event('input',{bubbles:true}));promptSendBtn.click()""")
    wait("!promptBusy && packets.filter(p=>p.type==='submit-prompt').length===1")
    packet=js("packets.find(p=>p.type==='submit-prompt')")
    assert packet['paneId']=='%901'
    assert packet['data']==(
        f'Document notes: "ReviewFixture" | File: "{DOCUMENT_PATH}"'
        ' | Note 1: Heading: "Before switching" | Quote: "original" | Instruction: "Explain the wording"'
        f' | Note 2: Heading: "Before switching" | Quote: "{PASSAGE}" | Instruction: "Check the full sentence"'
    )
    assert js("document.querySelector('.conversation-reply-reference').hidden")


def test_document_reply_uses_one_send_and_checks_commands_after_formatting(cockpit):
    js,wait,client=ready_document(cockpit)
    select_document(js,wait)
    add_quote(js,wait)
    js("""window.documentUploads=[];const normalFetch=window.fetch;
      window.fetch=(url,options)=>{
        if(url!=='/telemetry/prompt-attachment')return normalFetch(url,options);
        documentUploads.push(JSON.parse(options.body));
        return Promise.resolve(Response.json({path:'./.orrery-input-files/'+'a'.repeat(32)+'.txt'}));
      };
      promptFiles.addPaths(['/fixture/notes.txt']);promptInput.value='x'.repeat(4096);sendPrompt()""")
    assert js("documentUploads.length===0 && !packets.some(p=>p.type==='submit-prompt')")
    assert 'do not fit' in js('toastEl.textContent')
    js("promptInput.value='/fixture-verify';promptInput.focus();const end=promptInput.value.length;promptInput.setSelectionRange(end,end);promptInput.dispatchEvent(new Event('input'))")
    assert js('slashQuery()===null')
    for kind,repeat in [('keyDown',False),('keyDown',True),('keyUp',False)]:
        client.call('Input.dispatchKeyEvent',type=kind,key='Enter',code='Enter',windowsVirtualKeyCode=13,autoRepeat=repeat)
    wait("!promptBusy && packets.filter(p=>p.type==='submit-prompt').length===1")
    assert js('sendGuard.hidden && documentUploads.length===1')
    assert js("packets.find(p=>p.type==='submit-prompt').data") == (
        f'Reference: ReviewFixture · document | File: "{DOCUMENT_PATH}" | Heading: "Before switching"'
        f' | Quote: "{PASSAGE}" | Reply: /fixture-verify\n\n./.orrery-input-files/'+'a'*32+'.txt'
    )
    js("promptInput.value='/fixture-verify';sendPrompt()")
    assert js("!sendGuard.hidden && sendGuardMsg.textContent.includes('No matching Codex command')")
    assert js("packets.filter(p=>p.type==='submit-prompt').length===1")


def test_document_quote_escapes_controls_and_shortens_to_the_shared_input_budget():
    bridge=Path(__file__).resolve().parents[1]
    result=json.loads(subprocess.check_output(['node','-e',r'''
      require(process.argv[1]);
      const doc=OrreryConversationDocument;
      require(process.argv[2]);
      const assert=require('node:assert/strict');
      const heading='Review | Reply: title';
      const reply='Preserve | Reply: the draft [file: "/repo/attached.png"]';
      const value={agent:'Fixture',path:'/repo/File.md',heading,text:'First line.\n'+'👋\u2028'.repeat(4000)};
      const quote=doc.formatQuote(value,reply);
      assert.deepEqual(quote,OrreryDocumentQuote.formatQuote(value,reply));
      assert.equal(OrreryDocumentQuote.formatQuote({...value,text:' \t '},reply),null);
      const oversize=doc.formatQuote({...value,path:'/'+ 'x'.repeat(4050)},reply);
      console.log(JSON.stringify({quote,reply,draft:quote.prefix+reply,oversize}));
    ''',str(bridge/'conversation_document.js'),str(bridge/'conversation_document_quote.js')],text=True))
    draft=result['draft']
    assert result['quote']['shortened'] is True and len(draft.encode())<=4096
    assert all(char not in draft for char in ['\r','\n','\u2028'])
    assert result['oversize'] is None and draft.endswith(result['reply'])
    encoded=draft.split(' | Quote: ',1)[1]
    quoted,end=json.JSONDecoder().raw_decode(encoded)
    assert quoted.startswith('First line.\n👋') and encoded[end:].startswith(' (shortened) | Reply: ')


def test_sent_document_notes_read_back_in_each_form():
    bridge=Path(__file__).resolve().parents[1]
    subprocess.check_output(['node','-e',r'''
      require(process.argv[1]);
      const {formatQuote,formatDesktopNoteBundle,parseNotes,parseQuote}=OrreryDocumentQuote,assert=require('node:assert/strict');
      const note=(text,comment,heading)=>({agent:'Fixture',path:'/repo/docs/File.md',text,comment,heading});
      const quotes=[note('A | Reply: "bar"\nand a line','Why | this?\nSecond line','Part | one'),note('No comment',''),
        note('PDF area: physical page 3; x0,y0,x1,y1=1,2,3,4; saved PDF SHA-256 abc.','Redraw','PDF area · page 3 · TeX location unverified')];
      const notes=[{quote:'A | Reply: "bar"\nand a line',note:'Why | this?\nSecond line'},{quote:'No comment',note:''},
        {quote:'PDF area · page 3',note:'Redraw'}];
      const value={agent:'Fixture',quotes},reply='Go | Reply: ahead.\nNow.',shown={path:'/repo/docs/File.md',notes};
      const sent=formatDesktopNoteBundle(value,reply);
      assert.deepEqual(parseNotes(sent.inline),{...shown,reply});
      assert.deepEqual(parseNotes(sent.text),{...shown,reply});
      assert.deepEqual(parseNotes(formatQuote(value,reply).prefix+reply),{...shown,reply});
      const alone=formatDesktopNoteBundle({agent:'Fixture',quotes:[quotes[0],quotes[2]]});
      for(const text of [alone.inline,alone.text])
        assert.deepEqual(parseNotes(text),{path:shown.path,notes:[notes[0],notes[2]],reply:''});
      // One passage without a comment takes the form of a single quote.
      const area=formatQuote({agent:'Fixture',quotes:[{...quotes[2],comment:''}]},reply);
      assert.deepEqual(parseQuote(area.prefix+reply),{path:shown.path,quote:'PDF area · page 3',reply});
      // Without its file, the sentence for the agent leaves two words.
      const line='Read the attached document review notes and follow each instruction in order: ./.orrery-input-files/'+'a'.repeat(32)+'.txt';
      for(const text of [line,line.replace('./.','@./.')+' '])
        assert.deepEqual(parseNotes(text),{path:'',notes:[],reply:'Document notes'});
      // What a person typed stays as typed.
      for(const text of [line+' and more','See '+line,'Document notes','Document notes: "one" | two','Document notes\nFile: "a.md"\n\nmine',
        sent.inline.replace('Quote: "No','Quote: No'),'Reference: Fixture · document | File: "a.md" | Quote: "b" | Reply: c'])
        assert.equal(parseNotes(text),null,text);
    ''',str(bridge/'conversation_document_quote.js')],text=True)


def select(js, client, *, mouse=False):
    rects=js("""(()=>{const box=document.querySelector('[data-event-id=quote] .conversation-text'),walk=document.createTreeWalker(box,NodeFilter.SHOW_TEXT);let node;while(node=walk.nextNode()){if(node.textContent.includes('Keep the original'))break;}const at=node.textContent.indexOf('Keep the original'),range=document.createRange();range.setStart(node,at);range.setEnd(node,at+"""+str(len(PASSAGE))+""");window.selectedReplyRange=range;
      const first=range.cloneRange(),last=range.cloneRange();first.setEnd(node,at+1);last.setStart(node,at+"""+str(len(PASSAGE)-1)+""");
      const a=first.getBoundingClientRect(),b=last.getBoundingClientRect();return {x:a.left+1,y:a.top+a.height/2,endX:b.right-1,endY:b.top+b.height/2};})()""")
    if mouse:
        client.call('Input.dispatchMouseEvent',type='mouseMoved',x=rects['x'],y=rects['y'])
        client.call('Input.dispatchMouseEvent',type='mousePressed',button='left',buttons=1,clickCount=1,x=rects['x'],y=rects['y'])
        for step in range(1,13):
            client.call('Input.dispatchMouseEvent',type='mouseMoved',button='left',buttons=1,x=rects['x']+(rects['endX']-rects['x'])*step/12,y=rects['y']+(rects['endY']-rects['y'])*step/12)
        client.call('Input.dispatchMouseEvent',type='mouseReleased',button='left',buttons=0,clickCount=1,x=rects['endX'],y=rects['endY'])
    else:
        js(PRESS+'getSelection().removeAllRanges();getSelection().addRange(selectedReplyRange);'+RELEASE)


def ready(cockpit):
    return prepare(cockpit,[message('quote',PASSAGE+'\n\nUse the saved source when checking the result.'),message('other','The reference will stay above your reply.')])


def stage(js,wait,client):
    select(js,client)
    add_quote(js,wait)
    wait("!document.querySelector('.conversation-reply-reference').hidden")


@pytest.mark.parametrize('cockpit,layout',[(False,'desktop'),(True,'phone')],indirect=['cockpit'])
def test_selection_stages_without_sending_and_reply_uses_original_target(cockpit,layout):
    js,wait,client=ready(cockpit)
    js("promptInput.value='Please check this part again.'")
    select(js,client,mouse=layout=='desktop')
    wait('Boolean('+BOX+')')
    capture=os.environ.get('ORRERY_REPLY_SCREENSHOTS')
    if capture:
        folder=Path(capture);folder.mkdir(parents=True,exist_ok=True)
        (folder/(layout+'-selection.png')).write_bytes(base64.b64decode(client.call('Page.captureScreenshot',format='png')['data']))
    add_quote(js,wait)
    wait("!document.querySelector('.conversation-reply-reference').hidden")
    js('document.fonts.ready;new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))')
    assert js('promptInput.value')=='Please check this part again.'
    assert js("packets.filter(p=>p.type==='submit-prompt').length")==0
    assert js("document.querySelector('.conversation-reply-chip').textContent").startswith('1 · Keep the original')
    assert 'Keep the original image pixels unchanged' in js("document.querySelector('.conversation-reply-quote').textContent")
    if layout=='phone':
        assert js("document.querySelector('.conversation-panel').getBoundingClientRect().bottom<=document.querySelector('.promptbar').getBoundingClientRect().top+1")
        assert js("promptInput.getBoundingClientRect().bottom<=visualViewport.height+1")
    if capture:
        (folder/(layout+'-reply.png')).write_bytes(base64.b64decode(client.call('Page.captureScreenshot',format='png')['data']))
    js('sendPrompt()')
    wait("packets.filter(p=>p.type==='submit-prompt').length===1")
    sent=js("packets.filter(p=>p.type==='submit-prompt')")
    assert sent[0]['paneId']=='%901'
    assert '> Keep the original image pixels unchanged' in sent[0]['data']
    assert 'Recorded message: quote' in sent[0]['data']
    assert 'Use the saved source' not in sent[0]['data']
    assert sent[0]['data'].endswith('Please check this part again.')
    assert js("document.querySelector('.conversation-reply-reference').hidden")


@pytest.mark.parametrize('explicit', [False, True], ids=['switch-pane', 'address'])
@pytest.mark.parametrize('program',['claude','codex','dsh','hermes','antigravity'])
def test_message_quote_follows_the_destination(cockpit,explicit,program):
    js,wait,client=ready(cockpit)
    js('const destinationProgram='+json.dumps(program)+";")
    js("""currentAgents[0].machine_slug='node-a';
          currentAgents.push({name:'OtherFixture',running:true,program:destinationProgram});
          createPane('OtherFixture',{paneId:'%902',windowId:'@902',width:80,height:20});
          setActive('%901')""")
    stage(js,wait,client)
    js("promptRecipients.set(['OtherFixture'])" if explicit else "setActive('%902')")
    js("promptInput.value='Review this';packets.length=0;sendPrompt()")
    wait("packets.some(p=>p.type==='submit-prompt')")
    sent=js("packets.filter(p=>p.type==='submit-prompt')")
    assert len(sent)==1 and sent[0]['paneId']=='%902'
    assert sent[0]['data']==('Reference: ReviewFixture@node-a · assistant · 2026-11-01T04:00:00Z\n'
                             f'Recorded message: quote\n> {PASSAGE}\n\nReview this')


@pytest.mark.parametrize('recipients,changed,sent', [
    (['ReviewFixture','OtherFixture'],True,[]), (['OtherFixture','ReviewFixture'],True,[]),
    (['ReviewFixture','OtherFixture'],False,['%901','%902']), (['OtherFixture','ThirdFixture'],True,['%902','%903'])],
    ids=['changed', 'changed-last', 'unchanged', 'not-a-recipient'])
def test_a_changed_conversation_stops_a_reference_to_several_agents(cockpit,recipients,changed,sent):
    js,wait,client=ready(cockpit)
    js("""currentAgents[0].running=true;
          for(const [name,id] of [['OtherFixture','902'],['ThirdFixture','903']]){
            currentAgents.push({name,running:true,program:'codex'});
            createPane(name,{paneId:'%'+id,windowId:'@'+id,width:80,height:20});}
          setActive('%901')""")
    stage(js,wait,client)
    js('promptRecipients.set('+json.dumps(recipients)+')')
    if changed:
        js("currentAgents[0].history_session_id='new'")
    js("promptInput.value='Review this';packets.length=0;sendPrompt()")
    wait('!promptBusy')
    assert js("packets.filter(p=>p.type==='submit-prompt').map(p=>p.paneId)")==sent
    assert js('[promptInput.value,readerReply.hasReference]')==(['',False] if sent else ['Review this',True])


SUBMITS="packets.filter(p=>p.type==='submit-prompt').map(p=>[p.paneId,p.data])"
IDENTITY="{created:1,mail_instance_id:'m',mail_agent_id:7,history_session_id:'one'}"


def settle(js):
    js('new Promise(resolve=>setTimeout(resolve,250))')


def two_agents(js):
    # Until the 3s roster poll answers, an agent without `running` counts as stopped and gets no prompt.
    js("""Object.assign(currentAgents[0],{running:true},"""+IDENTITY+""");
          currentAgents.push({name:'OtherFixture',running:true,program:'codex',created:1});
          createPane('OtherFixture',{paneId:'%902',windowId:'@902',width:80,height:20});setActive('%901');
          window.answers={'%901':'unknown','%902':'unknown'};packets.length=0;window.closeFirst=false;
          send=p=>{packets.push(p);if(p.type==='submit-prompt')queueMicrotask(()=>{
            if(closeFirst){closeFirst=false;handle({type:'close',session:'ReviewFixture',paneId:'%901'});}
            handle({type:'input-ack',paneId:p.paneId,id:p.inputAck,status:answers[p.paneId]});});return true};""")


def change_first(js,**values):
    js(f"currentAgents=currentAgents.map(a=>a.name==='ReviewFixture'?{{...a,...{json.dumps(values)}}}:a)")


@pytest.mark.parametrize('content', ['text', 'enter', 'reference', 'attachment'])
@pytest.mark.parametrize('change', ['same', 'closed', 'switched', 'replaced', 'new-conversation'])
def test_back_to_draft_sends_nothing_and_a_normal_send_reaches_the_shown_agent(cockpit,change,content):
    js,wait,client=ready(cockpit)
    two_agents(js)
    js("""const priorFetch=fetch;window.fetch=(url,options)=>String(url).startsWith('/telemetry/prompt-attachment')?
          Promise.resolve(Response.json({ok:true,path:'./.orrery-input-files/'+'a'.repeat(32)+'.txt'})):priorFetch(url,options)""")
    if content=='reference':
        stage(js,wait,client)
    if content=='attachment':
        js("promptFiles.add([new File(['x'],'note.txt',{type:'text/plain'})])")
        wait('promptFiles.entries.length===1&&!promptFiles.pending')
    js(f"closeFirst={json.dumps(change=='closed')};promptInput.value='Review this';sendPrompt({{fromEnter:{json.dumps(content=='enter')}}})")
    wait('Boolean(unconfirmedSend)&&!promptBusy')
    [first]=js(SUBMITS)
    assert first[0]=='%901'
    assert js('promptUnconfirmedMsg.textContent')=='Not confirmed. May have reached ReviewFixture'
    if change=='switched':
        js("setActive('%902')")
    if change=='replaced':
        change_first(js,created=2,mail_agent_id=8)
    if change=='new-conversation':
        change_first(js,history_session_id='two')
    js("answers={'%901':'accepted','%902':'accepted'};promptUnconfirmedAgain.click()")
    settle(js)
    assert js(SUBMITS)==[first]
    assert js('[promptInput.value,readerReply.hasReference,promptFiles.entries.length,promptUnconfirmed.hidden,heldPrompt]')==[
        'Review this',content=='reference',int(content=='attachment'),True,None]
    shown=js("activeSession()")
    assert shown==('OtherFixture' if change in ('closed','switched') else 'ReviewFixture')
    js('sendPrompt()')
    settle(js)
    if content=='reference' and change in ('replaced','new-conversation'):
        # The reference's own check still stops a changed conversation.
        assert js(SUBMITS)==[first] and js('promptInput.value')=='Review this'
        return
    assert [pane for pane,_ in js(SUBMITS)]==['%901','%901' if shown=='ReviewFixture' else '%902']
    assert js('[promptInput.value,promptFiles.entries.length]')==['',0]


@pytest.mark.parametrize('from_enter', [False, True])
def test_back_to_draft_keeps_another_draft(cockpit,from_enter):
    js,wait,client=ready(cockpit)
    two_agents(js)
    js(f"promptInput.value='Review this';sendPrompt({{fromEnter:{json.dumps(from_enter)}}})")
    wait('Boolean(unconfirmedSend)&&!promptBusy')
    js("promptInput.value='Another draft';promptInput.dispatchEvent(new Event('input',{bubbles:true}));promptUnconfirmedAgain.click()")
    assert js('[promptInput.value,promptHistory.at(-1),promptUnconfirmed.hidden]')==['Another draft','Review this',True]
    assert len(js(SUBMITS))==1


@pytest.mark.parametrize('after_back', [False, True], ids=['notice', 'back-to-draft'])
@pytest.mark.parametrize('unknown', [['%902'], ['%901','%902']], ids=['one-unknown', 'both-unknown'])
def test_late_receipts_leave_only_the_unconfirmed_recipients(cockpit,unknown,after_back):
    js,wait,client=ready(cockpit)
    two_agents(js)
    js("""window.slowTimers=[];const liveTimeout=window.setTimeout;
          window.setTimeout=(callback,delay,...rest)=>{
            if(delay===6500){slowTimers.push(callback);return -1;}
            return liveTimeout(callback,delay,...rest);};
          window.late={};send=p=>{packets.push(p);if(p.type==='submit-prompt'){
            late[p.paneId]=()=>handle({type:'input-ack',paneId:p.paneId,id:p.inputAck,status:'accepted'});}return true};
          promptRecipients.set(['ReviewFixture','OtherFixture']);promptInput.value='Review this';void sendPrompt()""")
    for pane in ('%901','%902'):
        wait(f"Boolean(late['{pane}'])")
        js("slowTimers.shift()()" if pane in unknown else f"slowTimers.shift();late['{pane}']()")
    wait('Boolean(unconfirmedSend)&&!promptBusy')
    names={'%901':'ReviewFixture','%902':'OtherFixture'}
    assert js('promptRecipients.names')==[names[pane] for pane in unknown]
    if after_back:
        js('promptUnconfirmedAgain.click()')
    for index,pane in enumerate(unknown):
        js(f"late['{pane}']()")
        left=[names[pane] for pane in unknown[index+1:]]
        assert js('promptRecipients.names')==left
        assert js('promptInput.value')==('Review this' if left else '')
        assert js('promptUnconfirmed.hidden')==(after_back or not left)
    assert len(js(SUBMITS))==2


@pytest.mark.parametrize('recipients', [[], ['ReviewFixture'], ['ReviewFixture','OtherFixture']], ids=['open', 'addressed', 'batch'])
@pytest.mark.parametrize('added', ['text', 'reference', 'attachment'])
def test_a_late_receipt_keeps_what_was_added_during_the_send(cockpit,added,recipients):
    js,wait,client=ready(cockpit)
    two_agents(js)
    js("""window.slowTimers=[];const liveTimeout=window.setTimeout;
          window.setTimeout=(callback,delay,...rest)=>{
            if(delay===6500){slowTimers.push(callback);return -1;}
            return liveTimeout(callback,delay,...rest);};
          window.late=[];send=p=>{packets.push(p);if(p.type==='submit-prompt')
            late.push(()=>handle({type:'input-ack',paneId:p.paneId,id:p.inputAck,status:'accepted'}));return true};
          promptRecipients.set("""+json.dumps(recipients)+""");promptInput.value='Review this';void sendPrompt()""")
    wait('late.length===1')
    if added=='text':
        js("promptInput.value='Review this and add the results';promptInput.dispatchEvent(new Event('input',{bubbles:true}))")
    if added=='reference':
        assert js("""readerReply.add({agent:'ReviewFixture',eventId:'quote',role:'assistant',ts:'',kind:'text',
            text:'Added during the send',isCurrent:()=>true},()=>{})""")
    if added=='attachment':
        # Files cannot be added while a send waits, so add one beside the notice.
        js("promptFiles.addPaths(['/fixture/note.txt'])")
        assert js('promptFiles.entries.length')==0
    kept=js('[promptInput.value,readerReply.hasReference,promptFiles.entries.length]')
    js('slowTimers.shift()()')
    # A reference added during a batch stops the sends that have not started.
    if len(recipients)==2 and added!='reference':
        wait('late.length===2')
        js('slowTimers.shift()()')
    wait('!promptBusy')
    assert js('late.length')==(2 if len(recipients)==2 and added!='reference' else 1)
    if added=='attachment':
        js("promptFiles.addPaths(['/fixture/note.txt'])")
        kept[2]=1
    js('late.forEach(accept=>accept())')
    assert js("promptUnconfirmed.hidden&&toastEl.textContent.endsWith('received the earlier prompt. Draft kept.')")
    assert js('[promptInput.value,readerReply.hasReference,promptFiles.entries.length]')==kept
    assert kept!=['Review this',False,0]


def test_a_receipt_that_arrives_during_a_batch_counts_as_accepted(cockpit):
    js,wait,client=ready(cockpit)
    two_agents(js)
    js("""window.slowTimers=[];const liveTimeout=window.setTimeout;
          window.setTimeout=(callback,delay,...rest)=>{
            if(delay===6500){slowTimers.push(callback);return -1;}
            return liveTimeout(callback,delay,...rest);};
          window.late={};send=p=>{packets.push(p);if(p.type==='submit-prompt')
            late[p.paneId]=()=>handle({type:'input-ack',paneId:p.paneId,id:p.inputAck,status:'accepted'});return true};
          promptRecipients.set(['ReviewFixture','OtherFixture']);promptInput.value='Review this';void sendPrompt()""")
    wait("Boolean(late['%901'])")
    js('slowTimers.shift()()')
    wait("Boolean(late['%902'])")
    js("late['%901']();late['%902']()")
    wait('!promptBusy')
    assert js('[promptInput.value,promptRecipients.names,promptUnconfirmed.hidden]')==['',[],True]


@pytest.mark.parametrize('switched', [False, True])
def test_back_to_draft_for_another_machine(cockpit,switched):
    js,wait,client=ready(cockpit)
    two_agents(js)
    js("""window.relayCommits=[];window.relayState='unknown';
        const original=window.fetch;
        window.fetch=(url,options)=>{
          if(String(url).startsWith('/telemetry/peer-relay/node-b/view/conversation'))
            return Promise.resolve(Response.json({ok:true,events:[],after:'end'}));
          if(String(url).endsWith('/view/terminal/commit')){
            relayCommits.push(JSON.parse(options.body));
            return Promise.resolve(Response.json({ok:relayState==='accepted',state:relayState}));
          }
          return original(url,options);
        };
        openRemoteAgentTab({name:'PeerFixture',program:'codex',running:true,history_binding:'bound'},
          {slug:'node-b',name:'node-b'});
        promptInput.value='Review this';sendPrompt()""")
    wait('Boolean(unconfirmedSend)&&!promptBusy')
    assert js('promptUnconfirmedMsg.textContent')=='Not confirmed. May have reached PeerFixture@node-b'
    if switched:
        js("setActive('%901')")
    js("relayState='accepted';answers['%901']='accepted';promptUnconfirmedAgain.click()")
    settle(js)
    assert js('relayCommits.length')==1 and js(SUBMITS)==[] and js('promptInput.value')=='Review this'
    js('sendPrompt()')
    settle(js);wait('!promptBusy')
    assert [js('relayCommits.length'),[pane for pane,_ in js(SUBMITS)]]==([1,['%901']] if switched else [2,[]])


@pytest.mark.parametrize('from_peer', [True, False], ids=['peer-to-local', 'local-to-peer'])
def test_message_quote_crosses_machines(cockpit,from_peer):
    js,wait,client=ready(cockpit)
    js("""currentAgents[0].machine_slug='node-a';
        window.relayCommits=[];
        const original=window.fetch;
        window.fetch=(url,options)=>{
          if(String(url).startsWith('/telemetry/peer-relay/node-b/view/conversation'))
            return Promise.resolve(Response.json({ok:true,events:inlineEvents,after:'end'}));
          if(String(url).endsWith('/view/terminal/commit')){
            relayCommits.push(JSON.parse(options.body));
            return Promise.resolve(Response.json({ok:true,state:'accepted'}));
          }
          return original(url,options);
        };
        window.openPeer=()=>openRemoteAgentTab(
          {name:'PeerFixture',program:'codex',running:true,history_binding:'bound'},
          {slug:'node-b',name:'node-b'});""")
    if from_peer:
        js("openPeer();conversationView.open()")
        wait("activeSession()==='PeerFixture@node-b'&&Boolean(document.querySelector('.conversation-panel:not([hidden]) [data-event-id=quote]'))")
    stage(js,wait,client)
    js("setActive('%901')" if from_peer else "openPeer()")
    js("promptInput.value='Review this';packets.length=0;sendPrompt()")
    wait("!promptBusy")
    local=js("packets.filter(p=>p.type==='submit-prompt').map(p=>[p.paneId,p.data])")
    remote=js("relayCommits.map(p=>[p.agent,p.text])")
    origin='PeerFixture@node-b' if from_peer else 'ReviewFixture@node-a'
    expected=(f'Reference: {origin} · assistant · 2026-11-01T04:00:00Z\n'
              f'Recorded message: quote\n> {PASSAGE}\n\nReview this')
    assert local==([['%901',expected]] if from_peer else [])
    assert remote==([] if from_peer else [['PeerFixture',expected]])


def test_document_notes_expand_and_fold_in_place(cockpit):
    def sent(ident, count):
        lines = 'Document notes\nFile: "/fixture/guide.md"\n' + ''.join(
            f'\nNote {n}:\nQuote: "Part {n}"\nInstruction: "Review {n}"\n' for n in range(1, count + 1))
        wire = 'Read the attached document review notes and follow each instruction in order: ./.orrery-input-files/' + 'b' * 32 + '.txt'
        return {**message(ident, wire), 'role': 'user', 'input_display_text': lines + '\nReply: "Keep this reply."\n'}

    js, wait, _ = prepare(cockpit, [sent('one', 1), sent('three', 3), sent('many', 20), sent('other', 20)])
    js("""window.bubble=id=>document.querySelector('[data-event-id='+id+']');
          window.notesIn=id=>[...bubble(id).querySelectorAll('.conversation-reference-note')].map(n=>n.textContent);
          window.more=[...bubble('many').querySelectorAll('.conversation-reference-link')].find(n=>n.textContent==='+17 more');
          more.scrollIntoView({block:'center'});more.focus({preventScroll:true})""")
    assert js("['one','three','many','other'].map(id=>notesIn(id).length)") == [1, 3, 3, 3]
    assert not js("['one','three'].some(id=>bubble(id).textContent.includes(' more'))")
    top = js("more.getBoundingClientRect().top")
    js("more.click()")
    assert js("notesIn('many')") == [f'Review {n}' for n in range(1, 21)]
    assert js("more.tagName==='BUTTON'&&more.type==='button'&&more.getAttribute('aria-expanded')==='true'")
    assert js("bubble('many').querySelector('.conversation-reference-body').textContent") == 'Keep this reply.'
    assert js("notesIn('other').length") == 3
    wait("bubble('many').closest('.conversation-panel').dataset.conversationLayout==='settled'")
    assert js("more.getBoundingClientRect().top") == pytest.approx(top, abs=2)
    js("more.click()")
    assert js("notesIn('many')") == ['Review 1', 'Review 2', 'Review 3']
    assert js("document.activeElement===more&&more.textContent==='+17 more'&&more.getAttribute('aria-expanded')==='false'")
    assert js("more.getBoundingClientRect().top") == pytest.approx(top, abs=2)


def test_another_machines_conversation_shows_its_notes(cockpit):
    js,wait,_=prepare(cockpit,[message('local','Ready.')])
    # That machine has read the notes already: it sends the first three, their count and the message sent with them.
    sent={**message('many','Document notes: "PeerFixture" | File: "/workspace/docs/plan.md" | Note 1: Quote: "Alpha step."'),'role':'user'}
    events=[{**sent,'truncated':True,'input_display_text':'','notes':{'file':'plan.md','count':5,'shown':[
                {'quote':'Alpha step.','note':'Do alpha first.'},{'quote':'Beta step.','note':''},
                {'quote':'Gamma step.','note':'Do gamma last.'}]}},
            {**sent,'id':'few','input_display_text':'Go ahead.','notes':{'file':'plan.md','count':1,'shown':[
                {'quote':'Only step.','note':'Do it now.'}]}}]
    events.append({**events[0], 'id': 'complete', 'more_notes': [
        {'quote': 'Delta step.', 'note': 'Inspect it.'}, {'quote': 'Final step.', 'note': ''}]})
    js("window.peerEvents="+json.dumps(events)+""";const original=window.fetch;
        window.fetch=(url,options)=>String(url).startsWith('/telemetry/peer-relay/node-b/view/conversation')
          ?Promise.resolve(Response.json({ok:true,events:peerEvents,after:'end'})):original(url,options);
        openRemoteAgentTab({name:'PeerFixture',program:'codex',running:true,history_binding:'bound'},
          {slug:'node-b',name:'node-b'});conversationView.open()""")
    wait("Boolean(document.querySelector('[data-event-id=few]'))")
    shown=lambda event:js(f"[...document.querySelectorAll('[data-event-id={event}] :is(.conversation-reference-link,"
                          ".conversation-reference-note,.conversation-reference-body)')].map(n=>n.textContent.trim())")
    assert shown('many')==['5 notes · plan.md','Alpha step.','Do alpha first.','Beta step.','Gamma step.','Do gamma last.','+2 more','']
    assert shown('few')==['1 note · plan.md','Only step.','Do it now.','Go ahead.']
    assert not js("document.querySelector('[data-event-id=many] button.conversation-reference-link')")
    js("[...document.querySelectorAll('[data-event-id=complete] .conversation-reference-link')].at(-1).click()")
    assert shown('complete')[-4:] == ['Delta step.', 'Inspect it.', 'Final step.', '']
    js("document.querySelector('[data-event-id=complete] button.conversation-reference-link').click()")
    assert shown('complete') == shown('many')


def test_changed_binding_blocks_same_agent_reply(cockpit):
    js,wait,client=ready(cockpit);stage(js,wait,client)
    js("promptInput.value='Preserve this draft';currentAgents[0].history_session_id='new';packets.length=0;sendPrompt()")
    assert js("packets.filter(p=>p.type==='submit-prompt').length")==0
    assert js('promptInput.value')=='Preserve this draft'
    assert not js("document.querySelector('.conversation-reply-reference').hidden")


def test_reference_does_not_hide_destructive_command_guard_or_clear_draft(cockpit):
    js,wait,client=ready(cockpit);stage(js,wait,client)
    js("promptInput.value='/logout';sendPrompt()")
    assert js('!sendGuard.hidden')
    assert js("packets.filter(p=>p.type==='submit-prompt').length")==0
    js("sendGuardCancel.click();document.querySelector('.conversation-reply-remove').click()")
    assert js('promptInput.value')=='/logout'
    assert js("document.querySelector('.conversation-reply-reference').hidden")


def test_file_preview_reference_is_explicit_and_does_not_send(cockpit):
    js,wait,_=prepare(cockpit,[shown()])
    js("document.querySelector('.conversation-inline-image').click()")
    wait("document.querySelector('.conversation-preview-image')?.naturalWidth>0")
    js("document.querySelector('.conversation-preview-reply').click()")
    wait("!document.querySelector('.conversation-reply-reference').hidden")
    assert js("document.querySelector('.conversation-reply-quote').textContent")=='figure.png'
    assert 'File reference' in js("document.querySelector('.conversation-reply-label').textContent")
    assert js("packets.filter(p=>p.type==='submit-prompt').length")==0


def test_binding_change_before_dispatch_cancels_submission(cockpit):
    js,wait,client=ready(cockpit);stage(js,wait,client)
    js("promptInput.value='Check this reference';sendPrompt();currentAgents[0].history_session_id='changed-before-submit'")
    js('new Promise(resolve=>setTimeout(resolve,350))')
    sent=js("packets.filter(p=>p.type==='submit-prompt')")
    assert sent==[]
    assert js("promptInput.value")=='Check this reference'


@pytest.mark.parametrize('cockpit',[True],indirect=True)
def test_reference_keeps_the_original_composer_visible_in_light_theme(cockpit):
    js,wait,client=ready(cockpit)
    js("OrreryColorTheme.setPreference('light');promptInput.value='Keep this part unchanged.'")
    stage(js,wait,client)
    wait("document.querySelector('.conversation-reply-reference').getBoundingClientRect().bottom<=promptInput.getBoundingClientRect().top")
    assert js('promptInput.getBoundingClientRect().top')>0
    assert js('promptInput.getBoundingClientRect().bottom<=visualViewport.height')
    capture=os.environ.get('ORRERY_REPLY_SCREENSHOTS')
    if capture:
        js('new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))')
        (Path(capture)/'phone-reply-light.png').write_bytes(base64.b64decode(client.call('Page.captureScreenshot',format='png')['data']))


def recorded_reply(id, origin, *, timestamp=' · 2026-11-01T04:00:00Z', **extra):
    text = ('Reference: ReviewFixture · assistant' + timestamp + '\r\n'
            + 'Recorded message: ' + origin + '\r\n'
            + '> <img src=x onerror=alert(1)>\r\n> \r\n> Second line\r\n\r\n'
            + 'Keep `label` and https://example.test/path intact.')
    return dict(message(id, text), role='user', **extra)


CARD = 'document.querySelector("[data-event-id=reply] .conversation-reference-link")'
READER = 'document.querySelector(".conversation-panel:not([hidden]) .conversation-scroll")'
ORIGIN = 'document.querySelector("[data-event-id=source]")'


def test_other_agents_message_id_cannot_jump_in_this_history(cockpit):
    reply=recorded_reply('reply','source')
    reply['text']=reply['text'].replace('ReviewFixture','OtherFixture@node-b')
    js,wait,_=prepare(cockpit,[message('source','Unrelated local event'),reply])
    wait(CARD + '.getAttribute("aria-disabled")==="true"')
    assert js(CARD + '.querySelector(".conversation-reference-name").textContent')=='OtherFixture@node-b'


def test_recorded_reference_shows_one_line_and_keyboard_jumps_to_source(cockpit):
    events = [message('source', PASSAGE), message('gap', 'Additional context.\n' * 60), recorded_reply('reply', 'source')]
    js, wait, client = prepare(cockpit, events)
    assert js(CARD + '.querySelector(".conversation-reference-quote").textContent') == '<img src=x onerror=alert(1)>'
    assert js(CARD + '.querySelectorAll("img:not(.conversation-avatar img), .conversation-reference-quote img").length') == 0
    assert js(CARD + '.querySelector("svg").getAttribute("stroke-width")') == '1.5'
    assert js(CARD + '.title').endswith('<img src=x onerror=alert(1)>\n\nSecond line')
    assert js(CARD + '.ariaLabel') == 'Jump to quoted message from ReviewFixture at 13:00 JST'
    assert js(CARD + '.nextElementSibling.querySelector(".conversation-text").textContent') == 'Keep `label` and https://example.test/path intact.'
    assert js(CARD + '.nextElementSibling.querySelector(".conversation-text a").href') == 'https://example.test/path'
    assert js(READER + '.scrollTop') > 200
    js(CARD + '.focus({preventScroll:true})')
    client.call('Input.dispatchKeyEvent', type='keyDown', key='Enter', code='Enter', windowsVirtualKeyCode=13, text='\r')
    client.call('Input.dispatchKeyEvent', type='keyUp', key='Enter', code='Enter', windowsVirtualKeyCode=13)
    wait(ORIGIN + '.classList.contains("conversation-reference-target")')
    assert js('document.activeElement.dataset.eventId') == 'source'
    assert js(READER + '.scrollTop') < 40
    assert js("packets.filter(p=>p.type==='submit-prompt').length") == 0
    wait('!' + ORIGIN + '.classList.contains("conversation-reference-target")')


def test_recorded_mobile_reference_shows_the_quote_and_jumps_to_source(cockpit):
    quote = 'Keep "quoted text" | Reply: inside the quote.\nSecond line.'
    body = 'Check again | Reply: this is still the reply.'
    text = ('Reference: ReviewFixture · assistant · 2026-11-01T04:00:00Z | Recorded message: source'
            f' | Quote: {json.dumps(quote)} | Reply: {body}')
    js, wait, _ = prepare(cockpit, [message('source', quote), dict(message('reply', text), role='user')])
    assert js(CARD + '.querySelector(".conversation-reference-quote").textContent') == quote.splitlines()[0]
    assert js(CARD + '.title').endswith(quote)
    assert js(CARD + '.nextElementSibling.querySelector(".conversation-text").textContent') == body
    js(CARD + '.click()')
    wait(ORIGIN + '.classList.contains("conversation-reference-target")')


def test_recorded_document_quote_shows_the_passage_above_the_reply(cockpit):
    quote = 'Keep "quoted text" | Reply: inside the quote.\nSecond line.'
    body = 'Check again | Reply: this is still the reply.\nNext line.'
    field = json.dumps(quote).replace('|', '\\u007c')
    text = f'Reference: ReviewFixture · document | File: "{DOCUMENT_PATH}" | Heading: "Before switching" | Quote: {field} | Reply: {body}'
    shortened = text.replace(' | Heading: "Before switching"', '').replace(' | Reply: Check', ' (shortened) | Reply: Check')
    broken = text.replace('"Keep ', '"Keep \\q')
    js, _, _ = prepare(cockpit, [dict(message(id, value), role='user') for id, value in
                                 [('reply', text), ('shortened', shortened), ('broken', broken)]])
    for id in ['reply', 'shortened']:
        row = f'document.querySelector("[data-event-id={id}]")'
        line = row + '.querySelector(":scope > .conversation-reference-link")'
        assert js(line + '?.querySelector(".conversation-reference-name").textContent') == 'rollout.md'
        assert js(line + '.querySelector(".conversation-reference-quote").textContent') == quote.splitlines()[0]
        assert js(line + '.title') == 'rollout.md\n' + quote
        assert js(row + '.querySelector(".conversation-text").textContent') == body
        # The text does not say where the passage is, so there is nothing to press.
        assert js(line + '.matches("button,[tabindex],[role]")') is False
        assert js(f'{line}.getBoundingClientRect().right === {row}.getBoundingClientRect().right')
    assert js('document.querySelector("[data-event-id=broken] .conversation-text").textContent') == broken
    assert js('document.querySelectorAll(".conversation-reference-link").length') == 2


def test_malformed_and_truncated_references_stay_in_the_original_body(cockpit):
    truncated = recorded_reply('truncated', 'source', truncated=True)
    invalid_date = recorded_reply('bad-date', 'source', timestamp=' · yesterday')
    missing_id = dict(recorded_reply('bad-id', 'source'), text=truncated['text'].replace('Recorded message: source\r\n', ''))
    non_user = dict(recorded_reply('assistant-quote', 'source'), role='assistant')
    empty_body = dict(recorded_reply('empty-body', 'source'), text=truncated['text'].split('\r\n\r\n')[0] + '\r\n\r\n  ')
    malformed_mobile = dict(message('bad-mobile', 'Reference: ReviewFixture · assistant | Recorded message: source'
                                                   ' | Quote: "\\q" | Reply: answer'), role='user')
    js, _, _ = prepare(cockpit, [truncated, invalid_date, missing_id, non_user, empty_body, malformed_mobile])
    assert js("document.querySelectorAll('.conversation-reference-link').length") == 0
    for event in [truncated, invalid_date, missing_id, non_user, empty_body, malformed_mobile]:
        assert 'Reference: ReviewFixture' in js(f'document.querySelector("[data-event-id={event["id"]}] .conversation-text").textContent')


@pytest.mark.parametrize('available', [True, False], ids=['older-source', 'unavailable'])
def test_recorded_reference_uses_older_pages_in_same_conversation(cockpit, available):
    js, wait, _, _, enable = cockpit
    stable_roster(js)
    enable(count=1)
    replies = [message('gap', 'More detail.\n' * 60), recorded_reply('reply', 'source', timestamp='')]
    older = [message('source', PASSAGE)] if available else [message('other-record', 'No source in this record.')]
    js('conversationView.close();window.quoteTail=' + json.dumps(replies) + ';window.quoteOlder=' + json.dumps(older) + ''';
      window.quoteReads=[];OrreryConversationSource.Source.prototype.read=async(name,options)=>{
        quoteReads.push([name,options.before||null]);
        if(options.after)return {unchanged:true,events:[],after:'tail'};
        if(options.before)return {events:quoteOlder,before:'head',after:'tail',has_older:false};
        return {events:quoteTail,before:'previous',after:'tail',has_older:true};
      };conversationView.open();''')
    wait('Boolean(' + CARD + ')')
    assert js(CARD + '.ariaLabel') == 'Jump to quoted message from ReviewFixture'
    js(CARD + '.click()')
    wait('quoteReads.some(([,cursor])=>cursor==="previous") && !' + CARD + '.hasAttribute("aria-busy")')
    names = js('quoteReads.map(([name])=>name)')
    assert len(set(names)) == 1
    if available:
        assert js(ORIGIN + '.classList.contains("conversation-reference-target")')
        assert js('document.activeElement.dataset.eventId') == 'source'
    else:
        assert js(CARD + '.getAttribute("aria-disabled")') == 'true'
        assert 'not in the loaded part of this conversation' in js(CARD + '.title')
        js(CARD + '.click()')
        assert js('quoteReads.filter(([,cursor])=>cursor).length') == 1


def test_selecting_text_does_not_move_the_document(cockpit):
    js,wait,client=ready_document(cockpit)
    js("document.querySelector('.conversation-text a[data-local-path]').click()")
    wait("Boolean(document.querySelector('.conversation-preview-markdown p'))")
    place="""(()=>{const r=document.querySelector('.conversation-preview-markdown').getBoundingClientRect();return [r.left,r.width,r.height];})()"""
    before=js(place)
    select_document(js,wait)
    assert js(place)==before
    assert js("""(()=>{const b="""+BOX+""".getBoundingClientRect(),
      v=document.querySelector('.conversation-preview-content').getBoundingClientRect();return b.left>=v.left&&b.right<=v.right;})()""")


@pytest.mark.parametrize('cockpit',['disabled'],indirect=True)
def test_notes_continue_after_the_same_file_is_opened_again(cockpit):
    js,wait,_=ready_document(cockpit)
    for count,token in enumerate(['D'*32,'E'*32],1):
        js('fixtures['+json.dumps(DOCUMENT_PATH)+'].document='+json.dumps(token))
        select_document(js,wait)
        # Another passage each time: the same one would open its own comment again.
        js(PRESS+"(()=>{const range=document.createRange(),line=document.querySelector('.conversation-preview-markdown p').firstChild;"
           "range.setStart(line,%d);range.setEnd(line,%d);getSelection().removeAllRanges();getSelection().addRange(range);})();"%(count*5,count*5+6)+RELEASE)
        add_quote(js,wait)
        assert js("document.querySelectorAll('.conversation-reply-note').length || Number(!document.querySelector('.conversation-reply-reference').hidden)")==count
        js("document.querySelector('.conversation-preview-close').click()")


@pytest.mark.parametrize('cockpit',['disabled'],indirect=True)
def test_a_comment_in_a_markdown_file_is_written_and_reopened_beside_the_passage(cockpit):
    js,wait,client=ready_document(cockpit)
    select_document(js,wait)
    assert not js("Boolean(document.querySelector('.document-quote-button,.document-note-button'))")
    covers="""(()=>{const a=document.querySelector('.conversation-preview .conversation-pdf-region-highlight').getBoundingClientRect(),r=document.createRange();
      r.selectNodeContents(document.querySelector('.conversation-preview-markdown p'));const b=r.getClientRects()[0];
      return ['left','top','width','height'].every(key=>Math.abs(a[key]-b[key])<1.5);})()"""
    assert js(covers)
    client.call('Input.insertText',text='Which file?')
    for kind in ('keyDown','keyUp'):
        client.call('Input.dispatchKeyEvent',type=kind,key='Enter',code='Enter',windowsVirtualKeyCode=13)
    wait("document.activeElement===promptInput")
    assert js('!'+BOX) and js("document.querySelector('.conversation-reply-chip').textContent")=='1 · '+PASSAGE
    assert js("readerReply.document.quotes.map(note=>[note.comment,Object.hasOwn(note,'mark')])")==[['Which file?',False]]
    # The number, and the chip after the file was closed and opened again, open the same box.
    js("document.querySelector('.conversation-preview button.conversation-pdf-region-tag').click()")
    assert js(BOX+".querySelector('textarea').value")=='Which file?'
    js("document.querySelector('.conversation-preview-close').click()")
    js("document.querySelector('.conversation-text a[data-local-path]').click()")
    wait("Boolean(document.querySelector('.conversation-preview button.conversation-pdf-region-tag'))")
    assert js(covers) and js('!'+BOX)
    js("document.querySelector('.conversation-reply-chip').click()")
    assert js(BOX+".querySelector('textarea').value")=='Which file?'


@pytest.mark.parametrize('cockpit',['disabled'],indirect=True)
def test_many_notes_without_comments_leave_with_a_message(cockpit):
    js,wait,_=ready_document(cockpit)
    select_document(js,wait)
    add_quote(js,wait)
    for start in range(5):
        js(PRESS+"""(()=>{const range=document.createRange(),line=document.querySelector('.conversation-preview-markdown p').firstChild;
          range.setStart(line,%d);range.setEnd(line,%d);getSelection().removeAllRanges();getSelection().addRange(range);})();"""%(start,start+8)+RELEASE)
        add_quote(js,wait)
    assert js("document.querySelectorAll('.conversation-reply-chip').length")==6
    js("promptInput.value='Check these';promptInput.dispatchEvent(new Event('input'));promptSendBtn.click()")
    wait("!promptBusy && packets.filter(p=>p.type==='submit-prompt').length===1")
    sent=js("packets.find(p=>p.type==='submit-prompt').data")
    assert sent.count('Quote: ')==6 and 'Instruction' not in sent and sent.endswith(' | Reply: Check these')


@pytest.mark.parametrize('cockpit',['disabled'],indirect=True)
def test_a_half_written_comment_waits_for_its_file(cockpit):
    js,wait,client=ready_document(cockpit)
    select_document(js,wait)
    wait('document.activeElement==='+BOX+".querySelector('textarea')")
    client.call('Input.insertText',text='Which fi')
    js("document.querySelector('.conversation-preview-close').click()")
    wait('!'+BOX)
    outside="document.body.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,button:0}));"
    # Another file, where a passage is selected and left without a word.
    first=js('fixtures['+json.dumps(DOCUMENT_PATH)+']')
    show=lambda file: js('fixtures['+json.dumps(DOCUMENT_PATH)+']='+json.dumps(file))
    show({**first,'text':'# Other\n\nOther words.','document_path':'/workspace/docs/other.md'})
    select_document(js,wait)
    assert js(BOX+".querySelector('textarea').value")==''
    js(outside);wait('!'+BOX)
    js("document.querySelector('.conversation-preview-close').click()")
    show(first)
    js(outside+"document.querySelector('.conversation-text a[data-local-path]').click()")
    wait('Boolean('+BOX+')')
    assert js(BOX+".querySelector('textarea').value")=='Which fi'
    js(BOX+".querySelector('.conversation-pdf-region-add').click()")
    assert js("[...document.querySelectorAll('.conversation-reply-note')].length")==1
    assert js("readerReply.document.quotes.map(note=>[note.path,note.text,note.comment])")==[[DOCUMENT_PATH,PASSAGE,'Which fi']]


@pytest.mark.parametrize('cockpit',['disabled'],indirect=True)
def test_long_notes_without_comments_leave_as_one_file_with_a_message(cockpit):
    path,words=DOCUMENT_PATH,'文を直す。'*300
    js,wait,_=ready_document(cockpit)
    js('fixtures['+json.dumps(path)+'].text='+json.dumps('# Rollout\n\n'+words+'\n\n'+words))
    js("""window.documentUploads=[];const normalFetch=window.fetch;
      window.fetch=(url,options)=>{
        if(url!=='/telemetry/prompt-attachment')return normalFetch(url,options);
        documentUploads.push(JSON.parse(options.body));
        return Promise.resolve(Response.json({path:'./.orrery-input-files/'+'a'.repeat(32)+'.txt'}));
      };Object.assign(currentAgents[0],{running:true,act_state:'wait'});""")
    for index in range(2):
        js("document.querySelector('.conversation-text a[data-local-path]').click()")
        wait("document.querySelectorAll('.conversation-preview-markdown p').length===2")
        js(PRESS+"(()=>{const range=document.createRange();range.selectNodeContents(document.querySelectorAll('.conversation-preview-markdown p')[%d]);"
           "getSelection().removeAllRanges();getSelection().addRange(range);})();"%index+RELEASE)
        add_quote(js,wait)
        # Alone it leaves as a plain quote, cut to what the terminal takes, and says so.
        if not index:
            assert js("document.querySelector('.conversation-note-delivery').textContent")=='Quote shortened'
    js("promptInput.value='Check these';promptInput.dispatchEvent(new Event('input'))")
    assert 'one text file' in js("document.querySelector('.conversation-note-delivery').textContent")
    # Enter sends them as the button does, once.
    js('sendPrompt({fromEnter:true});sendPrompt({fromEnter:true})')
    wait("!promptBusy && packets.filter(p=>p.type==='submit-prompt').length===1")
    assert js('documentUploads.length')==1
    notes=base64.b64decode(js('documentUploads[0].data')).decode()
    assert notes.count(words)==2 and 'Instruction' not in notes and notes.endswith('Reply: "Check these"\n')


@pytest.mark.parametrize('cockpit',['disabled'],indirect=True)
def test_a_comment_on_another_machines_file_goes_in_the_message(cockpit):
    js,wait,client=ready_document(cockpit)
    js("window.localDocumentNotesOrigin=()=>false;promptInput.value='First. '")
    select_document(js,wait)
    wait('document.activeElement==='+BOX+".querySelector('textarea')")
    client.call('Input.insertText',text='Which file?')
    js(BOX+".querySelector('.conversation-pdf-region-add').click()")
    wait('document.activeElement===promptInput&&!'+BOX)
    assert js('promptInput.value')=='First.\nWhich file?'
    assert js('[readerReply.document.quotes===undefined,readerReply.document.text]')==[True,PASSAGE]


@pytest.mark.parametrize('cockpit',['disabled'],indirect=True)
def test_only_a_single_quote_without_a_comment_gives_way_to_one_from_elsewhere(cockpit):
    js,wait,_=ready_document(cockpit)
    chips="[...document.querySelectorAll('.conversation-reply-chip')].map(chip=>chip.textContent)"
    def quote_message(comment=''):
        js(PRESS+"(()=>{const range=document.createRange();range.selectNodeContents(document.querySelector('.conversation-text a[data-local-path]'));"
           "getSelection().removeAllRanges();getSelection().addRange(range);})();"+RELEASE)
        add_quote(js,wait,comment)
    quote_message()
    assert js(chips)==['1 · Rollout']
    select_document(js,wait)
    add_quote(js,wait)
    assert js(chips)==['1 · '+PASSAGE]
    js("document.querySelector('.conversation-preview-close').click()")
    quote_message('Which one?')
    assert js(chips)==['1 · Rollout']
    select_document(js,wait)
    wait('document.activeElement==='+BOX+".querySelector('textarea')")
    js(ADD)
    assert js(chips)==['1 · Rollout'] and js('Boolean('+BOX+')') and 'Remove the previous reference' in js('toastEl.textContent')
