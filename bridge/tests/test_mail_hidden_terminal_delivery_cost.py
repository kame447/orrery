"""The hidden Mail terminal check must not copy the retained history."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest


MAIL = Path(__file__).resolve().parents[1] / "mail_view.js"
HARNESS = r"""
async function scenario(source, mode) {
  const stats={valueCalls:0,visits:0,hiddenReads:0,requests:[],renders:0};
  class CountedMap extends Map {
    *values(){
      stats.valueCalls++;
      for(const v of super.values()){
        stats.visits++;
        // Deliberately adversarial fake iterator; real Map has no callback here.
        if(mode==='flip-during-copy'&&stats.visits===1)hidden=true;
        yield v;
      }
    }
  }
  class FormParams {
    constructor(pairs){this.pairs=pairs;}
    toString(){return this.pairs.map(([a,b])=>encodeURIComponent(a)+'='+encodeURIComponent(b)).join('&');}
  }
  const mk=(id,ts=id,recipients=[{name:'Fixture'}],extra={})=>({key:String(id),id,ts,recipients,...extra});
  const few=[mk(3,30,[{name:'Alpha'}]),mk(1,10,[{name:'Beta'},{name:'Remote',isLocal:false}]),
             mk(2,20,[{name:'Alpha'},{name:'Beta'}]),mk(4,40,[{name:'Peer'}],{peer:{}}),
             mk(5,25,[{name:'Cara'}],{terminal:{Cara:{state:'shown',ts_unix:99,api:88}}}),
             mk(6,20,[{name:'Delta'}])];
  const count=mode==='hidden-long'?4000:mode==='cap'?502:mode.startsWith('legacy')?105:0;
  const items=count?Array.from({length:count},(_,i)=>mk(count-i)):few;
  const byId=new CountedMap(items.map(v=>[v.key,v]));
  let hidden=mode.startsWith('hidden')||mode==='show-after-hidden';
  const document={get hidden(){stats.hiddenReads++;return hidden;}};
  const api=mode.startsWith('legacy')?87:88;
  let terminalVersionRequest=null,terminalEpoch=null,batches=0;
  async function fetchJson(url){
    stats.requests.push(url);
    if(url==='/api/version'){
      if(mode==='flip-after-version')hidden=true;
      return {api};
    }
    if(!url.startsWith('/api/mail/terminal-delivery?'))throw Error('Unexpected fake request');
    batches++;
    const query=url.split('?')[1];
    if(api===87){
      const deliveries=query.split('&').map(token=>{
        const [name,id]=decodeURIComponent(token.slice(3)).split(':');
        return {recipient:name,id:Number(id),state:'delivered',ts_unix:1000+Number(id)};
      });
      if(mode==='legacy-flip'&&batches===1)hidden=true;
      return {ok:true,deliveries};
    }
    const deliveries={};
    for(const id of query.slice(4).split(',')){
      const row=byId.get(id);
      deliveries[id]=Object.fromEntries(row.recipients.map(({name})=>[name,{state:'shown',ts_unix:1000+Number(id)}]));
    }
    return {ok:true,deliveries};
  }
  function renderMail(){stats.renders++;}
  const get=new Function('byId','document','fetchJson','renderMail','FormParams',
    'let terminalVersionRequest=null,terminalEpoch=null;const URLSearchParams=FormParams;'+source+'\nreturn readTerminalDelivery;');
  const read=get(byId,document,fetchJson,renderMail,FormParams);
  let error=null;
  try {
    if(mode.endsWith('-null'))await read(null);
    else if(mode.endsWith('-malformed'))await read({});
    else if(mode.endsWith('-explicit'))await read([byId.get('3')]);
    else if(mode==='show-after-hidden'){await read();hidden=false;await read();}
    else await read();
  } catch(e){error=e.name;}
  const snapshot=Array.from(Map.prototype.entries.call(byId),([id,row])=>[id,row.terminal||null]);
  return {stats,error,snapshot};
}
async function check(source) {
  const modes=['hidden-long','hidden-explicit','hidden-null','hidden-malformed','visible',
    'visible-explicit','visible-null','visible-malformed','show-after-hidden',
    'flip-during-copy','flip-after-version','cap','legacy','legacy-flip'];
  const result={};
  const expect=(condition,label)=>{if(!condition)throw Error(label);};
  for(const mode of modes)result[mode]=await scenario(source,mode);
  for(const mode of modes){
    const {stats,error}=result[mode];
    const expected=mode.startsWith('hidden')||mode.endsWith('-explicit')||mode.endsWith('-null')||
      mode.endsWith('-malformed')?[0,0]:mode==='cap'?[1,502]:mode.startsWith('legacy')?[1,105]:[1,6];
    expect(stats.valueCalls===expected[0]&&stats.visits===expected[1],mode+' snapshot iteration');
    if(mode.startsWith('hidden')){
      expect(stats.requests.length===0&&stats.renders===0&&error===null,mode+' hidden silence');
      continue;
    }
    if(mode.endsWith('-null')||mode.endsWith('-malformed')){
      expect(error==='TypeError'&&stats.requests.length===0&&stats.renders===0,mode+' malformed contract');
      continue;
    }
    expect(error===null,mode+' unexpected error');
  }
  const visible=result.visible,explicit=result['visible-explicit'],resumed=result['show-after-hidden'];
  const query='ids=1,2,6,3';
  expect(visible.stats.requests.join('|')==='/api/version|/api/mail/terminal-delivery?'+query&&
    visible.stats.renders===1,'visible exact request order');
  expect(JSON.stringify(resumed.snapshot)===JSON.stringify(visible.snapshot)&&
    JSON.stringify(resumed.stats.requests)===JSON.stringify(visible.stats.requests),'resume result');
  const got=Object.fromEntries(visible.snapshot);
  expect(got['1'].Beta.state==='shown'&&!Object.hasOwn(got['1'],'Remote')&&!got['4']&&
    got['5'].Cara.ts_unix===99&&got['2'].Alpha.state==='shown'&&got['2'].Beta.state==='shown'&&
    got['3'].Alpha.state==='shown'&&got['6'].Delta.state==='shown','recipient/peer/shown contract');
  expect(explicit.stats.requests.join('|')==='/api/version|/api/mail/terminal-delivery?ids=3'&&
    explicit.stats.renders===1&&Object.fromEntries(explicit.snapshot)['3'].Alpha.state==='shown',
    'explicit result');
  expect(result['flip-during-copy'].stats.requests.length===0&&
    result['flip-during-copy'].stats.renders===0,'copy visibility flip');
  expect(result['flip-after-version'].stats.requests.join('|')==='/api/version'&&
    result['flip-after-version'].stats.renders===0,'version visibility flip');
  const cap=result.cap.stats.requests[1];
  expect(result.cap.stats.requests.length===2&&cap==='/api/mail/terminal-delivery?ids='+
    Array.from({length:500},(_,i)=>i+3).join(','),'last 500 exact order');
  const legacy=result.legacy.stats.requests,legacyFlip=result['legacy-flip'].stats.requests;
  const first='/api/mail/terminal-delivery?'+Array.from({length:100},(_,i)=>'of=Fixture%3A'+(i+1)).join('&');
  const second='/api/mail/terminal-delivery?'+Array.from({length:5},(_,i)=>'of=Fixture%3A'+(i+101)).join('&');
  expect(legacy.join('|')==='/api/version|'+first+'|'+second,'legacy exact two batches');
  expect(legacyFlip.join('|')==='/api/version|'+first&&result['legacy-flip'].stats.renders===1,
    'legacy visibility flip');
  return modes.length;
}

"""


def test_hidden_terminal_delivery_skips_only_the_unused_default_snapshot():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    source = MAIL.read_text(encoding="utf-8")

    def section(start, end):
        assert source.count(start) == 1 and source.count(end) == 1
        begin = source.index(start)
        return source[begin:source.index(end, begin)]

    functions = section("function chronological(a,b){", "function partyMatchesQualifiedName")
    functions += section("function pendingTerminalNames(message){", "/* Names the recipients")
    script = ("const source=" + json.dumps(functions) + ";\n" + HARNESS +
              "\ncheck(source).then(n=>console.log(n)).catch(error=>{"
              "console.error(error);process.exitCode=1;});")
    result = subprocess.run([node, "-e", script], text=True, capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "14"
