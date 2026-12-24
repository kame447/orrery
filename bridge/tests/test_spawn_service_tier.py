"""NEW AGENT offers a Codex speed only where the catalog lists one (Telemetry #324)."""
from test_cockpit_tour import tour_browser  # noqa: F401


def test_speed_is_offered_only_when_listed_and_is_never_preselected(tour_browser):
    _, evaluate = tour_browser
    assert evaluate("""(async()=>{
      const harnesses=[{id:'codex-cli',available:true,default:true}];
      spawnOverlay.classList.add('on');
      prepareSpawnForm(null,'Fixture task');
      spawnDirPath='/fixture/repo';
      spawnCatalog={providers:[{id:'codex',label:'Codex',harnesses,
        models:[{id:'gpt-fast',default:true},{id:'gpt-plain'}],
        model_service_tiers:{'gpt-fast':[{id:'priority',name:'Fast'}]}}],dirs:[]};
      renderProviderTabs();
      const read=()=>({line:!effortLine.hidden,hidden:spawnSpeed.hidden,
        buttons:[...spawnSpeed.children].map(b=>[b.textContent,b.getAttribute('aria-pressed')]),
        sent:spawnPayloadFromForm().service_tier??null,has:'service_tier' in spawnPayloadFromForm()});
      const pick=id=>{const input=modelChoices.querySelector('[value="'+id+'"]');input.checked=true;
        input.dispatchEvent(new Event('change'));};
      pick('gpt-fast');
      const initial=read();
      spawnSpeed.firstElementChild.click();
      renderProviderTabs(true);
      const chosen=read();
      spawnSpeed.firstElementChild.click();
      const off=read();
      spawnSpeed.firstElementChild.click();
      pick('gpt-plain');
      const plain=read();
      pick('gpt-fast');
      return {initial,chosen,off,plain,back:read()};
    })()""") == {
        'initial': {'line': True, 'hidden': False, 'buttons': [['Fast', 'false']], 'sent': None, 'has': False},
        'chosen': {'line': True, 'hidden': False, 'buttons': [['Fast', 'true']], 'sent': 'priority', 'has': True},
        'off': {'line': True, 'hidden': False, 'buttons': [['Fast', 'false']], 'sent': None, 'has': False},
        'plain': {'line': False, 'hidden': True, 'buttons': [], 'sent': None, 'has': False},
        'back': {'line': True, 'hidden': False, 'buttons': [['Fast', 'false']], 'sent': None, 'has': False},
    }


def test_speed_is_level_with_the_effort_slider(tour_browser):
    _, evaluate = tour_browser
    assert evaluate("""(()=>{
      spawnOverlay.classList.add('on');
      prepareSpawnForm(null,'Fixture task');
      spawnCatalog={providers:[{id:'codex',label:'Codex',efforts:['low','medium','high'],
        harnesses:[{id:'codex-cli',available:true,default:true}],models:[{id:'gpt-fast',default:true}],
        model_service_tiers:{'gpt-fast':[{id:'priority',name:'Fast'},{id:'flex',name:'Flex'}]}}],dirs:[]};
      renderProviderTabs();spawnModelSheet.hidden=false;
      const middle=element=>{const {y,height}=element.getBoundingClientRect();return height&&y+height/2;};
      const slider=middle(effortChoices.querySelector('input'));
      return slider>0&&[...spawnSpeed.children].map(button=>Math.abs(middle(button)-slider)<=1);
    })()""") == [True, True]
