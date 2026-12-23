/* A small record of what the page held, for the screen that goes black. A page cannot tell that it
   is black, so it notes counts every minute and when it is loaded or left (a reload included), and
   the entries before the trouble can be read afterwards.

   Counts only: no message text, subjects, names or paths, and only the type of the last error.
   Kept in this window's localStorage (not one of the synced preference keys), newest LIMIT entries;
   nothing is sent anywhere. Read with OrreryScreenRecord.read(). */
(function(){
  'use strict';
  const KEY='orrery.screen-record.v1',LIMIT=120,PERIOD=60000,SAMPLE=2000;
  let lastError=null;
  const note=error=>{const name=String(error?.name||'');
    lastError={kind:/^[A-Za-z]{0,40}Error$/.test(name)?name:'Error',at:Date.now()};};
  addEventListener('error',event=>note(event.error));
  addEventListener('unhandledrejection',event=>note(event.reason));

  // Elements whose style can give them a layer of their own. Reading every style of a large page
  // would itself stall it, so about SAMPLE elements are read and the count is scaled up.
  function layered(all){
    const step=Math.max(1,all.length/SAMPLE);let read=0,hits=0;
    for(let at=0;at<all.length;at+=step){
      const element=all[Math.min(all.length-1,Math.floor(at+(step>1?Math.random()*step:0)))];
      const style=getComputedStyle(element);read++;
      if(style.position!=='static'||style.transform!=='none'||style.willChange!=='auto'||style.filter!=='none'||
         style.opacity!=='1'||style.overflowX!=='visible'||style.isolation==='isolate')hits++;
    }
    return read?Math.round(hits*all.length/read):0;
  }
  function read(){
    try{const value=JSON.parse(localStorage.getItem(KEY));return Array.isArray(value)?value:[];}catch(_){return [];}
  }
  function record(why){
    try{
      const all=document.getElementsByTagName('*'),count=selector=>document.querySelectorAll(selector).length;
      const entry={at:Date.now(),why,elements:all.length,layered:layered(all),
        rows:count('.conversation-events>*'),skipped:count('.conversation-events>.conversation-far'),
        mailRows:count('.mail-assignment'),width:innerWidth,height:innerHeight,scale:devicePixelRatio,
        hidden:document.hidden,error:lastError};
      localStorage.setItem(KEY,JSON.stringify([...read(),entry].slice(-LIMIT)));
    }catch(_){/* storage full or blocked: the record is only a help */}
  }
  addEventListener('load',()=>record(performance.getEntriesByType('navigation')[0]?.type==='reload'?'reload':'load'));
  addEventListener('pagehide',()=>record('leave'));
  setInterval(()=>{if(!document.hidden)record('timer');},PERIOD);
  window.OrreryScreenRecord={read,record};
})();
