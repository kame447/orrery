"""Capture fork #88 with anonymous fixture agents for upstream issue #657."""
import base64
from pathlib import Path
import time
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "bridge/tests"))

from test_cockpit_tour import tour_browser
from test_mini_orrery_selection import mini_browser, serve_cockpit_assets

OUTPUT = Path(__file__).resolve().parent


def test_capture_lineage_mail_example(serve_cockpit_assets, mini_browser):
    client, evaluate = mini_browser
    client.call("Emulation.setDeviceMetricsOverride", width=1600, height=1000, deviceScaleFactor=1, mobile=False)
    result = evaluate("""(async()=>{
      const root='Coordinator',peers=['Audit','Review'],
        workers=['WorkerA','WorkerB','WorkerC','WorkerD'],unmailed='WorkerE';
      const names=[root,...peers,...workers,unmailed];
      currentAgents=names.map(name=>({name,category:'agent',running:true,act_state:'wait',
        provider:'openai',parent_state:workers.includes(name)||name===unmailed?'child':'top',
        parent_agent:workers.includes(name)||name===unmailed?root:null}));
      OC.lineageParent.clear();
      document.dispatchEvent(new CustomEvent('oc:agents',{detail:{agents:currentAgents}}));
      setMiniViewMode('orrery');
      setMiniMailLinks('recent');
      const originalFetch=window.fetch;
      window.fetch=(url,...args)=>url==='/telemetry/graph?days=1'
        ?Promise.resolve(new Response(JSON.stringify({edges:[...peers,...workers].flatMap(name=>[
          {source:root,target:name,count:2},{source:name,target:root,count:3}
        ])}))) : originalFetch(url,...args);
      setMiniMailLinks('keep');
      document.getElementById('miniLineageMailLines').click();
      const svg=document.getElementById('orrery');
      for(let i=0;i<100&&svg.querySelectorAll('.lineage-mail-layer .orrery-mail-edge').length<6;i++)
        await new Promise(r=>setTimeout(r,20));
      OrreryRail.openFullGraph();
      return {mini:svg.querySelectorAll('.lineage-mail-layer .orrery-mail-edge').length,
        full:document.querySelectorAll('.planetarium-svg .lineage-mail-layer .orrery-mail-edge').length};
    })()""")
    assert result == {"mini": 6, "full": 6}, result
    evaluate("document.fonts.ready")
    evaluate("document.activeElement.blur()")
    time.sleep(.5)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    clip = evaluate("(()=>{const r=document.querySelector('.planetarium-panel').getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:Math.min(r.height,500),scale:1}})()")
    image = client.call("Page.captureScreenshot", format="png", fromSurface=True, clip=clip)
    (OUTPUT / "lineage-mail-fork88.png").write_bytes(base64.b64decode(image["data"]))
    print(evaluate("""(()=>{
      const rect=element=>{const r=element.getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height}};
      return {mini:rect(document.getElementById('miniGraphViewport')),full:rect(document.querySelector('.planetarium-svg'))};
    })()"""))
