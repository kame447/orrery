import json

import pytest

from test_cockpit_tour import tour_browser
from test_spawn_draft import BOOTSTRAP, CATALOG, REOPEN, reload_with_fixture


@pytest.mark.parametrize('family', ['claude', 'codex'])
@pytest.mark.parametrize('browser_modes', [False, True])
def test_gemini_web_is_opt_in_and_preserves_other_tools(tour_browser, family, browser_modes):
    _, evaluate = tour_browser
    evaluate(BOOTSTRAP)
    result = evaluate("""(async()=>{
      const original=window.fetch;
      const catalog={...CATALOG,...(MODES?{computer_modes:['off','view','control'],
        browser_modes:{'claude-code':['off','temporary','personal'],codex:['off','temporary','personal']}}:{})};
      window.fetch=(input,options)=>new URL(input,location.href).pathname==='/telemetry/spawn-catalog'
        ?Promise.resolve(Response.json(catalog)):original(input,options);
      openSpawnModal();await loadSpawnCatalog();
      providerTabs.querySelector('[data-family="FAMILY"]').click();
      const before=spawnToolOptions(),visible=!spawnGeminiWebOption.hidden;
      const wasChecked=spawnGeminiWeb.checked;
      spawnGeminiWeb.click();
      const enabled=spawnToolOptions();
      spawnGeminiWeb.click();
      return {before,enabled,after:spawnToolOptions(),visible,wasChecked};
    })()""".replace('CATALOG', json.dumps(CATALOG)).replace('MODES', json.dumps(browser_modes))
                      .replace('FAMILY', family))
    assert result['visible'] and not result['wasChecked']
    expected = result['before']
    assert result['after'] == expected
    expected['tools']['mcp'] = [*expected['tools'].get('mcp', []), 'gemini-web']
    assert result['enabled'] == expected


def test_gemini_web_draft_survives_dismissal_and_reload(tour_browser):
    client, evaluate = tour_browser
    evaluate(BOOTSTRAP)
    enabled = evaluate("""(async()=>{
      openSpawnModal();await loadSpawnCatalog();
      chooseSpawnDir('/workspace');
      spawnTask.value='Review this with Gemini Web';
      spawnGeminiWeb.click();
      const result=spawnPayloadFromForm();closeSpawnModal();return result;
    })()""")
    assert 'gemini-web' in enabled['tools']['mcp']
    assert evaluate(REOPEN) == enabled
    reload_with_fixture(client, evaluate)
    assert evaluate(REOPEN) == enabled
    assert evaluate('spawnGeminiWeb.checked')
    evaluate('spawnDiscardDraft.click()')
    assert not evaluate('spawnGeminiWeb.checked')
    assert 'gemini-web' not in evaluate('spawnToolOptions().tools.mcp||[]')


def test_old_draft_keeps_browser_and_computer_choices_without_enabling_gemini_web(tour_browser):
    _, evaluate = tour_browser
    evaluate(BOOTSTRAP)
    result = evaluate("""(async()=>{
      writeSpawnDraft(JSON.stringify({task:'Old draft',selection:{family:'claude',
        provider:'claude',model:'claude-fixture',harness:'claude-code',tools:[false,false]}}));
      openSpawnModal();await loadSpawnCatalog();
      return {gemini:spawnGeminiWeb.checked,computer:spawnComputerMode,browser:spawnBrowserMode,
        payload:spawnToolOptions()};
    })()""")
    assert result['computer'] == result['browser'] == 'off'
    assert not result['gemini']
    assert 'gemini-web' not in result['payload']['tools'].get('mcp', [])


@pytest.mark.parametrize(('provider', 'harness'), [('gemini', 'antigravity'), ('deepseek', 'dsh'), ('strata', 'hermes')])
def test_gemini_web_does_not_leak_to_unsupported_harness(tour_browser, provider, harness):
    _, evaluate = tour_browser
    evaluate(BOOTSTRAP)
    result = evaluate("""(async()=>{
      openSpawnModal();await loadSpawnCatalog();spawnGeminiWeb.click();
      selProvider=PROVIDER;selHarness=HARNESS;renderSpawnTools();
      return {hidden:spawnGeminiWebOption.hidden,checked:spawnGeminiWeb.checked,options:spawnToolOptions()};
    })()""".replace('PROVIDER', json.dumps(provider)).replace('HARNESS', json.dumps(harness)))
    assert result['hidden'] and not result['checked']
    assert 'gemini-web' not in result['options'].get('tools', {}).get('mcp', [])


def test_gemini_web_is_not_available_in_fresh_runtime(tour_browser):
    _, evaluate = tour_browser
    evaluate(BOOTSTRAP)
    result = evaluate("""(async()=>{
      openSpawnModal();await loadSpawnCatalog();spawnGeminiWeb.click();
      spawnCatalog.runtime_mode='fresh';renderSpawnTools();
      return {hidden:spawnGeminiWebOption.hidden,checked:spawnGeminiWeb.checked,options:spawnToolOptions()};
    })()""")
    assert result == {'hidden': True, 'checked': False, 'options': {}}


def test_missing_gemini_web_setup_keeps_draft_and_reports_server_error(tour_browser):
    _, evaluate = tour_browser
    evaluate(BOOTSTRAP)
    result = evaluate("""(async()=>{
      openSpawnModal();await loadSpawnCatalog();
      spawnTask.value='Consult Gemini Web';spawnGeminiWeb.click();
      let calls=0,sent;const original=window.fetch;
      window.fetch=(input,options)=>{
        if(new URL(input,location.href).pathname==='/telemetry/spawn'){
          ++calls;sent=JSON.parse(options.body);
          return Promise.resolve(Response.json({ok:false,error:"MCP server 'gemini-web' is not in ~/.claude.json"},{status:400}));
        }
        return original(input,options);
      };
      await submitSpawn({preventDefault(){}});
      return {calls,sent,error:spawnStatus.textContent,open:spawnOverlay.classList.contains('on'),
        saved:JSON.parse(readSpawnDraft()).selection.geminiWeb};
    })()""")
    assert result['calls'] == 1
    assert 'gemini-web' in result['sent']['tools']['mcp']
    assert "MCP server 'gemini-web' is not in ~/.claude.json" in result['error']
    assert result['open'] and result['saved']


def test_gemini_web_checkbox_is_keyboard_operable_and_fits_narrow_view(tour_browser):
    client, evaluate = tour_browser
    evaluate(BOOTSTRAP)
    evaluate("(async()=>{openSpawnModal();await loadSpawnCatalog();spawnGeminiWeb.focus();})()")
    client.call('Input.dispatchKeyEvent', type='keyDown', key=' ', code='Space', windowsVirtualKeyCode=32)
    client.call('Input.dispatchKeyEvent', type='keyUp', key=' ', code='Space', windowsVirtualKeyCode=32)
    assert evaluate('spawnGeminiWeb.checked')
    client.call('Emulation.setDeviceMetricsOverride', width=420, height=800, deviceScaleFactor=1, mobile=False)
    result = evaluate("""(async()=>{
      await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
      const rect=spawnGeminiWebOption.getBoundingClientRect();
      return {visible:rect.width>0&&rect.height>0,fits:rect.left>=0&&rect.right<=innerWidth};
    })()""")
    assert result == {'visible': True, 'fits': True}
