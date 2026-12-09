"""Usage logos load for real, recover from a failed route, and never retry forever (#64)."""
from test_cockpit_tour import tour_browser  # noqa: F401  (fixture)

LOGO_STATE = """(async()=>{
  usageData={ts:1,providers:[]};renderUsagePill();
  await new Promise(r=>setTimeout(r,500));
  return [...document.querySelectorAll('#usageBtn .up-p .up-logo')].map(e=>({
    provider:e.closest('.up-p').dataset.provider,tag:e.tagName,w:e.naturalWidth||0}));
})()"""


def test_header_logos_are_real_loaded_images(tour_browser):
    _, evaluate = tour_browser
    state = evaluate(LOGO_STATE)
    assert {row['provider'] for row in state} >= {'claude', 'codex'}
    # naturalWidth proves the file decoded, not just that an <img> exists.
    assert all(row['tag'] == 'IMG' and row['w'] > 0 for row in state), state


def test_a_failing_logo_is_retried_a_bounded_number_of_times_then_labelled(tour_browser):
    _, evaluate = tour_browser
    result = evaluate("""(async()=>{
      USAGE_LOGO_RETRY_MS[0]=40;USAGE_LOGO_RETRY_MS[1]=40;
      const holder=document.body.appendChild(document.createElement('div'));
      performance.clearResourceTimings();
      const img=usageLogoImage('/missing/one.svg','Claude',false,'/missing/two.svg');
      holder.append(img);
      await new Promise(r=>setTimeout(r,1500));
      const mark=holder.querySelector('.up-logo-fallback');
      const sources=performance.getEntriesByType('resource').map(e=>e.name).filter(n=>n.includes('/missing/'));
      const out={sources,mark:!!mark,label:mark&&mark.getAttribute('aria-label'),img:!!holder.querySelector('img')};
      holder.remove();return out;
    })()""")
    assert result['mark'] and result['label'] == 'Claude' and not result['img'], result
    # first try, local fallback, then at most two retries: no unbounded loop
    assert len(result['sources']) <= 4, result


def test_a_logo_recovers_through_the_local_file_without_reload(tour_browser):
    _, evaluate = tour_browser
    result = evaluate("""(async()=>{
      const holder=document.body.appendChild(document.createElement('div'));
      const img=usageLogoImage('/missing/telemetry.svg','Codex',false,'assets/openai.svg');
      holder.append(img);
      await new Promise(r=>setTimeout(r,800));
      const out={w:img.naturalWidth,src:img.getAttribute('src'),connected:img.isConnected,
        mark:!!holder.querySelector('.up-logo-fallback')};
      holder.remove();return out;
    })()""")
    assert result['w'] > 0 and result['src'] == 'assets/openai.svg', result
    assert result['connected'] and not result['mark'], result
