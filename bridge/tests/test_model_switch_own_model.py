"""The model window switches models. The effort alone of the agent's own model is not changed there."""
import json

import pytest

from test_model_switch_browser import ALL_FAMILIES_CATALOG, TWO_HARNESSES, page  # noqa: F401
from test_conversation_submissions import cockpit  # noqa: F401

SHOWN = """[document.getElementById('spawnSwitchUse').disabled,effortChoices.getClientRects().length>0]"""


@pytest.mark.parametrize("state", ["wait", "work"])
def test_only_another_model_offers_an_effort_and_use(page, state):  # noqa: F811
    js, wait = page
    js(ALL_FAMILIES_CATALOG)
    js(f"""Object.assign(currentAgentNamed(activeSession()),{{history_session_id:'fixture-history',act_state:{json.dumps(state)},
      provider:'anthropic',locality:'cloud',program:'claude-code',model_id:'claude-model-2',effort:'low'}});
      openModelSwitch(activeSession(),document.querySelector('.scr-head .pane-heading'));0""")
    wait("selModel==='claude-model-2'")
    assert js(SHOWN) == [True, False]
    js("document.querySelector('#modelChoices input[value=claude-model-3]').click();0")
    assert js(SHOWN) == [False, True]
    js("document.querySelector('#modelChoices input[value=claude-model-2]').click();0")
    assert js(SHOWN) == [True, False]
    js("document.getElementById('spawnSwitchUse').click();0")
    assert js("[S.length,spawnOverlay.classList.contains('on')]") == [0, True]
    js("closeSpawnModal();openSpawnModal();0")  # A new agent always chooses its effort.
    wait("!effortRow.hidden")
    assert js("spawnOverlay.classList.contains('spawn-own-model')") is False


def test_the_same_model_on_another_harness_can_be_used(page):  # noqa: F811
    js, wait = page
    js("{" + TWO_HARNESSES + """const real=window.fetch;window.fetch=async(url,...args)=>String(url)==='/telemetry/spawn-catalog'?
        Response.json({dirs:[],naming:{adjectives:[],scientists:[],taken:[]},providers:[{id:'deepseek',label:'DeepSeek',models:models.map(([id,harnesses],i)=>({id,display_name:id,default:!i,harnesses}))}]}):real(url,...args);}
      Object.assign(currentAgentNamed(activeSession()),{provider:'deepseek',locality:'cloud',model:'deepseek-b',model_id:'deepseek-b',effort:null,
        history_session_id:'fixture-history',harness_kind:'hermes',program:'hermes'});
      openModelSwitch(activeSession(),document.querySelector('.scr-head .pane-heading'));0""")
    wait("!spawnModelSheet.hidden&&switchChoice()?.value.model==='deepseek-b'")
    use = "document.getElementById('spawnSwitchUse').disabled"
    assert js(use) is True
    js("spawnHarnesses.querySelector('[data-harness=dsh]').click();0")
    assert js(use) is False
    js("spawnHarnesses.querySelector('[data-harness=hermes]').click();0")
    assert js(use) is True
