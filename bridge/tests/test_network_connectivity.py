"""Persistent graph relationships and layout geometry, without a live backend.

Run with pytest or directly with Python. Node executes the production helpers;
the small SVG fixture records their output without starting a browser or agent.
"""

import json
import math
from pathlib import Path
import shutil
import subprocess
import unittest


BRIDGE = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


def section(source, start, end):
    offset = source.index(start)
    return source[offset:source.index(end, offset)]


HARNESS = r"""
let clock=1800000000000;
const RealDate=Date;
Date=class extends RealDate{static now(){return clock;}};
let lineageParent=new Map(),lineageRevision=0,communicationEdges=[],graphTopologyKey='',graphTopologyRetryAt=0;
let currentAgents=[],liveAgents=[],miniPositions=new Map(),planetPositions=new Map();
const commPairs=new Map(),observedConnections=new Map();
let commRefreshTimer=null,planetarium=null,planetSvg=null,planetMotion=null;
const miniMotion={spawnEdges:[]};
let miniMode='network';
const keepMailLinks=true,historyPairs=new Map(),telemetrySim={mounted:false};
function peerPreviewEnabled(){return false;}
const miniAppearance={ringGap:4};
const MINI_PORTRAIT_CLEARANCE=17;
const requests=[],events=[],handlers=new Map();
let reply={spawn:[],edges:[]},responseOK=true,responseError=false;
const OC={lineageHue:new Map(),get lineageParent(){return lineageParent;},
  get communicationEdges(){return communicationEdges;}};
const window={OC};
class Element{
  constructor(tag){this.tag=tag;this.children=[];this.attrs={};this.dataset={};
    this.classList={contains:name=>(this.attrs.class||'').split(' ').includes(name),
      toggle:(name,on)=>{const classes=new Set((this.attrs.class||'').split(' ').filter(Boolean));
        on?classes.add(name):classes.delete(name);this.attrs.class=[...classes].join(' ');}};
  }
  setAttribute(key,value){this.attrs[key]=String(value);
    if(key.startsWith('data-'))this.dataset[key.slice(5)]=String(value);}
  getAttribute(key){return this.attrs[key]??null;}
  appendChild(child){this.children.push(child);return child;}
  replaceChildren(...children){this.children=children;}
  querySelectorAll(selector){const result=[];
    for(const child of this.children){if(child.classList.contains(selector.slice(1)))result.push(child);
      result.push(...child.querySelectorAll(selector));}return result;}
}
const miniSvg=new Element('svg');
const document={hidden:false,createElementNS:(_,tag)=>new Element(tag),
  addEventListener:(name,fn)=>{if(!handlers.has(name))handlers.set(name,[]);handlers.get(name).push(fn);},
  dispatchEvent:event=>{events.push(event.type);for(const fn of handlers.get(event.type)||[])fn(event);}};
class CustomEvent{constructor(type,options={}){this.type=type;this.detail=options.detail;}}
const networkOverlay={classList:{contains:()=>false}};
function assignLineageHues(){}
let scopeUpdates=0;
function observeMailNodeScope(){scopeUpdates++;}
async function observeMailNodeFailure(){}
function rememberEdgeSubjects(){}
function focusedEdgeKey(){return null;}
function restoreEdgeFocus(){}
function appendMailEdge(layer,edge){layer.appendChild(edge);}
function commLayerOf(target){return target.querySelectorAll(".orrery-comm-layer")[0];}
function commPathBetween(){return {d:"M0 0L1 1"};}
function miniParallelOffsets(){return new Map();}
function updateSurfaceGeometry(){}
function syncMiniEdgeSubject(){}
function drawSpawnEdges(target,layout){
  miniMotion.spawnEdges=[];
  layout.parentOf.forEach((parent,child)=>{const e=svgEl("path",{class:"orrery-spawn-edge","data-parent":parent,"data-child":child});target.appendChild(e);miniMotion.spawnEdges.push(e);});
}
function setTimeout(){return 1;}
function clearTimeout(){}
async function fetch(url){requests.push(url);if(responseError)throw Error('offline');
  return {ok:responseOK,json:async()=>reply};}
function renderMini(){
  const layout=layoutAgents(liveAgents,MINI);miniPositions=layout.positions;
  miniMotion.layoutDimensions={...MINI,width:layout.width,height:layout.height};
  miniSvg.replaceChildren();drawSpawnEdges(miniSvg,layout,false);
  miniSvg.appendChild(svgEl('g',{class:'orrery-comm-layer'}));
  renderCommLayer(miniSvg,miniPositions,miniMotion.layoutDimensions);
}
function renderPlanetarium(){}
function receiveMail(messages){recordMessages(messages);renderMini();}
function roster(names){currentAgents=names.map(name=>({name,act_state:'work'}));
  document.dispatchEvent(new CustomEvent('oc:agents',{detail:{agents:currentAgents}}));}
function mail(from,to,age=0){document.dispatchEvent(new CustomEvent('oc:mail',{
  detail:{messages:[{sender:from,recipients:[to],ts:clock-age}]}}));}
function lineageScreenLayout(){
  // The full screen is bridge/lineage_view.js (upstream #528): parents above
  // children, agents without a family small below the line; Mail is not laid out.
  const plan=OrreryLineage.layout(liveAgents.map(agent=>agent.name),lineageParent);
  return {width:plan.width,height:plan.height,dimensions:PLANET,roots:plan.roots,loners:plan.loners,
    positions:[...plan.positions].map(([name,p])=>({name,x:p.x,y:p.y,loner:p.loner}))};
}
function layout(surface='MINI'){
  const dimensions=surface==='MINI'?MINI:PLANET;
  const result=layoutAgents(liveAgents,dimensions);
  return {width:result.width,height:result.height,dimensions,
    components:result.components,singletons:result.singletons,parentOf:[...result.parentOf],
    positions:[...result.positions].map(([name,p])=>({name,x:p.x,y:p.y,component:p.component}))};
}
function lines(){return miniSvg.querySelectorAll('.orrery-comm-edge').map(el=>({
  a:el.dataset.a,b:el.dataset.b,opacity:Number(el.getAttribute('stroke-opacity')),
  life:Number(el.dataset.life)}));}
function spawnLines(){return miniSvg.querySelectorAll('.orrery-spawn-edge').map(el=>({
  parent:el.dataset.parent,child:el.dataset.child,active:el.classList.contains('mail-live')}));}
function topology(){return {parentOf:[...lineageParent],edges:communicationEdges,
  events:events.filter(name=>name==='oc:graph').length};}
"""


def run_js(script):
    if not NODE:
        raise unittest.SkipTest("node not installed")
    view = (BRIDGE / "orrery_view.js").read_text()
    cockpit = (BRIDGE / "cockpit.html").read_text()
    snippets = [
        "const SVG_NS='http://www.w3.org/2000/svg';",
        section(view, "const MINI=", "const MINI_HEIGHT_KEY="),
        section(view, "const PLANET=", "const MAX_QUEUED_COMETS="),
        section(view, "function svgEl(", "function stateOf("),
        section(view, "function buildForest(", "function fitMiniTree("),
        section(view, "function recipientNames(", "function rememberEdgeSubjects("),
        section(view, "function recordMessages(", "function renderMailHistory("),
        section(view, "function isLineagePair(", "async function seedRecentMail("),
        section(view, "document.addEventListener('oc:agents'", "document.addEventListener('oc:agent-action'"),
        section(cockpit, "async function pollGraph(){", "function assignLineageHues("),
    ]
    # The harness declares its own `window`; load lineage_view.js after it.
    program = (HARNESS + "\nconst OrreryLineage=require(%s);\n" % json.dumps(str(BRIDGE / "lineage_view.js"))
               + "\n".join(snippets))
    program += "\n(async()=>{" + script + "})().then(value=>console.log(JSON.stringify(value)))"
    program += ".catch(error=>{console.error(error.stack);process.exitCode=1;});"
    result = subprocess.run([NODE], input=program, text=True, capture_output=True, timeout=20)
    if result.returncode:
        raise AssertionError(result.stderr)
    return json.loads(result.stdout)


class NetworkConnectivityTests(unittest.TestCase):
    def test_live_roster_lineage_recovers_missing_graph_and_overrides_stale_parent(self):
        result = run_js("""
          lineageParent=new Map([['Child','Old'],['Root','Old'],['Legacy','Root']]);
          const agents=[
            {name:'Root',parent_state:'top'},
            {name:'Child',parent_state:'child',parent_agent:'Root'},
            {name:'Legacy'},
            {name:'Old',parent_state:'top'},
          ];
          currentAgents=agents;
          document.dispatchEvent(new CustomEvent('oc:agents',{detail:{agents}}));
          const subset=()=>[...telemetryNetworkSubset(liveAgents,'Root',2).distances.keys()].sort();
          const before={spawn:spawnLines(),subset:subset()};
          reply={spawn:[],edges:[]};await pollGraph();
          return {before,after:{spawn:spawnLines(),subset:subset()}};
        """)
        assert {(x["parent"], x["child"]) for x in result["before"]["spawn"]} == {
            ("Root", "Child"), ("Root", "Legacy")}
        assert result["before"]["subset"] == ["Child", "Legacy", "Root"]
        assert [(x["parent"], x["child"]) for x in result["after"]["spawn"]] == [
            ("Root", "Child")]
        assert result["after"]["subset"] == ["Child", "Root"]

    def test_live_six_agents_share_a_component_without_inventing_parents(self):
        result = run_js("""
          lineageParent=new Map([['LivelyCurie','PlumEdison'],['MistyPauling','PlumEdison']]);
          communicationEdges=['AstuteKepler','BriskMaxwell','JadeEinstein'].map(target=>({source:'PlumEdison',target}));
          roster(['PlumEdison','LivelyCurie','MistyPauling','AstuteKepler','BriskMaxwell','JadeEinstein']);
          return {mini:layout(),planet:lineageScreenLayout(),lines:lines(),spawn:spawnLines()};
        """)
        expected = sorted(["PlumEdison", "LivelyCurie", "MistyPauling", "AstuteKepler", "BriskMaxwell", "JadeEinstein"])
        surface = result["mini"]
        self.assertEqual(surface["components"], [expected])
        self.assertEqual(surface["singletons"], [])
        self.assertEqual(sorted(surface["parentOf"]), [["LivelyCurie", "PlumEdison"], ["MistyPauling", "PlumEdison"]])
        self.assertEqual(len({p["component"] for p in surface["positions"]}), 1)
        # Lineage full screen: Mail does not join families, so the two children
        # hang under the root and the three Mail-only agents stay small below,
        # with every one of the six on the screen exactly once.
        planet = result["planet"]
        self.assertEqual(planet["roots"], ["PlumEdison"])
        self.assertEqual(sorted(planet["loners"]), ["AstuteKepler", "BriskMaxwell", "JadeEinstein"])
        self.assertEqual(sorted(p["name"] for p in planet["positions"]), expected)
        spots = {p["name"]: p for p in planet["positions"]}
        self.assertEqual(spots["LivelyCurie"]["y"], spots["MistyPauling"]["y"])
        self.assertGreater(spots["LivelyCurie"]["y"], spots["PlumEdison"]["y"])
        self.assertEqual(len(result["lines"]), 3)
        self.assertEqual(len(result["spawn"]), 2)

    def test_hierarchy_keeps_lineage_ranks_and_isolated_roots_when_mail_changes(self):
        result = run_js("""
          lineageParent=new Map([['Flow','Opus'],['Input','Opus'],['Memory','Opus'],['Grandchild','Input']]);
          roster(['Audit','Opus','Reviewer','Flow','Input','Memory','Grandchild']);
          const coords=()=>Object.fromEntries([...layoutHierarchyAgents(liveAgents,MINI).positions].map(([name,{x,y}])=>[name,[x,y]]));
          const before=coords();
          communicationEdges=[{source:'Audit',target:'Opus'},{source:'Reviewer',target:'Opus'},
            {source:'Input',target:'Memory'}];
          const after=coords();
          const d={...MINI,width:400,height:300,captionWidths:new Map(),nodeScale:1};
          const focused=rankedMiniLayout(liveAgents,d);
          return {before,after,ranks:Object.fromEntries([...focused.positions].map(([name,p])=>[name,p.rank]))};
        """)
        self.assertEqual(result["before"], result["after"])
        xy = result["after"]
        self.assertEqual(xy["Flow"][1], xy["Input"][1])
        self.assertEqual(xy["Memory"][1], xy["Input"][1])
        self.assertLess(xy["Opus"][1], xy["Input"][1])
        self.assertLess(xy["Input"][1], xy["Grandchild"][1])
        self.assertLess(xy["Grandchild"][1], xy["Audit"][1])
        self.assertEqual(xy["Audit"][1], xy["Reviewer"][1])
        self.assertEqual(result["ranks"], dict(Audit=0, Opus=0, Reviewer=0, Flow=1,
                                               Input=1, Memory=1, Grandchild=2))

    def test_activity_expiry_keeps_connection_line_component_and_position(self):
        result = run_js("""
          roster(['Parent','Child','Peer']);lineageParent.set('Child','Parent');
          mail('Parent','Peer');mail('Parent','Child');
          const before={layout:layout(),lines:lines(),spawn:spawnLines()};
          clock+=95000;refreshCommEdges();
          return {before,after:{layout:layout(),lines:lines(),spawn:spawnLines()}};
        """)
        self.assertEqual(result["before"]["layout"], result["after"]["layout"])
        self.assertEqual(result["before"]["lines"][0]["life"], 1)
        self.assertEqual(result["after"]["lines"], [{"a": "Parent", "b": "Peer", "opacity": 0.2, "life": 0}])
        self.assertTrue(result["before"]["spawn"][0]["active"])
        self.assertFalse(result["after"]["spawn"][0]["active"])

    def test_old_mail_seeds_relationship_without_recent_activity(self):
        result = run_js("""
          roster(['A','B']);mail('A','B',300000);
          return {layout:layout(),lines:lines(),recent:commPairs.size};
        """)
        self.assertEqual(result["layout"]["components"], [["A", "B"]])
        self.assertEqual(result["layout"]["parentOf"], [])
        self.assertEqual(result["recent"], 0)
        self.assertEqual(result["lines"], [{"a": "A", "b": "B", "opacity": 0.2, "life": 0}])

    def test_verified_mcp_mail_edges_keep_distinct_identities(self):
        view = (BRIDGE / "orrery_view.js").read_text()
        sync = section(view, "function syncMailHistory(){",
                       "document.addEventListener('oc:mail-node-capability'")
        proof = section(view, "function planetariumServiceKey(", "function addLivePlanetariumServices(")
        result = run_js(proof + sync + r"""
          const miniViewport={clientWidth:320,clientHeight:260};
          let historyRequest=null,historyTimer=null,externalMailGraphNodes=[],historyPairs=new Map();
          const id='00000000-0000-4000-8000-000000000001';
          const external=key=>({name:'FixtureMCP',node_kind:'external_mcp',mail_instance_id:id,mail_agent_id:key});
          const terminal={name:'FixtureMCP',category:'agent',running:true};
          const observer={name:'FixtureObserver',category:'agent',running:true};
          const edge={source:'FixtureMCP',target:'FixtureObserver',count:1};
          async function inspect(nodes, agents){
            liveAgents=agents;
            historyTimer=null;reply={nodes,edges:[edge]};
            syncMailHistory();
            for(let i=0;i<25&&historyRequest;i++)await Promise.resolve();
            if(historyRequest)throw Error('fixture did not settle');
            const seen=externalMailGraphNodes.map(row=>({key:row.name,id:row.mailNodeTarget.mail_agent_id}));
            miniPositions=new Map([...agents.map(row=>row.name),...seen.map(row=>row.key)]
              .map((name,i)=>[name,{x:12+25*i,y:40}]));
            communicationEdges=[edge];
            renderCommLayer(miniSvg,miniPositions,MINI);
            return {seen,links:lines().map(({a,b})=>[a,b])};
          }
          return {unique:await inspect([external(7)],[observer]),
                  terminalCollision:await inspect([external(7),terminal],[observer,terminal]),
                  externalCollision:await inspect([external(7),external(8)],[observer]),
                  recovered:await inspect([external(7)],[observer]),
                  requestCount:requests.length,
                  allFakeSource:requests.every(u=>u==='/telemetry/graph?days=1')};
        """)
        key = 'External MCP ["00000000-0000-4000-8000-000000000001",7]'
        self.assertEqual(result["unique"], {"seen": [{"key": key, "id": 7}],
                                            "links": [[key, "FixtureObserver"]]})
        self.assertEqual(result["terminalCollision"], {"seen": [{"key": key, "id": 7}], "links": []})
        self.assertEqual(result["externalCollision"]["links"], [])
        self.assertEqual([row["id"] for row in result["externalCollision"]["seen"]], [7, 8])
        self.assertEqual(result["recovered"], result["unique"])
        self.assertEqual(result["requestCount"], 4)
        self.assertTrue(result["allFakeSource"])

    def test_communication_only_chain_respects_hops_and_keeps_an_isolate_separate(self):
        result = run_js("""
          communicationEdges=[{source:'A',target:'B'},{source:'B',target:'C'},{source:'C',target:'D'}];
          roster(['A','B','C','D','Unrelated']);
          return {layout:layout(),one:[...telemetryNetworkSubset(liveAgents,'A',1).distances.keys()].sort(),
            two:[...telemetryNetworkSubset(liveAgents,'A',2).distances.keys()].sort(),
            three:[...telemetryNetworkSubset(liveAgents,'A',3).distances.keys()].sort()};
        """)
        self.assertEqual(result["layout"]["components"], [["A", "B", "C", "D"], ["Unrelated"]])
        self.assertEqual(result["layout"]["singletons"], ["Unrelated"])
        self.assertEqual(result["layout"]["parentOf"], [])
        self.assertEqual(result["one"], ["A", "B"])
        self.assertEqual(result["two"], ["A", "B", "C"])
        self.assertEqual(result["three"], ["A", "B", "C", "D"])

    def test_mail_between_spawn_trees_groups_them_without_changing_the_forest(self):
        result = run_js("""
          lineageParent=new Map([['AChild','ARoot'],['BChild','BRoot']]);
          communicationEdges=[{source:'AChild',target:'BChild'}];
          roster(['ARoot','AChild','BRoot','BChild','Unrelated']);
          return {layout:layout(),lines:lines()};
        """)
        self.assertEqual(result["layout"]["components"], [["AChild", "ARoot", "BChild", "BRoot"], ["Unrelated"]])
        self.assertEqual(result["layout"]["parentOf"], [["AChild", "ARoot"], ["BChild", "BRoot"]])
        self.assertEqual(result["layout"]["singletons"], ["Unrelated"])
        self.assertEqual(len(result["lines"]), 1)

    def test_duplicate_reversed_and_invalid_edges_do_not_duplicate_nodes_or_lines(self):
        result = run_js("""
          communicationEdges=[{source:'A',target:'B'},{source:'B',target:'A'},{source:'A',target:'B'},
            {source:'A',target:'A'},{source:'A',target:'Absent'},{source:3,target:'B'},null,{}];
          roster(['A','B','A']);mail('B','A');
          return {layout:layout(),lines:lines()};
        """)
        self.assertEqual(result["layout"]["components"], [["A", "B"]])
        self.assertEqual(len(result["layout"]["positions"]), 2)
        self.assertEqual(len(result["lines"]), 1)

    def test_removed_agents_have_no_lines_and_do_not_bridge_visible_components(self):
        result = run_js("""
          communicationEdges=[{source:'A',target:'Bridge'},{source:'Bridge',target:'B'}];
          roster(['A','Bridge','B']);mail('A','Bridge');
          roster(['A','B']);refreshCommEdges();
          return {layout:layout(),lines:lines(),subset:[...telemetryNetworkSubset(liveAgents,'A',3).distances.keys()]};
        """)
        self.assertEqual(result["layout"]["components"], [["A"], ["B"]])
        self.assertEqual(result["lines"], [])
        self.assertEqual(result["subset"], ["A"])

    def test_rejected_cyclic_parent_does_not_hide_a_real_communication_link(self):
        result = run_js("""
          lineageParent=new Map([['A','C'],['B','A'],['C','B']]);
          communicationEdges=[{source:'B',target:'C'}];
          roster(['A','B','C']);return {layout:layout(),lines:lines(),spawn:spawnLines()};
        """)
        self.assertEqual(len(result["spawn"]), 2)
        self.assertEqual(result["layout"]["components"], [["A", "B", "C"]])
        self.assertEqual(result["lines"], [{"a": "B", "b": "C", "opacity": 0.2, "life": 0}])

    def test_mail_observed_before_roster_survives_old_roster_and_late_graph(self):
        result = run_js("""
          roster(['A']);mail('A','NewChild');
          roster(['A']);reply={spawn:[],edges:[]};await pollGraph();
          roster(['A','NewChild']);
          return {layout:layout(),lines:lines()};
        """)
        self.assertEqual(result["layout"]["components"], [["A", "NewChild"]])
        self.assertEqual(len(result["lines"]), 1)
        self.assertEqual(result["layout"]["parentOf"], [])

    def test_departed_and_never_confirmed_endpoints_do_not_leave_ghost_connections(self):
        result = run_js("""
          roster(['A','B']);mail('A','B');roster(['A']);roster(['A','B']);
          const departed={layout:layout(),lines:lines()};
          roster(['A']);mail('A','NeverPresent');clock+=95000;roster(['A']);
          roster(['A','NeverPresent']);
          return {departed,unconfirmed:{layout:layout(),lines:lines()}};
        """)
        self.assertEqual(result["departed"]["layout"]["components"], [["A"], ["B"]])
        self.assertEqual(result["departed"]["lines"], [])
        self.assertEqual(result["unconfirmed"]["layout"]["components"], [["A"], ["NeverPresent"]])
        self.assertEqual(result["unconfirmed"]["lines"], [])

    def test_graph_request_predating_delivered_mail_cannot_erase_that_connection(self):
        result = run_js("""
          roster(['A','B']);let release;
          fetch=async()=>({ok:true,json:()=>new Promise(resolve=>{release=resolve;})});
          const pending=pollGraph();await Promise.resolve();
          mail('A','B');release({spawn:[],edges:[]});await pending;
          clock+=95000;refreshCommEdges();
          return {layout:layout(),lines:lines()};
        """)
        self.assertEqual(result["layout"]["components"], [["A", "B"]])
        self.assertEqual(result["lines"], [{"a": "A", "b": "B", "opacity": 0.2, "life": 0}])

    def test_graph_snapshot_order_and_duplicates_do_not_trigger_repeated_redraws(self):
        result = run_js("""
          roster(['A','B','C']);
          reply={spawn:[{source:'A',target:'B'}],edges:[{source:'A',target:'C'},{source:'C',target:'A'}]};
          await pollGraph();const first=topology();
          reply={spawn:[{source:'A',target:'B'},{source:'A',target:'B'}],edges:[{source:'C',target:'A'}]};
          await pollGraph();const repeated=topology();
          reply={spawn:[{source:'A',target:'B'}],edges:[{source:'B',target:'C'}]};
          await pollGraph();return {first,repeated,changed:topology(),requests};
        """)
        self.assertEqual(result["first"], result["repeated"])
        self.assertEqual(result["first"]["events"], 1)
        self.assertEqual(result["changed"]["events"], 2)
        self.assertEqual(result["first"]["edges"], [{"source": "A", "target": "C"}])
        self.assertTrue(all("topology_only=1" in url for url in result["requests"]))

    def test_failed_degraded_or_malformed_graph_keeps_last_successful_topology(self):
        result = run_js("""
          roster(['A','B']);reply={spawn:[{source:'A',target:'B'}],edges:[{source:'A',target:'B'}]};
          await pollGraph();const before=topology(),after=[];
          for(const bad of [null,{}, {spawn:[],edges:{bad:true}}, {spawn:[],edges:[],degraded:true},
            {spawn:[],edges:[],error:'unavailable'}]){
            reply=bad;await pollGraph();after.push(topology());
          }
          reply={spawn:[],edges:[]};responseOK=false;await pollGraph();after.push(topology());
          responseOK=true;responseError=true;await pollGraph();after.push(topology());
          return {before,after};
        """)
        self.assertEqual(result["after"], [result["before"]] * 7)

    def test_graph_time_notice_tracks_accepted_data_even_if_links_are_unchanged(self):
        self.assertTrue('id="graphTimeNotice" role="status" hidden' in (BRIDGE / "cockpit.html").read_text())
        result = run_js("""
          const writes=[],notice={get hidden(){return writes.at(-1)??true;},set hidden(v){writes.push(v);}};
          document.getElementById=id=>id==='graphTimeNotice'?notice:null;
          const clean={spawn:[],edges:[{source:'A',target:'B'}]};
          const partial={...clean,topology_only:true,degraded:true,
            timestamp_diagnostics:{invalid_count:1,fields:{'messages.created_ts':1}}};
          const visibility=[];
          for(reply of [clean,{...partial,edges:[]},partial,partial,{...partial,error:'offline'},clean]){
            await pollGraph();visibility.push(!notice.hidden);
          }
          return {writes,visibility,graph:topology(),scopeUpdates};
        """)
        self.assertEqual(result["visibility"], [False, False, True, True, True, False])
        self.assertEqual(result["writes"], [False, True])
        self.assertEqual(result["graph"], {"parentOf": [], "edges": [{"source": "A", "target": "B"}], "events": 1})
        self.assertEqual(result["scopeUpdates"], 2)

    def test_graph_accepts_only_usable_topology_with_bad_message_timestamps(self):
        result = run_js("""
          roster(['A','B','C']);reply={spawn:[{source:'A',target:'B'}],edges:[]};
          await pollGraph();
          const partial={degraded:true,topology_only:true,spawn:[{source:'B',target:'C'}],
            edges:[{source:'A',target:'C'}],
            timestamp_diagnostics:{invalid_count:1,fields:{'messages.created_ts':1}}};
          reply=partial;await pollGraph();const updated=topology(),after=[];
          await pollGraph();after.push(topology());
          for(const change of [{error:'unavailable'},{degraded:'true'},{topology_only:false},
            {timestamp_diagnostics:{invalid_count:0,fields:{}}},
            {timestamp_diagnostics:{invalid_count:2,fields:{'messages.created_ts':1,'agents.inception_ts':1}}},
            {timestamp_diagnostics:{invalid_count:2,fields:{'messages.created_ts':1}}},
            {spawn:[],edges:[]},{spawn:[],edges:[{source:'A',target:'A'}]},
            {spawn:[null]}]){
            reply={...partial,spawn:[{source:'C',target:'B'}],...change};
            await pollGraph();after.push(topology());
          }
          return {updated,after,scopeUpdates};
        """)
        self.assertEqual(result["updated"], {"parentOf": [["C", "B"]],
                         "edges": [{"source": "A", "target": "C"}], "events": 2})
        self.assertEqual(result["after"], [result["updated"]] * 10)
        self.assertEqual(result["scopeUpdates"], 1)

    def test_malformed_edge_rows_cannot_replace_good_topology_with_an_empty_graph(self):
        result = run_js("""
          roster(['A','B']);reply={spawn:[{source:'A',target:'B'}],edges:[{source:'A',target:'B'}]};
          await pollGraph();const before=topology(),after=[];
          for(const bad of [{spawn:[{source:'A'}],edges:[]}, {spawn:[],edges:[null]},
            {spawn:[],edges:[{source:42,target:'B'}]}]){
            reply=bad;await pollGraph();after.push(topology());
          }
          return {before,after};
        """)
        self.assertEqual(result["after"], [result["before"]] * 3)

    def test_dense_and_multiple_components_keep_portraits_and_captions_separate(self):
        result = run_js("""
          const cases=[];
          for(const shape of ['mixed','fan','chain','mail-only','two-trees']){
            lineageParent.clear();communicationEdges=[];observedConnections.clear();commPairs.clear();
            const names=Array.from({length:shape==='mixed'?7:24},(_,i)=>'Agent'+String(i).padStart(2,'0'));
            if(shape==='fan')names.slice(1).forEach(name=>lineageParent.set(name,names[0]));
            if(shape==='chain')names.slice(1).forEach((name,i)=>lineageParent.set(name,names[i]));
            if(shape==='mixed'){
              lineageParent.set(names[1],names[0]);lineageParent.set(names[2],names[0]);
              communicationEdges=names.slice(3,6).map(target=>({source:names[0],target}));
            }
            if(shape==='mail-only')communicationEdges=names.slice(1).map(target=>({source:names[0],target}));
            if(shape==='two-trees'){
              names.slice(1,11).forEach(name=>lineageParent.set(name,names[0]));
              names.slice(12,23).forEach(name=>lineageParent.set(name,names[11]));
              communicationEdges=[{source:names[4],target:names[19]}];
            }
            roster(names);
            cases.push({shape,surface:'MINI',...layout('MINI')});
            cases.push({shape,surface:'PLANET',...lineageScreenLayout()});
            const ringDimensions={...MINI,width:1100,height:850,captionWidths:new Map(),nodeScale:1};
            const network=telemetryMiniLayout(telemetryNetworkSubset(liveAgents,names[0],3),names[0],ringDimensions);
            cases.push({shape,surface:'NETWORK',width:network.width,height:network.height,dimensions:ringDimensions,
              positions:[...network.positions].map(([name,p])=>({name,x:p.x,y:p.y}))});
          }
          return cases;
        """)
        for surface in result:
            with self.subTest(shape=surface["shape"], surface=surface["surface"]):
                self.assertTrue(math.isfinite(surface["width"]) and math.isfinite(surface["height"]))
                dimensions = surface["dimensions"]
                boxes = []
                for position in surface["positions"]:
                    x, y = position["x"], position["y"]
                    self.assertTrue(math.isfinite(x) and math.isfinite(y))
                    box = (x - dimensions["captionWidth"] / 2, y - dimensions["nodeAbove"],
                           x + dimensions["captionWidth"] / 2,
                           y + dimensions["captionTop"] + dimensions["captionHeight"])
                    self.assertGreaterEqual(box[0], 0)
                    self.assertGreaterEqual(box[1], 0)
                    self.assertLessEqual(box[2], surface["width"] + 0.01)
                    self.assertLessEqual(box[3], surface["height"] + 0.01)
                    for other in boxes:
                        overlap = (box[0] < other[2] - 0.01 and other[0] < box[2] - 0.01 and
                                   box[1] < other[3] - 0.01 and other[1] < box[3] - 0.01)
                        self.assertFalse(overlap, (position["name"], box, other))
                    boxes.append(box)


if __name__ == "__main__":
    unittest.main()
