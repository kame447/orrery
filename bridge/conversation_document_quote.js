/* Pure document quote formatting for the cockpit and Phone Reader. */
(function(root){
  'use strict';

  const replyMarker=' | Reply: ';
  const quoteField=text=>JSON.stringify(text).replace(/[|\p{Cc}\p{Cs}\u2028\u2029\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]/gu,
    character=>'\\u'+character.charCodeAt(0).toString(16).padStart(4,'0'));

  const encoder=new TextEncoder(),size=value=>encoder.encode(value).length;
  function formatQuote(value,reply){
    if(Array.isArray(value.quotes))return formatNotes(value,reply);
    const {agent,path,heading,text,shortened=false}=value;
    if(!text.trim())return null;
    const title='Reference: '+agent+' · document | File: '+quoteField(path)+
      (heading?' | Heading: '+quoteField(heading):'')+' | Quote: ';
    const limit=4096-size(reply);
    const complete=title+quoteField(text)+(shortened?' (shortened)':'')+replyMarker;
    if(size(complete)<=limit)return {prefix:complete,text,shortened};
    const characters=[...text];
    let left=1,right=Math.min(characters.length,4096),result=null;
    while(left<=right){
      const length=Math.floor((left+right)/2);
      const clipped=characters.slice(0,length).join('');
      const candidate=title+quoteField(clipped)+' (shortened)'+replyMarker;
      if(size(candidate)>limit)right=length-1;
      else{result={prefix:candidate,text:clipped,shortened:true};left=length+1;}
    }
    return result;
  }

  function formatNotes({agent,quotes},reply){
    const first=quotes[0];
    if(!first||quotes.length>4||typeof agent!=='string'||typeof first.path!=='string'||quotes.some(note=>
      note?.agent!==agent||note.path!==first.path||typeof note.text!=='string'||!note.text.trim()))return null;
    if(quotes.length===1&&!first.comment?.trim())return formatQuote(first,reply);
    let prefix='Document notes: '+quoteField(agent)+' | File: '+quoteField(first.path);
    for(const [index,note] of quotes.entries()){
      prefix+=' | Note '+(index+1)+': '+(note.heading?'Heading: '+quoteField(note.heading)+' | ':'')+
        'Quote: '+quoteField(note.text)+(note.shortened?' (shortened)':'')+
        (note.comment?.trim()?' | Instruction: '+quoteField(note.comment.trim()):'');
    }
    if(reply.length)prefix+=replyMarker;
    return size(prefix)+size(reply)<=4096?{prefix,text:first.text,shortened:false}:null;
  }

  const desktopNoteCountMax=256,desktopNoteBytesMax=2*1024*1024;
  function formatDesktopNoteBundle(value,reply=''){
    const {agent,quotes}=value||{};
    const first=Array.isArray(quotes)&&quotes[0],path=first?.path;
    if(!first||quotes.length>desktopNoteCountMax||typeof agent!=='string'||!agent||
      typeof path!=='string'||!path||typeof reply!=='string'||
      agent.length+path.length+reply.length>desktopNoteBytesMax)return null;
    let bytes=0;
    const lines=[];
    const append=line=>{
      if(line.length>desktopNoteBytesMax-bytes)return false;
      const used=size(line);
      if(used>desktopNoteBytesMax-bytes)return false;
      lines.push(line);bytes+=used;return true;
    };
    const pathField=quoteField(path),agentField=quoteField(agent);
    if(!append('Document notes\nFile: '+pathField+'\n'))return null;
    let inline='Document notes: '+agentField+' | File: '+pathField;
    const replyBytes=size(reply);
    const notesOnly=!reply.trim();
    for(const [index,note] of quotes.entries()){
      if(note?.agent!==agent||note.path!==path||note.shortened||
        typeof note.text!=='string'||!note.text.trim()||
        (note.heading!=null&&typeof note.heading!=='string')||
        (note.comment!=null&&typeof note.comment!=='string'))return null;
      const heading=note.heading??'',comment=note.comment??'';
      if((notesOnly&&!comment.trim())||
        heading.length+note.text.length+comment.length>desktopNoteBytesMax-bytes)return null;
      const h=heading?quoteField(heading):'',q=quoteField(note.text),c=quoteField(comment);
      const label='Note '+(index+1)+':';
      if(!append('\n'+label+'\n'+(h?'Heading: '+h+'\n':'')+'Quote: '+q+'\n'+(comment.trim()?'Instruction: '+c+'\n':'')))return null;
      if(inline!==null){
        inline+=' | '+label+' '+(h?'Heading: '+h+' | ':'')+'Quote: '+q+(comment.trim()?' | Instruction: '+c:'');
        if(size(inline)+replyBytes+(reply.length?replyMarker.length:0)>4096)inline=null;
      }
    }
    if(reply.length&&!append('\nReply: '+quoteField(reply)+'\n'))return null;
    if(inline!==null&&reply.length)inline+=replyMarker+reply;
    return {text:lines.join(''),bytes,count:quotes.length,inline};
  }

  function parsePdfNoteAnchor(value,openTarget){
    const usablePath=path=>typeof path==='string'&&/\.pdf$/i.test(path)&&path.length<=1200&&
      !/[\\:#?%[\]|\p{Cc}\p{Cf}\p{Cs}]/u.test(path)&&!path.startsWith('~')&&
      path.split('/').every(part=>part&&part!=='.'&&part!=='..');
    const pageValue=text=>/^[1-9]\d{0,8}$/u.test(text||'');
    if(!usablePath(openTarget)||typeof value!=='string'||value.length>2048)return null;
    const input=value.trim();
    if(pageValue(input))return {page:Number(input),selection:null};
    if(/[\p{Cc}\p{Cf}\p{Cs}]/u.test(input))return null;
    const m=/^\[\[([^#\[\]|]+)#([^\[\]#|]+)(?:\|[^\[\]|]{1,160})?\]\]$/u.exec(input);
    if(!m||m[1]!==openTarget)return null;
    const fields=new Map();
    for(const field of m[2].split('&')){
      const pair=/^(page|selection)=([^=]+)$/u.exec(field);
      if(!pair||fields.has(pair[1]))return null;
      fields.set(pair[1],pair[2]);
    }
    const p=fields.get('page');
    if(!pageValue(p))return null;
    const page=Number(p),encoded=fields.get('selection');
    if(encoded===undefined)return {page,selection:null};
    const selection=encoded.replace(/%2c/gi,',').split(',');
    if(selection.length!==4||selection.some(item=>!/^(?:0|[1-9]\d{0,8})$/u.test(item)))return null;
    const offsets=selection.map(Number);
    if(offsets[0]>offsets[2]||offsets[0]===offsets[2]&&offsets[1]>=offsets[3])return null;
    // Text-layer offsets cannot prove which PDF supplied the link. Accept the
    // clipboard format but never store, send, or use offsets as coordinates.
    return {page,selection:null,selectionOmitted:true};
  }

  root.OrreryDocumentQuote=Object.freeze({formatQuote,parsePdfNoteAnchor,formatDesktopNoteBundle});
})(typeof window==='undefined'?globalThis:window);
