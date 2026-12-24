/* A reference stays browser-local beside the original composer until Send. */
(function(root){
  'use strict';
  function parse(text){
    if(typeof text!=='string'||!text.startsWith('Reference: '))return null;
    const lines=text.replace(/\r\n?/g,'\n').split('\n');
    // Mobile sends one line and escapes the quoted selection as a JSON string.
    const oneLine=lines.length===1&&/^Reference: (.+?) \| Recorded message: (\S+) \| Quote: ("(?:[^"\\\x00-\x1f]|\\.)*") \| Reply: (.*)$/.exec(lines[0]);
    const fields=(oneLine?oneLine[1]:lines[0].slice(11)).split(' · '),[agent,role,ts]=fields;
    const id=oneLine?oneLine[2]:/^Recorded message: (\S+)$/.exec(lines[1]||'')?.[1];
    if(!id||!agent||agent.trim()!==agent||!/^\S+$/.test(role||'')||fields.length<2||fields.length>3)return null;
    if(ts!==undefined&&(!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(ts)||!Number.isFinite(Date.parse(ts))))return null;
    let quote,reply;
    if(oneLine){
      try{quote=JSON.parse(oneLine[3]);}catch(_){return null;}
      reply=oneLine[4];
    }else{
      let end=2;
      while(lines[end]?.startsWith('> '))end++;
      if(end===2||lines[end]!=='')return null;
      quote=lines.slice(2,end).map(line=>line.slice(2)).join('\n');
      reply=lines.slice(end+1).join('\n');
    }
    return quote.trim()&&reply.trim()?{agent,role,ts,id,quote,reply}:null;
  }
  // Several quotes repeat the single-quote block and end with a Message: line. An
  // older Reader still shows the first quote as a card and the rest as text.
  const MESSAGE_LINE='Message:';
  const block=/^(Reference: [^\n]+\nRecorded message: \S+\n(?:> [^\n]*\n)+)\n/;
  function sections(text){
    let rest=String(text||'').replace(/\r\n?/g,'\n')+'\n\n';const quotes=[];
    for(let match;(match=block.exec(rest));){
      const found=parse(match[1]+'\nx');if(!found)return null;
      rest=rest.slice(match[0].length);
      const next=rest.search(/(?:^|\n\n)(?:Reference: [^\n]+\nRecorded message: \S+\n> |Message:(?:\n|$))/);
      // Comments sent without a message end the text.
      const last=next<0;
      const {agent,role,ts,id,quote}=found,label='Comment on quote '+(quotes.length+1)+':\n';
      const note=(last?rest:rest.slice(0,next)).trim();
      const labelled=note.startsWith(label);
      if(last&&note&&!labelled)return null;
      quotes.push({agent,role,ts,id,quote,note:labelled?note.slice(label.length):note,...(labelled?{labelled}:{})});
      if(last)return quotes.some(item=>item.labelled)?{quotes,message:''}:null;
      rest=rest.slice(next).replace(/^\n+/,'');
    }
    // One quote takes this form only with a comment.
    return (quotes.length>1||quotes[0]?.labelled)&&/^Message:(?:\n|$)/.test(rest)?{quotes,message:rest.slice(MESSAGE_LINE.length+1,-2)}:null;
  }
  const normalize=value=>String(value||'').replace(/\s+/gu,' ').trim();
  function matches(sentText,recordText){
    const sent=parse(sentText),record=parse(recordText);
    if(!sent||!record)return false;
    // The reference header's timestamp is decorative: Antigravity writes the
    // turn time there, while the composer kept the quoted message's time.
    // The quoted message id, sender, role, quote and reply identify the send.
    if(sent.agent!==record.agent||sent.id!==record.id||sent.role!==record.role)return false;
    if(normalize(sent.quote)!==normalize(record.quote))return false;
    const several=sections(sentText),recorded=sections(recordText);
    if(several||recorded)return Boolean(several&&recorded)&&several.quotes.length===recorded.quotes.length&&
      normalize(several.message)===normalize(recorded.message)&&several.quotes.every((item,index)=>
        ['agent','id','role','quote','note'].every(key=>normalize(item[key])===normalize(recorded.quotes[index][key])));
    return normalize(sent.reply)===normalize(record.reply);
  }
  const BUNDLE_DRAFT_BYTES=2*1024*1024,encoder=new TextEncoder();
  const textBytes=value=>typeof value==='string'?encoder.encode(value).length:0;
  const noteBytes=note=>textBytes(note.path)+textBytes(note.heading)+textBytes(note.text)+textBytes(note.comment);
  function mount({host,input,getTarget,onError=()=>{},onChange=()=>{},canStageNoteBundle=()=>false,
    getDocumentNoteDelivery=()=>null}){
    let reference=null,target=null,version=0,bundleBytes=null,noteDelivery=null;
    const screen=host.closest('.screen');
    const card=document.createElement('section');card.className='conversation-reply-reference';card.hidden=true;
    card.setAttribute('aria-label','Reply reference');
    const label=document.createElement('div');label.className='conversation-reply-label';
    const quote=document.createElement('blockquote');quote.className='conversation-reply-quote';
    const edit=document.createElement('textarea');edit.className='conversation-reply-edit';edit.rows=2;
    edit.setAttribute('aria-label','Document quote');edit.hidden=true;
    const remove=document.createElement('button');remove.type='button';remove.className='conversation-reply-remove';
    remove.textContent='×';remove.title='Remove reference';remove.setAttribute('aria-label',remove.title);
    card.append(label,quote,edit,remove);host.prepend(card);
    for(const type of ['pointerdown','mousedown','keydown','keyup'])card.addEventListener(type,event=>event.stopPropagation());
    function size(){
      const space=reference?Math.ceil(card.getBoundingClientRect().height)+8:0;
      screen.style.setProperty('--conversation-reply-space',space+'px');
    }
    const observer=new ResizeObserver(size);observer.observe(card);
    function updateNoteDelivery(){
      const count=reference?.quotes?.length||0;
      let mode=null;
      if(bundleBytes!==null&&count){
        try{mode=getDocumentNoteDelivery({kind:'document',agent:reference.agent,
          quotes:reference.quotes.map(publicNote)},input.value,version);}catch(_){}
      }
      const plain=count===1&&publicDocument();
      const text=mode==='attachment'?count+' document notes use one text file in the original agent’s workspace when sent.':
        plain&&!plain.quotes&&documents().formatQuote(plain,input.value)?.shortened?'Quote shortened':'';
      if(!text){if(noteDelivery){noteDelivery.hidden=true;noteDelivery.textContent='';}return;}
      if(!noteDelivery){
        noteDelivery=document.createElement('div');
        noteDelivery.className='conversation-reply-label conversation-note-delivery';noteDelivery.setAttribute('role','status');
        noteDelivery.style.cssText='white-space:normal;position:sticky;bottom:0;background:var(--panel);padding:4px 0';
      }
      if(noteDelivery.parentNode!==card)card.append(noteDelivery);
      if(noteDelivery.textContent!==text)noteDelivery.textContent=text;
      noteDelivery.hidden=false;
    }
    function repaint(){
      const notes=reference?.quotes;
      if(!notes){
        card.classList.remove('has-document-notes');card.replaceChildren(label,quote,edit,remove);
        return;
      }
      card.classList.add('has-document-notes');
      card.replaceChildren(...notes.map((note,index)=>{
        const row=document.createElement('div');row.className='conversation-reply-note';
        const message=reference.kind==='text';
        const title=label.cloneNode(false);
        title.textContent=[index+1,...(message?[note.agent,clock(note.ts)]:[note.path,note.heading])].filter(Boolean).join(' · ');
        const excerpt=quote.cloneNode(false);excerpt.hidden=false;excerpt.textContent=excerpt.title=note.text;
        const comment=edit.cloneNode(false);comment.hidden=false;comment.rows=1;
        comment.setAttribute('aria-label',message?'Comment on quote '+(index+1):'Instruction for document note '+(index+1));
        comment.placeholder=message?'Add a comment (optional)':'Add an instruction';comment.value=note.comment||'';
        comment.oninput=()=>{
          if(!row.isConnected||!reference?.quotes)return;
          if(!setComment(index,comment.value))comment.value=reference.quotes[index].comment||'';
        };
        const close=remove.cloneNode(true);if(message)close.title='Remove quote';
        close.setAttribute('aria-label',(message?'Remove quote ':'Remove document note ')+(index+1));
        close.onclick=()=>{
          if(!row.isConnected||!reference?.quotes)return;
          removeNote(index);input.focus({preventScroll:true});
        };
        row.append(title,excerpt,comment,close);
        if(note.pdfRegionProof){
          // Its number and comment are on the page; here it is one short chip.
          const chip=document.createElement('button');chip.type='button';chip.className='conversation-reply-chip';
          chip.textContent=(index+1)+' · '+(note.heading?.startsWith('PDF area')?note.heading.split(' · ').slice(0,2).join(' · '):note.text);
          chip.title=note.text+'\n'+(note.comment||'');chip.setAttribute('aria-label','Open document note '+(index+1));
          chip.onclick=async()=>{
            // Without its PDF in view, the note opens in place.
            if(!await root.OrreryPdfRegionNote?.openNote?.(note.pdfRegionProof)){row.classList.toggle('conversation-reply-note-chip');size();}
          };
          row.classList.add('conversation-reply-note-chip');row.prepend(chip);
        }
        if(message||note.mark){
          // The passage has its number and comment box in the conversation or the Markdown file.
          const passage=document.createElement('button');passage.type='button';passage.className='conversation-reply-chip';
          passage.textContent=(index+1)+' · '+note.text;passage.title=note.text+'\n'+(note.comment||'');
          passage.setAttribute('aria-label',(message?'Open quote ':'Open document note ')+(index+1));
          passage.addEventListener('click',()=>{
            // Without its message or file in view, the quote opens in place.
            if(!root.OrreryQuoteBox?.open(note.mark)){row.classList.toggle('conversation-reply-note-chip');size();}
          });
          row.classList.add('conversation-reply-note-chip');row.prepend(passage);
        }
        return row;
      }));
    }
    function removeNote(index){
      const remaining=reference.quotes.filter((_,i)=>i!==index);
      if(bundleBytes!==null)bundleBytes-=noteBytes(reference.quotes[index]);
      if(!remaining.length){clear();return;}
      reference={...reference,quotes:remaining};version++;repaint();updateNoteDelivery();size();showMarks();onChange();
    }
    const setComment=(index,value)=>change(index,{comment:value});
    function change(index,fields){
      const prior=reference.quotes[index],updated={...prior,...fields};
      if(bundleBytes!==null){
        const size=bundleBytes-noteBytes(prior)+noteBytes(updated);
        if(size>BUNDLE_DRAFT_BYTES){
          onError('Document note draft exceeds 2 MiB. The previous instruction was kept.');return false;
        }
        bundleBytes=size;
      }
      reference={...reference,quotes:reference.quotes.map((note,i)=>i===index?updated:note)};
      version++;updateNoteDelivery();showMarks();onChange();
      return true;
    }
    // The PDF pages and the conversation show these notes where they belong and change them only through here.
    function showMarks(){
      const at=proof=>reference?.quotes?.findIndex(note=>note.pdfRegionProof===proof)??-1;
      root.OrreryQuoteBox?.sync(reference?.quotes||[],(mark,value)=>{
        const index=reference?.quotes?.findIndex(note=>note.mark===mark)??-1;
        if(index<0||!setComment(index,value))return false;
        repaint();size();input.focus({preventScroll:true});return true;
      },(mark,fields)=>{
        // The file was saved again, and the passage has another place in it.
        const index=reference?.quotes?.findIndex(note=>note.mark===mark)??-1;
        if(index<0||!change(index,fields))return false;
        if(!card.contains(document.activeElement)){repaint();size();}
        return true;
      });
      root.OrreryPdfRegionNote?.syncNotes?.(reference?.quotes||[],{
        setComment(proof,value){const index=at(proof);if(index<0||!setComment(index,value))return false;repaint();size();return true;},
        remove(proof){const index=at(proof);if(index>=0)removeNote(index);},
        // The note's words are somewhere else now that the PDF was saved again.
        move(proof,{heading,text}){
          const index=at(proof),note=reference?.quotes?.[index];
          if(!note)return false;
          if(note.heading===heading&&note.text===text)return true;
          if(!change(index,{heading,text}))return false;
          if(!card.contains(document.activeElement)){repaint();size();}
          return true;
        },
      });
    }
    function clear(){
      const hadNotes=Boolean(reference?.quotes);
      if(reference)version++;
      reference=target=bundleBytes=null;card.hidden=true;label.textContent=quote.textContent='';
      edit.value='';label.removeAttribute('title');host.classList.remove('has-conversation-reference');
      if(hadNotes){repaint();showMarks();}
      size();
      if(hadNotes)onChange();
    }
    const documents=()=>root.OrreryConversationDocument;
    remove.onclick=()=>{clear();input.focus({preventScroll:true});};
    edit.oninput=()=>{
      if(reference?.kind==='document'){reference={...reference,text:edit.value};version++;}
    };
    const clock=ts=>{const at=new Date(ts);return Number.isFinite(at.getTime())?at.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'}):'';};
    // A single quote without a comment gives way to another reference, and the reverse.
    const single=()=>!reference?.quotes||reference.quotes.length===1&&!reference.quotes[0].comment;
    function appendQuote(value,selected,beforeFocus){
      const previous=reference?.kind==='text'?reference.quotes:[];
      if(previous.some(item=>item.eventId===value.eventId&&item.agent===value.agent&&item.text===value.text)){
        onError('This passage is already quoted.');return false;
      }
      if(previous.length>=8){onError('Quote up to eight passages.');return false;}
      const quotes=[...previous,{...value,target:selected}];
      if(quotes.reduce((n,item)=>n+item.text.length,0)>8192){
        onError('The quotes together exceed 8,192 characters. Existing quotes were kept.');return false;
      }
      beforeFocus?.();
      reference={kind:'text',agent:quotes[0].agent,quotes};target=selected;bundleBytes=null;version++;card.hidden=false;
      host.classList.add('has-conversation-reference');repaint();size();showMarks();card.scrollTop=card.scrollHeight;
      input.focus({preventScroll:true});
      if(!previous.length)input.setSelectionRange(input.value.length,input.value.length);
      onChange();
      return true;
    }
    function appendNote(value,selected,beforeFocus){
      let previous=reference?.quotes||(reference?.kind==='document'?[reference]:[]);
      const elsewhere=reference&&!previous.length||previous.some(note=>
        note.agent!==value.agent||note.path!==value.path||note.documentToken!==value.documentToken);
      if(elsewhere&&value.mark&&single())previous=[];
      else if(value.kind!=='document'||!value.documentToken||elsewhere){
        onError('Document notes must use the same open document. Remove the previous reference first.');return false;
      }
      if(previous.some(note=>!check(note,target,selected)))return false;
      const bundle=canStageNoteBundle(selected)===true;
      const limit=bundle?256:4;
      if(previous.length>=limit){
        onError(bundle?'Select up to 256 document notes.':'Select up to four document notes.');return false;
      }
      const quotes=[...previous,value];
      const next={kind:'document',agent:value.agent,quotes};
      // Bulk draft storage does not serialize/shorten notes through the legacy text path.
      let bytes=null;
      if(bundle){
        if(quotes.some(note=>note.shortened)){
          onError('Remove the shortened quote and select it again before adding document notes.');return false;
        }
        bytes=(previous.length&&bundleBytes||previous.reduce((n,note)=>n+noteBytes(note),0))+noteBytes(value);
        if(bytes>BUNDLE_DRAFT_BYTES){onError('Document note draft exceeds 2 MiB. Existing notes were kept.');return false;}
      }else{
        const formatted=documents().formatQuote(next,input.value);
        if(!formatted||(!previous.length&&formatted.shortened)){
          onError('The notes and input do not fit. Shorten your selection or remove a note.');return false;
        }
      }
      beforeFocus?.();
      reference=next;target=selected;bundleBytes=bytes;version++;card.hidden=false;
      host.classList.add('has-conversation-reference');repaint();updateNoteDelivery();size();showMarks();
      if(bundle)card.scrollTop=card.scrollHeight;
      onChange();
      return true;
    }
    function add(value,beforeFocus,{append=false}={}){
      const selected=getTarget(value.agent);
      if(!selected||selected.session!==value.agent||!value.isCurrent()){
        onError('Reference unavailable — select its agent and try again.');return false;
      }
      if(typeof value.text!=='string'||!value.text.trim()||value.kind!=='document'&&value.text.length>8192){
        onError('Select up to 8,192 characters to reference.');return false;
      }
      if(append)return appendNote(value,selected,beforeFocus);
      if(value.kind==='text'&&(reference?.kind==='text'||single()))return appendQuote(value,selected,beforeFocus);
      if(!single()){onError('Remove the '+(reference.kind==='text'?'quotes':'document notes')+' before using a single reference.');return false;}
      const quoted=value.kind==='document'?documents().formatQuote(value,input.value):null;
      if(value.kind==='document'&&!quoted){onError('The file path, heading or reply leaves no room for a quote.');return false;}
      beforeFocus?.();
      const replaced=reference?.quotes;
      reference=quoted?{...value,text:quoted.text,shortened:quoted.shortened}:value;target=selected;bundleBytes=null;version++;
      if(replaced){repaint();showMarks();}
      const time=clock(value.ts);
      label.textContent=[quoted?value.path:value.agent,quoted?(value.heading||'Document quote'):
        value.kind==='file'?'File reference':'Message reference',time].filter(Boolean).join(' · ');
      if(quoted?.shortened)label.textContent+=' · Quote shortened';
      label.title=label.textContent;
      quote.hidden=Boolean(quoted);quote.textContent=quoted?'':value.text;quote.title=quote.textContent;card.hidden=false;
      edit.hidden=!quoted;edit.value=quoted?.text||'';
      host.classList.add('has-conversation-reference');
      size();input.focus({preventScroll:true});
      input.setSelectionRange(input.value.length,input.value.length);
      return true;
    }
    function check(value,pinned,selected){
      if(!value)return true;
      if(!selected){onError('Wait for the reference’s terminal to reconnect.');return false;}
      const sameTerminal=/^\$[0-9]+$/.test(pinned.tmuxSessionId)&&
        pinned.tmuxSessionId===selected.tmuxSessionId&&Number.isSafeInteger(pinned.tmuxSessionCreated)&&
        pinned.tmuxSessionCreated>0&&pinned.tmuxSessionCreated===selected.tmuxSessionCreated&&
        ['mail_instance_id','mail_agent_id'].every(
          key=>pinned.pane.meta?.[key]===selected.pane.meta?.[key]);
      const same=(pinned.pane===selected.pane||sameTerminal)&&pinned.paneId===selected.paneId&&
        pinned.session===selected.session&&pinned.socket===selected.socket&&value.isCurrent();
      if(!same)onError('Reference belongs to '+value.agent+' — select its original conversation or remove the reference.');
      return Boolean(same);
    }
    function guard(recipients=[]){
      const value=reference,pinned=target;
      return selected=>{
        if(value!==reference)return false;
        // A selected passage travels with the draft, even before a named recipient
        // has a pane. The send path validates that destination independently.
        if(value?.kind==='text')return (value.quotes||[value]).every(item=>{
          if(recipients.length?!recipients.includes(item.agent):selected&&selected.session!==item.agent)return true;
          // Among several recipients, the quoted agent's own conversation is the one to check.
          return check(item,item.target||pinned,recipients.length>1?getTarget(item.agent):selected);
        });
        if(value?.kind==='document'&&recipients.length&&(recipients.length!==1||recipients[0]!==value.agent)){
          onError('Send the document quote to '+value.agent+' or remove the reference.');return false;
        }
        return value?.quotes?value.quotes.every(note=>check(note,pinned,selected)):check(value,pinned,selected);
      };
    }
    function compose(text){
      if(!reference||reference.kind==='document')return text;
      if(reference.quotes&&(reference.quotes.length>1||reference.quotes[0].comment?.trim())){
        const parts=reference.quotes.map((item,index)=>quoted(item)+
          (item.comment?.trim()?'\n\nComment on quote '+(index+1)+':\n'+item.comment.trim():''));
        return parts.join('\n\n')+'\n\n'+MESSAGE_LINE+'\n'+text;
      }
      return quoted(reference.quotes?.[0]||reference)+'\n\n'+text;
    }
    function quoted(reference){
      const title='Reference: '+(reference.sourceName||reference.agent)+' · '+reference.role+(reference.ts?' · '+reference.ts:'');
      const provenance='Recorded message: '+reference.eventId;
      const lines=reference.text.replace(/\r\n?/g,'\n').split('\n').map(line=>'> '+line).join('\n');
      return title+'\n'+provenance+'\n'+lines;
    }
    const publicNote=({documentToken,pdfRegionProof,mark,...value})=>value;
    // One passage of a file without a comment leaves as a plain quote: also with attachments, and shortened if long.
    function publicDocument(){
      if(reference?.kind!=='document')return null;
      const [note,...more]=reference.quotes||[reference];
      return reference.quotes&&(more.length||note.comment?.trim()||note.pdfRegionProof)?
        {...reference,quotes:reference.quotes.map(publicNote)}:publicNote(note);
    }
    function capturePdfRegionPreflight(){
      const draft=reference,notes=draft?.quotes||(draft?.kind==='document'?[draft]:[]);
      if(!notes.some(note=>Object.hasOwn(note,'pdfRegionProof')))return null;
      return async(ownsDraft,{signal}={})=>{
        const valid=()=>reference===draft&&typeof ownsDraft==='function'&&ownsDraft()===true;
        const verify=root.OrreryPdfRegionNote?.verifyForSend;
        if(typeof verify!=='function'||!valid()||signal?.aborted)return false;
        try{return await verify(notes,valid,{signal})===true&&valid()&&!signal?.aborted;}
        catch(_){return false;}
      };
    }
    input.addEventListener?.('input',updateNoteDelivery);
    return Object.freeze({add,guard,compose,clear,capturePdfRegionPreflight,get version(){return version;},
      get document(){return publicDocument();},
      get hasReference(){return Boolean(reference);},
      // The numbers of the quotes whose place in their file is not certain since it was saved again.
      get lostQuotes(){return (reference?.quotes||[]).flatMap((note,index)=>note.mark?.lost?[index+1]:[]);},
      get hasComment(){return reference?.kind==='text'&&Boolean(reference.quotes?.some(note=>note.comment?.trim()));},
      dispose(){
        input.removeEventListener?.('input',updateNoteDelivery);observer.disconnect();clear();card.remove();
      }});
  }
  root.OrreryConversationReply=Object.freeze({mount,parse,matches,sections});
})(window);
