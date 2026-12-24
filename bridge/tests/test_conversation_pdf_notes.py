"""The PDF form stages existing document notes and never treats pasted offsets as coordinates."""
from pathlib import Path
import subprocess


def test_pdf_links_stage_only_into_the_visible_pdf_and_existing_composer():
    bridge = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        ["node", "-e", HARNESS, str(bridge)], capture_output=True, text=True, timeout=20
    )
    assert result.returncode == 0, result.stderr


HARNESS = r"""const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const names=['conversation_document_quote.js','conversation_document.js','conversation_preview.js',
  'conversation_reply.js','conversation_view.js'];
const sources=process.argv[1]?Object.fromEntries(names.map(name=>
  [name,fs.readFileSync(path.join(process.argv[1],name),'utf8')])):JSON.parse(fs.readFileSync(0,'utf8'));

class Element {
  constructor(tag){
    this.tagName=tag.toUpperCase();this.className='';this.dataset={};this.parentElement=null;
    this.children=[];this.attributes={};this.hidden=false;this.value='';this.handlers={};
    this.style={setProperty(){}};
    this.classList={contains:name=>this.className.split(/\s+/).includes(name),
      add:name=>{if(!this.classList.contains(name))this.className=(this.className+' '+name).trim();},
      remove:name=>{this.className=this.className.split(/\s+/).filter(value=>value!==name).join(' ');},
      toggle:(name,on)=>{this.classList[on?'add':'remove'](name);}};
  }
  get isConnected(){return this.tagName==='BODY'||Boolean(this.parentElement?.isConnected);}
  get src(){return this.attributes.src;}
  set src(value){this.setAttribute('src',value);}
  setAttribute(name,value){this.attributes[name]=String(value);}
  getAttribute(name){return this.attributes[name];}
  hasAttribute(name){return Object.hasOwn(this.attributes,name);}
  removeAttribute(name){delete this.attributes[name];}
  toggleAttribute(name,on){if(on)this.setAttribute(name,'');else this.removeAttribute(name);}
  append(...nodes){for(const node of nodes){node.parentElement=this;this.children.push(node);}}
  appendChild(node){this.append(node);return node;}
  prepend(node){node.parentElement=this;this.children.unshift(node);}
  replaceChildren(...nodes){this.children.forEach(node=>node.parentElement=null);this.children=[];this.append(...nodes);}
  insertBefore(node,before){const index=this.children.indexOf(before);assert(index>=0);node.parentElement=this;this.children.splice(index,0,node);}
  cloneNode(){return new Element(this.tagName);}
  matches(selector){return selector[0]==='.'?this.classList.contains(selector.slice(1)):this.tagName===selector.toUpperCase();}
  closest(selector){return this.matches(selector)?this:this.parentElement?.closest(selector);}
  querySelectorAll(selector){return this.children.flatMap(node=>[
    ...(node.matches(selector)?[node]:[]),...node.querySelectorAll(selector)]);}
  querySelector(selector){return this.querySelectorAll(selector)[0]||null;}
  addEventListener(type,fn){this.handlers[type]=fn;}
  click(){this.handlers.click();}
  focus(){}
  getBoundingClientRect(){return {height:40};}
}
class Observer{observe(){} disconnect(){}}
function make(tag,cls=''){const node=new Element(tag);node.className=cls;return node;}
(async()=>{
  const doc=make('body'),screen=make('div','screen'),panel=make('div','conversation-panel'),
    thread=make('div','conversation-scroll'),host=make('aside'),composer=make('div'),input=make('textarea');
  doc.append(screen);screen.append(panel,composer);panel.append(thread,host);
  const target='Notes/fixture.pdf',other='Other/fixture.pdf',reads=[];
  const mediaUrl='http://127.0.0.1/telemetry/conversation/markdown-media?media=synthetic-fixture';
  const db={documentNote:async ref=>({kind:'pdf',mime:'application/pdf',label:'fixture.pdf'}),
    documentMedia:async(ref,opts)=>{
      assert.equal(opts.metadata,true);reads.push(ref.target);
      return {url:mediaUrl,mime:'application/pdf'};
    }};
  const pane={pane:{meta:{mail_instance_id:'fixture',mail_agent_id:3}},paneId:'%1',session:'Fixture',
    tmuxSessionId:'$1',tmuxSessionCreated:1,socket:'fixture'};
  const ctx=vm.createContext({AbortController,TextEncoder,URL,setTimeout:()=>1,clearTimeout(){},
    ResizeObserver:Observer,MutationObserver:Observer,IntersectionObserver:Observer,
    document:{createElement:make,createElementNS:(_,tag)=>make(tag),body:doc},host,composer,input,db,pane,
    binding:'fixture',local:true,canBundle:false});
  ctx.window=ctx;
  for(const name of names.slice(0,-1))vm.runInContext(sources[name],ctx);
  const start=sources[names[4]].indexOf('    const preview=root.OrreryConversationPreview?.mount');
  // The pinned PDF row follows the mount and needs the whole Reader.
  const end=sources[names[4]].indexOf('    const pinRow=',start);
  assert(start>=0&&end>start);
  const {preview,reply}=vm.runInContext('(()=>{'+
    'const root=window,agent="Fixture",contextKey=binding,source=db,el=()=>host;'+
    'const layoutChanged=()=>{},expand=()=>{},onActivate=()=>{},changePictures=fn=>fn();'+
    'const pinRequest=null,pdfPinAction=()=>null,capturePdfEditOwner=()=>null,pdfSpeech=null,openExternalUrl=null,quotes={showFile(){}},canStagePdfRegions=()=>false;'+
    'const getContext=()=>binding,fingerprint=value=>value,canAddDocumentNotes=()=>local;'+
    'const reply=OrreryConversationReply.mount({host:composer,input,getTarget:()=>pane,canStageNoteBundle:()=>canBundle});'+
    'const onReference=(value,focus,options)=>reply.add(value,focus,options);'+
    sources[names[4]].slice(start,end)+'return {preview,reply};})()',ctx);
  const {parsePdfNoteAnchor:parse,formatQuote}=ctx.OrreryDocumentQuote;
  const parseCases=[
    ['3',target,3], ['[[Notes/fixture.pdf#page=3|Alias]]',target,3],
    ['[[Notes/fixture.pdf#page=3&selection=1%2C0%2C2%2C4]]',target,3],
    ['[[Notes/cafe\u0301.pdf#page=3]]','Notes/caf\u00e9.pdf',null],
    ['[[Other/fixture.pdf#page=3]]',target,null], ['[[../Notes/fixture.pdf#page=3]]',target,null],
    ['[[https://fixture.test/Notes/fixture.pdf#page=3]]',target,null],
    ['[[Notes/fixture.pdf#page=3&page=3]]',target,null],
    ['[[Notes/fixture.pdf#page=3&selection=1%252C0%2C2%2C4]]',target,null],
    ['[[Notes/fixture.pdf#page=3&selection=2,0,1,0]]',target,null],
    ['[[Notes/fixture.pdf#page=3&rect=0,0,0,0]]',target,null],
    ['[[Notes/fixture.pdf#selection=1,0,2,4]]',target,null],
    ['[[Notes/fixture.pdf#page=0]]',target,null]
  ];
  for(const [raw,current,page] of parseCases){
    const actual=parse(raw,current);
    assert.equal(actual?.page??null,page,raw);
    if(actual)assert.equal(actual.selection,null);
  }
  preview.setVisible(true);
  const open=(target)=>preview.open({label:'fixture.pdf',note:{document:'existing-note-grant',target}},{heading:'page=3'});
  await open(target);
  const frame=host.querySelector('iframe'),control=host.querySelector('.conversation-preview-add-pdf-note');
  assert.equal(frame.src,mediaUrl+'#page=3');control.click();
  const [link,text,,add,status]=host.querySelector('.conversation-preview-content').children[0].children;
  // Copy as quote only fills the untouched form; Add still stages the note.
  const paste=(value,{cancelable=true,defaultPrevented=false,field=text}={})=>{
    const types=[];
    const event={cancelable,defaultPrevented,clipboardData:{getData(type){types.push(type);return value;}},
      preventDefault(){this.defaultPrevented=true;}};
    field.handlers.paste?.(event);
    return {prevented:event.defaultPrevented,types};
  };
  const copied='> 対話のずれを確認する [[Notes/fixture.pdf#page=3&selection=1,0,2,4|試験資料、3ページ]]';
  const standard=copied.replace(' [[','\n\n[[');
  for(const wrong of [standard.replace('\n\n','\n'),standard.replace('\n\n','\n\n\n'),
    standard.replace('\n\n','\n> 次の行\n\n'),standard+'\n余分な行',standard.replace('Notes/','Other/')]){
    assert.deepEqual(paste(wrong),{prevented:false,types:['text/plain']});
    assert.deepEqual([link.value,text.value],['','']);
  }
  for(const [standardCopy,field] of [[standard,text],[standard.replace(/\n/g,'\r\n')+'\r\n',link]]){
    assert.deepEqual(paste(standardCopy,{field}),{prevented:true,types:['text/plain']});
    assert.deepEqual([link.value,text.value],['3','対話のずれを確認する']);
    assert.equal(reply.document,null);
    link.value=text.value='';
  }
  assert.deepEqual(paste('普通の貼り付け'),{prevented:false,types:['text/plain']});
  assert.deepEqual(paste(copied.replace('Notes/','Other/')),{prevented:false,types:['text/plain']});
  const atByteLimit='あ'.repeat(1365)+'a';
  const withQuote=value=>copied.replace('対話のずれを確認する',value);
  for(const over of [atByteLimit+'a','あ'.repeat(1366)]){
    assert.deepEqual(paste(withQuote(over)),{prevented:false,types:['text/plain']});
    assert.deepEqual([link.value,text.value],['','']);
  }
  assert.deepEqual(paste(withQuote(atByteLimit)),{prevented:true,types:['text/plain']});
  assert.deepEqual([link.value,text.value],['3',atByteLimit]);
  assert.equal(reply.document,null);
  link.value=text.value='';
  assert.deepEqual([link.value,text.value],['','']);
  for(const field of [link,text]){
    field.value=' ';
    assert.deepEqual(paste(copied),{prevented:false,types:[]});
    assert.equal(field.value,' ');
    field.value='';
  }
  preview.setVisible(false);
  assert.deepEqual(paste(copied),{prevented:false,types:[]});
  preview.setVisible(true);
  ctx.local=false;
  assert.deepEqual(paste(copied),{prevented:false,types:[]});
  ctx.local=true;
  frame.src=mediaUrl.replace('synthetic-fixture','other-grant')+'#page=3';
  assert.deepEqual(paste(copied),{prevented:false,types:[]});
  frame.src=mediaUrl+'#page=3';
  assert.deepEqual(paste(copied,{cancelable:false}),{prevented:false,types:[]});
  assert.deepEqual(paste(copied,{defaultPrevented:true}),{prevented:true,types:[]});
  assert.deepEqual(paste(copied+'\r\n'),{prevented:true,types:['text/plain']});
  assert.deepEqual([link.value,text.value],['3','対話のずれを確認する']);
  assert.equal(reply.document,null);
  // One quote without an instruction is told as a plain reference.
  const staged=()=>reply.document?.quotes??(reply.document?[reply.document]:[]);
  add.click();
  assert.equal(staged()[0].text,'対話のずれを確認する');
  assert.match(staged()[0].heading,/PDF page hint 3/);
  assert(!formatQuote(reply.document,'').prefix.includes('selection='));
  reply.clear();
  for(let i=1;i<=4;i++){
    const copiedNote=standard.replace('対話のずれを確認する','Quote '+i);
    assert.equal(paste(copiedNote).prevented,true);
    assert.equal(staged().length,i-1);
    add.click();
    assert.equal(staged().length,i);
    const field=composer.children[0].children[i-1].children[2];
    field.value='Instruction '+i;field.oninput();
  }
  const fourNotes=JSON.stringify(reply.document),version=reply.version;
  const wireAtCap=formatQuote(reply.document,'').prefix;
  for(let i=1;i<=4;i++)assert(wireAtCap.includes('Quote: "Quote '+i+'" | Instruction: "Instruction '+i+'"'));
  assert.equal(paste(standard.replace('対話のずれを確認する','Fifth quote')).prevented,true);
  add.click();
  assert.equal(text.value,'Fifth quote');
  assert.equal(reply.version,version);
  assert.equal(JSON.stringify(reply.document),fourNotes);
  assert(!wireAtCap.includes('selection=')&&!wireAtCap.includes('existing-note-grant'));
  reply.clear();link.value=text.value='';
  link.value='[[Other/fixture.pdf#page=3]]';text.value='Rejected';add.click();
  assert.equal(reply.document,null);
  link.value='[[Notes/fixture.pdf#page=3&selection=1,0,2,4]]';text.value='First quotation';add.click();
  assert.match(status.textContent,/not saved/);
  link.value='4';text.value='Second quotation';add.click();
  const comment=composer.children[0].children[0].children[2];
  comment.value='Revise this';comment.oninput();
  assert.equal(reply.document.quotes.length,2);
  assert(reply.document.quotes.every(note=>!Object.hasOwn(note,'documentToken')));
  assert(reply.guard(['Fixture'])(pane));
  assert.equal(reply.guard(['Other'])(pane),false);
  const wire=formatQuote(reply.document,'').prefix;
  assert.match(wire,/PDF page hint 3/);assert.match(wire,/PDF page hint 4/);
  assert.match(wire,/TeX location unverified/);assert.match(wire,/Instruction: "Revise this"/);
  assert(!wire.includes('1,0,2,4')&&!wire.includes('existing-note-grant'));
  assert.deepEqual(reads,[target]);assert.equal(host.querySelector('iframe'),frame);
  frame.src=mediaUrl+'#page=4&zoom=125';assert(reply.guard(['Fixture'])(pane));
  frame.src=mediaUrl.replace('synthetic-fixture','other-grant')+'#page=4';
  assert.equal(reply.guard(['Fixture'])(pane),false,'same iframe with changed grant query');
  frame.src='blob:separate-pdf#page=3';
  assert.equal(reply.guard(['Fixture'])(pane),false,'same iframe with changed URL');
  frame.src=mediaUrl+'#page=3';assert(reply.guard(['Fixture'])(pane));
  assert.deepEqual(reads,[target]);assert.equal(host.querySelector('iframe'),frame);
  preview.setVisible(false);assert.equal(reply.guard(['Fixture'])(pane),false);
  preview.setVisible(true);assert(reply.guard(['Fixture'])(pane));
  await open(other);assert.equal(reply.guard(['Fixture'])(pane),false);
  const nextControl=host.querySelector('.conversation-preview-add-pdf-note');nextControl.click();
  const [otherLink,otherQuote,,otherAdd]=host.querySelector('.conversation-preview-content').children[0].children;
  otherLink.value='3';otherQuote.value='Same display name, different viewer';otherAdd.click();
  assert.equal(reply.document.quotes.length,2);
  reply.clear();ctx.local=false;await open(target);
  assert.equal(host.querySelector('.conversation-preview-add-pdf-note'),null);

  // A capable local owner can stage a paper-sized draft before sending.
  ctx.local=true;ctx.canBundle=true;await open(target);
  const bulkFrame=host.querySelector('iframe');
  host.querySelector('.conversation-preview-add-pdf-note').click();
  const [bulkPage,bulkQuote,,bulkAdd]=host.querySelector('.conversation-preview-content').children[0].children;
  const row=(i)=>({
    text:'  検証用の引用 '+i+'：本文の「対応」を確認する | note  ',
    comment:'確認指示 '+i+'：この段落の根拠を示す\n第二行もそのまま。'
  });
  const stage=(i)=>{
    const entry=row(i);
    bulkPage.value=String(i%3+1);bulkQuote.value=entry.text;bulkAdd.click();
  };
  for(let i=1;i<=100;i++){
    stage(i);
    assert.equal(staged().length,i);
    const field=composer.children[0].children[i-1].children[2];
    field.value=row(i).comment;field.oninput();
  }
  const snapshot=JSON.parse(JSON.stringify(reply.document.quotes.map(({text,comment})=>({text,comment}))));
  assert.deepEqual(snapshot,Array.from({length:100},(_,i)=>row(i+1)));
  assert.equal(host.querySelector('iframe'),bulkFrame);
  assert(reply.guard(['Fixture'])(pane));
  assert.equal(reply.guard(['Other'])(pane),false);
  assert(reply.document.quotes.every(note=>!Object.hasOwn(note,'documentToken')));
  assert.equal(formatQuote(reply.document,''),null,'bulk staging has not changed legacy wire format');
  stage(101);
  assert.equal(reply.document.quotes.length,101);
  assert.equal(reply.document.quotes[100].text,row(101).text);
  const heldGuard=reply.guard(['Fixture']);
  composer.children[0].children[50].children[3].onclick();
  assert.equal(heldGuard(pane),false);
  assert.equal(reply.document.quotes.length,100);
  assert.deepEqual(JSON.parse(JSON.stringify(reply.document.quotes.slice(0,99).map(({text,comment})=>({text,comment})))),
    snapshot.filter((_,i)=>i!==50));
  for(let i=102;i<=257;i++)stage(i);
  assert.equal(reply.document.quotes.length,256);
  assert.equal(reply.document.quotes[255].text,row(257).text);
  const beforeRefusal=JSON.stringify(reply.document),revisionAtLimit=reply.version;
  stage(258);
  assert.equal(reply.version,revisionAtLimit);
  assert.equal(JSON.stringify(reply.document),beforeRefusal);
  assert.equal(bulkQuote.value,row(258).text);
  bulkFrame.src=mediaUrl.replace('synthetic-fixture','other-grant')+'#page=3';
  assert.equal(reply.guard(['Fixture'])(pane),false,'a stale viewing grant cannot supply a bulk draft');
  assert.equal(reply.document.quotes.length,256);
  process.stdout.write('PDF notes contract: 13 links + existing composer and viewer guards passed\n');
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
