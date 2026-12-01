import { escape, time, count } from './ui.js';
const NS = 'http://www.w3.org/2000/svg';
function element(tag, attrs) { const node = document.createElementNS(NS, tag); for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value); return node; }
export class EvidenceMap {
  constructor(root, onEntity) {
    this.root = root; this.onEntity = onEntity; this.frames = []; this.index = 0; this.playing = false; this.zoom = 1;
    root.innerHTML = `<div class="panel-head"><div><h2>Spatial context</h2><p class="muted">Sampled positions · independent of the event cursor</p></div><div class="row-actions"><button type="button" class="icon-button" data-map-zoom="in" aria-label="Zoom in">+</button><button type="button" class="icon-button" data-map-zoom="out" aria-label="Zoom out">−</button><button type="button" class="subtle" data-map-fit>Fit</button></div></div><svg viewBox="0 0 800 400" class="evidence-map" role="group" aria-label="Sampled driver and request positions"><defs><pattern id="map-grid" width="40" height="40" patternUnits="userSpaceOnUse"><path d="M 40 0 L 0 0 0 40" fill="none" stroke="currentColor" stroke-width=".5"/></pattern></defs><rect width="800" height="400" fill="url(#map-grid)" class="map-grid"/><g data-map-cells></g><g data-map-links></g><g data-map-routes></g><g data-map-requests></g><g data-map-drivers></g></svg><div class="map-caption" data-map-caption>There are no recorded map frames.</div><div class="map-controls" data-map-controls hidden><button type="button" data-map-play>Play snapshots</button><button type="button" data-map-prev aria-label="Previous snapshot">←</button><button type="button" data-map-next aria-label="Next snapshot">→</button><input type="range" min="0" value="0" data-map-seek aria-label="Sampled map frame"><select aria-label="Snapshot playback speed" data-map-speed><option value="1000">0.5×</option><option value="500" selected>1×</option><option value="250">2×</option></select><span data-map-frame></span></div><div class="map-entity-picker"><label>Driver in this snapshot<select data-map-driver aria-label="Driver in this snapshot"><option value="">No drivers loaded</option></select></label><button type="button" data-map-inspect disabled>Inspect driver</button></div><div class="legend"><span><i class="available"></i>Available</span><span><i class="held"></i>Pending offer</span><span><i class="assigned"></i>Assigned</span><span><i class="offline"></i>Offline/stale</span><span><i class="request"></i>Request</span></div>`;
    root.querySelector('[data-map-inspect]').onclick = () => { const id = root.querySelector('[data-map-driver]').value; if (id) onEntity?.('driver', id, this.current); };
    this.svg = root.querySelector('svg'); this.caption = root.querySelector('[data-map-caption]');
    root.querySelector('[data-map-play]').onclick = () => { this.playing = !this.playing; if (this.index === this.frames.length - 1 && this.playing) this.index = 0; this.schedule(); this.draw(); };
    root.querySelector('[data-map-prev]').onclick = () => { this.pause(); this.index = Math.max(0, this.index - 1); this.draw(); };
    root.querySelector('[data-map-next]').onclick = () => { this.pause(); this.index = Math.min(this.frames.length - 1, this.index + 1); this.draw(); };
    root.querySelector('[data-map-seek]').oninput = e => { this.pause(); this.index = Number(e.target.value); this.draw(); };
    root.querySelector('[data-map-speed]').onchange = () => this.schedule();
    root.querySelectorAll('[data-map-zoom]').forEach(button => button.onclick = () => { this.zoom = Math.max(.5, Math.min(8, this.zoom * (button.dataset.mapZoom === 'in' ? 1.4 : 1 / 1.4))); this.draw(); });
    root.querySelector('[data-map-fit]').onclick = () => { this.zoom = 1; this.bounds = null; this.draw(); };
    this.svg.addEventListener('click', e => { const node = e.target.closest('[data-entity-id]'); if (node) onEntity?.(node.dataset.entityKind, node.dataset.entityId, this.current); });
  }
  setFrames(frames, live = false) {
    this.live = live; if (!live) this.bounds = null; this.frames = Array.isArray(frames) ? frames : [];
    if (live) this.index = Math.max(0, this.frames.length - 1); else this.index = Math.min(this.index, Math.max(0, this.frames.length - 1));
    this.root.querySelector('[data-map-controls]').hidden = live || this.frames.length < 2;
    this.root.querySelector('[data-map-seek]').max = Math.max(0, this.frames.length - 1); this.draw();
  }
  pause() { this.playing = false; clearTimeout(this.timer); const button = this.root.querySelector('[data-map-play]'); if (button) button.textContent = 'Play snapshots'; }
  destroy() { this.pause(); }
  schedule() {
    clearTimeout(this.timer);
    if (!this.playing || document.hidden) return;
    this.timer = setTimeout(() => { if (this.index < this.frames.length - 1) { this.index++; this.draw(); this.schedule(); } else { this.pause(); this.draw(); } }, Number(this.root.querySelector('[data-map-speed]').value));
  }
  draw() {
    const frame = this.frames[this.index]; this.current = frame;
    this.root.querySelector('[data-map-play]').textContent = this.playing ? 'Pause snapshots' : 'Play snapshots';
    if (!frame) { this.caption.textContent = 'Map frames are unavailable for this evidence. Requests and events remain inspectable.'; this.root.querySelectorAll('[data-map-drivers], [data-map-requests], [data-map-links], [data-map-routes], [data-map-cells]').forEach(group => group.replaceChildren()); this.root.querySelector('[data-map-driver]').innerHTML = '<option value="">No drivers loaded</option>'; this.root.querySelector('[data-map-inspect]').disabled = true; return; }
    const drivers = frame.drivers || [], requests = frame.requests || [];
    const points = [...drivers, ...requests].filter(p => Number.isFinite(p.lat) && Number.isFinite(p.lon));
    if (!this.bounds) {
      const fitPoints = this.live ? points : this.frames.flatMap(f => [...(f.drivers || []), ...(f.requests || []), ...(f.journeys || []).map(j => ({ lat: j.dropoff_lat, lon: j.dropoff_lon }))]).filter(p => Number.isFinite(p.lat) && Number.isFinite(p.lon));
      let west = Infinity, east = -Infinity, south = Infinity, north = -Infinity;
      for (const p of fitPoints) { west = Math.min(west, p.lon); east = Math.max(east, p.lon); south = Math.min(south, p.lat); north = Math.max(north, p.lat); }
      this.bounds = fitPoints.length ? { lon: (west + east) / 2, lat: (south + north) / 2, dx: Math.max(.004, east - west) * 1.2, dy: Math.max(.004, north - south) * 1.2 } : { lon: -73.98, lat: 40.75, dx: .03, dy: .03 };
    }
    const { lon, lat, dx, dy } = this.bounds;
    const point = p => [(p.lon - lon) / dx * 740 * this.zoom + 400, 200 - (p.lat - lat) / dy * 340 * this.zoom];
    const update = (selector, records, key, create, attrs) => {
      const group = this.root.querySelector(selector); const old = new Map([...group.children].map(n => [n.dataset.key, n]));
      for (const record of records) { const id = String(key(record)); let node = old.get(id); if (node) old.delete(id); else { node = create(record); node.dataset.key = id; group.append(node); } for (const [name, value] of Object.entries(attrs(record))) node.setAttribute(name, value); }
      for (const node of old.values()) node.remove();
    };
    update('[data-map-drivers]', drivers.filter(p => Number.isFinite(p.lat)), d => `${d.shard_id || ''}:${d.driver_id}`, d => { const n = element('circle', { 'data-entity-kind': 'driver', 'data-entity-id': d.driver_id }); const title = element('title', {}); title.textContent = `Driver ${d.driver_id}; use the request list for keyboard investigation`; n.append(title); return n; }, d => {
      const [cx, cy] = point(d); const stale = !d.online || (frame.observed_us ?? frame.time_us) - d.seen_us > (frame.freshness_us ?? 5000000);
      return { cx, cy, r: 5, class: `map-driver ${d.assignment_id ? 'assigned' : d.hold_id ? 'held' : stale ? 'offline' : 'available'}` };
    });
    update('[data-map-requests]', requests.filter(p => Number.isFinite(p.lat)), r => r.request_id, r => { const n = element('circle', { 'data-entity-kind': 'request', 'data-entity-id': r.request_id }); const title = element('title', {}); title.textContent = `Request ${r.request_id}: ${r.status}`; n.append(title); return n; }, r => { const [cx, cy] = point(r); return { cx, cy, r: 4, class: `map-request ${['no_supply', 'deadline_exceeded', 'cancelled'].includes(r.status) ? 'failed' : ''}` }; });
    const picker = this.root.querySelector('[data-map-driver]'); const previous = picker.value; const options = drivers.map(d => `<option value="${escape(d.driver_id)}">${escape(d.driver_id)}${d.assignment_id ? ' · assigned' : d.hold_id ? ' · pending offer' : !d.online ? ' · offline' : ''}</option>`).join(''); if (picker.dataset.options !== options) { picker.innerHTML = options || '<option value="">No drivers in this snapshot</option>'; picker.dataset.options = options; if ([...picker.options].some(option => option.value === previous)) picker.value = previous; } this.root.querySelector('[data-map-inspect]').disabled = !drivers.length;
    const driverMap = new Map(drivers.map(d => [d.driver_id, d])), requestMap = new Map(requests.map(r => [r.request_id, r]));
    const links = (frame.assignments || []).filter(a => a.status === 'active' && driverMap.has(a.driver_id) && requestMap.has(a.request_id));
    update('[data-map-links]', links, a => `${a.shard_id || ''}:${a.assignment_id}`, () => element('line', {}), a => { const [x1, y1] = point(driverMap.get(a.driver_id)), [x2, y2] = point(requestMap.get(a.request_id)); return { x1, y1, x2, y2, class: 'assignment-link' }; });
    const routes = [];
    for (const journey of frame.journeys || []) {
      const driver = driverMap.get(journey.driver_id); if (!driver) continue;
      if (journey.phase === 'pickup') routes.push({ key: `${journey.assignment_id}:pickup`, kind: 'pickup-route', points: journey.pickup_geometry || [[driver.lat, driver.lon], [journey.pickup_lat, journey.pickup_lon]] });
      routes.push({ key: `${journey.assignment_id}:occupied`, kind: 'occupied-route', points: journey.occupied_geometry || [[journey.phase === 'pickup' ? journey.pickup_lat : driver.lat, journey.phase === 'pickup' ? journey.pickup_lon : driver.lon], [journey.dropoff_lat, journey.dropoff_lon]] });
    }
    update('[data-map-routes]', routes, route => route.key, () => element('path', {}), route => ({ d: route.points.filter(p => p?.every(Number.isFinite)).map(([lat, lon], index) => `${index ? 'L' : 'M'}${point({ lat, lon }).join(',')}`).join(' '), class: route.kind }));
    update('[data-map-cells]', frame.cells || [], c => c.id, () => element('polygon', {}), c => ({ points: c.boundary.map(([lat, lon]) => point({ lat, lon }).join(',')).join(' '), class: 'map-cell' }));
    this.caption.textContent = `${this.live ? 'Latest view' : 'Snapshot'} at ${time(frame.observed_us ?? frame.time_us)} · ${count(drivers.length)}${frame.stats?.drivers != null ? ` of ${count(frame.stats.drivers)}` : ''} drivers shown · ${count(requests.length)} request positions${frame.partial ? ' · Partial: a shard is unavailable' : ''}`;
    this.root.querySelector('[data-map-seek]').value = this.index;
    this.root.querySelector('[data-map-frame]').textContent = `${this.index + 1} / ${this.frames.length}`;
  }
}
