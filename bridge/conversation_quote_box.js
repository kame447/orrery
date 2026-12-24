/* The one-line comment box beside a selected passage, as beside a selection on a PDF page, and the colour and
   number of each quoted passage: in the messages, and in the Markdown file open in the preview. The reply box
   (conversation_reply.js) owns the quotes. */
(function(root){
  'use strict';
  // Every open Reader shows the quotes made in its conversation.
  const quoteViews=new Set();let quoted=[],setQuoteComment=()=>false,changeQuote=()=>false;
  function sync(quotes,setComment,change){quoted=quotes;setQuoteComment=setComment;changeQuote=change;for(const view of quoteViews)view.sync();}
  const open=mark=>Boolean(mark)&&[...quoteViews].some(view=>view.open(mark));
  // An open box counts as text selected within node, and so does the one that this press takes away.
  const holds=(node,press)=>Boolean(press)&&press===leaving||[...quoteViews].some(view=>view.within(node));

  // Selecting ends when the button or the Shift key is let go. A finger moves the ends of a selection without
  // telling the page, so there it ends once they have rested.
  const readers=new Set();let pressing=false,finger=false,leaving=null,pickFrame=0,rested=0;
  function plan(){cancelAnimationFrame(pickFrame);pickFrame=requestAnimationFrame(()=>{for(const pick of readers)pick(finger);});}
  function leave(event){for(const view of quoteViews)view.leave(event);}
  document.addEventListener('pointerdown',event=>{
    pressing=event.button===0&&!event.ctrlKey;finger=event.pointerType==='touch';
    cancelAnimationFrame(pickFrame);clearTimeout(rested);
    leaving=holds(document)?event:null;leave(event);
  },true);
  document.addEventListener('pointerup',()=>{if(pressing&&!finger)plan();pressing=false;},true);
  document.addEventListener('keyup',event=>{if(event.key==='Shift')plan();},true);
  document.addEventListener('selectionchange',()=>{
    if(!finger||[...quoteViews].some(view=>view.typing()))return;
    leave(null);clearTimeout(rested);rested=setTimeout(plan,500);
  });

  // view() scrolls the passages of place(). row(mark) holds one of them, and its text is in texts(mark).
  function passageBox({panel,home,signal,ready,key,view,place,row,texts,same,save,reveal=()=>{},onFree=()=>{},onLost=()=>{}}){
    const listen=(target,type,handler,options)=>target?.addEventListener(type,handler,{signal,...options});
    const scrollNow=()=>view()||home;
    const quoteMarks=document.createElement('div');quoteMarks.className='conversation-pdf-region-marks conversation-quote-marks';
    const quoteBox=document.createElement('section'),quoteComment=document.createElement('textarea');
    quoteBox.className='conversation-pdf-region-editor';quoteBox.hidden=true;
    quoteBox.setAttribute('role','group');quoteBox.setAttribute('aria-label','Comment for the quote');
    quoteComment.className='conversation-reply-edit';quoteComment.rows=1;quoteComment.maxLength=4096;
    quoteComment.placeholder='Add a comment…';
    const [quoteCancel,quoteAdd]=[['conversation-pdf-region-cancel-note','close','Cancel'],
      ['conversation-pdf-region-add','send','Add quote']].map(([id,icon,label])=>{
      const button=document.createElement('button');button.type='button';button.className='cockpit-control conversation-action '+id;
      button.title=label;button.setAttribute('aria-label',label);button.innerHTML=root.OrreryIcons?.markup(icon)||label;return button;
    });
    quoteBox.append(quoteComment,quoteCancel,quoteAdd); // Both are in the page only while used.
    // draft: {mark, text, saved, written, at, selected, finger}; `written` is the comment as last saved.
    let quoteDraft=null,quoteFrame=0,quotePainted='';
    const quoteStaged=mark=>quoted.findIndex(note=>note.mark===mark);
    const quoteWritten=()=>Boolean(quoteDraft)&&quoteComment.value!==quoteDraft.written;
    const quotePending=()=>quoteWritten()&&quoteDraft.mark.key===key();
    // A written comment waits, by its conversation and file, while another one is shown.
    const waiting=new Map();
    function nameDraft(){
      quoteComment.setAttribute('aria-label','Comment on quote '+((quoteDraft.saved?quoteStaged(quoteDraft.mark):quoted.length)+1));
      const label=quoteDraft.saved?'Save comment':'Add quote';quoteAdd.title=label;quoteAdd.setAttribute('aria-label',label);
    }
    function turnDraft(){
      const now=key();
      if(quoteDraft&&quoteDraft.mark.key!==now){
        if(quoteWritten())waiting.set(quoteDraft.mark.key,{draft:quoteDraft,text:quoteComment.value});
        quoteDraft=null;
      }
      const kept=!quoteDraft&&waiting.get(now);if(!kept)return;
      waiting.delete(now);quoteDraft=kept.draft;quoteComment.value=kept.text;nameDraft();
    }
    // Rows are drawn again as the record grows, so a passage is kept as its message and its place in the text.
    function quotePassage(range,text,source){
      const before=document.createRange();before.selectNodeContents(text);before.setEnd(range.startContainer,range.startOffset);
      return {source,start:before.toString().length,raw:range.toString(),key:key()};
    }
    // The passage as one range for each piece of its text.
    function quoteParts(mark){
      for(const text of mark.raw&&view()?texts(mark):[]){
        const full=text.textContent,start=full.startsWith(mark.raw,mark.start)?mark.start:full.indexOf(mark.raw);
        if(start<0)continue;
        const parts=[],walk=document.createTreeWalker(text,NodeFilter.SHOW_TEXT),end=start+mark.raw.length;
        for(let node,at=0;at<end&&(node=walk.nextNode());at+=node.length){
          if(at+node.length<=start)continue;
          const range=document.createRange();
          range.setStart(node,Math.max(0,start-at));range.setEnd(node,Math.min(node.length,end-at));
          parts.push(range);
        }
        return parts;
      }
      return [];
    }
    const quoteRects=mark=>quoteParts(mark).flatMap(part=>[...part.getClientRects()].filter(rect=>rect.width>0));
    function selectAgain(mark){
      const parts=quoteParts(mark),selection=root.getSelection();if(!parts.length||!selection)return null;
      const range=parts[0],{endContainer,endOffset}=parts.at(-1);range.setEnd(endContainer,endOffset);
      selection.removeAllRanges();selection.addRange(range);return range;
    }
    // The number stands clear of the words: after the passage's first line, else above it, else in the margin nearby.
    // printed: where the words of each row are, looked up once for all of its marks.
    function quoteTagPlace({mark,rects},taken,printed){
      const first=rects[0],line=rects.filter(rect=>rect.top<first.bottom&&rect.bottom>first.top);
      const right=Math.max(...line.map(rect=>rect.right)),scroll=scrollNow(),holder=row(mark);
      if(!printed.has(holder)){
        const walk=document.createTreeWalker(holder,NodeFilter.SHOW_TEXT),range=document.createRange(),found=[];
        for(let node;(node=walk.nextNode());){
          if(!node.data.trim())continue;
          range.selectNodeContents(node);for(const rect of range.getClientRects())if(rect.width)found.push(rect);
        }
        printed.set(holder,found);
      }
      const words=[...taken,...printed.get(holder)].filter(rect=>rect.bottom>first.top-70&&rect.top<first.bottom+70);
      const size=22,middle=(first.top+first.bottom-size)/2,view=scroll.getBoundingClientRect(),edge=view.left+scroll.clientLeft+scroll.clientWidth-size-2;
      const margin=texts(mark)[0].getBoundingClientRect().right+2;
      let best=null;
      for(const [x,y] of [[right+2,middle],[right,first.top-size],...[0,-1,1,-2,2].map(step=>[margin,middle+step*size])]){
        const left=Math.min(x,edge),hidden=words.reduce((sum,rect)=>sum+
          Math.max(0,Math.min(left+size,rect.right)-Math.max(left,rect.left))*Math.max(0,Math.min(y+size,rect.bottom)-Math.max(y,rect.top)),0);
        if(!best||hidden<best.hidden-1)best={left,top:y,right:left+size,bottom:y+size,hidden};
      }
      return best;
    }
    function paintQuotes(){
      quoteFrame=0;turnDraft();
      const shown=!panel.hidden&&view(),scroll=scrollNow();
      const mine=shown?quoted.map((note,index)=>({mark:note.mark,number:index+1})).filter(({mark})=>mark?.key===key()):[];
      const draft=shown&&quoteDraft?.mark.key===key()?quoteDraft:null;
      if(draft&&!draft.saved)mine.push({mark:draft.mark,number:quoted.length+1,draft:true});
      const box=scroll.getBoundingClientRect(),x=scroll.scrollLeft-box.left-scroll.clientLeft,y=scroll.scrollTop-box.top-scroll.clientTop;
      const places=mine.map(item=>({...item,rects:quoteRects(item.mark)}));
      const drawn=JSON.stringify(places.map(({number,draft,rects})=>[number,draft,
        rects.map(rect=>[rect.left+x,rect.top+y,rect.width,rect.height].map(Math.round))]));
      if(drawn!==quotePainted){
        quotePainted=drawn;
        const focused=quoteMarks.contains(document.activeElement)?document.activeElement.textContent:'';
        const tags=[],printed=new Map();
        quoteMarks.replaceChildren(...places.flatMap(({mark,number,draft,rects})=>{
          if(!rects.length)return [];
          const parts=rects.map(rect=>{
            const part=document.createElement('div');part.className='conversation-pdf-region-highlight';
            Object.assign(part.style,{left:rect.left+x+'px',top:rect.top+y+'px',width:rect.width+'px',height:rect.height+'px'});
            return part;
          });
          const at=quoteTagPlace({mark,rects},tags,printed),tag=document.createElement(draft?'span':'button');tags.push(at);
          tag.className='conversation-pdf-region-tag';tag.textContent=String(number);
          Object.assign(tag.style,{left:at.left+x+'px',top:at.bottom+y+'px'}); // Its class lifts it by its height.
          if(!draft){tag.type='button';tag.setAttribute('aria-label','Open quote '+number);tag.onclick=()=>openQuoteBox(mark);}
          return [...parts,tag];
        }));
        if(!quoteMarks.firstChild)quoteMarks.remove();else if(quoteMarks.parentNode!==scroll)scroll.append(quoteMarks);
        if(focused)([...quoteMarks.querySelectorAll('button')].find(tag=>tag.textContent===focused)||scroll).focus({preventScroll:true});
      }
      placeQuoteBox(draft);
    }
    // Without this BODY has the focus, and terminal fitting may give the next key to the terminal.
    function leaveBox(){if(!panel.hidden&&quoteBox.contains(document.activeElement))scrollNow().focus({preventScroll:true});}
    // The box stays inside the messages while they scroll or are drawn again under it.
    function placeQuoteBox(draft){
      if(!draft){if(!quoteBox.hidden){leaveBox();quoteBox.hidden=true;quoteBox.remove();}return;}
      const scroll=scrollNow();
      if(quoteBox.hidden||quoteBox.previousSibling!==scroll){quoteBox.hidden=false;scroll.after(quoteBox);}
      const rects=quoteRects(draft.mark);
      if(rects.length)draft.at={left:rects[0].left,top:Math.min(...rects.map(rect=>rect.top)),bottom:Math.max(...rects.map(rect=>rect.bottom))};
      const view=scroll.getBoundingClientRect(),window=root.visualViewport,left=window?.offsetLeft??0,top=window?.offsetTop??0;
      const clip={left:Math.max(left,view.left)+4,top:Math.max(top,view.top)+4,
        right:Math.min(view.right,left+(window?.width??root.innerWidth))-4,bottom:Math.min(view.bottom,top+(window?.height??root.innerHeight))-4};
      quoteBox.style.width=Math.max(0,Math.min(340,clip.right-clip.left))+'px';
      quoteComment.style.height='auto';if(quoteComment.scrollHeight)quoteComment.style.height=quoteComment.scrollHeight+'px';
      const width=quoteBox.offsetWidth,height=quoteBox.offsetHeight,above=draft.at.top-height-28;
      const within=(value,low,high)=>Math.max(low,Math.min(value,high));
      quoteBox.style.left=within(draft.at.left,clip.left,clip.right-width)+'px';
      // A phone has its own Copy above a selection, and a handle just below it.
      const below=draft.at.bottom+(draft.finger?28:6);
      quoteBox.style.top=within(above>=clip.top&&!draft.finger?above:below,clip.top,clip.bottom-height)+'px';
    }
    const planQuotes=()=>{if(!quoteFrame&&(quoteDraft||waiting.size||quoted.length||quoteMarks.firstChild||!quoteBox.hidden))quoteFrame=requestAnimationFrame(paintQuotes);};
    function editQuote(draft,comment){
      quoteDraft=draft;quoteComment.value=draft.written=comment;nameDraft();
      cancelAnimationFrame(quoteFrame);paintQuotes();if(!draft.finger)quoteComment.focus({preventScroll:true});
    }
    function closeQuoteBox(){quoteDraft=null;cancelAnimationFrame(quoteFrame);paintQuotes();onFree();}
    function busyQuoteBox(){
      if(!quotePending())return false;
      root.showToast?.('Add or cancel this comment before making another.',true);quoteComment.focus({preventScroll:true});return true;
    }
    function openQuoteBox(mark,how){
      turnDraft();
      const index=quoteStaged(mark),scroll=view();
      if(index<0||!scroll||!ready()||mark.key!==key()||getComputedStyle(scroll).visibility!=='visible')return false;
      if(mark.lost&&scroll.getClientRects().length){
        // Its words are not in the file now: the comment waits in the box until another passage is selected.
        if(quoteDraft?.mark===mark){quoteComment.focus({preventScroll:true});return true;}
        if(busyQuoteBox())return true;
        const {left,top}=scroll.getBoundingClientRect();
        editQuote({mark,text:quoted[index].text,saved:true,at:{left:left+16,top:top+16,bottom:top+16}},quoted[index].comment||'');
        return true;
      }
      const rects=quoteRects(mark);if(!rects.length||!scroll.getClientRects().length)return false;
      if(quoteDraft?.mark===mark){quoteComment.focus({preventScroll:true});return true;}
      if(busyQuoteBox())return true;
      const area=scroll.getBoundingClientRect();
      if(!how&&(rects[0].top<area.top+80||rects[0].top>area.bottom-40)){ // A passage just selected is in view.
        reveal(()=>{scroll.scrollTop+=rects[0].top-area.top-scroll.clientHeight/3;});
      }
      editQuote({mark,text:quoted[index].text,saved:true,...how},quoted[index].comment||'');
      return true;
    }
    // The caret goes to the box, except under a finger: that would take the selection's handles away.
    function startQuote({source,text,range,holder},finger){
      turnDraft();
      if(quoteDraft?.mark.lost){
        const comment=quoteComment.value,{left,top,bottom}=range.getBoundingClientRect(),mark=quotePassage(range,holder,source);
        if(!finger)root.getSelection()?.removeAllRanges();
        editQuote({mark,text,replaces:quoteDraft.mark,at:{left,top,bottom},selected:true,finger},comment);
        quoteDraft.written='';return;
      }
      if(quotePending())return; // A written comment stays, and so does the selection.
      const mark=quotePassage(range,holder,source),how={selected:true,finger};
      const known=quoted.find(note=>note.mark?.key===mark.key&&note.text===text&&same(note.mark,mark));
      if(known&&openQuoteBox(known.mark,how))return;
      const {left,top,bottom}=range.getBoundingClientRect();
      if(!finger)root.getSelection()?.removeAllRanges();
      editQuote({mark,text,at:{left,top,bottom},...how},'');
    }
    // A press outside takes the box away if nothing was written. The right button on the passage, and a press
    // with Shift, get the selection back first.
    function leaveQuoteBox(event){
      if(!quoteDraft||quoteDraft.mark.lost||quoteWritten()||event&&(quoteBox.contains(event.target)||quoteMarks.contains(event.target)))return;
      const {mark,selected}=quoteDraft,menu=event&&(event.button!==0||event.ctrlKey);
      const again=selected&&(event?.shiftKey||menu&&quoteRects(mark).some(rect=>
        event.clientX>=rect.left&&event.clientX<=rect.right&&event.clientY>=rect.top&&event.clientY<=rect.bottom));
      closeQuoteBox();if(again)selectAgain(mark);
    }
    function saveQuote(){
      const draft=quoteDraft,comment=quoteComment.value;if(!draft||draft.mark.key!==key())return;
      if(draft.saved&&quoteStaged(draft.mark)<0)draft.saved=false; // Its quote was sent or removed while it waited.
      if(draft.saved){
        if(comment===draft.written||setQuoteComment(draft.mark,comment)===true){closeQuoteBox();document.getElementById('promptInput')?.focus({preventScroll:true});}
        return;
      }
      if(draft.replaces&&quoteStaged(draft.replaces)>=0){
        if(changeQuote(draft.replaces,{mark:draft.mark,text:draft.text,heading:draft.mark.source.heading,comment})){closeQuoteBox();document.getElementById('promptInput')?.focus({preventScroll:true});}
        return;
      }
      if(save(draft,comment))closeQuoteBox();
    }
    function syncQuoteBox(){
      turnDraft();tellLost();
      const draft=quoteDraft;
      if(draft?.saved&&quoteStaged(draft.mark)<0){
        // Sent or removed while it was being edited: only a newer text stays, as a new quote.
        if(quotePending())draft.saved=false;else{quoteDraft=null;onFree();}
      }
      planQuotes();
    }
    const quoteView={sync:syncQuoteBox,open:openQuoteBox,leave:leaveQuoteBox,typing:()=>quoteBox.contains(document.activeElement),
      within:node=>!panel.hidden&&!quoteBox.hidden&&node.contains(place())};
    quoteViews.add(quoteView);signal.addEventListener('abort',()=>{quoteViews.delete(quoteView);cancelAnimationFrame(quoteFrame);});
    // The marks move with the messages; the box, and marks in a table scrolled sideways, need placing again.
    listen(panel,'scroll',event=>{if(quoteDraft||event.target!==view())planQuotes();},{capture:true,passive:true});listen(root,'resize',planQuotes);
    listen(root.visualViewport,'resize',planQuotes);listen(root.visualViewport,'scroll',planQuotes);
    listen(quoteComment,'input',planQuotes);
    listen(quoteAdd,'click',saveQuote);
    listen(quoteCancel,'click',()=>{closeQuoteBox();scrollNow().focus({preventScroll:true});});
    // With no words selected in the comment, Copy takes the passage just as if it were still selected.
    const copies=()=>quoteDraft?.selected&&document.activeElement===quoteComment&&quoteComment.selectionStart===quoteComment.selectionEnd;
    listen(quoteBox,'beforecopy',event=>{if(copies())event.preventDefault();}); // WebKit asks whether anything can be copied.
    listen(quoteBox,'copy',event=>{
      const range=copies()&&selectAgain(quoteDraft.mark);if(!range)return;
      const copy=new ClipboardEvent('copy',{clipboardData:event.clipboardData,bubbles:true,cancelable:true});
      if(!range.startContainer.parentElement.dispatchEvent(copy))event.preventDefault();
      setTimeout(()=>{if(quoteDraft){quoteComment.blur();quoteComment.focus({preventScroll:true});}});
    });
    for(const type of ['pointerdown','mousedown','pointerup','click','keyup']){
      listen(quoteBox,type,event=>event.stopPropagation());listen(quoteMarks,type,event=>event.stopPropagation());
    }
    listen(quoteMarks,'keydown',event=>{if(event.key!=='Escape')event.stopPropagation();});
    listen(quoteBox,'keydown',event=>{
      if(!event.metaKey&&!event.ctrlKey)event.stopPropagation(); // The page keeps its own shortcuts.
      // The Enter and Escape that end a Japanese conversion belong to it.
      if(event.isComposing||event.keyCode===229)return;
      if(event.key==='Enter'&&event.target===quoteComment&&!event.shiftKey){event.preventDefault();saveQuote();}
      if(event.key==='Escape'){event.preventDefault();quoteCancel.click();}
    });
    // Tells the numbers of the quotes of this file whose place is not certain any more.
    let told='';
    function tellLost(anew){
      const lost=quoted.flatMap(({mark},index)=>mark?.lost&&mark.key===key()?[index+1]:[]);
      if(anew)told='';
      if(String(lost)!==told){told=String(lost);onLost(lost);}
    }
    // The file was saved again and is drawn anew; `was` is what it had before.
    function renewQuotes(was,heading){
      const changes=root.OrreryDocumentChanges,now=changes.print(place());
      for(const {mark,heading:before} of [...quoted]){
        if(mark?.key!==key()||mark.lost)continue;
        const found=changes.placeAgain(mark,was,now);
        Object.assign(mark,found||{lost:true,raw:''});
        const title=found&&heading(quoteParts(mark)[0]?.startContainer);
        if(found&&title!==before)changeQuote(mark,{heading:title});
      }
      tellLost();quotePainted='';planQuotes();
    }
    return {start:startQuote,plan:planQuotes,renew:renewQuotes,tell:()=>tellLost(true),busy:()=>{turnDraft();return Boolean(quoteDraft);},marks:()=>quoted.map(note=>note.mark).concat(quoteDraft?.mark||[]).filter(mark=>mark?.key===key()),
      // The messages or the file are about to change: only a written comment waits for them to come back.
      drop(){if(!quoteWritten())quoteDraft=null;quotePainted='';planQuotes();}};
  }

  function mount({panel,scroll,key,ready,message,row,quote,reveal}){
    const eventsEl=scroll.querySelector('.conversation-events'),closing=new AbortController();
    const shared={panel,home:scroll,signal:closing.signal,ready};
    const messages=passageBox({...shared,key,view:()=>scroll,place:()=>eventsEl,row:mark=>row(mark.source.id),
      texts:mark=>row(mark.source.id)?.querySelectorAll('.conversation-text')||[],same:(a,b)=>a.source.id===b.source.id,reveal,
      save:(draft,comment)=>quote(message(draft.mark.source.id)||draft.mark.source,draft.text,{comment,mark:draft.mark})});
    // file: {doc, view, path, add} of the Markdown file drawn in the preview.
    let file=null;
    const files=passageBox({...shared,key:()=>file&&JSON.stringify([key(),file.path]),view:()=>file?.view,place:()=>file?.doc,
      row:()=>file.doc,texts:()=>[file.doc],same:(a,b)=>a.start===b.start,onFree:()=>file?.free?.(),onLost:numbers=>file?.lost?.(numbers),
      save(draft,comment){
        if(!file.add({heading:draft.mark.source.heading,text:draft.text,comment,mark:draft.mark}))return false;
        document.getElementById('promptInput')?.focus({preventScroll:true});return true;
      }});
    const headingAt=(doc,start)=>start&&[...doc.querySelectorAll('.markdown-heading')].filter(item=>
      item.contains(start)||item.compareDocumentPosition(start)&Node.DOCUMENT_POSITION_FOLLOWING).at(-1)?.textContent.trim()||'';
    function pick(finger){
      const selected=root.getSelection();
      if(!selected||selected.isCollapsed||selected.rangeCount!==1||!ready())return;
      const range=selected.getRangeAt(0).cloneRange(),start=range.startContainer,element=start.nodeType===1?start:start.parentElement;
      const holder=file?.doc.contains(start)?file.doc:eventsEl.contains(start)&&element.closest('.conversation-text');
      const text=holder&&selected.toString().trim();if(!text)return;
      if(!holder.contains(range.endContainer)){
        // A triple click on the last paragraph ends in a later block, past labels that are not selected.
        const words=value=>value.replace(/\s+/g,'');
        if(!words(holder.innerText).endsWith(words(text)))return;
        range.setEnd(holder,holder.childNodes.length);
      }
      if(holder===file?.doc){
        files.start({source:{heading:headingAt(holder,start)},text,range,holder},finger);return;
      }
      const source=message(element.closest('.conversation-event')?.dataset.eventId);
      if(source&&text.length<=8192)messages.start({source,text,range,holder},finger);
    }
    readers.add(pick);
    // Text added to another row matters only once it moves the rest, which the size observer sees.
    const quoteRows=new MutationObserver(records=>{
      const marks=messages.marks();
      if(marks.length&&records.some(({target})=>{
        const changed=(target.nodeType===1?target:target.parentElement)?.closest('.conversation-event');
        return !changed||marks.some(mark=>mark.source.id===changed.dataset.eventId);
      }))messages.plan();
    }),quoteSize=new ResizeObserver(()=>{messages.plan();files.plan();});
    quoteRows.observe(eventsEl,{childList:true,subtree:true});quoteSize.observe(eventsEl);quoteSize.observe(scroll);
    return Object.freeze({drop:messages.drop,
      // The preview tells which Markdown file it draws; null for none. The file can be drawn anew: free() then
      // tells that no comment box is open on it.
      showFile(next){
        files.drop();if(file)quoteSize.unobserve(file.doc);file=next;if(file)quoteSize.observe(file.doc);
        if(!next)return null;
        files.tell();
        return {busy:files.busy,read:()=>root.OrreryDocumentChanges.print(next.doc),renewed:was=>files.renew(was,start=>headingAt(next.doc,start))};
      },
      dispose(){closing.abort();readers.delete(pick);quoteRows.disconnect();quoteSize.disconnect();}});
  }
  root.OrreryQuoteBox=Object.freeze({mount,sync,open,holds});
})(window);
