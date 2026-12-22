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
      const read=()=>({hidden:spawnSpeedField.hidden,value:spawnSpeed.value,
        sent:spawnPayloadFromForm().service_tier??null,has:'service_tier' in spawnPayloadFromForm()});
      const pick=id=>{const input=modelChoices.querySelector('[value="'+id+'"]');input.checked=true;
        input.dispatchEvent(new Event('change'));};
      pick('gpt-fast');
      const initial={...read(),options:[...spawnSpeed.options].map(o=>o.textContent)};
      spawnSpeed.value='priority';
      renderProviderTabs(true);
      const chosen=read();
      pick('gpt-plain');
      const plain=read();
      pick('gpt-fast');
      return {initial,chosen,plain,back:read()};
    })()""") == {
        'initial': {'hidden': False, 'value': '', 'sent': None, 'has': False,
                    'options': ['Speed: default', 'Speed: Fast']},
        'chosen': {'hidden': False, 'value': 'priority', 'sent': 'priority', 'has': True},
        'plain': {'hidden': True, 'value': '', 'sent': None, 'has': False},
        'back': {'hidden': False, 'value': '', 'sent': None, 'has': False},
    }
