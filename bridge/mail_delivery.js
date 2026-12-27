/* Whether a Mail's notice was typed into its recipient's terminal, shown beside the time.
   Telemetry keeps the record; it does not say whether the Mail was read. */
(function(){
'use strict';
const SETTLE_MS=10000;
const states=new Map(); // "recipient:message id" -> {state, ts_unix, legacy}
let view=null,again=0,versionRequest=null,format=null;

const recipients=message=>[...new Set(message.recipients.map(recipient=>recipient.name))];
const record=(message,name)=>states.get(name+':'+message.key);

/* Names the recipients who had no terminal and have not written back in the thread since, or says nothing.
   Only their own Mail ends the warning, and a guessed link (possible reply) does not. */
function missing(message,to=recipients(message)){
  const thread=message.thread||message.key;
  const wroteBack=name=>[...view.messages()].some(m=>!m.peer&&m.thread===thread&&m.sender===name&&
    recipients(m).includes(message.sender)&&view.chronological(m,message)>0);
  const names=to.filter(name=>record(message,name)?.state==='no_session'&&!wroteBack(name));
  return names.length?names.join(', ')+' had no open terminal when this was sent.':'';
}

/* No record and an unconfirmed attempt show nothing, so neither looks like "not delivered". */
function word(message,{to=recipients(message),list=false}={}){
  const why=missing(message,to);
  if(why)return '<span class="mail-delivered is-missing" title="'+OC.esc(why)+'">Not delivered</span>';
  if(list||!to.length||!to.every(name=>record(message,name)?.state==='delivered'))return '';
  // Only the old format supplies a success time. The new timestamp is the attempt time.
  const records=to.map(name=>record(message,name));
  const when=records.every(r=>r.legacy)?' at '+new Date(Math.max(...records.map(r=>r.ts_unix))*1000).toTimeString().slice(0,5):'';
  return '<span class="mail-delivered" title="'+
    OC.esc("Shown in the recipient's terminal"+when+'. This does not mean it was read.')+'">Delivered</span>';
}

async function get(url){
  try{
    const response=await fetch(url,{cache:'no-store',redirect:'error'});
    if(response.ok)return await response.json();
  }catch(_){/* No evidence about the terminal. */}
}

/* A page can stay open through a Telemetry update or rollback. Share only the
   in-flight version read. Never try a second format on a failed request. */
async function read(messages=view.messages()){
  if(document.hidden)return;
  const pairs=[...messages].filter(m=>!m.peer&&/^[1-9]\d{0,18}$/.test(m.key)&&
    (typeof m.id!=='number'||Number.isSafeInteger(m.id))).flatMap(m=>{
    const remote=new Set(m.recipients.filter(r=>r.isLocal===false||r.party?.isLocal===false).map(r=>r.name));
    return recipients(m).filter(name=>/^[\w.-]+$/.test(name)&&!remote.has(name)&&record(m,name)?.state!=='delivered')
      .map(name=>[name,m.key]);
  });
  if(!pairs.length)return;
  const version=await (versionRequest??=get('/api/version').finally(()=>{versionRequest=null;}));
  if(document.hidden||version?.ok===false||![87,88,89].includes(version?.api))return;
  const legacy=version.api===87,changed=new Set();
  if(format?.legacy!==legacy)format={legacy}; // also fences old replies after a rollback
  const current=format;
  for(let start=0;start<pairs.length;start+=100){
    const batch=pairs.slice(start,start+100);
    const url=legacy?'/telemetry/mail/delivery?'+new URLSearchParams(batch.map(([name,id])=>['of',name+':'+id])):
      '/api/mail/terminal-delivery?ids='+[...new Set(batch.map(([,id])=>id))].join(',');
    const answer=await get(url),rows=answer?.deliveries;
    if(current!==format||answer?.ok!==true||!rows||typeof rows!=='object'||Array.isArray(rows)!==legacy)break;
    const indexed=legacy?new Map(rows.filter(r=>typeof r?.recipient==='string'&&Number.isSafeInteger(r.id))
      .map(r=>[r.recipient+':'+r.id,r])):null;
    // A Mail can have other recipients. Only take the exact pairs we requested.
    for(const [name,id] of batch){
      const key=name+':'+id,previous=states.get(key);
      if(!legacy&&(!rows[id]||typeof rows[id]!=='object'||Array.isArray(rows[id])))continue;
      // API 88 can withhold a first no_session during startup. Only withdraw
      // the old warning when this particular Mail has been answered.
      if(!legacy&&previous?.legacy&&previous.state==='no_session'&&!Object.hasOwn(rows[id],name)){
        states.delete(key);changed.add(id);continue;
      }
      const entry=legacy?indexed.get(key):rows[id][name];
      const success=legacy?'delivered':'shown',time=entry?.ts_unix;
      if(![success,'no_session','unconfirmed'].includes(entry?.state))continue;
      if(!Number.isFinite(time)||time<=0||!Number.isFinite(new Date(time*1000).getTime()))continue;
      if(previous?.state==='delivered'||previous?.ts_unix>time)continue;
      const state=entry.state===success?'delivered':entry.state;
      states.set(key,{state,ts_unix:time,legacy});
      if(previous?.state!==state)changed.add(id);
    }
  }
  if(changed.size)view.repaint(changed);
}

/* The record follows a Mail within seconds: read now for the Mail before it, and once more for this one
   on a later roster tick. Nothing is asked while no Mail comes. */
function listed(){again=Date.now()+SETTLE_MS;void read();}
document.addEventListener('oc:agents',()=>{
  if(!again||Date.now()<again||document.hidden)return;
  again=0;void read();
});

/* In an opened Mail the word stays out of the body's markup, so one that comes later does not draw the text again. */
function show(host,message,{opened=false}={}){
  host.querySelector('.mail-delivered')?.remove();
  host.querySelector('.drawer-route time')?.insertAdjacentHTML('beforebegin',word(message));
  if(opened)void read([message]);
}
window.OrreryMailDelivery=Object.freeze({attach(next){view=next;},missing,word,listed,show});
})();
