/* A small record of what the page held, for the screen that goes black. A page cannot tell that it
   is black, so it notes counts every minute and when it is loaded or left (a reload included), and
   the entries before the trouble can be read afterwards. A black screen may be noticed hours later:
   a day is kept, older minutes thinned to one in ten.

   Counts only: no message text, subjects, names or paths, and only the type of the last error.
   Kept in this window's localStorage (not one of the synced preference keys), at most LIMIT entries;
   nothing is sent anywhere. Read with OrreryScreenRecord.read(). */
(function(){
  'use strict';
  const KEY='orrery.screen-record.v1',PERIOD=60000,SAMPLE=500;
  // FINE newest entries are kept as they are, and LIMIT holds a day even with an error every minute.
  const FINE=120,COARSE=600000,BEFORE_OPEN=10,LIMIT=1700;
  const CHECK=5000,QUIET=5000,LATEST=300000;
  let lastError=null;
  const note=error=>{const name=String(error?.name||'');
    lastError={kind:/^[A-Za-z]{0,40}Error$/.test(name)?name:'Error',at:Date.now()};};
  addEventListener('error',event=>note(event.error));
  addEventListener('unhandledrejection',event=>note(event.reason));

  // Elements whose style can give them a layer of their own. Reading every style of a large page
  // would itself stall it, so about SAMPLE elements are read and the count is scaled up. What is not
  // drawn (closed panels, far rows) holds no layer, and reading its style makes WebKit lay it out.
  function layered(all){
    const step=Math.max(1,all.length/SAMPLE);let read=0,hits=0;
    for(let at=0;at<all.length;at+=step){
      const element=all[Math.min(all.length-1,Math.floor(at+(step>1?Math.random()*step:0)))];
      read++;
      if(element.checkVisibility?.({contentVisibilityAuto:true})===false)continue;
      const style=getComputedStyle(element);
      if(style.position!=='static'||style.transform!=='none'||style.willChange!=='auto'||style.filter!=='none'||
         style.opacity!=='1'||style.overflowX!=='visible'||style.isolation==='isolate')hits++;
    }
    return read?Math.round(hits*all.length/read):0;
  }
  function read(){
    try{const value=JSON.parse(localStorage.getItem(KEY));return Array.isArray(value)?value:[];}catch(_){return [];}
  }
  // Of the older timed entries one per ten minutes stays. Entries with an error stay, and so do the
  // ones just before the page was opened again: that is where the trouble was.
  function thin(entries){
    const recent=entries.length-FINE,slots=new Set();
    const opened=entry=>entry.why==='load'||entry.why==='reload';
    return entries.filter((entry,at)=>{
      if(at>=recent||entry.why!=='timer'||entry.error||entries.slice(at+1,at+1+BEFORE_OPEN).some(opened))return true;
      const slot=Math.floor(entry.at/COARSE);
      if(slots.has(slot))return false;
      slots.add(slot);return true;
    }).slice(-LIMIT);
  }
  // A light entry leaves out what has to search or style the page: null is "not measured", not 0.
  function record(why,light){
    try{
      const all=document.getElementsByTagName('*'),count=selector=>document.querySelectorAll(selector).length;
      const entry={at:Date.now(),why,elements:all.length,layered:light?null:layered(all),
        rows:light?null:count('.conversation-events>*'),
        skipped:light?null:count('.conversation-events>.conversation-far'),
        mailRows:light?null:count('.mail-assignment'),width:innerWidth,height:innerHeight,scale:devicePixelRatio,
        hidden:document.hidden,error:lastError};
      localStorage.setItem(KEY,JSON.stringify(thin([...read(),entry])));
      lastError=null; // an error is noted on one entry
    }catch(_){/* storage full or blocked: the record is only a help */}
  }
  addEventListener('load',()=>record(performance.getEntriesByType('navigation')[0]?.type==='reload'?'reload':'load'));
  addEventListener('pagehide',()=>record('leave'));
  // Reading styles takes tens of milliseconds on a large page: a full entry waits for a pause in
  // the input, and while the input goes on a light one is written every few minutes instead. A
  // hidden window is recorded too; the screen may go black while nobody looks.
  let due=Date.now()+PERIOD,used=0;
  for(const type of ['keydown','pointerdown','wheel','input','compositionstart'])
    addEventListener(type,()=>{used=Date.now();},{capture:true,passive:true});
  setInterval(()=>{
    const now=Date.now();
    if(now<due)return;
    if(now-used>=QUIET){due=now+PERIOD;record('timer');}
    else if(now>=due+LATEST){due=now;record('timer',true);} // the full entry is still owed
  },CHECK);
  window.OrreryScreenRecord={read,record};
})();
