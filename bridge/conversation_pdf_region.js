/* Notes on a saved PDF: select its text, or draw around a figure or table.
   The current Reader grants all document access.
   Keep this disabled until the existing Composer calls verifyForSend before transport. */
(function(root){
  'use strict';
  const PATH='/telemetry/conversation/markdown-note', SHA=/^[0-9a-f]{64}$/u;
  const PNG_LIMIT=8*1024*1024, SCALE=10000, proofs=new WeakMap();
  // The reply box owns the notes; every open page view draws the ones made on it.
  const views=new Set();let staged=[],composer=null,noteNumber=0;
  // Notes being written when their page view went away, until the same
  // conversation opens the same file again: the text, its place, the version that
  // place belongs to and the number of the note being edited. This window only.
  const drafts=new Map(),tokens=new Map(),sent=new Set(); // sent: note numbers
  // One file of one conversation is one document to the reply box, however often
  // it is reopened, and its notes are current while a view of it is open.
  const documentToken=key=>{if(!tokens.has(key))tokens.set(key,Symbol('pdf-file'));return tokens.get(key);};
  const openFor=key=>[...views].some(view=>view.key===key&&view.current());
  function syncNotes(notes,actions){
    staged=notes;composer=actions;
    // A draft editing a note that was removed or sent goes with that note.
    for(const [key,list] of drafts)keepList(key,list.filter(draft=>!draft.note||proofOf(draft.note)));
    for(const view of views)view.sync();
  }
  // The reply box's note with this number, if it is still there.
  const proofOf=number=>staged.find(note=>proofs.get(note.pdfRegionProof)?.number===number)?.pdfRegionProof;
  const keepList=(key,list)=>{if(list.length)drafts.set(key,list);else drafts.delete(key);};
  // How to show the pages of the PDF on screen while they are closed, by its file.
  const closed=new Map();
  function showsPages(key,show){closed.set(key,show);return ()=>{if(closed.get(key)===show)closed.delete(key);};}
  // True once the note is open at its place; a promise of that when its pages have to open first.
  function openNote(proof){
    const open=()=>[...views].some(view=>view.open(proof));
    if(open())return true;
    const show=closed.get(proofs.get(proof)?.key);
    return show?Promise.resolve(show()).then(open):false;
  }
  const pageOk=value=>Number.isInteger(value)&&value>=1&&value<=9999;
  const TOKEN=/^[A-Za-z0-9_-]{32}$/u;
  const rectOf=el=>{const {left,top,width,height}=el.getBoundingClientRect();return {left,top,width,height};};
  const sameRect=(a,b)=>Object.keys(a).every(key=>a[key]===b[key]);
  function point(box,x,y){
    if(![box.left,box.top,box.width,box.height,x,y].every(Number.isFinite)||box.width<=0||box.height<=0)return null;
    const u=x-box.left,v=y-box.top;
    if(u<0||v<0||u>box.width||v>box.height)return null;
    return [Math.round(SCALE*u/box.width),Math.round(SCALE*v/box.height)];
  }
  function area(a,b){
    if(!a||!b)return null;
    const x0=Math.min(a[0],b[0]),y0=Math.min(a[1],b[1]),x1=Math.max(a[0],b[0]),y1=Math.max(a[1],b[1]);
    return x1>x0&&y1>y0?[x0,y0,x1,y1]:null;
  }
  function grantOf(note){
    if(note&&Object.hasOwn(note,'media'))return Object.keys(note).length===1&&
      typeof note.media==='string'&&TOKEN.test(note.media)?Object.freeze({media:note.media}):null;
    if(typeof note?.document!=='string'||!TOKEN.test(note.document)||
       typeof note.target!=='string'||!note.target||note.target.length>2000||
       (note.wiki!==undefined&&typeof note.wiki!=='boolean'))return null;
    return Object.freeze({document:note.document,target:note.target,...(note.wiki===undefined?{}:{wiki:note.wiki})});
  }
  function raster(value,page){
    if(value?.ok!==true||value.kind!=='pdf-page'||value.mime!=='image/png'||value.page!==page||
       !Number.isInteger(value.width)||!Number.isInteger(value.height)||value.width<1||value.height<1||
       value.width>1600||value.height>1600||value.width*value.height>2000000||
       typeof value.pdf_version!=='string'||!SHA.test(value.pdf_version)||
       typeof value.data!=='string'||value.data.length>Math.ceil(PNG_LIMIT/3)*4)return null;
    try{
      const raw=root.atob(value.data);
      if(raw.length<33||raw.length>PNG_LIMIT)return null;
      const bytes=Uint8Array.from(raw,char=>char.charCodeAt(0)), info=new DataView(bytes.buffer);
      if(info.getUint32(0)!==0x89504e47||info.getUint32(4)!==0x0d0a1a0a||
         info.getUint32(8)!==13||info.getUint32(12)!==0x49484452||
         info.getUint32(16)!==value.width||info.getUint32(20)!==value.height)return null;
      const pages=Number.isInteger(value.pages)&&value.pages>=page&&value.pages<=9999?value.pages:null;
      return {blob:new root.Blob([bytes],{type:'image/png'}),page,width:value.width,height:value.height,version:value.pdf_version,
        pages,lines:pages===null?[]:textLines(value.lines),links:pages===null?[]:linksOf(value.links,pages)};
    }catch(_){return null;}
  }
  // Links lead to a web page or to a place in the same PDF; anything else is not one.
  function linksOf(value,pages){
    return (Array.isArray(value)?value:[]).slice(0,500).filter(link=>
      Array.isArray(link?.box)&&link.box.length===4&&link.box.every(n=>Number.isInteger(n)&&n>=0&&n<=SCALE)&&
      (typeof link.url==='string'?/^https?:\/\/[^\s]+$/iu.test(link.url)&&link.url.length<=2048:
        Number.isInteger(link.page)&&link.page>=1&&link.page<=pages&&Number.isInteger(link.y)&&link.y>=0&&link.y<=SCALE));
  }
  const blank=char=>/[\s\p{Cc}]/u.test(char);
  const wide=char=>char>='\u2e80';
  // One entry per run of characters on a line, in reading order (left column first).
  function textLines(value){
    if(!Array.isArray(value))return [];
    const result=[];
    for(const line of value){
      const chars=typeof line?.text==='string'?[...line.text]:[];
      if(!chars.length||!Array.isArray(line.box)||line.box.length!==4||!Array.isArray(line.x)||line.x.length!==chars.length||
         ![...line.box,...line.x].every(n=>Number.isInteger(n)&&n>=0&&n<=SCALE)||!Number.isInteger(line.start)||line.start<0)return [];
      result.push({chars,box:line.box,x:line.x,start:line.start});
    }
    return result;
  }
  // The boundary between characters nearest to a point; [x,y] and `ratio` (height/width) are page units.
  function textPosition(lines,[x,y],ratio=1){
    let best=null;
    lines.forEach((line,index)=>{
      const [x0,y0,x1,y1]=line.box,dx=Math.max(x0-x,0,x-x1),dy=Math.max(y0-y,0,y-y1)*ratio,far=Math.hypot(dx,dy);
      if(!best||far<best.far)best={far,index};
    });
    if(!best)return null;
    const line=lines[best.index];
    let at=0;
    while(at<line.chars.length&&x>(line.x[at]+(line.x[at+1]??line.box[2]))/2)at++;
    return {line:best.index,at};
  }
  function joinText(parts){
    let text='';
    for(const part of parts){
      const next=part.trim();
      if(!next)continue;
      if(text&&!(wide([...text].at(-1))&&wide([...next][0])))text+=' ';
      text+=next;
    }
    return text;
  }
  // Places for reading aloud. `at` counts the page's visible characters, as the
  // page reader does; the order of the lines is the reading order.
  function inked(lines){
    const all=[];
    lines.forEach((line,index)=>{
      let at=line.start;
      line.chars.forEach((char,i)=>{if(!blank(char))all.push({char,at:at++,line:index,i});});
    });
    return all;
  }
  const textFrom=(lines,all,k)=>({at:all[k].at,
    text:[...lines[all[k].line].chars.slice(all[k].i).join('')].filter(char=>!blank(char)).slice(0,40).join('')});
  // Japanese and full-width stops end a sentence, but not the full-width point in a number.
  const ends=(all,k)=>/[\u3002\uff0e\uff01\uff1f!?]/u.test(all[k].char)&&!(all[k].char==='\uff0e'&&/\p{Nd}/u.test(all[k+1]?.char??''))||
    all[k].char==='.'&&all[k+1]?.line!==all[k].line;
  const speech=Object.freeze({
    length:lines=>inked(lines).reduce((max,item)=>Math.max(max,item.at+1),0),
    // The start of the sentence holding `at`, or of the one `back` characters before it.
    sentence(lines,at,back=0){
      const all=inked(lines);
      let k=all.findIndex(item=>item.at===at);
      if(k<0)k=all.findIndex(item=>item.at>at);
      if(k<0)k=all.length-1;
      if(k<0||back&&k===0)return null;
      k=Math.max(0,k-back);
      while(k>0&&!ends(all,k-1))k--;
      return textFrom(lines,all,k);
    },
    after(lines,to){
      const all=inked(lines),k=all.findIndex(item=>item.at===to-1);
      return k>=0&&k+1<all.length?textFrom(lines,all,k+1):null;
    },
    boxes(lines,spans){
      const result=[];
      for(const line of lines){
        const chars=inked([line]);
        for(const [from,to] of spans){
          const hit=chars.filter(item=>item.at>=from&&item.at<to);
          if(!hit.length)continue;
          const x0=line.x[hit[0].i],x1=line.x[hit.at(-1).i+1]??line.box[2];
          result.push([x0,line.box[1],Math.max(x0+1,x1),line.box[3]]);
        }
      }
      return result;
    },
  });
  // Searching ignores case, width and spaces, so words broken over lines are found too.
  const folded=text=>[...text].filter(char=>!blank(char)).flatMap(char=>[...char.normalize('NFKC').toLowerCase()]);
  function findText(lines,query){
    const want=folded(query).join(''),chars=[],result=[];
    if(!want)return result;
    lines.forEach((line,index)=>line.chars.forEach((char,i)=>{for(const c of folded(char))chars.push({c,line:index,i});}));
    // One entry per UTF-16 unit, so that a position in the text is one in `at`.
    const text=chars.map(item=>item.c).join(''),at=chars.flatMap(item=>Array(item.c.length).fill(item));
    for(let from=text.indexOf(want);from>=0;from=text.indexOf(want,from+want.length)){
      const boxes=[];
      for(const {line,i} of at.slice(from,from+want.length)){
        const {box,x}=lines[line],last=boxes.at(-1),right=Math.max(x[i]+1,x[i+1]??box[2]);
        if(last?.line===line)last.box[2]=right;else boxes.push({line,box:[x[i],box[1],right,box[3]]});
      }
      result.push(boxes.map(item=>item.box));
    }
    return result;
  }
  async function verify(scope,version,current,outerSignal){
    if(!scope.current()||!current()||outerSignal?.aborted||scope.version!==version)return false;
    const controller=new root.AbortController();
    let timer;
    let abort;
    const stop=new Promise(resolve=>{
      abort=()=>{controller.abort();resolve(false);};
      if(outerSignal)outerSignal.addEventListener('abort',abort,{once:true});
      timer=root.setTimeout(abort,3000);
    });
    try{
      const result=await Promise.race([stop,Promise.resolve().then(()=>{
        if(controller.signal.aborted||!scope.current()||!current())return false;
        return scope.request({pdf_version:version},controller.signal);
      })]);
      return !controller.signal.aborted&&scope.current()&&current()&&result?.ok===true&&Object.keys(result).length===1;
    }catch(_){return false;}
    finally{root.clearTimeout(timer);outerSignal?.removeEventListener('abort',abort);}
  }
  /* Only call with internal Composer notes, never public DTOs or receipt data. */
  async function verifyForSend(notes,stillOwnsDraft,{signal}={}){
    if(!Array.isArray(notes)||typeof stillOwnsDraft!=='function'||stillOwnsDraft()!==true||signal?.aborted)return false;
    let chosen=null;
    for(const note of notes){
      if(!note||!Object.hasOwn(note,'pdfRegionProof'))continue;
      const item=proofs.get(note.pdfRegionProof);
      if(!item||note.path!==item.scope.referenceLabel||note.text!==item.text||
         (chosen&&(item.scope!==chosen.scope||item.version!==chosen.version)))return false;
      chosen=item;
    }
    if(!chosen)return true;
    const ok=await verify(chosen.scope,chosen.version,()=>stillOwnsDraft()===true,signal);
    // Remembered so that a note leaving the reply box can be told from a removed one.
    if(ok)for(const note of notes)if(note?.pdfRegionProof)sent.add(proofs.get(note.pdfRegionProof)?.number);
    return ok;
  }
  function popupPlacement(image,clip,box,width,height,gap=6){
    const x=image.left+image.width*box[0]/SCALE,y=image.top+image.height*box[1]/SCALE;
    const right=image.left+image.width*box[2]/SCALE,bottom=image.top+image.height*box[3]/SCALE;
    if(![x,y,right,bottom,width,height,clip.left,clip.top,clip.right,clip.bottom].every(Number.isFinite)||
       width<=0||height<=0||right<=clip.left||x>=clip.right||bottom<=clip.top||y>=clip.bottom)return null;
    const left=Math.max(clip.left,Math.min(x,clip.right-width));
    const above=Math.max(y,clip.top)-height-gap,below=Math.min(bottom,clip.bottom)+6;
    const top=above>=clip.top?above:below+height<=clip.bottom?below:Math.max(clip.top,clip.bottom-height);
    return {left,top};
  }
  /* `fill` shows every page in the Edit view; otherwise the button opens the pages below the form.
     With it, `beside` holds the views of the PDF, and `move` turns the browser's own view to a page. */
  function mount({form,beside=null,move=null,source,note,referenceLabel,getPage,onPage,onPages,pager=null,isCurrent,stage,regionSendReady=false,readerMissing=()=>false,fill=false,draftKey=null,location=null,openUrl=null}={}){
    if(regionSendReady!==true||!form?.ownerDocument||typeof source?.pathRequest!=='function'||
       typeof getPage!=='function'||typeof isCurrent!=='function'||typeof stage!=='function')return null;
    const grant=grantOf(note);
    if(!grant)return null;
    const label=grant.media?referenceLabel:grant.target;
    if(typeof label!=='string'||!label||label.length>(grant.media?160:2000)||
       grant.media&&/[/\\\u0000-\u001f\u007f]/u.test(label))return null;
    const doc=form.ownerDocument, el=(tag,id)=>{const node=doc.createElement(tag);node.className=id;return node;};
    const button=(id,label)=>{const item=el('button','cockpit-control conversation-action '+id);item.type='button';item.textContent=label;return item;};
    const select=button('conversation-pdf-region-open','Select figure or table area');
    const icon=(id,name,label)=>{const item=button(id,'');item.setAttribute('aria-label',label);item.title=label;
      const svg=root.OrreryIcons?.markup(name);
      if(svg)item.innerHTML=svg;else item.textContent=label;return item;};
    const add=icon('conversation-pdf-region-add','send','Add note');
    const exit=button('conversation-pdf-region-close','Close page view');
    const smaller=button('conversation-pdf-region-zoom','−'),larger=button('conversation-pdf-region-zoom','+');
    // Edit shows the scale between the keys; it also returns to the fitted width.
    const fit=button('conversation-pdf-region-zoom',fill?'100%':'Fit width');
    if(fill){fit.setAttribute('aria-label','Reset zoom');fit.title='Reset zoom';}
    const read=icon('conversation-pdf-region-read','reader','Read from here');read.hidden=true;
    smaller.setAttribute('aria-label','Zoom out');larger.setAttribute('aria-label','Zoom in');
    const section=el('section','conversation-pdf-region'), status=el('p','conversation-pdf-region-status');
    const tools=el('div','conversation-pdf-region-actions');
    const scroller=el('div','conversation-pdf-region-scroll'), sheet=el('div','conversation-pdf-region-pages');
    // The words of the selection or of the opened note; a drawn area has none.
    const quoted=()=>selected?.kind==='text'&&!selected.lost?selected.text:'';
    const popup=el('section','conversation-pdf-region-editor'),comment=el('textarea','conversation-reply-edit');
    const cancel=icon('conversation-pdf-region-cancel-note','close','Cancel'),drop=button('conversation-pdf-region-remove-note','Remove');
    popup.setAttribute('aria-label','Note for the selection');popup.setAttribute('role','group');
    comment.setAttribute('aria-label','Instruction for the selection');comment.placeholder='Add a comment…';
    comment.rows=1;comment.maxLength=4096;
    const copy=icon('conversation-pdf-region-copy','copy','Copy text');
    popup.append(comment,copy,read,drop,cancel,add);
    section.setAttribute('aria-label','PDF pages for notes');status.setAttribute('role','status');
    if(fill)select.setAttribute('aria-pressed','false');else select.setAttribute('aria-expanded','false');
    popup.style.visibility='hidden';
    section.classList.toggle('conversation-pdf-region-fill',fill);exit.hidden=fill;
    section.hidden=true;scroller.hidden=true;popup.hidden=true;drop.hidden=true;add.disabled=true;
    scroller.append(sheet);
    const frame=el('div','conversation-pdf-region-body'),thumbs=el('div','conversation-pdf-region-thumbs');
    thumbs.setAttribute('role','group');thumbs.setAttribute('aria-label','Page thumbnails');thumbs.hidden=true;
    frame.append(scroller);section.append(status,frame,popup);
    const list=icon('conversation-pdf-region-key','rows','Page thumbnails'),search=icon('conversation-pdf-region-key','search','Find in PDF');
    const finder=el('div','conversation-pdf-region-find'),query=el('input','conversation-reply-edit'),found=el('span','conversation-pdf-region-found-count');
    const previous=icon('conversation-pdf-region-key','chevron-up','Previous match'),next=icon('conversation-pdf-region-key','chevron-down','Next match');
    const unfind=icon('conversation-pdf-region-key','close','Close search');
    list.setAttribute('aria-pressed','false');finder.hidden=true;finder.setAttribute('role','search');
    query.type='text';query.placeholder='Find in PDF';query.maxLength=200;query.setAttribute('aria-label','Find in PDF');found.setAttribute('role','status');
    finder.append(query,found,previous,next,unfind);
    // Edit has no tool row: the page number and the scale float over the page. The
    // thumbnails and their key stand beside every view of the PDF, the browser's own too.
    const float=el('div','conversation-pdf-region-float');
    if(fill){
      tools.classList.add('conversation-pdf-region-scale');tools.append(smaller,fit,larger);
      const more=el('div','conversation-pdf-region-tools');more.append(list,search);
      float.append(more);if(pager)float.append(pager);float.append(tools);
      section.append(finder);beside.prepend(thumbs);beside.append(float);
      for(const node of [thumbs,float])for(const type of ['pointerdown','mousedown','keydown','keyup'])
        node.addEventListener(type,event=>{if(event.key!=='Escape')event.stopPropagation();});
    }else{tools.append(smaller,larger,fit,exit);form.append(select);section.prepend(tools);}
    form.append(section);
    const layout=new root.AbortController();
    const pendingNoteNotice='Add or cancel this PDF note before making another selection.';
    const hintText=()=>areaMode?'Drag around a figure or table to add a note at that spot.':
      pageViews.some(view=>view.page?.lines.length)?'':
      // No page count: there is no text reader, or it failed on this page.
      pageViews.some(view=>view.page&&!view.page.pages)?(readerMissing()?
        'Text selection is unavailable until ORRERY restarts its backend.':
        'The text of this page could not be read, so it cannot be selected.')+' You can still draw an area to add a note.':
      fill?'This page has no selectable text. Drag around a figure or table to add a note.':
      'This page has no selectable text. Use Select figure or table area.';
    // A confirmation leaves after a while; the status row takes no space when empty.
    let fading=0;
    const flash=text=>{status.textContent=text;root.clearTimeout(fading);
      fading=root.setTimeout(()=>{if(status.textContent===text)status.textContent='';},4000);};
    // Reading aloud: {read(place)} while the playback bar is open.
    let reader=null,spoken=null,loading=new Map();
    let disposed=false,serial=0,request=null,pageViews=[],near=new Set(),drag=null,selected=null,saving=false,placement=0;
    let areaMode=false,zoom=1,shown=1;
    const ZOOMS=[0.5,0.75,1,1.25,1.5,2,3];
    // One request at a time: the page renderer refuses a second one as busy.
    let queue=Promise.resolve();
    const scope={grant,referenceLabel:label,version:null,current:()=>!disposed&&form.isConnected&&isCurrent()===true,
      request:(fields,signal)=>{
        const run=queue.then(()=>{
          if(signal?.aborted)throw Error('aborted');
          return source.pathRequest(PATH,{...grant,...fields},{signal});
        });
        queue=run.catch(()=>{});
        return run;
      }};
    scope.closed=()=>disposed;
    const active=turn=>turn===serial&&!section.hidden&&scope.current();
    const mine=()=>staged.map((note,index)=>({note,index,item:proofs.get(note.pdfRegionProof)})).filter(({item})=>item?.scope===scope);
    function drawBoxes(layer,{boxes,kind},number,onOpen){
      for(const {page,box} of boxes){
        const view=pageViews.find(item=>item.number===page);
        if(!view)continue;
        const mark=el('div',kind==='area'?'conversation-pdf-region-marker':'conversation-pdf-region-highlight');
        Object.assign(mark.style,{left:box[0]/100+'%',top:box[1]/100+'%',width:(box[2]-box[0])/100+'%',height:(box[3]-box[1])/100+'%'});
        view[layer].append(mark);
      }
      const end=boxes.at(-1),view=number&&end&&pageViews.find(item=>item.number===end.page);
      if(!view)return;
      const tag=el(onOpen?'button':'span','conversation-pdf-region-tag');
      tag.textContent=String(number);
      Object.assign(tag.style,{left:end.box[2]/100+'%',top:end.box[1]/100+'%'});
      if(onOpen){tag.type='button';tag.setAttribute('aria-label','Open note '+number);tag.onclick=onOpen;tag.onpointerdown=event=>event.stopPropagation();}
      view[layer].append(tag);
    }
    // Notes already in the reply box stay on the page with their numbers.
    function paintNotes(){
      for(const view of pageViews)view.notes.replaceChildren();
      for(const {note,index,item} of mine())drawBoxes('notes',item.chosen,index+1,()=>openMine(note.pdfRegionProof));
    }
    function paint(){
      for(const view of pageViews)view.marks.replaceChildren();
      const value=drag?.value||selected;
      if(value&&!value.proof&&!value.lost)drawBoxes('marks',value,selected?staged.length+1:0);
    }
    function resetSelection(){
      drag=selected=null;paint();popup.hidden=true;popup.style.visibility='hidden';
      comment.value=written='';comment.readOnly=false;add.disabled=true;drop.hidden=true;fitComment();
    }
    // `written` is the comment as last saved, so an opened note is only pending once it was changed.
    let written='';
    const pending=()=>!popup.hidden&&comment.value!==written;
    function fitComment(){comment.style.height='auto';if(comment.scrollHeight)comment.style.height=comment.scrollHeight+'px';}
    comment.addEventListener('input',()=>{fitComment();planPopup();});
    function openPopup(text=''){
      comment.value=written=text;drop.hidden=!selected.proof;add.disabled=false;
      read.hidden=!reader||!selected.start;copy.hidden=!quoted();
      popup.hidden=false;fitComment();positionPopup();
      if(popup.style.visibility==='visible')comment.focus({preventScroll:true});
    }
    const reopen=({page,text,replaces})=>openLost(page,text,replaces);
    // The text of a note whose place no longer exists, waiting for a new selection.
    function openLost(page,text,replaces){
      selected={lost:true,replaces,page,start:null,boxes:[{page,box:[0,0,SCALE,1000]}]};
      openPopup('');comment.value=text;add.disabled=true;fitComment();planPopup();
      status.textContent='The PDF changed. Select the place again to keep this note.';
    }
    function keepDraft(){
      if(!draftKey||!selected||!pending()||!comment.value.trim())return;
      const {proof,replaces,...place}=selected;
      const note=proof?proofs.get(proof)?.number:replaces;
      if(proof&&!note)return;
      drafts.set(draftKey,[...drafts.get(draftKey)??[],{version:scope.version,place,note,text:comment.value,written,name:label.split('/').at(-1)}]);
    }
    // Notes already in the reply box, made in a view of this file that has closed,
    // belong to this one if the file is unchanged. An open view keeps its own.
    function adoptNotes(){
      for(const note of staged){
        const item=proofs.get(note.pdfRegionProof);
        if(draftKey&&item?.key===draftKey&&item.version===scope.version&&item.scope!==scope&&item.scope.closed()&&
           item.scope.referenceLabel===label)proofs.set(note.pdfRegionProof,{...item,scope});
      }
    }
    function restoreDraft(){
      if(!pageViews.length)return;
      const list=[...drafts.get(draftKey)??[]],draft=list.pop();
      if(!draft)return;
      keepList(draftKey,list);
      const {place,note}=draft,proof=note&&proofOf(note);
      const view=pageViews.find(item=>item.number===place.boxes[0].page)??pageViews[0];
      // The version only decides whether the old place still holds. A note being
      // edited must also have come over to this view.
      const kept=draft.version===scope.version&&!place.lost&&view.number===place.boxes[0].page&&
        (!note||proofs.get(proof)?.scope===scope);
      scroller.scrollTop=view.node.offsetTop+(kept?view.node.offsetHeight*place.boxes[0].box[1]/SCALE-scroller.clientHeight/3:0);
      if(!kept){openLost(view.number,draft.text,note);return;}
      selected=proof?{...place,proof}:place;paint();openPopup(draft.written);comment.value=draft.text;fitComment();
    }
    function openMine(proof){
      const found=mine().find(({note})=>note.pdfRegionProof===proof);
      if(!found||section.hidden||!pageViews.length||!scope.current()||saving)return false;
      if(pending()){status.textContent=pendingNoteNotice;return true;}
      resetSelection();selected={...found.item.chosen,proof};
      const view=pageViews.find(item=>item.number===selected.boxes[0].page);
      if(view){
        const top=view.node.offsetTop+view.node.offsetHeight*selected.boxes[0].box[1]/SCALE;
        if(top<scroller.scrollTop+90||top>scroller.scrollTop+scroller.clientHeight-40)scroller.scrollTop=top-scroller.clientHeight/3;
      }
      openPopup(found.note.comment||'');
      return true;
    }
    function sync(){
      // The staged note being edited, or the one a new selection is to replace.
      const number=selected?.proof?proofs.get(selected.proof)?.number:selected?.replaces;
      if(number&&!proofOf(number)){
        // Sent while it was being edited again: the newer text stays, as a new note.
        if(sent.has(number)&&pending()){
          const {proof,replaces,...place}=selected;selected=place;written='';drop.hidden=true;
          if(!place.lost)status.textContent='The earlier text was sent. Add keeps this one as a new note.';
        }else resetSelection();
      }
      paintNotes();paint();
    }
    drop.onclick=()=>{
      const proof=selected?.proof;if(!proof)return;
      resetSelection();composer?.remove(proof);flash('Note removed.');scroller.focus({preventScroll:true,focusVisible:false});
    };
    function positionPopup(){
      placement=0;
      if(popup.hidden)return;
      const viewport=root.visualViewport,raw=scroller.getBoundingClientRect(),left=viewport?.offsetLeft??0,top=viewport?.offsetTop??0;
      const clip={left:Math.max(left+4,raw.left),top:Math.max(top+4,raw.top),
        right:Math.min(raw.right,left+(viewport?.width??root.innerWidth)-4),
        bottom:Math.min(raw.bottom,top+(viewport?.height??root.innerHeight)-4)};
      const first=selected?.boxes[0],view=first&&pageViews.find(item=>item.number===first.page);
      if(!view||!scope.current()||clip.right-clip.left<100){popup.style.visibility='hidden';return;}
      popup.style.width=Math.min(340,clip.right-clip.left)+'px';
      const same=selected.boxes.filter(item=>item.page===first.page).map(item=>item.box);
      const box=[first.box[0],Math.min(...same.map(b=>b[1])),Math.max(...same.map(b=>b[2])),Math.max(...same.map(b=>b[3]))];
      const at=popupPlacement(rectOf(view.node),clip,box,popup.offsetWidth,popup.offsetHeight,28);
      popup.style.visibility=at?'visible':'hidden';
      if(at)Object.assign(popup.style,{left:at.left+'px',top:at.top+'px'});
    }
    const planPopup=()=>{if(!placement&&!popup.hidden)placement=root.requestAnimationFrame(positionPopup);};
    doc.addEventListener('scroll',planPopup,{capture:true,passive:true,signal:layout.signal});
    root.addEventListener('resize',planPopup,{signal:layout.signal});
    root.visualViewport?.addEventListener('resize',planPopup,{signal:layout.signal});
    root.visualViewport?.addEventListener('scroll',planPopup,{signal:layout.signal});
    function cancelSelection(){
      if(status.textContent===pendingNoteNotice)status.textContent=hintText();
      resetSelection();scroller.focus({preventScroll:true,focusVisible:false});
    }
    cancel.onclick=cancelSelection;
    // Reading from a selection keeps the note being written on it.
    read.onclick=()=>{const start=selected?.start;if(start&&reader)reader.read(start);};
    popup.addEventListener('keydown',event=>{
      if(event.key==='Enter'&&event.target===comment&&!event.shiftKey&&!event.isComposing&&event.keyCode!==229){
        event.preventDefault();add.click();return;
      }
      if(event.key!=='Escape')return;
      event.stopPropagation();if(event.isComposing||event.keyCode===229)return;
      event.preventDefault();cancelSelection();
    },{signal:layout.signal});
    const observer=typeof root.IntersectionObserver==='function'?new root.IntersectionObserver(entries=>{
      for(const entry of entries){
        const view=pageViews.find(item=>item.node===entry.target);
        if(!view)continue;
        if(entry.isIntersecting)near.add(view);else near.delete(view);
      }
      loadNear();
    },{root:scroller,rootMargin:'100% 0px'}):null;
    let showing=null,going=0,settled=false;
    // Search, page number and scale belong to these pages and show with them.
    function paintKeys(){
      if(!fill)return;
      search.hidden=tools.hidden=section.hidden||!pageViews.length;if(pager)pager.hidden=tools.hidden;
    }
    function clear(){
      // The next show() reads again instead of repeating this answer.
      keepDraft();serial++;request?.abort();request=showing=null;saving=settled=false;
      resetSelection();scroller.hidden=true;observer?.disconnect();near.clear();loading.clear();
      for(const view of pageViews)if(view.url)root.URL.revokeObjectURL(view.url);
      pageViews=[];sheet.replaceChildren();paintKeys();
      texts.clear();hits=[];hit=null;looking++;found.textContent='';
      thumbWatch?.disconnect();thumbNear.clear();thumbs.replaceChildren();
    }
    function setAreaMode(value){
      areaMode=value;if(fill)select.setAttribute('aria-pressed',String(value));
      sheet.classList.toggle('conversation-pdf-region-drawing',value);
    }
    function dismiss(){clear();section.hidden=true;setAreaMode(false);if(!fill)select.setAttribute('aria-expanded','false');}
    function addView(number,like){
      const node=el('div','conversation-pdf-region-surface'),image=el('img','conversation-pdf-region-image'),marks=el('div','conversation-pdf-region-marks'),notes=el('div','conversation-pdf-region-marks');
      node.dataset.page=String(number);node.style.aspectRatio=like.width+' / '+like.height;
      image.alt='Page '+number;image.draggable=false;image.hidden=true;marks.setAttribute('aria-hidden','true');
      const hitsLayer=el('div','conversation-pdf-region-marks conversation-pdf-region-hits');hitsLayer.setAttribute('aria-hidden','true');
      node.append(image,hitsLayer,notes,marks);sheet.append(node);
      const voice=el('div','conversation-pdf-region-marks conversation-pdf-region-speech');voice.setAttribute('aria-hidden','true');
      node.append(voice);
      const view={number,node,image,marks,notes,voice,hits:hitsLayer,page:null,url:null,loading:false,failed:false};
      pageViews.push(view);return view;
    }
    function showPage(view,page){
      if(view.page)return;
      view.page=page;view.node.style.aspectRatio=page.width+' / '+page.height;
      view.url=root.URL.createObjectURL(page.blob);
      view.image.onerror=()=>{view.image.hidden=true;view.page=null;view.failed=true;};
      view.image.src=view.url;view.image.hidden=false;
      const button=thumbs.children[pageViews.indexOf(view)];
      if(button&&!thumbs.hidden)drawThumb(button,page);
    }
    async function fetchPage(number,signal){
      const reply=await scope.request({pdf_page:number},signal),page=raster(reply,number);
      // The link must still lead to the file this view and its drafts are for.
      if(!page||(location&&reply.location&&reply.location!==location)||(scope.version&&scope.version!==page.version))throw Error('page_unavailable');
      return page;
    }
    async function loadNear(){
      const turn=serial;
      if(!request||[...pageViews].some(view=>view.loading))return;
      const middle=scroller.getBoundingClientRect().top+scroller.clientHeight/2;
      const far=view=>{const r=view.node.getBoundingClientRect();return Math.abs((r.top+r.bottom)/2-middle);};
      const view=[...near].filter(item=>!item.page&&!item.failed).sort((a,b)=>far(a)-far(b))[0];
      if(!view||!active(turn))return;
      view.loading=true;
      try{
        const page=await fetchPage(view.number,request.signal);
        if(turn!==serial)return;
        showPage(view,page);
      }catch(_){
        // Hiding the window only pauses; resume() asks again.
        if(turn===serial&&active(turn)){view.failed=true;status.textContent='Page '+view.number+' could not be displayed. Reopen the PDF.';}
      }finally{view.loading=false;}
      if(turn===serial)loadNear();
    }
    // The same pages serve the page view and the thumbnails; either can be open alone.
    const inUse=()=>!section.hidden||!thumbs.hidden,underWay=()=>showing&&!pageViews.length&&inUse();
    function show(){
      const same=underWay();
      if(scope.current())section.hidden=false;
      return same?showing:showing=load();
    }
    async function load(){
      if(!scope.current())return unavailable();
      if(pageViews.length){settle();return true;}
      clear();views.add(shared);if(!fill)select.setAttribute('aria-expanded','true');
      const turn=serial,wanted=getPage()??drafts.get(draftKey)?.at(-1)?.place.boxes[0].page??(fill?1:null);
      if(!pageOk(wanted)){status.textContent='Enter the PDF page number first.';return false;}
      status.textContent='Loading the current saved page…';
      request=new root.AbortController();
      const wantedStill=()=>turn===serial&&inUse()&&scope.current();
      try{
        const page=await fetchPage(wanted,request.signal);
        if(!wantedStill())return false;
        scope.version=page.version;
        if(page.pages)onPages?.(page.pages);
        const total=page.pages&&observer?page.pages:null;
        if(total)for(let n=1;n<=total;n++)addView(n,page);else addView(wanted,page);
        showPage(pageViews.find(item=>item.number===wanted),page);
        adoptNotes();paintNotes();shown=going=wanted;
        for(const item of pageViews)observer?.observe(item.node);
        status.textContent=hintText();
        settle();
        if(!thumbs.hidden)fillThumbs();
        if(!finder.hidden)void lookFor();
        return true;
      }catch(_){
        if(wantedStill()){clear();unavailable();}
        return false;
      }
    }
    function unavailable(){
      status.textContent='PDF pages are unavailable here. Reopen the PDF and try again.';
      if(section.hidden)thumbs.textContent=status.textContent;
      return false;
    }
    // The pages take their place when they are first seen, and again after a page
    // was chosen among the thumbnails while the browser's own view was open.
    function settle(){
      if(section.hidden)return;
      scroller.hidden=false;paintKeys();
      if(!settled)setZoom(zoom);
      const view=going&&pageViews.find(item=>item.number===going);going=0;
      if(view){
        scroller.scrollTop=view.node.offsetTop;
        if(shown!==view.number){shown=view.number;onPage?.(shown);}
      }
      if(!settled){settled=true;restoreDraft();}
      markThumb();loadNear();
    }
    function setZoom(value){
      const top=scroller.scrollHeight?scroller.scrollTop/scroller.scrollHeight:0;
      zoom=value;sheet.style.width=zoom*100+'%';
      smaller.disabled=zoom<=ZOOMS[0];larger.disabled=zoom>=ZOOMS.at(-1);
      if(fill)fit.textContent=zoom*100+'%';else fit.setAttribute('aria-pressed',String(zoom===1));
      scroller.scrollTop=top*scroller.scrollHeight;planPopup();
    }
    // Full screen changes the width of the pages; the text being read stays.
    function keepPlace(change){
      const top=scroller.scrollHeight?scroller.scrollTop/scroller.scrollHeight:null;
      change();
      if(top!==null)scroller.scrollTop=top*scroller.scrollHeight;
      planPopup();
    }
    smaller.onclick=()=>setZoom(ZOOMS.findLast(value=>value<zoom));
    larger.onclick=()=>setZoom(ZOOMS.find(value=>value>zoom));fit.onclick=()=>setZoom(1);
    scroller.addEventListener('scroll',()=>{
      const line=scroller.getBoundingClientRect().top+scroller.clientHeight*0.3;
      const view=pageViews.find(item=>item.node.getBoundingClientRect().bottom>line);
      if(view&&view.number!==shown){shown=view.number;onPage?.(shown);markThumb();}
    },{passive:true,signal:layout.signal});
    function goTo(number){
      const view=pageViews.find(item=>item.number===number);
      if(view){scroller.scrollTop=view.node.offsetTop;return;}
      if(pageViews.length===1&&pageOk(number)){clear();void show();}
    }
    select.onclick=async()=>{
      if(!scope.current())return;
      if(section.hidden||!pageViews.length){setAreaMode(true);if(await show())status.textContent=hintText();return;}
      if(pending()){status.textContent=pendingNoteNotice;return;}
      resetSelection();setAreaMode(!areaMode);status.textContent=hintText();
    };
    // ---- selecting -------------------------------------------------------
    const viewAt=event=>pageViews.find(view=>{
      const r=view.node.getBoundingClientRect();
      return event.clientX>=r.left&&event.clientX<=r.right&&event.clientY>=r.top&&event.clientY<=r.bottom;
    });
    function place(view,event){
      const r=rectOf(view.node),clamp=n=>Math.min(1,Math.max(0,n));
      const at=[SCALE*clamp((event.clientX-r.left)/r.width),SCALE*clamp((event.clientY-r.top)/r.height)];
      const found=textPosition(view.page.lines,at,r.height/r.width);
      return found&&{page:view.number,...found};
    }
    const before=(a,b)=>a.page-b.page||a.line-b.line||a.at-b.at;
    function textBetween(a,b){
      const [from,to]=before(a,b)<=0?[a,b]:[b,a],boxes=[],parts=[];
      let start=null;
      for(const view of pageViews){
        if(view.number<from.page||view.number>to.page)continue;
        if(!view.page)return null; // a page between the two ends is not loaded yet
        view.page.lines.forEach((line,index)=>{
          const first=view.number===from.page&&index<from.line||view.number===to.page&&index>to.line;
          if(first)return;
          const i=view.number===from.page&&index===from.line?from.at:0;
          const j=view.number===to.page&&index===to.line?to.at:line.chars.length;
          if(j<=i)return;
          const text=line.chars.slice(i,j).join('');
          if(!text.trim())return;
          parts.push(text);
          boxes.push({page:view.number,box:[line.x[i],line.box[1],Math.max(line.x[i]+1,line.x[j]??line.box[2]),line.box[3]]});
          if(!start)start={page:view.number,at:line.start+line.chars.slice(0,i).filter(char=>!blank(char)).length,text:''};
          if(start.page===view.number)start.text+=text;
        });
      }
      if(!parts.length)return null;
      start.text=[...start.text].filter(char=>!blank(char)).slice(0,40).join('');
      return {kind:'text',text:joinText(parts),boxes,from:boxes[0].page,to:boxes.at(-1).page,start};
    }
    sheet.onpointerdown=event=>{
      if(saving||!scope.current()||drag||event.button!==0||event.isPrimary===false)return;
      following++;
      const view=viewAt(event);
      if(!view?.page)return;
      if(pending()&&!selected.lost){event.preventDefault();status.textContent=pendingNoteNotice;return;}
      const lost=selected?.lost?{page:selected.page,text:comment.value,replaces:selected.replaces}:null;
      // In Edit a drag from text selects it; from anywhere else it draws an area.
      const boxed=fill?!onText(view,event):areaMode;
      const from=boxed?point(rectOf(view.node),event.clientX,event.clientY):place(view,event);
      event.preventDefault();
      const closing=!popup.hidden;
      resetSelection();
      if(!from){if(lost)reopen(lost);else status.textContent=hintText();return;}
      try{sheet.setPointerCapture(event.pointerId);}catch(_){if(lost)reopen(lost);return;}
      drag={id:event.pointerId,view,from,boxed,lost,boxes:[],value:null,x:event.clientX,y:event.clientY,closing};
    };
    // The text line at a pointer position, with a little room around it.
    function lineAt(view,event){
      const at=view.page&&point(rectOf(view.node),event.clientX,event.clientY);
      return at&&view.page.lines.find(({box})=>{
        const room=(box[3]-box[1])*0.35;
        return at[0]>=box[0]-150&&at[0]<=box[2]+150&&at[1]>=box[1]-room&&at[1]<=box[3]+room;
      });
    }
    const onText=(view,event)=>Boolean(lineAt(view,event));
    function follow(event){
      if(drag.boxed){
        const box=area(drag.from,point(rectOf(drag.view.node),event.clientX,event.clientY));
        drag.value=box&&{kind:'area',box,boxes:[{page:drag.view.number,box}],page:drag.view.number};
      }else{
        const view=viewAt(event);
        if(view?.page)drag.last=place(view,event)||drag.last;
        drag.value=drag.last?textBetween(drag.from,drag.last):null;
      }
      drag.boxes=drag.value?.boxes||[];paint();
    }
    // Links work while the pages are open for notes. While reading aloud, a click
    // chooses the sentence to read from instead.
    function linkAt(view,event){
      if(!fill||reader||!view?.page)return null;
      const at=point(rectOf(view.node),event.clientX,event.clientY);
      return at&&view.page.links.find(({box})=>at[0]>=box[0]&&at[0]<=box[2]&&at[1]>=box[1]&&at[1]<=box[3])||null;
    }
    // The file may have been saved again since this page was drawn; its old links are
    // not followed then. Any later press on the pages takes the place of this one.
    let following=0;
    async function openLink(link){
      const turn=serial,own=++following,current=()=>active(turn)&&own===following&&!reader;
      const ok=await verify(scope,scope.version,current,request?.signal);
      if(!current())return;
      if(!ok){status.textContent='The PDF version changed or could not be checked. Reopen it before following a link.';return;}
      if(link.url){openUrl?.(link.url);return;}
      const view=pageViews.find(item=>item.number===link.page);
      if(view)scroller.scrollTop=view.node.offsetTop+view.node.offsetHeight*link.y/SCALE-12;else goTo(link.page);
    }
    sheet.onpointermove=event=>{
      if(fill&&!drag){
        const view=viewAt(event),link=linkAt(view,event);
        sheet.style.cursor=link?'pointer':view&&onText(view,event)?'text':'crosshair';
        const title=link?link.url||'Go to page '+link.page:'';
        if(sheet.title!==title)sheet.title=title;
      }
      if(drag?.id!==event.pointerId)return;
      const r=scroller.getBoundingClientRect(),edge=28;
      if(event.clientY<r.top+edge)scroller.scrollTop-=14;else if(event.clientY>r.bottom-edge)scroller.scrollTop+=14;
      follow(event);
    };
    sheet.onpointerup=event=>{
      if(drag?.id!==event.pointerId)return;
      follow(event);
      const {value,view,x,y,closing,boxed,lost}=drag;
      const click=Math.hypot(event.clientX-x,event.clientY-y)<4;
      drag=null;selected=click?null:value;paint();add.disabled=!selected;
      if(click&&reader&&!boxed&&!closing)clicked(view,event);
      if(!selected){
        const link=click&&!closing&&!lost&&linkAt(view,event);
        if(lost)reopen(lost);else if(link)openLink(link);
        return;
      }
      if(lost)selected={...selected,replaces:lost.replaces};
      openPopup();
      if(lost){comment.value=lost.text;fitComment();status.textContent=hintText();}
    };
    // A plain click on a line of text reads from its sentence.
    function clicked(view,event){
      const at=point(rectOf(view.node),event.clientX,event.clientY),line=lineAt(view,event);
      if(!line)return;
      let i=0;
      while(i<line.chars.length-1&&at[0]>(line.x[i+1]??line.box[2]))i++;
      const found=speech.sentence(view.page.lines,line.start+line.chars.slice(0,i).filter(char=>!blank(char)).length);
      if(found)reader.read({page:view.number,...found});
    }
    sheet.onpointercancel=sheet.onlostpointercapture=event=>{
      if(drag?.id!==event.pointerId)return;
      const {lost}=drag;resetSelection();if(lost)reopen(lost);
    };
    add.onclick=async()=>{
      if(saving||!selected||!scope.current())return;
      const turn=serial,chosen=selected,version=scope.version,instruction=comment.value;
      if(new TextEncoder().encode(instruction).length>4096){
        status.textContent='The instruction is too long. Shorten it before adding this note.';return;
      }
      if(!instruction.trim()){status.textContent='Write a comment first.';comment.focus({preventScroll:true});return;}
      if(chosen.proof){
        if(composer?.setComment(chosen.proof,instruction)!==true)return;
        resetSelection();scroller.focus({preventScroll:true,focusVisible:false});flash('Note updated.');return;
      }
      saving=true;add.disabled=true;comment.readOnly=true;
      const current=()=>active(turn)&&selected===chosen&&scope.version===version&&comment.value===instruction;
      const ok=await verify(scope,version,current,request?.signal);
      if(turn!==serial)return;
      saving=false;add.disabled=!selected;comment.readOnly=false;
      if(!current())return;
      if(!ok){status.textContent='The PDF version changed or could not be checked. Reopen it before adding a note.';return;}
      const isArea=chosen.kind==='area';
      const text=isArea?'PDF area: physical page '+chosen.page+'; rotated CropBox top-left; scale 10000; x0,y0,x1,y1='+
        chosen.box.join(',')+'; saved PDF SHA-256 '+version+'.':chosen.text;
      const heading=isArea?'PDF area · page '+chosen.page+' · TeX location unverified':
        'PDF text · page '+chosen.from+(chosen.to>chosen.from?'–'+chosen.to:'')+' · TeX location unverified';
      const pdfRegionProof=issueProof(text,version,chosen);
      if(stage({heading,text,comment:instruction,pdfRegionProof})!==true){proofs.delete(pdfRegionProof);return;}
      // The note whose place was chosen again takes over from the old one.
      const old=chosen.replaces&&proofOf(chosen.replaces);
      if(old)composer?.remove(old);
      resetSelection();scroller.focus({preventScroll:true,focusVisible:false});
      flash('Added to the Composer. Select more, then send them together.');
    };
    function issueProof(text,version,chosen){
      const proof=Object.freeze({});
      const {replaces,...place}=chosen;
      proofs.set(proof,{scope,version,text,chosen:place,key:draftKey,number:++noteNumber});
      return proof;
    }
    // ---- copying ----------------------------------------------------------
    async function copyText(){
      const text=quoted();if(!text)return;
      try{await root.navigator.clipboard.writeText(text);if(!disposed)flash('Copied.');}
      catch(_){if(!disposed)flash('The text could not be copied.');}
    }
    copy.onclick=()=>{void copyText();};
    // ---- searching --------------------------------------------------------
    // The words of each page, kept without its image. Pages are read one at a
    // time from the shown one onward, and the matches appear as they are found.
    const texts=new Map();
    let hits=[],hit=null,looking=0,typing=0;
    async function wordsOf(number){
      const view=pageViews.find(item=>item.number===number);
      if(view?.page)return view.page.lines;
      if(!texts.has(number))texts.set(number,(await fetchPage(number,request.signal)).lines);
      return texts.get(number);
    }
    function paintHits(){
      for(const view of pageViews)view.hits.replaceChildren();
      for(const item of hits){
        const view=pageViews.find(({number})=>number===item.page);
        for(const box of view?item.boxes:[]){
          const mark=el('div','conversation-pdf-region-hit');mark.toggleAttribute('data-current',item===hit);
          Object.assign(mark.style,{left:box[0]/100+'%',top:box[1]/100+'%',width:(box[2]-box[0])/100+'%',height:(box[3]-box[1])/100+'%'});
          view.hits.append(mark);
        }
      }
      previous.disabled=next.disabled=!hits.length;
    }
    function goToHit(item){
      hit=item;paintHits();
      const node=item&&pageViews.find(({number})=>number===item.page)?.hits.querySelector('[data-current]');
      if(!node)return;
      reader?.scrolled?.();
      const spot=node.getBoundingClientRect(),frame=scroller.getBoundingClientRect();
      if(spot.top<frame.top+50||spot.bottom>frame.bottom-60)scroller.scrollTop+=spot.top-frame.top-scroller.clientHeight/3;
      if(spot.left<frame.left||spot.right>frame.right)scroller.scrollLeft+=spot.left-frame.left-20;
    }
    async function lookFor(){
      const turn=++looking,words=query.value,all=pageViews.map(view=>view.number),begin=Math.max(0,all.indexOf(shown));
      hits=[];hit=null;paintHits();found.textContent='';
      if(!words.trim()||!all.length)return;
      let missed=0,failing=0,any=false;
      const tell=left=>{found.textContent=(hits.length?(hits.indexOf(hit)+1)+' / '+hits.length:left?'':any?'No matches':'No text to search')+
        (left?' …':missed?' · '+missed+(missed===1?' page':' pages')+' not read':'');};
      for(const [done,number] of [...all.slice(begin),...all.slice(0,begin)].entries()){
        let lines=null;
        try{lines=await wordsOf(number);failing=0;}catch(_){missed++;failing++;}
        if(turn!==looking||disposed)return;
        if(lines?.length){
          any=true;
          const more=findText(lines,words).map(boxes=>({page:number,boxes}));
          if(more.length){hits=[...hits,...more].sort((a,b)=>a.page-b.page);if(hit)paintHits();else goToHit(more[0]);}
        }
        // A changed file refuses every page.
        if(failing===3){missed+=all.length-done-1;break;}
        tell(done+1<all.length);
      }
      tell(false);
    }
    function step(by){
      if(!hits.length)return;
      goToHit(hits[(hits.indexOf(hit)+by+hits.length)%hits.length]);
      found.textContent=(hits.indexOf(hit)+1)+' / '+hits.length+found.textContent.replace(/^\d+ \/ \d+/u,'');
    }
    function openFinder(){finder.hidden=false;search.setAttribute('aria-pressed','true');query.focus({preventScroll:true});query.select();if(query.value&&!hits.length)void lookFor();}
    function closeFinder(){
      looking++;root.clearTimeout(typing);finder.hidden=true;search.setAttribute('aria-pressed','false');
      hits=[];hit=null;paintHits();found.textContent='';scroller.focus({preventScroll:true,focusVisible:false});
    }
    search.setAttribute('aria-pressed','false');search.onclick=()=>finder.hidden?openFinder():closeFinder();
    unfind.onclick=closeFinder;previous.onclick=()=>step(-1);next.onclick=()=>step(1);
    const typed=()=>{root.clearTimeout(typing);typing=root.setTimeout(()=>{if(!finder.hidden)void lookFor();},200);};
    query.addEventListener('input',event=>{if(!event.isComposing)typed();});
    query.addEventListener('compositionend',typed);
    finder.addEventListener('keydown',event=>{
      if(event.key==='Escape')event.stopPropagation();
      if(event.isComposing||event.keyCode===229)return;
      if(event.key==='Escape'){event.preventDefault();closeFinder();}
      else if(event.key==='Enter'&&event.target===query){event.preventDefault();step(event.shiftKey?-1:1);}
    });
    // Before the page's own keys: the form around the pages keeps theirs to itself.
    if(fill)doc.addEventListener('keydown',event=>{
      if(event.defaultPrevented||event.isComposing||event.altKey||event.shiftKey||event.metaKey===event.ctrlKey||
         section.hidden||!pageViews.length||!scope.current())return;
      const host=form.closest('.conversation-preview'),inside=Boolean(host?.contains(event.target)),key=event.key.toLowerCase();
      // Control+F and the keys of another open file stay theirs.
      if(key==='f'&&(inside||event.metaKey&&!event.target.closest?.('.conversation-preview'))){event.preventDefault();openFinder();}
      else if(key==='c'&&inside&&quoted()&&event.target!==query&&
        !(event.target===comment&&comment.selectionStart!==comment.selectionEnd)){event.preventDefault();void copyText();}
    },{capture:true,signal:layout.signal});
    // ---- thumbnails -------------------------------------------------------
    const thumbNear=new Set();let thumbLoading=false;
    const thumbWatch=fill&&observer?new root.IntersectionObserver(entries=>{
      for(const entry of entries)if(entry.isIntersecting)thumbNear.add(entry.target);else thumbNear.delete(entry.target);
      void loadThumbs();
    },{root:thumbs,rootMargin:'50% 0px'}):null;
    function drawThumb(button,page){
      const canvas=button.firstChild;
      if(canvas.dataset.drawn)return;
      canvas.dataset.drawn='true';
      root.createImageBitmap(page.blob).then(image=>{
        canvas.width=220;canvas.height=Math.round(220*image.height/image.width);canvas.style.aspectRatio=canvas.width+' / '+canvas.height;
        const pen=canvas.getContext('2d');pen.imageSmoothingQuality='high';
        pen.drawImage(image,0,0,canvas.width,canvas.height);image.close();
      }).catch(()=>{delete canvas.dataset.drawn;});
    }
    async function loadThumbs(){
      if(thumbLoading||thumbs.hidden)return;
      thumbLoading=true;
      try{
        for(;;){
          const button=[...thumbNear].find(item=>item.isConnected&&!item.firstChild.dataset.drawn&&!item.dataset.failed);
          if(!button||thumbs.hidden||!request||!scope.current())return;
          const number=Number(button.dataset.page),view=pageViews.find(item=>item.number===number);
          try{
            const page=view?.page??await fetchPage(number,request.signal);
            if(button.isConnected){texts.set(number,page.lines);drawThumb(button,page);}
          }catch(_){if(button.isConnected)button.dataset.failed='true';}
        }
      }finally{thumbLoading=false;}
    }
    function markThumb(){
      if(thumbs.hidden)return;
      // The browser's own view does not tell which page it is showing.
      for(const button of thumbs.children)button.toggleAttribute('aria-current',!section.hidden&&Number(button.dataset.page)===shown);
      const button=thumbs.querySelector('[aria-current]');if(!button)return;
      const top=button.offsetTop-thumbs.offsetTop,bottom=top+button.offsetHeight;
      if(top<thumbs.scrollTop)thumbs.scrollTop=top-8;
      else if(bottom>thumbs.scrollTop+thumbs.clientHeight)thumbs.scrollTop=bottom-thumbs.clientHeight+8;
    }
    function fillThumbs(){
      if(!thumbs.children.length)thumbs.replaceChildren();
      if(!thumbs.children.length)for(const view of pageViews){
        const button=el('button','conversation-pdf-region-thumb'),canvas=el('canvas',''),name=el('span','');
        button.type='button';button.dataset.page=String(view.number);button.setAttribute('aria-label','Go to page '+view.number);
        canvas.style.aspectRatio=view.node.style.aspectRatio;name.textContent=String(view.number);
        button.append(canvas,name);thumbs.append(button);
        button.onclick=()=>{
          if(section.hidden){going=view.number;move?.(view.number);return;}
          reader?.scrolled?.();goTo(view.number);
        };
        thumbWatch?.observe(button);
      }
      markThumb();void loadThumbs();
    }
    function showThumbs(open){
      const same=underWay();
      thumbs.hidden=!open;beside.toggleAttribute('data-pdf-thumbs',open);list.setAttribute('aria-pressed',String(open));
      if(open&&pageViews.length)fillThumbs();else if(open&&!same)showing=load();
      planPopup();
    }
    list.onclick=()=>showThumbs(thumbs.hidden);
    exit.onclick=()=>{dismiss();select.focus({preventScroll:true});};
    scroller.tabIndex=0;scroller.setAttribute('aria-label','PDF pages');
    // ---- reading aloud ----------------------------------------------------
    // A page's lines, fetched when the page is not on screen yet.
    async function lines(number){
      await showing;
      const view=pageViews.find(item=>item.number===number);
      if(!view||!request)return null;
      if(view.page)return view.page.lines;
      const turn=serial;
      if(!loading.has(number))loading.set(number,fetchPage(number,request.signal).then(page=>{
        if(turn!==serial)return null;
        showPage(view,page);return view.page.lines;
      }).catch(()=>null).finally(()=>loading.delete(number)));
      return loading.get(number);
    }
    // The yellow marker on the sentence being read. `follow` keeps it in sight.
    function mark(place,follow){
      spoken=place;
      for(const view of pageViews)view.voice.replaceChildren();
      const view=place&&pageViews.find(item=>item.number===place.page);
      if(!view)return;
      if(!view.page){void lines(place.page).then(found=>{if(found&&spoken===place)mark(place,follow);});return;}
      const boxes=speech.boxes(view.page.lines,place.spans);
      for(const box of boxes){
        const node=el('div','conversation-pdf-region-spoken');
        Object.assign(node.style,{left:box[0]/100+'%',top:box[1]/100+'%',width:(box[2]-box[0])/100+'%',height:(box[3]-box[1])/100+'%'});
        view.voice.append(node);
      }
      // The view stays put only while a note is being typed.
      if(follow&&boxes.length&&!section.hidden&&!drag&&!pending()&&doc.activeElement!==comment){
        const node=view.voice.firstChild.getBoundingClientRect(),last=view.voice.lastChild.getBoundingClientRect();
        const frame=scroller.getBoundingClientRect();
        if(node.top<frame.top+20||last.bottom>frame.bottom-20||node.left<frame.left||node.left>frame.right-20){
          scroller.scrollTop+=node.top-frame.top-scroller.clientHeight/3;
          if(node.left<frame.left||node.left>frame.right-20)scroller.scrollLeft+=node.left-frame.left-20;
        }
      }
    }
    // Scrolling by hand (never by the marker) stops following.
    for(const type of ['wheel','touchmove','keydown','pointerdown'])scroller.addEventListener(type,event=>{
      if(!reader||type==='pointerdown'&&event.target!==scroller||
         type==='keydown'&&!/^(Arrow|Page|Home|End| )/u.test(event.key))return;
      reader.scrolled?.();
    },{passive:true,signal:layout.signal});
    function setReader(value){
      reader=value;
      if(!reader){mark(null);read.hidden=true;}
      else if(!popup.hidden)read.hidden=!selected?.start;
    }
    // Reading aloud starts from selected text; a drawn area or no selection starts at the beginning.
    function getPdfSpeechSelectionState(authority){
      if(!fill||section.hidden||!pageViews.length)return null;
      if(selected?.kind!=='text')return {kind:'none',scope:authority};
      return {kind:'text',scope:authority,...selected.start};
    }
    // A hidden window stops loading but keeps the page, the zoom and an unfinished note.
    function pause(){if(!drag)return;const {lost}=drag;resetSelection();if(lost)reopen(lost);}
    function resume(){
      if(!pageViews.length)return;
      if(!section.hidden){loadNear();planPopup();}
      void loadThumbs();
    }
    // An Edit view counts as open for its file once its pages were asked for.
    const shared={sync,open:openMine,key:draftKey,current:()=>scope.current()};if(!fill)views.add(shared);
    paintKeys();
    return Object.freeze({dismiss,show,hide(){section.hidden=true;paintKeys();markThumb();},pause,resume,goTo,keepPlace,getPdfSpeechSelectionState,
      showThumbs,thumbsOpen:()=>!thumbs.hidden,
      lines,mark,setReader,pageCount:()=>pageViews.length,dispose(){
      disposed=true;views.delete(shared);layout.abort();if(placement)root.cancelAnimationFrame(placement);dismiss();
      for(const node of [section,select,tools,thumbs,float])node.remove();
    }});
  }
  const hasDraft=key=>drafts.has(key);
  // The file of a note that was put away unfinished, if there is one.
  const draftName=()=>[...drafts.values()].at(-1)?.[0].name;
  root.OrreryPdfRegionNote=Object.freeze({mount,hasDraft,draftName,documentToken,openFor,verifyForSend,syncNotes,openNote,showsPages,point,area,textPosition,joinText,findText,speech});
})(typeof window==='undefined'?globalThis:window);
