/* The local-inference service owns admission; this overlay only sends named actions. */
(() => {
  'use strict';
  const trigger = document.getElementById('localInferenceBtn');
  const panel = document.getElementById('localInferencePopover');
  if (!trigger || !panel) return;
  if (typeof soloSession !== 'undefined' && soloSession) { trigger.hidden = true; return; }
  const machineSelect = document.getElementById('localInferenceMachine');
  const refreshButton = document.getElementById('localInferenceRefresh');
  const body = document.getElementById('localInferenceBody');
  const status = document.getElementById('localInferenceStatus');
  const vram = document.getElementById('localInferenceVRAM');
  const meter = document.getElementById('localInferenceVRAMMeter');
  const state = document.getElementById('localInferenceState');
  const models = document.getElementById('localInferenceModels');
  const reason = document.getElementById('localInferenceReason');
  const load = document.getElementById('localInferenceLoad');
  const unload = document.getElementById('localInferenceUnload');
  const idle = document.getElementById('localInferenceIdle');
  const save = document.getElementById('localInferenceSave');
  const idleForm = document.getElementById('localInferenceIdleForm');
  const updated = document.getElementById('localInferenceUpdated');
  const endpoint = '/api/local-inference';
  const slugPattern = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
  const phases = {idle: 'Unloaded', loading: 'Loading', ready: 'Ready', stopping: 'Stopping', error: 'Error'};
  let machines = new Map();
  let current = null;
  let selection = '';
  let modelRows = new Map();
  let timer;
  let pendingRead;
  let busy = false;
  let idleEdited = false;
  let actionMessage = '';
  let actionError = false;
  let acceptedAction = null;
  let generation = 0;
  const open = () => panel.matches(':popover-open') && !document.hidden;
  const chosen = () => machines.get(machineSelect.value);

  function report(message, error = false) {
    if (status.textContent !== message) status.textContent = message;
    status.toggleAttribute('data-error', error);
  }

  function syncMachines() {
    const directory = typeof currentCrewPeerSnapshot === 'function' ? currentCrewPeerSnapshot()?.machines || [] : [];
    const local = directory.find(machine => machine?.isLocal) || {isLocal: true};
    const next = new Map([['', {name: String(local.name || 'This machine'), url: endpoint}]]);
    for (const machine of directory) {
      if (!machine || machine.isLocal || machine.shareable === false) continue;
      const slug = String(machine.peer_label || machine.slug || machine.name || machine.id || '').trim();
      if (!slugPattern.test(slug) || next.has(slug)) continue;
      next.set(slug, {name: String(machine.name || slug), url: '/telemetry/peer-relay/' + encodeURIComponent(slug) + endpoint});
    }
    const signature = value => JSON.stringify([...value].map(([key, item]) => [key, item.name, item.url]));
    if (signature(next) === signature(machines)) return;
    const selected = machineSelect.value;
    machines = next;
    const options = [...machines].map(([key, machine]) => {
      const option = document.createElement('option');
      option.value = key;
      option.textContent = machine.name;
      return option;
    });
    machineSelect.replaceChildren(...options);
    machineSelect.value = machines.has(selected) ? selected : '';
    if (machineSelect.value !== selected) reset();
  }

  function stopRead() {
    clearTimeout(timer);
    pendingRead?.abort();
    pendingRead = null;
  }

  function reset() {
    stopRead();
    generation += 1;
    current = null;
    selection = '';
    modelRows.clear();
    models.replaceChildren();
    idleEdited = false;
    idle.value = '';
    actionMessage = '';
    actionError = false;
    acceptedAction = null;
    body.hidden = true;
    updated.textContent = '';
  }

  function position() {
    const rect = trigger.getBoundingClientRect();
    panel.style.setProperty('--inference-top', Math.max(12, rect.bottom + 8) + 'px');
    panel.style.setProperty('--inference-right', Math.max(12, innerWidth - rect.right) + 'px');
  }

  function eligibleModel() { return current?.models.find(model => model.id === selection); }

  function renderActions() {
    const selected = eligibleModel();
    const loaded = current?.models.find(model => model.id === current.current_model);
    const changing = current && ['loading', 'stopping'].includes(current.phase);
    const occupied = Number(current?.active_requests) > 0 || Number(current?.active_sessions) > 0;
    load.disabled = busy || !selected || changing || occupied || selected.can_load !== true
      || selected.id === current?.current_model && current?.phase === 'ready';
    unload.disabled = busy || !loaded || changing || occupied || loaded.can_unload !== true;
    load.textContent = selected?.id === current?.current_model ? (current?.phase === 'ready' ? 'Loaded' : 'Retry load')
      : current?.current_model ? 'Switch model' : 'Load model';
    save.disabled = busy || !current || !idleEdited || !idle.validity.valid;
    idle.disabled = busy || !current;
    machineSelect.disabled = busy;
    refreshButton.disabled = busy;
    for (const row of modelRows.values()) row.input.disabled = busy;
    reason.textContent = occupied ? 'In use. Unload and switching wait until active work finishes.'
      : changing ? 'Please wait for the current model operation to finish.'
      : selected?.reason || '';
  }

  function renderModels() {
    const valid = new Set(current.models.map(model => model.id));
    for (const [id, row] of modelRows) if (!valid.has(id)) { row.label.remove(); modelRows.delete(id); }
    if (!valid.has(selection)) selection = valid.has(current.current_model) ? current.current_model : current.models[0]?.id || '';
    for (const model of current.models) {
      let row = modelRows.get(model.id);
      if (!row) {
        const label = document.createElement('label');
        label.className = 'local-inference-model';
        const input = document.createElement('input');
        input.type = 'radio'; input.name = 'localInferenceModel'; input.value = model.id;
        input.addEventListener('change', () => { selection = input.value; renderActions(); });
        const name = document.createElement('span'); name.className = 'local-inference-model-name';
        const state = document.createElement('span'); state.className = 'local-inference-model-state';
        const detail = document.createElement('span'); detail.className = 'local-inference-model-detail';
        label.append(input, name, state, detail);
        row = {label, input, name, state, detail}; modelRows.set(model.id, row);
        models.append(label);
      }
      row.input.checked = selection === model.id;
      row.name.textContent = model.label || model.id;
      row.state.textContent = {unloaded: 'Unloaded', loading: 'Loading', ready: 'Ready', stopping: 'Stopping', error: 'Error'}[model.state] || 'Unknown';
      row.detail.textContent = model.reason || (Number.isFinite(model.required_free_mib)
        ? 'Required free VRAM: ' + (model.required_free_mib / 1024).toFixed(1) + ' GiB' : '');
      row.detail.hidden = !row.detail.textContent;
    }
  }

  function render(data) {
    if (!data || typeof data.supported !== 'boolean') throw new Error('Invalid model status. Check the Telemetry version.');
    if (!data.supported) {
      current = null;
      body.hidden = true;
      report(data.reason || 'No managed local models are configured on this machine.');
      return;
    }
    if (!Array.isArray(data.models) || !data.models.every(model => typeof model.id === 'string')) {
      throw new Error('Invalid model catalog. Check the Telemetry version.');
    }
    current = data;
    body.hidden = false;
    const gpu = data.gpu;
    const measured = gpu && Number.isFinite(gpu.used_mib) && Number.isFinite(gpu.total_mib)
      && gpu.used_mib >= 0 && gpu.total_mib > 0 && gpu.used_mib <= gpu.total_mib;
    vram.textContent = measured ? (gpu.used_mib / 1024).toFixed(2) + ' / ' + (gpu.total_mib / 1024).toFixed(2) + ' GiB' : 'Not available';
    meter.hidden = !measured;
    if (measured) { meter.max = gpu.total_mib; meter.value = gpu.used_mib; }
    const phase = phases[data.phase] || 'Unknown';
    const counts = [Number.isFinite(data.active_requests) ? data.active_requests + ' active requests' : '',
      Number.isFinite(data.active_sessions) ? data.active_sessions + ' active sessions' : ''].filter(Boolean);
    state.textContent = [phase, data.current_model || data.requested_model || '', ...counts].filter(Boolean).join(' · ');
    panel.dataset.phase = data.phase;
    if (!idleEdited && Number.isInteger(data.idle_seconds)) idle.value = String(data.idle_seconds);
    renderModels();
    renderActions();
    const error = data.error || (data.operation?.status === 'failed' ? data.operation.error : '');
    if (error) acceptedAction = null;
    if (acceptedAction?.action === 'load' && data.phase === 'ready' && data.current_model === acceptedAction.model) {
      actionMessage = 'Model is ready.';
      acceptedAction = null;
    } else if (acceptedAction?.action === 'unload' && data.phase === 'idle' && !data.current_model) {
      actionMessage = 'Model unloaded; its VRAM is released.';
      acceptedAction = null;
    }
    report(error || actionMessage, Boolean(error) || actionError);
    updated.textContent = 'Updated ' + new Date().toLocaleTimeString();
  }

  async function refresh() {
    clearTimeout(timer);
    if (!open() || pendingRead || busy) return;
    syncMachines();
    const machine = chosen();
    if (!machine) return;
    const version = generation;
    const request = new AbortController();
    pendingRead = request;
    const deadline = setTimeout(() => request.abort(), 6000);
    try {
      const response = await fetch(machine.url, {cache: 'no-store', signal: request.signal, backgroundPreview: true});
      const data = await response.json().catch(() => null);
      if (!response.ok) throw new Error(data?.reason || data?.error || 'Model status unavailable (HTTP ' + response.status + ').');
      if (pendingRead !== request || version !== generation) return;
      render(data);
    } catch (error) {
      if (pendingRead !== request || version !== generation) return;
      current = null;
      body.hidden = true;
      report(error.name === 'AbortError' ? 'This machine did not answer. Check its connection and refresh.' : String(error.message), true);
      updated.textContent = '';
    } finally {
      clearTimeout(deadline);
      if (pendingRead === request) {
        pendingRead = null;
        if (open()) timer = setTimeout(refresh, current && ['loading', 'stopping'].includes(current.phase) ? 1500 : 5000);
      }
    }
  }

  async function act(payload) {
    if (busy || !current || !chosen()) return;
    const machine = chosen();
    const version = generation;
    stopRead();
    busy = true;
    actionMessage = 'Sending request…'; actionError = false;
    report(actionMessage);
    renderActions();
    try {
      const response = await fetch(machine.url + '/action', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload),
        signal: AbortSignal.timeout(10000),
      });
      const data = await response.json().catch(() => null);
      if (version !== generation) return;
      if (!response.ok) throw new Error(data?.reason || data?.error || (response.status === 409
        ? 'The model is in use. Wait for active work to finish.' : 'Request rejected (HTTP ' + response.status + ').'));
      actionMessage = payload.action === 'configure' ? 'Idle timeout saved.' : 'Request accepted. Waiting for model status…';
      acceptedAction = payload.action === 'configure' ? null : payload;
      if (payload.action === 'configure') idleEdited = false;
      if (data?.supported !== undefined) render(data);
      report(actionMessage);
    } catch (error) {
      if (version !== generation) return;
      actionError = true;
      actionMessage = ['TimeoutError', 'AbortError', 'TypeError'].includes(error.name)
        ? 'The result is unknown. Refresh the status before retrying.' : String(error.message);
      report(actionMessage, true);
    } finally {
      busy = false;
      if (version === generation) renderActions();
      if (open()) void refresh();
    }
  }

  load.addEventListener('click', () => { if (!load.disabled) void act({action: 'load', model: selection}); });
  unload.addEventListener('click', () => { if (!unload.disabled) void act({action: 'unload', model: current.current_model}); });
  idle.addEventListener('input', () => { idleEdited = true; renderActions(); });
  idleForm.addEventListener('submit', event => {
    event.preventDefault();
    if (!save.disabled && idle.reportValidity()) void act({action: 'configure', idle_seconds: idle.valueAsNumber});
  });
  machineSelect.addEventListener('change', () => { reset(); report('Loading model status…'); void refresh(); });
  refreshButton.addEventListener('click', () => { stopRead(); void refresh(); });
  panel.addEventListener('beforetoggle', event => {
    if (event.newState === 'closed') {
      stopRead();
      trigger.focus({preventScroll: true});
    }
  });
  panel.addEventListener('toggle', () => {
    const visible = panel.matches(':popover-open');
    trigger.setAttribute('aria-expanded', String(visible));
    if (visible) { position(); syncMachines(); void refresh(); }
    else { stopRead(); trigger.focus({preventScroll: true}); }
  });
  document.addEventListener('visibilitychange', () => { if (open()) void refresh(); else stopRead(); });
  document.addEventListener('oc:peer-preview-data', () => { if (open()) { syncMachines(); void refresh(); } });
  document.addEventListener('oc:peer-preview-changed', () => { if (open()) { syncMachines(); void refresh(); } });
  window.addEventListener('resize', () => { if (open()) position(); });
  window.addEventListener('pagehide', stopRead);
  trigger.hidden = false;
})();
