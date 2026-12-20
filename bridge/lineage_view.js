/* Lineage: the full screen of the Mini Graph's Lineage view. One parent/child
   forest, even when a family crosses machines; the machine is told by colour
   only (node ring and a soft cloud behind the tree). Layout, parent matching
   and the ground drawing live here; orrery_view.js draws the agents. */
(function(root){
'use strict';

const SLOT=176,ROW=186,TREE_GAP=60,MARGIN=40;
const MIN_HEIGHT=700,PACK_WIDTH=1500;
const LONE_SLOT=140,LONE_ROW=112,LONE_SCALE=.82,LONE_COLUMNS=8;
const TOP=64;
// Space a node takes above and below its centre, ring and caption included.
const ABOVE=36,BELOW=80;
// The agents below the line need room for their heading above them.
const LONE_TOP=64,LONE_HEAD=48;

const lower=value=>String(value||'').toLowerCase();

/* agents: [{key,name,machine}]. machines: [{id,aliases:[...],labels:[...]}].
   Telemetry's parent state and resolved party take precedence over a recorded
   "Name" or "Name@machine" address. Returns child -> parent.
   A parent that is not on screen, and any link closing a cycle, is left out. */
function resolveParents(agents,machines,{stateOf=()=>'',partyOf=()=>null,addressOf=()=>''}={}){
  const find=(name,machine)=>agents.find(other=>
    other.machine===machine&&lower(other.name)===lower(name));
  const machineIds=new Map();
  for(const {id,aliases=[]} of machines||[]){
    for(const key of [id,...aliases])if(key)machineIds.set(key,id);
  }
  const parents=new Map();
  for(const agent of agents){
    if(stateOf(agent)==='top')continue;
    let found=null;
    const party=partyOf(agent);
    if(party?.name&&party.machine_id){
      const id=machineIds.get(party.machine_id)||party.machine_id;
      found=agents.find(other=>other.machine===id&&other.name===party.name);
    }else{
      const address=String(addressOf(agent)||'').trim();
      const at=address.indexOf('@');
      if(at<0){
        if(address)found=find(address,agent.machine);
      }else{
        const label=lower(address.slice(at+1));
        const machine=(machines||[]).find(m=>(m.labels||[]).some(v=>v&&lower(v)===label));
        if(machine)found=find(address.slice(0,at),machine.id);
      }
    }
    if(!found||found.key===agent.key)continue;
    let cursor=found.key;
    while(cursor&&cursor!==agent.key)cursor=parents.get(cursor);
    if(!cursor)parents.set(agent.key,found.key);
  }
  return parents;
}

/* Mail is not lineage. Only arrange agents within an existing rank/section:
   keep connected peers together and shorten their links with bounded adjacent
   swaps. Preserve the original order for equal costs and unrelated agents. */
function orderMailPeers(keys,edges){
  if(keys.length<3||!edges.length)return keys;
  const adjacent=new Map(keys.map(key=>[key,new Set()]));
  for(const {a,b} of edges){
    if(a===b||!adjacent.has(a)||!adjacent.has(b))continue;
    adjacent.get(a).add(b);adjacent.get(b).add(a);
  }
  const seen=new Set(),order=[],rank=new Map(keys.map((key,i)=>[key,i]));
  for(const key of keys){
    if(seen.has(key))continue;
    const component=[key];seen.add(key);
    for(let i=0;i<component.length;i++){
      for(const other of adjacent.get(component[i])){
        if(!seen.has(other)){seen.add(other);component.push(other);}
      }
    }
    // The same graph can arrive in a different edge order after a poll.
    component.sort((a,b)=>rank.get(a)-rank.get(b));
    const index=new Map(component.map((k,i)=>[k,i]));
    const swap=i=>{
      const a=component[i],b=component[i+1];
      let delta=0;
      for(const other of adjacent.get(a))if(other!==b)
        delta+=Math.abs(i+1-index.get(other))-Math.abs(i-index.get(other));
      for(const other of adjacent.get(b))if(other!==a)
        delta+=Math.abs(i-index.get(other))-Math.abs(i+1-index.get(other));
      if(delta<0){component[i]=b;component[i+1]=a;index.set(a,i+1);index.set(b,i);}
    };
    for(let pass=0;pass<2;pass++){
      for(let i=0;i<component.length-1;i++)swap(i);
      for(let i=component.length-2;i>=0;i--)swap(i);
    }
    order.push(...component);
  }
  return order;
}

function serviceRootKind(agent){
  if(!agent||agent.synthetic===true)return '';
  if(agent.node_kind==='external_mcp'){
    const target=agent.mailNodeTarget||agent;
    if(typeof target.mail_instance_id!=='string'||!target.mail_instance_id||
       !Number.isSafeInteger(target.mail_agent_id)||target.mail_agent_id<1)return '';
    return 'external-mcp';
  }
  if(agent.node_kind==='terminal'||agent.terminal===true)return '';
  if(agent.provider==='dot'&&agent.program==='orrery-dot')return 'dot';
  if(agent.provider==='muse'&&agent.program==='orrery-muse')return 'muse';
  return '';
}

/* Parents above their children. Families that do not fit side by side wrap
   onto the next shelf; unrelated agents with neither parent nor child sit small below. */
function layout(keys,parents,{compact=false,slot=SLOT,mailEdges=[],topShelfKeys=[],familyAnchors=new Set()}={}){
  const pinned=new Set(topShelfKeys),topKeys=keys.filter(key=>pinned.has(key));
  if(topKeys.length){
    // This is geometry only. The caller still draws every original parent link.
    const normal=keys.filter(key=>!pinned.has(key));
    // Removing a seat from this layout pass does not make its real relatives loners.
    const relatives=new Set();
    parents.forEach((parent,child)=>{
      if(pinned.has(parent)!==pinned.has(child))relatives.add(pinned.has(parent)?child:parent);
    });
    const rest=layout(normal,parents,{compact,slot,mailEdges,familyAnchors:relatives});
    const columns=Math.max(1,Math.floor(PACK_WIDTH/slot));
    const width=Math.max(rest.width,Math.min(columns,topKeys.length)*slot+MARGIN*2);
    const rows=Math.ceil(topKeys.length/columns),dy=rows*ROW;
    const positions=new Map();
    topKeys.forEach((key,i)=>{
      const row=Math.floor(i/columns),count=Math.min(columns,topKeys.length-row*columns);
      const x=width/2+(i%columns-(count-1)/2)*slot,y=(compact?48:TOP)+row*ROW;
      positions.set(key,{x,y,scale:LONE_SCALE,loner:false,independent:true,topShelf:true});
    });
    rest.positions.forEach((point,key)=>positions.set(key,{...point,x:point.x+(width-rest.width)/2,y:point.y+dy}));
    return {...rest,width,height:normal.length?rest.height+dy:Math.max(rest.height,(compact?48:TOP)+dy-ROW+BELOW+16),
      positions,dividerY:rest.dividerY===null?null:rest.dividerY+dy};
  }
  const lonerTop=compact?56:LONE_TOP;
  const children=new Map(keys.map(key=>[key,[]]));
  keys.forEach(key=>{
    const parent=parents.get(key);
    if(parent&&children.has(parent))children.get(parent).push(key);
  });
  const height=key=>children.get(key).reduce((n,c)=>Math.max(n,height(c)+1),0);
  const leaves=key=>children.get(key).reduce((n,c)=>n+leaves(c),0)||1;
  children.forEach(list=>list.sort((a,b)=>height(b)-height(a)));
  const isRoot=key=>!children.has(parents.get(key));
  const topLevel=keys.filter(isRoot);
  const familyRoots=topLevel.filter(key=>children.get(key).length||familyAnchors.has(key));
  // A top-level agent without children is still a peer of a family root.
  // When their Mail links are visible, keep the connected roots in the
  // same shelf rather than placing those peers below the root's children.
  // Only top-level Mail links affect this placement; they never become parents.
  const adjacency=new Map(topLevel.map(key=>[key,new Set()]));
  for(const {a,b} of mailEdges){
    if(a===b||!adjacency.has(a)||!adjacency.has(b))continue;
    adjacency.get(a).add(b);adjacency.get(b).add(a);
  }
  const inFamilyShelf=new Set(familyRoots),queue=[...familyRoots];
  for(let i=0;i<queue.length;i++){
    for(const peer of adjacency.get(queue[i])){
      if(!inFamilyShelf.has(peer)){inFamilyShelf.add(peer);queue.push(peer);}
    }
  }
  const roots=orderMailPeers(topLevel.filter(key=>inFamilyShelf.has(key)),mailEdges);
  const loners=orderMailPeers(topLevel.filter(key=>!inFamilyShelf.has(key)),mailEdges);

  const shelves=[];
  for(const rootKey of roots){
    const count=leaves(rootKey);
    let shelf=shelves[shelves.length-1];
    // Keep the family shelves and their vertical levels when tightening the seats.
    if(!shelf||shelf.leaves*SLOT+shelf.roots.length*TREE_GAP+count*SLOT>PACK_WIDTH){
      shelf={roots:[],width:-TREE_GAP,depth:0,leaves:0};
      shelves.push(shelf);
    }
    shelf.roots.push(rootKey);
    shelf.leaves+=count;
    shelf.width+=TREE_GAP+count*slot;
    shelf.depth=Math.max(shelf.depth,height(rootKey));
  }
  const lonerWidth=Math.min(loners.length,LONE_COLUMNS)*LONE_SLOT;
  const width=Math.max(slot,lonerWidth,...shelves.map(shelf=>shelf.width))+MARGIN*2;
  const positions=new Map();
  let top=compact?48:TOP;
  for(const shelf of shelves){
    let cursor=(width-shelf.width)/2;
    const place=(key,depth)=>{
      const kids=children.get(key);
      let x;
      if(kids.length){
        kids.forEach(kid=>place(kid,depth+1));
        x=(positions.get(kids[0]).x+positions.get(kids[kids.length-1]).x)/2;
      }else{x=cursor+slot/2;cursor+=slot;}
      // A root brought into a shelf by Mail alone has the same size as
      // its peers, but is not part of the machine's family background.
      positions.set(key,{x,y:top+depth*ROW,scale:1,loner:false,
        independent:depth===0&&!kids.length&&!familyAnchors.has(key)});
    };
    shelf.roots.forEach(key=>{place(key,0);cursor+=TREE_GAP;});
    top+=(shelf.depth+1)*ROW;
  }
  const treeBottom=shelves.length?top-ROW+BELOW:0;
  const perLine=Math.max(1,Math.floor((width-MARGIN*2)/LONE_SLOT));
  const lines=Math.ceil(loners.length/perLine);
  const loneHeight=lines
    ?(lines-1)*LONE_ROW+(compact?lonerTop+88:LONE_ROW+LONE_HEAD)
    :0;
  const total=Math.max(compact?0:MIN_HEIGHT,treeBottom+loneHeight+(compact&&lines?8:16));
  const dividerY=lines?total-loneHeight-8:null;
  loners.forEach((key,index)=>positions.set(key,{
    x:MARGIN+LONE_SLOT/2+(index%perLine)*LONE_SLOT,
    y:dividerY+lonerTop+Math.floor(index/perLine)*LONE_ROW,
    scale:LONE_SCALE,loner:true,
  }));
  return {width,height:total,positions,roots,loners,dividerY};
}

const APPEARANCE_DEFAULTS=Object.freeze({shape:'curved',widthMode:'standard',width:1.5,backgroundOpacity:100});
function normalizeAppearance(saved){
  const range=(key,min,max,step)=>{
    const value=saved?.[key];
    const clamped=Number.isFinite(value)?Math.max(min,Math.min(max,value)):APPEARANCE_DEFAULTS[key];
    return Number((min+Math.round((clamped-min)/step)*step).toFixed(2));
  };
  return {
    shape:['orthogonal','rounded','curved'].includes(saved?.shape)?saved.shape:APPEARANCE_DEFAULTS.shape,
    widthMode:saved?.widthMode==='fixed'?'fixed':APPEARANCE_DEFAULTS.widthMode,
    width:range('width',.5,4,.1),
    backgroundOpacity:range('backgroundOpacity',0,100,1),
  };
}

// From under the parent's caption to the top of the child's ring.
// Every child retains its own complete path so Mail can follow it in either direction.
function linkPath(from,to,shape=APPEARANCE_DEFAULTS.shape){
  const x1=from.x,x2=to.x;
  if(from.topShelf&&to.topShelf&&from.y===to.y&&x1!==x2){
    const side=Math.sign(x2-x1)*ABOVE;
    return `M${x1+side},${from.y} L${x2-side},${to.y}`;
  }
  const upward=to.topShelf&&to.y<from.y;
  const y1=from.y+(upward?-ABOVE:BELOW),y2=to.y+(upward?BELOW:-ABOVE),middle=(y1+y2)/2;
  if(shape==='curved')return `M${x1},${y1} C${x1},${middle} ${x2},${middle} ${x2},${y2}`;
  if(x1===x2)return `M${x1},${y1} L${x2},${y2}`;
  if(shape==='rounded'){
    const radius=Math.min(12,Math.abs(x2-x1)/2,Math.abs(y2-y1)/2);
    const dx=Math.sign(x2-x1)*radius,dy=Math.sign(y2-y1)*radius;
    return `M${x1},${y1} L${x1},${middle-dy} Q${x1},${middle} ${x1+dx},${middle} L${x2-dx},${middle} Q${x2},${middle} ${x2},${middle+dy} L${x2},${y2}`;
  }
  return `M${x1},${y1} L${x1},${middle} L${x2},${middle} L${x2},${y2}`;
}

/* The cloud: discs on a machine's agents and along the links that stay on it,
   blurred together. It breaks where a family moves to another machine. */
const NEBULA_MARGIN=100;
function drawNebula(svgEl,{defs,layer,width,height,positions,parents,machineOf,colors,idPrefix='lineage'}){
  const members=new Map();
  const add=(machine,x,y,share)=>{
    if(!members.has(machine))members.set(machine,[]);
    members.get(machine).push({x,y,share});
  };
  positions.forEach((spot,key)=>{
    if(!spot.loner&&!spot.independent)add(machineOf(key),spot.x,spot.y+14,1);
  });
  parents.forEach((parent,child)=>{
    const from=positions.get(parent),to=positions.get(child);
    const machine=machineOf(child);
    if(!from||!to||machineOf(parent)!==machine)return;
    for(let step=1;step<5;step++){
      const t=step/5,ease=t*t*(3-2*t);
      add(machine,from.x+(to.x-from.x)*ease,from.y+14+(to.y-from.y)*t,.68);
    }
  });
  for(const [name,deviation,radius,opacity] of [['wide',34,92,.2],['core',16,52,.2]]){
    const id=`${idPrefix}-nebula-${name}`;
    const filter=svgEl('filter',{id,filterUnits:'userSpaceOnUse',
      x:-NEBULA_MARGIN,y:-NEBULA_MARGIN,width:width+2*NEBULA_MARGIN,height:height+2*NEBULA_MARGIN});
    filter.appendChild(svgEl('feGaussianBlur',{stdDeviation:deviation}));
    defs.appendChild(filter);
    members.forEach((discs,machine)=>{
      const cloud=svgEl('g',{class:'lineage-cloud',filter:`url(#${id})`,opacity,
        'data-machine-id':machine,'aria-hidden':'true'});
      discs.forEach(disc=>cloud.appendChild(svgEl('circle',{
        cx:disc.x,cy:disc.y,r:radius*disc.share,fill:colors.get(machine),
      })));
      layer.appendChild(cloud);
    });
  }
}

function createNebulaLayer(svgEl,viewport){
  const element=svgEl('g',{class:'lineage-background','aria-hidden':'true','pointer-events':'none'});
  const vector=svgEl('g');
  element.appendChild(vector);
  let geometry='',source='',width=0,height=0,rasterSize='',revision=0,picture=null;

  function rasterize(){
    if(!source||!viewport.clientWidth||!viewport.clientHeight)return;
    const paddedWidth=width+2*NEBULA_MARGIN,paddedHeight=height+2*NEBULA_MARGIN;
    const scale=Math.min(
      Math.min(viewport.clientWidth/width,viewport.clientHeight/height)*(root.devicePixelRatio||1),
      4096/Math.max(paddedWidth,paddedHeight),
    );
    const w=Math.max(1,Math.round(paddedWidth*scale)),h=Math.max(1,Math.round(paddedHeight*scale));
    const size=`${w}x${h}`;
    if(size===rasterSize)return;
    rasterSize=size;
    const token=++revision,svg=new root.Image();
    svg.onload=()=>{
      if(token!==revision)return;
      const canvas=root.document.createElement('canvas');
      canvas.width=w;canvas.height=h;
      const context=canvas.getContext('2d');
      if(!context)return;
      context.drawImage(svg,0,0,w,h);
      const next=svgEl('image',{class:'lineage-nebula-image',x:-NEBULA_MARGIN,y:-NEBULA_MARGIN,
        width:paddedWidth,height:paddedHeight,preserveAspectRatio:'none'});
      next.addEventListener('load',()=>{
        if(token!==revision){next.remove();return;}
        picture?.remove();
        picture=next;
        vector.setAttribute('display','none');
        next.removeAttribute('display');
      },{once:true});
      next.addEventListener('error',()=>next.remove(),{once:true});
      next.setAttribute('display','none');
      next.setAttribute('href',canvas.toDataURL());
      element.appendChild(next);
    };
    // SVG images paint their filters once into a bitmap outside the animated scene.
    svg.src='data:image/svg+xml;charset=utf-8,'+encodeURIComponent(
      source.replace('<svg ',`<svg width="${w}" height="${h}" `));
  }

  function clear(){
    if(!geometry&&!source)return;
    geometry=source=rasterSize='';revision++;
    width=height=0;
    picture=null;
    vector.replaceChildren();
    vector.removeAttribute('display');
    // A bitmap may still be loading; invalidate and remove it as well.
    for(const child of [...element.children])if(child!==vector)child.remove();
  }

  function update(scene){
    const key=JSON.stringify([scene.width,scene.height,[...scene.positions].map(([id,spot])=>
      [id,spot.x,spot.y,spot.loner,spot.independent,scene.machineOf(id)]),[...scene.parents],[...scene.colors]]);
    if(geometry===key)return;
    geometry=key;
    ({width,height}=scene);
    rasterSize='';revision++;
    picture?.remove();picture=null;
    vector.removeAttribute('display');
    const defs=svgEl('defs'),clouds=svgEl('g');
    drawNebula(svgEl,{...scene,defs,layer:clouds});
    vector.replaceChildren(defs,clouds);
    // The viewport can show blur outside the layout when the viewBox is letterboxed.
    const paddedWidth=width+2*NEBULA_MARGIN,paddedHeight=height+2*NEBULA_MARGIN;
    const svg=svgEl('svg',{viewBox:`${-NEBULA_MARGIN} ${-NEBULA_MARGIN} ${paddedWidth} ${paddedHeight}`,
      preserveAspectRatio:'none'});
    svg.append(defs.cloneNode(true),clouds.cloneNode(true));
    source=new root.XMLSerializer().serializeToString(svg);
    rasterize();
  }
  new root.ResizeObserver(rasterize).observe(viewport);
  root.addEventListener('resize',rasterize);
  return {element,update,clear};
}

function drawLinks(svgEl,{layer,positions,parents,nameOf,machineOf,shape}){
  parents.forEach((parent,child)=>{
    const from=positions.get(parent),to=positions.get(child);
    if(!from||!to)return;
    layer.appendChild(svgEl('path',{
      class:'lineage-edge',d:linkPath(from,to,shape),fill:'none',
      stroke:'var(--ink)','stroke-opacity':.86,'stroke-width':3.4,'stroke-linecap':'round',
      'data-parent':nameOf(parent),'data-child':nameOf(child),'data-child-key':child,
      'data-cross-machine':machineOf(parent)===machineOf(child)?'0':'1',
    }));
  });
}

const api={resolveParents,layout,serviceRootKind,linkPath,orderMailPeers,normalizeAppearance,APPEARANCE_DEFAULTS,drawNebula,createNebulaLayer,drawLinks,LONE_SCALE};
if(typeof module!=='undefined'&&module.exports)module.exports=api;
else root.OrreryLineage=api;
})(typeof window!=='undefined'?window:globalThis);
