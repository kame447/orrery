/* Cockpit Settings → Power. A local Telemetry assertion is the source of truth. */
(function () {
  'use strict';

  const endpoint = '/telemetry/travel-mode';
  const settings = document.getElementById('settingsPopover');
  const panel = document.querySelector('[data-settings-block="power"]');
  const stateLine = document.getElementById('travelModeState');
  const powerLine = document.getElementById('travelModePower');
  const remaining = document.getElementById('travelModeRemaining');
  const reason = document.getElementById('travelModeReason');
  const minutes = document.getElementById('travelModeMinutes');
  const start = document.getElementById('travelModeStart');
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
    telemetry_unavailable: 'Telemetry could not confirm the current state.',
  };

  let state = null;
  let expiry = 0;
  let reachable = false;
  let pending = false;
  let polling = false;
  let revision = 0;
  let nextPoll = 0;

  function setLine(element, value) {
    if (element.textContent !== value) element.textContent = value;
  }

  function render() {
    const seconds = Math.ceil((expiry - performance.now()) / 1000);
    const active = reachable && state?.mode === 'idle' && state.assertion_active === true && seconds > 0;
    const off = reachable && state?.mode === 'off' && state.assertion_active === false;
    setLine(stateLine, pending ? 'Checking macOS…' :
      active ? 'Idle sleep prevented' : off ? 'Off' : 'State unverified');
    const source = state?.power_source === 'ac' ? 'AC power' :
      state?.power_source === 'battery' ? 'Battery power' : 'Power source unknown';
    const battery = state?.battery_percent;
    const capacity = Number.isInteger(battery) && battery >= 0 && battery <= 100
      ? `battery ${battery}%` : 'battery level unknown';
    setLine(powerLine, reachable ? `${source}, ${capacity}` : 'Power source and battery level unknown');
    setLine(remaining, active ? `Time remaining ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}` : '');
    const code = !reachable ? 'telemetry_unavailable' : state?.error || state?.reason;
    setLine(reason, Object.hasOwn(explanations, code) ? explanations[code] : '');
    minutes.disabled = pending || !off || state?.available !== true;
    start.disabled = minutes.disabled || !minutes.validity.valid || minutes.value === '';
    stop.disabled = pending || off || state?.available !== true;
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
    reachable = Boolean(value && ['off', 'idle', 'unknown'].includes(value.mode));
    if (reachable) {
      state = value;
      const seconds = value.remaining_seconds;
      expiry = Number.isInteger(seconds) && seconds > 0 && seconds <= 7200
        ? performance.now() + seconds * 1000 : 0;
    }
    nextPoll = performance.now() + 3000;
    render();
  }

  async function refresh() {
    const checked = revision;
    polling = true;
    const value = await request();
    polling = false;
    if (checked === revision) receive(value);
  }

  async function change(body) {
    revision += 1;
    pending = true;
    render();
    const value = await request(body);
    pending = false;
    receive(value);
  }

  minutes.addEventListener('input', render);
  start.addEventListener('click', () => change({mode: 'idle', minutes: minutes.valueAsNumber}));
  stop.addEventListener('click', () => change({mode: 'off'}));
  window.setInterval(() => {
    if (document.hidden || !panel.getClientRects().length) return;
    if (!pending && !polling && performance.now() >= nextPoll) refresh();
    if (state) render();
  }, 500);
})();
