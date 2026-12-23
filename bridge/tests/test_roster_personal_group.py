"""Local Dot and Muse agents share one foldable roster group."""
from test_roster_edit import editor  # noqa: F401  (browser fixture)


def test_personal_agents_fold_together_and_stay_reachable_by_search(editor):  # noqa: F811
    js, wait, client, state = editor
    js("""rosterGrouping='machine';
      Object.assign(currentAgents.find(a=>a.name==='ReviewFixture'),
        {provider:'dot',program:'orrery-dot',running:true,terminal:false,isLocal:true});
      reorderRoster(currentAgents)""")
    header = "document.querySelector('#rosterPersonalHeader')"
    folded = "tiles.get('ReviewFixture').classList.contains('folded-out')"
    assert js(f"{header}.nextElementSibling===tiles.get('ReviewFixture')")
    assert js(f"{header}.querySelector('.peer-machine-total').textContent") == '1'
    assert js(folded) is False

    js(f"{header}.click()")
    assert js(folded) is True
    assert js(f"{header}.getAttribute('aria-expanded')") == 'false'

    js("rosterFilter.value='ReviewFixture';reorderRoster(currentAgents);applyRosterFilter()")
    assert js(folded) is False
