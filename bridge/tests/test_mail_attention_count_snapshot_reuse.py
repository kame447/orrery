"""One render may reuse an attention count only for its exact current peek."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest


BRIDGE = Path(__file__).resolve().parents[1]
HARNESS = r"""
function scenario(source,needsSource,mode,gates=null){
  const stats={attention:0,peeks:0,enabled:0,closes:0};
  const states=[['queued','open'],['delivery_unknown','open'],['delivery_unknown','closed'],
    ['failed','open'],['failed','closed'],['expired','open'],['expired','closed'],['delivered','resolved']];
  const rows=Array.from({length:200},(_,i)=>({id:i+1,shareable:true,delivery_state:states[i%8][0],
    resolution_state:states[i%8][1],sender_party:{name:'Twin',machine_id:i%2?'A':'B'}}));
  rows.push({id:201,shareable:false,delivery_state:'queued'}, {id:null,shareable:true,delivery_state:'queued'},null);
  const a={messages:rows};
  const b={messages:rows.map((m,i)=>i===0?{...m,delivery_state:'delivered'}:m)};
  let enabled=mode!=='off',current=mode==='null'?null:a,open=mode==='desktop-hidden';
  const needsAttention=new Function(needsSource+'\nreturn needsAttention;')();
  const fixture={isEnabled(){stats.enabled++;return gates?gates[Math.min(stats.enabled-1,gates.length-1)]:enabled;},
    needsAttention(message){stats.attention++;return needsAttention(message);}};
  if(mode==='legacy-copy')fixture.visibleSnapshot=()=>{stats.peeks++;return fixture.isEnabled()&&current?JSON.parse(JSON.stringify(current)):null;};
  else fixture.peekSnapshot=()=>{stats.peeks++;return fixture.isEnabled()?current:null;};
  const window={OrreryPeerFixture:fixture};
  const el=(name)=>{
    const e={hidden:null,title:'',attrs:{},text:{textContent:''},classes:{}};
    e.querySelector=()=>e.text;
    e.classList={toggle(k,v){e.classes[k]=v;}};
    e.setAttribute=(k,v)=>{e.attrs[k]=v;if(name==='badge'&&k==='aria-label'){
        if(mode==='changed')current=b;
        if(mode==='off-mid')enabled=false;
        if(mode==='null-mid')current=null;
      }};
    return e;
  };
  const phoneLauncher=el('phone'),attentionBadge=el('badge'),phoneMedia={matches:mode!=='desktop-hidden'};
  const paneWindow=mode==='pane-closed',attentionOnly=true;
  const mailPhoneOpen=()=>open;
  function setMailPhone(value,opts){open=value;stats.closes++;}
  const f=new Function('window','phoneLauncher','attentionBadge','phoneMedia','paneWindow','attentionOnly',
    'mailPhoneOpen','setMailPhone',source+'\nreturn {renderMail,syncMailPhone};');
  const fn=f(window,phoneLauncher,attentionBadge,phoneMedia,paneWindow,attentionOnly,mailPhoneOpen,setMailPhone);
  if(mode==='direct')fn.syncMailPhone();
  else if(mode==='media-event')fn.syncMailPhone({type:'change'});
  else if(mode==='bad-known')fn.syncMailPhone(a,-1);
  else fn.renderMail();
  const view=e=>({hidden:e.hidden,title:e.title,attrs:e.attrs,text:e.text.textContent,classes:e.classes});
  return {stats,phone:view(phoneLauncher),badge:view(attentionBadge),open,state:JSON.stringify(a),current:current===a?'a':current===b?'b':null,enabled};
}
function check(source,needsSource,fixtureSource){
  const assert=(condition,label)=>{if(!condition)throw Error(label);};
  const expected={
    same:[200,'100','100',false,0,2,9],
    changed:[400,'100','99',false,0,2,9],
    direct:[200,'','100',false,0,1,4],
    'media-event':[200,'','100',false,0,1,4],
    'bad-known':[200,'','100',false,0,1,4],
    off:[0,'','',true,0,0,5],
    'off-mid':[200,'100','',true,0,1,7],
    null:[0,'0','',false,0,2,9],
    'null-mid':[200,'100','',false,0,2,9],
    'pane-closed':[200,'','100',false,0,1,4],
    'desktop-hidden':[200,'100','100',true,1,2,9],
    'legacy-copy':[400,'100','100',false,0,2,9],
  };
  for(const [mode,want] of Object.entries(expected)){
    const got=scenario(source,needsSource,mode);
    const actual=[got.stats.attention,got.badge.text,got.phone.text,got.phone.hidden,
                  got.stats.closes,got.stats.peeks,got.stats.enabled];
    assert(JSON.stringify(actual)===JSON.stringify(want),mode+': '+JSON.stringify(actual));
    const phoneLabel='Open ORRERY Mail'+(got.phone.text?' ('+got.phone.text+' need attention)':'');
    assert(got.phone.title===phoneLabel&&got.phone.attrs['aria-label']===phoneLabel,mode+' phone label');
    if(got.badge.text!==''){
      assert(got.badge.attrs['aria-pressed']==='true'&&got.badge.classes['is-on']===true&&
        got.badge.title==='Pending and needs attention ('+got.badge.text+')'&&
        got.badge.attrs['aria-label']==='Pending and needs attention: '+got.badge.text+'. Show only messages that need attention.',
        mode+' badge label');
    }
    const rows=JSON.parse(got.state).messages;
    assert(rows.length===203&&rows[0].sender_party.name==='Twin'&&
      rows[0].sender_party.machine_id==='B'&&rows[1].sender_party.machine_id==='A'&&
      rows[200].shareable===false&&rows[201].id===null&&rows[202]===null,mode+' retained fixture');
  }
  // Preserve the existing read order, including direct media/resize callers.
  const directFlip=scenario(source,needsSource,'direct',[true,true,true,true,false]);
  assert(directFlip.phone.text==='100'&&directFlip.phone.hidden===false&&
         directFlip.stats.enabled===4,'gate order without a precomputed count');
  // The exact fixture API is read-only peek plus invalidation on supported updates.
  // Do not rely on immutable arbitrary objects or cache a count across calls.
  const root={location:{search:''},localStorage:{getItem(k){return k==='oc-settings-peer-preview'?'1':null;}}};
  const mod={exports:{}};
  new Function('window','module',fixtureSource)(root,mod);
  const api=mod.exports;
  const input={machines:[{id:'fixture-machine',slug:'fixture-machine',name:'Fixture',isLocal:true,shareable:true}],
    agents:[],messages:[{id:'one',shareable:true,delivery_state:'queued',resolution_state:'open'}]};
  assert(api.setLiveSnapshot(input),'initial fixture');
  const first=api.peekSnapshot({enabled:true});
  assert(first===api.peekSnapshot({enabled:true}),'same reference');
  input.messages[0].delivery_state='delivered';
  assert(first.messages[0].delivery_state==='queued','fixture-owned clone');
  assert(api.setLiveSnapshot(input),'changed fixture');
  const second=api.peekSnapshot({enabled:true});
  assert(second!==first&&first.messages[0].delivery_state==='queued'&&
    second.messages[0].delivery_state==='delivered','new reference');
  assert(api.setLiveSnapshot(input)===false&&api.peekSnapshot({enabled:true})===second,'unchanged fixture');
  assert(api.clearLiveSnapshot(),'clear fixture');
  const synthetic=api.peekSnapshot({enabled:true});
  assert(synthetic!==second,'clear invalidation');
  const incident=synthetic.messages.find(x=>x.delivery_state==='delivery_unknown'&&x.resolution_state!=='closed'&&x.shareable!==false);
  assert(incident,'synthetic incident fixture');
  const closed=api.applySyntheticAction('close_incident',{id:incident.id,reason:'Synthetic fixture'},{enabled:true});
  const after=api.peekSnapshot({enabled:true});
  assert(closed.ok&&after!==synthetic&&after.messages.find(x=>x.id===incident.id).resolution_state==='closed','action invalidation');
  assert(api.peekSnapshot({enabled:false})===null,'fixture OFF');
  return Object.keys(expected).length;
}

"""


def test_render_reuses_only_same_peer_snapshot_attention_count():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    mail = (BRIDGE / "mail_view.js").read_text(encoding="utf-8")
    fixture = (BRIDGE / "peer_fixture.js").read_text(encoding="utf-8")

    def section(source, start, end):
        assert source.count(start) == 1 and source.count(end) == 1
        begin = source.index(start)
        return source[begin:source.index(end, begin)]

    functions = section(mail, "function peerModule(){", "function peerStatusInfo(")
    functions += section(mail, "function syncMailPhone", "phoneLauncher.addEventListener('click'")
    functions += section(mail, "function renderMail(", "  const filters=[") + "\n}\n"
    needs = section(fixture, "  function needsAttention(message){", "  function countsInGraph(")
    script = ("const source=" + json.dumps(functions) + ";\nconst needsSource=" + json.dumps(needs) +
              ";\nconst fixtureSource=" + json.dumps(fixture) + ";\n" + HARNESS +
              "\nconsole.log(check(source,needsSource,fixtureSource));")
    result = subprocess.run([node, "-"], input=script, text=True, capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "12"
