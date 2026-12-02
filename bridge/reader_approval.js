/* Presentation and candidate detection only; the bridge owns approval parsing. */
(function(root){
  'use strict';
  const CLOSED_DISMISS_MS=1800;
  function mount({screen,getPane,getPanes,send,openTerminal}){
    const rows=new Map();let sequence=0,painted=null;
    const bar=document.createElement('section');bar.className='reader-approval';bar.hidden=true;bar.tabIndex=-1;
    bar.setAttribute('aria-label','Approval');
    const toggle=document.createElement('button');toggle.type='button';toggle.className='reader-approval-toggle';
    toggle.setAttribute('aria-expanded','false');toggle.setAttribute('aria-live','polite');
    const details=document.createElement('div');details.className='reader-approval-details';details.hidden=true;
    details.id='reader-approval-details';toggle.setAttribute('aria-controls',details.id);
    const mainCopy=document.createElement('span');mainCopy.className='reader-approval-main-copy';
    const mainTitle=document.createElement('strong');mainTitle.className='reader-approval-main-title';
    const summary=document.createElement('span');summary.className='reader-approval-summary';
    const fold=document.createElement('span');fold.className='reader-approval-fold';
    mainCopy.append(mainTitle,summary);toggle.append(mainCopy,fold);
    const eyebrow=document.createElement('div');eyebrow.className='reader-approval-eyebrow';
    const dot=document.createElement('span');dot.className='reader-approval-dot';dot.setAttribute('aria-hidden','true');
    const eyebrowLabel=document.createElement('span'),kindLabel=document.createElement('span');kindLabel.className='reader-approval-kind';
    eyebrow.append(dot,eyebrowLabel,kindLabel);
    const title=document.createElement('h2');title.className='reader-approval-title';
    const lead=document.createElement('p');lead.className='reader-approval-lead';
    const label=document.createElement('div');label.className='reader-approval-label';
    const reason=document.createElement('p');reason.className='reader-approval-reason';
    const full=document.createElement('pre');full.className='reader-approval-full';
    const after=document.createElement('p');after.className='reader-approval-question';
    const foot=document.createElement('p');foot.className='reader-approval-foot';
    const setText=(node,value)=>{value=value||'';if(node.textContent!==value)node.textContent=value;node.hidden=!value;};
    // These are presentation fields of an already validated bridge response.
    // No text here authorizes a choice or supplies keys.
    function requestCopy(data){
      const lines=(data.body||'').split('\n');
      if(data.kind==='read')return {kind:'Claude · Read',title:lines[0],target:lines[1],after:lines[2],
        summary:'Read · '+(lines[1]||'').slice(5,-1).split(/[\\/]/).pop()};
      if(data.kind==='mcp')return {kind:'Codex · MCP tool',title:lines[0]?.startsWith('Allow the orrery-mail ')?'Allow a Mail tool?':'Allow a tool?',
        lead:lines[0],label:'Arguments',target:lines.slice(1).join('\n'),summary:'MCP tool · '+(data.summary||'').split('(')[0]};
      if(data.kind==='command')return {kind:'Codex · Local environment',title:'Run outside the sandbox?',lead:lines[0],
        label:'Reason',reason:lines[2]?.slice(8),target:lines[3],summary:'Command · '+(lines[3]||'').split(/[\\/]/).pop()};
      return {kind:'Request incomplete',title:'Review this request in Terminal',summary:'Complete request unavailable',
        lead:'The complete request and its choices are not available here.'};
    }
    const choices=document.createElement('div');choices.className='reader-approval-choices';
    const status=document.createElement('div');status.className='reader-approval-status';status.setAttribute('role','status');
    const terminal=document.createElement('button');terminal.type='button';terminal.className='reader-approval-terminal';terminal.textContent='Open terminal to review';
    terminal.onclick=()=>openTerminal();
    details.append(eyebrow,title,lead,label,reason,full,after,choices,foot);bar.append(details,toggle,status,terminal);screen.append(bar);
    // These controls own their keys and must never focus the terminal beneath.
    for(const kind of ['pointerdown','mousedown','keydown','keyup'])bar.addEventListener(kind,event=>event.stopPropagation());
    function active(){return getPane();}
    function record(p){
      let row=rows.get(p);
      if(!row){row={pane:p,state:'none',open:false,seen:'',candidate:null,inspectionUnavailable:false,pending:null,dirty:false,data:{},timer:null,closeTimer:null};rows.set(p,row);}
      return row;
    }
    function clearCloseTimer(row){
      if(row.closeTimer!==null){clearTimeout(row.closeTimer);row.closeTimer=null;}
    }
    function restoreReaderFocus(row){
      if(active()!==row.pane||!bar.contains(document.activeElement))return true;
      if(!visible(row.pane))return false;
      const scope=row.pane.host.closest('.split-cell')||screen;
      const reader=scope.querySelector('.conversation-panel:not([hidden]) .conversation-scroll');
      if(!reader)return false;
      reader.focus({preventScroll:true});
      return document.activeElement===reader;
    }
    function clearDismissed(row){
      row.state='none';row.open=false;row.data={};row.dirty=false;row.inspectionUnavailable=false;
      painted=null;
    }
    function dismissClosed(row){
      clearCloseTimer(row);
      if(row.state!=='closed'||row.pending||row.data.logWarning||!restoreReaderFocus(row))return;
      clearDismissed(row);paint();
    }
    function dismissUnavailable(row){
      // Only dismiss an inspection failure after the candidate disappears.
      // Ambiguous submitted answers and receipt warnings must stay visible.
      if(row.state!=='unavailable'||!row.inspectionUnavailable||row.candidate!==false||row.pending||row.data.logWarning||
        !row.pane.host.isConnected||row.pane.host.dataset.snapshot==='pending'||!restoreReaderFocus(row))return;
      clearDismissed(row);
    }
    function visible(p){
      if(!p)return false;
      const cell=p.host.closest('.split-cell');
      return (cell||screen).classList.contains('conversation-open');
    }
    function focusBar(){bar.focus({preventScroll:true});}
    function paint(){
      const p=active(),row=p&&rows.get(p);
      bar.hidden=!row||row.state==='none'||!visible(p);
      if(bar.hidden){painted=null;return;}
      const data=row.data,signature=[row,row.state,row.open,data.token,data.message,data.logWarning,row.pending?.id];
      if(painted&&signature.every((v,i)=>v===painted[i]))return;
      painted=signature;
      const hadFocus=bar.contains(document.activeElement);
      const focusedChoice=document.activeElement.dataset?.choice;
      if(focusedChoice)row.focusChoice=focusedChoice;
      const copy=requestCopy(data);
      setText(mainTitle,row.state==='ready'?'Approval needed':row.state==='sending'?'Sending response…':data.message||'Approval needs terminal review');
      setText(summary,copy.summary);
      setText(fold,row.open?'Hide details ▴':'Show details ▾');
      toggle.title=mainTitle.textContent+' · '+(data.summary||copy.summary);toggle.setAttribute('aria-expanded',String(row.open));
      details.hidden=!row.open;
      setText(eyebrowLabel,row.state==='ready'?'Approval needed':row.state==='sending'?'Response pending':row.state==='sent'||row.state==='closed'?'Response sent':'Terminal review');
      setText(kindLabel,copy.kind);setText(title,copy.title);setText(lead,copy.lead);
      setText(label,copy.label);setText(reason,copy.reason);setText(full,copy.target);setText(after,copy.after);
      setText(foot,data.kind&&row.state!=='ready'?data.message:'');
      choices.replaceChildren();
      if(row.open&&row.state==='ready')for(const choice of data.choices||[]){
        const button=document.createElement('button');button.type='button';
        const key=document.createElement('kbd');key.setAttribute('aria-hidden','true');
        key.textContent=data.kind==='command'?['Y','P','Esc'][choice.id-1]:String(choice.id);
        const choiceCopy=document.createElement('span');choiceCopy.className='reader-approval-choice-copy';
        choiceCopy.textContent=data.kind==='command'?choice.label.replace(/ \(y\)$| \(p\)$| \(esc\)$/,''):choice.label;
        button.append(key,choiceCopy);button.title=choice.label;
        button.className='reader-approval-choice';button.dataset.choice=String(choice.id);
        if(choice.id===data.default){button.classList.add('is-once');button.setAttribute('aria-label',choice.label+' · Allow once');}
        button.disabled=Boolean(row.pending);button.onclick=()=>answer(row,choice.id);choices.append(button);
      }
      status.textContent=data.logWarning?'Response log could not be saved.':'';
      terminal.hidden=row.state==='ready'||row.state==='sending'||(row.state==='closed'&&!data.logWarning);
      if(hadFocus){
        const target=row.open&&row.state==='ready'&&!row.pending?choices.querySelector(row.wantDefaultFocus?'.is-once':'[data-choice=\"'+row.focusChoice+'\"]'):null;
        if(target){target.focus({preventScroll:true});row.wantDefaultFocus=false;}else focusBar();
      }
    }
    toggle.onclick=()=>{
      const row=active()&&rows.get(active());if(!row)return;
      row.open=!row.open;row.wantDefaultFocus=row.open;paint();
      if(row.open&&row.state==='refused'&&row.data.retryable)transmit(row,{type:'approval-inspect'});
      if(row.open&&row.state==='ready')choices.querySelector('.is-once')?.focus({preventScroll:true});
      else toggle.focus({preventScroll:true});
    };
    function transmit(row,payload){
      clearCloseTimer(row);
      const id='approval-'+(++sequence);row.pending={id,type:payload.type};paint();
      const failed=()=>{
        const wasUnknown=['unknown','sent','sending'].includes(row.state);
        row.pending=null;row.state=payload.type==='approval-answer'||wasUnknown?'unknown':'unavailable';
        row.inspectionUnavailable=payload.type==='approval-inspect'&&!wasUnknown;
        row.data={...row.data,message:row.state==='unknown'?'Outcome unknown — check terminal':'Pane unavailable'};
        dismissUnavailable(row);paint();
      };
      if(!send({...payload,paneId:row.pane.meta.paneId,session:row.pane.session,requestId:id})){failed();return;}
      clearTimeout(row.timer);
      row.timer=setTimeout(()=>{if(row.pending?.id===id)failed();},6000);
    }
    function answer(row,choice){
      if(row.state!=='ready'||row.pending||active()!==row.pane)return;
      row.state='sending';paint();focusBar();
      transmit(row,{type:'approval-answer',token:row.data.token,choice,operation:root.crypto.randomUUID()});
    }
    function observe(p,force=false){
      if(!p||!p.term||!p.host?.isConnected)return;
      const row=record(p);
      if(p.host.dataset.snapshot==='pending')return;
      const buffer=p.term.buffer.active,lines=[];
      for(let i=buffer.baseY;i<Math.min(buffer.length,buffer.baseY+p.term.rows);i++)lines.push(buffer.getLine(i)?.translateToString(true)||'');
      const text=lines.join('\n');
      if(row.seen===text&&!force)return;
      row.seen=text;
      row.candidate=/Allow the |Would you like to run|Read outside|Allow this read outside|Do you want to proceed\?|Allow for this session|Yes, proceed|Yes, but ask again|keep allowing any reads/.test(text);
      if(row.pending){row.dirty=true;return;}
      if(!row.candidate){
        dismissUnavailable(row);
        if(!['none','closed','unavailable'].includes(row.state))transmit(row,{type:'approval-inspect'});
        paint();return;
      }
      transmit(row,{type:'approval-inspect'});
    }
    function receive(message){
      if(message.type!=='approval')return;
      const p=[...getPanes()].find(p=>p.meta.paneId===message.paneId&&p.session===message.session);
      const row=p&&rows.get(p);
      if(!row||row.pending?.id!==message.requestId)return;
      const pendingType=row.pending.type;
      clearTimeout(row.timer);row.pending=null;
      const previous=row.state;
      const logWarning=row.data.logWarning;
      if(message.state==='ready'&&message.token!==row.data.token){row.open=false;row.wantDefaultFocus=false;row.data={};}
      row.state=message.state==='none'&&['sent','closed'].includes(previous)?'closed':message.state==='none'&&previous==='unknown'?'unknown':message.state;
      if(row.state!=='closed')clearCloseTimer(row);
      if(['none','terminal','unavailable','changed'].includes(row.state))row.data={};
      row.data={...row.data,...message};
      if(pendingType==='approval-inspect'&&message.state==='unavailable'&&logWarning)row.data.logWarning=true;
      if(pendingType==='approval-inspect'&&message.state==='unavailable'&&['unknown','sent','sending'].includes(previous))row.state='unknown';
      if(row.state==='unknown'&&['none','unavailable'].includes(message.state))row.data.message='Outcome unknown — check terminal';
      row.inspectionUnavailable=pendingType==='approval-inspect'&&row.state==='unavailable';
      if(row.state==='none'||(['sent','closed'].includes(row.state)&&previous!==row.state))row.open=false;
      dismissUnavailable(row);
      if(message.state==='changed'){row.open=false;row.seen='';}
      if(message.state==='refused'&&message.retryable)row.open=false;
      paint();
      if(row.state==='sent'){
        row.timer=setTimeout(()=>{
          if(row.state!=='sent')return;
          row.data={...row.data,message:'Response sent — check terminal'};paint();
        },5000);
      }else if(row.state==='closed'&&!row.data.logWarning&&row.closeTimer===null){
        row.closeTimer=setTimeout(()=>dismissClosed(row),CLOSED_DISMISS_MS);
      }
      // Output may have arrived before the answer's ACK/response frame.
      if(row.dirty||message.state==='changed'){row.dirty=false;row.seen='';observe(p);}
    }
    function refresh(){
      for(const [p,row] of rows)if(!p.host.isConnected){clearTimeout(row.timer);clearCloseTimer(row);rows.delete(p);}
      paint();observe(active());
    }
    function disconnected(){
      for(const row of rows.values()){
        clearTimeout(row.timer);clearCloseTimer(row);row.pending=null;
        if(row.state==='none')continue;
        row.state=['sending','sent','unknown'].includes(row.state)?'unknown':'unavailable';
        row.inspectionUnavailable=false;
        row.data={...row.data,message:row.state==='unknown'?'Outcome unknown — check terminal':'Pane unavailable'};
      }
      paint();
    }
    document.addEventListener('oc:focus-agent',refresh);
    document.addEventListener('oc:agents',refresh);
    const observer=new MutationObserver(records=>{
      if(records.some(r=>r.target.matches?.('.screen,.split-cell,.conversation-panel')))refresh();
    });
    observer.observe(screen,{attributes:true,subtree:true,attributeFilter:['class','hidden']});
    for(const p of getPanes())observe(p);
    return Object.freeze({observe,receive,refresh,disconnected});
  }
  root.OrreryReaderApproval=Object.freeze({mount});
})(window);
