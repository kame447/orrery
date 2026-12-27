/* One recorded file per local conversation. Never save a path or a live grant. */
(function(root){
  'use strict';
  const digest=value=>typeof value==='string'&&/^[0-9a-f]{64}$/.test(value);
  const position=value=>typeof value==='string'&&/^\d{1,20}(?::\d{1,20}:\d{1,20})?$/.test(value);
  const prefix=page=>/^([0-9a-f]{24}):/.exec(page?.after)?.[1];
  const items=event=>[...(event.references||[]),...(event.markdown_images||[]),event.step?.image].filter(Boolean);
  const same=(a,b)=>a?.key===b?.key&&a?.link===b?.link;
  // A PDF opened from a recorded note is that note and one of its links. Only a digest of the link is kept.
  async function linkKey({target,wiki}){
    const bytes=await root.crypto.subtle.digest('SHA-256',new TextEncoder().encode(JSON.stringify([target,wiki!==false])));
    return [...new Uint8Array(bytes)].map(n=>n.toString(16).padStart(2,'0')).join('');
  }
  function mount({scroll,source,current,events,open,listen}){
    let scope,file,snapshot,saved,action,request;
    const bar=document.createElement('div'),label=document.createElement('span'),reason=document.createElement('span');
    const choices=document.createElement('div');choices.className='conversation-file-pin-choices';
    bar.className='conversation-file-pin';
    function button(icon,title,click){
      const node=document.createElement('button');
      node.type='button';node.className='oc-btn oc-btn--quiet oc-btn--s';
      node.innerHTML=root.OrreryIcons.markup(icon);node.title=title;node.setAttribute('aria-label',title);
      node.addEventListener('click',click);bar.append(node);return node;
    }
    const show=button('pin','Open pinned file',()=>void reopen());
    show.classList.add('oc-btn--auto','oc-btn--text');label.dataset.demoPath='';show.append(label);
    button('close','Unpin file',()=>{if(save(null))scroll.focus({preventScroll:true});});
    reason.setAttribute('role','status');bar.append(reason,choices);
    const key=()=>'oc-pinned-file:'+scope;
    function cancel(){
      request?.abort();request=null;show.disabled=false;reason.textContent='';choices.replaceChildren();
    }
    function paint(){
      // Without a pin the conversation gains no row or hidden buttons. A row in
      // place never moves, because one of its buttons may hold the focus.
      if(!saved)bar.remove();else if(!bar.parentNode)scroll.before(bar);
      label.textContent=show.dataset.demoPathValue=reason.dataset.demoPathValue=saved?.label||'';
      show.title=saved?'Open '+saved.label:'Open pinned file';show.setAttribute('aria-label',show.title);
      if(!action?.control)return;
      const pressed=same(action.pin,saved),control=action.control;
      control.title=pressed?'Unpin file':saved?'Replace pinned file':'Pin file to this conversation';
      control.setAttribute('aria-label',control.title);control.setAttribute('aria-pressed',String(pressed));
    }
    function restore(){
      cancel();saved=null;
      try{
        const pin=scope&&JSON.parse(localStorage.getItem(key()));
        if(digest(pin?.key)&&position(pin.row)&&typeof pin.label==='string'&&pin.label&&pin.label.length<=160&&
           (pin.link===undefined||digest(pin.link)))saved=pin;
      }catch(_){}
      paint();
    }
    function save(pin){
      if(!scope||!current())return false;
      try{if(pin)localStorage.setItem(key(),JSON.stringify(pin));else localStorage.removeItem(key());}
      catch(_){root.showToast?.('Could not save the file pin. Check device storage.',true);return false;}
      cancel();saved=pin;paint();return true;
    }
    listen(root,'storage',event=>{if(scope&&(!event.key||event.key===key()))restore();});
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
      const pin={row:event.id,key:item.file_pin_key,label:ref.label.split('/').pop().slice(0,160)};
      if(via)pin.link=''; // Until its digest is known.
      const entry=action={pin,
        click(){if(action===entry&&pin.link!=='')save(same(pin,saved)?null:pin);},
        attach(control){if(action!==entry){control.remove();return;}entry.control=control;paint();},
      };
      if(via)void linkKey(ref.note).then(link=>{pin.link=link;if(action===entry)paint();},()=>{});
      return entry;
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
    // A recorded PDF that is gone. The server knows what it held when it was last open, and names a
    // PDF in the same folder only when that is the single one with these contents. Otherwise the PDFs
    // that this conversation showed from that folder since then are for the person to choose from.
    async function findMoved(name,pin,item,signal){
      try{await source.reference(item.id,{signal});return;}
      catch(error){if(!['preview_unavailable','preview_not_found','preview_path_denied'].includes(error.code))throw error;}
      const folder=await source.pinnedPdf(item.id,{signal}).catch(()=>({}));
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
    function choose(pin){
      const choice=document.createElement('button');
      choice.type='button';choice.className='oc-btn oc-btn--standard oc-btn--s oc-btn--auto oc-btn--text';
      choice.dataset.demoPath='';choice.textContent=choice.title=choice.dataset.demoPathValue=pin.label;
      choice.addEventListener('click',()=>{if(save(pin))void reopen('PDF pinned.');});
      return choice;
    }
    async function reopen(said=''){
      const name=current(),pin=saved;
      if(!name||!pin||!file||request)return;
      const mine=request=new AbortController();
      show.disabled=true;reason.textContent='';choices.replaceChildren();
      try{
        // A new launch can change the cursor prefix. Use the current record
        // and match the original row and item, even outside the loaded window.
        const page=await source.read(name,{signal:mine.signal,...(snapshot?{}:{after:file+':'+pin.row,limit:1})});
        if(mine!==request||current()!==name)return;
        const event=page.events.find(row=>row.id===pin.row);
        const item=event&&items(event).find(value=>value.file_pin_key===pin.key);
        if(page.file_pin_scope!==scope||prefix(page)!==file||!item){
          reason.textContent='The original message or file is no longer available in this conversation.';return;
        }
        let ref=item.label?item:{...item,kind:'image',label:item.target.split('/').pop()},origin=event;
        const moved=!pin.link&&digest(item.pdf_folder)&&/\.pdf$/i.test(item.label)?await findMoved(name,pin,item,mine.signal):null;
        if(pin.link)ref=await findLinked(item,pin.link,mine.signal);
        if(mine!==request||current()!==name)return;
        if(moved?.reason){reason.textContent=moved.reason;choices.replaceChildren(...moved.pins.map(choose));return;}
        if(!ref){reason.textContent='The note no longer has a link to this PDF.';return;}
        if(moved){
          // Its message still names the old file, so the pin stays there and only the name follows.
          ref=moved.ref;origin={...event,references:[ref]};said='The pinned PDF is now named '+ref.label+'.';
          save({...pin,label:ref.label});
        }
        await open(ref,origin);
        if(said&&same(pin,saved)&&current()===name&&!request)reason.textContent=said;
      }catch(error){
        if(mine===request&&current()===name)reason.textContent=error.message||'Could not read the original message.';
      }finally{
        if(mine===request){request=null;show.disabled=false;}
      }
    }
    return {bind,preview,cancel};
  }
  root.OrreryConversationFilePin=Object.freeze({mount});
})(window);
