/* One local check per opening of the shared roster / Mini Graph card. */
window.OrreryUnpushedWork = function (options) {
  'use strict';
  const {card, findAgent, hasFocus, position} = options;
  const localPage = location.protocol === 'http:' && ['127.0.0.1', 'localhost', '[::1]'].includes(location.hostname);
  let opened = null;

  // Roster tiles can outlive a session and be reused by another agent of the same name.
  function identity(anchor, a) {
    if (!localPage || window.OrreryDemo?.on || !a || a.synthetic || a.isLocal === false ||
        a.peer_id || a.program === 'peer-mail' || anchor.__ocPeerModel || anchor.__ocPeerDetail ||
        !anchor.isConnected || anchor.dataset.agent !== a.name || !/^[A-Za-z0-9_.-]+$/.test(a.name)) return null;
    return JSON.stringify([a.name, a.project_key, a.project, a.machine_id, a.mail_instance_id,
      a.mail_agent_id, a.agent_id, a.created, a.history_session_id, a.session_action_revision]);
  }

  const count = value => Number.isSafeInteger(value) && value >= 0;
  function validPlace(place, legacy) {
    if (!place || typeof place.folder !== 'string' || !place.folder ||
        !(place.repository === null || typeof place.repository === 'string') ||
        !['git', 'no_remote', 'no_remote_refs', 'unavailable', 'not_git', 'missing'].includes(place.state) ||
        !(place.unpushed === null || count(place.unpushed)) ||
        !(place.uncommitted === null || typeof place.uncommitted === 'boolean') ||
        !Array.isArray(place.shared_with) || place.shared_with.length > 3 ||
        !place.shared_with.every(name => typeof name === 'string') || !count(place.shared_more)) return false;
    return !legacy || (place.state !== 'no_remote_refs' && typeof place.detached === 'boolean' &&
      typeof place.upstream === 'boolean');
  }

  function summary(place, legacy) {
    if (place.state === 'missing') return 'Folder missing';
    if (place.state === 'not_git') return 'Not a Git folder';
    if (legacy && place.state === 'unavailable') return 'Could not check';
    const n = place.unpushed;
    const parts = [place.state === 'no_remote' ? 'No remote' :
      place.state === 'no_remote_refs' ? 'No remote-tracking refs' :
      place.state === 'unavailable' || n === null ? 'Unpushed count unknown' :
      n === 0 ? 'Nothing unpushed' : n + (n === 1 ? ' commit' : ' commits')];
    if (place.uncommitted !== false) parts.push(place.uncommitted ? 'uncommitted changes' : 'uncommitted unknown');
    else if (!legacy) parts.push('No changes');
    if (legacy && place.detached) parts.push('detached');
    else if (legacy && place.state === 'git' && !place.upstream) parts.push('no upstream');
    return parts.join(' · ');
  }

  function render(data, name) {
    function add(parent, tag, text, className) {
      const el = document.createElement(tag);
      el.textContent = text;
      if (className) el.className = className;
      parent.append(el);
      return el;
    }
    const section = document.createElement('div');
    section.className = 'agent-detail-unpushed';
    section.setAttribute('role', 'group');
    section.setAttribute('aria-label', 'Unpushed work');
    add(section, 'div', 'Unpushed work', 'agent-detail-unpushed-head');
    // The two response formats can have the same API generation. Only the older
    // rows describe the branch, and only the newer envelope reports skipped paths.
    const legacy = data?.unchecked === undefined;
    if (data?.ok !== true || data.name !== name || data.source !== 'file_reservations' ||
        !Array.isArray(data.places) || data.places.length > 5 || data.known !== !!data.places.length ||
        !count(data.more) || (!data.known && data.more) || (!legacy && typeof data.unchecked !== 'boolean') ||
        typeof data.checked_at !== 'string' || !Number.isFinite(Date.parse(data.checked_at)) ||
        !data.places.every(place => validPlace(place, legacy))) {
      add(section, 'span', 'Could not check');
      return section;
    }
    if (!data.known) {
      add(section, 'span', 'Unknown');
      if (legacy) add(section, 'small', 'No file reservations to find the folder from');
    }
    for (const place of data.places) {
      const row = add(section, 'div', '', 'agent-detail-unpushed-place');
      add(row, 'strong', place.folder + (place.repository ? ' (' + place.repository + ')' : ''));
      const left = place.unpushed > 0 || place.uncommitted === true;
      add(row, 'span', summary(place, legacy), left ? 'has-work' : '');
      if (place.shared_with.length) {
        const more = place.shared_more ? ' and ' + place.shared_more + ' more' : '';
        const label = legacy ? 'Also used by ' : 'Also reserved by ';
        add(row, 'small', label + place.shared_with.join(', ') + more);
      }
    }
    if (data.more) add(section, 'small', data.more + ' more ' + (data.more === 1 ? 'folder' : 'folders') + ' not checked');
    if (data.unchecked) add(section, 'small', 'Some reservations could not be checked');
    if (data.known) {
      const checked = new Date(data.checked_at).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'});
      add(section, 'small', 'From file reservations · as of last fetch · checked ' + checked);
    }
    return section;
  }

  function mount(section) {
    const slot = card.querySelector('[data-work-slot]');
    if (slot) slot.before(section);
    else card.append(section);
  }

  function current(entry) {
    return opened === entry && !card.hidden && identity(entry.anchor, findAgent(entry.name)) === entry.key;
  }

  async function check(entry) {
    const {anchor, name, controller} = entry;
    // A short pass can leave the card visible during its mouseleave grace period.
    if (!current(entry) || !(anchor.matches(':hover') || card.matches(':hover') || hasFocus(anchor))) return;
    let data = null;
    try {
      const response = await fetch('/api/unpushed-work?' + new URLSearchParams({name}), {
        headers: {'X-Orrery-Unpushed-Work': '1'}, signal: controller.signal, cache: 'no-store',
        credentials: 'omit', mode: 'same-origin', redirect: 'error',
      });
      if (response.status === 403 || response.status === 404) return;
      if (response.ok) data = await response.json();
    } catch {
      // A failed check must never look like zero work.
    }
    if (!current(entry)) return;
    entry.section = render(data, name);
    mount(entry.section);
    position(entry.anchor);
  }

  function close() {
    if (!opened) return;
    clearTimeout(opened.timer);
    opened.controller.abort();
    opened.section?.remove();
    opened = null;
  }

  function show(anchor, agent, opening) {
    const key = identity(anchor, agent);
    if (opened && (opening || opened.key !== key)) close();
    if (!key) return;
    if (opening) {
      const entry = opened = {anchor, name: agent.name, key, controller: new AbortController()};
      entry.timer = setTimeout(() => check(entry), 300);
    } else if (opened) {
      // A Mini Graph redraw can replace its SVG node while the card stays open.
      opened.anchor = anchor;
      if (opened.section && !card.contains(opened.section)) mount(opened.section);
    }
  }

  new MutationObserver(() => {
    if (window.OrreryDemo?.on) close();
  }).observe(document.documentElement, {attributes: true, attributeFilter: ['data-demo']});
  return {show, close};
};
