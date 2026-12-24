/* The colour of each machine in the graphs, and the soft cloud and name label drawn behind its agents.
   orrery_view.js decides where they go. */
(function(root){
'use strict';
const SVG_NS='http://www.w3.org/2000/svg';
function svgEl(tag,attrs={}){
  const el=document.createElementNS(SVG_NS,tag);
  Object.entries(attrs).forEach(([key,value])=>el.setAttribute(key,value));
  return el;
}
function safePeerCssColor(value){
  if(typeof value!=='string')return '';
  const trimmed=value.trim();
  if(!trimmed||trimmed.length>64)return '';
  if(/[;{}<>]/.test(trimmed)||/url\s*\(/i.test(trimmed))return '';
  return trimmed;
}
let peerCloudDefSeq=0;
function makePeerCloudBlurFilter(defs,id,bbox,stdDeviation,pad){
  const filter=svgEl('filter',{
    id,
    filterUnits:'userSpaceOnUse',
    x:(bbox.left-pad).toFixed(1),
    y:(bbox.top-pad).toFixed(1),
    width:(bbox.width+pad*2).toFixed(1),
    height:(bbox.height+pad*2).toFixed(1),
    'color-interpolation-filters':'sRGB',
  });
  filter.appendChild(svgEl('feGaussianBlur',{
    in:'SourceGraphic',
    stdDeviation:Number(stdDeviation).toFixed(2),
  }));
  defs.appendChild(filter);
  return id;
}
const PEER_TONE_COLORS=Object.freeze({
  local:'#f2b65a',
  'peer-a':'#68b6d6',
  'peer-b':'#ae92e0',
  'peer-c':'#da86a8',
  'peer-d':'#e87f9a',
});
function parsePeerHexColor(value){
  if(typeof value!=='string')return null;
  const trimmed=value.trim();
  const short=trimmed.match(/^#([0-9a-f]{3})$/i);
  if(short){
    const s=short[1];
    const hex=`#${s[0]}${s[0]}${s[1]}${s[1]}${s[2]}${s[2]}`.toLowerCase();
    return {
      hex,
      r:parseInt(hex.slice(1,3),16),
      g:parseInt(hex.slice(3,5),16),
      b:parseInt(hex.slice(5,7),16),
    };
  }
  const full=trimmed.match(/^#([0-9a-f]{6})$/i);
  if(!full)return null;
  const hex=`#${full[1].toLowerCase()}`;
  return {
    hex,
    r:parseInt(hex.slice(1,3),16),
    g:parseInt(hex.slice(3,5),16),
    b:parseInt(hex.slice(5,7),16),
  };
}
function resolvePeerMachineStyleColor(machine,agent=null,toneToken=''){
  const explicitRaw=safePeerCssColor((machine&&machine.color)||(agent&&agent.machine_color)||'');
  const explicitParsed=parsePeerHexColor(explicitRaw);
  const fallbackHex=PEER_TONE_COLORS[toneToken]||'';
  const parsed=explicitParsed||parsePeerHexColor(fallbackHex);
  const isExplicit=Boolean(explicitRaw);
  const hex=explicitParsed?explicitParsed.hex:(explicitRaw||fallbackHex);
  return {
    isExplicit,
    hasInlineOverride:isExplicit||toneToken==='peer-c'||toneToken==='peer-d',
    hex,
    parsed,
  };
}
function peerInkFromParsed(parsed,isLight){
  const r=isLight?Math.max(12,Math.round(parsed.r*0.58)):parsed.r;
  const g=isLight?Math.max(12,Math.round(parsed.g*0.58)):parsed.g;
  const b=isLight?Math.max(12,Math.round(parsed.b*0.58)):parsed.b;
  const hex=isLight
    ?`#${r.toString(16).padStart(2,'0')}${g.toString(16).padStart(2,'0')}${b.toString(16).padStart(2,'0')}`
    :parsed.hex;
  return {r,g,b,hex};
}
function applyPeerColorVars(el,colorSpec,{includeRingVars=false}={}){
  if(!el||!el.style||typeof el.style.setProperty!=='function'||!colorSpec||!colorSpec.hasInlineOverride)return;
  const {hex,parsed}=colorSpec;
  if(parsed){
    const isLight=typeof document!=='undefined'&&document.documentElement?.dataset?.colorTheme==='light';
    const ink=peerInkFromParsed(parsed,isLight);
    const rgbSpace=`${parsed.r} ${parsed.g} ${parsed.b}`;
    const inkSpace=`${ink.r} ${ink.g} ${ink.b}`;
    el.style.setProperty('--peer-cloud-rgb',rgbSpace);
    el.style.setProperty('--peer-cloud-ink-rgb',inkSpace);
    el.style.setProperty('--cloud-rgb',`${parsed.r},${parsed.g},${parsed.b}`);
    el.style.setProperty('--cloud-ink',ink.hex);
    if(includeRingVars){
      el.style.setProperty('--peer-tone-color',hex);
      el.style.setProperty('--peer-ring-color',hex);
    }
  }else if(hex){
    el.style.setProperty('--cloud-ink',hex);
    if(includeRingVars){
      el.style.setProperty('--peer-tone-color',hex);
      el.style.setProperty('--peer-ring-color',hex);
    }
  }
}
function drawPeerCloud(layer,cloud,machineStats,defs=null,large=false){
  const stats=machineStats&&machineStats.get(cloud.machineId);
  const count=stats?stats.visibleAgentCount:cloud.nodeKeys.length;
  const cloudStyle='soft-hull';
  const colorSpec=resolvePeerMachineStyleColor(cloud.machine||{color:cloud.color},null,cloud.toneToken);
  const group=svgEl('g',{
    class:`peer-cloud peer-cloud--${cloudStyle} peer-pattern-${cloud.patternId} peer-tone-${cloud.toneToken}`,
    role:'group',
    'data-machine-id':cloud.machineId,
    'data-machine-name':cloud.machineName,
    'data-cloud-style':cloudStyle,
    'data-pattern-id':cloud.patternId,
    'data-tone-token':cloud.toneToken,
    'data-local':cloud.isLocal?'1':'0',
    'aria-label':`${cloud.machineName}, ${cloud.isLocal?'this machine':'remote machine'}`+
      `${cloud.statusHint?`, ${cloud.statusHint}`:''}, ${count} visible agents`,
  });
  applyPeerColorVars(group,colorSpec);
  const smoothAttrs={'shape-rendering':'geometricPrecision'};
  const scale=large?1.45:1;
  const activeDefs=defs||group;
  const defPrefix=`peer-cloud-${++peerCloudDefSeq}`;
  const toneCls=`peer-tone-${cloud.toneToken}`;
  // Soft Nebula only (borderless metaball silhouette + 2-layer radial gradient + Gaussian feather)
  const bx=cloud.bbox.left,by=cloud.bbox.top;
  const bw=Math.max(1,cloud.bbox.width),bh=Math.max(1,cloud.bbox.height);
  const cxRatio=Math.max(0.32,Math.min(0.68,(cloud.centroid.x-bx)/bw)).toFixed(3);
  const cyRatio=Math.max(0.32,Math.min(0.68,(cloud.centroid.y-by)/bh)).toFixed(3);
  const veilFilterId=makePeerCloudBlurFilter(activeDefs,`${defPrefix}-nebula-veil-blur`,cloud.bbox,6.5*scale,56*scale);
  const coreFilterId=makePeerCloudBlurFilter(activeDefs,`${defPrefix}-nebula-core-blur`,cloud.bbox,4.0*scale,44*scale);

  const veilGradId=`${defPrefix}-nebula-veil-grad`;
  const veilGrad=svgEl('radialGradient',{
    id:veilGradId,
    class:`peer-cloud-def peer-cloud-def--soft-hull ${toneCls}`,
    gradientUnits:'objectBoundingBox',
    cx:cxRatio,cy:cyRatio,fx:cxRatio,fy:cyRatio,r:'0.72',
  });
  applyPeerColorVars(veilGrad,colorSpec);
  for(const [offset,cls] of [
    ['0%','peer-nebula-veil-0'],
    ['38%','peer-nebula-veil-1'],
    ['72%','peer-nebula-veil-2'],
    ['100%','peer-nebula-veil-3'],
  ]){
    veilGrad.appendChild(svgEl('stop',{offset,class:cls}));
  }
  activeDefs.appendChild(veilGrad);

  const coreGradId=`${defPrefix}-nebula-core-grad`;
  const coreGrad=svgEl('radialGradient',{
    id:coreGradId,
    class:`peer-cloud-def peer-cloud-def--soft-hull ${toneCls}`,
    gradientUnits:'objectBoundingBox',
    cx:cxRatio,cy:cyRatio,fx:cxRatio,fy:cyRatio,r:'0.56',
  });
  applyPeerColorVars(coreGrad,colorSpec);
  for(const [offset,cls] of [
    ['0%','peer-nebula-core-0'],
    ['26%','peer-nebula-core-1'],
    ['52%','peer-nebula-core-2'],
    ['76%','peer-nebula-core-3'],
    ['100%','peer-nebula-core-4'],
  ]){
    coreGrad.appendChild(svgEl('stop',{offset,class:cls}));
  }
  activeDefs.appendChild(coreGrad);

  group.appendChild(svgEl('path',{
    class:'peer-cloud-nebula-veil',
    d:cloud.pathD,
    fill:`url(#${veilGradId})`,
    stroke:'none',
    filter:`url(#${veilFilterId})`,
    ...smoothAttrs,
  }));
  group.appendChild(svgEl('path',{
    class:'peer-cloud-nebula-core',
    d:cloud.pathD,
    fill:`url(#${coreGradId})`,
    stroke:'none',
    filter:`url(#${coreFilterId})`,
    ...smoothAttrs,
  }));
  layer.appendChild(group);
  return group;
}
function drawPeerCloudLabel(layer,cloud){
  if(!cloud.label)return null;
  const {x,y,width,height,text,statusHint,ariaLabel}=cloud.label;
  const cloudStyle='soft-hull';
  const isSoftHull=true;
  const colorSpec=resolvePeerMachineStyleColor(cloud.machine||{color:cloud.color},null,cloud.toneToken);
  const group=svgEl('g',{
    class:`peer-cloud-label peer-cloud-label--${cloudStyle}`+
      ` peer-pattern-${cloud.patternId} peer-tone-${cloud.toneToken}`+
      (statusHint?' is-degraded':''),
    role:'img',
    'data-machine-id':cloud.machineId,
    'data-machine-name':cloud.machineName,
    'data-cloud-style':cloudStyle,
    'aria-label':ariaLabel,
  });
  applyPeerColorVars(group,colorSpec);
  const title=svgEl('title');
  title.textContent=ariaLabel;
  group.appendChild(title);
  group.appendChild(svgEl('rect',{
    class:'peer-cloud-label-pill',
    x,y,width,height,rx:height/2,ry:height/2,
  }));
  const isEmoji=Boolean(cloud.isEmoji||cloud.emoji||cloud.glyphId==='emoji'||cloud.machine?.emoji||cloud.machine?.glyph_id==='emoji');
  const emojiText=isEmoji?String(cloud.emoji||cloud.machine?.emoji||cloud.glyph||'').trim():'';
  if(isEmoji&&emojiText){
    const emojiWidth=13;
    const centerX=x+width/2-(statusHint?4:0);
    const nameTextStr=String(cloud.machineName||'').trim()||text.slice(emojiText.length).trim();
    const isLight=typeof document!=='undefined'&&document.documentElement?.dataset?.colorTheme==='light';
    const fallbackColor=PEER_TONE_COLORS[cloud.toneToken]||'#68b6d6';
    const resolvedGlyphFill=colorSpec.parsed
      ?peerInkFromParsed(colorSpec.parsed,isLight).hex
      :(colorSpec.hex||fallbackColor);
    const fallbackRgb=colorSpec.parsed
      ?`${colorSpec.parsed.r} ${colorSpec.parsed.g} ${colorSpec.parsed.b}`
      :'104 182 214';
    const emojiEl=svgEl('text',{
      class:'peer-cloud-label-glyph peer-cloud-label-emoji',
      x:x+10,
      y:y+height/2+0.5,
      'text-anchor':'middle',
      'dominant-baseline':'central',
      'font-size':'10',
      fill:resolvedGlyphFill,
      'aria-hidden':'true',
    });
    emojiEl.style?.setProperty?.('font-family',"'Apple Color Emoji', 'Segoe UI Emoji', 'Noto Color Emoji', sans-serif");
    emojiEl.style?.setProperty?.(
      'fill',
      colorSpec.hasInlineOverride
        ?resolvedGlyphFill
        :`var(--cloud-ink,rgb(var(--peer-cloud-ink-rgb,${fallbackRgb})))`,
    );
    emojiEl.textContent=emojiText;
    const labelText=svgEl('text',{
      class:'peer-cloud-label-text',
      x:centerX+emojiWidth/2-1,
      y:y+height/2+0.5,
      'text-anchor':'middle',
      'dominant-baseline':'central',
    });
    labelText.textContent=nameTextStr;
    group.append(emojiEl,labelText);
  }else{
    const labelText=svgEl('text',{
      class:'peer-cloud-label-text',
      x:x+width/2-(statusHint?4:0),
      y:y+height/2+0.5,
      'text-anchor':'middle',
      'dominant-baseline':'central',
    });
    if(isSoftHull&&cloud.glyph&&text.startsWith(cloud.glyph)){
      const glyphSpan=svgEl('tspan',{class:'peer-cloud-label-glyph'});
      glyphSpan.textContent=cloud.glyph;
      const nameSpan=svgEl('tspan',{class:'peer-cloud-label-name'});
      nameSpan.textContent=text.slice(cloud.glyph.length);
      labelText.append(glyphSpan,nameSpan);
    }else{
      labelText.textContent=text;
    }
    group.appendChild(labelText);
  }
  if(statusHint){
    const badge=svgEl('text',{
      class:'peer-cloud-label-status',
      x:x+width-8,
      y:y+height/2+0.5,
      'text-anchor':'middle',
      'dominant-baseline':'central',
      'aria-hidden':'true',
    });
    badge.textContent='!';
    group.appendChild(badge);
  }
  layer.appendChild(group);
  return group;
}

const api={parsePeerHexColor,resolvePeerMachineStyleColor,applyPeerColorVars,drawPeerCloud,drawPeerCloudLabel};
if(typeof module!=='undefined'&&module.exports)module.exports=api;
root.OrreryPeerMachineCloud=api;
})(typeof window==='object'?window:globalThis);
