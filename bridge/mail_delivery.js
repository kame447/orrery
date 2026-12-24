/* Whether a Mail's notice was typed into its recipient's terminal, shown beside the time.
   Telemetry keeps the record; it does not say whether the Mail was read. */
(function(){
'use strict';
const SETTLE_MS=10000;
const states=new Map(); // "recipient:message id" -> {state, ts_unix}
let view=null,again=0;

const recipients=message=>[...new Set(message.recipients.map(recipient=>recipient.name))];
const record=(message,name)=>states.get(name+':'+message.key);

/* No record and an unconfirmed attempt show nothing, so neither looks like "not delivered". */
function word(message,{to=recipients(message),replied=false,list=false}={}){
  const missing=replied?[]:to.filter(name=>record(message,name)?.state==='no_session');
  if(missing.length)return '<span class="mail-delivered is-missing" title="'+
    OC.esc(missing.join(', ')+' had no open terminal when this was sent.')+'">Not delivered</span>';
  if(list||!to.length||!to.every(name=>record(message,name)?.state==='delivered'))return '';
  const at=new Date(Math.max(...to.map(name=>record(message,name).ts_unix))*1000).toTimeString().slice(0,5);
  return '<span class="mail-delivered" title="'+
    OC.esc("Shown in the recipient's terminal at "+at+'. This does not mean it was read.')+'">Delivered</span>';
}

/* Ask about everything not known to be delivered. An older Telemetry has no record and answers 404. */
async function read(messages=view.messages()){
  if(document.hidden)return;
  const pairs=[...messages].filter(message=>!message.peer&&/^[1-9]\d*$/.test(message.key)).flatMap(message=>
    recipients(message).filter(name=>/^[\w.-]+$/.test(name)&&record(message,name)?.state!=='delivered')
      .map(name=>['of',name+':'+message.key]));
  const changed=new Set();
  for(let start=0;start<pairs.length;start+=100){
    const answer=await fetch('/telemetry/mail/delivery?'+new URLSearchParams(pairs.slice(start,start+100)),{cache:'no-store'})
      .then(response=>response.ok?response.json():null).catch(()=>null);
    if(!Array.isArray(answer?.deliveries))break;
    for(const {recipient,id,state,ts_unix} of answer.deliveries){
      const key=recipient+':'+id;
      if((states.get(key)?.state||'unknown')===state)continue;
      states.set(key,{state,ts_unix});changed.add(String(id));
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
function show(host,message,{replied,opened}){
  host.querySelector('.mail-delivered')?.remove();
  host.querySelector('.drawer-route time')?.insertAdjacentHTML('beforebegin',word(message,{replied}));
  if(opened)void read([message]);
}
window.OrreryMailDelivery=Object.freeze({attach(next){view=next;},word,listed,show});
})();
