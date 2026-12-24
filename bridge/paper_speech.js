(function(root){
'use strict';
/* Private, unregistered Reader experiment. The native and view authorities are
   injected. With no verified authority this facade is inert. */
function pdfPcmSamples(wav){
  if(!(wav instanceof ArrayBuffer)||wav.byteLength<=44||wav.byteLength>960044)return 0;
  const v=new DataView(wav),n=wav.byteLength-44;
  return n%2===0&&v.getUint32(0)===0x52494646&&v.getUint32(4,true)===n+36&&
    v.getUint32(8)===0x57415645&&v.getUint32(12)===0x666d7420&&v.getUint32(16,true)===16&&
    v.getUint16(20,true)===1&&v.getUint16(22,true)===1&&v.getUint32(24,true)===24000&&
    v.getUint32(28,true)===48000&&v.getUint16(32,true)===2&&v.getUint16(34,true)===16&&
    v.getUint32(36)===0x64617461&&v.getUint32(40,true)===n?n/2:0;
}
function pdfSpeechWavFromWire(value){
  if(!Array.isArray(value)||value.length<=44||value.length>960044)return null;
  const bytes=new Uint8Array(value.length);
  for(let i=0;i<value.length;i++){
    const byte=value[i];
    if(!Number.isInteger(byte)||byte<0||byte>255)return null;
    bytes[i]=byte;
  }
  return bytes.buffer;
}
const PDF_SPEEDS=Object.freeze([0.5,0.75,1,1.25,1.5,1.75,2,2.5,3,4,6,8,12,16]);
/* The document's audio timeline. A "run" is consecutive sentences made from one
   starting place; `play` appends to the newest run and resolves once less than
   `ahead` seconds of listening are made at the current speed, so synthesis goes
   on ahead of playback. Changing the source costs about a quarter of a second,
   so sentences already made are joined into one sound of `joined` seconds of
   listening, with a table of where each begins. */
function makePdfTimelinePlayer({Audio=root.Audio,URL:urls=root.URL,rate=1,ahead=60,joined=10,limit=32*1024*1024}={}){
  const audio=new Audio(),runs=[],listeners=new Set();
  // `block` is the joined sound in the element and `k` the sentence of it being
  // played. `heard` follows only once the sound moves (`from` is where it began).
  let run=null,made=null,block=null,k=0,from=null,heard=null,paused=false,waiting=true,skip=0,bytes=0,
    stopped=false,gate=null,speed=rate;
  audio.preservesPitch=true;audio.webkitPreservesPitch=true;
  const changed=()=>{for(const listener of listeners)listener();};
  const total=(clips,end=clips.length)=>clips.slice(0,end).reduce((sum,clip)=>sum+clip.duration,0);
  const clip=()=>(waiting?run?.clips.at(-1):block?.clips[k])??null;
  const position=()=>run?run.clips.indexOf(clip()):-1;
  const time=()=>!clip()?0:waiting?clip().duration:
    Math.min(clip().duration,Math.max(0,(audio.currentTime||0)-block.starts[k]));
  const left=()=>!run||waiting?0:total(run.clips)-total(run.clips,position())-time();
  // Where the element is, told by the table. True when that moved on.
  function sync(){
    const before=heard;
    if(!waiting&&block){
      const now=audio.currentTime||0;
      k=Math.max(0,block.starts.findLastIndex(at=>at<=now+0.005));
      if(from!==null&&now>from+0.001)from=null;
    }
    if(clip()&&(waiting||paused||from===null))heard=clip();
    return heard!==before;
  }
  function release(value){const done=gate;gate=null;done?.(value);}
  // Faster listening needs more audio ahead, but what is still to be heard is
  // never evicted, so it stays well inside the kept bytes.
  function check(){
    if(!gate||run!==made)return;
    sync();
    if(left()-skip<ahead*speed&&(left()-skip)*48000<limit*0.75)release(true);
  }
  function start(){
    if(paused||waiting||stopped)return;
    const sound=block;
    Promise.resolve(audio.play()).catch(error=>{
      // A newer sound replacing this one also rejects; only a refusal pauses.
      if(!stopped&&block===sound&&error?.name==='NotAllowedError'){paused=true;changed();}
    });
  }
  function free(){if(block)urls.revokeObjectURL(block.url);block=null;}
  // Join what is made from sentence `at`; nothing is waited for.
  function load(at,offset=0){
    const clips=[],starts=[];let length=0;
    for(let i=at;i<run.clips.length&&(!clips.length||length-offset<joined*speed);i++){
      clips.push(run.clips[i]);starts.push(length);length+=run.clips[i].duration;
    }
    const size=clips.reduce((sum,sound)=>sum+sound.size,0);
    const url=urls.createObjectURL(new root.Blob([pdfWavHeader(size),...clips.map(sound=>sound.data)],{type:'audio/wav'}));
    const old=block;
    block={clips,starts,url,size};k=0;waiting=false;skip=0;from=offset;
    audio.src=url;audio.defaultPlaybackRate=audio.playbackRate=speed;
    if(offset>0)audio.currentTime=offset;
    if(old)urls.revokeObjectURL(old.url);
    trim();sync();start();changed();check();
  }
  // Past the last sentence made so far: stop there, or wait for the next one.
  function atEnd(rest=0){
    audio.pause();waiting=true;
    skip=run.complete?0:rest;if(run.complete)paused=true;
    sync();changed();check();
  }
  audio.addEventListener('ended',()=>{
    if(stopped||waiting||!run)return;
    const next=run.clips.indexOf(block.clips.at(-1))+1;
    if(next<run.clips.length)load(next);else atEnd();
  });
  audio.addEventListener('timeupdate',()=>{if(!stopped){sync();changed();check();}});
  // `timeupdate` comes too seldom for the marker at high speeds.
  const ticking=root.setInterval(()=>{if(!paused&&!waiting&&sync()){changed();check();}},50);
  // Unlock the element inside the click that asked for reading.
  const silence=urls.createObjectURL(new root.Blob([pdfWavHeader(2),new Uint8Array(2)],{type:'audio/wav'}));
  audio.src=silence;Promise.resolve(audio.play()).catch(()=>{});
  function drop(owner,at){const [gone]=owner.clips.splice(at,1);bytes-=gone.size;}
  // The sentences kept and the joined sound being played stay within `limit`.
  function trim(){
    const over=()=>bytes+(block?.size??0)>limit;
    // Other places first (the oldest), then what is furthest behind.
    for(const other of [...runs]){
      if(!over())return;
      if(other===run||other===made)continue;
      while(over()&&other.clips.length)drop(other,0);
      if(!other.clips.length)runs.splice(runs.indexOf(other),1);
    }
    while(over()&&run&&position()>0)drop(run,0);
  }
  function newRun(){
    release(false);audio.pause();
    run=made={clips:[],complete:false};runs.push(run);waiting=true;skip=0;paused=false;
    changed();
  }
  function play(wav,isCurrent,onPlaying,place){
    if(stopped||gate||!isCurrent())return Promise.resolve(false);
    const length=pdfPcmSamples(wav);
    if(!length)return Promise.resolve(false);
    if(!made)newRun();
    const target=made,sound={...place,data:new root.Blob([new Uint8Array(wav,44)]),duration:length/24000,size:length*2};
    const resume=target===run&&waiting;
    target.clips.push(sound);bytes+=sound.size;
    if(resume){
      // A skip past the end goes on into the sentences made after it.
      if(skip>=sound.duration){skip-=sound.duration;sync();}
      else load(target.clips.length-1,skip);
    }
    trim();changed();
    try{onPlaying?.();}catch(_){}
    return new Promise(resolve=>{gate=resolve;check();});
  }
  // Skips count the audio's own seconds, whatever the speed. False: before the start.
  function seekBy(seconds){
    if(!run?.clips.length)return true;
    sync();
    const now=total(run.clips,position())+time();
    let target=now+seconds+skip;
    if(target<0){if(seconds<0&&now<1)return false;target=0;}
    if(target>=total(run.clips)){atEnd(target-total(run.clips));return true;}
    let at=0;
    while(target>=run.clips[at].duration)target-=run.clips[at++].duration;
    load(at,target);return true;
  }
  function step(direction){
    if(!run?.clips.length)return true;
    sync();
    const at=position()+direction;
    if(at<0)return false;
    if(at<run.clips.length)load(at);else atEnd();
    return true;
  }
  const count=spans=>spans.reduce((sum,[a,b])=>sum+b-a,0);
  // Play what is already made at a place. False when it has to be made.
  function jump(page,offset){
    for(const other of [run,...runs]){
      const at=other?.clips.findIndex(c=>c.page===page&&c.spans?.some(([a,b])=>a<=offset&&offset<b))??-1;
      if(at<0)continue;
      const sound=other.clips[at];
      const n=sound.spans.findIndex(([a,b])=>a<=offset&&offset<b);
      // Moving within the run being made leaves its making alone.
      if(other!==made)release(false);
      run=other;paused=false;
      load(at,sound.duration*(count(sound.spans.slice(0,n))+offset-sound.spans[n][0])/count(sound.spans));
      return true;
    }
    return false;
  }
  function setPaused(value){
    if(stopped)return;
    if(!value&&paused&&run?.complete&&waiting&&run.clips.length){paused=false;load(0);return;}
    sync();paused=Boolean(value);
    if(paused){audio.pause();sync();}else start();
    changed();
  }
  function setRate(value){
    if(!PDF_SPEEDS.includes(value))return;
    speed=value;audio.defaultPlaybackRate=audio.playbackRate=value;changed();check();
  }
  function complete(){
    if(!made)return;
    made.complete=true;
    if(made===run&&waiting){
      skip=0;paused=true;
      // Nothing to read from that place: no sentence is being heard any more.
      if(!run.clips.length)heard=null;
    }
    changed();
  }
  function stop(){
    if(stopped)return;
    stopped=true;release(false);root.clearInterval(ticking);audio.pause();audio.removeAttribute('src');
    free();urls.revokeObjectURL(silence);runs.length=0;run=made=heard=null;bytes=0;waiting=true;listeners.clear();
  }
  return Object.freeze({play,stop,release:()=>release(false),newRun,complete,seekBy,step,jump,setPaused,setRate,
    listen:listener=>{listeners.add(listener);},
    // Make from here on: the run being heard now.
    resume(){release(false);made=run;},
    state(){
      sync();
      return {clip:clip(),heard,time:time(),paused,waiting,rate:speed,ended:Boolean(run?.complete&&waiting),
        made:run===made,complete:Boolean(run?.complete),remaining:left(),
        first:run?.clips[0]??null,last:run?.clips.at(-1)??null,
        buffered:runs.flatMap(other=>other.clips.map(({page,spans})=>({page,spans})))};
    },
  });
}
function pdfWavHeader(bytes){
  const wav=new DataView(new ArrayBuffer(44));
  [[0,0x52494646],[8,0x57415645],[12,0x666d7420],[36,0x64617461]].forEach(([at,tag])=>wav.setUint32(at,tag));
  [[4,36+bytes],[16,16],[24,24000],[28,48000],[40,bytes]].forEach(([at,n])=>wav.setUint32(at,n,true));
  [[20,1],[22,1],[32,2],[34,16]].forEach(([at,n])=>wav.setUint16(at,n,true));
  return wav.buffer;
}
function makePdfSpeechAdapter({enabled=false,lookupView,native,createPlayer,maxPdfBytes,maxClips,opaque=false}={}){
  const bounded=n=>Number.isSafeInteger(n)&&n>0;
  const ready=enabled===true&&typeof AbortController==='function'&&
    typeof lookupView==='function'&&typeof createPlayer==='function'&&
    ['open','next','cancel'].every(key=>typeof native?.[key]==='function')&&bounded(maxClips)&&
    (opaque===true?['register','revoke'].every(key=>typeof native?.[key]==='function'):
      opaque===false&&typeof Blob==='function'&&bounded(maxPdfBytes));
  const signalOK=s=>s?.aborted===false&&typeof s.addEventListener==='function'&&typeof s.removeEventListener==='function';
  const keys=(o,...k)=>o!==null&&typeof o==='object'&&Object.keys(o).length===k.length&&
    k.every(x=>Object.prototype.hasOwnProperty.call(o,x));
  const jobID=id=>typeof id==='string'&&/^[A-Za-z0-9_-]{1,128}$/.test(id);
  const blocked=reason=>['empty','layout','language','page-range'].includes(reason)?reason:'unavailable';
  let active=null,series=null;
  function leaseForView(viewer,preview){
    if(!ready)return null;
    let scope;
    try{scope=lookupView(viewer,preview);}catch(_){return null;}
    const blob=scope?.blob,owner=scope?.owner,generation=scope?.generation,leaseSignal=scope?.signal;
    const viewTicket=scope?.viewTicket,media=scope?.media;
    if(!owner||!bounded(generation)||!signalOK(leaseSignal))return null;
    if(opaque){
      // The injected main broker provides the opaque ticket. The web view's
      // media token, owner and generation cannot create native authority.
      if(!jobID(viewTicket)||typeof media!=='string'||!/^[A-Za-z0-9_-]{32}$/.test(media)||!preview||preview.media!==media||
         preview.generation!==generation||preview.signal!==leaseSignal||typeof preview.current!=='function')return null;
    }else if(!(blob instanceof Blob)||blob.type!=='application/pdf'||!bounded(blob.size)||blob.size>maxPdfBytes)return null;
    function current(){
      try{return viewer.isConnected===true&&lookupView(viewer,preview)===scope&&scope.owner===owner&&
         scope.generation===generation&&scope.signal===leaseSignal&&!leaseSignal.aborted&&scope.current()===true&&
         (opaque?scope.viewTicket===viewTicket&&scope.media===media&&preview.current()===true:scope.blob===blob);}
      catch(_){return false;}
    }
    if(!current())return null;
    async function runPage({page,signal,onPlaying,start=null},pageInfo){
      if(!current()||!signalOK(signal)||!bounded(page)||page>10000||active)return 'unavailable';
      const task=active={}; const abort=new AbortController();
      const player=pageInfo.player;let jobId=null,leaseId=null,cancelled=false,done=false,revoked=false;
      const cleanup=[];
      const scoped=value=>opaque?{leaseId,...value}:value;
      const live=()=>active===task&&!abort.signal.aborted&&!signal.aborted&&current();
      function stop(){
        abort.abort();
        // A natural page end, or a page of which nothing was heard, keeps the
        // document player's click-owned audio.
        if((!done&&pageInfo.played)||signal.aborted||!current())pageInfo.closePlayer();
        if(jobId!==null&&!done&&!cancelled){
           cancelled=true;
           try{cleanup.push(Promise.resolve(native.cancel(scoped({jobId}))).catch(()=>{}));}catch(_){}
         }
         if(opaque&&leaseId!==null&&!revoked){
           revoked=true; // The native broker also cancels/reaps its owned job.
          try{
            cleanup.push(Promise.resolve(native.revoke({leaseId})).then(reply=>{
              if(reply?.kind==='closed')pageInfo.released=true;
            }).catch(()=>{}));
          }catch(_){}
         }
      }
      signal.addEventListener('abort',stop,{once:true});leaseSignal.addEventListener('abort',stop,{once:true});
      try{
        if(!live())return 'unavailable';
        let opened;
        // Transport names are injected; they are not public IPC registrations.
        if(opaque){
          const registered=await native.register({viewTicket},abort.signal);
          if(keys(registered,'kind','leaseId')&&registered.kind==='registered'&&jobID(registered.leaseId))leaseId=registered.leaseId;
          if(!live()||leaseId===null)return 'unavailable';
          opened=await native.open({leaseId,page,pageInfo:true,
            ...(start?.at!==undefined&&{start:start.at,startText:start.text})},abort.signal);
        }else{
          const bytes=await blob.arrayBuffer();
          if(!live()||!(bytes instanceof ArrayBuffer)||bytes.byteLength!==blob.size)return 'unavailable';
          opened=await native.open({bytes,page,generation},abort.signal);
        }
        const hasPageInfo=keys(opened,'kind','jobId','page','pageCount','skipped');
        if((hasPageInfo||keys(opened,'kind','jobId'))&&opened.kind==='opened'&&jobID(opened.jobId))jobId=opened.jobId;
        if(!live())return 'unavailable';
        if(jobId===null){
          const reason=keys(opened,'kind','reason')&&opened.kind==='blocked'?blocked(opened.reason):'unavailable';
          if(reason!=='unavailable')done=true;
          return reason;
        }
        // No guessed page count or changed edition, even after a valid open.
        if(!hasPageInfo||opened.page!==page||!bounded(opened.pageCount)||
           opened.pageCount<page||opened.pageCount>10000||
           (pageInfo.expected!==null&&opened.pageCount!==pageInfo.expected))return 'unavailable';
        pageInfo.count=opened.pageCount;pageInfo.skipped=opened.skipped===true;
        // Several sentences are made at once only for fast listening: one call
        // keeps up to 4×, two up to 8×, three up to 12×, four (the most) beyond.
        const calls=new Map(),refused=new Set();let sent=0;
        const width=()=>{const rate=player.state?.().rate??1;return rate<=4?1:rate<=8?2:rate<=12?3:4;};
        const ask=index=>{
          refused.delete(index);
          const reply=new Promise(resolve=>resolve(native.next(scoped({jobId,index}),abort.signal))).catch(()=>null)
            .then(part=>{if(part?.kind==='blocked')refused.add(index);return part;});
          calls.set(index,reply);return reply;
        };
        for(let index=0;index<=maxClips;index++){
          if(!live())return 'unavailable';
          // Nothing new is asked while a refused call waits to be sent again.
          while(sent<=maxClips&&sent<index+width()&&(sent===index||!refused.size))ask(sent++);
          let part=await calls.get(index);
          // Calls can overtake each other, and one that runs ahead is refused. Let
          // the later ones answer first, send the refused ones again in order and
          // only then make new ones, or each new one would be refused too. With
          // every earlier reply in, the second answer is believed.
          if(index&&part?.kind==='blocked'&&live()){
            const later=[];
            for(let next=index+1;next<sent;next++)later.push([next,await calls.get(next)]);
            if(!live())return 'unavailable';
            const again=ask(index);
            for(const [next,reply] of later)if(reply?.kind==='blocked')ask(next);
            part=await again;
          }
          calls.delete(index);
          if(!live()||part?.jobId!==jobId||part.index!==index)return 'unavailable';
          if(keys(part,'kind','jobId','index')&&part.kind==='done'){done=true;return index?'done':'empty';}
          if(keys(part,'kind','jobId','index','reason')&&part.kind==='blocked')return index?'unavailable':blocked(part.reason);
          // `spans` are the characters of the page that the sentence reads, in reading
          // order; `from` is the first of them and `to` follows the last one.
          const placed=keys(part,'kind','jobId','index','wav','from','to','spans')&&
            Array.isArray(part.spans)&&part.spans.length>0&&part.spans.every(span=>Array.isArray(span)&&
              span.length===2&&span.every(n=>Number.isSafeInteger(n)&&n>=0)&&span[0]<span[1])&&
            part.from===part.spans[0][0]&&part.to===part.spans.at(-1)[1];
          if(index===maxClips||!(placed||keys(part,'kind','jobId','index','wav'))||part.kind!=='chunk')return 'unavailable';
          const wav=opaque?pdfSpeechWavFromWire(part.wav):part.wav;
          if(!pdfPcmSamples(wav))return 'unavailable';
          if(!await player.play(wav,live,()=>{pageInfo.played=true;if(live())onPlaying?.();},
            placed?{page,from:part.from,to:part.to,spans:part.spans}:{page}))return 'unavailable';
        }
        return 'unavailable';
      }catch(_){return 'unavailable';}
      finally{
        signal.removeEventListener('abort',stop);leaseSignal.removeEventListener('abort',stop);
        stop();await Promise.all(cleanup);
        if(active===task)active=null;
      }
    }
    // `start` is a place on a page: {page, at, text}, or {page} for its beginning.
    // Without it, page 1. A given player outlives this reading; its owner stops it.
    async function readDocument({start=null,signal,player:owned=null,onPreparing,onPlaying}={}){
      let page=start?.page??1,pageCount=null,skipped=false,read=false,retried=0;
      const result=status=>({status,page,pageCount,skipped});
      const finished=()=>result(read?'done':'empty');
      if(!opaque||series||active||!signalOK(signal)||!current()||!bounded(page))return result('unavailable');
      const run=series={};
      let player=owned;
      const live=()=>series===run&&!signal.aborted&&current();
      const closePlayer=()=>{
        if(owned)return;
        const prior=player;player=null;
        try{prior?.stop();}catch(_){}
      };
      signal.addEventListener('abort',closePlayer,{once:true});
      leaseSignal.addEventListener('abort',closePlayer,{once:true});
      try{
        player=owned??createPlayer(1);
        while(live()){
          onPreparing?.({page,pageCount});
          if(!live())return result('stopped');
          const info={expected:pageCount,count:null,skipped:false,released:false,played:false,player,closePlayer};
          const status=await runPage({page,signal,start:start?.page===page?start:null,onPlaying:()=>{
            if(live())onPlaying?.({page,pageCount:info.count});
          }},info);
          if(info.count!==null)pageCount=info.count;
          if(!live())return result('stopped');
          // One missed page turn must not send a long paper back to its first page.
          // The second attempt repeats every check of the first.
          if(status==='unavailable'&&read&&!info.played&&info.released&&retried!==page){
            retried=page;await new Promise(resolve=>setTimeout(resolve,1000));continue;
          }
          // Pages with no Japanese (a cover, references, a full-page figure) are passed over.
          // They report no page count, so the page after the last one also ends the reading.
          const passed=['empty','language','layout'].includes(status);
          if(status==='page-range'&&page>1&&skipped)return finished();
          if((status!=='done'&&!passed)||!info.released)return result(status==='done'||passed?'unavailable':status);
          if(status==='done'){
            if(!bounded(pageCount)||page>pageCount)return result('unavailable');
            read=true;
          }
          skipped=skipped||passed||info.skipped;
          if(page===pageCount||page>=10000)return finished();
          page++;
        }
        return result('stopped');
      }catch(_){return result(live()?'unavailable':'stopped');}
      finally{
        signal.removeEventListener('abort',closePlayer);leaseSignal.removeEventListener('abort',closePlayer);
        closePlayer();if(series===run)series=null;
      }
    }
    return Object.freeze({current,readDocument,createPlayer:rate=>createPlayer(rate)});
  }
  return Object.freeze({ready,leaseForView});
}

/* Private Mac Cockpit wiring. Share its existing authenticated main socket. */
function makeCockpitPaperSpeech({enabled=false,send,invoke,randomId,AudioContext,makeAdapter}={}){
  if(enabled!==true||[send,invoke,randomId,AudioContext,makeAdapter].some(f=>typeof f!=='function'))return null;
  // Finding the PDF's message again takes long in a large conversation; a close waits for it.
  const pending=new Map(),views=new WeakMap(),VIEW_LIMIT=60000;
  const id=x=>typeof x==='string'&&/^[A-Za-z0-9_-]{1,128}$/.test(x);
  function ask(type,fields,requestId=randomId(),limit=8000){
    if(!id(requestId)||requestId.length>64||pending.has(requestId)||pending.size>=8)return Promise.resolve(null);
    return new Promise(resolve=>{
      const finish=value=>{if(!pending.delete(requestId))return;clearTimeout(timer);resolve(value);};
      const timer=setTimeout(()=>finish(null),limit);
      pending.set(requestId,finish);
      try{if(send({type,requestId,...fields})!==true)finish(null);}catch(_){finish(null);}
    });
  }
  function reply(value){
    if(value?.type!=='paper-reply'||!id(value.requestId))return false;
    const finish=pending.get(value.requestId);
    if(finish)finish(value);
    return true;
  }
  const options={
    enabled:true,opaque:true,maxClips:256,
    lookupView:viewer=>views.get(viewer),
    createPlayer:rate=>makePdfTimelinePlayer({rate}),
    native:{
      async register({viewTicket}){
        const r=await ask('paper-lease-register',{viewTicket});
        return r?.kind==='registered'&&id(r.leaseId)?{kind:'registered',leaseId:r.leaseId}:null;
      },
      revoke:({leaseId})=>ask('paper-lease-revoke',{leaseId}),
      open:args=>invoke('paper_speech_open',args),
      next:args=>invoke('paper_speech_next',args),
      cancel:args=>invoke('paper_speech_cancel',args),
    },
  };
  const adapter=makeAdapter(options);
  const prepared=new WeakMap();let closing=null;
  const token=x=>typeof x==='string'&&/^[A-Za-z0-9_-]{32}$/.test(x);
  const prepareRecorded=(ref,signal,current)=>token(ref)?prepare({ref},signal,current):Promise.resolve(null);
  // A PDF opened from a note: the server finds it again from the note and its link.
  const prepareLinked=({document,target,wiki}={},signal,current)=>token(document)&&typeof target==='string'&&target?
    prepare({note:{document,target,wiki:wiki!==false}},signal,current):Promise.resolve(null);
  async function prepare(asked,signal,current){
    if(typeof current!=='function')return null;
    const pendingClose=closing;
    if(pendingClose)await pendingClose;
    if(signal?.aborted!==false||current()!==true)return null;
    const mountId=randomId();
    const owner=Symbol('recorded Reader');let closed=false,viewer=null;
    const close=()=>{if(closed)return;closed=true;
      if(viewer&&views.get(viewer)?.owner===owner)views.delete(viewer);
      const task=ask('paper-view-close',{mountId},undefined,VIEW_LIMIT);closing=task;
      void task.then(()=>{if(closing===task)closing=null;});
    };
    signal.addEventListener('abort',close,{once:true});
    const r=await ask('paper-view-open',asked,mountId,VIEW_LIMIT), data=r?.preview;
    if(closed||signal.aborted||current()!==true||r?.kind!=='view'||!id(r.viewTicket)||data?.kind!=='pdf'||data.mime!=='application/pdf'||
       typeof data.media!=='string'||!/^[A-Za-z0-9_-]{32}$/.test(data.media)){close();return null;}
    const proof=Object.freeze({preview:Object.freeze({...data})});
    prepared.set(proof,{owner,ticket:r.viewTicket,valid:()=>!closed&&current()===true,attach(value){viewer=value;},close});
    return proof;
  }
  async function openView(viewer,scope,proof){
    const issued=prepared.get(proof);
    if(!issued||!issued.valid()||!viewer?.isConnected||scope?.current?.()!==true||
       scope.media!==proof.preview.media||scope.signal?.aborted!==false){issued?.close();return false;}
    prepared.delete(proof);issued.attach(viewer);
    scope.signal.addEventListener('abort',issued.close,{once:true});
    views.set(viewer,Object.freeze({...scope,owner:issued.owner,viewTicket:issued.ticket}));
    return true;
  }
  return Object.freeze({ready:adapter.ready,prepareRecorded,prepareLinked,openView,leaseForView:adapter.leaseForView,reply});
}

root.OrreryPaperSpeech=Object.freeze({mount:makeCockpitPaperSpeech,adapter:makePdfSpeechAdapter,
  player:makePdfTimelinePlayer,speeds:PDF_SPEEDS});
})(window);
