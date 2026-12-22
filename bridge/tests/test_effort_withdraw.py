"""Take back a reserved effort change with the real slider in isolated Chrome."""
import time,pytest
from test_conversation_review_regressions import cockpit,stable_roster

@pytest.mark.parametrize('action',['click','away-back','touch','enter','cancel'])
@pytest.mark.parametrize('reserved',[True,False])
def test_choosing_the_shown_level_withdraws_the_reservation(cockpit,action,reserved):
    js,wait,client,_,enable=cockpit
    client.call('Page.bringToFront')
    stable_roster(js)
    enable(count=1)
    js("""(()=>{
      conversationView.close();rosterAnnotationEpoch++;
      permissionApi=80;effortChangeSupported=true;
      window.person={...currentAgents[0],name:'ReviewFixture',running:true,category:'agent',efforts:['low','medium','high'],effort:'medium',
        effort_live:true,effort_source:'observed',session_action_revision:'a'.repeat(64)};
      liveRosterAgents=[person];currentAgents=[person];renderRoster();
      window.levelsSent=[];
      const prior=window.fetch;window.fetch=(url,opts)=>{
        if(String(url)==='/telemetry/session-action'){
          const {value}=JSON.parse(opts.body);levelsSent.push(value);
          return Promise.resolve(Response.json(value==='high'?{ok:true,reserved:true,tracked:true,value,pending:true}:{ok:true,cancelled:true,value:null}));
        }
        return prior(url,opts);
      };
      window.card=()=>showAgentDetail(tiles.get(person.name));card();
      window.range=()=>agentDetail.querySelector('input.effort-range');
    })()""")
    wait("range()?.getAttribute('aria-valuetext')==='medium'")
    def point(f,selector='range()'):
        return js("""(()=>{card();const el="""+selector+""";el.scrollIntoView({block:'center'});const r=el.getBoundingClientRect(),
            x=r.left+r.width*"""+str(f)+""", y=r.top+r.height/2; return [x,y,document.elementFromPoint(x,y)===el]})()""")
    def mouse(kind,xy,down):
        x,y,hit=xy
        assert hit,xy
        client.call('Input.dispatchMouseEvent',type=kind,x=x,y=y,button='left',buttons=1 if down else 0,clickCount=1)
    def click(xy):
        mouse('mousePressed',xy,True)
        mouse('mouseReleased',xy,False)
        time.sleep(.17)
    if action=='cancel' and not reserved:
        pytest.skip('There is no Cancel button without a reservation')
    if reserved:
        click(point(.95))
        wait("levelsSent.length===1&&!effortBusy.size")
        js("""person.effort_reservation={state:'reserved',value:'high'};
             liveRosterAgents=[person];currentAgents=[person];renderRoster();card()""")
        wait("range()?.getAttribute('aria-valuetext')==='medium'")
        assert js("!!agentDetail.querySelector('[data-effort-withdraw]')")
    mid=point(.5)
    if action=='cancel':
        click(point(.5,"agentDetail.querySelector('[data-effort-withdraw]')"))
    elif action=='away-back':
        left=point(.05)
        mouse('mousePressed',mid,True);mouse('mouseMoved',left,True);mouse('mouseMoved',mid,True);mouse('mouseReleased',mid,False)
    elif action=='enter':
        js("card();range().focus()")
        client.call('Input.dispatchKeyEvent',type='keyDown',key='Enter',code='Enter',windowsVirtualKeyCode=13)
        client.call('Input.dispatchKeyEvent',type='keyUp',key='Enter',code='Enter',windowsVirtualKeyCode=13)
    elif action=='touch':
        client.call('Emulation.setTouchEmulationEnabled',enabled=True)
        client.call('Input.dispatchTouchEvent',type='touchStart',touchPoints=[{'x':mid[0],'y':mid[1]}])
        client.call('Input.dispatchTouchEvent',type='touchEnd',touchPoints=[])
    else:click(mid)
    time.sleep(.2)
    result=js("[levelsSent,range()?.getAttribute('aria-valuetext')]")
    expected=['high',None if action=='cancel' else 'medium'] if reserved else []
    assert result[0]==expected

