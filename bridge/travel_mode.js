/* Cockpit Settings → Power. A local Telemetry assertion is the source of truth. */
(function () {
  'use strict';

  const endpoint = '/telemetry/travel-mode';
  const pollInterval = 3000;
  const observationLifetime = 6000;
  const settings = document.getElementById('settingsPopover');
  const panel = document.querySelector('[data-settings-block="power"]');
  const stateLine = document.getElementById('travelModeState');
  const powerLine = document.getElementById('travelModePower');
  const remaining = document.getElementById('travelModeRemaining');
  const reason = document.getElementById('travelModeReason');
  const minutes = document.getElementById('travelModeMinutes');
  const start = document.getElementById('travelModeStart');
  const closed = document.getElementById('travelModeClosed');
  const closedInfo = document.getElementById('travelModeClosedInfo');
  const stop = document.getElementById('travelModeStop');
  if (!settings || !panel) return;

  const explanations = {
    unsupported_host: 'Idle sleep prevention requires Telemetry on a supported Mac.',
    low_battery: 'Stopped for low battery (20% or less).',
    thermal_pressure: 'Stopped for high thermal pressure.',
    observation_failed: 'Power, thermal state, or the agent roster could not be verified.',
    no_live_agents: 'No live registered agents could be verified.',
    expired: 'The time limit was reached.',
    watchdog_expired: 'The watchdog expired.',
    watchdog_unconfirmed: 'The watchdog expired. Checking the assertion.',
    assertion_unconfirmed: 'macOS could not verify the sleep assertion.',
    release_unconfirmed: 'Stopping. macOS has yet to confirm release.',
    stopped: 'Stopped manually.',
    invalid_duration: 'Choose a duration from 1 to 120 minutes.',
    lease_exists: 'A session already exists. Stop it before starting again.',
    start_cancelled: 'The start request was cancelled.',
    awaiting_closed_consent: 'Approve the closed-display request on this Mac.',
    closed_display_unavailable: 'The signed closed-display service is unavailable.',
    telemetry_unavailable: 'Telemetry could not confirm the current state.',
  };

  let state = null;
  let expiry = 0;
  let verifiedUntil = 0;
  let pending = null;
  let polling = null;
  let visible = false;
  let visibilityRevision = 0;
  let nextPoll = 0;

  function setLine(element, value) {
    if (element.textContent !== value) element.textContent = value;
  }

  function render() {
    const now = performance.now();
    const fresh = visible && !pending && now < verifiedUntil;
    const seconds = Math.ceil((expiry - now) / 1000);
    const preview = state?.closed_display_preview === true;
    const real = fresh && state?.closed_display_supported === true;
    const active = fresh && (state?.mode === 'idle' || (preview || real) && state?.mode === 'closed') &&
      state.assertion_active === true && seconds > 0;
    const off = fresh && state?.mode === 'off' && state.assertion_active === false;
    setLine(stateLine, active ? (preview ? 'Closed-display simulation active' :
      state.mode === 'closed' ? 'Closed-display Travel Mode active' : 'Idle sleep prevented') :
      off ? 'Off' : 'State unverified');
    const source = state?.power_source === 'ac' ? 'AC power' :
      state?.power_source === 'battery' ? 'Battery power' : 'Power source unknown';
    const battery = state?.battery_percent;
    const capacity = Number.isInteger(battery) && battery >= 0 && battery <= 100
      ? `battery ${battery}%` : 'battery level unknown';
    setLine(powerLine, fresh ? `${source}, ${capacity}` : 'Power source and battery level unknown');
    setLine(remaining, active ? `Time remaining ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}` : '');
    const code = fresh ? state?.error || state?.reason : 'telemetry_unavailable';
    const explanation = preview && code === 'release_unconfirmed'
      ? 'Could not confirm restoration of the simulated lease.'
      : Object.hasOwn(explanations, code) ? explanations[code] : '';
    setLine(reason, pending ? (preview ? 'Checking simulation…' : 'Checking macOS…') : explanation);
    setLine(closedInfo, preview ? 'Simulation only. This does not change Mac power settings.' : real ?
      'Starting requires approval on this Mac. Keep the Mac ventilated.' :
      'Unavailable. Keep the lid open and the Mac ventilated to use idle sleep prevention.');
    setLine(closed, preview ? 'Start closed-display simulation' : 'Start closed-display Travel Mode');
    closed.hidden = !preview && !real;
    minutes.disabled = !off || state?.available !== true;
    const ready = !minutes.disabled && minutes.validity.valid && minutes.value !== '';
    start.disabled = !ready || preview;
    closed.disabled = !ready || (!preview && !real);
    stop.disabled = pending ? pending.mode === 'off' : off || state?.available !== true;
  }

  async function request(body) {
    try {
      const init = {cache: 'no-store'};
      if (body) {
        init.method = 'POST';
        init.headers = {'Content-Type': 'application/json'};
        init.body = JSON.stringify(body);
      }
      const response = await fetch(endpoint, init);
      if ([200, 409].includes(response.status)) return await response.json();
    } catch (_) {
      // A transport failure cannot confirm either the active or off state.
    }
    return null;
  }

  function receive(value) {
    const now = performance.now();
    verifiedUntil = 0;
    if (value && (['off', 'idle', 'unknown'].includes(value.mode) ||
        value.mode === 'closed' && (value.closed_display_preview === true || value.closed_display_supported === true))) {
      state = value;
      verifiedUntil = now + observationLifetime;
      const seconds = value.remaining_seconds;
      expiry = Number.isInteger(seconds) && seconds > 0 && seconds <= 7200
        ? now + seconds * 1000 : 0;
    }
    nextPoll = now + pollInterval;
    render();
  }

  async function refresh() {
    const read = {};
    polling = read;
    const value = await request();
    if (polling !== read) return;
    polling = null;
    receive(value);
  }

  async function change(body) {
    const action = {mode: body.mode, visibilityRevision};
    pending = action;
    polling = null;
    verifiedUntil = 0;
    render();
    const value = await request(body);
    if (pending !== action) return;
    pending = null;
    if (visible && action.visibilityRevision === visibilityRevision) receive(value);
    else if (visible) refresh();
  }

  function setVisible(shown) {
    if (visible === shown) return;
    visible = shown;
    visibilityRevision += 1;
    polling = null;
    verifiedUntil = 0;
    render();
    if (visible && !pending) refresh();
  }

  function syncVisibility() {
    setVisible(!document.hidden && settings.matches(':popover-open') && panel.getClientRects().length > 0);
  }

  minutes.addEventListener('input', render);
  start.addEventListener('click', () => change({mode: 'idle', minutes: minutes.valueAsNumber}));
  closed.addEventListener('click', () => change({mode: 'closed', minutes: minutes.valueAsNumber}));
  stop.addEventListener('click', () => change({mode: 'off'}));
  settings.addEventListener('beforetoggle', event => {
    if (event.newState === 'closed') setVisible(false);
  });
  settings.addEventListener('toggle', syncVisibility);
  document.addEventListener('visibilitychange', syncVisibility);
  const visibilityObserver = new MutationObserver(syncVisibility);
  visibilityObserver.observe(settings, {attributes: true, attributeFilter: ['data-find']});
  visibilityObserver.observe(panel, {attributes: true, attributeFilter: ['data-active', 'data-match']});
  window.setInterval(() => {
    syncVisibility();
    if (!visible) return;
    if (!pending && !polling && performance.now() >= nextPoll) refresh();
    render();
  }, 500);
})();
