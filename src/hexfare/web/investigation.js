import { api, post, query } from './api.js';
import { $, escape, human, badge, count, number, percent, time, date, patch, loading, errorHTML, empty, toast, busy, capability, reason, dataDetails, jobHTML } from './ui.js';
import { EvidenceMap } from './map.js';
const terminal = status => ['complete', 'completed', 'succeeded', 'failed', 'cancelled', 'interrupted', 'ready', 'captured_failure'].includes(status);
const entityName = (row, collection) => row[({ requests: 'request_id', drivers: 'driver_id', holds: 'hold_id', assignments: 'assignment_id' })[collection]] || row.id;
function entities(value) {
  const found = new Map();
  const visit = (item, depth = 0) => { if (!item || typeof item !== 'object' || depth > 7) return; for (const [key, child] of Object.entries(item)) { const kind = ({ request_id: 'request', driver_id: 'driver', hold_id: 'hold', assignment_id: 'assignment' })[key]; if (kind && child) found.set(`${kind}:${child}`, { kind, id: child }); else if (['request_ids', 'driver_ids'].includes(key) && Array.isArray(child)) child.forEach(id => found.set(`${key.slice(0, -4)}:${id}`, { kind: key === 'request_ids' ? 'request' : 'driver', id })); else if (typeof child === 'object') visit(child, depth + 1); } };
  visit(value); return [...found.values()].slice(0, 40);
}
function eventExplanation(row, state) {
  if (!row) return '';
  const input = row.event?.data || {}; const type = row.event?.type || row.type;
  const assigned = (row.effects || []).some(e => (e.kind || e.data?.kind) === 'Assigned');
  if (type === 'Accept') { const hold = state?.before?.holds?.find(h => h.hold_id === input.hold_id); if (hold && row.at_us >= hold.expires_us) return `The acceptance arrived at ${time(row.at_us)}, at or after the offer expired at ${time(hold.expires_us)}. ${assigned ? 'The recorded transition still created an assignment. A commitment requires a live offer at acceptance time.' : 'The healthy engine did not create an assignment from the expired offer.'}`; if (input.accepted === false) return 'The driver declined this offer. Subsequent events show whether the request tried another driver.'; }
  if (type === 'Ping') { const driver = state?.before?.drivers?.find(d => d.driver_id === input.driver_id); if (driver && input.session !== driver.session) return `This location update came from connection session ${input.session}; the current driver session is ${driver.session}. ${row.failure ? 'The recorded invariant identifies whether the replaced connection changed driver state.' : 'A replaced connection must not change the current driver state.'}`; }
  if (row.failure) return row.failure.detail || 'The attempted transition violated the recorded invariant.';
  return eventSummary(row);
}
function metric(label, value, detail = '') { return `<div class="metric"><span>${escape(label)}</span><strong class="${String(value).length > 14 ? 'text-metric' : ''}">${escape(value)}</strong>${detail ? `<small>${escape(detail)}</small>` : ''}</div>`; }
function eventTitle(row) { return human(row.type || row.event?.type || row.observation || 'Observation'); }
function eventSummary(row) {
  if (row.failure) return row.failure.detail || row.failure.check_id || 'Recorded failure';
  const effects = row.effects || [];
  if (effects.length) return effects.map(effect => human(effect.kind || effect.data?.kind || effect.type || 'effect')).slice(0, 4).join(' · ');
  return row.detail || row.message || (row.event?.data?.request_id ? `Request ${row.event.data.request_id}` : 'Input recorded');
}
export class Investigator {
  constructor(root, id, live, navigate, params = new URLSearchParams()) {
    this.root = root; this.id = id; this.live = live; this.navigate = navigate; this.params = params; this.path = `/${live ? 'sessions' : 'runs'}/${encodeURIComponent(id)}`;
    this.requestOffset = 0; this.eventOffset = 0; this.limit = 50; this.events = []; this.frozen = false; this.generation = 0; this.disposed = false; this.frameLoaded = false;
    this.root.innerHTML = `<a class="back-link" href="#/${live ? 'sessions' : ''}">← ${live ? 'Live sessions' : 'Run library'}</a><div id="run-heading">${loading('Loading evidence identity…')}</div><div id="run-alert"></div><div id="run-job"></div><div id="run-metrics" class="metrics-strip"></div><div id="study-content"></div><div id="runtime-content"></div><div class="investigation-layout" id="investigation-layout"><section class="panel request-panel" aria-labelledby="requests-title"><div class="panel-head"><div><p class="eyebrow">START HERE</p><h2 id="requests-title">Requests</h2></div><span id="request-count" class="muted"></span></div><form id="request-filter" class="request-filter" role="search"><label class="sr-only" for="request-search">Search request IDs</label><input id="request-search" name="search" type="search" placeholder="Find a request…" autocomplete="off"><label class="sr-only" for="request-status">Request outcome</label><select id="request-status" name="status"><option value="">All outcomes</option value="committed">Committed</option><option value="no_supply">No supply</option><option value="deadline_exceeded">Deadline exceeded</option><option value="cancelled">Cancelled</option><option value="searching">Searching</option><option value="offered">Offered</option><option value="rejected">Rejected</option></select><button class="sr-only" type="submit">Filter requests</button></form><div id="request-list" class="request-list">${loading()}</div><div id="request-pagination" class="pagination"></div></section><div class="investigation-main"><section class="panel timeline-panel" aria-labelledby="timeline-title"><div class="panel-head"><div><p class="eyebrow">${live ? 'OBSERVED LIVE HISTORY' : 'EXACT RECORDED EVENTS'}</p><h2 id="timeline-title">Decision timeline</h2><p id="timeline-context" class="muted">Select a request to narrow the evidence.</p></div><button type="button" class="subtle" id="all-events">All events</button></div><div class="event-toolbar"><div class="row-actions"><button type="button" id="previous-event" aria-label="${live ? 'Previous observed event' : 'Previous recorded event'}">← Previous</button><button type="button" id="next-event" aria-label="${live ? 'Next observed event' : 'Next recorded event'}">Next →</button><button type="button" class="subtle" id="jump-failure" hidden>Jump to failure</button></div><span id="event-count" class="muted"></span></div><div id="event-list" class="event-list">${loading()}</div><div id="event-pagination" class="pagination"></div></section><section class="panel event-detail" aria-labelledby="event-title"><div class="panel-head"><div><p class="eyebrow">SELECTED EVENT</p><h2 id="event-title">Choose an event</h2></div><span id="event-time" class="mono muted"></span></div><div id="event-content">${empty('Follow the evidence', 'Select a request, then an event to inspect its inputs, effects, and state changes.')}</div></section><details class="panel map-disclosure"><summary>Map & sampled playback <span class="muted">Supporting spatial context</span></summary><div id="evidence-map"></div></details></div></div><div id="run-notes"></div>`;
    this.map = new EvidenceMap($('evidence-map'), (kind, id, frame) => this.selectEntity(kind, id, frame));
    const filter = $('request-filter'); filter.onsubmit = e => { e.preventDefault(); this.requestOffset = 0; this.loadRequests().catch(e => this.showError(e)); };
    $('request-status').onchange = () => { this.requestOffset = 0; this.loadRequests().catch(e => this.showError(e)); };
    $('request-search').addEventListener('input', () => { clearTimeout(this.searchTimer); this.searchTimer = setTimeout(() => { this.requestOffset = 0; this.loadRequests().catch(e => this.showError(e)); }, 250); });
    $('all-events').onclick = () => this.select(null, null, false);
    $('previous-event').onclick = () => this.stepEvent(-1); $('next-event').onclick = () => this.stepEvent(1);
    $('jump-failure').onclick = () => { const roots = this.resource?.failure?.subject_roots || {}; this.navigate(`${this.path}${query({ request: roots.request_id, driver: roots.request_id ? undefined : roots.driver_id, event: this.resource?.failure_event })}`); };
    root.addEventListener('click', this.click = e => this.handleClick(e));
  }
  async init() {
    await this.refresh(true);
    if (this.resource?.failure && !this.params.has('request') && !this.params.has('event')) {
      this.hasAutoJumped = true; const request = this.resource.failure.subject_roots?.request_id;
      const event = this.resource.failure_event;
      if (request) this.params.set('request', request); else if (this.resource.failure.subject_roots?.driver_id) this.params.set('driver', this.resource.failure.subject_roots.driver_id); if (event != null) this.params.set('event', event);
      history.replaceState(null, '', `#${this.path}${query(Object.fromEntries(this.params))}`);
    }
    await Promise.all([this.loadRequests(), this.loadEvents(), this.loadFrames()]); this.openEntityFromRoute();
  }
  destroy() { if ($('entity-dialog').open) $('entity-dialog').close(); this.disposed = true; this.generation++; this.map.destroy(); clearTimeout(this.searchTimer); this.root.removeEventListener('click', this.click); }
  async setParams(params) {
    const previous = this.params.get('request'); const oldDriver = this.params.get('driver'); const oldEvent = this.params.get('event'); this.params = params; this.generation++;
    if (!params.has('entity_id') && $('entity-dialog').open) $('entity-dialog').close();
    if (previous !== params.get('request') || oldDriver !== params.get('driver') || oldEvent !== params.get('event')) {
      this.statePending = false; this.currentState = null; this.beforeState = null;
      $('event-title').textContent = params.has('event') ? `Recorded event #${params.get('event')}` : 'Choose an event'; $('event-time').textContent = '';
      patch($('event-content'), params.has('event') ? loading('Loading selected event…') : empty('Follow the evidence', 'Select an event to inspect its recorded input, effects, and state changes.'));
    }
    if (previous !== params.get('request') || oldDriver !== params.get('driver')) { this.eventOffset = 0; await this.loadEvents(); this.renderRequests(); }
    else if (oldEvent !== params.get('event')) { this.renderEvents(); await this.loadEvent(); }
    this.openEntityFromRoute();
  }
  select(request, event, keepDriver = true) { const params = {}; if (!request && keepDriver && this.params.has('driver')) params.driver = this.params.get('driver'); if (request) params.request = request; if (event != null) params.event = event; this.navigate(`${this.path}${query(params)}`); }
  async refresh(initial = false) {
    if (this.disposed || (this.frozen && !initial) || this.refreshing) return;
    this.refreshing = true;
    try {
      const oldStatus = this.resource?.status; const oldCount = this.resource?.event_count;
      const data = await api(this.path); if (this.disposed) return;
      this.resource = data.run || data.session || data; this.renderHeader();
      if (!initial) {
        if (this.live || !terminal(this.resource.status) || oldStatus !== this.resource.status || oldCount !== this.resource.event_count || this.resource.kind === 'study') await Promise.all([this.loadRequests(), this.loadEvents(), this.live ? this.loadFrames() : Promise.resolve()]);
        if (!this.live && !this.frameLoaded && terminal(this.resource.status)) await this.loadFrames();
        if (this.statePending) await this.loadEvent();
      }
      await this.loadJobs();
      if (!initial && this.resource?.failure && !this.hasAutoJumped && !this.params.has('event')) { this.hasAutoJumped = true; const roots = this.resource.failure.subject_roots || {}; this.navigate(`${this.path}${query({ request: roots.request_id, driver: roots.request_id ? undefined : roots.driver_id, event: this.resource.failure_event })}`); }
    } catch (error) { if (initial) throw error; this.showError(error); } finally { this.refreshing = false; }
  }
  renderHeader() {
    const r = this.resource; const verification = typeof r.verification === 'object' ? r.verification?.status : r.verification || 'not_verified';
    const persistence = typeof r.persistence === 'string' ? r.persistence : this.live ? r.mode === 'ephemeral' ? 'Ephemeral world' : 'Local durable ledger' : 'Immutable recorded evidence';
    const title = r.title || human(r.kind || r.mode) || 'Investigation';
    const actions = this.live ? `<button type="button" id="freeze-view" class="${this.frozen ? 'primary' : ''}">${this.frozen ? 'Resume live view' : 'Freeze view'}</button><a class="button subtle" href="/api/v1/sessions/${encodeURIComponent(this.id)}/export">Export diagnostics</a><button type="button" class="danger subtle" data-session-action="stop" ${['stopped', 'failed'].includes(r.status) || !capability(r, 'stop') ? 'disabled' : ''}>Stop session</button>` : ['verify', 'rerun', 'reduce'].map(action => `<button type="button" data-run-action="${action}" ${!capability(r, action) ? 'disabled' : ''} title="${escape(reason(r, action) || ({ verify: 'Re-execute the recorded evidence in a compatible environment', rerun: 'Create a new execution from the preserved recipe', reduce: 'Find a smaller recipe preserving this failure' })[action])}">${({ verify: 'Verify replay', rerun: 'Duplicate & rerun', reduce: 'Reduce failure' })[action]}</button>`).join('') + `<a class="button subtle" href="#/compare?left=${encodeURIComponent(this.id)}">Compare</a>${capability(r, 'export') ? `<a class="button subtle" href="/api/v1/runs/${encodeURIComponent(this.id)}/export">Export evidence</a>` : ''}`;
    const related = r.children || []; const relatedHTML = related.length || r.parent_id ? `<div class="related-evidence">${r.parent_id ? `<a href="#/runs/${encodeURIComponent(r.parent_id)}">← Source evidence</a>` : ''}${related.map(child => `<a href="#/runs/${encodeURIComponent(child.id)}">${escape(human(child.relation || child.kind || 'Related evidence'))}: ${escape(child.title)} →</a>`).join('')}</div>` : '';
    patch($('run-heading'), `<div class="run-header"><div><p class="eyebrow">${this.live ? 'LIVE INVESTIGATION' : r.kind === 'study' ? 'PAIRED STUDY' : 'RECORDED INVESTIGATION'}</p><h1>${escape(title)}</h1><div class="identity-line">${badge(r.status || 'unknown')}${badge(this.live ? r.mode || 'live' : r.kind || 'recorded')}${this.live ? badge(r.health?.status || r.health || 'unknown') : badge(verification)}<span class="mono">${escape(this.id)}</span></div></div><div class="run-actions">${actions}</div></div><div class="evidence-strip"><span>${escape(persistence)}</span><span>${this.live ? `${this.frozen ? 'Frozen view' : 'Updated'} ${date(this.frozenAt || r.updated_at)}` : `Created ${date(r.created_at)}`}</span>${this.live ? '<span>Diagnostic history · no portable exact replay</span>' : `<span>Integrity: ${escape(human(r.integrity?.status || 'unknown'))}</span><span>Exact replay: ${r.compatibility?.compatible === false ? 'environment differs' : r.compatibility?.compatible ? 'compatible' : 'not assessed'}</span>`}</div>${relatedHTML}`);

    if ($('freeze-view')) $('freeze-view').onclick = () => { this.frozen = !this.frozen; this.frozenAt = this.frozen ? Date.now() : null; this.renderHeader(); if (!this.frozen) this.refresh(); };
    const fail = r.failure;
    const alerts = [this.live && !capability(r, 'stop') && r.status !== 'stopped' ? '<div class="callout">CLI-owned session. Stop or manage this authority from its terminal; this workspace is an observer.</div>' : '', fail ? `<div class="callout failure-callout"><div><strong>${escape(fail.check_id || 'Captured failure')}</strong><p>${escape(fail.detail || 'A recorded invariant failed.')}</p></div><button type="button" data-jump-failure>Inspect failing event →</button></div>` : '', r.compatibility?.compatible === false ? `<div class="callout warning"><strong>Inspect-only in this environment</strong><p>${escape(r.compatibility.detail || 'The source or dependencies differ from the original execution. Recorded facts remain available; exact state reconstruction and replay require the recorded environment.')}</p><details><summary>Expected and current environment</summary>${dataDetails({ expected: r.compatibility.expected, current: r.compatibility.actual })}</details></div>` : '', this.frozen ? '<div class="callout">View frozen. The authority is still running; this screen is showing a saved observation.</div>' : '', r.partial || r.stats?.partial ? '<div class="callout warning">Partial cluster view. At least one shard is unavailable; missing values are not zero.</div>' : ''].join('');
    patch($('run-alert'), alerts);
    const summary = r.summary || {}, metrics = summary.metrics || r.metrics || {}, stats = r.stats || {};
    const demand = metrics.demand ?? stats.requests ?? summary.requests;
    if (!this.live && demand == null && !this.resource.failure) patch($('run-metrics'), r.event_count != null ? metric('Recorded events', count(r.event_count)) + metric('Evidence type', human(r.kind)) + metric('Execution', human(r.status)) : '');
    else if (!this.live && demand == null && this.resource.failure) patch($('run-metrics'), metric('Recorded events', count(r.event_count)) + metric('Affected request', r.failure.subject_roots?.request_id || 'Not request-scoped') + metric('Affected driver', r.failure.subject_roots?.driver_id || '—') + metric('Invariant', r.failure.check_id) + metric('Failure event', r.failure_event == null ? '—' : `#${r.failure_event}`));
    else patch($('run-metrics'), metric(this.live ? 'Drivers' : 'Potential demand', count(this.live ? stats.drivers : demand)) + metric(this.live ? 'Available drivers' : 'Committed', count(this.live ? stats.idle ?? stats.available : metrics.committed ?? summary.outcomes?.committed)) + metric(this.live ? 'Active assignments' : 'Completed', count(this.live ? stats.active : metrics.completed)) + metric(this.live ? 'Committed requests' : 'Commit fraction', this.live ? count(stats.committed) : percent(metrics.commit_fraction)) + metric(this.live ? 'Sequence watermarks' : 'Conditional wait', this.live ? typeof r.sequence === 'object' && r.sequence ? Object.entries(r.sequence).map(([shard, sequence]) => `${shard}: ${sequence}`).join(' · ') : count(r.sequence) : metrics.request_to_pickup_ms_conditional?.mean == null ? '—' : `${number(metrics.request_to_pickup_ms_conditional.mean / 1000)}s`, this.live ? 'Per authority; no global event order' : 'Mean, committed requests only'));
    this.root.querySelector('.map-disclosure').hidden = !this.live && !capability(r, 'frames');
    $('jump-failure').hidden = !fail; this.renderStudy(); this.renderRuntime();
    const notes = [...(summary.assumptions || []), ...(r.limitations || [])];
    if (!this.live && terminal(r.status)) { if (!capability(r, 'rerun')) notes.unshift('Duplicate & rerun is unavailable because original regenerable inputs are not present. You can still inspect recorded facts.'); if (r.failure && !capability(r, 'reduce')) notes.unshift('Reduction requires a compatible environment and a supported regenerable domain failure; infrastructure and incomplete-capture failures cannot be reduced.'); }
    patch($('run-notes'), `<details class="panel provenance"><summary>Evidence, assumptions & capabilities</summary><p class="muted">${this.live ? 'This live session is observed, not a portable deterministic recording.' : 'Integrity checks the files. Compatibility checks the execution environment. Verification re-executes the evidence.'}</p>${notes.length ? `<ul>${notes.map(n => `<li>${escape(n)}</li>`).join('')}</ul>` : ''}${r.capabilities ? dataDetails(r.capabilities, 'Capabilities') : ''}${summary.environment ? `<details><summary>Recorded environment</summary>${dataDetails(summary.environment)}</details>` : ''}<p class="help">Greedy traces do not record every rejected candidate. Missing causal evidence is not inferred.</p></details>`);
  }
  async loadJobs() {
    if (this.disposed) return;
    const data = await api('/jobs'); if (this.disposed) return;
    const jobs = (data.jobs || []).filter(j => j.run_id === this.id && j.status !== 'succeeded' && j.status !== 'cancelled').slice(0, 3);
    patch($('run-job'), jobs.length ? `<section class="run-jobs" aria-label="Run work">${jobs.map(j => jobHTML(j, true)).join('')}</section>` : '');
  }
  async retry() { await this.refresh(true); await Promise.all([this.loadRequests(), this.loadEvents(), this.loadFrames()]); }
  async loadRequests() {
    const generation = this.generation; const requestSequence = this.requestSequence = (this.requestSequence || 0) + 1;
    const params = { search: $('request-search')?.value || '', status: $('request-status')?.value || '', offset: this.requestOffset, limit: this.limit };
    const data = await api(`${this.path}/requests${query(params)}`); if (this.disposed || generation !== this.generation || requestSequence !== this.requestSequence) return;
    this.requests = data.items || data.requests || []; this.requestTotal = data.total ?? this.requests.length; this.renderRequests();
  }
  renderRequests() {
    if (!this.requests) return;
    const selected = this.params.get('request');
    patch($('request-list'), this.requests.length ? this.requests.map(r => `<button type="button" class="request-row ${r.request_id === selected ? 'selected' : ''}" data-request="${escape(r.request_id)}" data-focus="request-${escape(r.request_id)}" aria-pressed="${r.request_id === selected}"><span class="request-identity">${escape(r.request_id)}${r.shard_id ? `<small>${escape(r.shard_id)}</small>` : ''}</span>${badge(r.status || r.outcome || 'unknown')}<small>${r.created_us == null ? 'Recorded request' : `Created ${time(r.created_us)}`}${r.assignment_id ? ` · ${escape(r.assignment_id)}` : ''}</small></button>`).join('') : empty('No matching requests', this.resource?.status === 'running' || this.resource?.status === 'queued' ? 'Requests will appear as the execution progresses.' : 'Try another outcome filter or inspect the complete event timeline.'));
    $('request-count').textContent = count(this.requestTotal);
    patch($('request-pagination'), `<button type="button" class="subtle" data-page="requests" data-direction="-1" ${this.requestOffset === 0 ? 'disabled' : ''}>←</button><span>${this.requestTotal ? `${this.requestOffset + 1}–${Math.min(this.requestOffset + this.limit, this.requestTotal)} of ${count(this.requestTotal)}` : 'No records'}</span><button type="button" class="subtle" data-page="requests" data-direction="1" ${this.requestOffset + this.limit >= this.requestTotal ? 'disabled' : ''}>→</button>`);
  }
  async loadEvents() {
    const generation = this.generation; const eventSequence = this.eventSequence = (this.eventSequence || 0) + 1;
    const request = this.params.get('request'); const offset = this.eventOffset;
    const data = await api(`${this.path}/events${query({ request_id: request, driver_id: this.params.get('driver'), offset, limit: this.limit })}`);
    if (this.disposed || generation !== this.generation || eventSequence !== this.eventSequence || offset !== this.eventOffset) return;
    this.events = (data.items || data.events || []).map((row, i) => ({ ...row, index: this.live ? row.event_key || row.event_id || row.cursor || [row.source || row.shard_id || 'coordinator', row.authority_epoch ?? row.epoch ?? 0, row.sequence ?? row.index ?? offset + i, row.type || 'event', row.at_us ?? row.observed_at ?? ''].join(':') : row.index ?? row.sequence ?? offset + i })); this.eventTotal = data.total ?? this.events.length;
    this.renderEvents(); await this.loadEvent();
  }
  renderEvents() {
    const selected = this.params.get('event'); const request = this.params.get('request');
    $('timeline-context').textContent = request ? `Events linked to ${request}` : this.params.get('driver') ? `Events linked to driver ${this.params.get('driver')}` : this.live ? 'Diagnostic live history. Shard sequences retain their own ordering.' : 'Recorded inputs, effects, and observations. Select an event to inspect.';
    patch($('event-list'), this.events.length ? this.events.map(row => `<button type="button" class="event-row ${String(row.index) === selected ? 'selected' : ''} ${row.failure ? 'failure-event' : ''}" data-event="${escape(row.index)}" data-focus="event-${escape(row.index)}" aria-pressed="${String(row.index) === selected}"><span class="event-rail"><i></i></span><span><strong>${escape(eventTitle(row))}</strong><span class="event-summary">${escape(eventSummary(row))}</span>${row.shard_id ? `<small>${escape(row.shard_id)} · epoch ${escape(row.authority_epoch ?? row.epoch ?? '—')} · seq ${escape(row.sequence ?? row.index)}</small>` : ''}</span><span class="event-time">${time(row.at_us)}<small>${this.live ? `${escape(row.shard_id || row.source || 'session')} #${escape(row.sequence ?? row.index)}` : `#${escape(row.index)}`}</small></span></button>`).join('') : empty('No events in this selection', 'Choose another request or show all events. A pending run may not have published its evidence yet.'));
    $('event-count').textContent = `${count(this.eventTotal)} events`;
    const currentIndex = this.events.findIndex(row => String(row.index) === selected);
    $('previous-event').disabled = !this.events.length || currentIndex === 0 && this.eventOffset === 0;
    $('next-event').disabled = !this.events.length || currentIndex === this.events.length - 1 && this.eventOffset + this.limit >= this.eventTotal;
    patch($('event-pagination'), `<button type="button" class="subtle" data-page="events" data-direction="-1" ${this.eventOffset === 0 ? 'disabled' : ''}>Previous events</button><span>${this.eventTotal ? `${this.eventOffset + 1}–${Math.min(this.eventOffset + this.limit, this.eventTotal)} of ${count(this.eventTotal)}` : ''}</span><button type="button" class="subtle" data-page="events" data-direction="1" ${this.eventOffset + this.limit >= this.eventTotal ? 'disabled' : ''}>More events</button>`);
  }
  async loadEvent() {
    const selected = this.params.get('event'); if (selected == null) return;
    let row = this.events.find(r => String(r.index) === selected); const generation = this.generation;
    const detailSequence = this.detailSequence = (this.detailSequence || 0) + 1;
    const current = () => !this.disposed && generation === this.generation && detailSequence === this.detailSequence && this.params.get('event') === selected;
    if (!row && !this.live && /^\d+$/.test(selected)) {
      try { const exact = await api(`${this.path}/events${query({ event_index: selected })}`); if (!current()) return; row = exact.items?.[0]; } catch { /* The state response may still include the recorded row. */ }
    }
    if (!current()) return;
    $('event-title').textContent = row ? eventTitle(row) : `Recorded event #${selected}`; $('event-time').textContent = row ? time(row.at_us) : '';
    if (this.live) {
      this.statePending = false;
      patch($('event-content'), row ? `<div class="event-explanation"><p>${escape(eventSummary(row))}</p><p class="help">Diagnostic observation${row.shard_id ? ` from ${escape(row.shard_id)}` : ''}. The map shows the latest sampled state, not a reconstructed historical state.</p></div><div class="event-columns"><div><h3>Recorded input</h3>${dataDetails(row.event || row.data || row, 'Input')}</div><div><h3>Observed effects</h3>${dataDetails(row.effects || [], 'Effect')}</div></div>` : empty('Event not in the retained window', 'Live history is bounded. Return to recent events to continue the investigation.'));
      return;
    }
    try {
      const state = await api(`${this.path}/state${query({ event: selected })}`); if (!current()) return;
      if (!row && state.event) { row = { ...state.event, index: Number(selected) }; $('event-title').textContent = eventTitle(row); $('event-time').textContent = time(row.at_us); }
      this.statePending = state.status === 'queued' || state.status === 'running';
      this.currentState = state.after; this.beforeState = state.before;
      const failure = row?.failure || (String(this.resource.failure_event) === selected ? this.resource.failure : null);
      const links = entities({ row, before: state.before, after: state.after });
      patch($('event-content'), `<div class="event-explanation">${failure ? `<strong class="warning-text">${escape(failure.check_id || 'Recorded failure')}</strong><p>${escape(eventExplanation(row, state) || failure.detail || '')}</p>` : `<p>${escape(row ? eventExplanation(row, state) : 'Inspecting the exact recorded transition.')}</p>`}${links.length ? `<div class="tags">${links.map(entity => `<button class="tag" type="button" data-entity-kind="${entity.kind}" data-entity-id="${escape(entity.id)}">${escape(human(entity.kind))} ${escape(entity.id)}</button>`).join('')}</div>` : ''}</div>${row ? `<div class="event-columns"><div><h3>Recorded input</h3>${dataDetails(row.event || { observation: row.observation || row.type }, 'Input')}</div><div><h3>Emitted effects</h3>${dataDetails(row.effects, 'Effect')}</div></div>` : ''}<div class="state-section"><h3>State at this transition</h3>${state.status === 'ready' ? this.stateHTML(state.before, state.after) : this.statePending ? loading('Reconstructing the recorded state in a supervised worker…') : `<div class="callout warning">${escape(state.detail || 'Exact reconstruction is unavailable. The recorded input and effects above remain available.')}</div>`}</div>`);
      this.openEntityFromRoute();
    } catch (error) { if (current()) { this.statePending = false; patch($('event-content'), `${row ? `<div class="event-columns"><div><h3>Recorded input</h3>${dataDetails(row.event, 'Input')}</div><div><h3>Emitted effects</h3>${dataDetails(row.effects, 'Effect')}</div></div>` : ''}<div class="callout warning">${escape(error.message)}<p>Recorded facts remain available even when exact reconstruction cannot run here.</p></div>`); } }
  }
  stateHTML(before, after) {
    const selected = this.params.get('request'); const collections = ['requests', 'drivers', 'holds', 'assignments'];
    const affected = {};
    for (const key of collections) {
      const old = new Map((before?.[key] || []).map(item => [entityName(item, key), item]));
      const items = (after?.[key] || []).filter(item => (key === 'requests' && item.request_id === selected) || JSON.stringify(old.get(entityName(item, key))) !== JSON.stringify(item));
      const removed = [...old.values()].filter(item => !(after?.[key] || []).some(next => entityName(next, key) === entityName(item, key)));
      if (items.length || removed.length) affected[key] = [...items.map(item => ({ ...item, change: old.has(entityName(item, key)) ? 'updated' : 'created' })), ...removed.map(item => ({ ...item, change: 'removed' }))];
    }
    return `<p class="help">Scope: ${escape(after?.scope || before?.scope || 'event participants')} · up to ${count(after?.visible_limit ?? before?.visible_limit ?? 50)} records per entity type. World totals are shown separately in the recorded state.</p>${Object.keys(affected).length ? dataDetails(affected, 'Changed entity') : '<p class="muted">No entity fields changed at this transition.</p>'}<details class="full-state"><summary>Inspect event participants before / after</summary><div class="event-columns"><div><h3>Before attempted event</h3>${dataDetails(before, 'Before state')}</div><div><h3>After attempted event</h3>${dataDetails(after, 'After state')}</div></div></details><p class="help">A failing transition may have changed state before the invariant was checked. Only event participants are shown; counters remain global. These inspection projections are not restore checkpoints.</p>`;
  }
  async loadFrames() {
    if (this.disposed) return;
    try { const data = await api(`${this.path}/frames`); if (this.disposed) return; this.map.setFrames(data.frames || (data.frame ? [data.frame] : []), this.live); this.frameLoaded = terminal(this.resource?.status); }
    catch (error) { if (!this.disposed) this.map.setFrames([]); }
  }
  async stepEvent(direction) {
    if (!this.live && !this.params.has('request') && !this.params.has('driver') && this.params.has('event')) { const next = Number(this.params.get('event')) + direction; if (next < 0 || next >= this.eventTotal) return; const offset = Math.floor(next / this.limit) * this.limit; if (offset !== this.eventOffset) { this.eventOffset = offset; await this.loadEvents(); } return this.select(null, next); }
    let index = this.events.findIndex(row => String(row.index) === this.params.get('event'));
    if (index === -1) index = direction > 0 ? -1 : this.events.length;
    const next = this.events[index + direction];
    if (next) return this.select(this.params.get('request'), next.index);
    const offset = this.eventOffset + direction * this.limit;
    if (offset < 0 || offset >= this.eventTotal) return;
    this.eventOffset = offset; await this.loadEvents(); const row = direction > 0 ? this.events[0] : this.events.at(-1); if (row) this.select(this.params.get('request'), row.index);
  }
  renderRuntime() {
    if (!this.live) return;
    const r = this.resource; const shards = Array.isArray(r.shards) ? r.shards : Object.entries(r.shards || {}).map(([id, value]) => ({ id, ...value }));
    patch($('runtime-content'), `<section class="panel runtime-panel"><div class="panel-head"><div><h2>Authority & recovery</h2><p class="muted">${r.status === 'stopped' ? '<span class="warning-text">Session stopped. Shard values below are the last observation.</span> ' : ''}${escape(r.mode === 'cluster' ? 'One machine, shared SQLite ledger. Shard clocks are not a global event order.' : 'Managed synthetic clients; retained commitments reconcile by identity.')}</p></div><button type="button" data-session-action="reconnect" class="subtle" ${r.status === 'stopped' || !capability(r, 'reconnect') ? 'disabled' : ''}>Reconnect fleet</button></div>${shards.length ? `<div class="shard-grid">${shards.map(s => `<article class="shard-card"><div><strong>${escape(s.shard_id || s.id || s.shard)}</strong>${badge(r.status === 'stopped' ? 'stopped' : s.status || s.health || 'unknown')}</div><dl><div><dt>Epoch</dt><dd>${escape(s.authority_epoch ?? s.epoch ?? '—')}</dd></div><div><dt>Placement</dt><dd>${escape(s.node_id || s.node || s.placement_version || '—')}</dd></div><div><dt>Sequence</dt><dd>${escape(s.sequence ?? s.next_seq ?? '—')}</dd></div><div><dt>Pending delivery</dt><dd>${count(s.pending_effects ?? s.pending)}</dd></div></dl><div class="row-actions"><button type="button" class="subtle" data-session-action="restart" data-shard="${escape(s.shard_id || s.id || s.shard)}" ${r.status === 'stopped' || !capability(r, 'restart') ? 'disabled' : ''}>Restart worker</button><button type="button" class="subtle" data-session-action="handoff" data-shard="${escape(s.shard_id || s.id || s.shard)}" ${r.mode !== 'cluster' || r.status === 'stopped' || !capability(r, 'handoff') ? 'disabled' : ''}>Handoff</button></div></article>`).join('')}</div>` : `<div class="runtime-summary">${dataDetails({ health: r.health, sequence: r.sequence, persistence: r.persistence })}<button type="button" data-session-action="restart" ${r.mode === 'ephemeral' || r.status === 'stopped' || !capability(r, 'restart') ? 'disabled' : ''}>Restart authority</button></div>`}</section>`);
  }
  renderStudy() {
    const report = this.resource.report; const root = $('study-content');
    if (!report) { patch(root, ''); return; }
    const runs = report.runs || [];
    const headers = ['Arm / window / seed', 'Status', 'Demand', 'Committed', 'Completed', 'Commit fraction', 'Mean wait', 'Pickup p95', 'Busy fraction'];
    patch(root, `<section class="panel study-results"><div class="panel-head"><div><h2>Paired results</h2><p class="muted">${count(report.completed_runs)} / ${count(report.planned_runs)} arms complete · ${escape(human(report.status))}</p></div></div><div class="table-scroll"><table><thead><tr>${headers.map(h => `<th scope="col">${h}</th>`).join('')}</tr></thead><tbody>${runs.map(arm => { const m = arm.metrics || {}; const child = (this.resource.children || []).find(c => c.spec?.arm === arm.arm && c.spec?.seed === arm.seed || c.title === arm.id || c.external_id === arm.id); return `<tr><th scope="row">${child ? `<a href="#/runs/${encodeURIComponent(child.id)}">${escape(arm.arm)}</a>` : escape(arm.arm || arm.id)}<small>Window ${escape(arm.window ?? '—')} · seed ${escape(arm.seed ?? '—')}</small></th><td>${badge(arm.status)}</td><td>${count(m.demand)}</td><td>${count(m.committed)}</td><td>${count(m.completed)}</td><td>${percent(m.commit_fraction)}</td><td>${m.request_to_pickup_ms_conditional?.mean == null ? '—' : `${number(m.request_to_pickup_ms_conditional.mean / 1000)}s`}</td><td>${m.pickup_ms_conditional?.p95 == null ? '—' : `${number(m.pickup_ms_conditional.p95 / 1000)}s`}</td><td>${percent(m.busy_fraction_in_arrival_window)}</td></tr>`; }).join('')}</tbody></table></div><div class="study-interpretation"><h3>Paired differences</h3>${(report.comparisons || []).length ? report.comparisons.map(c => `<div class="comparison-note"><strong>${escape(c.arm)} vs ${escape(c.baseline)}</strong><p>${count(c.pairs)} paired replicates · commitment ${c.mean_commit_fraction_difference == null ? '—' : `${number(c.mean_commit_fraction_difference * 100)} percentage points`} · conditional wait ${c.mean_conditional_wait_difference_ms == null ? '—' : `${number(c.mean_conditional_wait_difference_ms / 1000)}s`}</p><small>${c.exploratory_paired_bootstrap_95_percent_interval ? `Exploratory 95% model-replicate interval: ${c.exploratory_paired_bootstrap_95_percent_interval.map(v => `${number(v * 100)}pp`).join(' to ')}` : 'Uncertainty interval unavailable below five resolved pairs.'}</small></div>`).join('') : '<p class="muted">Paired results become available after comparable arms complete.</p>'}<p class="help">Wait and pickup statistics condition on committed requests. Different arms can serve different cohorts. Potential demand retains price-balked and unmatched requests.</p><details><summary>Model assumptions & interpretation</summary><ul>${(report.assumptions || []).map(s => `<li>${escape(s)}</li>`).join('')}</ul></details></div></section>`);
    if (this.resource.kind === 'study') $('investigation-layout').hidden = true;
  }
  selectEntity(kind, id, frame) {
    if (kind === 'request') return this.select(id, this.params.get('event'));
    this.entityFrame = frame || null;
    const params = Object.fromEntries(this.params); params.entity_kind = kind; params.entity_id = id; params.entity_source = frame ? 'snapshot' : 'event';
    this.navigate(`${this.path}${query(params)}`);
  }
  clearEntity() { const params = Object.fromEntries(this.params); delete params.entity_kind; delete params.entity_id; delete params.entity_source; if ($('entity-dialog').open) $('entity-dialog').close(); this.navigate(`${this.path}${query(params)}`); }
  openEntityFromRoute() {
    const kind = this.params.get('entity_kind'), id = this.params.get('entity_id'); if (!kind || !id || !['driver', 'hold', 'assignment'].includes(kind)) return;
    const collection = kind === 'driver' ? 'drivers' : `${kind}s`;
    const eventSources = [{ state: this.currentState, phase: 'After the selected event' }, { state: this.beforeState, phase: 'Before the selected event' }];
    const snapshotSources = [{ state: this.entityFrame, phase: 'Selected sampled snapshot' }, { state: this.map.current, phase: this.live ? 'Latest live observation' : 'Sampled map snapshot' }];
    const sources = this.params.get('entity_source') === 'snapshot' ? [...snapshotSources, ...eventSources] : [...eventSources, ...snapshotSources];
    const observation = sources.map(source => ({ ...source, row: source.state?.[collection]?.find(item => item[`${kind}_id`] === id) })).find(source => source.row);
    const row = observation?.row;
    $('entity-title').textContent = `${human(kind)} ${id}`;
    const linked = row ? entities(row).filter(entity => entity.id !== id || entity.kind !== kind) : [];
    patch($('entity-content'), `${row ? `<p class="help">${escape(observation.phase)}${observation.state?.time_us != null ? ` · ${time(observation.state.time_us)}` : ''}</p>${dataDetails(row)}` : '<p class="muted">This entity is referenced by recorded evidence. Its fields are not available in the currently reconstructed observation.</p>'}${linked.length ? `<div class="tags">${linked.map(entity => `<button type="button" class="tag" data-dialog-entity-kind="${entity.kind}" data-dialog-entity-id="${escape(entity.id)}">${escape(human(entity.kind))} ${escape(entity.id)}</button>`).join('')}</div>` : ''}${kind === 'driver' ? `<button type="button" class="button" data-follow-driver="${escape(id)}">Follow driver’s events →</button>` : ''}`);
    $('entity-content').querySelectorAll('[data-dialog-entity-kind]').forEach(button => button.onclick = () => { $('entity-dialog').close(); this.selectEntity(button.dataset.dialogEntityKind, button.dataset.dialogEntityId); });
    const follow = $('entity-content').querySelector('[data-follow-driver]'); if (follow) follow.onclick = () => { $('entity-dialog').close(); this.navigate(`${this.path}${query({ driver: id })}`); };
    if (!$('entity-dialog').open) $('entity-dialog').showModal();
  }
  async handleClick(e) {
    const button = e.target.closest('button'); if (!button) return;
    if (button.dataset.request) return this.select(button.dataset.request, null);
    if (button.dataset.event != null) return this.select(this.params.get('request'), button.dataset.event);
    if (button.hasAttribute('data-jump-failure')) { const roots = this.resource.failure?.subject_roots || {}; return this.navigate(`${this.path}${query({ request: roots.request_id, driver: roots.request_id ? undefined : roots.driver_id, event: this.resource.failure_event })}`); }
    if (button.dataset.entityKind) return this.selectEntity(button.dataset.entityKind, button.dataset.entityId);
    if (button.dataset.page) {
      if (button.dataset.page === 'requests') { this.requestOffset = Math.max(0, this.requestOffset + Number(button.dataset.direction) * this.limit); return this.loadRequests().catch(error => this.showError(error)); }
      this.eventOffset = Math.max(0, this.eventOffset + Number(button.dataset.direction) * this.limit); return this.loadEvents().catch(error => this.showError(error));
    }
    if (button.dataset.runAction === 'rerun' && this.resource.can_edit !== false && this.resource.spec?.preset) return this.navigate(`/new?from=${encodeURIComponent(this.id)}`);
    if (button.dataset.runAction) {
      busy(button, true); try { const result = await post(`${this.path}/${button.dataset.runAction}`); if (result.run_id && result.run_id !== this.id) this.navigate(`/runs/${result.run_id}`); else { toast('Work queued. Progress is attached to this run.'); await this.loadJobs(); } } catch (error) { toast(error.message, true); } finally { busy(button, false); }
    }
    if (button.dataset.sessionAction) {
      const action = button.dataset.sessionAction; busy(button, true);
      try { await post(`${this.path}/${action}`, { ...(button.dataset.shard ? { shard_id: button.dataset.shard } : {}) }); toast(action === 'stop' ? 'Session stopped. Recorded diagnostics remain available.' : `${human(action)} requested. Watch authority and recovery history.`); await this.refresh(true); } catch (error) { toast(error.message, true); } finally { busy(button, false); }
    }
  }
  showError(error) { if (!this.disposed) patch($('run-alert'), `<div class="callout warning" role="alert"><strong>View update failed</strong><p>${escape(error.message)}</p><p>Previously loaded evidence remains identified as ${escape(this.id)}.</p><button type="button" data-retry>Retry update</button></div>`); }
}
