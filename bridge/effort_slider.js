/* Keep the catalog default separate from an explicit detent, even when they
   share a position. That distinction is required by some launch routes. */
window.EffortSlider={
  mount(host,{levels,value,fallback,onChange,onCommit,disabled=false,reason='',compact=false,unobserved=false}){
    host.replaceChildren();
    const choices=[...new Set((levels||[]).filter(v=>typeof v==='string'&&v))];
    if(!choices.length)return;
    const element=(tag,className)=>{
      const node=document.createElement(tag);
      node.className=className;
      return node;
    };
    const position=index=>choices.length===1?50:index/(choices.length-1)*100;
    let selected=choices.includes(value)?value:null;
    const defaultIndex=choices.indexOf(fallback);
    const control=element('div','effort-control'+(compact?' effort-compact':'')),track=element('div','effort-orbit');
    const input=element('input','effort-range'),output=element('span','effort-value');
    input.type='range';input.name='spawnEffort';input.min=0;input.max=choices.length-1;input.step=1;
    input.setAttribute('aria-label','Effort');
    output.setAttribute('aria-hidden','true');
    const reset=element('button','effort-reset');reset.type='button';
    reset.title='Use default effort';reset.setAttribute('aria-label',reset.title);
    reset.innerHTML='<svg class="spawn-icon" aria-hidden="true"><use href="#spawn-icon-reset"/></svg>';
    const ticks=choices.map((_,index)=>{
      const tick=element('span','effort-stop');
      tick.style.setProperty('--effort-pos',position(index)+'%');
      return tick;
    });
    const thumb=element('span','effort-thumb');
    track.append(element('span','effort-track'),element('span','effort-progress'),...ticks,thumb,output,input);
    control.append(track,reset);
    const compactWord=compact?element('span','effort-compact-word'):null;
    if(compactWord){control.append(compactWord);}
    host.append(control);
    function paint(){
      const unknown=selected===null&&unobserved;
      const selectedIndex=selected===null?defaultIndex:choices.indexOf(selected);
      input.value=selectedIndex<0?Math.floor(choices.length/2):selectedIndex;
      const index=unknown?-1:selectedIndex;
      input.setAttribute('aria-valuetext',unknown?'Not observed':selected===null?(fallback?'Default ('+fallback+')':'Default'):selected);
      output.textContent=input.getAttribute('aria-valuetext');
      if(compactWord)compactWord.textContent=unknown?'unknown':selected??'default';
      track.style.setProperty('--effort-pos',(index<0?50:position(index))+'%');
      track.style.setProperty('--effort-fill',(index<0?0:position(index))+'%');
      ticks.forEach((tick,i)=>tick.classList.toggle('on',i<=index));
      reset.disabled=disabled||(selected===null&&!unobserved);
    }
    function choose(){
      const next=choices[Number(input.value)];
      if(selected===next)return;
      selected=next;paint();onChange(selected);
      if(!matchMedia('(prefers-reduced-motion: reduce)').matches){
        const spring=getComputedStyle(host).getPropertyValue('--spawn-spring').trim();
        thumb.getAnimations().forEach(animation=>animation.cancel());
        thumb.animate([{scale:'1.25'},{scale:'1'}],{duration:380,easing:spring||'ease-out'});
      }
    }
    input.addEventListener('input',choose);
    input.addEventListener('change',()=>{
      if(control.hasAttribute('data-effort-cancelled'))return;
      if(onCommit)onCommit(selected);
    });
    // A model update must not replace the range under a held pointer; the
    // card keeps this marker until the native pointerup/cancel.
    const dragging=value=>control.toggleAttribute('data-effort-dragging',value);
    const release=()=>{
      dragging(false);
      document.removeEventListener('pointerup',release);
      document.removeEventListener('pointercancel',release);
    };
    // The native change event is silent when a gesture ends where it began,
    // which is how a person takes back a change that is still only reserved.
    let pressed=null;
    input.addEventListener('pointerdown',()=>{
      pressed=input.value;
      dragging(true);
      document.addEventListener('pointerup',release);
      document.addEventListener('pointercancel',release);
    });
    input.addEventListener('pointerup',()=>{
      release();
      if(control.hasAttribute('data-effort-cancelled'))return;
      const unchanged=pressed===input.value;pressed=null;
      if(selected===null){choose();if(onCommit)onCommit(selected);}
      else if(unchanged&&onCommit)onCommit(selected,true);
    });
    input.addEventListener('pointercancel',release);
    // A click or Enter on the current default detent changes the UI to an
    // explicit value without a native change event; commit that once.
    input.addEventListener('keydown',event=>{
      if(control.hasAttribute('data-effort-cancelled'))return;
      if(['Enter',' '].includes(event.key)&&!event.metaKey&&!event.ctrlKey){
        event.preventDefault();
        const repeat=selected!==null;choose();if(onCommit)onCommit(selected,repeat);
      }
    });
    reset.addEventListener('click',()=>{
      if(control.hasAttribute('data-effort-cancelled'))return;
      selected=null;unobserved=false;paint();onChange(null);if(onCommit)onCommit(null);
      input.focus({preventScroll:true});
    });
    function setValue(next,isUnobserved=false){selected=choices.includes(next)?next:null;unobserved=isUnobserved;paint();}
    function setDisabled(next,why){
      disabled=next===true;reason=typeof why==='string'?why:'';
      input.disabled=disabled;control.classList.toggle('is-disabled',disabled);
      control.title=reason;paint();
    }
    if(disabled)setDisabled(true,reason);
    paint();
    return {setValue,setDisabled,get value(){return selected;}};
  },
};
