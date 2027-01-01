"""Inert GFM tables in the real reader, including copy and terminal search."""
import sys,json,time
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_conversation_review_regressions import cockpit,stable_roster
TABLE='前の段落\n\n| | 公式ベンチ | 補助の測定 |\n|---|:---:|---:|\n| 日本語 | 123 | 456 |\n| literal | <img src=x onerror=alert(1)> | [link](https://example.invalid) |\n\n後の段落'


def prepare(cockpit,text=TABLE,provider='codex'):
    js,wait,client,requests,enable=cockpit
    stable_roster(js);enable(count=1);js('conversationView.close()')
    js('window.originalMessage='+json.dumps(text)+';OrreryConversationSource.Source.prototype.read=async()=>({provider:'+json.dumps(provider)+",events:[{id:'table',kind:'text',role:'assistant',text:originalMessage}],after:'one'});conversationView.open()")
    wait("document.querySelector('[data-event-id=table]')!==null")
    return js,wait,client


@pytest.mark.parametrize('provider',['codex','claude','dsh','hermes'])
def test_table_is_text_only_and_surrounding_paragraphs_stay(cockpit,provider):
    js,wait,client=prepare(cockpit,provider=provider)
    assert js("document.querySelectorAll('.conversation-text table').length")==1
    assert js("[...document.querySelectorAll('th')].map(e=>e.textContent)")==['','公式ベンチ','補助の測定']
    assert js("document.querySelectorAll('.conversation-text img,.conversation-text script').length")==0
    assert js("[...document.querySelectorAll('.conversation-text a')].map(a=>a.href)")==['https://example.invalid/']
    assert js("[...document.querySelectorAll('.conversation-text > p')].map(p=>p.textContent)")==['前の段落','後の段落']
    assert js("document.querySelector('thead th:last-child').style.textAlign")=='right'


def test_strict_parser_rejects_malformed_fenced_indented_and_plain_pipe_text(cockpit):
    js,wait,client=prepare(cockpit)
    cases=['a | b\nnot a delimiter\nx | y','| a | b |\n|---|---|\n| mismatch |','```md\n|a|b|\n|---|---|\n|x|y|\n```','~~~~\n|a|b|\n|---|---|\n~~~~','    |a|b|\n    |---|---|','|a|b|\n|:|:|']
    for text in cases:assert js('OrreryConversationMarkdown.parse('+json.dumps(text)+").every(b=>b.kind==='text')"),text
    assert js("OrreryConversationMarkdown.parse('|a|b|\\n|---|---|\\n|left\\\\|right|tail|')[0].rows[0][0]")=='left|right'
    assert js("OrreryConversationMarkdown.parse('|a|\\n|---|\\n|b|')[0].header")==['a']
    # GFM: one hyphen is enough for a delimiter cell (with or without colons).
    for text in ['|a|b|\n|--|---|\n|x|y|','|a|b|\n|:-|-:|\n|x|y|','a|b\n-|-\nx|y']:
        assert js('OrreryConversationMarkdown.parse('+json.dumps(text)+").some(b=>b.kind==='table')"),text


def test_copy_button_uses_original_markdown_without_terminal_jump(cockpit):
    js,wait,client=prepare(cockpit)
    js("window.copied=null;Object.defineProperty(navigator,'clipboard',{value:{writeText:async text=>copied=text},configurable:true});document.querySelector('.conversation-table-copy').click()")
    wait('copied!==null')
    assert js('copied')==TABLE[TABLE.index('|'):TABLE.index('\n\n後')+1]
    time.sleep(.65)
    # Any terminal search result (all six states) would show in the toolbar.
    toolbar=js("document.querySelector('.conversation-toolbar').textContent")
    assert 'Keep reading history here' not in toolbar and 'Terminal changed' not in toolbar and 'Matching message shown' not in toolbar,toolbar
    assert js("packets.filter(p=>p.type==='input')")==[]


def test_table_cell_jump_searches_original_message(cockpit):
    js,wait,client=prepare(cockpit)
    js("window.searched=null;OrreryConversationTerminal.find=(...args)=>{searched=args;return {state:'absent'}}")
    # Use the real terminal adapter and its original text rather than DOM text.
    js("{const p=panes.get('%901');p.meta.alternateOn=false;p._wheelAlternate=false;writePaneOutput(p,{snapshot:true,data:('earlier\\r\\n'.repeat(20))+originalMessage.replace(/\\n/g,'\\r\\n')+('\\r\\nlater'.repeat(80))})}")
    wait("!hostSnapshotPending(panes.get('%901').host)")
    js("document.querySelector('td').click()")
    wait("panes.get('%901').term.getSelection().includes('公式ベンチ')")
    assert js("panes.get('%901').term.getSelection().includes('|---|:---:|---:|')")
    assert js("packets.filter(p=>p.type==='input')")==[]


def test_intelligent_ui_is_local_opt_in_and_does_not_jump_or_render_other_records(cockpit):
    js,wait,client,requests,enable=cockpit
    stable_roster(js);enable(count=1);js('conversationView.close()')
    payload={"version":1,"type":"slider","title":"調整","label":"強度","unit":"%","min":0,"max":10,"step":1,"value":3}
    text='Before\n\n```orrery-ui\n'+json.dumps(payload,ensure_ascii=False)+'\n```\n\nAfter'
    records=[
        dict(id='interactive',kind='text',role='assistant',text=text,truncated=False),
        dict(id='partial',kind='text',role='assistant',text=text.split('\n```\n')[0],truncated=False),
        dict(id='shortened',kind='text',role='assistant',text=text,truncated=True),
        dict(id='update',kind='text',role='assistant',text=text,truncated=False,variant='update'),
        dict(id='unknown',kind='text',role='assistant',text=text),
        dict(id='malformed',kind='text',role='assistant',text='\n```orrery-ui\n{"version":1}\n```',truncated=False),
    ]
    js("localStorage.removeItem('orrery.reader-intelligent-ui.v1');window.widgetRows="+json.dumps(records)+
       ";window.widgetReads=0;OrreryConversationSource.Source.prototype.read=async()=>{widgetReads++;return {provider:'codex',mode:'snapshot',events:widgetRows,after:'one'}};conversationView.open()")
    row="document.querySelector('[data-event-id=interactive] .conversation-text')"
    marker="[data-orrery-intelligent-ui]"
    wait("Boolean("+row+"?.querySelector('.conversation-code[data-language=orrery-ui]'))")
    assert js("!document.querySelector('#readerIntelligentUI').checked&&!document.querySelector('"+marker+"')")
    js("window.keptProse="+row+".querySelector('p');window.keptFence="+row+".querySelector('.conversation-code');"
       "window.widgetJumps=0;OrreryConversationTerminal.find=(...args)=>{widgetJumps++;return {state:'absent'}};"
       "window.toggleWidget=on=>{const input=document.querySelector('#readerIntelligentUI');input.checked=on;input.dispatchEvent(new Event('change'));};"
       "window.readsBefore=widgetReads;toggleWidget(true);window.toggleReadDelta=widgetReads-readsBefore")
    wait("Boolean("+row+"?.querySelector('"+marker+"'))")
    assert js("toggleReadDelta===0&&keptProse==="+row+".querySelector('p')")
    assert js("document.querySelectorAll('"+marker+"').length")==1
    assert js(row+".getAttribute('role')") is None
    assert js("Boolean(document.querySelector('[data-event-id=interactive] .conversation-intelligent-jump'))")
    js("(()=>{window.slider="+row+".querySelector('"+marker+" input[type=range]');"
       "const set=window.setTimeout,clear=window.clearTimeout;let pending=null;window.jumpScheduled=0;window.jumpCleared=0;"
       "window.setTimeout=(fn,ms,...args)=>{const id=set.call(window,fn,ms,...args);if(ms===600){pending=id;jumpScheduled++;}return id;};"
       "window.clearTimeout=id=>{if(pending!==null&&id===pending)jumpCleared++;return clear.call(window,id);};"
       "try{keptProse.click();slider.value='7';slider.dispatchEvent(new Event('input',{bubbles:true}));slider.click();"
       "slider.dispatchEvent(new KeyboardEvent('keydown',{key:' ',bubbles:true,cancelable:true}));}"
       "finally{window.setTimeout=set;window.clearTimeout=clear;}})()")
    assert js("jumpScheduled===1&&jumpCleared>=1")
    assert js(row+".querySelector('"+marker+" output').textContent")=='7 %'
    assert js(row+".querySelector('"+marker+" progress').value")==7
    time.sleep(.7)
    assert js("widgetJumps===0&&packets.filter(p=>p.type==='input').length===0")
    js("window.readsBefore=widgetReads;toggleWidget(false);window.toggleReadDelta=widgetReads-readsBefore")
    assert js("toggleReadDelta===0&&!document.querySelector('"+marker+"')")
    assert js("keptProse==="+row+".querySelector('p')&&keptFence==="+row+".querySelector('.conversation-code')")
    assert js(row+".getAttribute('role')")=='button'
    assert js("!document.querySelector('[data-event-id=interactive] .conversation-intelligent-jump')")
    # A denied OFF write must not leave the existing saved '1' active in this window.
    js('toggleWidget(true)')
    assert js("Boolean("+row+".querySelector('"+marker+"'))")
    js("(()=>{const saved=Storage.prototype.setItem;Storage.prototype.setItem=function(key,value){if(key==='orrery.reader-intelligent-ui.v1')throw new Error('Fixture storage denied');return saved.call(this,key,value)};try{toggleWidget(false);}finally{Storage.prototype.setItem=saved;}})()")
    assert js("localStorage.getItem('orrery.reader-intelligent-ui.v1')==='1'&&window.OrreryReaderIntelligentUIDenied===true&&!document.querySelector('#readerIntelligentUI').checked")
    assert js("!document.querySelector('"+marker+"')")
    js('toggleWidget(false)')
    assert js("localStorage.getItem('orrery.reader-intelligent-ui.v1')==='0'&&window.OrreryReaderIntelligentUIDenied!==true")

    # A write that returns normally but is ignored is not a saved preference.
    js("""window.dropWidgetWrite=on=>{const saved=Storage.prototype.setItem;
      Storage.prototype.setItem=function(key,value){if(key==='orrery.reader-intelligent-ui.v1')return;return saved.call(this,key,value)};
      try{toggleWidget(on);}finally{Storage.prototype.setItem=saved;}};toggleWidget(true);""")
    assert js("Boolean("+row+".querySelector('"+marker+"'))")
    js('dropWidgetWrite(false)')
    assert js("localStorage.getItem('orrery.reader-intelligent-ui.v1')==='1'&&window.OrreryReaderIntelligentUIDenied===true&&!document.querySelector('#readerIntelligentUI').checked")
    assert js("!document.querySelector('"+marker+"')&&keptFence==="+row+".querySelector('.conversation-code')")
    js('toggleWidget(false)')
    assert js("localStorage.getItem('orrery.reader-intelligent-ui.v1')==='0'&&window.OrreryReaderIntelligentUIDenied!==true")
    js('dropWidgetWrite(true)')
    assert js("localStorage.getItem('orrery.reader-intelligent-ui.v1')==='0'&&window.OrreryReaderIntelligentUIDenied===true&&!document.querySelector('#readerIntelligentUI').checked")
    assert js("!document.querySelector('"+marker+"')")
    js('toggleWidget(true)')
    assert js("localStorage.getItem('orrery.reader-intelligent-ui.v1')==='1'&&window.OrreryReaderIntelligentUIDenied!==true&&Boolean("+row+".querySelector('"+marker+"'))")
    js('toggleWidget(false)')
    assert js("localStorage.getItem('orrery.reader-intelligent-ui.v1')==='0'&&!document.querySelector('"+marker+"')")



def test_intelligent_ui_reader_quota_keeps_old_rows_and_literal_fallback(cockpit):
    js,wait,client,requests,enable=cockpit
    stable_roster(js);enable(count=1);js('conversationView.close()')
    payload={"version":1,"type":"slider","title":"quota","label":"level","unit":"%","min":0,"max":10,"step":1,"value":3}
    fence='\n\n```orrery-ui\n'+json.dumps(payload)+'\n```'
    def record(i,count):
        return dict(id='cap'+str(i),role='assistant',kind='text',text='Before'+fence*count+'\n\nAfter',truncated=False)
    records=[record(i,count) for i,count in enumerate([3,4,4,4,4,4])]
    marker='[data-orrery-intelligent-ui]'
    count="document.querySelectorAll('"+marker+"').length"
    js("localStorage.removeItem('orrery.reader-intelligent-ui.v1');window.capInitial="+json.dumps(records)+
       ";window.capRows=capInitial.slice();OrreryConversationSource.Source.prototype.read=async()=>({provider:'codex',mode:'snapshot',events:capRows,after:'one'});conversationView.open()")
    wait("Boolean(document.querySelector('[data-event-id=cap5]'))")
    assert js(count)==0
    js("window.capAPI=OrreryConversationIntelligentUI;window.capMarkdown=OrreryConversationMarkdown;"
       "window.capParses=0;window.capLimits=[];"
       "window.OrreryConversationIntelligentUI={...capAPI,parse(value){capParses++;return capAPI.parse(value)}};"
       "window.OrreryConversationMarkdown={...capMarkdown,renderDocument(text,host,opts){if(opts?.intelligentUI===true)capLimits.push(opts.intelligentUIWidgetLimit);return capMarkdown.renderDocument(text,host,opts)}};"
       "window.capRow0=document.querySelector('[data-event-id=cap0]');window.capProse=capRow0.querySelector('p');"
       "window.capRaw=capRow0.querySelector('.conversation-code');"
       "window.capToggle=on=>{const input=document.querySelector('#readerIntelligentUI');input.checked=on;input.dispatchEvent(new Event('change'));}")
    try:
        js('capToggle(true)')
        assert js(count)==16
        assert js('capParses')==16 and js('capLimits')==[4,4,4,4,1]
        assert js("document.querySelectorAll('[data-event-id=cap4] .conversation-code[data-language=orrery-ui]').length")==3
        assert js("document.querySelectorAll('[data-event-id=cap5] .conversation-code[data-language=orrery-ui]').length")==4
        js("(()=>{window.capKept=capRow0.querySelector('"+marker+"');const input=capKept.querySelector('input[type=range]');input.value='7';input.dispatchEvent(new Event('input',{bubbles:true}))})()")
        js("capRows.push("+json.dumps(record(6,4))+");conversationView.refresh()")
        wait("Boolean(document.querySelector('[data-event-id=cap6]'))")
        assert js(count)==16 and js('capParses')==16 and js('capLimits')==[4,4,4,4,1]
        assert js("capKept===document.querySelector('[data-event-id=cap0] "+marker+"')&&capKept.querySelector('output').textContent==='7 %'")
        # Old projected rows are retained; only actual removal releases slots.
        js("capRows=capRows.filter(row=>row.id==='cap0'||row.id==='cap6');conversationView.refresh()")
        wait("!document.querySelector('[data-event-id=cap5]')")
        assert js(count)==3 and js('capParses')==16
        js("capRows.push("+json.dumps(record(7,4))+");conversationView.refresh()")
        wait("Boolean(document.querySelector('[data-event-id=cap7] "+marker+"'))")
        assert js(count)==7 and js('capParses')==20
        assert js("capKept===document.querySelector('[data-event-id=cap0] "+marker+"')&&capKept.querySelector('output').textContent==='7 %'")
        # Disabling restores the exact original code/prose, without parser work.
        js('capToggle(false)')
        assert js(count)==0 and js('capParses')==20
        assert js("capProse===capRow0.querySelector('p')&&capRaw===capRow0.querySelector('.conversation-code')")
        js('capToggle(true)')
        assert js(count)==11 and js('capParses')==31
        # Closing clears retained and staged claims; opening a fresh full window
        # obeys the same cap during recorded draw, before rows enter the live DOM.
        js('conversationView.close();capRows=capInitial.slice();conversationView.open()')
        wait("Boolean(document.querySelector('[data-event-id=cap5]'))")
        assert js(count)==16 and js('capParses')==47
        assert js('capLimits.slice(-5)')==[4,4,4,4,1]
    finally:
        js('window.OrreryConversationIntelligentUI=capAPI;window.OrreryConversationMarkdown=capMarkdown')




def test_intelligent_ui_find_reads_literal_source_and_preserves_selection_and_quote(cockpit):
    js,wait,client,requests,enable=cockpit
    stable_roster(js);enable(count=1);js('conversationView.close()')
    payload={"version":1,"type":"slider","title":"findable","label":"level","unit":"%","min":0,"max":10,"step":1,"value":3}
    text='Before\n\n```orrery-ui\n'+json.dumps(payload)+'\n```\n\nAfter'
    def record(i):
        return dict(id='find-'+str(i),role='assistant',kind='text',text=text,truncated=False,ts='2026-12-30T00:00:00Z')
    marker='[data-orrery-intelligent-ui]'
    row="document.querySelector('[data-event-id=find-1] .conversation-text')"
    count="document.querySelectorAll('"+marker+"').length"
    quote="document.querySelector('.conversation-pdf-region-editor[aria-label=\"Comment for the quote\"]:not([hidden])')"
    js("localStorage.removeItem('orrery.reader-intelligent-ui.v1');window.findRows=["+json.dumps(record(1))+"];"
       "OrreryConversationSource.Source.prototype.read=async()=>({provider:'codex',mode:'snapshot',events:findRows,after:'one'});"
       "window.sourceFinds=[];OrreryConversationSource.Source.prototype.find=async(name,query)=>{sourceFinds.push(query.words);return {hits:[{id:'find-1',role:'assistant',excerpt:query.words,ts:'2026-12-30T00:00:00Z'}],read:findRows.length,before:null,since:null}};conversationView.open()")
    wait("Boolean("+row+"?.querySelector('.conversation-code'))")
    js("window.findRaw="+row+".querySelector('.conversation-code');window.findProse="+row+".querySelector('p');"
       "window.findToggle=on=>{const setting=document.querySelector('#readerIntelligentUI');setting.checked=on;setting.dispatchEvent(new Event('change'));};findToggle(true)")
    assert js(count)==1
    # Exercise the existing Mac shortcut contract even in a Linux browser;
    # the focus and modifier key event themselves are native CDP input.
    js("window.findPlatform=Object.getOwnPropertyDescriptor(navigator,'platform');Object.defineProperty(navigator,'platform',{configurable:true,value:'MacIntel'});"+row+".querySelector('input[type=range]').focus()")
    try:
        assert js("document.activeElement==="+row+".querySelector('input[type=range]')")
        client.call('Input.dispatchKeyEvent', type='keyDown', key='f', code='KeyF', windowsVirtualKeyCode=70, modifiers=4)
        client.call('Input.dispatchKeyEvent', type='keyUp', key='f', code='KeyF', windowsVirtualKeyCode=70, modifiers=4)
        wait("Boolean(document.querySelector('.conversation-find.open input'))&&document.activeElement===document.querySelector('.conversation-find.open input')")
    finally:
        js("if(findPlatform)Object.defineProperty(navigator,'platform',findPlatform);else delete navigator.platform;delete window.findPlatform")
    assert js(count)==1 and js("sourceFinds.length===0")
    js("window.findField=document.querySelector('.conversation-find.open input');findField.value='version';findField.dispatchEvent(new Event('input',{bubbles:true}))")
    assert js(count)==0 and js("findRaw==="+row+".querySelector('.conversation-code')&&findRaw.textContent.includes('version')")
    wait("Boolean(document.querySelector('.conversation-find-hit[data-id=find-1]'))")
    assert js('sourceFinds')==['version']
    js("document.querySelector('.conversation-find-hit[data-id=find-1]').click()")
    wait("document.querySelector('.conversation-find-list').hidden")
    js("findToggle(false);findToggle(true);findRows.push("+json.dumps(record(2))+");conversationView.refresh()")
    wait("Boolean(document.querySelector('[data-event-id=find-2]'))")
    assert js(count)==0  # No projection even for a newly recorded complete answer during Find.
    # Set the input's value before creating the document Selection. A focused
    # input can otherwise collapse it before the Reader sees the input event.
    js("(()=>{findField.value='';findField.blur();const range=document.createRange(),selection=getSelection();range.selectNodeContents(findRaw.querySelector('pre'));selection.removeAllRanges();selection.addRange(range);window.chosenRaw=selection.toString();window.chosenPre=selection.rangeCount===1&&!selection.isCollapsed&&selection.getRangeAt(0).intersectsNode(findRaw)&&findRaw.isConnected&&!findRaw.hidden;findField.dispatchEvent(new Event('input',{bubbles:true}));})()")
    assert js("chosenPre&&chosenRaw.includes('version')&&!getSelection().isCollapsed&&getSelection().toString()===chosenRaw&&findRaw==="+row+".querySelector('.conversation-code')")
    assert js(count)==1 and js("Boolean(document.querySelector('[data-event-id=find-2] "+marker+"'))")
    js("getSelection().removeAllRanges();findToggle(false);findToggle(true)")
    assert js(count)==2
    # A generated widget row cannot acquire a source quote, even in its prose.
    js("(()=>{const range=document.createRange(),selection=getSelection();range.selectNodeContents(findProse);selection.removeAllRanges();selection.addRange(range);document.dispatchEvent(new KeyboardEvent('keyup',{key:'Shift',bubbles:true}));})()")
    js("new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true))))")
    assert not js("Boolean("+quote+")")
    # OFF restores the original source and existing quote editing. A draft mark
    # keeps this particular row raw on the next opt-in, even after selection ends.
    js("getSelection().removeAllRanges();findToggle(false);(()=>{const range=document.createRange(),selection=getSelection();range.selectNodeContents(findProse);selection.addRange(range);document.dispatchEvent(new KeyboardEvent('keyup',{key:'Shift',bubbles:true}));})()")
    wait("Boolean("+quote+")")
    js("(()=>{const input="+quote+".querySelector('textarea');input.value='Keep this draft';input.dispatchEvent(new Event('input',{bubbles:true}));findToggle(true);})()")
    assert js(count)==1 and js("findRaw==="+row+".querySelector('.conversation-code')&&findProse==="+row+".querySelector('p')")
    assert js(quote+".querySelector('textarea').value")=='Keep this draft'
    assert js("packets.filter(p=>p.type==='input').length===0")


def test_intelligent_ui_claude_recovery_requires_explicit_completeness(cockpit):
    js,wait,client,requests,enable=cockpit
    stable_roster(js);enable(count=1);js('conversationView.close()')
    payload={"version":1,"type":"slider","title":"reuse","label":"level","unit":"%","min":0,"max":10,"step":1,"value":3}
    text='```orrery-ui\n'+json.dumps(payload)+'\n```'
    records=[
        dict(id='10:20:0',role='assistant',kind='text',text=text,truncated=False,ts='2026-12-30T00:00:00Z'),
        dict(id='11:21:0',role='assistant',kind='text',text='Unchanged companion',truncated=False,ts='2026-12-30T00:00:01Z'),
    ]
    marker='[data-orrery-intelligent-ui]'
    row="document.querySelector('[data-event-id=\"10:20:0\"]')"
    companion="document.querySelector('[data-event-id=\"11:21:0\"]')"
    js("localStorage.setItem('orrery.reader-intelligent-ui.v1','1');window.reuseRows="+json.dumps(records)+
       ";window.reuseRewrite=false;window.reuseRejected=0;window.reuseRecovery=0;"
       "OrreryConversationSource.Source.prototype.read=async(name,opts)=>{"
       "if(reuseRewrite&&opts.after&&!reuseRejected){reuseRejected++;throw Object.assign(new Error('Rewritten'),{code:'history_changed'});}"
       "if(reuseRewrite&&!opts.after)reuseRecovery++;"
       "return {provider:'claude',mode:'cursor',binding_id:'a'.repeat(24),events:opts.after?[]:reuseRows,after:'b'.repeat(24)+(reuseRewrite?':11:0:0':':10:0:0')};};conversationView.open()")
    wait("Boolean("+row+"?.querySelector('"+marker+"'))")
    js("window.reuseOld="+row+";window.reuseCompanion="+companion+";reuseRows[0]={...reuseRows[0]};delete reuseRows[0].truncated;reuseRewrite=true;conversationView.refresh()")
    wait("Boolean("+row+"?.querySelector('.conversation-code[data-language=orrery-ui]'))")
    # The unchanged adjacent row proves that this was reconciliation, not a
    # wholesale clear/reopen that would hide stale widget reuse.
    assert js("reuseRecovery===1&&reuseRejected===1&&reuseCompanion==="+companion+"&&reuseOld!=="+row)
    assert not js("Boolean(document.querySelector('"+marker+"'))")



@pytest.mark.parametrize('width',[900,390])
def test_wide_table_scrolls_inside_reader(cockpit,width):
    text='|'+ '|'.join('日本語の長い列名'+str(i) for i in range(12))+'|\n|'+'|'.join(['---']*12)+'|\n|'+'|'.join(['長い測定結果の文字列']*12)+'|'
    js,wait,client=prepare(cockpit,text)
    client.call('Emulation.setDeviceMetricsOverride',width=width,height=844,deviceScaleFactor=1,mobile=False);time.sleep(.2)
    assert js("(()=>{const e=document.querySelector('.conversation-table-scroll');return e.scrollWidth>e.clientWidth&&e.getBoundingClientRect().right<=document.querySelector('.conversation-scroll').getBoundingClientRect().right})()")
    js("document.querySelector('.conversation-table-scroll').scrollLeft=100")
    assert js("document.querySelector('.conversation-table-scroll').scrollLeft")>0
