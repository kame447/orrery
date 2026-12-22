/* Read-only update status for the linked machines. No new peer write routes. */
(function(root){
  'use strict';
  const SHA=/^[a-f0-9]{40}$/;
  const REPO=/^[A-Za-z0-9][A-Za-z0-9-]*\/[A-Za-z0-9_.-]+$/;
  const PEER=/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
  const states={current:'Synced',updating:'Updating',pending_restart:'Restart pending',
    deferred:'Deferred',failed:'Needs attention'};
  const reasons={
    'live agent sessions exist; update deferred':'Live agent sessions',
    'local checkout has uncommitted changes':'Local changes',
    'previous update needs operator review; use --retry only after resolving it':'Previous update needs review',
    'waiting for the desktop backend to restart':'Waiting for desktop restart',
    'local cockpit health is unavailable':'Cockpit health unavailable',
    'local cockpit identity or restart guard could not be verified':'Cockpit identity or restart guard unverified',
    'local live roster is unavailable':'Live roster unavailable',
    'local live roster could not be verified':'Live roster unverified',
    'Telemetry dashboard is not answering':'Telemetry unavailable',
    'Telemetry dashboard identity could not be verified':'Telemetry identity unverified',
    'running cockpit is behind its installed revision':'Running cockpit is behind installed revision',
    'existing cockpit update is not yet running':'Existing update is not running',
    'Update check failed; see local scheduler log':'Check local scheduler log',
    'No fleet release published yet':'No fleet release published yet',
    'Fleet release check unavailable':'Release check unavailable',
  };
  const valid=(value,pattern)=>typeof value==='string'&&pattern.test(value)?value:null;
  const pair=(value,pattern)=>({cockpit:valid(value?.cockpit,pattern),telemetry:valid(value?.telemetry,pattern)});
  function normalize(raw,now=Math.floor(Date.now()/1000)){
    if(!raw||raw.schema!==1||!Object.hasOwn(states,raw.status)||
       !Number.isSafeInteger(raw.checked_at)||raw.checked_at<=0)return null;
    const installed=pair(raw.installed,SHA),released=pair(raw.released,SHA);
    const running=valid(raw.running_cockpit,SHA);
    const repositories=pair(raw.repositories,REPO);
    const age=now-raw.checked_at;
    let status=raw.status,label=states[status];
    if(age>900||age< -120){status='stale';label='Status stale';}
    else if(status==='current'&&(!released.cockpit||!released.telemetry||
        installed.cockpit!==released.cockpit||installed.telemetry!==released.telemetry||
        running!==released.cockpit)){status='unknown';label='Not verified';}
    return {status,label,installed,released,running,repositories,checkedAt:raw.checked_at,
      reason:Object.hasOwn(reasons,raw.reason)?reasons[raw.reason]:null};
  }
  function compareRelease(local,remote){
    if(!local?.released.cockpit||!local?.released.telemetry||
       !remote?.released.cockpit||!remote?.released.telemetry)return false;
    return local.released.cockpit!==remote.released.cockpit||
      local.released.telemetry!==remote.released.telemetry||
      ['cockpit','telemetry'].some(key=>local.repositories[key]&&remote.repositories[key]&&
        local.repositories[key].toLowerCase()!==remote.repositories[key].toLowerCase());
  }
  function machines(snapshot){
    const rows=snapshot?.configured===false||snapshot?.synthetic?[]:
      Array.isArray(snapshot?.machines)?snapshot.machines:[];
    const local=rows.find(row=>row?.isLocal)||{isLocal:true,name:'This machine'};
    const result=[{name:String(local.name||'This machine'),key:'local',url:'/api/machine-resources'}];
    const seen=new Set();
    for(const row of rows){
      if(!row||row.isLocal||row.shareable===false)continue;
      const peer=String(row.peer_id||row.peer_label||row.slug||row.name||'');
      if(seen.has(peer))continue;
      seen.add(peer);
      result.push({name:String(row.name||peer||'Remote machine'),key:peer,
        url:PEER.test(peer)?'/telemetry/peer-relay/'+encodeURIComponent(peer)+'/api/machine-resources':null,
        offline:row.connection?.state==='offline'});
    }
    return result;
  }
  function mount(){
    const host=document.getElementById('fleetSyncStatus');
    const settings=document.getElementById('settingsPopover');
    const refresh=document.getElementById('fleetSyncRefresh');
    const summary=document.getElementById('fleetSyncSummary');
    if(!host||!settings||!refresh||!summary)return;
    let busy=false,timer=null,visibleBefore=false,lastDirectoryKey='';
    const visible=()=>settings.matches(':popover-open')&&host.getClientRects().length>0;
    const directory=()=>machines(typeof currentCrewPeerSnapshot==='function'?currentCrewPeerSnapshot():null);
    const directoryKey=rows=>JSON.stringify(rows.map(({key,name,url,offline})=>[key,name,url,offline]));
    function node(tag,text,cls){
      const element=document.createElement(tag);
      if(text!=null)element.textContent=text;
      if(cls)element.className=cls;
      return element;
    }
    function revision(text){
      const item=node('code',text?text.slice(0,8):'—');
      if(text)item.title=text;
      return item;
    }
    function line(title,installed,target){
      const el=node('div',null,'fleet-sync-revision');
      el.append(node('span',title),revision(installed),node('span','→'),revision(target));
      return el;
    }
    function render(rows){
      const local=rows[0]?.status;
      const list=document.createDocumentFragment();
      for(const row of rows){
        const el=node('div',null,'fleet-sync-machine');el.dataset.fleetMachine=row.key;
        const heading=node('div',null,'fleet-sync-head');
        const name=typeof OrreryDemo!=='undefined'?OrreryDemo.mask(row.name):row.name;
        const status=row.status;
        const different=status?.status!=='stale'&&local?.status!=='stale'&&compareRelease(local,status);
        const label=row.offline?'Offline':row.unavailable?'Unavailable':different?'Different release':
          status?.label||'Not reported';
        heading.append(node('span',name),node('span',label,'fleet-sync-label'));
        heading.lastChild.dataset.state=different?'deferred':row.offline||row.unavailable?'unknown':status?.status||'unknown';
        el.append(heading);
        if(status){
          el.append(line('Cockpit',row.running||status.running,status.released.cockpit));
          el.append(line('Telemetry',status.installed.telemetry,status.released.telemetry));
          if(status.installed.cockpit&&status.installed.cockpit!==(row.running||status.running)){
            const installed=node('div','Installed cockpit: ','settings-help');
            installed.append(revision(status.installed.cockpit));el.append(installed);
          }
          const source=[status.repositories.cockpit,status.repositories.telemetry].filter(Boolean).join(' · ');
          if(source)el.append(node('div',source,'settings-help fleet-sync-source'));
          const timestamp=new Date(status.checkedAt*1000);
          const checked=Number.isFinite(timestamp.getTime())?timestamp.toLocaleString():'—';
          el.append(node('div',(status.reason?status.reason+' · ':'')+'Last check '+checked,'settings-help'));
        }else if(row.running){
          const running=node('div','Running cockpit: ','settings-help');
          running.append(revision(row.running));el.append(running);
        }
        if(!status&&!row.offline&&!row.unavailable)el.append(node('div','No scheduler status received.','settings-help'));
        list.append(el);
      }
      host.replaceChildren(list);
      const known=rows.filter(row=>row.status&&!row.offline&&!row.unavailable).length;
      summary.textContent=known+' / '+rows.length+' machines reporting';
    }
    async function get(url){
      if(!url)return null;
      const controller=new AbortController();
      const timeout=setTimeout(()=>controller.abort(),8000);
      try{
        const response=await fetch(url,{cache:'no-store',signal:controller.signal});
        return response.ok?await response.json():null;
      }catch(_){return null;}
      finally{clearTimeout(timeout);}
    }
    async function poll(){
      if(busy||!visible())return;
      busy=true;refresh.disabled=true;
      try{
        const rows=directory();
        lastDirectoryKey=directoryKey(rows);
        const payloads=await Promise.all(rows.map(async row=>{
          const [data,health]=await Promise.all([row.offline?null:get(row.url),
            row.key==='local'?get('/telemetry/health'):null]);
          const running=valid(health?.commit,SHA);
          const status=normalize(data?.fleet_sync);
          if(status&&running&&status.status==='current'&&status.running!==running){
            status.status='unknown';status.label='Not verified';
          }
          return {...row,status,running,unavailable:!data&&!running&&!row.offline};
        }));
        if(visible())render(payloads);
      }finally{busy=false;refresh.disabled=false;
        if(visible()&&directoryKey(directory())!==lastDirectoryKey)void poll();}
    }
    function visibility(){
      const now=visible();
      if(now&&!visibleBefore){void poll();timer=setInterval(poll,60000);}
      if(!now&&visibleBefore){clearInterval(timer);timer=null;}
      visibleBefore=now;
    }
    refresh.addEventListener('click',()=>void poll());
    settings.addEventListener('toggle',visibility);
    new MutationObserver(visibility).observe(host.closest('section'),{attributes:true,attributeFilter:['data-active','data-match','data-search-hidden']});
    document.addEventListener('oc:peer-preview-data',()=>{
      if(visible()&&directoryKey(directory())!==lastDirectoryKey)void poll();
    });
    visibility();
  }
  if(typeof module!=='undefined'&&module.exports)module.exports={normalize,compareRelease,machines};
  else if(root.document)mount();
})(typeof window!=='undefined'?window:globalThis);
