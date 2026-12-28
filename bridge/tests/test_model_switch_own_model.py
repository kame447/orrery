"""Switching may keep the current model, change harness, or choose a different model."""
import json

import pytest

from test_model_switch_browser import ALL_FAMILIES_CATALOG, TWO_HARNESSES, page  # noqa: F401
from test_conversation_submissions import cockpit  # noqa: F401

SHOWN = """[document.getElementById('spawnSwitchUse').disabled,effortChoices.getClientRects().length>0]"""
CHOOSE = "[...document.querySelectorAll('#modelChoices input')].find(input=>input.closest('label').textContent.includes('%s')).click();0"


@pytest.mark.parametrize("state", ["wait", "work"])
def test_current_and_other_models_keep_effort_and_use(page, state):  # noqa: F811
    js, wait = page
    js(ALL_FAMILIES_CATALOG)
    js(f"""Object.assign(currentAgentNamed(activeSession()),{{history_session_id:'fixture-history',act_state:{json.dumps(state)},
      provider:'anthropic',locality:'cloud',program:'claude-code',model_id:'claude-model-2',effort:'low'}});
      openModelSwitch(activeSession(),document.querySelector('.scr-head .pane-heading'));0""")
    wait("selModel==='claude-model-2'")
    assert js(SHOWN) == [False, True]
    js("document.querySelector('#modelChoices input[value=claude-model-3]').click();0")
    assert js(SHOWN) == [False, True]
    js("document.querySelector('#modelChoices input[value=claude-model-2]').click();0")
    assert js(SHOWN) == [False, True]
    js("document.getElementById('spawnSwitchUse').click();0")
    wait("S.length===1&&!spawnOverlay.classList.contains('on')")
    assert js("[S[0].model,S[0].check_only]") == ["claude-model-2", True]
    js("openSpawnModal();0")  # A new agent always chooses its effort.
    wait("!effortRow.hidden")
    assert js("spawnSwitch===null&&document.getElementById('spawnSwitchFoot').hidden")


def test_the_same_model_on_another_harness_can_be_used(page):  # noqa: F811
    js, wait = page
    js("{" + TWO_HARNESSES + """const real=window.fetch;window.fetch=async(url,...args)=>String(url)==='/telemetry/spawn-catalog'?
        Response.json({dirs:[],naming:{adjectives:[],scientists:[],taken:[]},providers:[{id:'deepseek',label:'DeepSeek',models:models.map(([id,harnesses],i)=>({id,display_name:id,default:!i,harnesses}))}]}):real(url,...args);}
      Object.assign(currentAgentNamed(activeSession()),{provider:'deepseek',locality:'cloud',model:'deepseek-b',model_id:'deepseek-b',effort:null,
        history_session_id:'fixture-history',harness_kind:'hermes',program:'hermes'});
      openModelSwitch(activeSession(),document.querySelector('.scr-head .pane-heading'));0""")
    wait("!spawnModelSheet.hidden&&switchChoice()?.value.model==='deepseek-b'")
    selected = "[switchChoice().value.harness,document.getElementById('spawnSwitchUse').disabled]"
    assert js(selected) == ["hermes", False]
    js("spawnHarnesses.querySelector('[data-harness=dsh]').click();0")
    assert js(selected) == ["dsh", False]
    js("spawnHarnesses.querySelector('[data-harness=hermes]').click();0")
    assert js(selected) == ["hermes", False]


# The names that Telemetry gives: a running Codex is "codex", its place in the list is "codex-cli",
# and Gemini has one ID for each effort of the same model.
CODEX = dict(provider="openai", harness_kind="codex", program="codex-cli", model_id="gpt-6.1", effort="low")
GEMINI = dict(provider="google", harness_kind="antigravity", program="antigravity", model_id="neon-low", effort="low")
LISTS = """{const route=(id,efforts)=>[{id,label:id,available:true,default:true,efforts,default_effort:'high',effort_required:id==='antigravity'}],
    levels=['low','high'],real=window.fetch;
  window.fetch=async(url,...args)=>String(url)==='/telemetry/spawn-catalog'?Response.json({dirs:[],naming:{adjectives:[],scientists:[],taken:[]},providers:[
      {id:'codex',label:'Codex',program:'codex-cli',efforts:levels,models:['gpt-6.0','gpt-6.1'].map((id,i)=>({id,display_name:id,default:!i,harnesses:route('codex-cli',levels)}))},
      {id:'gemini',label:'Antigravity',program:'antigravity',efforts:levels,models:['neon-high','neon-low','carbon-high'].map((id,i)=>({id,display_name:id,default:!i,harnesses:route('antigravity',levels)}))}]}):
    String(url).includes('/view/spawn')?Response.json({ok:true,machine:'peer-fixture',configurable:true,launch_choices:1,
      models:[['codex','gpt-6.0','gpt-6.0','codex-cli'],['codex','gpt-6.1','gpt-6.1','codex-cli'],['gemini','neon-high','neon','antigravity'],['gemini','carbon-high','carbon','antigravity']]
        .map(([provider,model,label,harness],i)=>({provider,model,label,default:!i,harnesses:route(harness,levels)})),
      directories:[{path:'/tmp/work',label:'work',exists:true}]}):real(url,...args);
  loadSpawnMachines=async()=>{};acquireRemoteTerminalSession=async()=>({epoch:'e'});}0"""


@pytest.mark.parametrize("row, own, other", [(CODEX, "gpt-6.1", "gpt-6.0"), (GEMINI, "neon", "carbon")], ids=["codex", "gemini"])
@pytest.mark.parametrize("far", [False, True], ids=["this-machine", "another-machine"])
def test_current_and_other_choices_on_local_and_peer_catalogs(page, row, own, other, far):  # noqa: F811
    js, wait = page
    js(LISTS)
    row = json.dumps(dict(row, locality="cloud", running=True, act_state="wait", history_session_id="fixture-history"))
    if far:
        js(f"openRemoteAgentTab({{...{row},name:'FarFixture',isLocal:false,history_binding:'bound'}},{{slug:'peer-fixture',name:'Peer Fixture'}});0")
        wait("activeRemoteSession!==null&&remoteTabs.has(activeRemoteSession)")
        js("openModelSwitch(activeRemoteSession,document.querySelector('.scr-head .pane-heading'));0")
        wait("spawnRemoteCatalog!==null&&!spawnModelSheet.hidden&&!!document.querySelector('#modelChoices input')")
        # That list has one entry for all efforts of a Gemini model, so the window can start on another one.
        js("document.querySelector('#providerTabs [data-family=%s]').click();0" % ("gemini" if own == "neon" else "codex"))
    else:
        js(f"Object.assign(currentAgentNamed(activeSession()),{row});"
           "openModelSwitch(activeSession(),document.querySelector('.scr-head .pane-heading'));0")
        wait("!spawnModelSheet.hidden&&!!document.querySelector('#modelChoices input:checked')")
    for selected in (own, other, own):
        js(CHOOSE % selected)
        assert js(SHOWN) == [False, True]
        assert js("switchChoice().value.model").startswith(selected)
        assert js("S.length") == 0
