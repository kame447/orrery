/* The card owns its presentation. Delivery, drafts and terminal focus remain
   with the cockpit because they bind to a particular live pane. */
(function(root){
  'use strict';
  function mount({input,button,expandButton,resizeHandle,getDestination,submit,interrupt,onHeightSettled}){
    const host=input.closest('.promptbar'),screen=host.closest('.screen');
    const card=input.closest('.prompt-card');
    const arrow=button.querySelector('.prompt-arrow');
    const square=button.querySelector('.prompt-square');
    const reduced=root.matchMedia('(prefers-reduced-motion: reduce)');
    const field={value:32,target:32,velocity:0,stiffness:420,damping:34};
    const glyph={value:0,target:0,velocity:0,stiffness:520,damping:30};
    const springs=[field,glyph];
    let frame=0,last=0,stopping=false,width=0,hostHeight=0,resizing=false;
    let lastMeasureValue=null,lastMeasureWidth=-1;
    let measureFrame=0;
    let lastHeight='',lastOverflow='',lastArrow='',lastSquare='';
    const MIN_HEIGHT=32;
    let maxHeight=280,autoHeight=280,manualHeight=null,drag=null;
    const clampHeight=(value,limit=maxHeight)=>Math.max(MIN_HEIGHT,Math.min(limit,Math.round(value)));
    function updateBounds(){
      // Upstream's automatic cap is independent of the fork's manual expansion.
      const automatic=Math.max(MIN_HEIGHT,Math.min(280,Math.floor(root.innerHeight*35/100)));
      let next=automatic;
      if(expandButton){
        const height=screen.clientHeight;
        if(height){
          const viewport=root.innerWidth<=600&&root.visualViewport
            ?Math.min(height,root.visualViewport.height-94):height;
          const overhead=Math.max(76,Math.round(host.getBoundingClientRect().height-input.getBoundingClientRect().height));
          next=Math.max(MIN_HEIGHT,Math.floor(viewport-overhead-130));
        }
      }
      const auto=Math.min(automatic,next);
      if(next===maxHeight&&auto===autoHeight)return false;
      maxHeight=next;autoHeight=auto;
      lastMeasureValue=null;
      resizeHandle?.setAttribute('aria-valuemax',String(maxHeight));
      return true;
    }
    function syncControls(){
      if(!expandButton)return;
      const expanded=manualHeight!==null;
      const title=expanded?'Collapse message input':'Expand message input';
      expandButton.setAttribute('aria-expanded',String(expanded));
      expandButton.setAttribute('aria-label',title);
      expandButton.title=title;
      resizeHandle?.setAttribute('aria-valuenow',String(clampHeight(field.value)));
    }
    function setManualHeight(value,{immediate=false}={}){
      manualHeight=value===null?null:clampHeight(value);
      lastMeasureValue=null;
      syncControls();
      if(immediate&&manualHeight!==null){
        field.target=field.value=manualHeight;field.velocity=0;
        paint();trackHeight();
      }else requestMeasure();
    }
    const moving=()=>!document.hidden&&!reduced.matches;
    const unsettled=state=>Math.abs(state.value-state.target)>.04||Math.abs(state.velocity)>.06;
    function paint(){
      const h=clampHeight(field.value)+'px';
      if(h!==lastHeight){input.style.height=h;lastHeight=h;resizeHandle?.setAttribute('aria-valuenow',String(clampHeight(field.value)));}
      const ov=manualHeight!==null||field.target>=autoHeight?'auto':'hidden';
      if(ov!==lastOverflow){input.style.overflowY=ov;lastOverflow=ov;}
      const progress=Math.max(0,Math.min(1.15,glyph.value));
      const a=`rotate(${progress*90}deg) scale(${Math.max(0,1-progress)})`;
      if(a!==lastArrow){arrow.style.transform=a;lastArrow=a;}
      const s=`scale(${progress})`;
      if(s!==lastSquare){square.style.transform=s;lastSquare=s;}
    }
    function trackHeight(){
      const active=drag!==null||moving()&&unsettled(field);
      if(active===resizing)return;
      resizing=active;
      if(!active)onHeightSettled();
    }
    function snap(){
      for(const state of springs){state.value=state.target;state.velocity=0;}
      paint();trackHeight();
    }
    function tick(now){
      const elapsed=last?(now-last)/1000:1/60;
      last=now;
      const step=root.OrreryConversationMotion?.stepSpring||root.OrreryPromptSpring.step;
      for(const state of springs)step(state,state.target,state.stiffness,state.damping,elapsed);
      if(springs.some(unsettled)){paint();trackHeight();frame=requestAnimationFrame(tick);}
      else{frame=0;snap();}
    }
    function animate(){
      if(!moving()){
        cancelAnimationFrame(frame);frame=0;snap();
      }else{
        trackHeight();
        if(!frame&&springs.some(unsettled)){last=0;frame=requestAnimationFrame(tick);}
      }
    }
    function requestMeasure(){
      if(!measureFrame)measureFrame=requestAnimationFrame(measureHeight);
    }
    function measureHeight(){
      measureFrame=0;
      const value=input.value;
      updateBounds();
      if(value===lastMeasureValue&&width===lastMeasureWidth)return;
      lastMeasureValue=value;
      lastMeasureWidth=width;
      if(manualHeight!==null){
        field.target=clampHeight(manualHeight);
        paint();animate();return;
      }
      const atMinimum=field.target===MIN_HEIGHT&&lastHeight==='32px';
      let height;
      if(atMinimum){
        // Hidden overflow keeps the usable width the same as at 0px.
        height=input.scrollHeight;
        if(height<=MIN_HEIGHT)return;
      }else if(field.target===autoHeight&&lastHeight===autoHeight+'px'&&input.scrollHeight>autoHeight)return;
      const scroll=input.scrollTop;
      if(!atMinimum){
        input.style.height='0px';
        lastHeight='0px';
        height=input.scrollHeight;
      }
      field.target=clampHeight(height,autoHeight);
      paint();
      input.scrollTop=scroll;
      animate();
    }
    function refresh(){
      const {label,working,sendTitle,hasFiles=false,hasDocumentNotes=false,explicit=false,pending=false,count=0,continuing=false}=getDestination();
      const drafted=Boolean(input.value.trim())||hasFiles||hasDocumentNotes||continuing;
      stopping=Boolean(working&&!drafted&&!explicit&&!pending);
      const placeholder=continuing?'Continue':label?`Message ${label}`:'Write a message';
      if(input.placeholder!==placeholder)input.placeholder=placeholder;
      const title=stopping?'Stop agent (Esc)':count>1?`Send to ${count} agents`:sendTitle||'Send message';
      // The tooltip parks the native title in data-tip while the pointer is over Send.
      if((button.dataset?.tip||button.title)!==title){
        if(button.hasAttribute('aria-describedby'))root.OrreryTooltip?.hide();
        if(button.hasAttribute('data-tip'))button.removeAttribute('data-tip');
        button.title=title;button.setAttribute('aria-label',title);
      }
      const disabled=pending||!stopping&&!drafted;
      if(button.disabled!==disabled)button.disabled=disabled;
      if(button.hasAttribute('data-ready')!==!disabled)button.toggleAttribute('data-ready',!disabled);
      if(button.hasAttribute('data-draft')!==drafted)button.toggleAttribute('data-draft',drafted);
      glyph.target=stopping?1:0;
      if(input.value!==lastMeasureValue||width!==lastMeasureWidth){
        // A burst of edits needs only one height measurement on the next frame.
        requestMeasure();
      }else{
        paint();
      }
      animate();
    }
    button.addEventListener('click',()=>stopping?interrupt():submit());
    if(expandButton){
      // One textarea, one draft. Resizing does not dispatch input, replace the
      // DOM node, change the caret, or run any delivery code.
      expandButton.addEventListener('mousedown',event=>{
        if(document.activeElement===input)event.preventDefault();
      });
      expandButton.addEventListener('click',()=>{
        updateBounds();
        setManualHeight(manualHeight===null
          ?Math.min(maxHeight,Math.max(autoHeight,screen.clientHeight*.66)):null);
      });
      resizeHandle?.addEventListener('pointerdown',event=>{
        if(drag||event.button!==0)return;
        event.preventDefault();updateBounds();
        drag={id:event.pointerId,y:event.clientY,height:input.getBoundingClientRect().height};
        // The handle moves as the editor grows. Listen at document level
        // for the captured pointer, including WebViews that lose capture.
        document.addEventListener('pointermove',moveDrag,true);
        document.addEventListener('pointerup',endDrag,true);
        document.addEventListener('pointercancel',endDrag,true);
        root.addEventListener('blur',cancelDrag);
        try{resizeHandle.setPointerCapture(event.pointerId);}catch(_){}
        host.setAttribute('data-resizing','');
        trackHeight();
      });
      function moveDrag(event){
        if(!drag||drag.id!==event.pointerId)return;
        setManualHeight(drag.height+drag.y-event.clientY,{immediate:true});
      }
      function cancelDrag(){
        if(!drag)return;
        const id=drag.id;
        drag=null;host.removeAttribute('data-resizing');
        document.removeEventListener('pointermove',moveDrag,true);
        document.removeEventListener('pointerup',endDrag,true);
        document.removeEventListener('pointercancel',endDrag,true);
        root.removeEventListener('blur',cancelDrag);
        try{if(resizeHandle.hasPointerCapture(id))resizeHandle.releasePointerCapture(id);}catch(_){}
        trackHeight();
      }
      function endDrag(event){
        if(drag&&drag.id===event.pointerId)cancelDrag();
      }
      resizeHandle?.addEventListener('keydown',event=>{
        if(!['ArrowUp','ArrowDown','Home','End'].includes(event.key))return;
        event.preventDefault();updateBounds();
        const current=input.getBoundingClientRect().height;
        setManualHeight(event.key==='Home'?MIN_HEIGHT:event.key==='End'?maxHeight:
          current+(event.key==='ArrowUp'?28:-28));
      });
      updateBounds();syncControls();
      root.visualViewport?.addEventListener('resize',()=>{
        if(updateBounds())requestMeasure();
      });
    }
    root.addEventListener('resize',()=>{if(updateBounds())requestMeasure();});
    reduced.addEventListener('change',animate);
    document.addEventListener('visibilitychange',animate);
    const observer=new ResizeObserver(()=>{
      const height=Math.ceil(host.getBoundingClientRect().height);
      const next=card.clientWidth;
      if(height&&height!==hostHeight){
        hostHeight=height;
        screen.style.setProperty('--prompt-height',height+'px');
        if(!resizing)onHeightSettled();
      }
      const changed=updateBounds();
      if(next!==width||changed){width=next;refresh();}
    });
    observer.observe(host,{box:"border-box"});
    if(expandButton)observer.observe(screen,{box:"border-box"});
    refresh();snap();
    return {refresh,requestMeasure,get resizing(){return resizing;}};
  }
  root.OrreryPromptComposer=Object.freeze({mount});
})(window);
