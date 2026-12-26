// The composer owns delivery. Audio and Reader requests live only inside a voice session.
(()=>{
  'use strict';
  const speakers=[
    ['Edwin','Archimedes Darwin Edison Einstein Fabre Galileo Gauss Mendeleev'],
    ['Preston','Arrhenius Bell Boltzmann Euler Fermi Feynman Guericke Kepler Koch Linnaeus Maxwell Ostwald Pasteur Pauling Planck Watt Yukawa'],
    ['Easton','Bohr Bose Copernicus Dirac Faraday Hooke Hubble Langmuir Lavoisier Leeuwenhoek Mendel Newton Pascal Ramanujan Tesla Turing Vesalius'],
    ['Hadley','Curie Goodall Hopper'],
    ['Harper','Franklin Lamarr Lovelace Noether Somerville']
  ].flatMap(([key,names])=>names.split(' ').map(name=>[name,key]))
    .sort(([a],[b])=>b.length-a.length);

  function speakerFor(session){
    const name=session.split('@',1)[0];
    // Demo mode shows agent names. A name it hides must not be heard either.
    if(OrreryDemo.mask(name)!==name)return 'Preston';
    return speakers.find(([suffix])=>name.endsWith(suffix))?.[1]??'Preston';
  }

  const el=id=>document.getElementById('voice'+id);
  const start=el('Start'),dock=el('Dock'),play=el('Play'),stop=el('Close'),wave=el('Wave');
  const reduced=matchMedia('(prefers-reduced-motion: reduce)');
  const setup=el('Setup');
  let live=null;
  globalThis.OrreryVoices=Object.freeze({typed:typedPrompt});
  const auto=el('Auto');
  const sensitivityKey='oc-voice-sensitivity',sensitivity=el('Sensitivity');
  function setSensitivity(value){
    // The next clip reads this value. Never reset a pending detection.
    sensitivity.value=value==='low'||value==='high'?value:'standard';
  }
  try{setSensitivity(localStorage.getItem(sensitivityKey));}catch{setSensitivity('standard');}
  sensitivity.onchange=()=>{
    setSensitivity(sensitivity.value);
    try{localStorage.setItem(sensitivityKey,sensitivity.value);}catch{}
  };
  const machineKey='oc-voice-machine',machine=el('Machine'),availability=el('Availability');
  const modelKey='oc-voice-model',modelSelect=el('Model'),modelHelp=el('ModelHelp');
  const modelHelpLocal='Auto uses Kanaria for JA and Whisper otherwise. Kanaria runs on CPU for JA only; EN and Auto use Whisper.';
  const modelHelpRemote='This machine only; remote peers use Auto.';
  let destination='',modelChoice='auto';
  try{destination=localStorage.getItem(machineKey)||'';}catch{}
  try{
    const savedModel=localStorage.getItem(modelKey);
    if(savedModel==='whisper'||savedModel==='kanaria')modelChoice=savedModel;
  }catch{}
  function syncModelControl(){
    if(!modelSelect)return;
    const remote=Boolean(destination);
    modelSelect.disabled=remote;
    if(modelHelp)modelHelp.textContent=remote?modelHelpRemote:modelHelpLocal;
  }
  if(modelSelect){
    modelSelect.value=modelChoice;
    syncModelControl();
    modelSelect.onchange=()=>{
      const next=modelSelect.value==='whisper'||modelSelect.value==='kanaria'?modelSelect.value:'auto';
      if(next===modelChoice)return;
      if(live||!setup.hidden)close();
      modelChoice=next;
      try{localStorage.setItem(modelKey,modelChoice);}catch{}
    };
  }

  function voiceURL(name,action){
    return 'ws://'+location.host+'/telemetry/peer-relay/'+encodeURIComponent(name)+'/voice/'+action;
  }

  function peerStatus(name){
    return new Promise((resolve,reject)=>{
      const ws=new WebSocket(voiceURL(name,'status'));
      const timer=setTimeout(()=>ws.close(),15000);
      ws.onmessage=({data})=>{
        try{resolve(JSON.parse(data));}catch(error){reject(error);}
        ws.close();
      };
      ws.onclose=()=>{clearTimeout(timer);reject(Error('Voice status unavailable'));};
    });
  }

  async function refreshMachines(){
    const name=destination;
    if(machine.value!==name){
      machine.replaceChildren(new Option('This machine',''));
      if(name)machine.add(new Option(name,name,true,true));
    }
    availability.textContent=name?'Checking voice models…':'';
    try{
      let snapshot=peerLatestSnapshot;
      if(!snapshot){
        const response=await fetch('/telemetry/peer-snapshot',{cache:'no-store'});
        if(!response.ok)throw Error();
        snapshot=await response.json();
      }
      const peers=snapshot.configured&&!snapshot.synthetic?snapshot.machines
        .filter(m=>m.isLocal===false&&m.peer_id):[];
      if(name!==destination)return;
      machine.replaceChildren(new Option('This machine',''),...peers.map(m=>{
        const suffix=m.connection?.state==='offline'?' · offline':'';
        return new Option(m.peer_id+suffix,m.peer_id);
      }));
      const paired=peers.some(m=>m.peer_id===name);
      if(name&&!paired){
        const missing=new Option(name,name);
        missing.disabled=true;
        machine.add(missing);
        availability.textContent='Machine not paired';
      }
      machine.value=name;
      if(!paired)return;
      const data=await peerStatus(name);
      if(name!==destination)return;
      const label=ok=>ok?'installed':'not installed';
      availability.textContent=data.error||data.profile+' '+label(data.recognition)+' · Speech '+label(data.speech);
    }catch{
      if(name===destination)availability.textContent='Voice machines unavailable';
    }
  }
  document.getElementById('settingsPopover')?.addEventListener?.('toggle',event=>{
    if(event.newState==='open')void refreshMachines();
  });
  function switchMachine(value){
    if(value===destination)return;
    if(live||!setup.hidden)close();
    destination=value;
    syncModelControl();
  }
  machine.onchange=()=>{
    switchMachine(machine.value);
    try{localStorage.setItem(machineKey,destination);}catch{}
    void refreshMachines();
  };
  window.addEventListener('storage',event=>{
    if(event.key===sensitivityKey||event.key===null)setSensitivity(event.newValue);
    if(event.key===machineKey||event.key===null){
      switchMachine(event.newValue||'');
      if(document.getElementById('settingsPopover')?.matches?.(':popover-open'))void refreshMachines();
    }
  });

  const picker=el('Picker'),languageButton=el('Language'),options=el('Options'),infoButton=el('Info');
  const languageKey='oc-voice-language';
  let language='auto';
  try{
    const saved=localStorage.getItem(languageKey);
    if(saved==='ja'||saved==='en')language=saved;
  }catch{}

  function describe(button,label){
    button.title=label;
    button.setAttribute('aria-label',label);
    button.setAttribute('data-tip',label);
    if(button.hasAttribute?.('aria-describedby'))window.OrreryTooltip?.show(button);
  }
  function toggleVoice(button,on){
    button.setAttribute('aria-pressed',String(on));
    describe(button,(button===play?'Read agent replies aloud: ':'Send dictated text automatically: ')+(on?'On':'Off'));
  }
  function setMenu(visible,focus=false){
    options.hidden=!visible;
    languageButton.setAttribute('aria-expanded',String(visible));
    if(visible)options.querySelector('[aria-pressed=true]').focus({preventScroll:true});
    else if(focus)languageButton.focus({preventScroll:true});
  }

  function selectLanguage(value){
    language=value;
    const code=value==='auto'?'Auto':value.toUpperCase();
    el('Code').textContent=code;
    describe(languageButton,'Dictation language: '+({ja:'Japanese',en:'English',auto:'Auto'})[value]);
    for(const button of options.children)button.setAttribute('aria-pressed',String(button.dataset.language===value));
    if(live?.ws?.readyState===WebSocket.OPEN)live.ws.send('language:'+value);
  }
  selectLanguage(language);
  if(language!=='auto'&&window.OrreryPrefs?.synced?.(languageKey)&&window.OrreryPrefs.rev!==null){
    try{localStorage.setItem(languageKey,language);}catch{}
  }
  document.addEventListener?.('oc:prefs-changed',event=>{
    if(!event.detail?.keys?.includes(languageKey))return;
    let next='auto';
    try{
      const saved=localStorage.getItem(languageKey);
      if(saved==='ja'||saved==='en')next=saved;
    }catch{}
    if(next!==language)selectLanguage(next);
  });
  languageButton.onclick=()=>setMenu(options.hidden);
  options.onclick=event=>{
    const button=event.target?.closest?.('#voiceOptions button[data-language]');
    if(button){
      selectLanguage(button.dataset.language);
      try{localStorage.setItem(languageKey,language);}catch{}
      setMenu(false,true);
    }
  };
  window.addEventListener('pointerdown',event=>{
    if(!options.hidden&&!picker.contains(event.target))setMenu(false);
  },true);
  picker.onfocusout=event=>{if(event.relatedTarget&&!picker.contains(event.relatedTarget))setMenu(false);};
  infoButton.onclick=()=>{
    const details=el('Details');
    details.hidden=!details.hidden;
    infoButton.setAttribute('aria-expanded',String(!details.hidden));
  };

  function showDetails(info){
    const facts=el('Facts');
    facts.replaceChildren();
    const size=(info.size/1e9).toFixed(3);
    const sections=[
      ['JA / EN transcription · '+info.profile,info.repo+' · '+size+' GB · '+info.license],
      ['Hugging Face revision',info.revision],
      ...(info.japanese&&(destination||modelChoice!=='whisper')?[['JA transcription · '+info.profile,
        info.japanese.repo+' · '+(info.japanese.size/1e9).toFixed(3)+' GB · '+info.japanese.license+'\n'+info.japanese.revision+'\n'+info.japanese.model
        +(info.japanese.packages?'\n'+info.japanese.packages.join(' · '):'')
        +(info.japanese.venv?'\n'+info.japanese.venv:'')]]:[]),
      ...(info.speech||[]).map(m=>[m.name+' · '+m.purpose,
        (m.size/1e6).toFixed(2)+' MB · '+m.license+'\n'+m.repo+'\n'+m.revision+'\n'+m.path]),
      ...(info.english?[['English speech · '+info.english.join(' · '),info.english_env]]:[]),
      ...(info.runtime?[['Japanese speech · chibi-runtime 0.2.0 · Apache-2.0',info.runtime]]:[]),
      ...(info.node?[['Node.js 22.23.4 · MIT and bundled licenses',info.node]]:[]),
      ...(info.legacy?.length?[['Installed · irodori-cpu (unused, safe to remove)',info.legacy.join('\n')]]:[]),
      ['Python packages',info.packages.join(' · ')],
      ['Model cache',info.model],
      ['Private environment',info.venv],
      ['Data','Audio and transcription stay on this device. Text stays in the draft until sent. Auto-send and Converse send text to the selected provider. Playback speaks original replies even in Demo.'],
      ['Remove','Close voice, then delete the model, speech and environment folders shown above.']
    ];
    for(const [label,value] of sections){
      const row=document.createElement('div'),title=document.createElement('strong');
      title.textContent=label;
      row.append(title,document.createTextNode('\n'+OrreryDemo.mask(value)));
      facts.append(row);
    }
    infoButton.hidden=false;
  }

  function showSetup(note){
    setMenu(false);
    el('Proceed').hidden=false;
    if(live)el('Note').after(infoButton);
    el('Proceed').textContent=live?'Install & Start':'Restart on CPU';
    el('Cancel').textContent=live?.optionalInstall?'Skip & use Whisper':'Cancel';
    el('Note').textContent=note;
    el('Session').hidden=true;
    dock.hidden=setup.hidden=false;
    el('Cancel').focus();
  }

  function dismiss(){
    if(setup.hidden)return;
    el('State').append(infoButton);
    el('Cancel').textContent='Cancel';
    setup.hidden=true;
    el('Session').hidden=false;
    dock.hidden=!live;
  }

  el('Cancel').onclick=()=>{
    if(live?.optionalInstall){
      live.optionalInstall=false;
      dismiss();
      display('Loading models');
      live.ws.send('skip_install');
    }else if(live?.talk)mode(live);else if(live?.playback)setPlayback(live,false);else close();
    (live?stop:start).focus();
  };
  el('Proceed').onclick=()=>{
    if(setup.hidden||el('Proceed').hidden)return;
    dismiss();
    (live?stop:start).focus();
    if(!live)return begin(true);
    live.optionalInstall=false;
    display('Preparing voice setup');
    live.ws.send(live.preparing?'tts:install':'install');
  };

  function selected(converse=false){
    const names=promptRecipients.names;
    if(converse&&names.length<=1){
      const parties=promptRecipients.selectedParties?.()||[];
      const tab=promptRecipients.hasRemote()
        ?parties.length===1&&parties[0].isLocal===false&&remoteTabForParty(parties[0])
        :!names.length&&activeRemoteTab();
      if(tab&&tab.machine&&tab.name&&tab.key&&!tab.machineOffline&&tab.agent?.running===true){
        return {remote:tab,session:tab.key,incarnation:peerAgentId(tab.agent.agent_id)};
      }
    }
    if(names.length>1||promptRecipients.hasRemote()||activeRemoteTab())return null;
    const target=captureComposerTarget();
    if(!target?.incarnation||names.length&&names[0]!==target.session)return null;
    const agent=currentAgentNamed(target.session);
    if(!agent?.running||!(agent.harness||agent.program||agent.cmd))return null;
    return target;
  }

  function recipient(target){
    if(target.remote){
      const tab=target.remote;
      return JSON.stringify([tab.key,tab.machine,tab.agent.peer_id,tab.name,tab.agent.mail_instance_id,target.incarnation,tab.agent?.provider,tab.agent?.program]);
    }
    const agent=currentAgentNamed(target.session);
    const provider=agent?.provider;
    return typeof provider==='string'&&provider.trim()
      ?JSON.stringify([target.session,target.incarnation,agent.harness||agent.program,provider]):null;
  }

  let speaking=false;
  function display(state,text=''){
    el('Status').textContent=state;
    el('Status').toggleAttribute('data-long',state.length>9);
    el('Caption').textContent=OrreryDemo.mask(text);
    speaking=state==='Speaking';
    el('ManualStop').hidden=!speaking||live?.aec!==false;
    play.hidden=!!live?.talk||speaking||!live?.ready;
    dock.toggleAttribute('data-speaking',speaking);
    const label=speaking?'Interrupt reply':state==='Listening'?'Stop listening':'Stop voice';
    describe(stop,state.length>9?label+' · '+state:label);
  }

  function meter(session,level){
    if(document.hidden)return;
    const quiet=reduced.matches||level<0.018;
    if(quiet&&session.quiet)return;
    session.quiet=quiet;
    const levels=session.levels,ctx=wave.getContext('2d'),mid=wave.height/2;
    ctx.clearRect(0,0,wave.width,wave.height);
    ctx.strokeStyle=session.color;
    if(quiet){
      ctx.lineWidth=2.6;
      levels.fill(0);
      ctx.globalAlpha=0.38;
      ctx.beginPath();ctx.moveTo(0,mid);ctx.lineTo(wave.width,mid);ctx.stroke();
      return;
    }
    const db=20*Math.log10(level);
    const x=Math.max(0,Math.min(1,(db+54)/48));
    const strength=x*x*(3-2*x);
    // Start each utterance across the whole meter, even for a short syllable.
    if(!levels[levels.length-1])levels.fill(strength);
    else levels.copyWithin(0,1);
    levels[levels.length-1]=strength;
    const step=wave.width/levels.length;
    ctx.lineWidth=step*.58;
    ctx.lineCap='round';
    ctx.globalAlpha=1;
    ctx.beginPath();
    for(let i=0;i<levels.length;i++){
      const center=(i+.5)*step,offset=levels[i]*(mid-ctx.lineWidth/2);
      ctx.moveTo(center,mid-offset);
      ctx.lineTo(center,mid+offset);
    }
    ctx.stroke();
  }

  // Enter during Dictation can arrive before the last words do. The gateway
  // ends the speech at once and reports when everything heard is in the draft.
  const HOLD_MS=6000;
  const draftPlace=()=>JSON.stringify([activeSession(),promptRecipientRevision,promptRecipients.names,captureComposerTarget()?.incarnation]);

  const dictates=session=>!!(session?.ready&&session.finish&&session.unsettled&&!session.talk&&!session.target&&!session.speech&&
    !session.confirming&&!session.preparing&&session.ws.readyState===WebSocket.OPEN);
  // Without new speech, Enter sends as fast as it always did.
  const canHold=session=>dictates(session)&&!promptBusy&&!promptFiles.pending;

  // The composer is shared. Its Enter must respect the original destination.
  // A reconnect does not change the recipient. Keep the stricter draftPlace
  // check for a send that is already waiting for recognition.
  const voicePlace=()=>({session:activeSession(),revision:promptRecipientRevision});
  function claimDraft(){
    if(promptInput.spokenDraft)promptInput.spokenDraft=voicePlace();
    for(const sentence of live?.said??[]){
      sentence.place=voicePlace();
      sentence.near=null;
    }
    if(live?.part)live.part=voicePlace();
    showRefusal(false);
  }
  // Words said to different agents can meet in one editor. No pane is right for
  // all of them, so Enter waits until a click or an edit chooses one. Recipients
  // chosen by the person get them all, wherever they were said.
  const apart=(one,other)=>one&&other&&one.session!==other.session&&!promptRecipients.names.length;
  const together=(prior,place)=>apart(prior,place)?{session:undefined,revision:place.revision}:
    promptRecipients.names.length&&prior||place;
  // Where the words were said, when Enter would now take them somewhere else.
  function strayPlace(){
    // A typed draft can wait for the gateway to rule out key noise. Any words
    // that come back for another pane cancel the pending send in deliver().
    const place=promptInput.value?promptInput.spokenDraft:
      live?.finish&&placeOf(live.said.filter(sentence=>sentence.speech));
    return place&&place.revision===promptRecipientRevision&&place.session!==activeSession()&&place;
  }
  // Stays until the draft is sent, edited or clicked: a toast would be gone
  // while Enter still refuses, with nothing left to say why.
  const refusal=document.getElementById('promptVoiceRefusal');
  let refused=false;
  function showRefusal(on){
    const place=on&&strayPlace();
    refused=!!place;
    if(!refusal)return;
    if(place){
      const chosen=promptRecipients.names,mask=name=>OrreryDemo.mask(name);
      const from=place.session,to=chosen.length?chosen.map(mask).join(', '):activeSession()&&mask(activeSession());
      const text=(from&&to&&!chosen.length?`Not sent. The recipient changed from ${mask(from)} to ${to}. `:
        'Not sent. You switched agents after speaking. ')+
        (to?`To send to ${to}, click the text box, then press Enter.`:'Open an agent, click the text box, then press Enter.');
      const message=document.getElementById('promptVoiceRefusalMsg');
      if(message.textContent!==text)message.textContent=text;
    }
    refusal.hidden=!refused;
  }
  // The composer calls this whenever its destination or draft changes.
  if(typeof refreshVoiceRefusal!=='undefined')refreshVoiceRefusal=()=>{if(refused)showRefusal(true);};
  function recipientMoved(){
    showRefusal(true);
    if(refused)return;
    const to=promptRecipients.names.length?promptRecipients.names:[activeSession()].filter(Boolean);
    showToast('Not sent. The recipient changed.'+(to.length?` Press Enter to send to ${to.map(name=>OrreryDemo.mask(name)).join(', ')}.`:''),true);
  }
  function holdPrompt(opts){
    const session=live;
    if(session?.held)return true;
    if(!opts.fromEnter&&Object.keys(opts).length)return false;
    if((opts.fromEnter||canHold(session))&&strayPlace()){
      showRefusal(true);
      return true;
    }
    showRefusal(false);
    if(!canHold(session))return false;
    session.held={opts,place:draftPlace(),recipient:voicePlace(),draft:promptInput.value,timer:setTimeout(()=>dropHeld(session,'Recognition is slow'),HOLD_MS)};
    askFinish(session);
    display('Finishing');
    return true;
  }

  function takeHeld(session){
    const held=session?.held;
    if(!held)return null;
    clearTimeout(held.timer);
    session.held=null;
    if(live===session&&!session.talk)display('Listening');
    return held;
  }

  function dropHeld(session,reason){
    if(takeHeld(session))showToast('Not sent · '+reason,true);
  }

  // Only the last words join the draft that waits for them. An earlier prompt or a
  // message given back fires no input event, but it is an edit like any other.
  function dropEdited(session){
    if(session.held&&session.held.draft!==promptInput.value)dropHeld(session,'You kept editing');
  }

  function finished(session){
    dropEdited(session);
    session.unsettled=false;
    // With marks, each text and "hearing" tell what is still to come.
    if(!marksPanes(session)){
      session.said=session.said.filter(({quiet})=>quiet<Infinity);
      // A peer that answered our finish knows marks. If a sentence has already
      // begun, this mark can still reach its next voiced frame.
      if(session.checkMarks){
        session.finishes=true;
        if(session.said.length)session.ws.send('mark:'+session.mark);
      }
    }
    session.sounds=0;
    const held=takeHeld(session);
    if(!held)return;
    if(held.place!==draftPlace())recipientMoved();
    else sendNow(held.opts);
  }

  let sendNow=null;
  if(typeof sendPrompt==='function'){
    sendNow=sendPrompt;
    sendPrompt=(opts={})=>holdPrompt(opts)?undefined:sendNow(opts);
    // Only a person's own edit fires this. Added speech does not.
    promptInput.addEventListener?.('beforeinput',()=>{
      claimDraft();
      dropHeld(live,'You kept editing');
    });
  }

  // Keep each sentence with the pane its words were said at, however late they arrive.
  let used=-Infinity,voiced=0,sounding=0;
  // The local gateway knows marks if it knows "finish". One on another machine may
  // not, and it ends the connection at a message that it does not know.
  const marksPanes=session=>session.finish&&(!session.machine||session.finishes);
  const SILENCE=new ArrayBuffer(641);
  function speechHeard(session,sound){
    sounding=sound?sounding+1:0;
    voiced=sound&&performance.now()-used>1000?voiced+1:0;
    if(!sendNow||session.talk||session.target)return;
    let sentence=session.said.at(-1),near=null;
    if(!sound){if(sentence)sentence.quiet++;return;}
    const place=voicePlace(),last=session.part;
    const here=last&&last.session===place.session&&last.revision===place.revision;
    if(!here&&sentence?.quiet<75){
      // End the old audio before the new sound. A key or click needs one quiet frame
      // (the release can follow closely), speech needs five. Pad through GRACE so the
      // gateway cannot rejoin unfinished words. Even clicks occupy its eight-turn
      // queue until the earlier words are recognized, with or without marks.
      const speech=sentence.burst>=6;
      if(sentence.quiet>=(speech?5:1)&&(session.said.length<6||sentence.quiet>=50)){
        if(speech&&sentence.quiet<15)near=sentence;
        for(;sentence.quiet<75;sentence.quiet++){
          session.ws.send(SILENCE);
          session.filled+=SILENCE.byteLength;
        }
        // The switch itself may have made this sound. A mark sent after it fell
        // quiet cannot identify its words, so keep its pane as a possible destination.
        if(sentence.markedAtStart&&sentence.heard===used)sentence.heard=false;
      }
    }
    // 50 quiet frames end a sentence (END in voice_gateway.py).
    if(!(sentence?.quiet<50)){
      const markedAtStart=marksPanes(session);
      if(!here||!sentence||sentence.place.session!==place.session){
        session.mark++;
        if(markedAtStart)session.ws.send('mark:'+session.mark);
      }
      session.said.push(sentence={place,mark:session.mark,markedAtStart,frames:0,near});
    }else if(!here){
      // No cut. Keep a single mark so a change of pane cannot relabel earlier audio.
      sentence.place=together(sentence.place,place);
    }
    session.part=place;
    sentence.burst=sentence.quiet<5?sentence.burst+1:1;
    if(sentence.quiet>=5)sentence.near=null;
    // Speech less than 0.3 s apart can be one utterance even across a cut.
    // A short release of the mouse button alone does not join the two.
    if(sentence.near&&(sentence.burst>=6||sounding>=5)){
      const first=sentence.near;
      sentence.place=first.place=together(first.place,sentence.place);
      // The first words may already be in the editor. Only update that same draft.
      if(first.draft&&first.draft===promptInput.spokenDraft){
        promptInput.spokenDraft=together(first.draft,sentence.place);
        if(refused)showRefusal(true);
      }
      sentence.near=null;
    }
    sentence.frames++;sentence.quiet=0;
    if(voiced>2||sounding>5)sentence.speech=true;
    // The recognizer drops a sentence of clicks alone (click in voice_profiles.py).
    if(sentence.speech||sentence.frames>=12)sentence.heard=true;
    else if(sounding>=5)sentence.heard||=used;
  }
  const placeOf=sentences=>sentences.reduce((place,sentence)=>together(place,sentence.place),null);
  // The gateway ends every sentence here.
  function askFinish(session){
    for(const sentence of session.said)sentence.quiet=Infinity;
    session.checkMarks=session.machine&&session.finish&&!session.talk&&!session.target;
    session.ws.send('finish');
  }
  // Where the words of a text were said: at every pane that its sentence can have words for.
  function takeSaid(session,mark){
    const {said}=session,marked=mark!==undefined&&marksPanes(session);
    let from=said.filter(marked?sentence=>sentence.mark===mark:sentence=>sentence.heard);
    if(!from.length){
      // No sound at any agent since Dictation began: nothing speaks against the one in front.
      if(!marked&&!session.part&&!session.machine)return null;
      // Nobody can tell whose words these are.
      if(marked||!said.length)return {session:undefined,revision:promptRecipientRevision};
      from=[...said];
    }
    // A gateway without marks can only return a sentence that has ended. With a
    // missing mark, even the latest sound may belong to the text.
    if(!marksPanes(session)&&from.length>1&&from.at(-1).quiet<50)from.pop();
    // Earlier sentences may have brought no words. Consume only the first possible one.
    said.splice(0,said.indexOf(from[0])+1);
    return placeOf(from);
  }

  function boundary(session,event,captured=false){
    dropHeld(session,'Voice mode changed');
    session.unsettled=false;
    session.said=[];
    session.part=null;
    session.checkMarks=false;
    session.sounds=0;
    const generation=++session.generation;
    // The gateway forgets unfinished speech here.
    if(session.follow)session.follow.hearing=null;
    session.confirming=captured;
    const rawLatency=captured?session.context?.outputLatency:undefined;
    const outputLatency=Number.isFinite(rawLatency)&&rawLatency>=0?rawLatency:0;
    session.node.port.postMessage({generation,
      stoppedAt:captured?session.context.currentTime+outputLatency:undefined,
      mode:captured?'confirm':event==='playback'?'pause':'listen'});
    if(session.ws.readyState===WebSocket.OPEN)session.ws.send(event);
  }

  function cancelFollowUp(session){
    const followUp=session.followUp;
    session.followUp=null;
    session.followUpState=null;
    followUp?.abort();
  }

  // Count only time outside playback against the hold limit. Consecutive
  // clips share the same start, including the gaps while TTS is working.
  function holdClock(session){
    return (session.speech?.since??performance.now())-(session.playedMs||0);
  }

  function finishSpeech(session){
    session.playedMs=(session.playedMs||0)+performance.now()-session.speech.since;
    session.speech=null;
  }

  function stopSpeech(session,{captured=false,markInterrupted=false}={}){
    const spoken=session.speech?.lane;
    if(session.lane&&spoken!==session){cancelFollowUp(session);return false;}
    if(spoken){
      cancelFollowUp(spoken);
      if(markInterrupted)spoken.interrupted=true;
      // Following has already ended when Dictation takes over a voice.
      if(session.follow)session.follow.replies=session.follow.replies.filter(reply=>reply.lane!==spoken);
    }
    cancelFollowUp(session);
    if(!session.speech){
      if(session.confirming)boundary(session,'barge_in');
      return false;
    }
    if(markInterrupted&&session.talk)session.interrupted=true;
    const speech=session.speech;
    finishSpeech(session);
    speech.queue.length=0;
    speech.source?.stop();
    if(session.levels.at(-1))meter(session,0);
    boundary(session,'barge_in',captured);
    display('Listening');
    return true;
  }

  function interrupt(session,captured=false){
    stopSpeech(session,{captured,markInterrupted:true});
  }

  function close(reason){
    dismiss();
    const session=live;
    if(!session)return;
    const restoreFocus=bar&&dock.contains(document.activeElement);
    dropHeld(session,'Voice closed');
    live=null;
    setMenu(false);
    infoButton.hidden=true;
    infoButton.setAttribute('aria-expanded','false');
    el('Details').hidden=true;
    clearTimeout(session.deadline);
    paintMode(null);
    interrupt(session);
    cancelDelivery(session);
    session.abort.abort();
    session.node?.disconnect();
    session.stream?.getTracks().forEach(track=>track.stop());
    session.context?.close().catch(()=>{});
    session.ws?.close();
    dock.hidden=true;
    if(restoreFocus)start.focus({preventScroll:true});
    display('');
    start.setAttribute('aria-pressed','false');
    describe(start,'Start voice input');
    if(reason)showToast(reason,true);
  }

  function valid(session){
    if(session.lane)return laneValid(session);
    if(live!==session)return false;
    if(!session.target)return true;
    const current=selected(session.talk);
    if(!current||(!session.target.remote&&!sameSteerTarget(session.target,current))||
       session.recipient!==recipient(current)||
       // A send by hand clears the picked recipient. Converse only needs the same one.
       !session.talk&&session.revision!==promptRecipientRevision){
      if(session.talk){fallback(session,'Recipient changed · Dictation');return false;}
      close('Voice closed · Recipient changed');
      return false;
    }
    return true;
  }

  const fold=el('Fold'),bar=dock.closest?.('.promptbar');
  let watchReference;
  function syncFold(){
    const empty=!promptInput.value&&!promptFiles.entries.length&&!promptFiles.pending&&
      !readerReply?.hasReference&&!bar.classList.contains('has-conversation-reference')&&!promptComposing;
    const folded=empty&&document.activeElement!==promptInput;
    if(fold.hidden===empty)fold.hidden=!empty;
    if(dock.hasAttribute('data-folded')===folded&&fold.getAttribute('aria-expanded')===String(!folded))return;
    dock.toggleAttribute('data-folded',folded);
    fold.setAttribute('aria-expanded',String(!folded));
    fold.title=folded?'Type a message':'Collapse editor';
    fold.setAttribute('aria-label',fold.title);
  }
  function setFoldMode(talk){
    if(!bar||talk===!!refreshVoiceFold)return;
    if(talk){
      refreshVoiceFold=syncFold;
      for(const type of ['input','focus','blur'])promptInput.addEventListener(type,syncFold);
      watchReference=new MutationObserver(syncFold);
      watchReference.observe(bar,{attributes:true,attributeFilter:['class']});
      syncFold();
    }else{
      watchReference.disconnect();
      for(const type of ['input','focus','blur'])promptInput.removeEventListener(type,syncFold);
      refreshVoiceFold=null;
      dock.removeAttribute('data-folded');
      fold.hidden=true;
    }
  }
  // Save intent before pointer focus moves away from the editor.
  let collapseOnClick=false;
  fold.onpointerdown=()=>{collapseOnClick=document.activeElement===promptInput;};
  fold.onpointercancel=()=>{collapseOnClick=false;};
  fold.onclick=event=>{
    if(event.detail&&collapseOnClick)fold.focus({preventScroll:true});
    else promptInput.focus({preventScroll:true});
    collapseOnClick=false;
    window.OrreryTooltip?.hide();
    syncFold();
  };

  function paintMode(session){
    const talk=!!(session?.talk||session?.startupTarget);
    dock.toggleAttribute('data-converse',talk);
    setFoldMode(talk);
    el('Dict').setAttribute('aria-pressed',String(!talk));
    el('Talk').setAttribute('aria-pressed',String(talk));
    auto.hidden=talk;
    toggleVoice(auto,false);
    toggleVoice(play,false);
    if(session){
      session.color=getComputedStyle(dock).color;
      if(session.levels.at(-1))meter(session,0);
    }
  }

  function mode(session,target=null){
    if(!session.ready){
      session.startupTarget=target&&{target,recipient:recipient(target),revision:promptRecipientRevision};
      paintMode(session);
      return;
    }
    dismiss();
    cancelDelivery(session);
    if(session.speech)interrupt(session);else boundary(session,'barge_in');
    if(session.playback)session.ws.send('tts:off');
    Object.assign(session,{target,talk:!!target,epoch:session.generation,preparing:!!target,playback:!!target,
      guided:false,interrupted:false,recipient:target&&recipient(target),revision:promptRecipientRevision});
    if(target&&!target.remote&&!session.machine&&followsPane())startFollow(session);
    paintMode(session);
    display(target?'Idle':'Listening');
    if(target)session.ws.send('tts:on');
  }

  // Converse can follow the center pane. Each agent has a lane with its
  // own delivery and reply reader. Microphone, socket and playback stay shared.
  const followKey='oc-voice-follow-pane',FOLLOW_DEFAULT=true;
  const LANE_KEYS=new Set(['lane','name','target','recipient','revision','outbox','pending','followUp',
    'followUpState','guided','interrupted','reader','typed','leftImages']);
  const LANE_TIMEOUT_MS=600000;

  function followsPane(){
    try{
      const saved=localStorage.getItem(followKey);
      if(saved!==null)return saved==='1';
      // A trial version kept its choice under another name: a plan, or empty for off.
      const trial=localStorage.getItem('oc-voice-follow');
      if(trial!==null)return /^[ab]$/.test(trial);
    }catch{}
    return FOLLOW_DEFAULT;
  }

  function startFollow(session){
    session.target=session.recipient=null;
    session.follow={lanes:new Map(),marks:new Map(),asides:new Set(),mark:0,current:undefined,replies:[],
      spoken:null,hearing:null,voiced:0,voicedAt:-Infinity,timer:0};
    syncLane(session);
    session.follow.timer=setInterval(()=>{
      if(live!==session||!session.follow)return;
      syncLane(session);
      pumpReplies(session);
    },200);
  }

  function laneFor(session,target){
    const {lanes}=session.follow,known=lanes.get(target.session);
    if(known&&sameSteerTarget(known.target,target)&&known.recipient===recipient(target))return known;
    if(known)dropLane(known,'Terminal changed');
    const own={lane:true,name:target.session,target,recipient:recipient(target),outbox:null,pending:null,
      followUp:null,followUpState:null,guided:false,interrupted:false,reader:null};
    const lane=new Proxy(session,{
      get:(root,key)=>LANE_KEYS.has(key)?own[key]:root[key],
      set:(root,key,value)=>{(LANE_KEYS.has(key)?own:root)[key]=value;return true;}
    });
    lanes.set(target.session,lane);
    return lane;
  }

  function laneValid(lane){
    const session=live;
    if(!session?.follow||session.follow.lanes.get(lane.name)!==lane)return false;
    const {target}=lane;
    if(sameSteerTarget(target,captureComposerTarget(target.paneId))&&currentAgentNamed(target.session)?.running&&
       recipient(target)===lane.recipient)return true;
    dropLane(lane,'Agent unavailable');
    return false;
  }

  function dropLane(lane,note){
    const follow=live?.follow;
    if(!follow||follow.lanes.get(lane.name)!==lane)return;
    follow.lanes.delete(lane.name);
    follow.replies=follow.replies.filter(reply=>reply.lane!==lane);
    if(follow.current===lane)follow.current=undefined;
    keepDraft(lane.name,lane.outbox?.text);
    cancelDelivery(lane);
    showToast(OrreryDemo.mask(lane.name)+' · '+note,true);
  }

  // Nothing said is lost. Unsent words wait in the editor for the person. Like
  // dictated ones, they stay with the pane they were said at.
  function keepDraft(name,text,at=name){
    if(!text)return;
    const draft=promptInput.value;
    promptInput.value=draft+(draft&&!/\s$/.test(draft)?' ':'')+text;
    promptInput.dispatchEvent(new Event('input',{bubbles:true}));
    if(sendNow)promptInput.spokenDraft=together(draft&&promptInput.spokenDraft,{session:at,revision:promptRecipientRevision});
    showToast('Not sent'+(name?' to '+OrreryDemo.mask(name):'')+' · Kept in the editor',true);
  }

  // Run before every microphone frame, so the gateway learns of a pane switch
  // ahead of the first sound that follows it.
  function syncLane(session){
    const follow=session.follow,target=selected(true),at=activeSession();
    const lane=target&&!target.remote&&recipient(target)?laneFor(session,target):null;
    const choosing=!!promptFiles.choosing;
    if(lane!==follow.current||at!==follow.at||choosing!==follow.choosing){
      // Its words that are still on their way may be about these images.
      if(lane!==follow.current&&follow.current)follow.current.leftImages=promptFiles.entries.length>0;
      follow.current=lane;follow.at=at;follow.choosing=choosing;
      follow.marks.set(++follow.mark,{lane,at});
      if(choosing)follow.asides.add(follow.mark);
      if(follow.marks.size>200)follow.marks.delete(follow.marks.keys().next().value);
      session.ws.send('mark:'+follow.mark);
    }
  }

  // Words said while a file is being chosen may be for someone nearby. They
  // wait in the editor, even when they are recognized after that.
  const ASIDE_MARK=1e9;
  function markAside(session){
    const choosing=!!promptFiles.choosing;
    if(!session.talk||!session.marks||choosing===!!session.choosing)return;
    session.choosing=choosing;
    session.ws.send('mark:'+(choosing?ASIDE_MARK:0));
  }

  // Attachments in the editor go with words for the agent in front.
  const inFront=session=>session.talk&&(!session.lane||session.follow.current===session);
  // A lane has its own pane. Any other conversation is with the pane in front.
  const paneOf=session=>session.lane?session.name:activeSession();

  function followText(session,event){
    const {lane,at}=session.follow.marks.get(event.mark)??{};
    if(lane&&valid(lane)&&!promptFiles.choosing&&!session.follow.asides.has(event.mark))void deliver(lane,event.text);
    else keepDraft(lane?.name,event.text,at);
  }

  // Delivery states of agents in other panes must not replace the current one.
  function show(session,state,text=''){
    if(!session.lane)return display(state,text);
    const front=session.follow?.current===session;
    if(front&&!session.speech)display(state,text);
    else if(!front&&/^(Not sent|Check|Use text)/.test(text))showToast(OrreryDemo.mask(session.name)+' · '+text,true);
  }

  // Read aloud after the agent's name before a Japanese reply. Never shown.
  const SPOKEN_NAME_END_JA='です。';
  const japanese=text=>/[\u3040-\u30ff\u3400-\u9fff]/.test(text);

  // Read every reply in order, but never start while the person is talking.
  function pumpReplies(session){
    const follow=session.follow;
    if(!follow||session.speech||session.preparing||session.confirming||follow.hearing!==null||
       performance.now()-follow.voicedAt<1200)return;
    const reply=follow.replies.shift();
    if(!reply)return;
    const {lane,text}=reply;
    if(!valid(lane))return;
    const intro=follow.spoken===lane?'':lane.name+(japanese(text)?SPOKEN_NAME_END_JA:'. ');
    follow.spoken=lane;
    readAloud(lane,intro+text);
    if(session.speech)session.speech.lane=lane;
  }

  const followToggle=el('Follow');
  if(followToggle){
    followToggle.checked=followsPane();
    followToggle.onchange=()=>{
      try{localStorage.setItem(followKey,followToggle.checked?'1':'0');}catch{}
      if(live?.follow&&!followToggle.checked)fallback(live,'Following off · Dictation');
    };
  }

  function fallback(session,note='Check Reader · Dictation'){
    if(session.lane){
      // One agent's trouble must not end the conversation with the others.
      dropLane(session,note.replace(' · Dictation',''));
      return;
    }
    // Leaving Converse by itself must not lose words still waiting to be sent.
    // Words held for a recipient that has since changed are dropped as before.
    const current=session.outbox&&session.target&&selected(true);
    if(current&&session.recipient===recipient(current)&&
       (session.target.remote||sameSteerTarget(session.target,current)))recoverSpeech(session,session.outbox);
    mode(session);
    display('Listening',note);
  }

  el('Dict').onclick=event=>{
    event.stopPropagation();
    if(live?.talk||live?.startupTarget)mode(live);
  };
  el('Talk').onclick=event=>{
    event.stopPropagation();
    if(!live||live.talk||live.startupTarget)return;
    const target=selected(true);
    if(!target){mode(live);showToast('Select one active agent',true);return;}
    if(target.remote){
      target.identity=voicePeerIdentity(target.remote);
      if(!target.identity){mode(live);showToast('Peer unavailable · Dictation',true);return;}
    }
    mode(live,target);
  };

  function speechEvent(session,event){
    if(!session.playback||event.epoch!==undefined&&event.epoch!==session.epoch)return;
    switch(event.tts){
      case 'install':showSetup('Install JA / EN voices · ~300–400 MB · includes Node.js');break;
      case 'ready':session.preparing=false;session.marks=event.marks===true;display('Listening');break;
      case 'failed':fallback(session,session.machine?'Peer speech unavailable · Dictation':'Local speech unavailable · Dictation');break;
      case 'end':
        if(event.generation!==session.generation||!session.speech)return;
        if(session.speech.queue?.length){
          const next=session.speech.queue.shift(),lane=session.speech.lane;
          if(!valid(lane??session))return;
          readAloud(lane??session,next);
          if(lane&&session.speech)session.speech.lane=lane;
          return;
        }
        const spoken=session.speech.lane;
        finishSpeech(session);
        boundary(session,'playback_end');
        display('Listening');
        if(spoken?.followUp&&!keepFollowing(spoken,spoken.followUpState))cancelFollowUp(spoken);
        pumpReplies(session);
        if(session.followUp&&!keepFollowing(session,session.followUpState))cancelFollowUp(session);
    }
  }

  // Capture pauses while a reply plays. Read the same 20 ms RMS from the decoded clip.
  function playbackMeter(session,source){
    const buffer=source.buffer;
    if(!buffer.length||reduced.matches)return;
    const samples=buffer.getChannelData(0),rate=buffer.sampleRate,start=session.context.currentTime;
    let next=0;
    function draw(){
      if(live!==session||session.speech?.source!==source)return;
      const index=Math.floor((session.context.currentTime-start)*rate);
      if(index>=next){
        const end=Math.min(samples.length,index+Math.round(rate*.02));
        let sum=0;
        for(let i=index;i<end;i++)sum+=samples[i]*samples[i];
        meter(session,end>index?Math.sqrt(sum/(end-index)):0);
        next=end;
      }
      if(!reduced.matches&&next<samples.length)requestAnimationFrame(draw);
    }
    draw();
  }

  async function playSentence(session,data){
    const speech=session.speech;
    if(!speech||data.byteLength<5||new DataView(data).getUint32(0)!==session.generation)return;
    try{
      const buffer=await session.context.decodeAudioData(data.slice(4));
      if(session.speech!==speech||!valid(session))return;
      const source=speech.source=session.context.createBufferSource();
      source.buffer=buffer;
      source.connect(session.context.destination);
      source.onended=()=>{
        if(session.speech!==speech||!valid(session))return;
        speech.source=null;
        if(session.levels.at(-1))meter(session,0);
        session.node.port.postMessage({generation:session.generation,mode:'pause'});
        session.ws.send('tts:next');
      };
      display('Speaking');
      source.start();
      playbackMeter(session,source);
      session.node.port.postMessage({generation:session.generation,mode:session.aec?'monitor':'peak',sensitivity:sensitivity.value,clip:++speech.clip});
    }catch{
      if(session.speech===speech&&live===session)fallback(session,'Playback unavailable · Dictation');
    }
  }

  const speechExcerpt=text=>text.slice(0,1800).replace(/[\uD800-\uDBFF]$/u,'');

  function readAloud(session,text){
    if(!valid(session))return;
    session.ws.send('reply');
    if(!session.playback||session.preparing){display('Listening');return;}
    const queue=Array.isArray(session.speech?.queue)?session.speech.queue:[];
    const speaker=speakerFor(session.target.remote?.name??session.target.session);
    session.speech={clip:0,since:session.speech?.since??performance.now(),queue};
    boundary(session,'playback');
    session.ws.send('tts:say:'+speaker+':'+speechExcerpt(text));
  }

  const MAX_SPEECH_QUEUE_ITEMS=8;
  const MAX_SPEECH_QUEUE_CHARS=7200;

  function enqueueSpeech(session,texts){
    const queue=session.speech?.queue;
    if(!queue)return;
    let chars=queue.reduce((sum,item)=>sum+item.length,0);
    for(const raw of texts){
      if(queue.length>=MAX_SPEECH_QUEUE_ITEMS)break;
      const item=speechExcerpt(raw);
      if(!item||chars+item.length>MAX_SPEECH_QUEUE_CHARS)break;
      queue.push(item);
      chars+=item.length;
    }
  }

  function readQueue(session,texts){
    if(!texts.length||!valid(session))return;
    if(session.lane){
      session.follow.replies.push(...texts.map(text=>({lane:session,text})));
      pumpReplies(live);
      return;
    }
    if(session.speech){
      enqueueSpeech(session,texts);
      return;
    }
    const [first,...rest]=texts;
    readAloud(session,first);
    if(rest.length&&session.speech)enqueueSpeech(session,rest);
  }

  function cancelDelivery(session){
    if(!session.lane&&session.follow){
      const {lanes,timer}=session.follow;
      session.follow=null;
      clearInterval(timer);
      for(const lane of lanes.values()){
        keepDraft(lane.name,lane.outbox?.text);
        cancelDelivery(lane);
      }
    }
    session.outbox?.controller.abort();
    session.outbox=null;
    const delivery=session.pending;
    session.pending=null;
    delivery?.abort();
    cancelFollowUp(session);
  }

  async function historyPage(session,signal,after){
    const tab=session.target.remote;
    if(tab){
      // Peer Reader returns a tail, not an incremental cursor. Require overlap.
      const url='/telemetry/peer-relay/'+encodeURIComponent(tab.machine)+
        '/view/conversation?'+new URLSearchParams({name:tab.name});
      const response=await fetch(url,{cache:'no-store',signal});
      const page=await response.json();
      const events=page.events;
      if(!response.ok||!page.ok||page.reset||!Array.isArray(events)||
         page.agent!==tab.name||page.omitted||events.some(e=>!e||e.omitted||e.kind==='omitted'))throw Error('Peer Reader unavailable');
      const ids=events.map(event=>event.id);
      if(ids.some(id=>typeof id!=='string'||!id)||new Set(ids).size!==ids.length)
        throw Error('Ambiguous history');
      const cursor=after?ids.indexOf(after):-1;
      if(after&&cursor<0)throw Error('Lost history');
      return {provider:page.provider,after:ids.at(-1)||null,events:events.slice(cursor+1)};
    }
    const page=await session.reader.read(session.target.session,{after,wait:12,signal});
    if(!page.after||page.reset||page.omitted||page.events?.some(e=>e.omitted||e.kind==='omitted'))
      throw Error('Reader unavailable');
    return page;
  }

  const temporaryReasons=new Set([
    'screen-changed-before-key','editor-not-empty','editor-not-ready','editor-changed',
    'input_busy','busy','terminal-timed-out','terminal-unavailable','pane-not-attached',
    'paste-unconfirmed','draft-unconfirmed','enter-unconfirmed'
  ]);

  function deliveryFailed(session,status,reason){
    // Unknown delivery without a receipt can be a lost connection. Explicit
    // reasons must pass the same allowlist on local and peer terminals.
    const missingReceipt=status==='unknown'&&(!reason||reason==='unknown'||reason==='remote_send_failed');
    const draft=status==='drafted'&&(!reason||reason==='drafted');
    if(!session.talk||!['unknown','refused','drafted'].includes(status)||
       !(missingReceipt||draft||temporaryReasons.has(reason))){
      throw Error('Delivery failed');
    }
    let notice='Not sent · Check terminal';
    if(reason==='editor-not-empty'||status==='drafted')notice='Check terminal draft';
    else if(status==='unknown'||reason==='screen-changed-before-key')notice='Check terminal · Not confirmed';
    show(session,'Listening',notice);
  }

  const VOICE_BASE='Reply briefly in spoken language.';
  const VOICE_GUIDANCE='Converse mode: reply in 1-3 spoken sentences of plain text with no markdown, lists, symbols, or code, using natural spoken phrasing such as katakana for English terms in Japanese. Before searching or running tools, say a short phrase like "Let me check." in the user\'s language first so the user does not wait in silence.';
  const VOICE_INTERRUPTED='Previous spoken reply was interrupted; treat any unplayed part as unheard.';
  const FOLLOW_UP_TIMEOUT_MS=90000;
  const POST_MATCH_TIMEOUT_MS=180000;
  const HOLD_TIMEOUT_MS=120000;
  const MAX_TOTAL_HOLD_MS=600000;
  const MAX_HISTORY_RESYNCS=3;
  const MAX_TURN_LOG=200;
  const validBindingId=value=>typeof value==='string'&&/^[a-f0-9]{24}$/.test(value);

  function voiceTagSuffix(session,marker){
    const parts=[VOICE_BASE];
    if(!session.guided)parts.push(VOICE_GUIDANCE);
    if(session.interrupted)parts.push(VOICE_INTERRUPTED);
    return ' '+marker+' · '+parts.join(' ')+']';
  }

  function voiceAgent(session){
    const target=session.target;
    if(!target)return false;
    if(target.remote){
      const id=target.identity;
      if(!id)return false;
      const name=target.remote.name;
      const liveTab=typeof activeRemoteTab==='function'?activeRemoteTab():null;
      const match=a=>a&&a.name===name&&a.mail_instance_id===id.mail_instance_id&&
        typeof peerAgentId==='function'&&peerAgentId(a.agent_id)===id.mail_agent_id;
      const agent=(liveTab?.key===target.remote.key&&match(liveTab.agent)?liveTab.agent:null)||
        (typeof peerLatestSnapshot!=='undefined'&&Array.isArray(peerLatestSnapshot?.agents)
          ?peerLatestSnapshot.agents.find(match):null)||
        (match(target.remote.agent)?target.remote.agent:null);
      return agent;
    }
    return typeof currentAgentNamed==='function'?currentAgentNamed(target.session):null;
  }

  function agentWorking(session){
    const agent=voiceAgent(session);
    return agent?.running===true&&agent?.act_state==='work';
  }

  function keepFollowing(session,state){
    if(!state)return false;
    if(agentWorking(session)||session.speech)state.quietAt=performance.now();
    return !!(state.sawTool||state.stepTurnOpen||agentWorking(session)||session.speech||
      (state.awaiting||state.typed?.length)&&performance.now()-state.quietAt<POST_MATCH_TIMEOUT_MS);
  }

  function abortableDelay(ms,signal){
    if(signal?.aborted)return Promise.resolve();
    return new Promise(resolve=>{
      const onAbort=()=>{clearTimeout(timer);resolve();};
      const timer=setTimeout(()=>{signal?.removeEventListener('abort',onAbort);resolve();},ms);
      signal?.addEventListener('abort',onAbort,{once:true});
    });
  }

  function turnEventKey(event){
    const block=typeof event?.id==='string'?event.id.split(':')[2]||'':'';
    return JSON.stringify([event?.kind||'',event?.role||'',event?.ts||'',event?.variant||'',
      event?.step?.id||'',event?.queue_delivery||'',Boolean(event?.queued_notice),block,event?.text||'']);
  }

  async function pollHistoryPage(session,signal,after,state){
    try{
      return await historyPage(session,signal,after);
    }catch(error){
      if(!session.talk||session.target?.remote||!after||error?.code!=='history_changed'||
         !state?.marker||state.provider!=='claude'||!validBindingId(state.bindingId)||
         !state.turnLog||state.turnLogOverflow||state.resyncs>=MAX_HISTORY_RESYNCS){
        throw error;
      }
      state.resyncs++;
      const latest=await historyPage(session,signal);
      if(latest.provider!=='claude'||!validBindingId(latest.binding_id)||latest.binding_id!==state.bindingId){
        throw error;
      }
      const events=Array.isArray(latest.events)?latest.events:[];
      const matches=[];
      for(let i=0;i<events.length;i++){
        const event=events[i];
        if(event?.kind==='text'&&!event.queued_notice&&event.role==='user'&&holdsPrompt(event.text,state.text)){
          matches.push(i);
        }
      }
      if(matches.length>1)throw Error('Ambiguous history');
      // Never carry old-inode byte offsets across an atomic rewrite.
      state.seenIds.clear();
      if(matches.length===0){
        if(state.matched)throw Error('Lost history');
        return {...latest,events:[]};
      }
      const markerIndex=matches[0];
      if(!state.matched){
        return {...latest,events:events.slice(markerIndex)};
      }
      const turnEvents=events.slice(markerIndex+1);
      if(turnEvents.length<state.turnLog.length)throw Error('Lost history');
      for(let i=0;i<state.turnLog.length;i++){
        if(turnEventKey(turnEvents[i])!==state.turnLog[i])throw Error('Lost history');
      }
      for(const seen of [events[markerIndex],...turnEvents.slice(0,state.turnLog.length)]){
        if(typeof seen?.id==='string'&&seen.id&&state.seenIds.size<2048){
          state.seenIds.add(seen.id);
        }
      }
      return {...latest,events:turnEvents.slice(state.turnLog.length)};
    }
  }

  // The person's words that an agent takes while it works do not end its turn:
  // the reply that follows still answers the speech. A sticker's answer never
  // starts another conversation. Only one more spoken question takes over.
  // dsh, Hermes and Antigravity record neither a turn nor a mark on such words.
  // There, words right after a tool, before the reply to it, came during work.
  // The phone decides the same way (voiceReply in orrery-telemetry).
  function joinsTurn(event,state){
    if(/ \[Voice [a-f0-9]{8} · /.test(event.text))return false;
    return event.text.startsWith('[Sticker] ')||!state.turnEnded&&Boolean(event.queue_delivery||event.queue_attachment||
      event.joined||state.stepTurnOpen||state.afterTool&&['dsh','hermes','antigravity'].includes(state.provider));
  }

  // Claude and dsh can put image numbers before the words in their record.
  const plainPrompt=text=>(globalThis.OrreryConversationMarkdown?.submissionText(text)??text)
    .replace(/^(?:\s*\[Image #\d+\])+/u,'').split('\n')
    .map(line=>line.replace(/\s+/gu,' ').trim()).filter(Boolean).join('\n');
  const holdsPrompt=(text,own)=>('\n'+plainPrompt(text)+'\n').includes('\n'+plainPrompt(own)+'\n');
  // A message sent by hand goes on with the reading instead of ending it. An
  // agent can take several as one: look for whole lines, and for each once.
  function typedTurn(event,state){
    if(!state.typed?.length)return false;
    let text='\n'+plainPrompt(event.text)+'\n';
    const left=state.typed.filter(typed=>{
      const at=text.indexOf('\n'+typed.text+'\n');
      if(at>=0)text=text.slice(0,at+1)+text.slice(at+typed.text.length+1);
      return at<0;
    });
    if(left.length===state.typed.length)return false;
    state.typed.splice(0,Infinity,...left);
    if(state.matched)state.awaiting=true;
    if(state.turnEnded)Object.assign(state,{turnEnded:false,turnId:null,hasResponded:false,afterTool:false});
    return true;
  }

  // Call before a send by hand. In Converse with this agent, call the result
  // with the text as it goes out, and what that returns with whether the
  // terminal took it. Then its replies are read aloud.
  function typedPrompt(name){
    if(live?.follow)syncLane(live);
    const session=live?.follow?live.follow.current:live;
    if(!session?.talk||!valid(session)||session.target.session!==name)return null;
    return (async()=>{
      await loadReader(session);
      const {after,provider}=await historyPage(session,AbortSignal.timeout(1500));
      return text=>{
        // The record can show the message before the terminal's answer comes.
        const typed={text:plainPrompt(text)},all=session.typed??=[];
        all.push(typed);
        if(session.followUpState)session.followUpState.quietAt=performance.now();
        return accepted=>{
          const at=all.indexOf(typed);
          if(!accepted){if(at>=0)all.splice(at,1);return;}
          // A reader that is already at work meets the message itself.
          if(!session.talk||!valid(session)||session.pending||at<0&&!session.followUp)return;
          const state=session.followUp&&session.followUpState||{marker:'typed',matched:true,turnEnded:true,
            activeTurnId:null,turnId:null,seenIds:new Set(),provider,after};
          Object.assign(state,{typed:all,quietAt:performance.now()});
          if(!session.speech)show(session,'Thinking');
          void followTurn(session,state.after,state);
        };
      };
    })().catch(()=>null);
  }

  function consumeTurnEvents(events,state){
    const answers=[];
    let newHuman=false,progress=false;
    for(const event of events){
      if(state.marker&&typeof event.id==='string'&&event.id){
        if(state.seenIds.has(event.id))continue;
        if(state.seenIds.size<2048)state.seenIds.add(event.id);
      }
      const wasMatched=state.matched;
      if(wasMatched&&state.turnLog&&!state.turnLogOverflow){
        if(state.turnLog.length<MAX_TURN_LOG)state.turnLog.push(turnEventKey(event));
        else state.turnLogOverflow=true;
      }
      if(event.kind==='mail'){
        if(!state.marker)throw Error('Turn changed');
        if(event.role==='assistant')state.afterTool=true;
        continue;
      }
      if(state.turnEnded){
        // After a turn ends on the same page, scan only for an intervening human prompt.
        if(event.kind==='text'&&!event.queued_notice&&event.role==='user'&&!typedTurn(event,state)&&!joinsTurn(event,state)&&!state.typed?.length){
          newHuman=true;break;
        }
        continue;
      }
      if(event.step_turn){
        const phase=event.step_turn.phase,turnId=event.step_turn.id??true;
        if(!state.matched){
          if(phase==='start')state.activeTurnId=turnId;
          else if((phase==='end'||phase==='complete')&&(turnId===true||state.activeTurnId===true||turnId===state.activeTurnId)){
            state.activeTurnId=null;
          }
          continue;
        }
        if(phase==='start'){
          if(state.turnId===null&&!state.hasResponded&&!state.sawTool&&(state.marker||!answers.length)){
            state.turnId=turnId;state.stepTurnOpen=true;progress=true;continue;
          }
          if(turnId===true||state.turnId===true||turnId!==state.turnId){
            state.stepTurnOpen=false;state.sawTool=false;state.turnEnded=true;continue;
          }
          state.stepTurnOpen=true;progress=true;continue;
        }
        if(phase==='end'||phase==='complete'){
          if(state.turnId===null||turnId===true||state.turnId===true||turnId===state.turnId){
            state.stepTurnOpen=false;state.sawTool=false;state.turnEnded=true;continue;
          }
          continue;
        }
      }
      if(state.matched&&(event.kind==='tool'||event.kind==='tool_result')){
        // The relay shows a system notice as a tool with a boundary.
        if(!event.step_boundary)state.afterTool=true;
        state.sawTool=true;progress=true;continue;
      }
      if(event.kind!=='text'||event.queued_notice)continue;
      if(event.role==='user'){
        if(state.marker){
          if(state.matched){
            if(typedTurn(event,state)||joinsTurn(event,state)){progress=true;continue;}
            // Skip a message from elsewhere, and its reply, up to our own.
            if(state.typed?.length){state.turnEnded=true;state.stepTurnOpen=state.sawTool=false;continue;}
            newHuman=true;break;
          }
          if(!event.text.includes(state.marker)){typedTurn(event,state);continue;}
          typedTurn(event,state);
          // The agent can take it together with another message, or note an image after it.
          if(!holdsPrompt(event.text,state.text)){state.mismatch=true;return {answers,newHuman,progress};}
        }else if(state.matched||event.text.trim()!==state.text)throw Error('Turn changed');
        state.matched=true;state.afterTool=false;
        state.turnId=state.activeTurnId;
        state.stepTurnOpen=state.activeTurnId!==null;
        progress=true;
      }else if(state.matched&&event.role==='assistant'&&event.variant!=='update'&&event.text.trim()){
        if(state.marker){
          answers.push(event.text.trim());
          state.sawTool=state.afterTool=state.awaiting=false;
          state.hasResponded=true;
        }else{
          answers[0]=event.text.trim();
        }
        progress=true;
      }
    }
    return {answers,newHuman,progress};
  }

  async function followTurn(session,after,state){
    cancelFollowUp(session);
    const controller=new AbortController();
    session.followUp=controller;
    session.followUpState=state;
    const active=()=>session.followUp===controller&&!session.pending&&valid(session)&&session.talk;
    const limit=session.lane||state.typed?.length?LANE_TIMEOUT_MS:FOLLOW_UP_TIMEOUT_MS;
    const deadline=performance.now()+limit;
    const timeout=setTimeout(()=>controller.abort(),limit);
    let delay=300;
    try{
      while(active()){
        if(performance.now()>=deadline)return;
        const page=await pollHistoryPage(session,controller.signal,after,state);
        if(!active()||performance.now()>=deadline)return;
        controller.checked=!page.has_newer;
        after=state.after=page.after;
        if(page.events.length)state.quietAt=performance.now();
        const {answers,newHuman}=consumeTurnEvents(page.events,state);
        if(!active())return;
        if(newHuman){
          if(!stopSpeech(session))show(session,'Listening');
          return;
        }
        if(answers.length)readQueue(session,answers);
        if(!active()||state.turnEnded&&!state.typed?.length)return;
        if(!page.has_newer){
          if(!keepFollowing(session,state)){state.typed?.splice(0);return;}
          if(page.events.length)delay=300;
          await abortableDelay(delay,controller.signal);
          if(session.target?.remote)delay=Math.min(2400,delay*2);
        }
      }
    }catch(error){
      if(active()&&!controller.signal.aborted&&error?.name!=='AbortError'&&state.marker!=='typed')fallback(session);
    }finally{
      clearTimeout(timeout);
      if(session.followUp===controller){
        if(active()&&!session.speech&&(state.marker==='typed'||state.awaiting))show(session,'Listening');
        session.followUp=null;
        session.followUpState=null;
      }
    }
  }

  async function submitVoice(session,text,vocabulary,signal,ready,steer,queue=false,entries=[]){
    const target=session.target,name=target.session;
    if(target.remote){
      const tab=target.remote;
      const guard=readerReply?.guard([tab.key]);
      const identity=target.identity;
      if(!identity||guard&&!guard(tab.replyTarget))return {status:'unsubmitted'};
      let relay;
      try{relay=await acquireRemoteTerminalSession(tab,steer,signal,{identity});}
      catch(error){
        // Older peers may reject the capability header before any submission.
        if(steer&&[400,404,405].includes(error.status))return {status:'refused'};
        return {status:'unsubmitted'};
      }
      if(!ready()||steer&&relay.cap?.steer!==true)return {status:'refused'};
      const result=await relayRemotePrompt(tab,{draft:text,vocabulary,session:relay,
        stillValid:ready,identity,wantsSteer:steer,entries});
      if(result.ok){
        if(entries.length)promptFiles.drop(entries);
        result.receipt?.publish(1,result.queueAction);
        return {status:'accepted',text:result.bodyText};
      }
      if(result.committed&&(result.lost||result.drafted||result.refused)){
        return {status:result.drafted?'drafted':result.lost?'unknown':'refused',reason:result.code,fallback:result.fallback};
      }
      if(!result.committed)return {status:steer||!ready()?'refused':'unsubmitted',problem:entries.length&&result.message};
      throw Error('Relay refused');
    }
    const record={name,target,vocabulary,draft:text,singlePane:true};
    try{
      let sent;
      const [result]=await sendPreparedPrompt([record],text,value=>{sent??=value;return value;},
        current=>ready()&&sameSteerTarget(current,target),entries,false,null,steer?target:null,
        {voice:true,converse:session.talk&&!queue,manageDraft:false,quiet:true});
      if(result?.status==='accepted'&&entries.length)promptFiles.drop(entries);
      return result&&{...result,text:sent??text};
    }catch(error){
      if(!session.talk||!(error instanceof TypeError||['NetworkError','TimeoutError'].includes(error.name)))throw error;
      return {status:'unknown'};
    }
  }

  function recoverSpeech(session,box){
    if(!session.talk||!box.text)return;
    const text=box.text;
    box.text='';
    if(session.lane||inFront(session)&&promptFiles.entries.length){keepDraft(session.target.session,text,paneOf(session));return;}
    if(promptInput.value||readerReply?.hasReference||promptFiles.entries.length||promptFiles.pending){
      pushPromptHistory(text);
      showToast('Unsent speech saved · ↑ recalls it',true);
    }else{
      promptInput.value=text;
      promptInput.dispatchEvent(new Event('input',{bubbles:true}));
      if(sendNow)promptInput.spokenDraft=voicePlace();
    }
  }

  const EDITOR_RETRIES=6;

  async function loadReader(session){
    if(session.target.remote||session.reader)return;
    await loadCockpitAsset('script','src','conversation_source.js');
    session.reader??=new OrreryConversationSource.Source();
  }

  async function deliver(session,text,mark){
    if(!valid(session))return;
    if(!session.target){
      dropEdited(session);
      // Words said at another pane do not go with the draft that waits to be sent.
      const place=sendNow&&(takeSaid(session,mark)||session.held?.recipient||voicePlace());
      const moved=apart(session.held?.recipient,place);
      if(moved)takeHeld(session);
      const draft=promptInput.value;
      const space=/[a-z0-9]$/i.test(draft)&&/^[a-z0-9]/i.test(text);
      promptInput.value=draft+(space?' ':'')+text;
      if(sendNow)promptInput.spokenDraft=together(draft&&promptInput.spokenDraft,session.held?.recipient||place);
      promptInput.dispatchEvent(new Event('input',{bubbles:true}));
      if(refused)showRefusal(true);
      // We may still be distinguishing speech from the release of a click.
      const first=sendNow&&session.said.at(-1)?.near;
      if(first&&first.place.session===place.session&&(mark===undefined||first.mark===mark))
        first.draft=promptInput.spokenDraft;
      if(session.held)session.held.draft=promptInput.value;
      if(moved)recipientMoved();
      show(session,session.held?'Finishing':'Listening');
      return;
    }
    if(!session.talk&&(session.pending||session.outbox)){show(session,'Still waiting · Repeat after reply');return;}
    const target=session.target,name=target.session;
    const vocabulary=target.remote?remoteVocabulary(target.remote):composerVocabulary(name);
    if((promptBusy&&!session.talk)||pendingAgentAction(name)||readerApproval?.question(target)||
       !vocabulary.program||/^[!/$>]|[\x00-\x1f]/u.test(text)||inspectPrompt(text,vocabulary)){
      if(session.lane)keepDraft(name,text);
      if(session.talk)fallback(session,'Use text for this turn');
      else show(session,'Use text for this turn');
      return;
    }
    if(session.outbox){
      session.outbox.text+=(session.outbox.text?' ':'')+text;
      return;
    }
    // One buffer per recipient. Playback and the existing history reader stay
    // independent of the next submission until the terminal takes it.
    if(session.pending)session.pending.hasContinuation=true;
    const box=session.outbox={text,controller:new AbortController()};
    const {signal}=box.controller;
    const active=()=>session.outbox===box&&valid(session);
    show(session,'Sending',text);
    try{
      await loadReader(session);
      if(!active())return;
      while(active()&&box.text){
        const marker=session.talk?'[Voice '+crypto.randomUUID().slice(0,8):'';
        const suffix=marker?voiceTagSuffix(session,marker):'';
        const deadline=holdClock(session)+(session.lane?LANE_TIMEOUT_MS:HOLD_TIMEOUT_MS);
        const totalDeadline=performance.now()+MAX_TOTAL_HOLD_MS;
        const expired=()=>holdClock(session)>=deadline||performance.now()>=totalDeadline;
        let deferred=!!session.pending||session.talk&&(promptBusy||agentWorking(session));
        let attempted=false,retryAt=0,retries=0,clashes=0,draining=null;
        // While following, another agent may be read aloud for minutes, and one
        // reply starts right after the last. Playback never holds words back.
        const reading=()=>!session.lane&&session.speech;
        while(active()){
          if(expired()){
            // A missing TTS end must not pin either the outbox or capture.
            if(session.speech)interrupt(session);
            recoverSpeech(session,box);
            show(session,'Listening','Not sent · Check terminal');
            return;
          }
          const working=session.talk&&agentWorking(session);
          const attached=()=>inFront(session)?promptFiles.entries:[];
          const entries=attached();
          if(session.lane&&!inFront(session)&&session.leftImages||
             entries.length&&(promptInput.value.trim()||readerReply?.hasReference)){
            // The images would go to another agent, or belong to another draft.
            keepDraft(name,box.text,paneOf(session));
            show(session,'Listening');
            return;
          }
          const direct=working&&!entries.length&&(!attempted||session.lane&&performance.now()>=retryAt)&&!promptBusy&&STEER_PROGRAMS.has(vocabulary.program)&&
            nativeQueueText(box.text+suffix)&&voiceAgent(session)?.agy_steer_available!==false;
          // Only the pane in front can join a running turn. Others, and a turn
          // that refused, get a normal send, which the agent's own terminal queues.
          const queue=direct&&session.lane&&(attempted||session.follow.current!==session);
          const steer=direct&&!queue;
          deferred||=working;
          // Let the previous reader catch up once after work ends. If it
          // starts playback, wait for every clip before submitting normally.
          const reader=session.pending||session.followUp;
          if(working)draining=null;
          else if(deferred&&reader&&reader!==draining){
            draining=reader;
            reader.checked=false;
          }
          // A busy Hermes may interpret normal Enter as an interrupt.
          if(reading()||promptBusy||queue&&vocabulary.program==='hermes'||inFront(session)&&(promptFiles.choosing||promptFiles.pending)||(!direct&&(working||reader&&reader===draining&&!reader.checked))){
            if(!session.speech)show(session,'Thinking','Waiting to send follow-up');
            await abortableDelay(350,signal);
            continue;
          }
          const initialPage=await historyPage(session,signal);
          if(!active())return;
          const ready=()=>active()&&!reading()&&attached().length===entries.length&&attached().every((entry,i)=>entry===entries[i])&&(!session.talk||direct===agentWorking(session))&&
            !pendingAgentAction(name)&&!readerApproval?.question(target)&&!expired();
          if(pendingAgentAction(name)||readerApproval?.question(target))throw Error('Terminal changed');
          if(promptBusy||!ready()){
            await abortableDelay(350,signal);
            continue;
          }
          const body=box.text;
          box.text='';
          const result=await submitVoice(session,body+suffix,vocabulary,signal,ready,steer,queue,entries);
          if(!active()){
            if(session.lane&&['refused','unsubmitted'].includes(result?.status))keepDraft(name,body);
            return;
          }
          const uncertain=result?.status==='unknown';
          if(result?.status==='accepted'||steer&&uncertain){
            session.pending?.abort();
            cancelFollowUp(session);
            if(session.talk){session.guided=true;session.interrupted=false;}
            void watchVoiceReply(session,initialPage,(result.text??body+suffix).trim(),marker,deferred,uncertain);
            break;
          }
          // An unknown receipt may already have reached the terminal.
          // Only put a definitely unsent transcript back ahead of new speech.
          if(result?.status==='refused'||result?.status==='unsubmitted'){
            box.text=body+(box.text?' '+box.text:'');
          }
          // An automatic notice can be in the terminal's editor for a moment.
          // Nothing was written, so try again before treating it as a draft.
          if(session.talk&&result?.status==='refused'&&result.reason==='editor-not-empty'&&clashes++<EDITOR_RETRIES){
            await abortableDelay(500,signal);
            continue;
          }
          if(entries.length&&!result?.reason&&['refused','unsubmitted'].includes(result?.status)){
            // A file could not be saved. The person decides what to send.
            if(result.problem)showToast(result.problem,true);
            recoverSpeech(session,box);
            show(session,'Listening');
            return;
          }
          const busy=['busy','input_busy','editor-not-ready'].includes(result?.reason);
          if(result?.status==='refused'&&result.fallback==null&&
             !['editor-not-empty','steer-draft-unconfirmed'].includes(result.reason)&&
             (direct||session.talk&&(agentWorking(session)||session.speech||deferred&&busy&&retries++<2))){
            attempted=true;
            retryAt=performance.now()+2000;
            deferred=true;
            await abortableDelay(350,signal);
            continue;
          }
          recoverSpeech(session,box);
          return deliveryFailed(session,result?.status,result?.reason);
        }
      }
    }catch{
      if(active()){
        recoverSpeech(session,box);
        if(session.talk)fallback(session);
        else show(session,'Check Reader · Use text');
      }
    }finally{
      if(session.outbox===box)session.outbox=null;
    }
  }

  async function watchVoiceReply(session,initialPage,text,marker,deferred,uncertain){
    const target=session.target;
    const delivery=session.pending=new AbortController();
    const active=()=>session.pending===delivery&&valid(session);
    try{
      let {after}=initialPage;
      if(!session.speech)show(session,session.talk?'Thinking':'Waiting',uncertain?'Checking delivery · Keep talking':'');
      const claudeConverse=session.talk&&!target.remote&&
        initialPage.provider==='claude'&&validBindingId(initialPage.binding_id);
      const state={marker,text,matched:false,activeTurnId:null,turnId:null,seenIds:new Set(),
        sawTool:false,stepTurnOpen:false,turnEnded:false,hasResponded:false,mismatch:false,
        bindingId:claudeConverse?initialPage.binding_id:null,provider:initialPage.provider??null,
        resyncs:0,turnLog:claudeConverse?[]:null,turnLogOverflow:false,typed:session.typed??=[]};
      const started=performance.now();
      let postMatchDeadline=Infinity,delay=300;
      const checkDeadline=()=>{
        const now=performance.now();
        const matchTimeout=session.lane?LANE_TIMEOUT_MS:deferred||delivery.hasContinuation?POST_MATCH_TIMEOUT_MS:30000;
        if(!state.matched&&marker&&now-started>=matchTimeout){
          if(uncertain||deferred||delivery.hasContinuation)return true;
          throw Error('Voice turn missing');
        }
        return state.matched&&marker&&now>=postMatchDeadline;
      };
      while(active()){
        if(checkDeadline()){show(session,'Listening',!state.matched?'Check terminal · Not confirmed':'');return;}
        const page=await pollHistoryPage(session,delivery.signal,after,state);
        if(!active())return;
        if(checkDeadline()){show(session,'Listening',!state.matched?'Check terminal · Not confirmed':'');return;}
        after=state.after=page.after;
        delivery.checked=!page.has_newer;
        const wasMatched=state.matched;
        const {answers,newHuman,progress}=consumeTurnEvents(page.events,state);
        if(state.mismatch||newHuman){show(session,'Listening');return;}
        if(state.matched&&(!wasMatched||progress))postMatchDeadline=performance.now()+(session.lane?LANE_TIMEOUT_MS:POST_MATCH_TIMEOUT_MS);
        if(answers.length){
          if(session.pending===delivery)session.pending=null;
          readQueue(session,answers);
          if(session.talk&&(!state.turnEnded||state.typed.length))void followTurn(session,after,state);
          return;
        }
        if(state.turnEnded&&!state.typed.length){show(session,'Listening');return;}
        if(!page.has_newer){
          if(page.events.length)delay=300;
          await abortableDelay(delay,delivery.signal);
          if(target.remote)delay=Math.min(2400,delay*2);
        }
      }
    }catch{
      if(active()){
        if(session.talk)fallback(session);
        else show(session,'Check Reader · Use text');
      }
    }finally{
      if(session.pending===delivery)session.pending=null;
    }
  }

  async function begin(cpu=false){
    const session=live={machine:destination,target:null,abort:new AbortController(),generation:0,sounds:0,said:[],mark:0,filled:0,levels:new Float32Array(22)};
    start.setAttribute('aria-pressed','true');
    describe(start,'Close voice');
    wave.getContext('2d').clearRect(0,0,wave.width,wave.height);
    dock.hidden=false;
    el('Profile').textContent='';
    display('Starting');
    let stage='startup';
    try{
      const timeout=()=>unavailable('Voice startup timed out · Retry or install models first');
      const microphone=async()=>{
        stage='microphone';
        const stream=await navigator.mediaDevices.getUserMedia({audio:{
          echoCancellation:true,noiseSuppression:true,autoGainControl:true}});
        if(!valid(session)){stream.getTracks().forEach(t=>t.stop());return false;}
        session.stream=stream;
        session.deadline=setTimeout(timeout,15000);
        return true;
      };
      // Android gives sound the volume for media, or for calls while a microphone is open.
      // It decides when the output opens. Open it second there, or a later reopening changes the loudness.
      const second=/Android/.test(navigator.userAgent);
      if(second&&!await microphone())return;
      stage='startup';
      const context=session.context=new (window.AudioContext||window.webkitAudioContext)();
      await context.resume();
      await OrreryDemo.ready;
      if(!valid(session))return;
      session.color=getComputedStyle(dock).color;
      stage='worklet';
      await context.audioWorklet.addModule('/voice_worklet.js');
      if(!valid(session))return;
      if(!second&&!await microphone())return;
      const stream=session.stream;
      const track=stream.getAudioTracks()[0];
      try{session.aec=track.getSettings?.()?.echoCancellation===true;}
      catch{session.aec=false;}
      track.onended=()=>{if(live===session)close('Microphone disconnected');};
      stage='session';
      const response=await fetch('/voice/session',{method:'POST',headers:{'Content-Type':'application/json'},
        body:'{}',signal:session.abort.signal});
      if(!response.ok)throw Error();
      const {ticket,finish}=await response.json();
      if(typeof ticket!=='string'||!ticket)throw Error();
      if(!valid(session))return;
      stage='worklet';
      const node=session.node=new AudioWorkletNode(context,'voice-capture');
      stage='connection';
      const params=new URLSearchParams();
      if(cpu)params.set('profile','CPU-Light');
      if(modelChoice!=='auto')params.set('model',modelChoice);
      if(language!=='auto')params.set('language',language);
      const query=params.toString();
      session.finish=finish===true;
      const ws=session.ws=new WebSocket(session.machine?voiceURL(session.machine,'ws'):
        'ws://'+location.host+'/voice/ws'+(query?'?'+query:''));
      function unavailable(reason){
        if(live!==session)return;
        if(!session.machine)return close(reason);
        close();
        showSetup(reason);
        el('Proceed').hidden=true;
      }
      ws.binaryType='arraybuffer';
      ws.onopen=()=>{
        if(live!==session)return;
        ws.send(ticket);
        ws.send('language:'+language);
      };
      ws.onerror=()=>unavailable('Voice connection failed · Use text');
      ws.onclose=()=>unavailable('Voice unavailable · Use text');
      ws.onmessage=({data})=>{
        if(!valid(session))return;
        if(data instanceof ArrayBuffer){void playSentence(session,data);return;}
        const event=JSON.parse(data);
        if(session.machine&&(event.install||event.tts==='install'||event.restart_cpu)){
          unavailable('Voice unavailable · Check models on peer');return;
        }
        if(event.tts){speechEvent(session,event);return;}
        if(event.error){unavailable(event.error);return;}
        if(!session.machine&&event.details){
          showDetails(event.details);
          el('Profile').textContent=event.details.profile;
        }
        if(event.progress||event.install){
          clearTimeout(session.deadline);
          session.deadline=setTimeout(timeout,event.install?300000:1800000);
          if(event.install){
            session.optionalInstall=event.optional===true;
            showSetup((event.optional?'Install Kanaria (JA) · ~':'Install '+el('Profile').textContent+' voice · ~')+event.install);
          }
          else display(event.progress);
        }
        if(event.restart_cpu){
          close();
          showSetup('Accelerator failed. Restart on CPU and repeat your last turn.');
          return;
        }
        if(event.loading){
          clearTimeout(session.deadline);
          session.deadline=setTimeout(timeout,300000);
          el('Profile').textContent=event.loading;display('Loading models');}
        if(event.ready){
          try{
            if(!session.source){
              session.source=context.createMediaStreamSource(stream);
              session.source.connect(node);
              node.connect(context.destination);
            }
          }catch{
            close('Microphone connection failed · Use text');
            return;
          }
          clearTimeout(session.deadline);
          session.ready=true;
          const pending=session.startupTarget;
          session.startupTarget=null;
          if(pending){
            const current=selected(true);
            if(current?.remote)current.identity=voicePeerIdentity(current.remote);
            const expected=pending.target.identity;
            if(current&&pending.revision===promptRecipientRevision&&pending.recipient===recipient(current)&&
               (current.remote?expected&&current.identity?.mail_instance_id===expected.mail_instance_id&&
                 current.identity.mail_agent_id===expected.mail_agent_id:
                 !pending.target.remote&&sameSteerTarget(pending.target,current))){
              mode(session,current);
            }else fallback(session,'Recipient changed · Dictation');
          }else display('Listening');
        }
        if(session.ready&&!session.preparing&&event.generation===session.generation){
          if(session.follow&&event.hearing!==undefined){
            session.follow.hearing=event.hearing;
            pumpReplies(session);
          }
          // Nothing that was heard is on its way any more.
          else if(event.hearing===null)session.said=session.said.filter(({quiet})=>quiet<50);
          else if(event.finished)finished(session);
          else if(event.too_long)dropHeld(session,'Too long'),display('Listening','Too long. Please repeat in shorter phrases.');
          else if(event.text&&session.follow)followText(session,event);
          else if(event.text&&session.talk&&(promptFiles.choosing||event.mark===ASIDE_MARK))keepDraft(session.target?.session,event.text,paneOf(session));
          else if(event.text)void deliver(session,event.text,event.mark);
        }
      };
      node.port.onmessage=({data})=>{
        if(!session.ready||ws.readyState!==WebSocket.OPEN||!valid(session))return;
        // A final summary may arrive after the playback generation has ended.
        if(data.peak!==undefined){
          ws.send('metrics:'+JSON.stringify({
            event:data.latency===undefined?'playback_end':'barge_in_stop',
            aec:session.aec,peak_rms:data.peak,latency_ms:data.latency
          }));
          return;
        }
        if(session.preparing||data.generation!==session.generation)return;
        // Barge-in audio belongs to the pane that was in front at its onset.
        if(session.follow){if(!data.preRoll)syncLane(session);}
        else markAside(session);
        if(data.detected){
          if(session.aec&&session.speech?.source&&session.speech.clip===data.clip)interrupt(session,true);
          return;
        }
        if(session.speech)return;
        // A burst of added silence is not a backlog from the microphone.
        session.filled=Math.min(session.filled,ws.bufferedAmount);
        if(ws.bufferedAmount>64000+session.filled){unavailable('Audio connection stalled');return;}
        if(data.preRoll){
          if(!session.confirming)return;
          session.confirming=false;
          for(const frame of data.preRoll)ws.send(frame);
          return;
        }
        if(session.confirming)return;
        if(session.follow){
          const follow=session.follow;
          follow.voiced=new Uint8Array(data.pcm)[0]?follow.voiced+1:0;
          if(follow.voiced>=3)follow.voicedAt=performance.now();
        }
        if(!session.unsettled&&new Uint8Array(data.pcm)[0]&&++session.sounds>=3)session.unsettled=true;
        speechHeard(session,new Uint8Array(data.pcm)[0]);
        ws.send(data.pcm);
        meter(session,data.level);
      };
    }catch(error){
      if(live!==session)return;
      if(stage==='microphone'){
        if(error?.name==='NotAllowedError')return close('Microphone access denied');
        if(error?.name==='NotFoundError')return close('No microphone found');
        return close('Microphone unavailable');
      }
      if(stage==='worklet')return close('AudioWorklet failed to start');
      if(stage==='session')return close('Voice session request failed');
      if(stage==='connection')return close('Voice connection failed · Use text');
      close('Voice startup failed · Use text');
    }
  }

  function setPlayback(session,on){
    dismiss();
    if(session.speech)interrupt(session);
    else boundary(session,'barge_in');
    session.playback=session.preparing=on;
    session.epoch=session.generation;
    toggleVoice(play,on);
    session.ws.send(on?'tts:on':'tts:off');
    display(on?'Idle':'Listening');
  }

  play.onclick=event=>{
    event.stopPropagation();
    if(live?.ready&&!live.talk)setPlayback(live,!live.playback);
  };
  start.onclick=()=>{
    if(live||!setup.hidden){close();return;}
    return begin();
  };
  auto.onclick=event=>{
    event.stopPropagation();
    const session=live;
    if(!session?.ready)return;
    if(session.target){
      cancelDelivery(session);
      session.target=null;
      toggleVoice(auto,false);
      if(session.speech)interrupt(session);
      else{
        boundary(session,'barge_in');
        display('Listening');
      }
      return;
    }
    const target=selected();
    if(!target){showToast('Select one active local agent',true);return;}
    // Keep draft audio and late transcripts out of Auto-send.
    boundary(session,'barge_in');
    Object.assign(session,{target,recipient:recipient(target),revision:promptRecipientRevision});
    toggleVoice(auto,true);
  };
  stop.onclick=event=>{
    event.stopPropagation();
    if(speaking&&live)interrupt(live);
    else close();
  };
  dock.onclick=event=>{if(live&&!event.target?.closest?.('#voicePicker,#voiceDetails,#voiceInfo'))interrupt(live);};
  window.addEventListener('pointerdown',event=>{
    used=performance.now();
    // A click into the editor gives the draft to the agent now in front.
    if(event.target===promptInput)claimDraft();
  },true);
  window.addEventListener('keydown',event=>{
    used=performance.now();
    if(event.key==='Escape'&&event.target?.closest?.('.conversation-voice-source[aria-expanded=true]'))return;
    if(event.key==='Escape'&&(event.isComposing||event.keyCode===229||
       (event.target&&event.target===promptInput&&promptComposing)))return;
    if(bar&&refreshVoiceFold&&setup.hidden&&options.hidden){
      if(event.target===promptInput||event.target?.closest?.('.conversation-reply-edit'))return;
      if(dock.hasAttribute('data-folded')&&!event.defaultPrevented&&!event.ctrlKey&&!event.metaKey&&!event.altKey&&
         (event.target===document.body||event.target===fold||event.target===el('Talk'))&&
         (event.key.length===1||event.key==='Process')&&(event.key!==' '||event.target===document.body)){
        promptInput.focus({preventScroll:true});
        return;
      }
    }
    if((live||!setup.hidden)&&event.key==='Escape'){
      event.preventDefault();event.stopImmediatePropagation();
      if(!options.hidden)setMenu(false,true);else if(!setup.hidden){if(live?.optionalInstall)close();else el('Cancel').click();}else if(live?.speech||live?.confirming)interrupt(live);else close();
    }
  },true);
  window.addEventListener('pagehide',()=>close());
})();
