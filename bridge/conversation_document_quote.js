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

  // The text of a PDF area is its place in numbers. The heading names the page.
  const shownText=(heading,text)=>heading.startsWith('PDF area')?heading.split(' · ').slice(0,2).join(' · '):text;

  // The notes in a sent text, for the bubble of the person who wrote them; null for any other text.
  // A quoted field holds no bar and no line end, so these part the fields.
  const noteFile=/^Read the attached document review notes and follow each instruction in order: @?\.\/\.orrery-input-files\/[a-f0-9]{32}\.txt\s*$/;
  const noteField=/^(?:Note \d+:(?: |$))?(?:(File|Heading|Quote|Instruction|Reply): (".*")(?: \(shortened\))?)?$/;
  function parseNotes(text){
    if(noteFile.test(text))return {path:'',notes:[],reply:'Document notes'};
    const lines=text.startsWith('Document notes\n');
    if(!lines&&!text.startsWith('Document notes: "'))return null;
    const end=lines?null:/ \| Reply: |\n/.exec(text),notes=[];
    let path='',reply=end?text.slice(end.index+end[0].length):'',heading='';
    try{
      for(const field of text.slice(0,end?.index).split(lines?'\n':' | ').slice(1)){
        const [,name,quoted]=noteField.exec(field),value=quoted&&JSON.parse(quoted);
        if(name==='File')path=value;
        else if(name==='Heading')heading=value;
        else if(name==='Quote'){notes.push({quote:shownText(heading,value),note:''});heading='';}
        else if(name==='Instruction')notes.at(-1).note=value.trim();
        else if(name==='Reply')reply=value;
      }
    }catch(_){return null;}
    return path&&notes.length?{path,notes,reply}:null;
  }

  // Reads a sent quote back for its bubble. quoteField leaves no bar in a field, so the first marker starts the reply.
  function parseQuote(text){
    const match=/^Reference: .+? · document \| File: ("[^|]+")(?: \| Heading: ("[^|]+"))? \| Quote: ("[^|]+")(?: \(shortened\))? \| Reply: ([^]+)$/.exec(text);
    if(!match?.[4].trim())return null;
    try{return {path:JSON.parse(match[1]),quote:shownText(JSON.parse(match[2]||'""'),JSON.parse(match[3])),reply:match[4]};}catch(_){return null;}
  }

  root.OrreryDocumentQuote=Object.freeze({formatQuote,formatDesktopNoteBundle,parseNotes,parseQuote});
})(typeof window==='undefined'?globalThis:window);
