/* The "Exit results" window after a bulk Exit: what became of each agent, and the reason when an
   Exit was not confirmed. Loaded after the window's markup and before the main script, which calls
   it; "Open terminal" uses currentAgentNamed, jumpToAgent, openRemoteAgentTab and showToast from there. */
function setBulkExitOutcome(action, outcome){
  if(!action)return;
  action.exitOutcome=outcome;
  if(action.exitResultLabel?.isConnected)action.exitResultLabel.textContent=outcome;
}
const BULK_EXIT_TARGET_CHANGED='The selected session changed. Choose it again.';
function sameBulkExitTarget(original,current){
  return Boolean(original&&current&&['name','session_action_revision','mail_instance_id','mail_agent_id',
    'history_session_id','created'].every(key=>(original[key]??null)===(current[key]??null)));
}
function showBulkExitResults(outcomes, accepted, failed){
  const dialog=document.getElementById('bulkExitResults');
  const list=document.getElementById('bulkExitResultsList');
  document.getElementById('bulkExitResultsSummary').textContent=
    `${accepted} accepted · ${failed} failed or not confirmed`;
  list.replaceChildren();
  for(const result of outcomes){
    const row=document.createElement('li');
    const head=document.createElement('div');head.className='bulk-exit-result-head';
    const name=document.createElement('strong');name.textContent=result.peer?result.label:OrreryDemo.mask(result.label);
    const status=document.createElement('span');
    status.textContent=result.error?'Exit not confirmed':
      result.peer?'Stopped':result.action?.exitOutcome||'Accepted · awaiting roster';
    if(result.action&&!result.error)result.action.exitResultLabel=status;
    head.append(name,status);row.append(head);
    if(result.error){
      const detail=document.createElement('p');detail.textContent=OrreryDemo.mask(result.error);row.append(detail);
      const open=document.createElement('button');open.type='button';open.textContent='Open terminal';
      open.addEventListener('click',event=>{
        if(!result.peer&&!sameBulkExitTarget(result.original,currentAgentNamed(result.label))){
          showToast(BULK_EXIT_TARGET_CHANGED,true);return;
        }
        dialog.close();
        if(result.peer)openRemoteAgentTab(result.peer,null,event);
        else jumpToAgent(result.label);
      });
      row.append(open);
    }
    list.append(row);
  }
  document.getElementById('rosterExitResultsBtn').hidden=false;
  if(!dialog.open)dialog.showModal();
}
document.getElementById('rosterExitResultsBtn').addEventListener('click',()=>{
  const dialog=document.getElementById('bulkExitResults');
  if(!dialog.open)dialog.showModal();
});
document.getElementById('bulkExitResults').addEventListener('keydown',event=>event.stopPropagation());
