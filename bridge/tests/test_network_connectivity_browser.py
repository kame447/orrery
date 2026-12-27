"""Connected components and visible geometry on an isolated static cockpit.

Uses an existing test CDP browser through mini_browser. No production backend,
agent, tmux session, or application window is used.
"""

import base64
import json
import time

import pytest

from test_mini_orrery_selection import mini_browser, tour_browser


NAMES = ["Pilot", "Helper", "Misty", "Astute", "Brisk", "Jade"]


def configure_graph(client, evaluate, variant, theme="dark"):
    # The theme script is asynchronous; wait for its actual public API.
    for _ in range(100):
        if evaluate("Boolean(window.OrreryColorTheme?.setPreference)"):
            break
        time.sleep(.05)
    else:
        pytest.fail("color theme did not mount")
    client.call("Emulation.setEmulatedMedia", features=[
        {"name": "prefers-reduced-motion", "value": "reduce"}])
    evaluate("""(()=>{
      const names=NAMES,variant=VARIANT;
      OrreryColorTheme.setPreference(THEME);
      setMiniViewMode('orrery');
      currentAgents=names.map(name=>({name,category:'agent',running:true,
        act_state:'work',provider:'openai',model:'Fixture model',
        annot:{role:name==='Pilot'?'Coordinator':'Review task'}}));
      OC.lineageParent.clear();
      names.slice(1,variant==='restored-lineage'?6:3).forEach(name=>OC.lineageParent.set(name,'Pilot'));
      communicationEdges=names.slice(1).map(target=>({source:'Pilot',target}));
      document.dispatchEvent(new CustomEvent('oc:agents',{detail:{agents:currentAgents}}));
      document.dispatchEvent(new CustomEvent('oc:graph'));
      focusSession('Pilot');
    })()""".replace("NAMES", json.dumps(NAMES)).replace("VARIANT", json.dumps(variant))
             .replace("THEME", json.dumps(theme)))


READ_GRAPH = r"""selector=>{
  const svg=document.querySelector(selector);
  const box=el=>{const r=el.getBoundingClientRect();return {
    left:r.left,top:r.top,right:r.right,bottom:r.bottom};};
  const circleBox=el=>{
    const matrix=el.getScreenCTM();
    const center=new DOMPoint(Number(el.getAttribute('cx')),Number(el.getAttribute('cy'))).matrixTransform(matrix);
    const radius=Number(el.getAttribute('r'))+(parseFloat(getComputedStyle(el).strokeWidth)||0)/2;
    return {left:center.x-radius*Math.abs(matrix.a),right:center.x+radius*Math.abs(matrix.a),
      top:center.y-radius*Math.abs(matrix.d),bottom:center.y+radius*Math.abs(matrix.d)};
  };
  const union=(a,b)=>({left:Math.min(a.left,b.left),top:Math.min(a.top,b.top),
    right:Math.max(a.right,b.right),bottom:Math.max(a.bottom,b.bottom)});
  const overlaps=(a,b)=>a.left<b.right-.1&&b.left<a.right-.1&&a.top<b.bottom-.1&&b.top<a.bottom-.1;
  const viewport=box(svg);
  const inside=b=>b.left>=viewport.left-.1&&b.top>=viewport.top-.1&&
    b.right<=viewport.right+.1&&b.bottom<=viewport.bottom+.1;
  const nodes=[...svg.querySelectorAll('.orrery-agent')].map(node=>{
    const hit=node.querySelector('.orrery-hit'),arc=node.querySelector('.orrery-motion-ring');
    const ring=node.querySelector('.mini-selection-ring');
    return {name:node.dataset.agent,component:node.dataset.component,
      x:Number(hit.getAttribute('cx')),y:Number(hit.getAttribute('cy')),
      transform:node.getAttribute('transform'),portrait:union(box(hit),circleBox(arc)),
      caption:box(node.querySelector('foreignObject')),ring:ring?circleBox(ring):null};
  });
  const collisions=[],outside=[];
  for(let i=0;i<nodes.length;i++){
    const a=nodes[i];
    for(const part of ['portrait','caption','ring'])if(a[part]&&!inside(a[part]))outside.push([a.name,part,a[part]]);
    if(overlaps(a.portrait,a.caption))collisions.push([a.name,'own portrait/caption']);
    // The selected ring surrounds its own portrait; compare it with other nodes.
    for(let j=0;j<i;j++)for(const ap of ['portrait','caption','ring'])for(const bp of ['portrait','caption','ring']){
      const b=nodes[j];if(a[ap]&&b[bp]&&overlaps(a[ap],b[bp]))collisions.push([a.name,ap,b.name,bp]);
    }
  }
  return {count:nodes.length,components:[...new Set(nodes.map(node=>node.component))],
    names:nodes.map(node=>node.name).sort(),collisions,outside,
    visible:viewport.right>viewport.left&&viewport.bottom>viewport.top,
    selected:nodes.filter(node=>node.ring).map(node=>node.name),
    positions:nodes.map(({name,x,y,transform})=>({name,x,y,transform})).sort((a,b)=>a.name.localeCompare(b.name)),
    // The Lineage full screen (lineage_view.js, upstream #528) draws parent links
    // as .lineage-edge paths and Mail, once shown, as .orrery-mail-edge-core.
    lineage:svg.hasAttribute('data-lineage'),
    spawn:[...svg.querySelectorAll('.orrery-spawn-edge,.lineage-edge')].map(edge=>({
      parent:edge.dataset.parent,child:edge.dataset.child,active:edge.classList.contains('mail-live'),
      coords:edge.classList.contains('lineage-edge')?[edge.getAttribute('d')]
        :['x1','y1','x2','y2'].map(key=>edge.getAttribute(key))})).sort((a,b)=>a.child.localeCompare(b.child)),
    mail:[...svg.querySelectorAll('.orrery-comm-edge,.lineage-mail-layer .orrery-mail-edge-core')].map(edge=>({a:edge.dataset.a,b:edge.dataset.b,
      path:edge.getAttribute('d'),life:Number(edge.dataset.life),opacity:Number(getComputedStyle(edge).strokeOpacity)}))
      .sort((a,b)=>(a.a+'|'+a.b).localeCompare(b.a+'|'+b.b))};
}"""


def show_lineage_mail(evaluate, sender=None, recipients=()):
    """Mail lines on the Lineage full screen are drawn from delivered Mail (not
    from the topology edges) and stay off until its toggle is pressed."""
    if recipients:
        evaluate("""document.dispatchEvent(new CustomEvent('oc:mail',{detail:{messages:[{
          sender:SENDER,recipients:RECIPIENTS,ts:Date.now(),subject:'Fixture mail'}]}}))"""
                 .replace("SENDER", json.dumps(sender)).replace("RECIPIENTS", json.dumps(list(recipients))))
    evaluate("""(()=>{const b=document.querySelector('.lineage-mail-toggle');
      if(b&&b.getAttribute('aria-pressed')!=='true')b.click();})()""")


def read_graph(evaluate, selector):
    return evaluate("(" + READ_GRAPH + ")(" + json.dumps(selector) + ")")


def capture_graph(client, evaluate, selector, path):
    clip = evaluate("""(()=>{
      const r=document.querySelector(SELECTOR).getBoundingClientRect();
      return {x:r.left,y:r.top,width:r.width,height:r.height,scale:1};
    })()""".replace("SELECTOR", json.dumps(selector)))
    result = client.call("Page.captureScreenshot", format="png", clip=clip, captureBeyondViewport=False)
    path.write_bytes(base64.b64decode(result["data"]))


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("variant", ["restored-lineage", "spawn-and-mail"])
def test_six_connected_agents_keep_correct_links_and_clear_geometry(mini_browser, tmp_path, theme, variant):
    client, evaluate = mini_browser
    configure_graph(client, evaluate, variant, theme)
    mini = read_graph(evaluate, "#orrery")
    capture_graph(client, evaluate, "#orrery", tmp_path / f"mini-{variant}-{theme}.png")
    evaluate("OrreryRail.openPlanetarium()")
    show_lineage_mail(evaluate, "Pilot", NAMES[3:] if variant == "spawn-and-mail" else ())
    planet = read_graph(evaluate, ".planetarium-svg")
    capture_graph(client, evaluate, ".planetarium-svg", tmp_path / f"planet-{variant}-{theme}.png")
    expected_children = sorted(NAMES[1:] if variant == "restored-lineage" else NAMES[1:3])
    expected_mail = [] if variant == "restored-lineage" else sorted(NAMES[3:])
    for surface in (mini, planet):
        assert surface["visible"]
        assert surface["count"] == 6
        assert surface["names"] == sorted(NAMES)
        if not surface["lineage"]:
            assert len(surface["components"]) == 1 and surface["components"][0]
        else:
            # Before showing Mail, unrelated roots occupy the separate section.
            # With delivered Mail visible, top-level peers share the root rank
            # without becoming children. The actual spawn edges are checked below.
            ys = {node["name"]: node["y"] for node in surface["positions"]}
            family = {"Pilot", *expected_children}
            assert all(ys[name] > ys["Pilot"] for name in expected_children)
            peers = set(NAMES) - family
            if surface is planet and variant == "spawn-and-mail":
                assert all(ys[name] == ys["Pilot"] for name in peers)
            else:
                assert all(ys[name] > max(ys[member] for member in family) for name in peers)
        assert [edge["child"] for edge in surface["spawn"]] == expected_children
        assert all(edge["parent"] == "Pilot" for edge in surface["spawn"])
        assert sorted(next(name for name in (edge["a"], edge["b"]) if name != "Pilot")
                      for edge in surface["mail"]) == ([] if surface is mini else expected_mail)
        assert surface["collisions"] == []
        assert surface["outside"] == []
    assert mini["selected"] == ["Pilot"]
    assert planet["selected"] == ["Pilot"]


def test_live_parent_and_visible_edges_survive_graph_and_roster_redraw(mini_browser):
    client, evaluate = mini_browser
    configure_graph(client, evaluate, "restored-lineage")
    result = evaluate("""(()=>{
      const svg=document.querySelector('#orrery');
      const names=['Pilot','Helper','Misty'];
      currentAgents=names.map(name=>({name,category:'agent',running:true,
        parent_state:name==='Pilot'?'top':'child',
        parent_agent:name==='Pilot'?null:'Pilot',
        act_state:'work',provider:'openai',model:'Fixture model'}));
      OC.lineageParent.clear();
      communicationEdges=[{source:'Helper',target:'Misty'}];
      setMiniViewMode('network');
      document.dispatchEvent(new CustomEvent('oc:agents',{detail:{agents:currentAgents}}));
      document.dispatchEvent(new CustomEvent('oc:stage-agent',{detail:{name:'Pilot'}}));
      document.dispatchEvent(new CustomEvent('oc:graph'));
      const edges=[...svg.querySelectorAll('.orrery-mail-edge-core')];
      return {count:edges.length,spawn:svg.querySelectorAll('.orrery-spawn-edge').length,
        visibleGeometry:edges.every(e=>e.getTotalLength()>0&&Number(getComputedStyle(e).strokeOpacity)>0),
        maskFree:edges.every(e=>!e.closest('[mask]')&&getComputedStyle(e).maskImage==='none')};
    })()""")
    assert result == {"count": 3, "spawn": 2, "visibleGeometry": True, "maskFree": True}


def test_three_graph_modes_preserve_links_and_hierarchy(mini_browser):
    client, evaluate = mini_browser
    configure_graph(client, evaluate, "restored-lineage")
    result = evaluate("""(()=>{
      setMailPaneWidth(380,mailPaneBounds());
      const root=['DialogueAudit','DialogueOpus','SturdyLovelace'];
      const children=['DialogueFlow','DialogueInput','DialogueMemory'];
      currentAgents=[...root,...children].map(name=>({name,category:'agent',running:true,
        parent_state:root.includes(name)?'top':'child',
        parent_agent:root.includes(name)?null:'DialogueOpus',
        act_state:'work',provider:'openai',model:'Fixture model'}));
      OC.lineageParent.clear();
      communicationEdges=[{source:'DialogueAudit',target:'DialogueOpus'},
        {source:'SturdyLovelace',target:'DialogueOpus'},
        {source:'DialogueInput',target:'DialogueMemory'}];
      document.dispatchEvent(new CustomEvent('oc:agents',{detail:{agents:currentAgents}}));
      document.dispatchEvent(new CustomEvent('oc:stage-agent',{detail:{name:'DialogueOpus'}}));
      const svg=document.querySelector('#orrery');
      const inspect=()=>({
        mode:OC.miniView().mode,saved:localStorage.getItem('oc-mini-view'),
        nodes:[...svg.querySelectorAll('.mini-agent')].map(node=>({
          name:node.dataset.agent,rank:node.dataset.rank,
          x:Number(node.querySelector('.orrery-hit').getAttribute('cx')),
          y:Number(node.querySelector('.orrery-hit').getAttribute('cy'))})),
        spawn:[...svg.querySelectorAll('.orrery-spawn-edge,.lineage-edge')].map(e=>({
          parent:e.dataset.parent,child:e.dataset.child,dash:getComputedStyle(e).strokeDasharray,
          visible:e.getTotalLength()>0&&!e.closest('[mask]')})),
        mail:[...svg.querySelectorAll('.orrery-comm-edge')].map(e=>({
          a:e.dataset.a,b:e.dataset.b,dash:getComputedStyle(e).strokeDasharray,
          visible:e.getTotalLength()>0&&!e.closest('[mask]')})),
        focus:svg.querySelector('.is-network-focus')?.dataset.agent,
        width:svg.viewBox.baseVal.width,height:svg.viewBox.baseVal.height,
        checked:document.querySelector('input[name=miniView]:checked').value,
        arrange:document.querySelector('input[name=miniArrange]:checked')?.value||null,
        arrangeShown:!document.querySelector('#miniArrangeRanks').closest('[data-mini-modes]').hidden
      });
      // Hierarchy is the Arrange choice of the Lineage view (the View row keeps
      // its three upstream choices): Lineage first, then Arrange > Hierarchy.
      const choose={
        orrery:()=>{document.querySelector('input[name=miniView][value=orrery]').click();
          document.querySelector('#miniArrangeTree').click();},
        network:()=>document.querySelector('input[name=miniView][value=network]').click(),
        hierarchy:()=>{document.querySelector('input[name=miniView][value=orrery]').click();
          document.querySelector('#miniArrangeRanks').click();},
      };
      const modes=['orrery','network','hierarchy'].map(mode=>{choose[mode]();return inspect();});
      const before=modes[2];
      document.dispatchEvent(new CustomEvent('oc:stage-agent',{detail:{name:'DialogueAudit'}}));
      const after=inspect();
      OrreryRail.openPlanetarium();
      const planet=document.querySelector('.planetarium-svg');
      const planetY=Object.fromEntries([...planet.querySelectorAll('.planet-agent')].map(node=>
        [node.dataset.agent,Number(node.querySelector('.orrery-hit').getAttribute('cy'))]));
      return {modes,after,planetY};
    })()""")
    for surface, mode in zip(result["modes"], ["orrery", "network", "hierarchy"]):
        assert surface["mode"] == surface["saved"] == mode
        # View keeps Lineage selected for both arrangements; Arrange tells them apart.
        assert surface["checked"] == ("network" if mode == "network" else "orrery")
        assert surface["arrange"] == (mode if mode != "network" else surface["arrange"])
        assert surface["arrangeShown"] == (mode != "network")
        assert len(surface["nodes"]) == 6
        assert len(surface["spawn"]) == 3
        assert len(surface["mail"]) == (0 if mode == "orrery" else 3)
        assert all(e["visible"] for e in surface["spawn"] + surface["mail"])
        assert all(e["parent"] == "DialogueOpus" and e["dash"] == "none" for e in surface["spawn"])
        assert all((e["dash"] != "none") == (mode == "hierarchy") for e in surface["mail"])
    radial = result["modes"][1]
    focus = next(node for node in radial["nodes"] if node["name"] == "DialogueOpus")
    assert radial["focus"] == "DialogueOpus"
    assert abs(focus["x"] - radial["width"]/2) < .01
    assert abs(focus["y"] - radial["height"]/2) < .01
    hierarchy = result["modes"][2]
    ranks = {node["name"]: (node["rank"], node["y"]) for node in hierarchy["nodes"]}
    assert ranks["DialogueAudit"] == ranks["SturdyLovelace"]
    assert ranks["DialogueFlow"] == ranks["DialogueInput"] == ranks["DialogueMemory"]
    assert ranks["DialogueOpus"][0] == ranks["DialogueAudit"][0] == "0"
    assert ranks["DialogueInput"][0] == "1"
    assert ranks["DialogueOpus"][1] < ranks["DialogueInput"][1] < ranks["DialogueAudit"][1]
    assert result["after"]["nodes"] == hierarchy["nodes"]
    # Lineage full screen: the same order top to bottom (parent, its children,
    # then the agents without a family) instead of the removed rank numbers.
    y = result["planetY"]
    assert set(y) == set(ranks)
    assert y["DialogueOpus"] < y["DialogueInput"] == y["DialogueFlow"] == y["DialogueMemory"]
    assert y["DialogueInput"] < y["DialogueAudit"] == y["SturdyLovelace"]


def test_hierarchy_blocks_stay_separate_through_mail_and_resize(mini_browser):
    client, evaluate = mini_browser
    configure_graph(client, evaluate, "restored-lineage")
    groups = evaluate("""(()=>{
      const family=(root,count)=>[root,...Array.from({length:count},(_,i)=>root+(i+1))];
      const first=family('Aster',8),second=family('Birch',9);
      currentAgents=[...first,...second,'Solo'].map(name=>({name,category:'agent',running:true,
        provider:'openai',project_key:'/fixture/shared',cwd:'/fixture/shared'}));
      OC.lineageParent.clear();
      for(const [root,...children] of [first,second]){
        children.forEach(name=>OC.lineageParent.set(name,root));
      }
      communicationEdges=[];
      setMailPaneWidth(620,mailPaneBounds());
      document.dispatchEvent(new CustomEvent('oc:agents',{detail:{agents:currentAgents}}));
      setMiniViewMode('hierarchy');
      OrreryRail.openPlanetarium();
      return [first,second];
    })()""")
    first, second = groups
    selectors = ("#orrery", ".planetarium-svg")
    before = [read_graph(evaluate, selector) for selector in selectors]
    evaluate("""document.dispatchEvent(new CustomEvent('oc:mail',{detail:{messages:[
      {sender:'Aster1',recipient:'Birch1',subject:'Fixture mail'},
    ]}}))""")
    show_lineage_mail(evaluate)
    for selector, prior in zip(selectors, before):
        mailed = read_graph(evaluate, selector)
        assert mailed["positions"] == prior["positions"]
        assert any((edge["a"], edge["b"]) == ("Aster1", "Birch1") for edge in mailed["mail"])

    evaluate("""(async()=>{
      setMailPaneWidth(240,mailPaneBounds());
      await new Promise(requestAnimationFrame);
      await new Promise(requestAnimationFrame);
    })()""")
    narrow = read_graph(evaluate, "#orrery")
    wide_y = {node["y"] for node in before[0]["positions"] if node["name"] in first[1:]}
    narrow_y = {node["y"] for node in narrow["positions"] if node["name"] in first[1:]}
    assert len(narrow_y) > len(wide_y)

    evaluate("""OC.lineageParent.set('Aster8','Aster1');
      document.dispatchEvent(new CustomEvent('oc:agents',{detail:{agents:currentAgents}}))""")
    deeper = [read_graph(evaluate, selector) for selector in selectors]
    pairs = {(root, child) for root, *children in groups for child in children}
    deeper_pairs = pairs - {("Aster", "Aster8")} | {("Aster1", "Aster8")}
    for states, expected in (([*before, narrow], pairs), (deeper, deeper_pairs)):
        for state in states:
            assert state["count"] == 20
            assert state["collisions"] == state["outside"] == []
            y = {node["name"]: node["y"] for node in state["positions"]}
            assert y[first[0]] < min(y[name] for name in first[1:])
            assert y[second[0]] < min(y[name] for name in second[1:])
            assert max(y[name] for name in first) < y[second[0]]
            assert max(y[name] for name in second) < y["Solo"]
            assert {(edge["parent"], edge["child"]) for edge in state["spawn"]} == expected
            if expected == deeper_pairs:
                assert y["Aster8"] > max(y[name] for name in first[1:-1])


def test_dense_hierarchy_captions_fit_the_scroll_viewport(mini_browser):
    client, evaluate = mini_browser
    configure_graph(client, evaluate, "restored-lineage")
    result = evaluate("""(async()=>{
      const root='Aster';
      const children=Array.from({length:8},(_,i)=>'AsterConversationArchivist'+(i+1));
      currentAgents=[root,...children].map(name=>({name,category:'agent',running:true,provider:'openai'}));
      OC.lineageParent.clear();
      children.forEach(name=>OC.lineageParent.set(name,root));
      communicationEdges=[];
      setMailPaneWidth(240,mailPaneBounds());
      document.dispatchEvent(new CustomEvent('oc:agents',{detail:{agents:currentAgents}}));
      setMiniViewMode('hierarchy');
      await new Promise(requestAnimationFrame);
      await new Promise(requestAnimationFrame);
      const svg=document.querySelector('#orrery');
      const rect=svg.closest('.mini-graph-scroll').getBoundingClientRect();
      const captions=[...svg.querySelectorAll('.mini-agent[data-rank="1"] .orrery-caption-name')];
      return {count:captions.length,width:rect.width,clipped:captions.flatMap(caption=>{
        const box=caption.getBoundingClientRect();
        return box.left<rect.left-0.5||box.right>rect.right+0.5
          ?[{name:caption.textContent,left:box.left-rect.left,right:rect.right-box.right}]:[];
      })};
    })()""")
    assert result["count"] == 8 and result["width"] < 270, result
    assert result["clipped"] == [], result


def test_mail_activity_expires_but_dom_links_and_positions_remain(mini_browser):
    client, evaluate = mini_browser
    configure_graph(client, evaluate, "spawn-and-mail")
    evaluate("setMiniViewMode('network')")
    def expire(selector):
        return evaluate("""(()=>{
          const read=READ_GRAPH;
          const realNow=Date.now,now=realNow();
          try{
            Date.now=()=>now;
            document.dispatchEvent(new CustomEvent('oc:mail',{detail:{messages:[{
              sender:'Pilot',recipients:NAMES.slice(1),ts:now,subject:'Fixture only'}]}}));
            const before=read(SELECTOR);
            Date.now=()=>now+95000;
            document.dispatchEvent(new CustomEvent('oc:graph'));
            return {before,after:read(SELECTOR)};
          }finally{Date.now=realNow;}
        })()""".replace("READ_GRAPH", READ_GRAPH).replace("NAMES", json.dumps(NAMES))
                 .replace("SELECTOR", json.dumps(selector)))

    mini = expire("#orrery")
    evaluate("OrreryRail.openPlanetarium()")
    # The Lineage screen keeps Mail lines from the delivered-mail history (the
    # /telemetry/graph?days=1 poll), so serve that history to the page first.
    evaluate("""(async()=>{
      const original=window.fetch;
      window.fetch=(url,...args)=>url==='/telemetry/graph?days=1'
        ? Promise.resolve(new Response(JSON.stringify({edges:NAMES.slice(1).map(name=>
            ({source:'Pilot',target:name,kind:'to',count:1,last_ts:1}))})))
        : original(url,...args);
      // Switching the Mail links setting away and back restarts the history poll.
      const links=document.getElementById('miniMailLinks');
      for(const value of ['recent','keep']){links.value=value;links.dispatchEvent(new Event('change'));}
      await new Promise(resolve=>setTimeout(resolve,300));
    })()""".replace("NAMES", json.dumps(NAMES)))
    show_lineage_mail(evaluate)
    planet = expire(".planetarium-svg")
    result = {"before": [mini["before"], planet["before"]], "after": [mini["after"], planet["after"]]}
    for before, after in zip(result["before"], result["after"]):
        assert before["positions"] == after["positions"]
        assert before["components"] == after["components"]
        assert len(before["spawn"]) == len(after["spawn"]) == 2
        for old, new in zip(before["spawn"], after["spawn"]):
            assert (old["parent"], old["child"], old["coords"]) == (new["parent"], new["child"], new["coords"])
        if before["lineage"]:
            # Lineage: every Pilot pair keeps its line (history, not activity),
            # on the same paths, and no live-activity styling exists to expire.
            assert len(before["mail"]) == len(after["mail"]) == len(NAMES) - 1
            assert [(e["a"], e["b"], e["path"]) for e in before["mail"]] == [
                (e["a"], e["b"], e["path"]) for e in after["mail"]]
            assert not any(edge["active"] for edge in before["spawn"] + after["spawn"])
        else:
            assert len(before["mail"]) == len(after["mail"]) == 3
            assert all(edge["active"] for edge in before["spawn"])
            assert not any(edge["active"] for edge in after["spawn"])
            for old, new in zip(before["mail"], after["mail"]):
                assert (old["a"], old["b"], old["path"]) == (new["a"], new["b"], new["path"])
                assert old["life"] == 1 and old["opacity"] > new["opacity"] > 0
                assert new["life"] == 0
        assert after["collisions"] == after["outside"] == []


@pytest.mark.parametrize("selector,tree_count", [("#orrery", 3), (".planetarium-svg", 12)])
def test_component_merge_keeps_nodes_inside_shrinking_viewport_during_motion(mini_browser, selector, tree_count):
    client, evaluate = mini_browser
    pairs = [[f"A{i:02}Root", f"A{i:02}Child"] for i in range(tree_count - 1)]
    pairs.append(["Pilot", "Helper"])
    client.call("Emulation.setEmulatedMedia", features=[
        {"name": "prefers-reduced-motion", "value": "reduce"}])
    before = evaluate("""(()=>{
      const pairs=PAIRS,names=pairs.flat();
      currentAgents=names.map(name=>({name,category:'agent',running:true,
        act_state:'work',provider:'openai',model:'Fixture model'}));
      OC.lineageParent.clear();
      pairs.forEach(([parent,child])=>OC.lineageParent.set(child,parent));
      communicationEdges=[];
      document.dispatchEvent(new CustomEvent('oc:agents',{detail:{agents:currentAgents}}));
      focusSession('Helper');
      if(SELECTOR!== '#orrery')OrreryRail.openPlanetarium();
      const view=document.querySelector(SELECTOR).viewBox.baseVal;
      return {width:view.width,height:view.height,positions:READ_GRAPH(SELECTOR).positions};
    })()""".replace("READ_GRAPH(SELECTOR)", "("+READ_GRAPH+")(SELECTOR)")
          .replace("PAIRS", json.dumps(pairs)).replace("SELECTOR", json.dumps(selector)))
    client.call("Emulation.setEmulatedMedia", features=[
        {"name": "prefers-reduced-motion", "value": "no-preference"}])
    result = evaluate("""(async()=>{
      const read=READ_GRAPH,pairs=PAIRS,selector=SELECTOR;
      const capture=()=>{
        const view=document.querySelector(selector).viewBox.baseVal;
        return {...read(selector),width:view.width,height:view.height};
      };
      communicationEdges=pairs.slice(1).map((pair,index)=>({
        source:pairs[index][1],target:pair[1]}));
      document.dispatchEvent(new CustomEvent('oc:graph'));
      const frames=[capture()];
      for(let i=0;i<2;i++){
        await new Promise(requestAnimationFrame);
        frames.push(capture());
      }
      communicationEdges=[];
      document.dispatchEvent(new CustomEvent('oc:graph'));
      return {frames,expanded:capture(),active:OC.activeAgent(),
        reduced:matchMedia('(prefers-reduced-motion: reduce)').matches};
    })()""".replace("READ_GRAPH", READ_GRAPH).replace("PAIRS", json.dumps(pairs))
             .replace("SELECTOR", json.dumps(selector)))
    assert not result["reduced"]
    assert result["active"] == "Helper"
    for frame in result["frames"]:
        if selector == "#orrery" and not frame["lineage"]:
            # Mail between trees merges their Focus components.
            assert frame["height"] < before["height"]
        else:
            # Lineage in both sizes keeps every family position unchanged.
            assert frame["height"] == before["height"]
            assert frame["positions"] == before["positions"]
        assert frame["count"] == tree_count * 2
        assert frame["outside"] == []
        assert frame["collisions"] == []
        assert frame["selected"] == ["Helper"]
    assert result["expanded"]["height"] == before["height"]
    if selector == "#orrery":
        # Upstream now deliberately snaps Mini Graph coordinates when its
        # geometry changes. Keep that policy while verifying the new bounds.
        assert not any(node["transform"] for node in result["expanded"]["positions"])
        assert result["expanded"]["outside"] == []
        assert result["expanded"]["collisions"] == []
    else:
        # Lineage has nothing to animate: the same positions, nothing moving.
        assert result["expanded"]["positions"] == before["positions"]
        assert not any(node["transform"] for node in result["expanded"]["positions"])


@pytest.mark.parametrize("selector,tree_count", [("#orrery", 3), (".planetarium-svg", 12)])
def test_component_merge_does_not_reposition_hierarchy(mini_browser, selector, tree_count):
    client, evaluate = mini_browser
    pairs = [[f"A{i:02}Root", f"A{i:02}Child"] for i in range(tree_count - 1)]
    pairs.append(["Pilot", "Helper"])
    client.call("Emulation.setEmulatedMedia", features=[
        {"name": "prefers-reduced-motion", "value": "reduce"}])
    before = evaluate("""(()=>{
      setMiniViewMode('hierarchy');
      const pairs=PAIRS,names=pairs.flat();
      currentAgents=names.map(name=>({name,category:'agent',running:true,
        act_state:'work',provider:'openai',model:'Fixture model'}));
      OC.lineageParent.clear();
      pairs.forEach(([parent,child])=>OC.lineageParent.set(child,parent));
      communicationEdges=[];
      document.dispatchEvent(new CustomEvent('oc:agents',{detail:{agents:currentAgents}}));
      focusSession('Helper');
      if(SELECTOR!== '#orrery')OrreryRail.openPlanetarium();
      const view=document.querySelector(SELECTOR).viewBox.baseVal;
      return {width:view.width,height:view.height,positions:READ_GRAPH(SELECTOR).positions};
    })()""".replace("READ_GRAPH(SELECTOR)", "("+READ_GRAPH+")(SELECTOR)")
          .replace("PAIRS", json.dumps(pairs)).replace("SELECTOR", json.dumps(selector)))
    client.call("Emulation.setEmulatedMedia", features=[
        {"name": "prefers-reduced-motion", "value": "no-preference"}])
    result = evaluate("""(async()=>{
      const read=READ_GRAPH,pairs=PAIRS,selector=SELECTOR;
      const capture=()=>{
        const view=document.querySelector(selector).viewBox.baseVal;
        return {...read(selector),width:view.width,height:view.height};
      };
      communicationEdges=pairs.slice(1).map((pair,index)=>({
        source:pairs[index][1],target:pair[1]}));
      document.dispatchEvent(new CustomEvent('oc:graph'));
      const frames=[capture()];
      for(let i=0;i<2;i++){
        await new Promise(requestAnimationFrame);
        frames.push(capture());
      }
      communicationEdges=[];
      document.dispatchEvent(new CustomEvent('oc:graph'));
      return {frames,expanded:capture(),active:OC.activeAgent(),
        reduced:matchMedia('(prefers-reduced-motion: reduce)').matches};
    })()""".replace("READ_GRAPH", READ_GRAPH).replace("PAIRS", json.dumps(pairs))
             .replace("SELECTOR", json.dumps(selector)))
    assert not result["reduced"]
    assert result["active"] == "Helper"
    for frame in [*result["frames"], result["expanded"]]:
        assert frame["height"] == before["height"]
        assert frame["width"] == before["width"]
        assert frame["positions"] == before["positions"]
        assert frame["count"] == tree_count * 2
        assert frame["outside"] == []
        assert frame["collisions"] == []
        assert frame["selected"] == ["Helper"]
