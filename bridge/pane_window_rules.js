/* What a pane window is called, where it opens and what brings its session back: DOM-free rules,
   loaded before the main script of cockpit.html, which opens and closes the windows. */
/* ── pane windows: one session taken out of the cockpit (2026-09-29) ──
   A popped-out pane is the same cockpit page in solo mode
   (?solo=1&session=NAME), floating over the cockpit in an iframe or shown in
   its own window: a browser popup (Mac browser, and the Windows browser under
   WSL) or a Tauri window in ORRERY.app.  Each is one more websocket peer on
   the session's existing recorder, so tmux sees no new client.  The cockpit
   detaches the session while it is out and attaches it again when the window
   closes, so one session is never drawn at two sizes at once. */
const PANE_WINDOW_CHANNEL='orrery-pane-windows';
const PANE_DRAG_THRESHOLD=8;
function soloSessionFrom(search){
  const q=new URLSearchParams(search||'');
  return q.get('solo')==='1'?(q.get('session')||'').trim():'';
}
function paneWindowUrl(href,session){
  const url=new URL(href);
  const next=new URLSearchParams({solo:'1',session});
  const ws=url.searchParams.get('ws');
  if(ws)next.set('ws',ws); /* a cockpit pointed at another backend keeps it */
  const demo=url.searchParams.get('demo');
  if(demo)next.set('demo',demo); /* so does a page in demo mode */
  const maskWords=url.searchParams.get('mask');
  if(maskWords)next.set('mask',maskWords); /* and its extra words */
  url.search=next.toString();url.hash='';
  return url.toString();
}
/* Which backend a page talks to.  Pages on one origin can point at
   different backends (?ws=), and two backends can each have a session with
   the same name, so every window name, channel message and draft key carries
   this scope as well as the session name. */
function paneScopeFrom(wsUrl){
  try{const url=new URL(wsUrl);return `${url.protocol}//${url.host}${url.pathname}`;}
  catch(_){return String(wsUrl||'');}
}
/* The same scope as seen from a page address: its ?ws= override, or the
   /ws endpoint of its own origin (how the cockpit picks wsUrl). */
function paneScopeFromPageUrl(href){
  try{
    const url=new URL(href);
    const scheme=url.protocol==='https:'?'wss':'ws';
    return paneScopeFrom(url.searchParams.get('ws')||`${scheme}://${url.host}/ws`);
  }catch(_){return '';}
}
function paneMessageInScope(msg,scope){
  return Boolean(msg)&&typeof msg.scope==='string'&&msg.scope===scope;
}
function paneWindowName(scope,session){
  const bytes=new TextEncoder().encode(`${scope}\n${session}`);
  return 'orrery-pane-'+Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('');
}
/* A pane window has its own composer, so it keeps its own unsent text; the
   cockpit's draft stays the cockpit's. */
function paneDraftKey(scope,session){
  return `oc-prompt-draft:pane:${encodeURIComponent(scope)}:${encodeURIComponent(session)}`;
}
/* What happens to a window's unsent text when its session comes back:
   restored into an empty cockpit composer, never written over text the
   cockpit already holds (then it stays for the next time the window opens). */
function returnedDraftPlan(cockpitText,paneText){
  if(!String(paneText||'').trim())return 'none';
  const current=String(cockpitText||'');
  if(!current.trim()||current===paneText)return 'restore';
  return 'keep';
}
/* Every page appends to the one stored history, so a page merges into what
   is stored now instead of writing back the copy it loaded at start. */
function mergePromptHistory(stored,text,limit=50){
  const list=(Array.isArray(stored)?stored:[]).filter(item=>typeof item==='string');
  if(list[list.length-1]!==text)list.push(text);
  return list.slice(-limit);
}
/* Where a released pointer means "outside the cockpit".  Client coordinates
   are used, not screen ones: a hidden or zoomed window reports outer sizes of
   0 or in other units, and the prototype opened a window on a drop that was
   inside the page because of that.  The last few pixels along each edge count
   as outside too: a maximized or full-screen window has no outside to drop
   on (the usual case for a browser on Windows). */
const PANE_EDGE_PX=8;
function pointerLeftViewport(clientX,clientY,width,height,edge=PANE_EDGE_PX){
  if(![clientX,clientY,width,height].every(Number.isFinite)||width<=0||height<=0)return false;
  return clientX<edge||clientY<edge||clientX>=width-edge||clientY>=height-edge;
}
/* Open the window under the pointer, title bar first, and keep it on the
   screen the pointer is on. */
function paneWindowGeometry({screenX,screenY,width,height,availLeft=0,availTop=0,availWidth,availHeight}){
  const w=Math.round(Math.max(360,Math.min(width||760,availWidth||width||760)));
  const h=Math.round(Math.max(240,Math.min(height||520,availHeight||height||520)));
  let left=Math.round((Number.isFinite(screenX)?screenX:availLeft+80)-w/2);
  let top=Math.round((Number.isFinite(screenY)?screenY:availTop+80)-14);
  if(Number.isFinite(availWidth)&&availWidth>0)left=Math.max(availLeft,Math.min(left,availLeft+availWidth-w));
  if(Number.isFinite(availHeight)&&availHeight>0)top=Math.max(availTop,Math.min(top,availTop+availHeight-h));
  return {left,top,width:w,height:h};
}
/* A floating pane may hang off the cockpit, but its title bar stays
   reachable: at least `keep` px of it inside horizontally, and the bar row
   fully inside vertically. */
function clampFloatRect({left,top,width,height},vw,vh,keep=96,bar=30){
  const minLeft=keep-width,maxLeft=vw-keep;
  return {
    left:Math.round(Math.max(minLeft,Math.min(left,maxLeft))),
    top:Math.round(Math.max(0,Math.min(top,vh-bar))),
    width:Math.round(width),height:Math.round(height),
  };
}
/* Which channel messages change the cockpit's record of a session that is
   out.  Floats are owned by this page and ignore the channel; a window is
   matched on the instance that announced itself, so the float it replaced
   saying goodbye does not bring the session back. */
function paneWindowMessageEffect(entry,msg){
  if(!msg||typeof msg.session!=='string'||!msg.session)return 'ignore';
  if(msg.type==='open'){
    if(!entry)return 'adopt';
    if(entry.kind==='window'&&!entry.instance)return 'bind';
    return 'ignore';
  }
  if(msg.type==='closed'){
    if(entry&&entry.kind==='window'&&entry.instance&&entry.instance===msg.id)return 'return';
    return 'ignore';
  }
  if(msg.type==='return'){
    if(!entry)return 'ignore';
    if(entry.kind==='float'||!entry.instance||entry.instance===msg.id)return 'return';
    return 'ignore';
  }
  return 'ignore';
}
