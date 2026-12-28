// A `:has()` that tests `[hidden]` makes every `hidden` change anywhere restyle large subtrees
// (about 32 ms each in WebKit with a long conversation). Those rules test `[data-off]` instead,
// which is copied from `hidden` only onto the elements the rules name.
// A new element tested by `:has()` belongs in TARGETS.
(function(){
const TARGETS=`
 .oc-btn,.conversation-step-diff,.conversation-bottom,[data-input-image-marker],.conversation-find-list,.pin-restore,
 .conversation-preview,.conversation-preview-pdf,.conversation-preview-notice,.conversation-pdf-edit,
 .conversation-pdf-region-editor,.conversation-pdf-player,.conversation-pdf-player-follow,
 .conversation-panel,.conversation-notices,.conversation-toolbar,
 iframe,.miniorrery,#orrery,#spawnDiscardDraft,.spawn-name-copy,.backend-update,.roster-fold,.up-p,
 #voiceDock,#voiceSession,.prompt-visibility,#promptFiles`;
function sync(element){
  if(element.matches(TARGETS))element.toggleAttribute('data-off',element.hasAttribute('hidden'));
}
// The property is copied at once, so a layout read on the next line sees it. Attribute writes and
// inserted markup are copied by the observer, before the next paint.
const property=Object.getOwnPropertyDescriptor(HTMLElement.prototype,'hidden');
Object.defineProperty(HTMLElement.prototype,'hidden',{...property,set(value){property.set.call(this,value);sync(this);}});
new MutationObserver(records=>{
  for(const record of records){
    // `class` too: an element can start matching TARGETS after it was hidden.
    if(record.type==='attributes'){sync(record.target);continue;}
    for(const node of record.addedNodes){
      if(node.nodeType!==1)continue;
      // `data-off` too: `hidden` may have been removed while the node was outside the document.
      if(node.matches('[hidden],[data-off]'))sync(node);
      for(const element of node.querySelectorAll('[hidden],[data-off]'))sync(element);
    }
  }
}).observe(document.documentElement,{subtree:true,childList:true,attributes:true,attributeFilter:['hidden','class']});
})();
