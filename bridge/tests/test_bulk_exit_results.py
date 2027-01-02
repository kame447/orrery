"""Bulk Exit in the real cockpit, with a disposable roster and synthetic answers."""
from tests.test_roster_bulk_reboot import roster  # noqa: F401


def press(js, element):
    x, y = js(f"""(()=>{{
      const node={element};node.scrollIntoView({{block:'nearest'}});
      const r=node.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2;
      if(!node.contains(document.elementFromPoint(x,y)))throw Error('Control covered: '+node.outerHTML.slice(0,120));
      return [x,y];
    }})()""")
    for kind in ('mousePressed', 'mouseReleased'):
        js.client.call('Input.dispatchMouseEvent', type=kind, x=x, y=y, button='left', clickCount=1)


def select(js, *names):
    for name in names:
        press(js, f"tiles.get('{name}')")
    press(js, 'rosterBulkExit')
    press(js, 'rosterBulkExit')


def test_all_accepted_needs_no_list(roster):
    js, wait, _ = roster
    select(js, 'CopperFixture', 'IndigoFixture')
    wait("!rosterSelectMode&&pendingAgentExits.size===2")
    assert js("!bulkExitResults.open&&rosterExitResultsBtn.hidden")


def test_refused_shell_still_opens_after_select_closes(roster):
    js, wait, state = roster
    state['failures'][('/api/exit', 'QuartzFixture')] = 'Close the remaining shell from its terminal.'
    select(js, 'QuartzFixture')
    wait("bulkExitResults.open&&!currentAgentNamed('QuartzFixture')")
    js("window.opened=[];jumpToAgent=name=>opened.push(name)")
    press(js, "bulkExitResultsList.querySelector('button')")
    wait("opened.length===1||toastEl.textContent.includes('session changed')")
    assert js("opened") == ['QuartzFixture']
    assert state['reads'].count('QuartzFixture') == 1
    state['finished_shell_present'] = False
    press(js, 'rosterExitResultsBtn')
    press(js, "bulkExitResultsList.querySelector('button')")
    wait("toastEl.textContent.includes('session changed')")
    assert js("opened") == ['QuartzFixture']


def test_history_binding_while_waiting_does_not_skip_fourth_exit(roster):
    js, wait, state = roster
    js("""
      const sendExit=window.fetch;
      window.fetch=async(url,opts)=>{
        if(url==='/api/exit'&&JSON.parse(opts.body).session!=='AmberFixture')
          await new Promise(resolve=>releases.push(resolve));
        return sendExit(url,opts);
      };
      window.releases=[];
    """)
    select(js, 'CopperFixture', 'IndigoFixture', 'OpalFixture', 'AmberFixture')
    wait("releases.length===3")
    js("currentAgentNamed('AmberFixture').history_session_id='new';releases.forEach(done=>done())")
    wait("!rosterSelectMode")
    assert len([1 for path, _ in state['trace'] if path == '/api/exit']) == 4


def test_bulk_exit_does_not_request_a_replacement_session_during_backend_wait(roster):
    js, wait, _ = roster
    js("""
      const originalLookup=currentAgentNamed;
      window.selectedExitRow={...originalLookup('CopperFixture'),
        session_action_revision:'a'.repeat(64),mail_agent_id:17,
        mail_instance_id:'3f2b8c1a-9d4e-4b7a-8c5f-2a6d9e0b1c7d'};
      currentAgentNamed=name=>name==='CopperFixture'?window.selectedExitRow:originalLookup(name);
      beginBackendOperation=()=>new Promise(resolve=>{window.allowBulkExit=()=>resolve(()=>{});});
      window.exitRequests=[];
      const fallbackExitFetch=window.fetch;
      window.fetch=(url,options)=>{
        if(url!=='/api/exit')return fallbackExitFetch(url,options);
        exitRequests.push(JSON.parse(options.body));
        return Promise.resolve(Response.json({ok:false,error:'Mock refusal'}, {status:409}));
      };
      tiles.get('CopperFixture').click();rosterBulkExit.click();rosterBulkExit.click();
    """)
    wait("typeof allowBulkExit==='function'")
    js("""
      window.selectedExitRow={...window.selectedExitRow,
        session_action_revision:'b'.repeat(64),mail_agent_id:18};
      allowBulkExit();
    """)
    wait("document.getElementById('bulkExitResults').open")
    assert js("exitRequests") == []
    assert js("pendingAgentExits.size") == 0
    assert js("document.querySelector('#bulkExitResultsList li .bulk-exit-result-head span').textContent") == 'Exit not confirmed'
    assert 'The selected session changed' in js("document.querySelector('#bulkExitResultsList li p').textContent")


def test_queued_exit_skips_the_replacement_and_continues_in_order(roster):
    js, wait, _ = roster
    js("""
      window.sent=[];window.releases=[];
      postBulkAgentAction=async(action,body)=>{
        sent.push(body.session);
        if(sent.length<=3)await new Promise(resolve=>releases.push(resolve));
        return {ok:true};
      };
    """)
    first = ['CopperFixture', 'OpalFixture', 'AmberFixture']
    select(js, *first, 'IndigoFixture', 'QuartzFixture')
    wait("releases.length===3")
    js("""
      const next=currentAgentNamed('IndigoFixture');
      next.created++;next.exit_after_turn=true;
      releases.forEach(done=>done());
    """)
    wait("!bulkActionBusy")
    assert js("sent") == first + ['QuartzFixture']
    assert js("!pendingAgentExits.has('IndigoFixture')&&currentAgentNamed('IndigoFixture').exit_after_turn")
    assert js("bulkExitResults.open&&bulkExitResultsSummary.textContent") == '4 accepted · 1 failed or not confirmed'
    assert js("bulkExitResultsList.children[3].querySelector('p').textContent") == 'The selected session changed. Choose it again.'


def test_bulk_exit_remote_mixed_outcomes_open_the_refused_peer(roster):
    js, wait, _ = roster
    js("""
      window.peers=['node-a','node-b','node-c'].map(machine_slug=>({
        name:'Fixture',isLocal:false,running:true,machine_slug,party_key:'v1:'+machine_slug+':2'}));
      peerRosterAgent=key=>peers.find(p=>p.party_key===key);
      for(const p of peers)bulkSelectedPeers.set(p.party_key,p);
      window.posts=[];window.opened=[];
      acquireRemoteTerminalSession=async()=>({mode:'mobile_input',epoch:'e'.repeat(32)});
      postPeerSession=async(machine,{action,ticket})=>{
        posts.push([machine,action]);
        if(action==='view')return {can_exit:true,ticket:machine,exit_after_turn:'available'};
        if(action!=='exit'||ticket!==machine)throw Error('Unexpected fixture action');
        if(machine==='node-c')return {ok:true,result:'booked',stopped:false};
        if(machine==='node-a')return {ok:true,result:'exited',stopped:true};
        throw Object.assign(Error('Approval is waiting.'),{status:200});
      };
      openRemoteAgentTab=peer=>opened.push(peer.party_key);
      updateRosterBulkUI();rosterBulkExit.click();
    """)
    assert js("posts") == []
    js("rosterBulkExit.click()")
    wait("bulkExitResults.open")
    assert js("posts") == [[machine, action] for machine in ('node-a', 'node-b', 'node-c') for action in ('view', 'exit')]
    assert js("[...bulkExitResultsList.children].map(row=>[...row.querySelectorAll('strong,span,p,button')].map(e=>e.textContent))") == [
        ['Fixture@node-a', 'Stopped'],
        ['Fixture@node-b', 'Exit not confirmed', 'Approval is waiting.', 'Open terminal'],
        ['Fixture@node-c', 'Closes when the work is done'],
    ]
    press(js, "bulkExitResults.querySelector('form button')")
    press(js, 'rosterExitResultsBtn')
    press(js, "bulkExitResultsList.querySelector('button')")
    assert js("opened") == ['v1:node-b:2']


def test_bulk_exit_reports_unsent_and_unconfirmed_without_repeating_peer_request(roster):
    js, wait, _ = roster
    js("""
      window.peers=['node-view','node-before','node-peer','node-lost','node-refused',
        'node-bad-view','node-bad-exit','node-missing-result','node-bad-offer','node-bad-refusal',
        'node-bad-booked','node-bad-interrupted','node-legacy-stop','node-legacy-booked',
        'node-legacy-interrupted','node-preflight','node-targets','node-config-missing','node-peer-missing',
        'node-legacy-capability','node-private-404','node-disabled','node-check-denied','node-mail-only','node-view-denied'].map(machine_slug=>({
        name:'Fixture',isLocal:false,running:true,machine_slug,party_key:'v1:'+machine_slug+':2'}));
      peerRosterAgent=key=>peers.find(p=>p.party_key===key);
      for(const p of peers)bulkSelectedPeers.set(p.party_key,p);
      window.posts=[];window.preflightRequests=[];window.targetPreflightRequests=[];window.capabilityChecks=[];
      const capabilityCases={
        'node-config-missing':[404,{error:'peer_mail_unconfigured'}],
        'node-peer-missing':[404,{error:'unknown_peer'}],
        'node-legacy-capability':[404,{error:'not_found'}],
        'node-private-404':[404,{error:'synthetic-private-marker'}],
        'node-disabled':[200,{contract:'orrery-mobile-pane-v1',enabled:false}],
        'node-check-denied':[403,{error:'input_request_denied'}],
        'node-mail-only':[403,{error:'mail_only',reason:'synthetic-private-marker'}],
      };
      const heldTarget=peers.find(p=>p.machine_slug==='node-targets');
      Object.assign(heldTarget,{peer_id:'node-targets',synthetic:false,presence_observed:true,directory_stale:false,
        mail_instance_id:'a'.repeat(32),mail_agent_id:2,session_action_revision:'a'.repeat(64),created:12});
      window.targetReservationKey=remoteTabKeyOf(heldTarget);
      rememberPeerExitOffer(targetReservationKey,heldTarget,heldTarget,'e'.repeat(32),true,'working');
      window.targetReservation=peerExits.get(targetReservationKey);
      window.targetReservationBefore=JSON.stringify(targetReservation);
      const originalAcquire=acquireRemoteTerminalSession;
      acquireRemoteTerminalSession=async(tab,...args)=>(['node-preflight','node-targets'].includes(tab.machine)
        ||Object.prototype.hasOwnProperty.call(capabilityCases,tab.machine))
        ?originalAcquire(tab,...args):{mode:'mobile_input',epoch:'e'.repeat(32)};
      const originalFetch=window.fetch;
      window.fetch=async(url,opts)=>{
        const prefix='/telemetry/peer-relay/',suffix='/view/terminal/session',target=String(url);
        for(const [machine,[status,value]] of Object.entries(capabilityCases)){
          const path=prefix+machine+'/view/terminal';
          if(target!==path&&!target.startsWith(path+'/'))continue;
          const method=opts?.method||'GET';
          capabilityChecks.push([machine,method,target.slice(path.length),opts?.body?JSON.parse(opts.body):null]);
          if(target!==path||method!=='GET')throw Error('Unexpected capability request');
          return Response.json(value,{status});
        }
        const unavailable=prefix+'node-targets/view/terminal';
        if(target===unavailable||target.startsWith(unavailable+'/')){
          const tail=target.slice(unavailable.length),method=opts?.method||'GET';
          targetPreflightRequests.push([method,tail,opts?.body?JSON.parse(opts.body):null]);
          const base={contract:'orrery-mobile-pane-v1',epoch:'e'.repeat(32)};
          if(tail===''&&method==='GET')return Response.json({...base,api:31,enabled:true,
            supported:'legacy-managed-pane',ack:'tmux-command-accepted',session_controls:true});
          if(tail==='/targets'&&method==='POST')return Response.json({error:'input_unavailable',state:'unavailable'},{status:503});
          throw Error('Unexpected unavailable target request');
        }
        const preflight=prefix+'node-preflight/view/terminal';
        if(target===preflight||target.startsWith(preflight+'/')){
          const tail=target.slice(preflight.length),method=opts?.method||'GET';
          preflightRequests.push([method,tail,opts?.body?JSON.parse(opts.body):null]);
          const base={contract:'orrery-mobile-pane-v1',epoch:'e'.repeat(32)};
          if(tail===''&&method==='GET')return Response.json({...base,api:31,enabled:true,
            supported:'legacy-managed-pane',ack:'tmux-command-accepted',session_controls:true});
          if(tail==='/targets'&&method==='POST')return Response.json({...base,truncated:false,
            targets:[{name:'Fixture',pane_label:'Fixture pane',choice:'b'.repeat(64)}]});
          if(tail==='/preview'&&method==='POST')return Response.json({error:'input_unavailable',state:'unavailable'},{status:503});
          throw Error('Unexpected preflight request');
        }
        if(!target.startsWith(prefix)||!target.endsWith(suffix))return originalFetch(url,opts);
        const machine=target.slice(prefix.length,-suffix.length),body=JSON.parse(opts.body);
        const modern=['node-bad-refusal','node-bad-booked','node-bad-interrupted'].includes(machine);
        posts.push([machine,body.action]);
        const base={contract:'orrery-mobile-pane-v1',epoch:body.epoch};
        const failure=code=>Response.json({error:'input_unavailable',state:'unavailable',session_failure:code},{status:503});
        const invalid=()=>new Response('{',{status:200,headers:{'Content-Type':'application/json'}});
        if(body.action==='view'){
          if(machine==='node-view')return failure('response_timeout');
          if(machine==='node-view-denied')return Response.json({error:'input_request_denied'},{status:403});
          if(machine==='node-bad-view')return invalid();
          return Response.json({...base,ok:true,ticket:'a'.repeat(32),can_exit:true,managed_launch:true,
            ...(machine==='node-bad-offer'?{exit_after_turn:'synthetic-private-marker'}:
              modern?{exit_after_turn:'available'}:{}),
            controls:Object.fromEntries(['computer_use','browser_use'].map(key=>[key,
              {value:'off',action:null,reason:'',observation:'',options:[],unavailable:{}}]))});
        }
        if(body.action!=='exit'||body.ticket!=='a'.repeat(32))throw Error('Unexpected fixture action');
        if((modern?body.after_turn!==true:'after_turn' in body)||'stop_now' in body)
          throw Error('Unexpected fixture after-turn control');
        if(machine==='node-before')return failure('not_sent_epoch_changed');
        if(machine==='node-peer')return Response.json({error:'session_not_sent'},{status:502});
        if(machine==='node-lost')return Response.json({error:'input_unavailable',state:'unavailable',
          session_failure:'synthetic-private-marker',stop_now:'waiting'},{status:503});
        if(machine==='node-bad-exit')return invalid();
        if(machine==='node-missing-result')return Response.json({...base,ok:true,stopped:true});
        if(machine==='node-bad-refusal')return Response.json({...base,ok:false,error:'Approval is waiting.',stop_now:true});
        if(machine==='node-bad-booked')return Response.json({...base,ok:true,result:'booked',stopped:false,stop_now:'synthetic-private-marker'});
        if(machine==='node-bad-interrupted')return Response.json({...base,ok:true,result:'exited',stopped:true,interrupted:{}});
        if(machine==='node-legacy-stop')return Response.json({...base,ok:false,error:'Approval is waiting.',stop_now:'waiting'});
        if(machine==='node-legacy-booked')return Response.json({...base,ok:true,result:'booked',stopped:false});
        if(machine==='node-legacy-interrupted')return Response.json({...base,ok:true,result:'exited',stopped:true,interrupted:'waiting'});
        return Response.json({...base,ok:false,error:'Approval is waiting.',stopped:false});
      };
      updateRosterBulkUI();rosterBulkExit.click();
      window.targetConfirmLabel=rosterBulkExitLabel.textContent;
      rosterBulkExit.click();
    """)
    wait("bulkExitResults.open&&!bulkActionBusy")
    assert sorted(js("posts")) == sorted([['node-view','view'], ['node-before','view'], ['node-before','exit'],
        ['node-peer','view'], ['node-peer','exit'], ['node-lost','view'], ['node-lost','exit'],
        ['node-refused','view'], ['node-refused','exit'], ['node-bad-view','view'],
        ['node-bad-exit','view'], ['node-bad-exit','exit'], ['node-missing-result','view'], ['node-missing-result','exit'],
        ['node-bad-offer','view'], ['node-bad-refusal','view'], ['node-bad-refusal','exit'],
        ['node-bad-booked','view'], ['node-bad-booked','exit'], ['node-bad-interrupted','view'], ['node-bad-interrupted','exit'],
        ['node-legacy-stop','view'], ['node-legacy-stop','exit'], ['node-legacy-booked','view'], ['node-legacy-booked','exit'],
        ['node-legacy-interrupted','view'], ['node-legacy-interrupted','exit'], ['node-view-denied','view']])
    assert js("preflightRequests") == [
        ['GET', '', None], ['POST', '/targets', {'epoch': 'e' * 32, 'name': 'Fixture'}],
        ['POST', '/preview', {'epoch': 'e' * 32, 'choice': 'b' * 64}],
    ]
    assert js("targetPreflightRequests") == [
        ['GET', '', None], ['POST', '/targets', {'epoch': 'e' * 32, 'name': 'Fixture'}],
    ]
    assert js("capabilityChecks") == [[machine, 'GET', '', None] for machine in (
        'node-config-missing', 'node-peer-missing', 'node-legacy-capability',
        'node-private-404', 'node-disabled', 'node-check-denied', 'node-mail-only')]
    assert js("targetConfirmLabel") == 'Confirm Exit 25 · 1 stop now'
    assert js("targetReservationKey") == 'Fixture@node-targets'
    assert js("peerExits.get(targetReservationKey)===targetReservation&&JSON.stringify(targetReservation)===targetReservationBefore")
    assert js("document.getElementById('bulkExitResultsSummary').textContent") == '0 accepted · 25 failed or not confirmed'
    assert js("[...bulkExitResultsList.querySelectorAll('p')].map(e=>e.textContent)") == [
        'Exit not sent: The remote adapter reply timed out. Check the remote terminal.',
        'Exit not sent: The remote session changed before sending. Check the remote terminal.',
        'Exit not sent: The peer relay could not connect. Check the remote terminal.',
        'Exit not confirmed: The remote reply could not be confirmed. Check the remote terminal.',
        'Approval is waiting.',
        'Exit not sent: The remote adapter reply was invalid. Check the remote terminal.',
        'Exit not confirmed: The remote adapter reply was invalid. Check the remote terminal.',
        'Exit not confirmed: The remote adapter reply was invalid. Check the remote terminal.',
        'Exit not sent: The remote adapter reply was invalid. Check the remote terminal.',
        'Exit not confirmed: The remote adapter reply was invalid. Check the remote terminal.',
        'Exit not confirmed: The remote adapter reply was invalid. Check the remote terminal.',
        'Exit not confirmed: The remote adapter reply was invalid. Check the remote terminal.',
        'Exit not confirmed: The remote adapter reply was invalid. Check the remote terminal.',
        'Exit not confirmed: The remote adapter reply was invalid. Check the remote terminal.',
        'Exit not confirmed: The remote adapter reply was invalid. Check the remote terminal.',
        'Exit not sent: The remote session could not be checked. Check the remote terminal.',
        'Exit not sent: The remote session could not be checked. Check the remote terminal.',
        'Exit not sent: The peer relay configuration is unavailable. Check the remote terminal.',
        'Exit not sent: The peer is not registered on this relay. Check the remote terminal.',
        'This peer does not expose session controls',
        'This peer does not expose session controls',
        'Exit not sent: Remote terminal input is disabled. Check the remote terminal.',
        'Exit not sent: The relay denied the terminal check. Check the remote terminal.',
        'Exit not sent: The destination accepts Mail only from this computer. Check the remote terminal.',
        'Exit not sent: The relay denied the terminal check. Check the remote terminal.',
    ]
    assert js("!bulkExitResultsList.textContent.includes('synthetic-private-marker')")
    assert js("peers.filter(p=>p.machine_slug.startsWith('node-legacy-')).every(p=>!peerExits.has(remoteTabKeyOf(p)))")


def test_bulk_exit_keeps_the_confirmed_peer_and_stop_while_waiting(roster):
    js, wait, _ = roster
    js("""
      window.peers=['CopperFixture','IndigoFixture','OpalFixture'].map((name,i)=>({
        name,isLocal:false,running:true,machine_slug:'node-a',party_key:'v1:node-a:'+i,created:12,
        peer_id:'node-a',synthetic:false,presence_observed:true,directory_stale:false,
        mail_instance_id:'a'.repeat(32),mail_agent_id:i+1,session_action_revision:'a'.repeat(64),act_state:'work'}));
      peerRosterAgent=key=>peers.find(p=>p.party_key===key);
      for(const p of peers)bulkSelectedPeers.set(p.party_key,p);
      rememberPeerExitOffer(remoteTabKeyOf(peers[1]),peers[1],peers[1],'e'.repeat(32),true,'working');
      beginBackendOperation=()=>new Promise(done=>{window.proceed=()=>done(()=>{});});
      window.orders=[];
      acquireRemoteTerminalSession=async()=>({mode:'mobile_input',epoch:'e'.repeat(32)});
      postPeerSession=async(machine,body)=>{
        orders.push(body);
        if(body.action==='view'){
          if(body.name==='OpalFixture')peers[2].created++;
          return {can_exit:true,ticket:'t',epoch:body.epoch,exit_after_turn:'waiting'};
        }
        if(body.stop_now!=='waiting')throw Object.assign(Error('It asks'),{status:200,stopNow:'waiting',epoch:body.epoch});
        return {ok:true,result:'exited',stopped:true,interrupted:'waiting',epoch:body.epoch};
      };
      updateRosterBulkUI();rosterBulkExit.click();
    """)
    assert js("rosterBulkExitLabel.textContent") == 'Confirm Exit 3 · 1 stop now'
    # The same party can get a new terminal before the second click. Re-arm on
    # both the observed start and launch revision, before any Exit is attempted.
    js("peers[2]={...peers[2],created:peers[2].created+1};reconcileBulkSelection(currentAgents)")
    assert js("rosterBulkExitLabel.textContent") == 'Exit'
    js("rosterBulkExit.click()")
    assert js("rosterBulkExitLabel.textContent") == 'Confirm Exit 3 · 1 stop now'
    assert js("!bulkActionBusy&&orders.length===0&&typeof proceed==='undefined'")
    js("peers[2]={...peers[2],session_action_revision:'b'.repeat(64)};reconcileBulkSelection(currentAgents)")
    assert js("rosterBulkExitLabel.textContent") == 'Exit'
    js("rosterBulkExit.click()")
    assert js("rosterBulkExitLabel.textContent") == 'Confirm Exit 3 · 1 stop now'
    assert js("!bulkActionBusy&&orders.length===0&&typeof proceed==='undefined'")
    js("rosterBulkExit.click();peers[0].created++;peers[1].act_state='ask';proceed()")
    wait("!bulkActionBusy")
    assert js("orders.map(o=>[o.action,o.name,o.stop_now])") == [
        ['view', 'IndigoFixture', None], ['exit', None, 'working'], ['view', 'OpalFixture', None]]
    assert js("[orders[0].mail_instance_id,orders[0].mail_agent_id]") == ['a'*32, 2]
    changed = 'The selected session changed. Choose it again.'
    assert js("[...bulkExitResultsList.querySelectorAll('p')].map(e=>e.textContent)") == [
        changed, 'Waiting for your answer. Exit again to decline it and close', changed]

    # Indigo now has a real new launch with the same party and name. The old
    # waiting offer must not become this session's stop-now confirmation.
    js("""bulkExitResults.close();peers[1]={...peers[1],created:13,session_action_revision:'c'.repeat(64)};
          setRosterSelectMode(true);bulkSelectedPeers.set(peers[1].party_key,peers[1]);
          updateRosterBulkUI();rosterBulkExit.click()""")
    assert js("rosterBulkExitLabel.textContent") == 'Confirm Exit (1)'
    assert js("!peerExits.has(remoteTabKeyOf(peers[1]))")
    assert js("orders.length") == 3
    js("rosterBulkExit.click();proceed()")
    wait("bulkExitResults.open&&!bulkActionBusy")
    assert js("orders.slice(3).map(o=>[o.action,o.name,o.stop_now])") == [
        ['view', 'IndigoFixture', None], ['exit', None, None]]
    assert js("!Object.hasOwn(orders[3],'mail_instance_id')&&!Object.hasOwn(orders[3],'mail_agent_id')")
    assert js("peerExitStop(peers[1])") == 'waiting'  # New explicit refusal, not the old offer.
    assert js("[...bulkExitResultsList.querySelectorAll('p')].map(e=>e.textContent)") == [
        'Waiting for your answer. Exit again to decline it and close']

    # The stop-now confirmation is the exact offer, not just the displayed
    # words. A fresh view may lose the old proof even if the name still matches.
    js("""window.prepareV4=()=>{
        bulkExitResults.close();setRosterSelectMode(true);
        peers[1]={...peers[1],act_state:'work',presence_observed:true};
        window.oldOfferKey=remoteTabKeyOf(peers[1]);window.oldOfferRow={...peers[1]};
        rememberPeerExitOffer(oldOfferKey,peers[1],peers[1],'e'.repeat(32),true,'working');
        window.oldOffer=peerExits.get(oldOfferKey);window.newOffer=null;
        bulkSelectedPeers.set(peers[1].party_key,peers[1]);
        updateRosterBulkUI();rosterBulkExit.click();
      };
      acquireRemoteTerminalSession=async()=>({mode:'mobile_input',epoch:(v4Case==='old_epoch'?'f':'e').repeat(32)});
      postPeerSession=async(machine,body)=>{
        orders.push(body);
        if(body.action==='view'){
          if(v4Case==='presence')peers[1]={...peers[1],presence_observed:false};
          if(v4Case==='deleted')peerExits.delete(oldOfferKey);
          if(v4Case==='revision'||v4Case==='revision_replacement')
            peers[1]={...peers[1],created:peers[1].created+1,session_action_revision:'d'.repeat(64)};
          if(v4Case==='replacement'||v4Case==='revision_replacement'){
            rememberPeerExitOffer(oldOfferKey,peers[1],peers[1],body.epoch,true,'working');
            newOffer=peerExits.get(oldOfferKey);
          }
          return {can_exit:true,ticket:'t',epoch:v4Case==='view_epoch'?'f'.repeat(32):body.epoch,
            ...(v4Case==='legacy'?{}:{exit_after_turn:v4Case==='available'?'available':'working'})};
        }
        return {ok:true,result:'exited',stopped:true,epoch:body.epoch,interrupted:'working'};
      };window.v4Case='';""")
    for case in ('old_epoch', 'presence', 'deleted', 'replacement', 'view_epoch', 'available', 'legacy',
                 'revision_before', 'revision', 'revision_replacement'):
        before = js('orders.length')
        js(f"v4Case='{case}';prepareV4()")
        assert js('rosterBulkExitLabel.textContent') == 'Confirm Exit 1 · 1 stop now'
        js('rosterBulkExit.click()')
        if case == 'revision_before':
            js("peers[1]={...peers[1],created:peers[1].created+1,session_action_revision:'d'.repeat(64)}")
        js('proceed()')
        wait('bulkExitResults.open&&!bulkActionBusy')
        requests = js(f'orders.slice({before})')
        assert requests == ([] if case in ('old_epoch', 'revision_before') else [dict(epoch='e'*32, action='view',
            name='IndigoFixture', mail_instance_id='a'*32, mail_agent_id=2)])
        assert js('bulkExitResultsSummary.textContent') == '0 accepted · 1 failed or not confirmed'
        message = changed if case.startswith('revision') else (
            'Exit not sent: The stop-now confirmation changed. Choose Exit again.')
        assert js("bulkExitResultsList.querySelector('p').textContent") == message
        if case in ('replacement', 'revision_replacement'):
            assert js('peerExits.get(oldOfferKey)===newOffer')
        else:
            assert js('!peerExits.has(oldOfferKey)')
        if case in ('revision_before', 'revision'):
            js('peers[1]={...oldOfferRow}')  # The previous row can reappear, not its invalidated confirmation.
            assert js("peerExitStop(peers[1])===''&&!peerExits.has(oldOfferKey)")

    # Replacement between clicks, even at the same time with the same words,
    # requires a new arm. Only that explicit confirmation may send stop_now.
    before = js('orders.length')
    js("""v4Case='';prepareV4();
      rememberPeerExitOffer(oldOfferKey,peers[1],peers[1],'e'.repeat(32),true,'working');
      rosterBulkExit.click()""")
    assert js('!bulkActionBusy&&rosterBulkExitLabel.textContent===\"Confirm Exit 1 · 1 stop now\"')
    assert js('orders.length') == before
    js('rosterBulkExit.click();proceed()')
    wait('!bulkActionBusy')
    assert js(f'orders.slice({before})') == [
        dict(epoch='e'*32, action='view', name='IndigoFixture', mail_instance_id='a'*32, mail_agent_id=2),
        dict(epoch='e'*32, action='exit', ticket='t', after_turn=True, stop_now='working')]
    assert js("toastEl.textContent") == 'BULK EXIT · 1 accepted'


def test_bulk_reboot_leaves_a_peer_that_became_persistent_while_waiting(roster):
    js, wait, _ = roster
    js("""
      window.peers=['CopperFixture','IndigoFixture','OpalFixture'].map((name,i)=>({
        name,isLocal:false,running:true,machine_slug:'node-a',party_key:'v1:node-a:'+i,created:12,act_state:'wait'}));
      peerRosterAgent=key=>peers.find(p=>p.party_key===key);
      for(const p of peers)bulkSelectedPeers.set(p.party_key,p);
      window.orders=[];
      acquireRemoteTerminalSession=async()=>({mode:'mobile_input',epoch:'e'.repeat(32)});
      postPeerSession=async(machine,body)=>{
        orders.push([body.action,body.name]);
        if(body.action==='exit')return {ok:true,stopped:true};
        if(body.action==='resume')return {ok:true,result:'resumed'};
        if(body.resume)return {can_resume:true,ticket:'r'};
        // One changes before its turn, the other while its ticket is on the way.
        const i=body.name==='CopperFixture'?1:2;peers[i]={...peers[i],lifecycle:'persistent'};
        return {can_exit:true,ticket:'t'};
      };
      updateRosterBulkUI();rosterBulkReboot.click();rosterBulkReboot.click();
    """)
    wait("!bulkActionBusy")
    assert js("orders") == [['view', 'CopperFixture'], ['exit', None], ['view', 'CopperFixture'], ['resume', None],
                            ['view', 'OpalFixture']]
    changed = 'node-a: The selected session changed. Choose it again.'
    assert js("toastEl.innerText.split('\\n')") == [
        'Reboot · 1 succeeded · 2 failed', 'IndigoFixture@' + changed, 'OpalFixture@' + changed]


def test_open_after_compaction_and_first_mail_binding(roster):
    js, wait, state = roster
    state['failures'][('/api/exit', 'CopperFixture')] = 'Draft still open'
    select(js, 'CopperFixture')
    wait("bulkExitResults.open")
    js("""window.opened=[];jumpToAgent=name=>opened.push(name);
        Object.assign(currentAgentNamed('CopperFixture'),{history_session_id:'new',mail_agent_id:7})""")
    press(js, "bulkExitResultsList.querySelector('button')")
    assert js("opened") == ['CopperFixture']


def test_mixed_results_follow_the_same_launch_only(roster):
    js, wait, _ = roster
    js("""
      window.people=['codex','claude','dsh','hermes','antigravity'].map((harness_kind,i)=>({
        name:['Copper','Indigo','Amber','Quartz','Silver'][i],running:true,category:'agent',
        harness_kind,program:harness_kind,created:120+i,act_state:i===3?'work':'wait'}));
      const originalFetch=window.fetch, schedule=window.setTimeout;
      window.setTimeout=(fn,ms,...args)=>{
        if(ms===30000&&pendingAgentExits.get('Indigo')?.accepted&&!window.expire)window.expire=fn;
        return schedule(fn,ms,...args);
      };
      window.fetch=async(url,opts)=>{
        if(url==='/telemetry/agents?scope=live')return Response.json({agents:people});
        if(url==='/api/exit'){
          const name=JSON.parse(opts.body).session;
          return name==='Silver'?Response.json({ok:false,error:'Draft still open'},{status:409})
            :Response.json({ok:true,booked:name==='Quartz'});
        }
        return originalFetch(url,opts);
      };
      window.statuses=()=>Array.from(bulkExitResultsList.querySelectorAll('span'),s=>s.textContent);
      pollAgents()
    """)
    wait("tiles.has('Silver')")
    select(js, 'Copper', 'Indigo', 'Amber', 'Quartz', 'Silver')
    wait("bulkExitResults.open")
    assert js("statuses()") == ['Accepted · awaiting roster']*3 + [
        'Closes when the work is done', 'Exit not confirmed']
    assert js("bulkExitResultsList.querySelector('p').textContent") == 'Draft still open'
    press(js, "bulkExitResults.querySelector('form button')")
    js("people.shift();people[1].created++;pollAgents()")
    js("expire()")
    press(js, "rosterExitResultsBtn")
    assert js("statuses().slice(0,3)") == [
        'Exited', 'Accepted · stop not confirmed', 'Stop not confirmed · session changed']
    js("window.opened=[];jumpToAgent=name=>opened.push(name)")
    press(js, "bulkExitResultsList.querySelector('button')")
    assert js("opened") == ['Silver']
    js("people.at(-1).created++;pollAgents()")
    press(js, "rosterExitResultsBtn")
    press(js, "bulkExitResultsList.querySelector('button')")
    assert js("!bulkExitResults.open&&opened.length===1&&toastEl.textContent.includes('session changed')")


def test_demo_can_change_while_peer_and_local_refusals_are_open(roster):
    js, wait, state = roster
    state['failures'][('/api/exit', 'CopperFixture')] = 'Draft awaiting approval'
    js.client.call('Page.addScriptToEvaluateOnNewDocument', source="""
        window.OrreryDemoBootstrap={on:true,identity:{users:['ExampleUser']},words:['CopperFixture','Cloud','Sky','Draft']};
    """)
    js.client.call('Page.reload')
    wait("window.OrreryDemo?.known&&typeof tiles!=='undefined'&&tiles.has('CopperFixture')")
    press(js, 'rosterSelectBtn')
    wait("tiles.has('QuartzFixture')")
    js("""
      window.far={name:'Cloud',machine_slug:'Sky',party_key:'remote',isLocal:false,running:true,created:42};
      peerRosterAgent=key=>key==='remote'?far:null;
      bulkSelectedPeers.set('remote',far);
      exitPeerAgent=async()=>{throw Error('Draft waiting')};
      window.opened=[];openRemoteAgentTab=agent=>opened.push(agent.name);
    """)
    select(js, 'CopperFixture')
    wait("bulkExitResults.open")
    assert js("bulkExitResultsList.children.length") == 2
    assert js("!/Cloud|Sky|CopperFixture|Draft/.test(bulkExitResultsList.textContent)")
    js("OrreryDemo.refresh({on:false})")
    assert js("Array.from(bulkExitResultsList.querySelectorAll('strong,p'),e=>e.textContent)") == [
        'CopperFixture', 'Draft awaiting approval', 'Cloud@Sky', 'Draft waiting']
    js("OrreryDemo.refresh({on:true,identity:{users:['ExampleUser']},words:['Cloud','Draft']})")
    assert js("!/Cloud|Draft/.test(bulkExitResultsList.textContent)")
    press(js, "bulkExitResultsList.lastChild.querySelector('button')")
    assert js("opened") == ['Cloud']
    js("far.created++")
    press(js, 'rosterExitResultsBtn')
    press(js, "bulkExitResultsList.lastChild.querySelector('button')")
    assert js("!bulkExitResults.open&&opened.length===1&&toastEl.textContent.includes('session changed')")
