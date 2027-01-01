/* Recorded files pinned in a local conversation. Never save a path or a live grant. */
(function(root){
  'use strict';
  const digest=value=>typeof value==='string'&&/^[0-9a-f]{64}$/.test(value);
  const position=value=>typeof value==='string'&&/^\d{1,20}(?::\d{1,20}:\d{1,20})?$/.test(value);
  const prefix=page=>/^([0-9a-f]{24}):/.exec(page?.after)?.[1];
  const items=event=>[...(event.references||[]),...(event.markdown_images||[]),event.step?.image].filter(Boolean);
  // A PDF opened from a recorded note is that note and one of its links. Only a digest of the link is kept.
  const id=pin=>pin.link===undefined?pin.key:pin.key+':'+pin.link;
  async function linkKey({target,wiki}){
    const bytes=await root.crypto.subtle.digest('SHA-256',new TextEncoder().encode(JSON.stringify([target,wiki!==false])));
    return [...new Uint8Array(bytes)].map(n=>n.toString(16).padStart(2,'0')).join('');
  }
  const fileName=label=>label.split('/').pop().slice(0,160);
  // The pin took the new name of a renamed PDF. Its message still has the old name.
  const followed=(pin,item)=>digest(item.pdf_folder)&&fileName(pin.label)!==fileName(item.label);
  // A recorded PDF that is gone. The server knows what it held when it was last open, and names a
  // PDF in the same folder only when that is the single one with these contents. Otherwise the PDFs
  // that this conversation showed from that folder since then are for the person to choose from.
  async function findMoved(source,name,pin,item,signal){
    if(!digest(item.pdf_folder)||!/\.pdf$/i.test(item.label))return;
    const renamed=followed(pin,item);
    // Another build may have taken the old name. Opening it would replace what the server knows of the pinned PDF.
    if(!renamed)try{await source.reference(item.id,{signal});return;}
    catch(error){if(!['preview_unavailable','preview_not_found','preview_path_denied'].includes(error.code))throw error;}
    const folder=await source.pinnedPdf(item.id,{signal}).catch(error=>({back:renamed&&error.code==='preview_changed'}));
    if(folder.back)return {pins:[{row:pin.row,key:pin.key,label:fileName(item.label)}],
      reason:'The pinned PDF was renamed, and a file with its old name exists again. It may be a different PDF, so it was not opened. Choose it to pin it instead:'};
    if(folder.state==='found')return {ref:{...item,id:folder.ref,label:folder.label,pdf_location:folder.location}};
    const shown=new Map(),files=[];
    let before=null,complete=!folder.contents;
    for(let pages=0;pages<8&&!complete;pages++){
      const page=await source.read(name,{signal,before,limit:200});
      for(const event of page.events.slice().reverse()){
        // Filter before any file is requested.
        for(const ref of items(event))
          if(ref.pdf_folder===item.pdf_folder&&ref.pdf_location!==item.pdf_location&&/\.pdf$/i.test(ref.label)&&
             digest(ref.file_pin_key)&&!shown.has(ref.pdf_location))shown.set(ref.pdf_location,{ref,row:event.id});
        if(event.id===pin.row){complete=true;break;}
      }
      complete||=!page.has_older||page.before===before;before=page.before;
    }
    for(const {ref,row} of [...shown.values()].slice(0,24)){
      const data=await source.reference(ref.id,{signal}).catch(()=>null);
      if(data)files.push({same:data.pdf_contents===folder.contents,pin:{row,key:ref.file_pin_key,label:ref.label}});
    }
    const copies=files.filter(file=>file.same),pins=(copies.length?copies:files).map(file=>file.pin);
    const why={several:' More than one PDF has the same contents, so none was opened.',
      none:' No PDF with the same contents was found, so none was opened.'}[folder.state]||'';
    return {pins,reason:'The pinned PDF could not be opened. It may have been moved, renamed or deleted.'+why+(pins.length?
      ' Choose the PDF to pin instead, from those this conversation showed'+(complete&&shown.size<=24?':':' recently:'):
      ' Open the PDF again and pin it, or unpin this one.')};
  }
  function choice(pin,click){
    const node=document.createElement('button');
    node.type='button';node.className='oc-btn oc-btn--standard oc-btn--s oc-btn--auto oc-btn--text';
    node.dataset.demoPath='';node.textContent=node.title=node.dataset.demoPathValue=pin.label;
    node.addEventListener('click',click);return node;
  }
  const origins=new WeakMap();
  function located(event){
    return [event.references||[],event.markdown_images||[],[event.step?.image]].flatMap((list,kind)=>
      list.map((item,index)=>({item,kind,index,count:list.length})).filter(slot=>slot.item));
  }
  async function lookupRecorded(source,name,pin,signal,valid=()=>true){
    const {file,scope,snapshot,row,peer}=pin;
    if(!name||!valid()||(!peer&&(!digest(scope)||!digest(pin.key)||!position(row)||!file)))return;
    let before;
    for(let pageNo=0;pageNo<(peer?8:1)&&valid();pageNo++){
      const page=await source.read(name,{signal,...(peer?{before}:snapshot?{}:{after:file+':'+row,limit:1})});
      if(!valid()||signal?.aborted||!peer&&(page.file_pin_scope!==scope||prefix(page)!==file))return;
      const rows=page.events.filter(event=>event.id===row);
      if(rows.length){
        if(rows.length!==1)return;
        const event=rows[0],matches=located(event).filter(({item,kind,index,count})=>
          (peer||item.file_pin_key===pin.key)&&(!pin.origin||item.image_origin===pin.origin&&
            kind===pin.kind&&index===pin.index&&count===pin.count));
        if(matches.length===1)return {event,item:matches[0].item};
        return;
      }
      if(!peer||!page.has_older||!page.before||before===page.before)return;
      before=page.before;
    }
  }
  function mount({scroll,source,current,events,open,listen,reveal}){
    let scope,file,snapshot,saved=[],action,request;
    const bar=document.createElement('div'),list=document.createElement('div'),reason=document.createElement('span');
    const choices=document.createElement('div');choices.className='conversation-file-pin-choices';
    bar.className='conversation-file-pin';
    function button(icon,title,click){
      const node=document.createElement('button');
      node.type='button';node.className='oc-btn oc-btn--quiet oc-btn--s';
      node.innerHTML=root.OrreryIcons.markup(icon);node.title=title;node.setAttribute('aria-label',title);
      node.addEventListener('click',click);return node;
    }
    const nodes=new Map();
    list.className='conversation-file-pins';
    reason.setAttribute('role','status');bar.append(list,reason,choices);
    const key=()=>'oc-pinned-file:'+scope;
    const valid=p=>digest(p?.key)&&position(p.row)&&typeof p.label==='string'&&p.label&&p.label.length<=160&&
      (p.link===undefined||digest(p.link));
    // Keep the file format intact. Only store the recorded position and
    // identity, never a copy of the message, even for the short caption.
    const messageKey=()=>'oc-pinned-message:'+scope;
    const messages=new Map(),controls=new WeakMap();
    // The cursor prefix identifies the recording, but its offsets can be
    // reused even at the same timestamp. Hash the complete text. Someone
    // who knows the recording prefix can still check guesses against the digest.
    async function messageDigest(event){
      if(!scope||!file||event?.kind!=='text'||event.truncated||typeof event.text!=='string')return;
      try{
        const data=JSON.stringify([scope,file,event.id,event.role,event.ts,event.text,event.input_display_text]);
        const hash=await root.crypto.subtle.digest('SHA-256',new TextEncoder().encode(data));
        return Array.from(new Uint8Array(hash),b=>b.toString(16).padStart(2,'0')).join('');
      }catch(_){return;}
    }
    const same=(pin,event,key)=>digest(key)&&pin.key===key&&pin.row===event?.id&&
      pin.role===event.role&&pin.ts===(event.ts??null);
    function identify(control,retry=false){
      const state=controls.get(control);
      if(retry&&state.failed){state.failed=false;state.pending=null;}
      return state.pending??=messageDigest(state.event).then(key=>{
        state.key=key;
        state.failed=!key;
        if(scroll.contains(control)&&messages.has(state.event.id)){paintMessage(control);refreshMessages();}
        return key;
      });
    }
    function paintMessage(control){
      const state=controls.get(control),{event}=state;
      const pin=messages.get(event.id),pressed=!!pin&&same(pin,event,state.key);
      if(pin?.key&&!state.pending)identify(control);
      control.title=pressed?'Unpin message':'Pin message to this conversation';
      control.setAttribute('aria-label',control.title);control.setAttribute('aria-pressed',String(pressed));
    }
    function messageButton(event,words){
      if(!scope||!file||!reveal||!root.crypto?.subtle||!position(event.id)||!words?.trim())return;
      const owner=scope,recording=file;
      const control=button('pin','Pin message',async e=>{
        e.stopPropagation();
        const active=()=>owner===scope&&recording===file&&current()&&scroll.contains(control);
        if(!active())return;
        const pin=messages.get(event.id);
        const key=await identify(control,true);
        if(!active()||messages.get(event.id)!==pin)return;
        if(!key){root.showToast?.('Could not verify this message.',true);return;}
        if(pin&&same(pin,event,key))removeMessage(pin);
        else{
          const next=new Map(messages);
          next.set(event.id,{row:event.id,role:event.role,ts:event.ts??null,key});
          if(writeMessages(next))messages.get(event.id).pair.scrollIntoView({block:'nearest',inline:'nearest'});
        }
      });
      controls.set(control,{event,excerpt:Array.from(words.trimStart().slice(0,100).replace(/\s+/gu,' ')).slice(0,23)});
      control.classList.add('conversation-message-pin','oc-btn--auto','oc-btn--text');
      control.append('Pin');paintMessage(control);return control;
    }
    function removeMessage(pin){
      if(messages.get(pin.row)!==pin)return;
      const next=new Map(messages);next.delete(pin.row);
      const focus=pin.pair.contains(document.activeElement);
      if(writeMessages(next)&&focus)(list.querySelector('button')||scroll).focus({preventScroll:true});
    }
    function writeMessages(next){
      if(!scope||!current())return false;
      const records=[...next.values()].map(({row,role,ts,key})=>({row,role,ts,key}));
      try{if(records.length)localStorage.setItem(messageKey(),JSON.stringify(records));else localStorage.removeItem(messageKey());}
      catch(_){root.showToast?.('Could not save the message pin. Check device storage.',true);return false;}
      setMessages(records);return true;
    }
    function setMessages(records){
      for(const pin of messages.values())pin.pair.remove();
      messages.clear();reason.textContent='';
      for(const item of records){
        if(!position(item?.row)||!['user','assistant'].includes(item.role)||messages.has(item.row)||
           !(item.ts===null||typeof item.ts==='string'&&item.ts.length<=64))continue;
        const {row,role,ts}=item,pair=document.createElement('div'),label=document.createElement('span');
        // Old pins remain removable, but never infer their identity from today's row.
        const pin={row,role,ts,pair,label,key:digest(item.key)?item.key:null};
        const show=button('pin','Jump to pinned message',async()=>{
          const name=current(),valid=()=>name&&current()===name&&messages.get(row)===pin;
          if(!valid()||show.disabled)return;
          cancel();show.disabled=true;
          try{
            const match=async event=>same(pin,event,await messageDigest(event));
            const found=pin.key&&await reveal(row,match,valid);
            if(!found&&valid())
              reason.textContent='The original message is not available in this conversation.';
          }finally{show.disabled=false;}
        });
        show.classList.add('oc-btn--auto','oc-btn--text');
        show.onkeydown=e=>{if(e.key==='Delete'){e.preventDefault();removeMessage(pin);}};
        label.dataset.demoPath='';show.append(label);pair.append(show,button('close','Unpin message',()=>removeMessage(pin)));
        messages.set(row,pin);list.append(pair);
      }
      for(const control of scroll.querySelectorAll('.conversation-message-pin'))if(controls.has(control))paintMessage(control);
      refreshMessages();paint();
    }
    function refreshMessages(){
      let index=0;
      for(const pin of messages.values()){
        const control=scroll.querySelector('[data-event-id="'+pin.row+'"] .conversation-message-pin');
        const visible=controls.get(control),number=++index;
        const excerpt=!root.OrreryDemo?.on&&visible&&same(pin,visible.event,visible.key)?visible.excerpt:null;
        const text=excerpt?'“'+excerpt.slice(0,22).join('')+(excerpt.length>22?'…':'')+'”':'Message #'+number;
        if(pin.label.textContent!==text)pin.label.textContent=text;
      }
    }
    const caption=name=>name.length<=22?name:name.slice(0,10)+'…'+name.slice(-10);
    function cancel(){
      request?.abort();request=null;reason.textContent='';choices.replaceChildren();
      for(const node of nodes.values()){
        node.show.disabled=false;node.show.removeAttribute('aria-current');
      }
    }
    function make(pin){
      const pair=document.createElement('div'),label=document.createElement('span'),order=document.createElement('small');
      const show=button('pin','',e=>{
        const agent=current();
        if(agent&&root.fileTabs&&pin.link===undefined&&(e.ctrlKey||e.metaKey))
          return root.fileTabs.splitRecord({kind:'record',agent,scope,...pin});
        reopen(pin,show);
      });
      show.classList.add('oc-btn--auto','oc-btn--text');
      label.dataset.demoPath='';
      function remove(){
        const index=saved.findIndex(p=>id(p)===id(pin));
        if(index<0||!save(saved.filter(p=>id(p)!==id(pin))))return;
        const next=saved[index]||saved[index-1];
        if(next)nodes.get(id(next)).show.focus();else scroll.focus({preventScroll:true});
      }
      show.onkeydown=e=>{if(e.key==='Delete'){e.preventDefault();remove();}};
      show.append(label,order);pair.append(show,button('close','Unpin file',remove));
      let shown;
      function name(value){
        pin=value;
        const hidden=root.OrreryDemo?.on,title=hidden?'Open pinned file':pin.label;
        if(shown===pin.label&&show.title===title)return;
        show.title=title;show.setAttribute('aria-label',title);
        // If Demo starts later, it finds the name here.
        if(hidden)delete show.dataset.demoPathValue;else show.dataset.demoPathValue=pin.label;
        label.textContent=caption(shown=pin.label);
      }
      name(pin);return {pair,show,order,name};
    }
    function paint(){
      const keep=new Set(saved.map(id)),counts=new Map();
      for(const [key,node] of nodes)if(!keep.has(key)){node.pair.remove();nodes.delete(key);}
      if(!saved.length&&!messages.size)bar.remove();else if(!bar.parentNode)scroll.before(bar);
      for(const pin of saved){const name=caption(pin.label);counts.set(name,(counts.get(name)||0)+1);}
      saved.forEach((pin,i)=>{
        let node=nodes.get(id(pin));
        if(!node)nodes.set(id(pin),node=make(pin));else node.name(pin);
        if(list.children[i]!==node.pair)list.insertBefore(node.pair,list.children[i]||null);
        node.order.textContent=counts.get(caption(pin.label))>1?'#'+(i+1):'';
        if(action&&id(action.pin)===id(pin))node.show.setAttribute('aria-current','true');
        else node.show.removeAttribute('aria-current');
      });
      if(!action?.control)return;
      const pressed=keep.has(id(action.pin)),control=action.control;
      control.dataset.conversationPinned=String(pressed);
      if(control.updateFilePin){control.updateFilePin();return;}
      control.title=pressed?'Unpin file':'Pin file to this conversation';
      control.setAttribute('aria-label',control.title);control.setAttribute('aria-pressed',String(pressed));
    }
    function restore(){
      cancel();saved=[];
      try{
        const value=scope&&JSON.parse(localStorage.getItem(key()));
        // Read the original one-pin object without rewriting it on load.
        const pins=(Array.isArray(value)?value:[value]).filter(valid);
        saved=[...new Map(pins.map(p=>[id(p),p])).values()];
      }catch(_){}
      let records;
      try{records=scope&&JSON.parse(localStorage.getItem(messageKey()));}catch(_){}
      setMessages(Array.isArray(records)?records:[]);
    }
    function save(pins){
      if(!scope||!current())return false;
      try{if(pins.length)localStorage.setItem(key(),JSON.stringify(pins));else localStorage.removeItem(key());}
      catch(_){root.showToast?.('Could not save the file pin. Check device storage.',true);return false;}
      cancel();saved=pins;paint();return true;
    }
    listen(root,'storage',event=>{if(scope&&(!event.key||event.key===key()||event.key===messageKey()))restore();});
    function bind(page){
      const next=digest(page?.file_pin_scope)?page.file_pin_scope:null,token=prefix(page);
      if(next===scope&&token===file)return;
      action?.control?.remove();action=null;
      scope=next;file=token;snapshot=page?.mode==='snapshot';restore();
    }
    function preview(ref,record){
      cancel();action=null;
      const via=/\.pdf$/i.test(ref.note?.target||'')?ref.via:null,shown=via||ref;
      if(!scope||!file||!current()||shown.note||shown.media)return;
      // A prose path alone has no grant. Inline images have an exact recorded
      // target; step images and thumbnails may arrive without their event.
      const event=shown.path?shown.origin:record||[...events()].find(row=>items(row).some(item=>item.id===shown.id));
      if(!position(event?.id))return;
      const item=shown.path?event.markdown_images?.find(image=>image.target===shown.path):
        items(event).find(item=>item.id===shown.id);
      if(!digest(item?.file_pin_key)||typeof ref.label!=='string'||!ref.label)return;
      const pin={row:event.id,key:item.file_pin_key,label:fileName(ref.label)};
      if(via)pin.link=''; // Until its digest is known.
      const entry=action={pin,
        async renew(signal){
          const name=current();
          if(!name||entry!==action)return;
          const found=await lookup(pin,name,signal);
          if(found&&entry===action&&current()===name&&!followed(pin,found.item))return found.item.id;
        },
        click(){
          if(action!==entry||pin.link==='')return;
          if(nodes.has(id(pin)))save(saved.filter(p=>id(p)!==id(pin)));
          else if(save([...saved,pin]))list.scrollLeft=list.scrollWidth;
        },
        attach(control){if(action!==entry){control.remove();return;}entry.control=control;paint();},
      };
      if(via)void linkKey(ref.note).then(link=>{pin.link=link;if(action===entry)paint();},()=>{});
      return entry;
    }
    // Both a pin and an expired chip must still match the original recording,
    // row and exact item. A cursor lookup also reaches older loaded messages.
    async function lookup(pin,name,signal){
      return lookupRecorded(source,name,{...pin,scope,file,snapshot},signal);
    }
    // The note is read again, and the PDF opens through its own link there.
    async function findLinked(note,link,signal){
      const {embed,wikiLink,relativeLink}=root.OrreryConversationDocument,data=await source.reference(note.id,{signal});
      if(data.kind!=='text'||!data.document)return;
      const doc=root.OrreryConversationMarkdown.renderDocument(data.text,document.createElement('div'),
        {media:spec=>embed(data.document,spec),wikiLink,relativeLink,obsidian:true});
      for(const node of doc.querySelectorAll('.markdown-wikilink,[data-document-embed]')){
        const at=node.documentLink||node.documentMedia;
        if(at&&/\.pdf$/i.test(at.target)&&await linkKey(at)===link)
          return {label:at.target,via:note,from:data.document_path,note:{document:data.document,target:at.target,wiki:at.wiki}};
      }
    }
    function replace(old,pin){
      const at=saved.findIndex(p=>id(p)===id(old));
      if(at<0||!save(saved.flatMap((p,i)=>i===at?[pin]:id(p)===id(pin)?[]:[p])))return;
      void reopen(pin,nodes.get(id(pin)).show,'PDF pinned.');
    }
    async function reopen(pin,show,said=''){
      const name=current();
      if(!name||!file)return;
      cancel();
      const mine=request=new AbortController();
      show.disabled=true;reason.textContent='';
      try{
        const found=await lookup(pin,name,mine.signal);
        if(mine!==request||current()!==name)return;
        if(!found){
          reason.textContent='The original message or file is no longer available in this conversation.';return;
        }
        const {item,event}=found;
        let ref=item.label?item:{...item,kind:'image',label:item.target.split('/').pop()},origin=event;
        // A tab may still have the old name of a renamed PDF that this pin followed.
        const kept=saved.find(p=>id(p)===id(pin));
        const moved=pin.link?null:await findMoved(source,name,kept&&followed(kept,item)?kept:pin,item,mine.signal);
        if(pin.link)ref=await findLinked(item,pin.link,mine.signal);
        if(mine!==request||current()!==name)return;
        if(moved?.reason){
          reason.textContent=moved.reason;
          choices.replaceChildren(...moved.pins.map(next=>choice(next,()=>replace(pin,next))));return;
        }
        if(!ref){reason.textContent='The note no longer has a link to this PDF.';return;}
        if(moved){
          // Its message still names the old file, so the pin stays there and only the name follows.
          ref=moved.ref;origin={...event,references:[ref]};
          if(save(saved.map(p=>id(p)===id(pin)?{...p,label:ref.label}:p))){
            reason.dataset.demoPathValue=ref.label;said='The pinned PDF is now named '+ref.label+'.';
          }
        }
        await open(ref,origin);
        if(said&&nodes.has(id(pin))&&current()===name&&!request)reason.textContent=said;
      }catch(error){
        if(mine===request&&current()===name)reason.textContent=error.message||'Could not read the original message.';
      }finally{
        if(mine===request){request=null;show.disabled=false;}
      }
    }
    function pinAction(ref,event){
      const peer=source.peerPdf?.()===true;
      const row=ref.origin||event||[...events()].find(e=>items(e).some(i=>i.id===ref.id));
      const slots=row?located(row).filter(({item})=>ref.id?item.id===ref.id:ref.path&&item.target===ref.path):[];
      if(slots.length===1){
        const {item,kind,index,count}=slots[0];
        if(digest(item.image_origin))origins.set(ref,{peer,row:row.id,kind,index,count,origin:item.image_origin,
          ...(peer?{}:{file,scope,snapshot,key:item.file_pin_key,name:current()}),id:item.id||item.ref});
      }
      const local=preview(ref,event),agent=current();
      if(!root.fileTabs||!agent)return local;
      if(ref.mailPath||ref.localSticker)return root.fileTabs.mailPin(ref);
      // A tab reopens a recorded file by itself. A PDF that a note leads to stays with the conversation.
      if(local)return local.pin.link===undefined?root.fileTabs.choose({kind:'record',agent,scope,...local.pin},local,agent):local;
      if(ref.path&&!ref.note&&!ref.media&&!ref.remote)
        return root.fileTabs.choose({kind:'path',path:ref.path,label:ref.label},null,agent);
    }
    function adopt(file){
      if(current()!==file.agent||scope!==file.scope||!valid(file))return false;
      const {key,row,label}=file;
      if(!nodes.has(key)&&!save([...saved,{key,row,label}]))return false;
      reopen({key,row,label},nodes.get(key).show);
      return true;
    }
    return {bind,adopt,messageButton,refreshMessages,preview:pinAction,cancel(){action=null;cancel();}};
  }
  root.OrreryConversationFilePin=Object.freeze({mount,findMoved,followed,choice,lookupRecorded,origin:ref=>origins.get(ref)});
})(window);
